import os
"""rp selftest's pure parts (Task 15 review fixes): it never ends a held run, its hangs return at once, and a
fail-dead row needs evidence that the case ran before it reads PASS."""

import dataclasses
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from runpilot import client, lab, launcher, lint, selftest
from tests import fixtures

# The items are stand-ins here, so the self-test needs only the verified game they run on.
VERIFIED = SimpleNamespace(spec=SimpleNamespace(id="ror2", is_verified=True))


class FakeProc:
    def __init__(self, alive=True):
        self.alive = alive

    def wait(self, ms):
        return not self.alive


class FakeHandle:
    def __init__(self, alive=True):
        self.proc = FakeProc(alive)
        self.run_id = "20261209-1200-selftest-boot"


def rec(kind, **data):
    return {"kind": kind, "data": data}


class FocusRowTests(unittest.TestCase):
    """LIVE A: Unity's new window takes the foreground for a moment. The row proves it was given back fast."""

    def test_no_steal_passes(self):
        ok, detail = selftest.focus_row([], 0)
        self.assertTrue(ok)
        self.assertIn("never in front", detail)

    def test_a_steal_given_back_within_a_second_passes_and_says_how_long(self):
        ok, detail = selftest.focus_row([rec("harness.focus_stolen", hwnd=1), rec("harness.focus_returned", hwnd=1, heldMs=260)], 3)
        self.assertTrue(ok, detail)
        self.assertIn("in front 1 time", detail)
        self.assertIn("260 ms", detail)

    def test_a_steal_never_given_back_fails(self):
        ok, detail = selftest.focus_row([rec("harness.focus_stolen", hwnd=1)], 40)
        self.assertFalse(ok)
        self.assertIn("not given back", detail)

    def test_a_slow_give_back_fails(self):
        ok, _ = selftest.focus_row([rec("harness.focus_stolen", hwnd=1), rec("harness.focus_returned", hwnd=1, heldMs=1500)], 15)
        self.assertFalse(ok)

    def test_a_focus_counted_as_his_fails_because_nobody_was_there(self):
        ok, detail = selftest.focus_row([rec("focus_user", hwnd=1)], 20)
        self.assertFalse(ok)
        self.assertIn("counted as his", detail)

    # The guard hands the foreground back within its 15 ms look, faster than the watcher's 0.25 s tick can
    # record. A 0.1 s sample can still catch that instant; the samples then bound how long it lasted.
    def test_a_moment_only_the_samples_saw_passes_with_its_bound(self):
        ok, detail = selftest.focus_row([], 1)
        self.assertTrue(ok, detail)
        self.assertIn("1 of the 0.1 s samples", detail)
        self.assertIn("under 200 ms", detail)

    def test_many_samples_in_front_with_no_steal_on_record_fail(self):
        ok, detail = selftest.focus_row([], 9)
        self.assertTrue(ok, detail)                       # under 1000 ms
        ok, detail = selftest.focus_row([], 10)
        self.assertFalse(ok)
        self.assertIn("10 of the 0.1 s samples", detail)


class OnlyTests(unittest.TestCase):
    """rp selftest --only: one item for a quick live recheck. A partial run can never read as the whole proof."""

    def run_with(self, only):
        said = []
        ran = []
        items = tuple(self.item(name, ran) for name in ("boot", "fail_dead", "exit_paths", "his_pc"))
        with mock.patch.object(selftest, "ITEMS", items):
            code = selftest.run(VERIFIED, "smoke", said.append, only=only)
        return code, ran, said

    @staticmethod
    def item(name, ran):
        def run(paths, profile, rows):
            ran.append(name)
            rows.add(name, selftest.PASS, "")
        run.__name__ = name
        return run

    def test_all_items_by_default(self):
        code, ran, said = self.run_with(None)
        self.assertEqual((code, ran), (0, ["boot", "fail_dead", "exit_paths", "his_pc"]))
        self.assertIn("RESULT selftest pass=4 fail=0 unproven=0", said[-1])

    def test_a_failed_or_missing_save_comparison_stops_all_later_launches(self):
        for stop in (None, {}, {"diff": {"registry": {}}},
                     {"diff": {"added": ["save"], "changed": [], "removed": [], "registry": {}}}):
            later = mock.Mock()

            def changed(paths, profile, rows):
                selftest._check_isolation(rows, "save comparison", stop)

            with mock.patch.object(selftest, "ITEMS", (changed, later)):
                self.assertEqual(selftest.run(VERIFIED, "profile", lambda line: None), 1)
            later.assert_not_called()

    def test_unarmed_game_must_stop_before_the_watchdog_timeout(self):
        timed_out = {"exit": "terminated", "failure": "the game didn't say hello within 240 s"}
        self.assertFalse(selftest._unarmed_ended(timed_out)[0])
        self.assertTrue(selftest._unarmed_ended({"exit": "guard:Unity host: not armed"})[0])

    def test_only_runs_the_named_item_and_never_exits_0(self):
        code, ran, said = self.run_with("his_pc")
        self.assertEqual(ran, ["his_pc"])
        self.assertEqual(code, 1)
        self.assertIn("PARTIAL (his_pc only)", said[-1])

    def test_an_unknown_item_runs_nothing(self):
        code, ran, said = self.run_with("nope")
        self.assertEqual((code, ran), (2, []))
        self.assertIn("boot, fail_dead, exit_paths, his_pc", said[-1])


