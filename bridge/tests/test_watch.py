"""The watcher: classifying RoR2 processes, the guard deadline, children, focus, and the lock after a failure
(design section 8, plan Task 15). Everything runs on the fake host: no real process is started or ended."""

import unittest

from runpilot import lab, launcher, watch
from tests.fake_host import (FakeProc, HostTestCase, STEAM_PID, filetime, game_cmdline, profile_dir,
                             set_manifest, unix_time)
from runpilot import procs as real_procs

GAME_EXE = real_procs.GAME_EXE


class ClassifyTests(HostTestCase):
    def test_classify_kinds(self):
        run_dir = self.new_run()
        other = self.P.lab_root / "runs" / "20261209-101500-other" / "session.json"
        tmm = self.P.tmm_profiles / "Default" / "BepInEx" / "core" / "BepInEx.Preloader.dll"
        ours = game_cmdline(self.P, self.ours_args(run_dir))
        self.assertEqual(watch.classify(ours, run_dir.name, self.P), "ours")
        lab_args = self.ours_args(run_dir)
        lab_args[lab_args.index("--runpilot") + 1] = str(other)
        self.assertEqual(watch.classify(game_cmdline(self.P, lab_args), run_dir.name, self.P), "lab")
        self.assertEqual(watch.classify(game_cmdline(self.P, ["--doorstop-enable", "true", "--doorstop-target",
                                                              str(tmm)]), run_dir.name, self.P), "his")
        self.assertEqual(watch.classify(game_cmdline(self.P, []), run_dir.name, self.P), "foreign")
        self.assertEqual(watch.classify("", run_dir.name, self.P), "foreign")


class WatcherTests(HostTestCase):
    def setUp(self):
        super().setUp()
        self.run_dir = self.new_run()
        self.run_id = self.run_dir.name

    def watcher(self, expect="ours"):
        return watch.Watcher(self.P, self.run_id, expect=expect, clock=self.clock)

    def test_watch_terminates_unguarded_game(self):          # Review Focus 1
        self.add_game(10, [])                                # Steam dropped every argument
        w = self.watcher()
        w.tick()
        self.assertEqual(self.fake.terminated, [10])
        self.assertTrue(w.unguarded)
        self.assertIn("game_ended", self.kinds(self.run_dir))

    def test_watch_refuses_raced_launch(self):              # Review Focus 3
        self.add_game(10, self.ours_args(self.run_dir))
        other = self.ours_args(self.run_dir)
        other[other.index("--runpilot") + 1] = str(self.P.lab_root / "runs" / "20261209-101500-x" / "session.json")
        self.add_game(11, other)
        with self.assertRaises(launcher.LaunchError) as cm:
            self.watcher().tick()
        self.assertIn("another launcher raced", str(cm.exception))

    def test_watch_leaves_tmm_game_alone(self):             # Review Focus 3
        tmm = self.P.tmm_profiles / "Default" / "BepInEx" / "core" / "BepInEx.Preloader.dll"
        self.add_game(12, ["--doorstop-enable", "true", "--doorstop-target", str(tmm)])
        with self.assertRaises(launcher.LaunchError) as cm:
            self.watcher().tick()
        self.assertIn("your own game started", str(cm.exception))
        self.assertEqual(self.fake.terminated, [])

    def test_lab_mode_waits_out_the_guard_deadline(self):
        self.add_game(13, [])                                # the selftest's no-runpilot case is foreign here
        w = self.watcher(expect="lab")
        w.tick()
        self.assertEqual(self.fake.terminated, [])
        self.clock.advance(launcher.GUARD_DEADLINE_S - 1)
        w.tick()
        self.assertEqual(self.fake.terminated, [])
        self.clock.advance(1.5)
        w.tick()
        self.assertEqual(self.fake.terminated, [13])

    def game_in_front(self, hwnd=0x1234):
        self.add_game(10, self.ours_args(self.run_dir))
        w = self.watcher()
        w.tick()
        self.assertEqual(w.game.pid, 10)
        self.fake.fg_hwnd, self.fake.hwnd_pid[hwnd] = hwnd, 10
        return w

    def test_focus_stolen_demoted_and_logged(self):
        w = self.game_in_front()
        w.tick()
        self.assertEqual(self.fake.demoted, [0x1234])
        records = [r for r in self.watch_log(self.run_dir) if r["kind"] == "harness.focus_stolen"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["data"]["pid"], 10)

    def test_focus_user_initiated_not_demoted(self):
        w = self.game_in_front()
        self.fake.idle = 300
        w.tick()
        w.tick()
        self.assertEqual(self.fake.demoted, [])
        self.assertIn("focus_user", self.kinds(self.run_dir))
        self.assertNotIn("harness.focus_stolen", self.kinds(self.run_dir))

    def test_focus_left_alone_when_human_owns_input(self):
        w = self.game_in_front()
        w.owner = "Human"
        w.tick()
        self.assertEqual(self.fake.demoted, [])

    def test_cursor_clip_logged(self):
        w = self.game_in_front(hwnd=0)
        self.fake.clip = (100, 100, 1380, 820)
        w.tick()
        w.tick()
        clipped = [r for r in self.watch_log(self.run_dir) if r["kind"] == "harness.cursor_clipped"]
        self.assertEqual(len(clipped), 1)
        self.assertEqual(clipped[0]["data"]["rect"], [100, 100, 1380, 820])


