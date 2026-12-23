"""The launcher: preflight, launch, attach, stop and collect (design section 8, plan Task 15), on the fake host
with the fake game's API on a real 127.0.0.1 port."""

import _winapi
import contextlib
import ast
import io
import json
import os
import socket
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from runpilot import baseline, cli, client, config, games, jsonio, lab, launcher, procs, profiles, redact, scenario, watch
from tests import fixtures, test_scenario
from tests.fake_game import GameError
from tests.fake_host import (BUILD_ID, FakeHandle, FakeProc, FakeProcs, HostTestCase, STEAM_PID, filetime, game_cmdline,
                             mark_members_ok, profile_dir, set_launch_options, set_manifest)


def expected_cmdline(P, run_dir, runpilot=True):
    prof = profile_dir(P)
    line = '"%s" -applaunch 632360 --doorstop-enabled true --doorstop-target-assembly "%s"' % (
        P.steam_exe, prof / "BepInEx" / "core" / "BepInEx.Preloader.dll")
    if runpilot:
        line += ' --runpilot "%s"' % (run_dir / "session.json")
    return line + (' -logFile "%s" -screen-fullscreen 0 -screen-width 1280 -screen-height 720 -silent-crashes'
                   % (run_dir / "Player.log"))


class FakeProcessTests(unittest.TestCase):
    def test_spawn_never_uses_the_runner_even_if_the_counter_reaches_it(self):
        fake = FakeProcs()
        fake._next = os.getpid() - 4
        proc = fake.spawn("game.exe", "game.exe")
        self.assertNotEqual(proc.pid, os.getpid())
        self.assertIsInstance(fake.open_process(proc.pid), FakeHandle)
        self.assertTrue(fake.is_running(proc.pid, proc.created))

    def test_generated_ids_stay_off_the_windows_pid_sequence(self):
        fake = FakeProcs()
        ids = {fake.spawn("game.exe", "game.exe").pid for _ in range(32)}
        self.assertEqual(len(ids), 32)
        self.assertTrue(all(pid % 4 for pid in ids))