class EnsureStoppedTests(unittest.TestCase):
    def test_never_passes_yes(self):
        calls = []

        def stop(paths, handle, **kw):
            calls.append(kw)
            return {"exit": "quit-requested"}

        with mock.patch.object(launcher, "stop", stop):
            selftest._ensure_stopped(None, FakeHandle())
        self.assertEqual(calls, [{}], "the selftest must let stop run its Steam check")

    def test_a_held_result_raises_held_and_leaves_the_game(self):
        with mock.patch.object(launcher, "stop", lambda paths, handle, **kw: {"held": True}):
            with self.assertRaises(selftest.Held) as cm:
                selftest._ensure_stopped(None, FakeHandle())
        self.assertIn("rp stop 20261209-1200-selftest-boot --yes", str(cm.exception))

    def test_a_result_already_in_hand_is_not_stopped_again(self):
        calls = []
        with mock.patch.object(launcher, "stop", lambda paths, handle, **kw: calls.append(kw)):
            selftest._ensure_stopped(None, FakeHandle(), stop={"exit": "quit-requested"})
            with self.assertRaises(selftest.Held):
                selftest._ensure_stopped(None, FakeHandle(), stop={"held": True})
        self.assertEqual(calls, [])

    def test_a_dead_game_needs_no_stop(self):
        calls = []
        with mock.patch.object(launcher, "stop", lambda paths, handle, **kw: calls.append(kw)):
            selftest._ensure_stopped(None, FakeHandle(alive=False))
        self.assertEqual(calls, [])


class RunTests(unittest.TestCase):
    def test_a_launch_that_a_held_run_refuses_ends_it_as_held(self):
        """That run can be another command's (#247)."""
        def boot(paths, profile, rows):
            raise error
        for error, code in ((launcher.HeldRun(launcher.held_text("20261209-1200-other")), 3),
                            (launcher.LaunchError("Steam isn't running"), 1),
                            (selftest.IsolationFailed("a save changed"), 1)):
            with self.subTest(error=error), mock.patch.object(selftest, "ITEMS", (boot,)):
                self.assertEqual(selftest.run(VERIFIED, "smoke", [].append), code)

    def test_a_hold_is_not_waited_for(self):
        """Its watcher has the lab until he decides (#247)."""
        tmp = tempfile.mkdtemp(prefix="rp-selftest-")
        self.addCleanup(shutil.rmtree, tmp, True)
        paths, run_id, lines = fixtures.make_world(Path(tmp)), "20261209-120000-other", []
        fixtures.put(paths.lab_root / "runs" / run_id / "held.json", b'{"steamChanged": ["a"]}')
        lock = lab.Lock(paths, run_id)
        lock.acquire()
        self.addCleanup(lock.release)
        with mock.patch.object(selftest, "UNLOCK_WAIT_S", 0), mock.patch.object(launcher, "launch") as launch:
            self.assertEqual(selftest.run(paths, "smoke", lines.append, only="boot"), 3, lines)
        launch.assert_not_called()
        self.assertTrue(any(launcher.held_text(run_id) in line for line in lines), lines)

    def test_a_held_run_stops_the_selftest(self):
        ran, lines = [], []

        def held_item(paths, profile, rows):
            ran.append("held")
            raise selftest.Held("20261209-1200-selftest-boot")

        def later(paths, profile, rows):
            ran.append("later")

        with mock.patch.object(selftest, "ITEMS", (held_item, later)):
            code = selftest.run(VERIFIED, "smoke", lines.append)
            self.assertEqual(ran, ["held"])
            self.assertEqual(selftest.run(VERIFIED, "smoke", [].append, only="held_item"), 3)
        self.assertEqual(code, 3)
        self.assertTrue(any(selftest.FAIL in l and "--yes" in l for l in lines), lines)
        self.assertIn("RESULT selftest pass=0 fail=1 unproven=0", lines[-1])


class HisPcTests(unittest.TestCase):
    def test_the_watcher_is_in_the_tree_the_check_inspects(self):
        """The lock names the watcher only while the run lives: it is read before the stop, and the row says so."""
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        handle = mock.Mock(pid=4242, run_id="20261209-101500-smoke-selftest-pc", run_dir=Path(tmp.name))
        live = [True]

        def stop(paths, h):
            live[0] = False                                  # the watcher collects, frees the lock and exits
            return {"diff": {"added": [], "changed": [], "removed": [], "registry": {"deviceId": "unchanged"}}}

        def lock_info(paths):
            return {"runId": handle.run_id, "pid": 777, "alive": True} if live[0] else None

        full = (0, 0, 2560, 1440)
        real_sleep = selftest.time.sleep
        rows = []
        recorder = mock.Mock(add=lambda name, status, detail="": rows.append((name, status, detail)),
                             check=lambda name, ok, detail="": rows.append((name, ok, detail)))
        fake_procs = mock.Mock(idle_ms=lambda: 10 ** 6, virtual_screen=lambda: full, clip_rect=lambda: full,
                               foreground_pid=lambda: 777, ProcError=selftest.procs.ProcError)
        with mock.patch.object(selftest, "procs", fake_procs), \
                mock.patch.object(selftest, "_launch", lambda *a, **kw: handle), \
                mock.patch.object(selftest.launcher, "stop", stop), \
                mock.patch.object(selftest.lab, "lock_info", lock_info), \
                mock.patch.object(selftest, "_ensure_stopped", lambda *a, **kw: None), \
                mock.patch.object(selftest, "_cursor_free", lambda: (True, "free")), \
                mock.patch.object(selftest.launcher, "unchanged", lambda diff: True), \
                mock.patch.object(selftest, "_diff_detail", lambda stop: ""), \
                mock.patch.object(selftest.time, "sleep", lambda s: real_sleep(min(s, 0.3))):
            selftest.his_pc(None, "smoke", recorder)
        focus = next(r for r in rows if "never kept the foreground" in r[0])
        self.assertIn("watcher pid 777", focus[2])
        self.assertIn("in front in", focus[2], "the samples that saw the watcher in front weren't counted")