class RunTests(HostTestCase):
    """The rp watch flow, driven through launch on the fake host."""

    def test_launch_kills_when_guard_silent(self):          # Review Focus 5
        self.script.log_at = self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't run", str(cm.exception))
        self.assertIn("BepInEx didn't start", str(cm.exception))
        self.assertEqual(self.fake.terminated, [self.game_pid()])
        self.assertTrue(self.verify.called)

    def test_guard_silent_after_bepinex_started(self):
        self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't run", str(cm.exception))
        self.assertIn("BepInEx started from the lab profile", str(cm.exception))

    def test_guard_unfinished(self):
        self.script.finished = False
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't finish", str(cm.exception))

    def test_guard_wait_extends_during_hookgen(self):
        self.script.guard_at = None
        self.script.log_text = "[Info] Starting HookGenerator\r\n"
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't run", str(cm.exception))
        started = unix_time(self.fake.table[self.game_pid()].created)
        waited = self.fake.terminated_at[0] - started
        self.assertGreaterEqual(waited, launcher.HOOKGEN_LIMIT_S)
        self.assertLess(waited, launcher.HOOKGEN_LIMIT_S + 2)

    def test_watch_keeps_lock_after_failed_launch(self):    # Review Focus 1
        self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        run_id = self.run_dirs()[-1].name
        info = lab.lock_info(self.P)
        self.assertEqual((info["runId"], info["alive"]), (run_id, True))
        verifies = self.verify.call_count
        self.clock.advance(180)
        late = self.fake.spawn(GAME_EXE, self.P.game_exe, game_cmdline(self.P, []), ppid=STEAM_PID)
        self.clock.advance(1)
        self.assertIn(late.pid, self.fake.terminated)                    # classified and ended
        self.clock.advance(288)                                          # 4 min 49 s quiet: still held
        self.assertIsNotNone(lab.lock_info(self.P))
        set_manifest(self.P, state="6")                                  # an update starts
        self.clock.advance(120)
        self.assertIsNotNone(lab.lock_info(self.P))
        self.assertEqual(self.verify.call_count, verifies)
        set_manifest(self.P, state="4")
        self.clock.advance(1)
        self.assertIsNone(lab.lock_info(self.P))
        self.assertEqual(self.verify.call_count, verifies + 1)           # verified again before the release

    def test_watch_ends_children_after_game_exit(self):
        handle = self.launch()
        game = self.fake.table[handle.pid]
        crash = self.fake.spawn("UnityCrashHandler64.exe", self.P.game_dir / "UnityCrashHandler64.exe",
                                '"%s" --attach %d 0x1234' % (self.P.game_dir / "UnityCrashHandler64.exe", handle.pid),
                                ppid=handle.pid)
        self.clock.advance(1)
        self.script.exit()
        self.clock.advance(9)
        self.assertNotIn(crash.pid, self.fake.terminated)
        self.assertIsNotNone(lab.lock_info(self.P))
        self.clock.advance(1.5)
        self.assertEqual(self.fake.terminated, [crash.pid])
        self.assertFalse(game.alive)
        self.assertTrue((handle.run_dir / "stop.json").exists())
        self.assertIsNone(lab.lock_info(self.P))

    def test_watch_records_attached_and_pid(self):
        handle = self.launch()
        attached = [r for r in self.watch_log(handle.run_dir) if r["kind"] == "attached"]
        self.assertEqual(len(attached), 1)
        run = self.watchers[0].record
        self.assertEqual((attached[0]["data"]["pid"], run["pid"]), (handle.pid, handle.pid))
        self.assertEqual(run["pidCreated"], self.fake.table[handle.pid].created)
        self.assertEqual(run["port"], self.api.port)
        regwatch = [c for c in self.fake.created if c["argv"][3].endswith("regwatch.py")]
        self.assertEqual(regwatch[0]["argv"][4:], ["watch", str(handle.pid), str(run["pidCreated"]),
                                                   str(handle.run_dir)])
        self.assertTrue((handle.run_dir / "baseline" / "steam-live" / "manifest.json").exists())
        self.assertEqual(self.fake.awake[:1], [True])


if __name__ == "__main__":
    unittest.main()