class LaunchTests(HostTestCase):
    def test_a_run_folder_is_private_before_anything_is_in_it(self):
        """run.json holds the token."""
        handle = self.launch()
        self.assertTrue((handle.run_dir / "run.json").is_file())
        self.assertEqual(self.private, [(handle.run_dir, [])])

    def steam_creates(self):
        return [c for c in self.fake.created if os.path.normcase(c["argv"][0]) == os.path.normcase(str(self.P.steam_exe))]

    def test_cmdline_exact_and_tokenless(self):
        handle = self.launch()
        token = jsonio.read(handle.run_dir / "run.json")["token"]
        self.assertRegex(token, r"^[A-Za-z0-9_-]{43}$")
        [steam] = self.steam_creates()
        self.assertEqual(steam["line"], expected_cmdline(self.P, handle.run_dir))
        self.assertFalse(steam["hidden"])
        for created in self.fake.created:
            self.assertNotIn(token, created["line"])
        self.assertIsNotNone(handle.keeper.lease_id)
        self.assertEqual(handle.pid, self.game_pid())

    def test_one_powershell_serves_the_whole_start(self):
        """It opens before the pre-flight, so it is up by the time the first script comes, and ends with the start."""
        real, at_preflight = launcher.preflight, []

        def preflight(*a, **kw):
            at_preflight.append(self.fake.shell_open)
            return real(*a, **kw)
        with mock.patch.object(launcher, "preflight", preflight):
            self.launch()
        self.assertEqual(at_preflight, [True])
        [steam] = self.steam_creates()
        self.assertTrue(steam["shell_open"])
        [watcher] = [c for c in self.fake.created if "watch" in c["argv"] and "--run-dir" in c["argv"]]
        self.assertTrue(watcher["shell_open"])
        self.assertFalse(self.fake.shell_open)
        self.profile_problems = ["a file changed"]
        with self.assertRaises(launcher.LaunchError):
            launcher.start(self.P, self.profile)
        self.assertFalse(self.fake.shell_open)

    # A change Steam made after a crash is visible only until the next baseline is taken.
    def changed_late(self):
        run_dir = self.P.lab_root / "runs" / "20261208-090000-smoke"
        run_dir.mkdir(parents=True)
        clean = test_scenario.ScenarioTestCase.CLEAN
        jsonio.write_atomic(run_dir / "stop.json", {"runId": run_dir.name, "diff": clean, "failure": "a crash",
                                                    "diffAfterSettle": dict(clean, changed=["remote/a"])})
        return run_dir.name

    def test_a_late_save_change_is_said_before_the_new_baseline(self):
        run_id, order, capture = self.changed_late(), [], baseline.capture

        def captured(paths, run_dir, tag):
            order.append(tag)
            return capture(paths, run_dir, tag)
        with mock.patch.object(baseline, "capture", captured):
            self.launch(say=order.append)
        self.assertEqual(order[1], "pre", order)
        self.assertTrue(order[0].startswith(launcher.LAST_RUN + run_id), order[0])
        self.assertIn("After Steam settled: ", order[0])
        self.assertIn("Changed: remote/a", order[0])

    def test_a_late_save_change_waits_for_the_launch_that_gets_the_lab(self):
        """It may come to light while a scenario waits for the screen, after its first try was refused."""
        said = []
        with mock.patch.object(launcher, "preflight", return_value=[launcher.BUSY_PROBLEM]), \
                self.assertRaises(launcher.LaunchError):
            launcher.start(self.P, self.profile, say=said.append)
        self.assertEqual(said, [])
        self.changed_late()
        self.launch(say=said.append)
        self.assertEqual(len(said), 1, said)

    def test_a_last_save_check_that_never_ran_is_said_by_the_next_launch(self):
        """The PC shut down, or the watcher ended, in the minutes between a crash and that check (#247)."""
        handle = self.launch()
        handle.close()
        game = self.fake.table[handle.pid]
        game.alive, game.code = False, -1073741819
        self.clock.advance(5)
        self.assertIn("a crash or a kill", jsonio.read(handle.run_dir / "stop.json")["failure"])
        self.clock.remove(self.watchers[0].step)
        self.watchers[0].lock.release()
        said = []
        launcher.start(self.P, self.profile, say=said.append)
        self.assertEqual(len(said), 1, said)
        self.assertIn("run %s ended: gone" % handle.run_id, said[0])
        self.assertIn("never ran", said[0])

    def test_a_launch_that_a_held_run_refuses_says_so_by_its_kind(self):
        """Its command ends with exit code 3, so whoever reads that knows Mentalize has to decide."""
        self.assertIsNone(launcher.held_run(self.P))
        held = self.new_run()
        jsonio.write_atomic(held / "held.json", {"leaseId": "l1", "owner": "rp", "steamChanged": ["x"], "since": "t"})
        self.assertEqual(launcher.held_run(self.P), held.name)
        self.profile_problems = ["a file changed"]                     # not the only thing in the way
        with self.assertRaises(launcher.HeldRun) as cm:
            launcher.start(self.P, self.profile)
        self.assertIn(launcher.held_text(held.name), str(cm.exception))
        self.assertIn("a file changed", str(cm.exception))
        (held / "held.json").unlink()
        with self.assertRaises(launcher.LaunchError) as cm:
            launcher.start(self.P, self.profile)
        self.assertNotIsInstance(cm.exception, launcher.HeldRun)

    def test_whoever_launches_hands_on_what_changed_late(self):
        """A route that doesn't is one on which a changed save passes unseen."""
        calls = 0
        for path in sorted(Path(launcher.__file__).parent.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                name = ast.unparse(node.func)
                if name in ("launcher.launch", "launcher.start", "scenario._launch_when_free") \
                        or (path.name, name) == ("selftest.py", "_launch"):
                    calls += 1
                    self.assertIn("say", [k.arg for k in node.keywords], "%s:%d" % (path.name, node.lineno))
        self.assertGreaterEqual(calls, 15, "the search finds fewer calls than there are")

    def test_the_save_copy_and_the_registry_snapshot_run_side_by_side(self):
        copy, snapshot, reading = baseline.capture, baseline.registry_snapshot, threading.Event()

        def capture(paths, run_dir, tag):
            if tag == "pre" and not reading.wait(5):
                raise baseline.BaselineError("the snapshot waited for the copy")
            return copy(paths, run_dir, tag)

        def registry_snapshot(paths, run_dir, key=None):
            reading.set()
            return snapshot(paths, run_dir, key)
        with mock.patch.object(baseline, "capture", capture), \
                mock.patch.object(baseline, "registry_snapshot", registry_snapshot):
            handle = self.launch()
        self.assertTrue((handle.run_dir / "baseline" / "pre" / "manifest.json").is_file())
        self.assertTrue((handle.run_dir / "registry.json").is_file())

    def test_no_game_starts_when_the_save_copy_or_the_snapshot_fails(self):
        copy, done = baseline.capture, []

        def slow_copy(paths, run_dir, tag):
            time.sleep(0.2)
            done.append(tag)
            return copy(paths, run_dir, tag)
        failing = mock.Mock(side_effect=baseline.BaselineError("it can't be read"))
        for patches in ((mock.patch.object(baseline, "capture", failing),),
                        (mock.patch.object(baseline, "registry_snapshot", failing),
                         mock.patch.object(baseline, "capture", slow_copy))):
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                with self.assertRaises(launcher.LaunchError) as cm:
                    self.launch()
            self.assertIn("it can't be read", str(cm.exception))
            self.assertEqual(self.steam_creates(), [])
            self.assertIsNone(lab.lock_info(self.P))
        self.assertEqual(done, ["pre"])            # the lock goes only once the copy is done too

    def test_session_json_per_protocol(self):
        self.fake.fg_hwnd = 657442
        handle = self.launch()
        session = jsonio.read(handle.run_dir / "session.json")
        run = jsonio.read(handle.run_dir / "run.json")
        self.assertEqual(session["protocol"], 1)
        self.assertEqual(session["runId"], handle.run_id)
        self.assertEqual(session["token"], run["token"])
        self.assertRegex(session["nonce"], r"^[A-Za-z0-9_-]{22}$")
        self.assertEqual(session["bepinexRoot"], str(profile_dir(self.P) / "BepInEx"))
        self.assertEqual(session["runDir"], str(handle.run_dir))
        self.assertEqual(session["cloudDir"], str(handle.run_dir / "cloud"))
        self.assertEqual(session["testProfileGuid"], jsonio.read(self.P.lab_root / "cloud-template" / "template.json")["testGuid"])
        self.assertEqual((session["port"], session["leaseTtlMs"], session["orphanExitMinutes"]), (17630, 5000, 10))
        self.assertTrue(redact.TOKENLIKE.fullmatch(session["token"]), "redact.Lazy wouldn't look for this token")
        self.assertEqual((session["selftest"], session["consoleAllow"]), (False, []))
        self.assertEqual(session["returnFocusHwnd"], 657442)
        self.assertEqual(session["window"], {"width": 1280, "height": 720})
        self.assertEqual(session["expectPlugins"], [{"guid": "com.Mentalize.RunPilot", "version": "0.2.0"}])
        self.assertEqual(run["expect"], "ours")
        self.assertEqual(run["reason"], "test")
        self.assertEqual(run["paths"]["lab_root"], str(self.P.lab_root))
        self.assertEqual(len(run["doorstopIniSha256"]), 64)

    def test_the_start_a_scenario_asks_for_reaches_the_game(self):
        """From the scenario file to session.json, to the game's hello."""
        path = self.root / "scenario.yaml"
        path.write_text(test_scenario.ONE_PHASE.replace("profile: {name: demo", "profile: {name: smoke")
                        + "start: {without: [assets, splash]}\n", encoding="utf-8")
        handle = scenario._launch_when_free(self.P, scenario.Scenario.load(path), "mod-on", [])
        self.handles.append(handle)
        want = {"without": ["splash", "assets"]}
        self.assertEqual(jsonio.read(handle.run_dir / "session.json")["start"], want)
        self.assertEqual(jsonio.read(handle.run_dir / "run.json")["boot"]["start"], want)
        self.assertEqual(handle.client.hello()["start"]["leftOut"], ["intro", "splash", "assets"])

    def test_the_usual_start_asks_for_nothing(self):
        self.script.hello = {"start": None}                      # a build from before the choice
        handle = self.launch()
        self.assertIsNone(jsonio.read(handle.run_dir / "session.json")["start"])
        self.assertNotIn("start", jsonio.read(handle.run_dir / "run.json")["boot"])

    def test_an_unknown_shortcut_is_refused_before_anything_starts(self):
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch(scenario={"start": {"without": ["nitro"]}})
        self.assertIn("nitro", str(cm.exception))
        self.assertIn("late-steps", str(cm.exception))
        self.assertEqual(self.steam_creates(), [])
        self.assertIsNone(lab.lock_info(self.P))

    def test_a_game_that_takes_no_notice_of_the_choice_is_ended(self):
        """An older build in the profile would use every shortcut, and its times would go on file as the other start's."""
        self.script.hello = {"start": None}
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch(scenario={"start": "game"})
        self.assertIn("rp profile refresh smoke", str(cm.exception))
        self.assertEqual(self.fake.terminated, [self.game_pid()])

    def test_faildead_cmdline_drops_only_runpilot(self):
        run_dir = self.P.lab_root / "runs" / "20261209-101500-smoke"
        argv = launcher.game_argv(self.P, "smoke", run_dir, runpilot=False)
        import subprocess
        self.assertEqual(subprocess.list2cmdline(argv), expected_cmdline(self.P, run_dir, runpilot=False))
        self.assertEqual(subprocess.list2cmdline(launcher.game_argv(self.P, "smoke", run_dir)),
                         expected_cmdline(self.P, run_dir))

    def test_watch_started_with_run_dir_only(self):
        handle = self.launch()
        steam = self.fake.created.index(self.steam_creates()[0])
        nxt = self.fake.created[steam + 1]
        self.assertEqual(nxt["argv"], [str(self.P.python_exe), "-B", "-I", str(self.P.repo_root / "bridge" / "rp.py"),
                                       "watch", "--run-dir", str(handle.run_dir)])
        self.assertTrue(nxt["hidden"])
        with mock.patch.dict(os.environ, {"RUNPILOT_LAB": str(self.root / "elsewhere")}):
            run = watch.Run(str(handle.run_dir), clock=self.clock)
        self.assertEqual(run.paths, self.P)

    def test_hello_wrong_protocol_refused(self):
        self.script.hello = {"protocol": 2}
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("protocol", str(cm.exception))
        self.assertEqual(self.fake.terminated, [self.game_pid()])
        self.assertEqual(self.api.calls, [])

    def test_listener_pid_mismatch_refuses_token(self):
        self.script.listener = 999
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("another program holds the API port", str(cm.exception))
        self.assertEqual(self.api.calls, [])
        self.assertEqual(self.fake.terminated, [self.game_pid()])

    def test_steam_init_failed_fails_at_once(self):
        self.script.hello = {"ready": False, "why": "steam init failed"}
        start = self.clock.time()
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("steam init failed", str(cm.exception))
        self.assertLess(self.clock.time() - start, 90)

    def test_launch_refuses_crossplay_on(self):
        self.reg_values = {"egsToggle_h2742141734": {"type": "REG_DWORD", "data": 1}}
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("crossplay (EOS) is on", str(cm.exception))
        self.assertEqual(self.steam_creates(), [])
        self.assertIsNone(lab.lock_info(self.P))

    def test_watcher_create_failure_fails_and_holds(self):
        from tests.fake_host import install_host
        install_host(self, self.P, self.fake, self.clock, self.script, watcher=False)
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the watcher didn't start", str(cm.exception))
        self.assertEqual(self.fake.terminated, [self.game_pid()])
        self.assertIsNone(lab.lock_info(self.P))          # held through the quiet period in-process, then released
        self.assertGreaterEqual(self.verify.call_count, 2)
        self.assertIn("diffAfterSettle", cm.exception.stop, "whoever launches next reads the save checks there")


    def test_a_watcher_that_dies_before_the_attach_ends_the_run(self):
        """The watcher starts, takes the lock and dies before it finds the game: nothing would watch the game
        until its own orphan exit. The launch does the watcher's work itself."""
        self._patch(lab, "procs", self.fake)              # the lock sees the fake watcher as its holder
        base = self.fake.on_create

        def on_create(argv, cwd, hidden):
            if len(argv) > 4 and argv[3].endswith("rp.py") and argv[4] == "watch":
                watcher = self.fake.spawn("python.exe", argv[0])
                at = self.clock.monotonic() + 2

                def die():
                    if self.clock.monotonic() >= at:
                        self.clock.remove(die)
                        watcher.alive = False
                self.clock.add(die)
                return watcher.pid
            return base(argv, cwd, hidden)
        self.fake.on_create = on_create
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the watcher stopped during the game start", str(cm.exception))
        self.assertEqual(self.fake.terminated, [self.game_pid()])
        run_dir = self.run_dirs()[-1]
        stop = jsonio.read(run_dir / "stop.json")
        self.assertEqual(stop["failure"], "the watcher stopped during the game start")
        self.assertIsNone(lab.lock_info(self.P))          # held through the quiet period in-process, then released


    def test_a_watcher_that_dies_while_a_failed_launch_waits_for_it_ends_the_run(self):
        """The watcher never finds the game, so the launch gives up and waits for the watcher's stop record. The
        watcher dies during that wait: the launch does the watcher's work itself, or nothing would end the game."""
        self._patch(lab, "procs", self.fake)              # the lock sees the fake watcher as its holder
        base = self.fake.on_create

        def on_create(argv, cwd, hidden):
            if len(argv) > 4 and argv[3].endswith("rp.py") and argv[4] == "watch":
                watcher = self.fake.spawn("python.exe", argv[0])
                at = self.clock.monotonic() + launcher.LAUNCH_WAIT_S + 2

                def die():
                    if self.clock.monotonic() >= at:
                        self.clock.remove(die)
                        watcher.alive = False
                self.clock.add(die)
                return watcher.pid
            return base(argv, cwd, hidden)
        self.fake.on_create = on_create
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the game start took longer than", str(cm.exception))
        self.assertEqual(self.fake.terminated, [self.game_pid()])
        stop = jsonio.read(self.run_dirs()[-1] / "stop.json")
        self.assertIn("the game start took longer than", stop["failure"])
        self.assertEqual(cm.exception.stop, stop)
        self.assertIsNone(lab.lock_info(self.P))


    def fail_the_steam_start(self, game_starts):
        base = self.fake.on_create

        def on_create(argv, cwd, hidden):
            if os.path.normcase(argv[0]) == os.path.normcase(str(self.P.steam_exe)):
                if game_starts:
                    base(argv, cwd, hidden)              # Steam got the command although WMI says it failed
                raise procs.ProcError("Win32_Process.Create returned 8 (unknown failure)")
            return base(argv, cwd, hidden)
        self.fake.on_create = on_create

    def test_a_start_failure_leaves_a_stop_record_and_a_failure_line(self):
        self.fail_the_steam_start(game_starts=False)
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("Win32_Process.Create returned 8", str(cm.exception))
        stop = jsonio.read(self.run_dirs()[-1] / "stop.json")
        self.assertIn("Win32_Process.Create returned 8", stop["failure"])
        self.assertEqual(self.fake.terminated, [])
        self.assertIsNone(lab.lock_info(self.P))

    def test_a_start_failure_that_still_started_a_game_ends_it(self):
        self.fail_the_steam_start(game_starts=True)
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("Win32_Process.Create returned 8", str(cm.exception))
        self.assertEqual(self.fake.terminated, [self.game_pid()])
        self.assertIsInstance(jsonio.read(self.run_dirs()[-1] / "stop.json"), dict)
        self.assertIsNone(lab.lock_info(self.P))


class PreflightTests(HostTestCase):
    def test_ready(self):
        self.assertEqual(launcher.preflight(self.P, "smoke"), [])

    def test_preflight_refuses_steam_off(self):
        self.fake.steam = False
        self.assertIn("Steam isn't running", launcher.preflight(self.P, "smoke"))

    def test_preflight_refuses_pending_update(self):
        set_manifest(self.P, state="6")
        self.assertIn("a game update is pending", launcher.preflight(self.P, "smoke"))
        set_manifest(self.P, target="1")
        self.assertIn("a game update is pending", launcher.preflight(self.P, "smoke"))

    def test_preflight_refuses_launch_options(self):
        set_launch_options(self.P, "-console")
        self.assertIn("RoR2 has Steam launch options set", launcher.preflight(self.P, "smoke"))
        set_launch_options(self.P, "")
        self.assertEqual(launcher.preflight(self.P, "smoke"), [])

    def lock_localconfig(self, times, name="localconfig.vdf"):
        """Steam has the file open for writing for the next `times` reads (None: for good)."""
        real, left = Path.read_bytes, [times]

        def read_bytes(path):
            if Path(path).name == name and (left[0] is None or left[0] > 0):
                if left[0] is not None:
                    left[0] -= 1
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)
        patcher = mock.patch.object(Path, "read_bytes", read_bytes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_preflight_reads_a_locked_steam_file_again(self):
        self.lock_localconfig(3)
        self.assertEqual(launcher.preflight(self.P, "smoke"), [])

    def test_preflight_gives_up_on_a_locked_steam_file_with_one_plain_line(self):
        self.lock_localconfig(None)
        start = self.clock.monotonic()
        problems = launcher.preflight(self.P, "smoke")
        self.assertEqual(problems, ["Steam has localconfig.vdf locked, so the launch options can't be read; "
                                    "try again in a moment"])
        waited = self.clock.monotonic() - start
        self.assertTrue(launcher.STEAM_FILE_WAIT_S <= waited <= launcher.STEAM_FILE_WAIT_S + 1, waited)

    def test_preflight_gives_up_on_a_locked_manifest_with_one_plain_line(self):
        self.lock_localconfig(None, name=self.P.appmanifest.name)
        problems = launcher.preflight(self.P, "smoke")
        self.assertEqual(problems, ["Steam has %s locked, so the game's update state can't be read; "
                                    "try again in a moment" % self.P.appmanifest.name])

    def test_preflight_refuses_unchecked_build(self):
        msg = "the member check hasn't run for build %s; run rp doctor --members" % BUILD_ID
        os.unlink(self.P.lab_root / "members-ok.json")
        self.assertIn(msg, launcher.preflight(self.P, "smoke"))
        mark_members_ok(self.P, build="1")
        self.assertIn(msg, launcher.preflight(self.P, "smoke"))

    def rows_of(self, branch):
        """The member rows' hash as a checkout of that branch reads it. The repo's own file is never touched."""
        return mock.patch.object(launcher, "_members_sha", return_value="sha of " + branch)

    def test_a_member_check_from_another_checkout_doesnt_undo_this_ones(self):
        os.unlink(self.P.lab_root / "members-ok.json")
        with self.rows_of("mine"):
            launcher.record_members_checked(self.P, BUILD_ID)
        with self.rows_of("another"):                                    # a second checkout shares the lab folder
            self.assertFalse(launcher.members_checked(self.P, BUILD_ID))
            launcher.record_members_checked(self.P, BUILD_ID)
            self.assertTrue(launcher.members_checked(self.P, BUILD_ID))
        with self.rows_of("mine"):
            self.assertTrue(launcher.members_checked(self.P, BUILD_ID))
            self.assertFalse(launcher.members_checked(self.P, "1"))      # a game update still asks for a new check

    def test_the_member_checks_kept_are_few_and_the_newest(self):
        branches = ["branch %d" % i for i in range(launcher.MEMBER_CHECKS_KEPT + 1)]
        for branch in branches:
            with self.rows_of(branch):
                launcher.record_members_checked(self.P, BUILD_ID)
                launcher.record_members_checked(self.P, BUILD_ID)        # checked twice is still one record
        gone = []
        for branch in branches:
            with self.rows_of(branch):
                if not launcher.members_checked(self.P, BUILD_ID):
                    gone.append(branch)
        self.assertEqual(gone, ["branch 0"])

    def test_preflight_refuses_running_game(self):
        self.add_game(20, [])
        self.assertIn("Risk of Rain 2 is already running", launcher.preflight(self.P, "smoke"))
        self.assertEqual(self.fake.terminated, [])

    def test_preflight_refuses_gui_and_game_crash_handler(self):
        self.fake.spawn("bepinex_gui.exe", self.root / "gui" / "bepinex_gui.exe")
        self.assertIn("Risk of Rain 2 is already running", launcher.preflight(self.P, "smoke"))

    def test_crash_handler_elsewhere_is_ignored(self):
        self.fake.spawn("UnityCrashHandler64.exe", self.root / "other game" / "UnityCrashHandler64.exe")
        self.assertEqual(launcher.preflight(self.P, "smoke"), [])
        self.fake.spawn("UnityCrashHandler64.exe", self.P.game_dir / "UnityCrashHandler64.exe")
        self.assertIn("Risk of Rain 2 is already running", launcher.preflight(self.P, "smoke"))

    def test_preflight_refuses_doorstop_drift(self):
        fixtures.put(self.P.game_dir / "winhttp.dll", b"MZ other doorstop")
        self.assertIn("the game folder's Doorstop files differ from the profile's", launcher.preflight(self.P, "smoke"))

    def test_preflight_allows_full_screen_game(self):
        # Mentalize plays or works in full screen while a live run goes on in the background.
        self.fake.notification = 3
        self.assertEqual(launcher.preflight(self.P, "smoke"), [])

    def test_preflight_refuses_presentation(self):
        self.fake.notification = 4
        self.assertIn("Windows is in presentation mode", launcher.preflight(self.P, "smoke"))

    def test_preflight_allows_busy_full_screen_app(self):
        self.fake.notification = 2
        proc = self.fake.spawn("SomeGame.exe", self.root / "apps" / "SomeGame.exe")
        self.fake.fg_hwnd = 0x5150
        self.fake.hwnd_pid[0x5150] = proc.pid
        self.assertEqual(launcher.preflight(self.P, "smoke"), [])

    def test_preflight_reports_profile_problems(self):
        self.profile_problems = ["file changed: BepInEx/plugins/X.dll"]
        self.assertIn("file changed: BepInEx/plugins/X.dll", launcher.preflight(self.P, "smoke"))

    def test_preflight_reads_ahead_for_the_boot_while_it_checks(self):
        order = []

        @contextlib.contextmanager
        def read_ahead(paths, name):
            order.append("read ahead for %s" % name)
            yield
            order.append("stopped")

        def steam_running():
            order.append("checks")
            return True
        self._patch(profiles, "read_ahead", read_ahead)
        self._patch(self.fake, "steam_running", steam_running)
        self.profile_problems = ["file changed: BepInEx/plugins/X.dll"]
        self.assertEqual(launcher.preflight(self.P, "smoke"), self.profile_problems)
        self.assertEqual(order, ["read ahead for smoke", "checks", "stopped"])

    def test_preflight_refuses_contaminated_for_l1(self):
        fixtures.put(profile_dir(self.P) / "runpilot.profile.json",
                     b'{"name": "smoke", "kind": "mirror", "contaminated": ["ProperSave"]}')
        self.assertEqual(launcher.preflight(self.P, "smoke"), [])
        self.assertIn("profile smoke is contaminated for L1", launcher.preflight(self.P, "smoke", l1=True))

    def test_preflight_refuses_locked_lab(self):
        with lab.Lock(self.P, "20261209-101500-smoke"):
            self.assertIn("the lab is locked by run 20261209-101500-smoke", launcher.preflight(self.P, "smoke"))

    def test_preflight_refuses_held_run(self):
        run_dir = self.new_run()
        jsonio.write_atomic(run_dir / "held.json", {"leaseId": "l1", "owner": "rp", "steamChanged": ["x"], "since": "t"})
        self.assertIn("run %s is held for your decision; rp stop %s --yes ends it" % (run_dir.name, run_dir.name),
                      launcher.preflight(self.P, "smoke"))

    def earlier_run(self, pid=30):
        run_dir = self.new_run()
        game = self.add_game(pid, self.ours_args(run_dir))
        run = jsonio.read(run_dir / "run.json")
        run.update(pid=pid, pidCreated=game.created, port=self.api.port)
        jsonio.write_atomic(run_dir / "run.json", run)
        jsonio.write_atomic(run_dir / "hello.json", {"protocol": 1, "pid": pid, "port": self.api.port, "armed": True})
        return run_dir, game

    def test_preflight_leaves_live_run_alone(self):
        run_dir, game = self.earlier_run()
        with lab.Lock(self.P, run_dir.name):                       # the watcher still holds the lock
            problems = launcher.preflight(self.P, "smoke")
        self.assertIn("run %s is live" % run_dir.name, problems)
        self.assertEqual(self.fake.terminated, [])
        self.api.token = "t" * 43                                  # lock holder gone, but the API answers
        self.fake.listener[self.api.port] = game.pid
        problems = launcher.preflight(self.P, "smoke")
        self.assertIn("run %s is live" % run_dir.name, problems)
        self.assertEqual(self.fake.terminated, [])
        self.assertEqual(self.limits, [2])                         # it is asked once, and has 2 s to answer

    def test_preflight_ends_stale_owned_game(self):
        run_dir, game = self.earlier_run()
        self.api.stop()                                            # nothing answers on the port
        problems = launcher.preflight(self.P, "smoke")
        self.assertEqual(self.fake.terminated, [game.pid])
        self.assertEqual(self.fake.terminate_expects[0].run_id, run_dir.name)
        self.assertEqual(self.api.calls, [])
        # review #5: the ended run is collected (stop.json, save check) before any new baseline, and this
        # launch waits for the next preflight
        stop = jsonio.read(run_dir / "stop.json")
        self.assertEqual((stop["exit"], stop["failure"]), ("terminated", "stale game"))
        self.assertTrue(self.verify.called)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("run %s's game was stale and was ended" % run_dir.name, problems[0])
        self.assertEqual(launcher.preflight(self.P, "smoke"), [], "the next preflight is clear")

    def test_a_launch_that_ended_a_stale_game_hands_on_its_stop_record(self):
        run_dir, _ = self.earlier_run()
        self.api.stop()
        with self.assertRaises(launcher.LaunchError) as cm:
            launcher.launch(self.P, "smoke")
        self.assertIn("Launch again once you've read it", str(cm.exception))
        self.assertEqual(cm.exception.stop, jsonio.read(run_dir / "stop.json"))

    def test_doctor_never_ends_a_stale_game(self):
        run_dir, game = self.earlier_run()
        self.api.stop()
        self.assertIn("run %s is live" % run_dir.name, launcher.preflight(self.P, "smoke", end_stale=False))
        self.assertEqual(self.fake.terminated, [])

    def test_a_held_game_is_never_ended_as_a_stale_one(self):
        """Only rp stop --yes ends it, also when its watcher is gone and its API gives no answer (#247)."""
        run_dir, game = self.earlier_run()
        self.api.stop()
        jsonio.write_atomic(run_dir / "held.json", {"leaseId": "L1", "steamChanged": ["a"], "since": "t"})
        problems = launcher.preflight(self.P, "smoke")
        self.assertEqual(self.fake.terminated, [])
        self.assertTrue(game.alive and (run_dir / "held.json").exists())
        self.assertIn(launcher.held_text(run_dir.name), problems)
        self.assertIn("run %s is live" % run_dir.name, problems)

    def test_stale_rule_refuses_a_mismatched_game(self):
        run_dir, game = self.earlier_run()
        self.api.stop()
        game.created += 1                                          # another start time than run.json's
        self.assertIn("Risk of Rain 2 is already running", launcher.preflight(self.P, "smoke"))
        self.assertEqual(self.fake.terminated, [])


class AttachStopTests(HostTestCase):
    def test_attach_rechecks_pid_and_takes_lease(self):
        handle = self.launch()
        handle.keeper.stop()
        calls = len(self.api.calls)
        real = self.fake.table[handle.pid]
        self.fake.table[handle.pid] = FakeProc(handle.pid, real.exe, self.root / "other.exe", real.cmdline,
                                               created=real.created)
        with self.assertRaises(launcher.LaunchError):
            launcher.attach(self.P, handle.run_id)
        self.fake.table[handle.pid] = FakeProc(handle.pid, real.exe, real.image, real.cmdline, created=real.created + 1)
        with self.assertRaises(launcher.LaunchError):
            launcher.attach(self.P, handle.run_id)
        self.assertEqual(len(self.api.calls), calls)
        self.fake.table[handle.pid] = real
        again = launcher.attach(self.P, handle.run_id)
        self.handles.append(again)
        self.assertIsNotNone(again.keeper.lease_id)
        self.assertEqual(again.pid, handle.pid)
        with mock.patch.object(launcher, "LEASE_WAIT_S", 0), self.assertRaises(launcher.LaunchError) as cm:
            launcher.attach(self.P, handle.run_id)
        self.assertIn("couldn't take run %s's lease" % handle.run_id, str(cm.exception), "somebody else drives it")
        newest = launcher.attach(self.P, lease=False)
        self.assertEqual((newest.run_id, newest.keeper), (handle.run_id, None))

    def test_calls_are_logged_in_the_run_folder(self):
        handle = self.launch()
        self.api.on_call["state.get"] = lambda args: {}
        handle.client.call("state.get", {"detail": "brief"})
        again = launcher.attach(self.P, handle.run_id, lease=False)
        again.client.call("state.get", {})
        path = handle.run_dir / "calls.jsonl"
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(line["command"], line["args"], line["by"]) for line in lines],
                         [("state.get", ["detail"], "rp"), ("state.get", [], "rp")])
        self.assertNotIn(self.api.token, path.read_text(encoding="utf-8"))

    def test_a_run_is_reached_without_a_log_of_its_calls(self):
        """A path the bridge may not write to costs the log, not the way to stop the game."""
        handle = self.launch()
        self.api.on_call["state.get"] = lambda args: {}
        real = launcher.config.assert_writable

        def refuse(paths, path):
            if Path(path).name == "calls.jsonl":
                raise launcher.config.UnsafePathError("no")
            return real(paths, path)
        with mock.patch.object(launcher.config, "assert_writable", refuse):
            again = launcher.attach(self.P, handle.run_id, lease=False)
        self.assertEqual(again.client.call("state.get", {}), {})
        self.assertFalse((handle.run_dir / "calls.jsonl").exists())

    def test_stop_quits_and_collects(self):
        handle = self.launch()
        result = launcher.stop(self.P, handle)
        self.assertTrue(self.api.quit_requested)
        self.assertEqual(result["exit"], {"reason": "quit-requested", "code": 0})
        self.assertEqual(self.fake.terminated, [])
        self.assertTrue((handle.run_dir / "stop.json").exists())
        self.assertIsNone(lab.lock_info(self.P))
        # the watcher reads this to tell a game rp stop is ending from a crash (M2 review)
        self.assertEqual(jsonio.read(handle.run_dir / "stopping.json"), {"by": "rp stop"})

    def test_stop_hands_back_what_the_watcher_added_before_it_let_go(self):
        """stop.json is there before the collect is over, and what fails after it is added to the file."""
        def let_go(paths, run_id):
            path = handle.run_dir / "stop.json"
            jsonio.write_atomic(path, dict(jsonio.read(path), collectError="RuntimeError"))
        handle = self.launch()
        with mock.patch.object(launcher, "_wait_let_go", let_go):
            result = launcher.stop(self.P, handle)
        self.assertEqual(result.get("collectError"), "RuntimeError")

    def let_go_after(self, seconds):
        """The watcher lets go of the lab this long after it wrote stop.json (None: never). Live it takes about
        50 ms; the fake one does both in one step."""
        real = watch.Run._release

        def release(run):
            run.done = True                                        # collected: there is nothing left to do but let go
            if seconds is None:
                return
            due = self.clock.monotonic() + seconds

            def let_go():
                if self.clock.monotonic() >= due:
                    self.clock.remove(let_go)
                    real(run)
            self.clock.add(let_go)
        self._patch(watch.Run, "_release", release)

    def test_stop_waits_until_the_watcher_has_let_go_of_the_lab(self):
        """stop.json is there a moment before the lock is gone, and a launch in that moment was refused."""
        self.let_go_after(2.0)
        handle = self.launch()
        result = launcher.stop(self.P, handle)
        self.assertEqual(result["exit"], {"reason": "quit-requested", "code": 0})
        self.assertIsNone(lab.lock_info(self.P), "the next launch would be refused")
        self.assertEqual(launcher.preflight(self.P, "smoke"), [])

    def test_stop_gives_up_on_a_lock_that_stays(self):
        self.let_go_after(None)
        handle = self.launch()
        self.addCleanup(lambda: self.watchers[0].lock.release())
        before = self.clock.monotonic()
        result = launcher.stop(self.P, handle)
        waited = self.clock.monotonic() - before
        self.assertEqual(result["exit"], {"reason": "quit-requested", "code": 0})
        self.assertIs(lab.lock_info(self.P)["alive"], True)
        self.assertGreaterEqual(waited, launcher.UNLOCK_WAIT_S)
        self.assertLess(waited, launcher.UNLOCK_WAIT_S + 5)

    def test_stop_does_not_wait_for_a_watcher_that_keeps_the_lab_on_purpose(self):
        """After a failure the watcher holds the lab until Steam has settled: 5 minutes, not a moment."""
        handle = self.launch()
        self.watchers[0].failure = "the game ended without an exit record (a crash or a kill)"
        before = self.clock.monotonic()
        result = launcher.stop(self.P, handle)
        self.assertIn("crash", result["failure"])
        self.assertIs(lab.lock_info(self.P)["alive"], True)
        self.assertLess(self.clock.monotonic() - before, 5)

    def test_a_game_that_closes_slowly_is_waited_for(self):
        """Issue 73: on a busy PC the process lived two minutes past its exit record. Only the watcher, which waits
        for the process, can make the whole save check; the stop made its own half of one and called it a change.
        The watcher also waits for the crash handler, so its check comes some seconds after the game is gone."""
        handle = self.launch()
        exe = self.P.game_dir / "UnityCrashHandler64.exe"
        crash = self.fake.spawn(exe.name, exe, '"%s" --attach %d 0x1234' % (exe, handle.pid), ppid=handle.pid)
        self.script.close_s = 150
        said = []
        result = launcher.stop(self.P, handle, say=said.append)
        self.clock.advance(launcher.CHILD_GRACE_S + 5)             # time for a second check, if there were one
        self.assertEqual(self.fake.terminated, [crash.pid], "the game goes by itself; its crash handler stayed too long")
        self.assertEqual(result["exit"], {"reason": "quit-requested", "code": 0})
        self.assertNotIn("closing", result)
        self.assertEqual(self.verify.call_count, 1, "only the watcher made the save check")
        self.assertFalse((handle.run_dir / "terminated.json").exists())
        self.assertIsNone(lab.lock_info(self.P))
        self.assertEqual(said[:2], ["the game is still closing (15 s)", "the game is still closing (30 s)"])

    def test_a_game_still_closing_at_the_limit_has_no_verdict_yet(self):
        handle = self.launch()
        self.script.close_s = launcher.CLOSE_WAIT_S + 60
        result = launcher.stop(self.P, handle)
        self.assertIs(result["closing"], True)
        self.assertEqual(result["exit"], {"reason": "quit-requested", "code": 0})
        self.assertFalse((handle.run_dir / "stop.json").exists(), "the watcher writes it once the game is gone")
        self.assertFalse(launcher.unchanged(result.get("diff")))
        text = launcher.failure_text("run %s is collected" % handle.run_id, result, handle.run_id)
        self.assertIn("not known yet", text)
        self.assertNotIn("is collected", text)
        self.assertNotIn("Your saves and settings", text)
        self.clock.advance(90)
        self.assertEqual(jsonio.read(handle.run_dir / "stop.json")["exit"]["reason"], "quit-requested")
        self.assertIsNone(lab.lock_info(self.P))

    def test_attach_says_that_a_closing_game_is_closing(self):
        """Its listener is gone by then, and nobody else holds the port."""
        handle = self.launch()
        self.script.close_s = launcher.CLOSE_WAIT_S + 60
        launcher.stop(self.P, handle)
        self.fake.listener.clear()
        with self.assertRaises(launcher.LaunchError) as cm:
            launcher.attach(self.P)
        self.assertIn("still closing", str(cm.exception))
        self.assertNotIn("another program", str(cm.exception))

    def test_attach_says_when_nobody_listens(self):
        handle = self.launch()
        self.fake.listener.clear()
        with self.assertRaises(launcher.LaunchError) as cm:
            launcher.attach(self.P, handle.run_id)
        self.assertIn("doesn't listen on its API port", str(cm.exception))

    def test_a_slow_game_without_a_watcher_is_collected_by_the_stop(self):
        """Only a live watcher can make the save check later, so without one nothing may promise it. The check made
        here names the process that was still there."""
        handle = self.launch()
        self.clock.remove(self.watchers[0].step)
        self.watchers[0].lock.release()
        self.script.close_s = launcher.CLOSE_WAIT_S + 60
        result = launcher.stop(self.P, handle)
        self.assertNotIn("closing", result)
        self.assertEqual(self.verify.call_count, 1)
        self.assertTrue((handle.run_dir / "stop.json").exists())
        self.assertIn("the game's process was still there", result["failure"])

    def test_a_game_that_cant_be_ended_is_still_running(self):
        """No exit record and no ended process: nothing shows that the run is over."""
        handle = self.launch()
        self.script.quit_exit_s = 10_000
        self.fake.table[handle.pid].closing = True                 # Windows refuses to end it
        result = launcher.stop(self.P, handle)
        self.assertIs(result.get("running"), True)
        self.assertNotIn("closing", result)
        self.assertFalse(launcher.unchanged(result.get("diff")))
        text = "\n".join((launcher.exit_text(result),
                          launcher.failure_text("run %s is collected" % handle.run_id, result, handle.run_id)))
        self.assertIn("still running", text)
        for word in ("is collected", "the game ended", "has ended", "didn't change"):
            self.assertNotIn(word, text)
        self.assertFalse((handle.run_dir / "stop.json").exists())

    def test_a_closing_game_gets_a_minute_before_it_is_ended(self):
        handle = self.launch()
        self.script.close_s = 30
        real = self.script.exit

        def slow(*args, **kw):
            real(*args, **kw)
            self.script.proc.closing = False                       # it could be ended, and needs no help

        self.script.exit = slow
        result = launcher.stop(self.P, handle)
        self.assertEqual(self.fake.terminated, [])
        self.assertEqual(result["exit"], {"reason": "quit-requested", "code": 0})

    def test_a_game_that_hangs_after_its_exit_record_is_ended(self):
        handle = self.launch()
        self.script.close_s = 10_000
        real = self.script.exit

        def hang(*args, **kw):
            real(*args, **kw)
            self.script.proc.closing = False                       # it never got to ending itself

        self.script.exit = hang
        result = launcher.stop(self.P, handle)
        self.assertEqual(self.fake.terminated, [handle.pid])
        self.assertEqual(result["exit"], "terminated")
        self.assertNotIn("closing", result)

    def change_remote(self):
        target = self.P.remote_dir / "UserProfiles" / (fixtures.HIS_GUID + ".xml")
        target.write_bytes(fixtures.HIS_XML + b"<!-- changed -->")

    def test_stop_pauses_on_steam_change(self):
        handle = self.launch()
        self.api.on_call["input.release"] = lambda args: {}
        self.api.on_call["time.scale"] = lambda args: {"timeScale": args.get("value")}
        self.change_remote()
        result = launcher.stop(self.P, handle)
        self.assertTrue(result["steam_changed"])
        self.assertTrue(result["paused"])
        bodies = [c["body"] for c in self.api.calls if c["path"] == "/v1/call"]
        self.assertEqual([(b["command"], b["args"]) for b in bodies], [("input.release", {}), ("time.scale", {"value": 0})])
        self.assertFalse(self.api.quit_requested)
        self.assertEqual(self.fake.terminated, [])
        held = jsonio.read(handle.run_dir / "held.json")
        self.assertEqual((held["leaseId"], self.api._live_lease()["id"]), (handle.keeper.lease_id,) * 2, "it lives on")
        self.assertIn("since", held)
        self.assertIn("run %s is held" % handle.run_id, " ".join(launcher.preflight(self.P, "smoke")))
        self.assertFalse((handle.run_dir / "stopping.json").exists(), "a held run isn't being ended")

    def test_stop_unpaused_when_time_scale_missing(self):
        handle = self.launch()
        self.api.on_call["input.release"] = lambda args: {}
        self.change_remote()
        result = launcher.stop(self.P, handle)
        self.assertEqual((bool(result["steam_changed"]), result["paused"]), (True, False))

    def test_stop_holds_when_pausing_fails(self):
        handle = self.launch()

        def stalled(args):
            raise GameError("unavailable", 503, "the game is stalled: no frame for over 3 s", retryable=True)

        self.api.on_call["input.release"] = stalled
        self.api.on_call["time.scale"] = stalled
        self.change_remote()
        result = launcher.stop(self.P, handle)
        self.assertEqual((bool(result["steam_changed"]), result["paused"], result["held"]), (True, False, True))
        self.assertTrue((handle.run_dir / "held.json").exists())
        self.assertFalse(self.api.quit_requested)
        self.assertEqual(self.fake.terminated, [])

    def test_stop_holds_when_the_steam_check_fails(self):
        handle = self.launch()
        self.api.on_call["input.release"] = lambda args: {}
        self.api.on_call["time.scale"] = lambda args: {"timeScale": args.get("value")}

        def broken(paths, run_dir):
            raise PermissionError("remotecache.vdf is being rewritten")

        with mock.patch.object(baseline, "steam_check", broken):
            result = launcher.stop(self.P, handle)
        self.assertTrue(result["held"])
        self.assertIn("remotecache.vdf is being rewritten", result["steam_error"])
        held = jsonio.read(handle.run_dir / "held.json")
        self.assertIn("remotecache.vdf is being rewritten", held["steamCheckError"])
        self.assertFalse(self.api.quit_requested)

    def test_held_run_ends_on_yes(self):
        handle = self.launch()
        self.api.on_call["input.release"] = lambda args: {}
        self.change_remote()
        launcher.stop(self.P, handle)
        lease_id = jsonio.read(handle.run_dir / "held.json")["leaseId"]
        self.clock.advance(5)                                       # the watcher renews the held lease meanwhile
        self.assertTrue(any(c["body"].get("op") == "renew" and c["body"].get("leaseId") == lease_id
                            for c in self.api.calls if c["path"] == "/v1/lease"))
        with self.assertRaises(launcher.LaunchError):
            launcher.attach(self.P, handle.run_id)                 # a held run can't be attached with the lease
        yes = launcher.attach(self.P, handle.run_id, lease=False)
        result = launcher.stop(self.P, yes, yes=True)
        self.assertEqual(result["exit"]["reason"], "quit-requested")
        self.assertFalse((handle.run_dir / "held.json").exists())
        self.assertIsNone(lab.lock_info(self.P))


    # M2 review (saves-files-4): --yes answers a hold. On a run nobody held it must not skip the Steam check.
    def test_yes_on_a_run_that_isnt_held_still_checks_steam_first(self):
        handle = self.launch()
        handle.close()                                              # the launch's own lease is gone
        self.change_remote()
        yes = launcher.attach(self.P, handle.run_id, lease=False)
        result = launcher.stop(self.P, yes, yes=True)
        self.assertTrue(result.get("held"), result)
        self.assertTrue(result["steam_changed"])
        self.assertFalse(result["paused"], "no lease, so nothing could pause it")
        self.assertFalse(self.api.quit_requested)
        self.assertEqual(self.fake.terminated, [])
        self.assertIsNone(jsonio.read(handle.run_dir / "held.json")["leaseId"])
        self.clock.advance(5)                                       # the watcher takes one: the orphan exit counts too
        self.assertNotIn("renew_failed", self.kinds(handle.run_dir))
        self.assertIsNotNone(self.api._live_lease(), "nobody has the lease: the game ends itself without his answer")
        self.assertEqual(self.api._live_lease()["id"], jsonio.read(handle.run_dir / "held.json")["leaseId"])
        again = launcher.attach(self.P, handle.run_id, lease=False)
        result = launcher.stop(self.P, again, yes=True)             # now it answers the hold
        self.assertEqual(result["exit"]["reason"], "quit-requested")
        self.assertIsNone(lab.lock_info(self.P))

    def test_a_lapsed_lease_is_taken_again_but_never_on_a_held_run(self):
        handle = self.launch()
        handle.keeper.period_s, first = 0.05, handle.keeper.lease_id
        self.api.lapse()
        deadline = time.monotonic() + 6
        while handle.keeper.lease_id == first and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertNotEqual(handle.keeper.lease_id, first, "a driver that lives on has no lease: the game ends itself")
        self.assertEqual(self.api._live_lease()["id"], handle.keeper.lease_id)
        jsonio.write_atomic(handle.run_dir / "held.json", {"leaseId": None, "owner": None})
        self.api.lapse()
        time.sleep(0.5)
        self.assertIsNone(self.api._live_lease(), "a held run was taken from its watcher")

    def test_yes_quits_with_the_lease_the_watcher_took_for_the_hold(self):
        handle = self.launch()
        handle.close()
        self.change_remote()
        launcher.stop(self.P, launcher.attach(self.P, handle.run_id, lease=False), yes=True)     # held, without a lease
        again, start = launcher.attach(self.P, handle.run_id, lease=False), client.LeaseKeeper.start

        def second(keeper, wait_s=0):
            self.clock.advance(2)                                   # the watcher was faster
            return start(keeper)

        with mock.patch.object(client.LeaseKeeper, "start", second):
            result = launcher.stop(self.P, again, yes=True)
        self.assertEqual(self.fake.terminated, [], "ended by force: rp stop had no lease to quit with")
        self.assertEqual(result["exit"]["reason"], "quit-requested")

    def stays_held(self, pauses):
        handle = self.launch()
        if pauses:
            self.api.on_call.update({"input.release": lambda args: {}, "time.scale": lambda args: {}})
        yes = launcher.attach(self.P, handle.run_id, lease=False)
        with mock.patch.object(baseline, "steam_check", side_effect=PermissionError("it is being rewritten")):
            self.assertTrue(launcher.stop(self.P, yes, yes=True)["held"])
        since = jsonio.read(handle.run_dir / "held.json")["since"]
        self.clock.advance(3)
        result = launcher.stop(self.P, handle)
        self.assertEqual((result.get("held"), result.get("paused"), result.get("unwatched")), (True, pauses, False))
        self.assertIn("it is being rewritten", result["steam_error"])
        if pauses:
            self.assertEqual(self.api._live_lease()["id"], handle.keeper.lease_id, "no moment without a lease")
        self.assertFalse(self.api.quit_requested)
        self.assertEqual(self.fake.terminated, [])
        self.clock.advance(5)
        held = jsonio.read(handle.run_dir / "held.json")
        self.assertEqual((held["since"], held["leaseId"]), (since, self.api._live_lease()["id"]),
                         "the watcher keeps the lease now")
        result = launcher.stop(self.P, launcher.attach(self.P, handle.run_id, lease=False), yes=True)
        self.assertEqual(result["exit"]["reason"], "quit-requested")

    # rp stop --yes on a run nobody held looks at Steam's file first, and can hold it while a play has the game. The
    # play's own stop finds nothing the next moment, and that isn't his answer (#247).
    def test_a_run_held_from_another_window_stays_held(self):
        self.stays_held(pauses=True)

    def test_a_run_held_from_another_window_goes_to_its_watcher_unpaused_too(self):
        self.stays_held(pauses=False)

    def test_a_run_held_for_a_refused_lease_keeps_the_one_its_watcher_took(self):
        handle = self.launch()
        self.api.on_call.update({"input.release": lambda args: {}, "time.scale": lambda args: {}})
        yes = launcher.attach(self.P, handle.run_id, lease=False)
        with mock.patch.object(baseline, "steam_check", return_value=["remote/x"]):
            self.assertTrue(launcher.stop(self.P, yes, yes=True)["held"])
        self.api.lapse()                                            # the play was busy for too long
        self.clock.advance(5)
        its = self.api._live_lease()["id"]
        self.assertNotEqual(its, handle.keeper.lease_id)
        result = launcher.stop(self.P, handle)
        self.assertEqual((result["held"], result["steam_changed"], result["paused"]), (True, ["remote/x"], False))
        self.assertEqual((jsonio.read(handle.run_dir / "held.json")["leaseId"], self.api._live_lease()["id"]), (its, its))

    def test_a_hold_whose_record_cannot_be_read_is_one(self):
        handle = self.launch()
        fixtures.put(handle.run_dir / "held.json", b"{")
        result = launcher.stop(self.P, handle)
        self.assertTrue(result["held"])
        self.assertIn("held.json", result["steam_error"])
        self.assertFalse(self.api.quit_requested or self.fake.terminated)
        self.api.lapse()
        self.clock.advance(5)
        self.assertEqual(jsonio.read(handle.run_dir / "held.json")["leaseId"], self.api._live_lease()["id"],
                         "its watcher can't keep a hold it can't read")

    def test_a_hold_says_when_no_watcher_will_keep_it(self):         # M2 review: protocol-seams-2
        handle = self.launch()
        self.api.on_call["input.release"] = lambda args: {}
        self.change_remote()
        with mock.patch.object(launcher, "_watcher_alive", lambda paths, run_id: False):
            result = launcher.stop(self.P, handle)
        self.assertTrue(result["held"])
        self.assertIs(result["unwatched"], True)

    def test_a_watched_hold_isnt_flagged(self):
        handle = self.launch()
        self.api.on_call["input.release"] = lambda args: {}
        self.change_remote()
        self.assertIs(launcher.stop(self.P, handle)["unwatched"], False)

    def test_yes_on_a_run_that_isnt_held_quits_when_steam_is_unchanged(self):
        handle = self.launch()
        handle.close()
        yes = launcher.attach(self.P, handle.run_id, lease=False)
        result = launcher.stop(self.P, yes, yes=True)
        self.assertEqual(result["exit"]["reason"], "quit-requested")
        self.assertFalse((handle.run_dir / "held.json").exists())