CLEAN = {"added": [], "changed": [], "removed": [], "steam": [], "guard": [],
         "registry": {"added": [], "changed": [], "removed": [], "lastWriteChanged": False, "deviceId": "unchanged"}}
CHANGED = dict(CLEAN, changed=["remote/profile.xml"])

# The ten runs of a whole self-test, in order.
RUNS = ("boot", "no --runpilot", "stale session", "member check", "throwing patcher", "no plugin",
        "quit", "orphan", "app quit", "his PC")


REAL_SLEEP = time.sleep


class FakeLab:
    """Stands in for the launcher, the watcher and the game. Each run leaves the files a good one leaves; what a test
    puts in early, late, breaks or the quit fields is what goes wrong."""

    def __init__(self, root, game):
        self.P = dataclasses.replace(fixtures.make_world(root), repo_root=root, game=game)
        fixtures.put(root / "plugin" / "out" / "RunPilot.SelfTest.dll", b"MZ")
        bx = launcher.profile_dir(self.P, "smoke") / "BepInEx"
        fixtures.put(bx / "plugins" / "RunPilot" / "RunPilot.dll", b"MZ")
        (bx / "patchers" / "RunPilot").mkdir(parents=True)
        self.bx, self.launched, self.settling, self.waits = bx, [], None, 0
        self.early = {}                                # run: its first save check
        self.late = {"no plugin": CLEAN}               # run: the check after Steam settled, None when it never comes
        self.breaks = {}                               # run: "hello" or "launch", where its item breaks off
        self.steam_busy = False                        # Steam never settles, so the watcher never lets the lab go
        self.holder = self.next_holder = None          # another run that takes the lab as soon as it is free
        self.quit_s, self.windows = 0.02, "at once"    # RunPilot's own time, and how the process ends after it
        self.quit_reason = "quit-requested"
        self.saving, self.saves_land = None, True      # a save on its way, and whether it gets to the run's copy
        self.refuses = {}                              # what the game says to a command instead of doing it
        self.late_title = False                        # the run is left, but the title doesn't come in time
        self.created = True                            # run.json says when the run began

    def begin(self, before_start):
        name = RUNS[len(self.launched)]
        self.launched.append(name)
        run_dir = self.P.lab_root / "runs" / ("%02d-%s" % (len(self.launched), name.replace(" ", "")))
        fixtures.put(run_dir / "session.json", b'{"created": "2026-12-22T12:00:00-05:00"}')
        created = {"created": launcher._iso(time.time() - 60)} if self.created else {}
        fixtures.put(run_dir / "run.json", json.dumps(created).encode())
        fixtures.put(run_dir / "guard.json", b'{"finished": true, "pid": 4242}')
        fixtures.put(run_dir / "Player.log", b"nothing of note")
        fixtures.put(run_dir / "watch.jsonl", b'{"kind": "attached", "data": {}}\n')
        profile = run_dir / "cloud" / "UserProfiles" / "test.xml"
        fixtures.put(profile, b"<x/>")
        os.utime(profile, (time.time() - 120,) * 2)    # the lab copied it before the run began: that is no save
        if self.P.game == "repo":                      # it saves on its title, in a folder of its own
            (run_dir / "persist" / "saves").mkdir(parents=True)
            if self.saves_land:
                fixtures.put(run_dir / "persist" / "saves" / "settings.es3", b"saved")
        if before_start is not None:
            before_start(run_dir)
        return name, run_dir

    def end(self, name, run_dir, reason, after_s=0.0):
        """The game writes its exit record, and the watcher its stop record. A save on its way is lost."""
        self.saving = None
        utc = datetime.fromtimestamp(time.time() + after_s, timezone.utc).isoformat(timespec="milliseconds")
        if reason is not None:
            fixtures.put(run_dir / "exit.json", json.dumps({"reason": reason, "code": 0, "utc": utc}).encode())
        diff = self.early.get(name, CLEAN)
        stop = {"runId": run_dir.name, "exit": {"reason": reason, "code": 0} if reason else "terminated", "diff": diff,
                "registry": CLEAN["registry"]}
        if name in self.late:
            stop["failure"], self.settling = "the game exited before hello", (name, run_dir)
        fixtures.put(run_dir / "stop.json", json.dumps(stop).encode())
        return stop

    def lock_info(self, paths):
        """After a failure the watcher keeps the lab until Steam has settled and writes its last check then."""
        if self.settling is None:
            return self.holder
        name, run_dir = self.settling
        self.waits += 1
        if self.steam_busy or self.waits % 3:
            return {"runId": run_dir.name, "pid": 777, "alive": True}
        self.settling, self.holder = None, self.next_holder
        if self.late[name] is not None:
            stop = json.loads((run_dir / "stop.json").read_bytes())
            fixtures.put(run_dir / "stop.json", json.dumps(dict(stop, diffAfterSettle=self.late[name])).encode())
        return self.holder

    def start(self, paths, profile, before_start=None, **kw):
        name, run_dir = self.begin(before_start)
        if self.breaks.get(name) == "launch":
            raise launcher.LaunchError("the game didn't come up", self.end(name, run_dir, None))
        self.end(name, run_dir, {"throwing patcher": "guard:RoR2 loaded without the guard's patches",
                                 "no plugin": "guard:LoadUserProfiles: not armed"}.get(name, "guard:no session"))
        return SimpleNamespace(run_dir=run_dir, run_id=run_dir.name, close=lambda: None)

    def launch(self, paths, profile, before_start=None, **kw):
        name, run_dir = self.begin(before_start)
        if self.breaks.get(name) == "launch":
            raise launcher.LaunchError("the game didn't come up", self.end(name, run_dir, None))
        game = FakeGame(self, name, run_dir)
        if name == "orphan":
            game.keeper.stop = lambda release: game.end("orphan")
        return game

    def stop(self, paths, game, **kw):
        if game.alive:
            game.end("quit-requested")
        return json.loads((game.run_dir / "stop.json").read_bytes())

    def sleep(self, s):
        """Time passes, and with it the moment the game takes to save."""
        REAL_SLEEP(0)
        if self.saving is not None:
            looks, profile = self.saving
            self.saving = (looks - 1, profile) if looks > 1 else None
            if self.saving is None and self.saves_land:
                fixtures.put(profile, b"<saved/>")

    def run(self, only=None):
        said = []
        # Only a wait that is meant to run out is cut short: on a full PC a look can take longer than that.
        unlock_s = 0.2 if self.steam_busy or self.next_holder else selftest.UNLOCK_WAIT_S
        save_s = selftest.SAVE_WAIT_S if self.saves_land and self.created else 0.2
        screen = (0, 0, 2560, 1440)
        fake_procs = mock.Mock(idle_ms=lambda: 10 ** 6, virtual_screen=lambda: screen, clip_rect=lambda: screen,
                               foreground_pid=lambda: 1, ProcError=selftest.procs.ProcError)
        with mock.patch.object(selftest, "procs", fake_procs), mock.patch.object(selftest, "api", mock.Mock()), \
                mock.patch.object(launcher, "start", self.start), mock.patch.object(launcher, "launch", self.launch), \
                mock.patch.object(launcher, "stop", self.stop), \
                mock.patch.object(selftest.lab, "lock_info", self.lock_info), \
                mock.patch.object(selftest.time, "sleep", self.sleep), \
                mock.patch.object(selftest, "SAVE_WAIT_S", save_s), \
                mock.patch.object(selftest, "BREAK_WAIT_S", 0.2), \
                mock.patch.object(selftest, "UNLOCK_WAIT_S", unlock_s):
            code = selftest.run(self.P, "smoke", said.append, only=only, allow_experimental=True)
        return code, said


class FakeGame:
    """A run handle and its game."""

    def __init__(self, lab, name, run_dir):
        self.lab, self.name, self.run_dir, self.run_id = lab, name, run_dir, run_dir.name
        self.pid, self.alive, self.in_run = 4242, True, False
        self.proc = SimpleNamespace(cmdline=lambda: "game.exe -silent-crashes", wait=self.wait)
        self.client = SimpleNamespace(hello=self.hello, call=self.call, quit=self.quit,
                                      events=lambda **kw: ([], 0, 0), logs=lambda **kw: ([], 0, 0, 0))
        self.keeper = SimpleNamespace(lease_id="L", stop=lambda release: None)
        self.closing = False

    def end(self, reason, after_s=0.0):
        self.alive = False
        self.lab.end(self.name, self.run_dir, reason, after_s)

    def close(self, release=True):
        pass

    def hello(self):
        if self.lab.breaks.get(self.name) == "hello":
            raise OSError("no answer")
        pins, test = {"volume_master": 0, "audio_focused_only": 1}, {"name": selftest.lab.TEST_PROFILE_NAME, "fileSystem": "lab"}
        if self.lab.P.game == "repo":
            pins, test = {"audio_volume": "0", "vsync_count": "0"}, None
        return {"armed": True, "guard": {"blockedRegistryWrites": 3}, "pins": pins, "testProfile": test,
                "safety": {"persistRedirected": True}}         # the plugin says that in every game

    def call(self, command, args, **kw):
        if command == "console.run":
            return {"lines": ['"%s" = "%d"' % (args["line"], args["line"] == "audio_focused_only")]}
        if command == "debug.app_quit":
            self.end("quit-intercepted")
        if command in ("run.start", "run.end"):
            return self.play(command, args, **kw)
        return {}

    def play(self, command, args, lease_id=None, **kw):
        """Without mods the game saves nothing before a run is left: then it saves the profile, a moment after its
        answer. A mod may keep files of its own next to it. Another game doesn't know these commands."""
        why = self.lab.refuses.get(command) if self.lab.P.game == "ror2" else "unknown command"
        if why == "the game dies":
            self.end(None)
        if why is None and lease_id != "L":
            why = command + " needs the lease"
        if why is None and command == "run.start":
            lint.run(args)
            if self.in_run or (args["survivor"], args["stage"]) != ("CommandoBody", "golemplains"):
                why = "the game isn't on its title, or it doesn't know %s" % args
        elif why is None and args:
            why = "run.end takes no arguments"
        if why is not None:
            raise client.RunPilotError("precondition_failed", 409, why)
        saves = self.run_dir / "cloud" / "UserProfiles"
        if command == "run.start":
            fixtures.put(saves.parent / "mod.cfg", b"its own")
            fixtures.put(saves / "mod.cfg", b"its own")
        elif self.lab.late_title:
            fixtures.put(saves / "test.xml", b"<saved/>")
            raise client.RunPilotError("timeout", 504, "waited 60 s for the title screen")
        elif self.in_run:
            self.lab.saving = (3, saves / "test.xml")
        self.in_run = command == "run.start"
        return {"ready": True}

    def quit(self, lease_id):
        if self.lab.windows == "no exit record":
            self.end(None)
            return
        self.end(self.lab.quit_reason, self.lab.quit_s)
        self.alive = self.closing = self.lab.windows != "at once"

    def wait(self, ms):
        if self.closing and self.lab.windows == "slowly" and ms > 5000:
            self.alive = self.closing = False          # Windows took longer than 5 s to close it
        return not self.alive