class CollectTests(HostTestCase):
    def dead_run(self):
        run_dir = self.new_run()
        run = jsonio.read(run_dir / "run.json")
        run.update(pid=4242, pidCreated=filetime(self.clock.time() - 60))
        jsonio.write_atomic(run_dir / "run.json", run)
        return run_dir

    def assert_waits_for_a_slow_registry_check(self, collect):
        """On a full PC regwatch needs up to 40 s after the game is gone; without it the registry part is missing."""
        run_dir = self.dead_run()
        checker = self.fake.spawn("python.exe", self.P.python_exe)
        run = jsonio.read(run_dir / "run.json")
        run["regwatch"] = {"pid": checker.pid, "created": checker.created}
        jsonio.write_atomic(run_dir / "run.json", run)
        due = self.clock.monotonic() + 40

        def finish():
            if self.clock.monotonic() >= due:
                checker.alive = False
        self.clock.add(finish)

        def wait(handle, ms):
            end = self.clock.monotonic() + ms / 1000
            while handle.proc.alive and self.clock.monotonic() < end:
                self.clock.advance(0.25)
            return not handle.proc.alive
        self._patch(FakeHandle, "wait", wait)
        there = []
        self.verify.side_effect = lambda *a, **kw: there.append(checker.alive) or mock.DEFAULT
        collect(run_dir.name)
        self.assertEqual(there, [False], "the save check came before the registry check was done")

    def test_collect_waits_for_a_slow_registry_check(self):
        self.assert_waits_for_a_slow_registry_check(lambda run_id: launcher.collect(self.P, run_id))

    def test_the_save_check_after_a_failed_collect_waits_for_it_too(self):
        self.assert_waits_for_a_slow_registry_check(
            lambda run_id: launcher.collect_failed(self.P, run_id, RuntimeError("boom")))

    def test_stop_when_process_died(self):                  # Review Focus 2
        run_dir = self.dead_run()
        result = launcher.collect(self.P, run_dir.name)
        self.assertEqual(result["exit"], "gone")
        self.assertTrue(self.verify.called)
        self.assertEqual(jsonio.read(run_dir / "stop.json")["exit"], "gone")

    # What a run left can be locked (a virus scanner), gone, or too much for a full disk. That must never cost the save
    # check: it was skipped without a word when the log couldn't be copied.
    def left_behind(self):
        """A dead run with a log in its profile and a crash folder from its time."""
        run_dir = self.dead_run()
        log = profile_dir(self.P, "smoke") / "BepInEx" / "LogOutput.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("[Info   : BepInEx] Chainloader started", encoding="utf-8")
        crash = self.P.crash_dir / "Crash_1"
        crash.mkdir(parents=True, exist_ok=True)
        (crash / "error.log").write_text("access violation", encoding="utf-8")
        return run_dir

    def assert_saves_checked(self, run_dir):
        self.assertTrue(self.verify.called, "the saves weren't checked")
        stop = jsonio.read(run_dir / "stop.json")
        self.assertNotIn("error", stop["diff"])
        return stop

    def test_a_log_that_cannot_be_copied_does_not_cost_the_save_check(self):
        run_dir = self.left_behind()
        with mock.patch.object(launcher.shutil, "copyfile", side_effect=PermissionError(13, "Permission denied")):
            launcher.collect(self.P, run_dir.name)
        stop = self.assert_saves_checked(run_dir)
        self.assertEqual(stop["notCollected"], [{"what": "LogOutput.log", "error": "Permission denied"}])
        self.assertNotIn("logOutput", stop["logs"])
        self.assertEqual(stop["crashes"], ["Crash_1"], "the rest is still gathered")

    def test_a_crash_folder_that_cannot_be_copied_is_still_named(self):
        run_dir = self.left_behind()
        with mock.patch.object(launcher.shutil, "copytree", side_effect=launcher.shutil.Error([("a", "b", "locked")])):
            launcher.collect(self.P, run_dir.name)
        stop = self.assert_saves_checked(run_dir)
        self.assertEqual(stop["crashes"], ["Crash_1"], "a crash that couldn't be copied reads as no crash")
        self.assertEqual([n["what"] for n in stop["notCollected"]], ["crashes/Crash_1"])

    def test_a_steam_log_that_cannot_be_read_does_not_cost_the_save_check(self):
        run_dir = self.left_behind()
        with mock.patch.object(launcher, "_steam_removed", side_effect=PermissionError(13, "Permission denied")):
            launcher.collect(self.P, run_dir.name)
        stop = self.assert_saves_checked(run_dir)
        self.assertIsNone(stop["steamRemoved"], "not known isn't the same as no")
        self.assertEqual([n["what"] for n in stop["notCollected"]], ["Steam's process log"])

    def test_a_run_that_was_gathered_whole_names_nothing_missing(self):
        run_dir = self.left_behind()
        self.assertNotIn("notCollected", launcher.collect(self.P, run_dir.name))

    def test_a_registry_checker_that_cannot_be_asked_does_not_cost_the_save_check(self):
        run_dir = self.left_behind()
        run = jsonio.read(run_dir / "run.json")
        jsonio.write_atomic(run_dir / "run.json", dict(run, regwatch={"pid": 4321, "created": 5}))
        for collect in (lambda: launcher.collect(self.P, run_dir.name),
                        lambda: launcher.collect_failed(self.P, run_dir.name, RuntimeError("boom"))):
            self.verify.reset_mock()
            (run_dir / "stop.json").unlink(missing_ok=True)
            with mock.patch.object(launcher.procs, "is_running", side_effect=procs.ProcError("access denied")):
                collect()
            self.assert_saves_checked(run_dir)

    # What the watcher writes when collect itself failed.
    def failed(self, error=None, **kw):
        run_dir = self.left_behind()
        for name, record in kw.pop("files", {}).items():
            jsonio.write_atomic(run_dir / (name + ".json"), record)
        launcher.collect_failed(self.P, run_dir.name, error or RuntimeError("boom"), **kw)
        return run_dir, jsonio.read(run_dir / "stop.json")

    def test_the_record_of_a_failed_collect_names_no_path(self):
        path = r"C:\Users\someone\AppData\Player.log"
        self.verify.side_effect = PermissionError(13, "Permission denied", path)
        _, stop = self.failed(PermissionError(13, "Permission denied", path))
        self.assertEqual(stop["collectError"], "PermissionError: Permission denied")
        self.assertEqual(stop["diff"], {"error": "PermissionError: Permission denied"})
        _, stop = self.failed(RuntimeError("can't read " + path))
        self.assertNotIn("someone", str(stop))

    def test_a_keep_mark_that_cannot_be_written_does_not_cost_the_save_check(self):
        with mock.patch.object(launcher, "mark_keep", side_effect=PermissionError(13, "Permission denied")):
            run_dir, stop = self.failed()
        self.assert_saves_checked(run_dir)
        self.assertEqual([n["what"] for n in stop["notCollected"]], ["the keep mark"])

    def test_a_failed_collect_still_knows_how_the_game_ended(self):
        _, stop = self.failed(files={"exit": {"reason": "quit-requested", "code": 0}, "terminated": {"by": "stop"}})
        self.assertEqual(stop["exit"], "terminated")
        _, stop = self.failed(files={"exit": {"reason": "orphan", "code": 0}})
        self.assertEqual(stop["exit"], {"reason": "orphan", "code": 0})

    def test_a_failed_collect_finishes_the_result_sets_of_a_kept_game(self):
        """With a stop.json there, nothing else would: their verdict stayed open for good."""
        kept = {"state": "title", "sets": [{"set_id": "s", "variant": "default"}], "runs": 1}
        with mock.patch("runpilot.rounds.finalize_kept") as finalize:
            run_dir, stop = self.failed(files={"kept": kept, "held": {"steamChanged": ["remote/a"]}})
        self.assertEqual(finalize.call_args.args[1:3], (run_dir.name, kept))
        self.assertEqual((stop["keptSets"], stop["keptWhenEnded"]["state"]), (kept["sets"], "title"))
        self.assertEqual(stop["heldWhenEnded"], {"steamChanged": ["remote/a"]})
        self.assertFalse((run_dir / "kept.json").exists() or (run_dir / "held.json").exists())

    def test_a_kept_record_that_cannot_be_removed_leaves_no_result_set_open(self):
        run_dir = self.left_behind()
        kept = {"state": "title", "sets": [{"set_id": "s", "variant": "default"}], "runs": 1}
        jsonio.write_atomic(run_dir / "kept.json", kept)
        with mock.patch.object(launcher.fsutil, "unlink", side_effect=PermissionError(13, "Permission denied")), \
                mock.patch("runpilot.rounds.finalize_kept") as finalize, self.assertRaises(PermissionError):
            launcher.collect(self.P, run_dir.name)
        self.assertEqual(finalize.call_args.args[1:3], (run_dir.name, kept))

    def test_result_sets_that_could_not_be_finished_get_a_second_try(self):
        """collect had written stop.json by then, and nothing looks at a kept run again once that is there."""
        kept = {"state": "title", "sets": [{"set_id": "s", "variant": "default"}], "runs": 1}
        with mock.patch("runpilot.rounds.finalize_kept") as finalize:
            run_dir, stop = self.failed(files={"stop": {"diff": dict(self.CLEAN), "keptSets": kept["sets"]}})
        self.assertEqual(finalize.call_args.args[1:3], (run_dir.name, {"sets": kept["sets"]}))
        self.assertEqual(finalize.call_args.args[3]["collectError"], "RuntimeError")

    def test_what_the_run_was_asked_to_collect_is_missing_after_a_failed_collect(self):
        run_dir = self.left_behind()
        jsonio.write_atomic(run_dir / "run.json", dict(jsonio.read(run_dir / "run.json"), collect=["config/x.cfg"]))
        launcher.collect_failed(self.P, run_dir.name, RuntimeError("boom"))
        stop = jsonio.read(run_dir / "stop.json")
        self.assertEqual((stop["collectedFiles"], stop["collectMissing"]), ([], ["config/x.cfg"]))

    def test_a_failure_the_stop_record_does_not_know_yet_is_added(self):
        """Without it rp status wouldn't say that the check after Steam settles is still to come."""
        _, stop = self.failed(files={"stop": {"diff": dict(self.CLEAN), "exit": "gone"}}, failure="a crash")
        self.assertEqual((stop["failure"], stop["collectError"]), ("a crash", "RuntimeError"))
        _, stop = self.failed(files={"stop": {"diff": dict(self.CLEAN), "failure": "first"}}, failure="second")
        self.assertEqual(stop["failure"], "first")

    def test_every_text_about_a_stop_names_what_was_not_collected(self):
        stop = {"diff": dict(self.CLEAN), "notCollected": [{"what": "crashes/Crash_1", "error": "Permission denied"}],
                "collectError": "RuntimeError"}
        text = launcher.failure_text("run X is collected", stop, "X")
        self.assertIn("Not collected: crashes/Crash_1 (Permission denied)", text)
        self.assertIn("Collecting the run failed: RuntimeError", text)
        self.assertNotIn("ollect", launcher.failure_text("run X ended", {"diff": dict(self.CLEAN)}, "X"))

    def test_ended_report_names_what_was_not_collected(self):
        run_dir = self.collected_run(notCollected=[{"what": "LogOutput.log", "error": "Permission denied"}])
        text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertIn("Not collected: LogOutput.log (Permission denied)", text)
        self.assertTrue(ok, "the saves were checked, and that is what ok is about")

    def test_ended_report_is_not_ok_when_the_collecting_failed(self):
        run_dir = self.collected_run(collectError="RuntimeError: boom")
        text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertIn("RuntimeError: boom", text)
        self.assertFalse(ok)

    def guard_exit_file(self, at):
        """The guard's record of a kill made before it had claimed the run: it goes into the lab profile."""
        path = profile_dir(self.P, "smoke") / "runpilot-guard-exit.json"
        utc = datetime.utcfromtimestamp(at).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        jsonio.write_atomic(path, {"reason": "guard:the session file is missing", "code": 1, "frame": -1, "utc": utc})
        return path

    def test_collect_reads_the_guards_early_exit_record(self):
        run_dir = self.dead_run()
        self.guard_exit_file(self.clock.time() + 5)
        result = launcher.collect(self.P, run_dir.name)
        self.assertEqual(result["exit"], {"reason": "guard:the session file is missing", "code": 1, "early": True})
        text, _ = launcher.ended_report(self.P, run_dir.name)
        self.assertIn("ended: guard:the session file is missing", text)

    def test_collect_ignores_an_early_exit_record_of_an_earlier_run(self):
        self.guard_exit_file(self.clock.time() - 3600)
        run_dir = self.dead_run()
        self.assertEqual(launcher.collect(self.P, run_dir.name)["exit"], "gone")

    def test_collect_ignores_an_early_exit_record_of_a_later_run(self):
        # An earlier run was never collected; the profile's next launch is the one the guard ended early.
        old = self.dead_run()
        started = datetime.fromisoformat(jsonio.read(old / "run.json")["created"])
        new = self.new_run("later")
        run = jsonio.read(new / "run.json")
        run.update(pid=4243, pidCreated=filetime(self.clock.time() - 30),
                   created=(started + timedelta(seconds=100)).isoformat(timespec="milliseconds"))
        jsonio.write_atomic(new / "run.json", run)
        self.guard_exit_file(started.timestamp() + 105)
        self.assertEqual(launcher.collect(self.P, old.name)["exit"], "gone")
        self.assertTrue(launcher.collect(self.P, new.name)["exit"]["early"])

    def test_a_run_folders_own_exit_record_wins_over_the_early_one(self):
        run_dir = self.dead_run()
        self.guard_exit_file(self.clock.time() + 5)
        jsonio.write_atomic(run_dir / "exit.json", {"reason": "orphan", "code": 0})
        self.assertEqual(launcher.collect(self.P, run_dir.name)["exit"], {"reason": "orphan", "code": 0})

    # M2 review (saves-files-2 and -3): the save check of a run that ended by itself, and the check after Steam
    # settled, must reach him.
    CLEAN = {"changed": [], "added": [], "removed": [], "steam": [], "guard": [],
             "registry": {"changed": [], "added": [], "removed": [], "lastWriteChanged": False,
                          "unityKeyAppeared": False, "deviceId": "unchanged"}}

    def collected_run(self, **stop):
        run_dir = self.dead_run()
        record = {"runId": run_dir.name, "exit": {"reason": "orphan", "code": 0}, "diff": dict(self.CLEAN)}
        record.update(stop)
        jsonio.write_atomic(run_dir / "stop.json", record)
        return run_dir

    def test_ended_report_gives_the_save_check_of_a_run_that_ended_by_itself(self):
        run_dir = self.collected_run()
        text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertTrue(ok)
        self.assertIn("run %s ended: orphan" % run_dir.name, text)
        self.assertIn(baseline.UNCHANGED, text)

    def test_ended_report_names_a_change_and_isnt_ok(self):
        run_dir = self.collected_run(exit="gone", failure="the game ended without an exit record (a crash or a kill)",
                                     diff=dict(self.CLEAN, changed=["cloud/UserProfiles/x.xml"]))
        text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertFalse(ok)
        self.assertIn("ended: gone", text)
        self.assertIn("a crash or a kill", text)
        self.assertIn("Changed: cloud/UserProfiles/x.xml", text)

    def test_ended_report_shows_a_change_found_after_steam_settled(self):
        run_dir = self.collected_run(failure="the guard didn't run",
                                     diffAfterSettle=dict(self.CLEAN, steam=["remote/UserProfiles/x.xml"]))
        text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertFalse(ok, "the first check was clean, the one after settling wasn't")
        self.assertIn(baseline.UNCHANGED, text)
        self.assertIn("After Steam settled", text)
        self.assertIn("Steam cloud file changed: remote/UserProfiles/x.xml", text)

    def test_ended_report_says_the_settle_check_passed_or_failed(self):
        run_dir = self.collected_run(failure="the guard didn't run", diffAfterSettle=dict(self.CLEAN))
        text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertTrue(ok)
        self.assertIn("After Steam settled: still nothing changed", text)
        run_dir = self.collected_run(failure="the guard didn't run", diffAfterSettle={"error": "the settle check didn't run: X"})
        text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertFalse(ok)
        self.assertIn("the settle check didn't run: X", text)

    def test_ended_report_says_when_the_settle_check_is_still_to_come(self):
        run_dir = self.collected_run(failure="the guard didn't run")
        with mock.patch.object(launcher, "_watcher_alive", lambda paths, run_id: True):
            text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertIn("still to come", text)
        self.assertFalse(ok, "not proven until the settle check has run")
        text, ok = launcher.ended_report(self.P, run_dir.name)       # its watcher is gone: the check never ran
        self.assertIn("never ran", text)
        self.assertFalse(ok)

    def test_ended_report_without_a_run_id_is_the_newest_collected_run(self):
        self.assertIsNone(launcher.ended_report(self.P))
        first = self.collected_run()
        self.clock.advance(2)
        second = self.collected_run()
        self.clock.advance(2)
        self.dead_run()                                              # newer, but never collected
        self.assertNotEqual(first.name, second.name)
        text, _ = launcher.ended_report(self.P)
        self.assertIn("run %s ended" % second.name, text)
        self.assertIsNone(launcher.ended_report(self.P, "20200101-000000-none"))

    def test_ended_report_sends_nobody_to_a_command_that_checks_no_saves(self):
        run_dir = self.collected_run(failure="the guard didn't run")
        self.assertNotIn("rp doctor", launcher.ended_report(self.P, run_dir.name)[0])

    def test_ended_report_misses_no_later_check_of_a_game_without_steam(self):
        """Only Steam can still write after a crash, so there is no second check to wait for."""
        run_dir = self.collected_run(failure="the guard didn't run")
        with mock.patch.object(games.GameSpec, "has_steam", False):
            text, ok = launcher.ended_report(self.P, run_dir.name)
            self.assertNotIn("Steam", text)
            self.assertTrue(ok)
            self.assertIsNone(launcher.last_run_warning(self.P))
            jsonio.write_atomic(run_dir / "stop.json", {"exit": "gone", "failure": "x", "diff": dict(self.CLEAN, added=["a"])})
            self.assertFalse(launcher.ended_report(self.P, run_dir.name)[1])

    # A launch takes a new copy of the saves to compare with, so what the run before it left open has to be said then.
    def assert_warns(self, run_dir, *parts):
        text = launcher.last_run_warning(self.P)
        self.assertIsNotNone(text, "the next launch hides it")
        self.assertTrue(text.startswith(launcher.LAST_RUN + run_dir.name), text)     # by which the MCP server finds it
        for part in parts:
            self.assertIn(part, text)
        return text

    def test_a_run_whose_save_checks_all_ran_and_found_nothing_is_not_named(self):
        self.assertIsNone(launcher.last_run_warning(self.P))
        self.collected_run(diff=dict(self.CLEAN, changed=["remote/a"]))
        self.clock.advance(2)
        self.collected_run()
        self.assertIsNone(launcher.last_run_warning(self.P), "the launch of the clean run has said the one before it")
        self.clock.advance(2)
        self.collected_run(failure="x", diffAfterSettle=dict(self.CLEAN))
        self.assertIsNone(launcher.last_run_warning(self.P))

    def test_each_save_check_that_found_something_or_failed_is_named(self):
        changed, late = dict(self.CLEAN, changed=["remote/a"]), dict(self.CLEAN, changed=["remote/b"])
        for stop, parts in (
                ({"diff": changed}, ["ended: orphan", "Changed: remote/a"]),            # with nobody watching
                ({"diff": {"error": "no manifest"}}, ["The save check failed: no manifest"]),
                ({"failure": "x", "diffAfterSettle": late}, ["Changed: remote/b"]),
                ({"failure": "x", "diffAfterSettle": {"error": "no access"}}, ["no access"]),
                ({"failure": "x"}, ["never ran"]),
                ({"failure": "x", "diff": changed}, ["Changed: remote/a", "never ran"]),
                ({"failure": "x", "diff": changed, "diffAfterSettle": late}, ["Changed: remote/a", "Changed: remote/b"]),
                ({"collectError": "RuntimeError"}, ["RuntimeError"])):
            with self.subTest(stop=stop):
                self.assert_warns(self.collected_run(**stop), *parts)
                self.clock.advance(2)

    def test_a_run_that_nobody_collected_is_named(self):
        run_dir = self.dead_run()
        self.assertTrue(launcher.orphaned_run(self.P, run_dir.name))
        self.assert_warns(run_dir, "never ran", "rp stop %s" % run_dir.name)
        out = io.StringIO()
        with mock.patch.object(baseline, "verify", return_value=dict(self.CLEAN)), \
                mock.patch.object(config, "load", lambda *a, **kw: self.P):
            self.assertEqual(cli.main(["stop", run_dir.name], out=out), 0, out.getvalue())
        text = self.assert_warns(run_dir, "The check after Steam settles never ran")
        self.assertNotIn("rp stop", text, "that check is made now, and nobody can make the later one any more")

    def test_a_crash_that_no_watcher_saw_is_named_as_one(self):
        """Nobody makes its later save check, and only the failure says that there should have been one (#247)."""
        for name, left, failure in ((None, None, "the game ended without an exit record (a crash or a kill)"),
                                    ("exit.json", {"reason": "lobby", "code": 1}, "the game ended itself: lobby"),
                                    ("exit.json", {"reason": "orphan", "code": 0}, None),
                                    ("stopping.json", {"by": "rp stop"}, None), ("terminated.json", {"by": "rp stop"}, None)):
            with self.subTest(name=name, left=left), mock.patch.object(baseline, "verify", return_value=dict(self.CLEAN)):
                run_dir = self.dead_run()
                if name:
                    jsonio.write_atomic(run_dir / name, left)
                self.assertEqual(launcher.collect(self.P, run_dir.name).get("failure"), failure)
                self.assertEqual(jsonio.read(run_dir / "stop.json").get("failure"), failure)
                if failure is None:
                    self.assertIsNone(launcher.last_run_warning(self.P))
                else:
                    self.assert_warns(run_dir, "The check after Steam settles never ran")
                self.clock.advance(2)

    def made(self, name, created, **run):
        """A run folder whose game is gone, made at that time by a clock that may be wrong."""
        run_dir = self.P.lab_root / "runs" / name
        fixtures.put(run_dir / "run.json", json.dumps(dict({
            "runId": name, "profile": self.profile, "created": created, "pid": 4242, "pidCreated": 1, "expect": "ours",
            "token": "t" * 43}, **run)).encode())
        return run_dir

    def test_which_run_is_later_does_not_go_by_the_local_time_in_its_name(self):
        """The hour that comes twice when the clock goes back: the second 1:10 is after 1:50 (#247)."""
        fixtures.put(profile_dir(self.P, self.profile) / "BepInEx" / "LogOutput.log", b"the second one's")
        first = self.made("20261101-015000-smoke", "2026-11-01T01:50:00.000-04:00")
        second = self.made("20261101-011000-smoke", "2026-11-01T01:10:00.000-05:00")
        self.assertTrue(launcher.collect(self.P, second.name)["logs"].get("logOutput"))
        self.assertIn({"what": "LogOutput.log", "error": "run %s has written over it" % second.name},
                      launcher.collect(self.P, first.name)["notCollected"])

    def test_a_run_that_still_has_the_lab_was_written_over_by_nobody(self):
        """A folder that a wrong clock dated ahead would cost every later run its log."""
        fixtures.put(profile_dir(self.P, self.profile) / "BepInEx" / "LogOutput.log", b"its own")
        self.made("20271201-120000-smoke", "2027-12-01T12:00:00.000-05:00")
        run_dir = self.dead_run()
        lock = lab.Lock(self.P, run_dir.name)
        lock.acquire()
        self.addCleanup(lock.release)
        self.assertTrue(launcher.collect(self.P, run_dir.name)["logs"].get("logOutput"))

    def test_runs_that_cannot_be_looked_through_cost_no_save_check(self):
        run_dir = self.dead_run()
        self.guard_exit_file(self.clock.time() + 5)                 # one more thing that asks which run is later
        for what, why in (("_run_dirs", PermissionError(13, "Permission denied")),
                          ("_watcher_alive", lab.LabError("the lab lock can't be read"))):
            with self.subTest(what=what), mock.patch.object(launcher, what, side_effect=why), \
                    mock.patch.object(baseline, "verify", return_value=dict(self.CLEAN)):
                result = launcher.collect(self.P, run_dir.name)
                self.assertEqual(result["diff"], self.CLEAN)
                self.assertEqual([p["what"] for p in result["notCollected"]], ["LogOutput.log"])

    def test_a_game_that_was_ended_is_no_crash(self):
        self.assertNotIn("failure", launcher.collect(self.P, self.dead_run().name, terminated=True))

    def test_a_game_without_runpilot_leaves_no_exit_record_and_that_is_no_crash(self):
        run_dir = self.dead_run()
        jsonio.write_atomic(run_dir / "run.json", dict(jsonio.read(run_dir / "run.json"), expect="lab"))
        self.assertNotIn("failure", launcher.collect(self.P, run_dir.name))

    def test_what_a_later_run_wrote_over_is_not_collected_as_this_ones(self):
        """rp stop <run> can come after the next launch, whose game writes the same files in the lab profile (#247)."""
        prof = profile_dir(self.P, self.profile)
        fixtures.put(prof / "BepInEx" / "LogOutput.log", b"the later game's")
        fixtures.put(prof / "BepInEx" / "config" / "trace.txt", b"the later game's")
        run_dir = self.dead_run()
        jsonio.write_atomic(run_dir / "run.json", dict(jsonio.read(run_dir / "run.json"), collect=["BepInEx/config/trace.txt"]))
        self.clock.advance(2)
        self.new_run()                                      # it never had a game, so it wrote over nothing
        self.clock.advance(2)
        other = self.dead_run()                             # and this one had a profile of its own
        jsonio.write_atomic(other / "run.json", dict(jsonio.read(other / "run.json"), profile="other"))
        self.assertTrue(launcher.collect(self.P, run_dir.name)["logs"].get("logOutput"))
        (run_dir / "LogOutput.log").unlink()
        for copied in run_dir.glob("trace*"):
            copied.unlink()
        self.clock.advance(2)
        later = self.dead_run()
        result = launcher.collect(self.P, run_dir.name)
        self.assertFalse((run_dir / "LogOutput.log").exists())
        self.assertNotIn("logOutput", result["logs"])
        self.assertIn({"what": "LogOutput.log", "error": "run %s has written over it" % later.name}, result["notCollected"])
        self.assertEqual((result["collectedFiles"], result["collectMissing"]), ([], ["BepInEx/config/trace.txt"]))
        self.assertTrue(launcher.collect(self.P, later.name)["logs"]["logOutput"], "the later one's own is still taken")

    def test_a_run_whose_game_the_watcher_never_named_is_named_too(self):
        """Each of these files is there only once the watcher or the game was."""
        for name in ("watch.jsonl", "guard.json", "hello.json", "exit.json"):
            with self.subTest(name=name):
                run_dir = self.new_run()
                (run_dir / name).write_bytes(b"{}")
                self.assertNotIn("rp stop", self.assert_warns(run_dir, "never ran"), "it needs the game's process id")
                self.clock.advance(2)

    def test_a_stop_record_that_cannot_be_read_is_no_clean_one(self):
        run_dir = self.collected_run()
        for broken in (b"{", b"[]"):
            (run_dir / "stop.json").write_bytes(broken)
            self.assert_warns(run_dir, "can't be read")

    def test_a_launch_that_never_had_a_game_hides_nothing(self):
        """Refused after its run folder was made: the run before it is still the last one that played."""
        run_dir = self.collected_run(diff=dict(self.CLEAN, changed=["remote/a"]))
        self.clock.advance(2)
        lab.new_run(self.P, self.profile, "")
        self.clock.advance(2)
        self.new_run()
        self.assert_warns(run_dir, "Changed: remote/a")

    def test_a_second_collect_keeps_the_failure_the_first_one_named(self):
        """A scenario collects its crashed game as well as the watcher does, and only the watcher says that it crashed.
        Without that the check still to come isn't missed when it never comes."""
        run_dir = self.dead_run()
        launcher.collect(self.P, run_dir.name, failure="a crash")
        self.assertEqual(launcher.collect(self.P, run_dir.name)["failure"], "a crash")
        self.assertEqual(jsonio.read(run_dir / "stop.json")["failure"], "a crash")
        self.assert_warns(run_dir, "never ran")
        self.assertEqual(launcher.collect(self.P, run_dir.name, failure="another")["failure"], "another")

    # M2 review (protocol-seams-2): only a live watcher removed held.json, so a hold whose watcher died blocked
    # every later launch.
    def test_collect_removes_the_hold_of_a_game_that_is_gone(self):
        run_dir = self.dead_run()
        jsonio.write_atomic(run_dir / "held.json", {"leaseId": "L1", "owner": "rp", "steamChanged": ["a"],
                                                    "since": "2026-12-09T10:00:00-05:00"})
        self.assertIn("is held for your decision", " ".join(launcher.preflight(self.P, "smoke")))
        result = launcher.collect(self.P, run_dir.name)
        self.assertFalse((run_dir / "held.json").exists())
        self.assertEqual(result["heldWhenEnded"], {"steamChanged": ["a"], "since": "2026-12-09T10:00:00-05:00"})
        self.assertNotIn("is held for your decision", " ".join(launcher.preflight(self.P, "smoke")))

    def test_ended_names_the_exit(self):                                  # review #9
        self.assertEqual(str(launcher._Ended({"exit": {"reason": "orphan", "code": 0}})), "the run ended: orphan")
        self.assertEqual(str(launcher._Ended({"exit": "gone"})), "the run ended: gone")
        self.assertEqual(str(launcher._Ended({})), "the run ended")

    def test_orphaned_run_is_a_dead_game_with_no_watcher(self):     # review #17
        run_dir = self.dead_run()
        self.assertTrue(launcher.orphaned_run(self.P, run_dir.name))
        jsonio.write_atomic(run_dir / "stop.json", {"exit": "gone"})
        self.assertFalse(launcher.orphaned_run(self.P, run_dir.name), "a collected run isn't orphaned")
        self.assertFalse(launcher.orphaned_run(self.P, "20261209-0000-nope"), "no such run")

    def test_collect_reads_exit_json(self):
        run_dir = self.dead_run()
        jsonio.write_atomic(run_dir / "exit.json", {"reason": "orphan", "code": 0, "frame": 5, "utc": "x"})
        self.assertEqual(launcher.collect(self.P, run_dir.name)["exit"], {"reason": "orphan", "code": 0})
        self.assertEqual(launcher.collect(self.P, run_dir.name, terminated=True)["exit"], "terminated")

    def test_collect_lists_crash_folder(self):
        run_dir = self.dead_run()
        created = datetime.fromisoformat(jsonio.read(run_dir / "run.json")["created"]).timestamp()
        old, new = self.P.crash_dir / "old crash", self.P.crash_dir / "new crash"
        fixtures.put(old / "error.log", b"old")
        fixtures.put(new / "error.log", b"new")
        fixtures.put(new / "crash.dmp", b"MDMP")
        os.utime(old, (created - 3600, created - 3600))
        os.utime(new, (created + 30, created + 30))
        result = launcher.collect(self.P, run_dir.name)
        self.assertEqual(result["crashes"], ["new crash"])
        self.assertEqual((run_dir / "crashes" / "new crash" / "error.log").read_bytes(), b"new")
        self.assertFalse((run_dir / "crashes" / "old crash").exists())

    def test_collect_copies_lab_log_and_reads_steam_log(self):
        run_dir = self.dead_run()
        log = profile_dir(self.P) / "BepInEx" / "LogOutput.log"
        log.write_bytes(b"[Info] this boot\r\n")
        stamp = (datetime.now() + timedelta(seconds=5)).strftime("%Y-%m-%d %H:%M:%S")
        with open(self.P.gameprocess_log, "ab") as f:
            f.write(("[%s] Remove 632360 from running list\r\n" % stamp).encode())
        result = launcher.collect(self.P, run_dir.name)
        self.assertEqual((run_dir / "LogOutput.log").read_bytes(), b"[Info] this boot\r\n")
        self.assertTrue(result["steamRemoved"])

    def test_collect_keeps_changed_run(self):
        run_dir = self.dead_run()
        (self.P.game_config_dir / "config.cfg").write_bytes(b"volume_master 1;\r\n")
        result = launcher.collect(self.P, run_dir.name)
        self.assertTrue(result["diff"]["changed"])
        self.assertTrue((run_dir / "keep").exists())

    def test_collect_records_whether_the_watcher_attached_to_the_game(self):
        run_dir = self.dead_run()
        log = run_dir / "watch.jsonl"
        if log.exists():
            log.unlink()
        self.assertIs(launcher.collect(self.P, run_dir.name)["logs"]["watch"], False)       # no watcher log at all
        log.write_text('{"kind": "watching"}\nnot json\n', encoding="utf-8")
        self.assertIs(launcher.collect(self.P, run_dir.name)["logs"]["watch"], False)       # it never found the game
        log.write_text('{"kind": "watching"}\n{"kind": "attached"}\n', encoding="utf-8")
        self.assertIs(launcher.collect(self.P, run_dir.name)["logs"]["watch"], True)
        start = datetime.now() + timedelta(days=1)
        for i in range(21):
            lab.new_run(self.P, "smoke", now=start + timedelta(seconds=i))
        self.assertTrue(run_dir.exists())

    def junction(self, target, link):
        Path(target).mkdir(parents=True, exist_ok=True)
        Path(link).parent.mkdir(parents=True, exist_ok=True)
        _winapi.CreateJunction(str(target), str(link))

        def unlink():
            if os.path.lexists(link):
                os.rmdir(link)
        self.addCleanup(unlink)

    def test_launch_and_stop_collects_only_new_mod_files(self):
        """Issue 71: pre-existing files in the lab profile stay behind; newly written ones land next to LogOutput.log."""
        prof = profile_dir(self.P)
        trace_dir = prof / "BepInEx" / "WildbornSpike"
        fixtures.put(trace_dir / "trace-old.jsonl", b'{"old":1}\n')
        pattern = "BepInEx/WildbornSpike/trace-*.jsonl"

        handle = self.launch(scenario={"collect": [pattern]})
        run_json = jsonio.read(handle.run_dir / "run.json")
        self.assertEqual(run_json["collect"], [pattern])
        self.assertIn("bepinex/wildbornspike/trace-old.jsonl", run_json["collectBefore"])

        fixtures.put(trace_dir / "trace-new.jsonl", b'{"run":1}\n')
        result = launcher.stop(self.P, handle)
        self.assertTrue((handle.run_dir / "LogOutput.log").is_file())
        self.assertEqual((handle.run_dir / "trace-new.jsonl").read_bytes(), b'{"run":1}\n')
        self.assertFalse((handle.run_dir / "trace-old.jsonl").exists())
        self.assertEqual(result["collectedFiles"],
                         [{"source": "BepInEx/WildbornSpike/trace-new.jsonl", "file": "trace-new.jsonl"}])
        self.assertEqual(result["collectMissing"], [])
        self.assertNotIn("collectErrors", result)

        # A second run on the same profile ignores trace-new.jsonl from the first run and copies only its own trace.
        self.script.done.clear()
        self.script.quit_at = self.script.gone_at = None
        self.api.quit_requested = False
        self.api.lapse()
        self.clock.advance(2)
        handle2 = self.launch(label="second", scenario={"collect": [pattern]})
        fixtures.put(trace_dir / "trace-run2.jsonl", b'{"run":2}\n')
        result2 = launcher.stop(self.P, handle2)
        self.assertEqual((handle2.run_dir / "trace-run2.jsonl").read_bytes(), b'{"run":2}\n')
        self.assertFalse((handle2.run_dir / "trace-new.jsonl").exists())
        self.assertFalse((handle2.run_dir / "trace-old.jsonl").exists())
        self.assertEqual(result2["collectedFiles"],
                         [{"source": "BepInEx/WildbornSpike/trace-run2.jsonl", "file": "trace-run2.jsonl"}])
        self.assertEqual(result2["collectMissing"], [])

    def test_collect_copies_modified_preexisting_file_even_same_size(self):
        prof = profile_dir(self.P)
        trace = prof / "BepInEx" / "WildbornSpike" / "trace.jsonl"
        fixtures.put(trace, b"old")
        st = os.lstat(trace)
        handle = self.launch(scenario={"collect": ["BepInEx/WildbornSpike/trace.jsonl"]})
        trace.write_bytes(b"new")
        os.utime(trace, ns=(st.st_atime_ns, st.st_mtime_ns))         # same size and mtime, different bytes
        result = launcher.stop(self.P, handle)
        self.assertEqual((handle.run_dir / "trace.jsonl").read_bytes(), b"new")
        self.assertEqual(result["collectedFiles"],
                         [{"source": "BepInEx/WildbornSpike/trace.jsonl", "file": "trace.jsonl"}])
        self.assertEqual(result["collectMissing"], [])

    def test_collect_records_missing_patterns(self):
        prof = profile_dir(self.P)
        fixtures.put(prof / "BepInEx" / "WildbornSpike" / "trace-old.jsonl", b"old")
        patterns = ["BepInEx/WildbornSpike/trace-*.jsonl", "BepInEx/NeverCreated/*.log"]
        handle = self.launch(scenario={"collect": patterns})
        result = launcher.stop(self.P, handle)
        self.assertEqual(result["collectedFiles"], [])
        self.assertEqual(result["collectMissing"], patterns)
        self.assertFalse((handle.run_dir / "trace-old.jsonl").exists())

    def test_collect_handles_name_collisions_and_never_overwrites_artifacts(self):
        prof = profile_dir(self.P)
        handle = self.launch(scenario={"collect": [
            "BepInEx/**/trace.jsonl",
            "BepInEx/ModA/LogOutput.log",
            "BepInEx/ModA/run.json",
            "BepInEx/ModA/stop.json",
            "BepInEx/ModA/keep",
        ]})
        fixtures.put(prof / "BepInEx" / "LogOutput.log", b"real bepinex log")
        fixtures.put(prof / "BepInEx" / "ModA" / "trace.jsonl", b"from-a")
        fixtures.put(prof / "BepInEx" / "ModB" / "trace.jsonl", b"from-b")
        fixtures.put(prof / "BepInEx" / "ModA" / "LogOutput.log", b"mod log")
        fixtures.put(prof / "BepInEx" / "ModA" / "run.json", b"mod run")
        fixtures.put(prof / "BepInEx" / "ModA" / "stop.json", b"mod stop")
        fixtures.put(prof / "BepInEx" / "ModA" / "keep", b"mod keep")
        (prof / "BepInEx" / "ModA" / "subdir").mkdir(parents=True, exist_ok=True)
        self.verify.return_value = dict(self.CLEAN)
        result = launcher.stop(self.P, handle)
        self.assertEqual((handle.run_dir / "LogOutput.log").read_bytes(), b"real bepinex log")
        self.assertEqual(jsonio.read(handle.run_dir / "run.json")["runId"], handle.run_id)
        self.assertEqual(jsonio.read(handle.run_dir / "stop.json")["runId"], handle.run_id)
        self.assertFalse((handle.run_dir / "keep").exists(), "a mod file named keep must not mark the run kept")
        by_source = {entry["source"]: entry["file"] for entry in result["collectedFiles"]}
        self.assertEqual(by_source, {
            "BepInEx/ModA/trace.jsonl": "trace.jsonl",
            "BepInEx/ModB/trace.jsonl": "trace-2.jsonl",
            "BepInEx/ModA/LogOutput.log": "LogOutput-2.log",
            "BepInEx/ModA/run.json": "run-2.json",
            "BepInEx/ModA/stop.json": "stop-2.json",
            "BepInEx/ModA/keep": "keep-2",
        })
        self.assertEqual((handle.run_dir / "trace.jsonl").read_bytes(), b"from-a")
        self.assertEqual((handle.run_dir / "trace-2.jsonl").read_bytes(), b"from-b")
        self.assertEqual((handle.run_dir / "LogOutput-2.log").read_bytes(), b"mod log")
        self.assertEqual((handle.run_dir / "run-2.json").read_bytes(), b"mod run")
        self.assertEqual((handle.run_dir / "stop-2.json").read_bytes(), b"mod stop")
        self.assertEqual((handle.run_dir / "keep-2").read_bytes(), b"mod keep")
        self.assertEqual(result["collectMissing"], [])

    def test_collect_deduplicates_file_matched_by_multiple_patterns(self):
        prof = profile_dir(self.P)
        handle = self.launch(scenario={"collect": [
            "BepInEx/WildbornSpike/*.jsonl",
            "BepInEx/WildbornSpike/trace-*.jsonl",
        ]})
        fixtures.put(prof / "BepInEx" / "WildbornSpike" / "trace-1.jsonl", b"one")
        result = launcher.stop(self.P, handle)
        self.assertEqual(result["collectedFiles"],
                         [{"source": "BepInEx/WildbornSpike/trace-1.jsonl", "file": "trace-1.jsonl"}])
        self.assertEqual(result["collectMissing"], [])
        self.assertFalse((handle.run_dir / "trace-1-2.jsonl").exists())

    def test_collect_skips_junctions_and_symlinks(self):
        prof = profile_dir(self.P)
        outside = self.root / "outside-secret"
        fixtures.put(outside / "secret.jsonl", b"secret")
        self.junction(outside, prof / "BepInEx" / "WildbornSpike" / "linked")
        handle = self.launch(scenario={"collect": ["BepInEx/WildbornSpike/**/*.jsonl"]})
        fixtures.put(prof / "BepInEx" / "WildbornSpike" / "real.jsonl", b"real")
        fixtures.put(outside / "new-secret.jsonl", b"new-secret")
        result = launcher.stop(self.P, handle)
        self.assertEqual(result["collectedFiles"],
                         [{"source": "BepInEx/WildbornSpike/real.jsonl", "file": "real.jsonl"}])
        self.assertFalse((handle.run_dir / "secret.jsonl").exists())
        self.assertFalse((handle.run_dir / "new-secret.jsonl").exists())

        # A reparse-point file inside a plain folder is skipped too.
        run_dir = self.dead_run()
        run = jsonio.read(run_dir / "run.json")
        run["collect"] = ["BepInEx/WildbornSpike/fake-link.jsonl"]
        run["collectBefore"] = {}
        jsonio.write_atomic(run_dir / "run.json", run)
        fake_link = prof / "BepInEx" / "WildbornSpike" / "fake-link.jsonl"
        fixtures.put(fake_link, b"linked bytes")
        real_plain = launcher.fsutil.plain_file
        with mock.patch.object(launcher.fsutil, "plain_file",
                               lambda p: False if os.path.normcase(str(p)) == os.path.normcase(str(fake_link))
                               else real_plain(p)):
            res = launcher.collect(self.P, run_dir.name)
        self.assertEqual(res["collectedFiles"], [])
        self.assertEqual(res["collectMissing"], ["BepInEx/WildbornSpike/fake-link.jsonl"])
        self.assertFalse((run_dir / "fake-link.jsonl").exists())

    def test_start_and_collect_reject_unsafe_collect_patterns(self):
        with self.assertRaisesRegex(launcher.LaunchError, "collect:"):
            launcher.start(self.P, "smoke", scenario={"collect": ["../outside.log"]})
        run_dir = self.dead_run()
        outside = profile_dir(self.P).parent / "outside.log"
        fixtures.put(outside, b"do not copy")
        run = jsonio.read(run_dir / "run.json")
        run["collect"] = ["../outside.log"]
        jsonio.write_atomic(run_dir / "run.json", run)
        result = launcher.collect(self.P, run_dir.name)
        self.assertEqual(result["collectedFiles"], [])
        self.assertEqual(result["collectMissing"], ["../outside.log"])
        self.assertTrue(result["collectErrors"])
        self.assertFalse((run_dir / "outside.log").exists())

    def test_collect_falls_back_to_created_mtime_without_snapshot(self):
        run_dir = self.dead_run()
        created = datetime.fromisoformat(jsonio.read(run_dir / "run.json")["created"]).timestamp()
        prof = profile_dir(self.P)
        old = prof / "BepInEx" / "WildbornSpike" / "trace-old.jsonl"
        new = prof / "BepInEx" / "WildbornSpike" / "trace-new.jsonl"
        fixtures.put(old, b"old")
        fixtures.put(new, b"new")
        os.utime(old, (created - 3600, created - 3600))
        os.utime(new, (created + 10, created + 10))
        run = jsonio.read(run_dir / "run.json")
        run["collect"] = ["BepInEx/WildbornSpike/trace-*.jsonl"]
        jsonio.write_atomic(run_dir / "run.json", run)
        result = launcher.collect(self.P, run_dir.name)
        self.assertEqual(result["collectedFiles"],
                         [{"source": "BepInEx/WildbornSpike/trace-new.jsonl", "file": "trace-new.jsonl"}])
        self.assertEqual((run_dir / "trace-new.jsonl").read_bytes(), b"new")
        self.assertFalse((run_dir / "trace-old.jsonl").exists())

    def test_collect_records_copy_error_without_machine_path(self):
        run_dir = self.dead_run()
        prof = profile_dir(self.P)
        trace = prof / "BepInEx" / "WildbornSpike" / "trace-1.jsonl"
        fixtures.put(trace, b"locked")
        run = jsonio.read(run_dir / "run.json")
        run["collect"] = ["BepInEx/WildbornSpike/trace-*.jsonl"]
        run["collectBefore"] = {}
        jsonio.write_atomic(run_dir / "run.json", run)

        def fail_copy(src, dst):
            raise PermissionError(13, "Permission denied", str(src))

        with mock.patch.object(launcher.fsutil, "retrying", lambda fn, *a: fail_copy(*a) if fn is launcher.shutil.copyfile else fn(*a)):
            result = launcher.collect(self.P, run_dir.name)
        self.assertEqual(result["collectedFiles"], [])
        self.assertEqual(result["collectMissing"], ["BepInEx/WildbornSpike/trace-*.jsonl"])
        self.assertEqual(result["collectErrors"], [{"source": "BepInEx/WildbornSpike/trace-1.jsonl", "error": "Permission denied"}])
        self.assertNotIn(str(self.root), json.dumps(result["collectErrors"]))


class ProcsAdditionsTests(unittest.TestCase):
    def test_listeners_lists_own_socket(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            self.assertIn(("127.0.0.1", port), procs.listeners(os.getpid()))

    def test_listeners_include_ipv6(self):
        with socket.socket(socket.AF_INET6) as s:
            s.bind(("::1", 0))
            s.listen()
            port = s.getsockname()[1]
            self.assertIn(("::1", port), procs.listeners(os.getpid()))

    def test_foreground_hwnd_is_int(self):
        self.assertIsInstance(procs.foreground_hwnd(), int)


if __name__ == "__main__":
    unittest.main()