class WholeSelfTest(unittest.TestCase):
    """The real items from the first run to the last, on stand-ins."""

    def lab(self, game="ror2"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return FakeLab(Path(tmp.name), game)

    def failed(self, said):
        return [line for line in said if line.startswith(selftest.FAIL)]

    def test_a_good_self_test_passes(self):
        world = self.lab()
        code, said = world.run()
        self.assertEqual((code, self.failed(said), tuple(world.launched)), (0, [], RUNS), said)
        for text in ("only RunPilot Test loads", "a run starts and ends", self.SAVED + " (test.xml)"):
            self.assertTrue(any(line.startswith(selftest.PASS) and text in line for line in said), (text, said))

    SAVED = "3 isolation: the test profile's writes land in the run's cloud copy"

    def test_a_save_that_doesnt_get_to_the_runs_copy_fails(self):
        """What a mod wrote there is no save by the game."""
        world = self.lab()
        world.saves_land = False
        code, said = world.run()
        self.assertEqual((code, len(self.failed(said)), tuple(world.launched)), (1, 1, RUNS), said)
        self.assertIn(self.SAVED, self.failed(said)[0])

    def test_a_run_that_doesnt_say_when_it_began_proves_no_save(self):
        """The lab's own copies would count as saves."""
        world = self.lab()
        world.created = False
        failed = self.failed(world.run(only="boot")[1])
        self.assertTrue(len(failed) == 1 and self.SAVED in failed[0], failed)

    def test_a_run_that_doesnt_start_or_end_is_named_and_the_rest_is_still_checked(self):
        for command in ("run.start", "run.end"):
            with self.subTest(command=command):
                world = self.lab()
                world.refuses[command] = "it got stuck"
                code, said = world.run()
                self.assertEqual((code, len(self.failed(said)), tuple(world.launched)), (1, 1, RUNS), said)
                self.assertTrue(command in self.failed(said)[0] and "it got stuck" in self.failed(said)[0], said)
                self.assertTrue(any(line.startswith(selftest.UNPROVEN) and self.SAVED in line for line in said), said)

    def test_a_save_that_landed_counts_though_the_title_came_too_late(self):
        world = self.lab()
        world.late_title = True
        code, said = world.run()
        self.assertEqual((code, len(self.failed(said)), tuple(world.launched)), (1, 1, RUNS), said)
        self.assertIn("title screen", self.failed(said)[0])
        self.assertTrue(any(line.startswith(selftest.PASS) and self.SAVED in line for line in said), said)

    def test_a_game_that_dies_as_its_run_starts_is_named_and_only_a_changed_save_stops_the_rest(self):
        for late, launched, texts in ((CHANGED, RUNS[:1], ("the game ended", "remote/profile.xml")),
                                      (CLEAN, RUNS, ("the game ended",))):
            with self.subTest(changed=late["changed"]):
                world = self.lab()
                world.refuses["run.start"], world.late["boot"] = "the game dies", late
                code, said = world.run()
                self.assertEqual((code, tuple(world.launched)), (1, launched), said)
                for text in texts:
                    self.assertTrue(any(text in line for line in self.failed(said)), said)

    def test_another_game_isnt_sent_a_run_and_shows_its_own_saves(self):
        """What it wrote counts at any depth, and an empty folder is no save."""
        for saved, status in ((True, selftest.PASS), (False, selftest.UNPROVEN)):
            with self.subTest(saved=saved):
                world = self.lab("repo")
                world.saves_land = saved
                said = world.run(only="boot")[1]
                self.assertEqual(self.failed(said), [], said)
                self.assertFalse(any("a run starts" in line or self.SAVED in line for line in said), said)
                self.assertTrue(any("persistentDataPath redirected" in line for line in said), said)
                row = next(line for line in said if "persisted writes" in line)
                self.assertTrue(row.startswith(status), row)

    def test_a_change_in_the_first_save_check_of_any_run_is_named_and_nothing_more_starts(self):
        for i, name in enumerate(RUNS):
            with self.subTest(run=name):
                world = self.lab()
                world.early[name] = CHANGED
                code, said = world.run()
                self.assertEqual((code, tuple(world.launched)), (1, RUNS[:i + 1]), said)
                self.assertTrue(any("remote/profile.xml" in line for line in self.failed(said)), said)

    def test_a_change_in_the_check_after_steam_settled_is_named_and_nothing_more_starts(self):
        for i, name in enumerate(RUNS):
            with self.subTest(run=name):
                world = self.lab()
                world.late[name] = CHANGED
                code, said = world.run()
                self.assertEqual((code, tuple(world.launched)), (1, RUNS[:i + 1]), said)
                self.assertTrue(any("remote/profile.xml" in line and "after Steam settled" in line
                                    for line in self.failed(said)), said)

    def test_a_check_after_steam_settled_that_never_came_fails(self):
        for late in (None, {"error": "the settle check didn't run"}):
            world = self.lab()
            world.late["no plugin"] = late
            code, said = world.run()
            self.assertEqual((code, tuple(world.launched)), (1, RUNS[:6]), said)
            self.assertTrue(any("after Steam settled" in line for line in self.failed(said)), said)

    def test_a_first_check_that_failed_doesnt_hide_what_the_second_found(self):
        locked, partial = {"error": "a file was locked"}, {"added": [], "removed": []}
        for first, said_of_it in ((locked, "a file was locked"), (CHANGED, "remote/profile.xml"),
                                  (partial, "a part of it is missing")):
            world = self.lab()
            world.early["no plugin"], world.late["no plugin"] = first, dict(CLEAN, added=["remote/new.xml"])
            code, said = world.run()
            self.assertEqual((code, tuple(world.launched)), (1, RUNS[:6]), said)
            for text in (said_of_it, "remote/new.xml"):
                self.assertTrue(any(text in line for line in self.failed(said)), said)

    def test_a_clean_second_check_doesnt_make_up_for_a_first_one_that_failed(self):
        world = self.lab()
        world.early["no plugin"] = CHANGED
        code, said = world.run()
        self.assertEqual((code, tuple(world.launched), len(self.failed(said))), (1, RUNS[:6], 1), said)
        named = next(i for i, line in enumerate(said) if "remote/profile.xml" in line)
        waited = next(i for i, line in enumerate(said) if line.startswith("waiting for the last save check"))
        self.assertLess(named, waited, "a changed save is said before the wait")

    def test_a_second_check_is_read_though_another_run_has_the_lab_by_then(self):
        for late, status, text in ((CHANGED, selftest.FAIL, "remote/profile.xml"), (CLEAN, selftest.PASS, "")):
            world = self.lab()
            world.late["no plugin"], world.next_holder = late, {"runId": "another-run", "pid": 778, "alive": True}
            code, said = world.run()
            self.assertEqual((code, tuple(world.launched)), (1, RUNS[:6]), said)
            self.assertTrue(any(line.startswith(status) and "after Steam settled" in line and text in line
                                for line in said), said)

    def test_a_lock_that_cant_be_read_for_a_moment_doesnt_end_the_wait(self):
        for unreadable in ({"return_value": {"unreadable": True, "alive": True}},
                           {"side_effect": selftest.lab.LabError("can't read the lab lock")}):
            world = self.lab()
            settled, once = world.lock_info, [mock.Mock(**unreadable)]
            world.lock_info = lambda paths: once.pop()() if world.settling and once else settled(paths)
            code, said = world.run()
            self.assertEqual((code, self.failed(said), once), (0, [], []), said)

    def test_every_change_of_one_check_is_named(self):
        world = self.lab()
        value = {"name": "resolution_h1", "before": 1, "after": 2}
        world.early["boot"] = dict(CLEAN, changed=["remote/profile.xml", "remote/other.xml"], added=["remote/new.xml"],
                                   registry=dict(CLEAN["registry"], changed=[value]))
        row = self.failed(world.run()[1])[0]
        for text in ("remote/profile.xml", "remote/other.xml", "remote/new.xml", "resolution_h1", "rp registry restore"):
            self.assertIn(text, row)

    def test_a_second_check_still_to_come_is_said(self):
        world = self.lab()
        world.steam_busy = True
        code, said = world.run()
        self.assertEqual((code, tuple(world.launched)), (1, RUNS[:6]), said)
        self.assertTrue(any("still to come" in line and "rp status" in line for line in self.failed(said)), said)

    def test_a_game_without_steam_owes_no_second_check(self):
        """Its watcher makes none, so waiting for one would fail every such run."""
        rows = selftest.Rows(lambda line: None)
        paths = SimpleNamespace(spec=SimpleNamespace(has_steam=False))
        selftest._check_saves(paths, rows, "saves", "run", {"failure": "the game exited before hello", "diff": CLEAN})
        self.assertEqual(rows.rows, [("saves", selftest.PASS, "")])

    def test_one_item_alone_waits_for_the_last_check_too(self):
        """Nothing starts after it that would wait."""
        world = self.lab()
        world.late["no plugin"] = CHANGED
        with mock.patch.object(sys.modules[__name__], "RUNS", RUNS[1:]):
            code, said = world.run(only="fail_dead")
        self.assertEqual(code, 1)
        self.assertTrue(any("remote/profile.xml" in line for line in self.failed(said)), said)

    def test_the_plugin_is_back_before_the_wait(self):
        world, there = self.lab(), []
        settled = world.lock_info

        def lock_info(paths):
            if world.settling is not None:
                there.append((world.bx / "plugins" / "RunPilot" / "RunPilot.dll").is_file())
            return settled(paths)
        world.lock_info = lock_info
        world.run()
        self.assertTrue(there and all(there), there)

    def test_a_run_that_broke_off_still_has_its_saves_named(self):
        broken = [("boot", "hello", "no answer", "early"), ("boot", "hello", "no answer", "late")]
        broken += [(name, "launch", "the game didn't come up", "early") for name in RUNS]
        for name, where, why, check in broken + [("boot", "launch", "the game didn't come up", "late")]:
            with self.subTest(run=name, where=where, check=check):
                world = self.lab()
                world.breaks[name] = where
                getattr(world, check)[name] = CHANGED
                code, said = world.run()
                self.assertEqual((code, tuple(world.launched)), (1, RUNS[:RUNS.index(name) + 1]), said)
                self.assertTrue(any(why in line for line in self.failed(said)), said)
                self.assertTrue(any("remote/profile.xml" in line for line in self.failed(said)), said)

    def test_an_edit_that_failed_before_the_game_started_owes_no_save_check(self):
        world = self.lab()
        with mock.patch.object(selftest, "_plant_member", mock.Mock(side_effect=OSError("the profile is locked"))):
            code, said = world.run()
        self.assertEqual((code, len(self.failed(said))), (1, 1), said)
        self.assertIn("the profile is locked", self.failed(said)[0])

    def test_a_run_that_broke_off_with_clean_saves_says_so_and_still_fails(self):
        world = self.lab()
        world.breaks["boot"] = "hello"
        code, said = world.run()
        self.assertEqual((code, world.launched, len(self.failed(said))), (1, ["boot"], 1), said)
        self.assertTrue(any(line.startswith(selftest.PASS) and "broke off" in line for line in said), said)

    def quit_row(self, **fields):
        world = self.lab()
        for key, value in fields.items():
            setattr(world, key, value)
        said = world.run()[1]
        return next(line for line in said if "/v1/quit during a hang" in line)

    def test_the_quit_row_judges_runpilot_and_not_how_long_windows_takes(self):
        row = self.quit_row(windows="slowly")
        self.assertTrue(row.startswith(selftest.PASS), row)
        self.assertRegex(row, r"RunPilot was done after 0\.\d\d s, the game was gone after \d+\.\d\d s")

    def test_the_quit_row_fails_when_runpilot_is_slow_or_its_time_makes_no_sense(self):
        for quit_s, windows in ((1.4, "at once"), (1.4, "slowly"), (-5, "at once")):
            row = self.quit_row(quit_s=quit_s, windows=windows)
            self.assertTrue(row.startswith(selftest.FAIL), row)

    def test_the_quit_row_fails_when_the_game_ended_for_another_reason(self):
        row = self.quit_row(quit_reason="lobby")
        self.assertTrue(row.startswith(selftest.FAIL) and "lobby" in row, row)

    def test_the_quit_row_fails_when_the_game_never_goes(self):
        row = self.quit_row(windows="never")
        self.assertTrue(row.startswith(selftest.FAIL) and "still there" in row, row)

    def test_the_quit_row_fails_without_an_exit_record(self):
        row = self.quit_row(windows="no exit record")
        self.assertTrue(row.startswith(selftest.FAIL) and "no exit record" in row, row)


class ProfileEditTests(unittest.TestCase):
    """The self-test's own edits inside the lab profile pass the write-boundary check: a junction planted in the
    profile can't send one of them into the mod manager's folders."""

    def setUp(self):
        import _winapi
        import tempfile
        from pathlib import Path
        from runpilot import launcher
        from tests import fixtures
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.P = fixtures.make_world(Path(tmp.name))
        self.bx = launcher.profile_dir(self.P, "smoke") / "BepInEx"
        self.outside = self.P.tmm_profiles / "Default" / "BepInEx" / "patchers"
        self.outside.mkdir(parents=True, exist_ok=True)
        (self.bx / "plugins" / "RunPilot").mkdir(parents=True)
        self.src = Path(tmp.name) / "RunPilot.SelfTest.dll"
        self.src.write_bytes(b"MZ")

        def junction(link):
            link.parent.mkdir(parents=True, exist_ok=True)
            _winapi.CreateJunction(str(self.outside), str(link))
            self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        self.junction = junction

    def test_throwing_patcher_uses_the_game_target_of_the_installed_manifest(self):
        from dataclasses import replace
        p = replace(self.P, game="repo")
        manifest = self.bx / "patchers" / "RunPilot" / "guard-manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"targetDlls": ["PhotonRealtime.dll", "Assembly-CSharp.dll"]}))
        folder = self.bx / "patchers" / "RunPilotSelfTest"
        undo = []
        self.assertEqual(selftest._plant_patcher(p, self.bx, self.src, undo), "Assembly-CSharp.dll")
        self.assertEqual((folder / "target.txt").read_text(), "Assembly-CSharp.dll")
        selftest._undo_all(undo)
        self.assertFalse(folder.exists())
        manifest.write_text('{"targetDlls":[]}')
        with self.assertRaisesRegex(ValueError, "no target"):
            selftest._plant_patcher(p, self.bx, self.src, [])
        self.assertFalse(folder.exists())

    def test_edits_inside_the_profile_work_and_undo(self):
        (self.bx / "patchers" / "RunPilot").mkdir(parents=True)
        undo = []
        selftest._plant_member(self.P, self.bx, undo)
        selftest._plant_patcher(self.P, self.bx, self.src, undo)
        self.assertTrue((self.bx / "patchers" / "RunPilot" / "extra-members.txt").is_file())
        self.assertTrue((self.bx / "patchers" / "RunPilotSelfTest" / self.src.name).is_file())
        self.assertEqual((self.bx / "patchers" / "RunPilotSelfTest" / "target.txt").read_text(), "RoR2.dll")
        for fn in undo:
            fn()
        self.assertFalse((self.bx / "patchers" / "RunPilot" / "extra-members.txt").exists())
        self.assertFalse((self.bx / "patchers" / "RunPilotSelfTest").exists())
        dll = self.bx / "plugins" / "RunPilot" / "RunPilot.dll"
        dll.write_bytes(b"MZ")
        off = selftest._dll_off(self.P, dll)
        self.assertEqual((dll.exists(), off.exists()), (False, True))
        selftest._dll_on(self.P, dll)
        self.assertEqual((dll.exists(), off.exists()), (True, False))

    def test_a_junction_in_the_profile_is_refused(self):
        from runpilot import config
        self.junction(self.bx / "patchers")                 # patchers\... now lands in the mod manager's profile
        with self.assertRaises(config.UnsafePathError):
            selftest._plant_member(self.P, self.bx, [])
        with self.assertRaises(config.UnsafePathError):
            selftest._plant_patcher(self.P, self.bx, self.src, [])
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), [])

    def test_cleanup_checks_again_where_it_deletes(self):
        import shutil
        from runpilot import config
        (self.bx / "patchers" / "RunPilot").mkdir(parents=True)
        undo = []
        selftest._plant_member(self.P, self.bx, undo)
        selftest._plant_patcher(self.P, self.bx, self.src, undo)
        # While the game ran, patchers was swapped for a junction into the mod manager's profile.
        shutil.rmtree(self.bx / "patchers")
        (self.outside / "RunPilot").mkdir()
        (self.outside / "RunPilot" / "extra-members.txt").write_text("his", encoding="utf-8")
        (self.outside / "RunPilotSelfTest").mkdir()
        (self.outside / "RunPilotSelfTest" / "keep.dll").write_bytes(b"MZ")
        self.junction(self.bx / "patchers")
        for fn in undo:
            with self.assertRaises(config.UnsafePathError):
                fn()
        self.assertTrue((self.outside / "RunPilot" / "extra-members.txt").is_file())
        self.assertTrue((self.outside / "RunPilotSelfTest" / "keep.dll").is_file())

    def test_every_cleanup_runs_when_one_is_refused(self):
        from runpilot import config
        ran = []

        def refused():
            ran.append("refused")
            raise config.UnsafePathError("refusing to write under tmm_data")
        with self.assertRaises(config.UnsafePathError):
            selftest._undo_all([refused, lambda: ran.append("second")])
        self.assertEqual(ran, ["refused", "second"])

    def test_a_junctioned_plugin_folder_is_not_renamed_in(self):
        from runpilot import config
        os.rmdir(self.bx / "plugins" / "RunPilot")
        self.junction(self.bx / "plugins" / "RunPilot")
        (self.outside / "RunPilot.dll").write_bytes(b"MZ")
        with self.assertRaises(config.UnsafePathError):
            selftest._dll_off(self.P, self.bx / "plugins" / "RunPilot" / "RunPilot.dll")
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["RunPilot.dll"])


class HangTests(unittest.TestCase):
    def test_hang_returns_at_once(self):
        calls = []

        class Client:
            def call(self, command, args=None, **kw):
                calls.append((command, args, kw))
                return {"jobId": 7}

        class Keeper:
            lease_id = "lease-1"

        handle = FakeHandle()
        handle.client, handle.keeper = Client(), Keeper()
        selftest._start_hang(handle, 10)
        self.assertEqual(calls, [("debug.hang", {"s": 10}, {"lease_id": "lease-1", "follow": False, "wait_ms": 0})])


class FailDeadVerdictTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def records(self, *kinds):
        with open(self.run_dir / "watch.jsonl", "w", encoding="utf-8") as f:
            for kind in kinds:
                f.write(json.dumps({"kind": kind, "data": {}}) + "\n")

    def player_log(self, text="Mono path[0]\n"):
        (self.run_dir / "Player.log").write_text(text, encoding="utf-8")

    def verdict(self, stop):
        return selftest._fail_dead_verdict(self.run_dir, stop)[0]

    def test_throwing_patcher_needs_evidence_for_the_selected_assembly(self):
        self.records("watching", "attached", "game_exited")
        self.player_log()

        def verdict(name):
            stop = {"exit": {"reason": "guard:%s loaded without the guard's patches" % name}}
            return selftest._fail_dead_verdict(self.run_dir, stop, "Assembly-CSharp.dll")[0]

        self.assertEqual(verdict("Assembly-CSharp"), selftest.PASS)
        self.assertEqual(verdict("RoR2"), selftest.FAIL)

    def test_pass_needs_an_attached_game_and_a_clean_log(self):
        self.records("watching", "attached", "game_exited")
        self.player_log()
        self.assertEqual(self.verdict({"exit": "guard:no-runpilot"}), selftest.PASS)

    def test_a_game_that_never_started_is_not_proven(self):
        self.records("watching", "failure")
        self.assertEqual(self.verdict({"failure": "the game didn't start within 60 s", "exit": "gone"}),
                         selftest.UNPROVEN)

    def test_a_missing_player_log_is_not_proven(self):
        self.records("watching", "attached", "game_exited")
        self.assertEqual(self.verdict({"exit": "guard:no-runpilot"}), selftest.UNPROVEN)

    def test_steamworks_in_the_log_fails(self):
        self.records("watching", "attached", "game_exited")
        self.player_log("Facepunch.Steamworks init\n")
        self.assertEqual(self.verdict({"exit": "gone"}), selftest.FAIL)

    def test_the_watcher_ending_it_fails(self):
        self.records("watching", "attached", "game_ended")
        self.player_log()
        self.assertEqual(self.verdict({"exit": "gone"}), selftest.FAIL)

    def test_no_stop_json_fails(self):
        self.records("watching", "attached")
        self.player_log()
        self.assertEqual(self.verdict(None), selftest.FAIL)


class RepeatedCallRowTests(unittest.TestCase):
    """The api row for a call that is sent again with its requestId."""

    def row(self, dedupe):
        from tests import fake_game
        game = fake_game.FakeGame("tok-repeat")
        self.addCleanup(game.stop)
        game.dedupe = dedupe
        game.on_call["game.status"] = lambda args: {"scene": "title"}
        rows = selftest.Rows(lambda line: None)
        selftest._repeated_call(game.port, game.token, rows)
        self.assertEqual(len(rows.rows), 1)
        self.assertEqual(len([c for c in game.calls if c["path"] == "/v1/call"]), 2)
        return rows.rows[0]

    def test_the_same_job_twice_passes(self):
        name, status, detail = self.row(True)
        self.assertEqual(status, selftest.PASS, detail)
        self.assertIn("requestId", name)

    def test_two_jobs_fail(self):
        self.assertEqual(self.row(False)[1], selftest.FAIL)


if __name__ == "__main__":
    unittest.main()
