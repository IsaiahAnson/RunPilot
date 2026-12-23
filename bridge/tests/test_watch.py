"""The watcher: classifying RoR2 processes, the guard deadline, children, focus, and the lock after a failure
(design section 8, plan Task 15). Everything runs on the fake host: no real process is started or ended."""

import unittest
from unittest import mock

from runpilot import baseline, jsonio, lab, launcher, watch
from tests import fixtures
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

    def test_one_failing_process_does_not_leave_the_others_of_its_tick_unplaced(self):
        self.add_game(10, [])                                # a stray game, listed first: placing it will fail
        self.add_game(11, self.ours_args(self.run_dir))
        w = self.watcher()
        place = w._place

        def failing(rec):
            if rec.pid == 10:
                raise RuntimeError("boom")
            place(rec)
        w._place = failing
        with self.assertRaises(RuntimeError):
            w.tick()
        self.assertIsNotNone(w.game, "the run's own game was left unplaced")
        self.assertEqual(w.game.pid, 11)
        failed = [r["data"] for r in self.watch_log(self.run_dir) if r["kind"] == "place_failed"]
        self.assertEqual(failed, [{"pid": 10, "kind": "foreign", "why": "RuntimeError: boom"}])

    def test_watch_leaves_tmm_game_alone(self):             # Review Focus 3
        tmm = self.P.tmm_profiles / "Default" / "BepInEx" / "core" / "BepInEx.Preloader.dll"
        self.add_game(12, ["--doorstop-enable", "true", "--doorstop-target", str(tmm)])
        with self.assertRaises(launcher.LaunchError) as cm:
            self.watcher().tick()
        self.assertIn("your own game started", str(cm.exception))
        self.assertEqual(self.fake.terminated, [])

    def lab_args(self):
        """A game on the lab profile without --runpilot: the selftest's first fail-dead case. The guard runs in it."""
        args = self.ours_args(self.run_dir)
        at = args.index("--runpilot")
        return args[:at] + args[at + 2:]

    def test_lab_mode_ends_a_foreign_game_at_once(self):         # M2 review: saves-files-1
        self.add_game(13, [])                                # Steam dropped every argument: vanilla, no guard
        w = self.watcher(expect="lab")
        w.tick()
        self.assertEqual(self.fake.terminated, [13])
        self.assertTrue(w.unguarded)

    def test_lab_mode_a_foreign_game_next_to_the_lab_game_is_a_race(self):
        self.add_game(13, self.lab_args())
        w = self.watcher(expect="lab")
        w.tick()
        self.assertEqual(w.game.pid, 13)
        self.add_game(14, [])                                # after the lab game: it may be his own, so it isn't ended
        with self.assertRaises(launcher.LaunchError) as cm:
            w.tick()
        self.assertIn("another launcher raced", str(cm.exception))
        self.assertEqual(self.fake.terminated, [])

    def test_lab_mode_waits_out_the_guard_deadline(self):
        self.assertEqual(watch.classify(game_cmdline(self.P, self.lab_args()), self.run_id, self.P), "lab")
        self.add_game(13, self.lab_args())
        w = self.watcher(expect="lab")
        w.tick()
        self.assertEqual(self.fake.terminated, [])
        self.clock.advance(launcher.GUARD_DEADLINE_S - 1)
        w.tick()
        self.assertEqual(self.fake.terminated, [])
        self.clock.advance(1.5)
        w.tick()
        self.assertEqual(self.fake.terminated, [13])

    def test_a_watcher_given_its_game_counts_its_deadline_from_the_process_start(self):
        self.add_game(13, self.lab_args())
        self.clock.advance(4)                                # the game is 4 s old when the watcher gets it
        handle = watch.procs.open_process(13)
        w = watch.Watcher(self.P, self.run_id, expect="lab", clock=self.clock, own_handle=handle)
        self.assertEqual(w.game.pid, 13)
        self.assertAlmostEqual(self.clock.monotonic() - w.game.start_mono, 4, delta=0.5)

    def test_the_lab_kill_deadline_ignores_a_wall_clock_step(self):
        self.add_game(13, self.lab_args())
        w = self.watcher(expect="lab")
        w.tick()
        self.clock.now += 3600                               # a time sync moves the wall clock on an hour
        w.tick()
        self.assertEqual(self.fake.terminated, [], "a clock step ended the game early")
        self.clock.now -= 7200                               # and back two
        self.clock.advance(launcher.GUARD_DEADLINE_S + 0.5)
        w.tick()
        self.assertEqual(self.fake.terminated, [13])

    def test_a_wall_clock_step_before_the_first_sight_doesnt_age_the_game(self):
        w = self.watcher(expect="lab")
        w.tick()                                             # no game yet
        self.clock.advance(0.25)
        self.add_game(13, self.lab_args())
        self.clock.now += 3600                               # a time sync, before the watcher's next look
        self.clock.advance(0.25)
        w.tick()
        self.assertEqual(self.fake.terminated, [], "a clock step made a new game look an hour old")
        self.assertLessEqual(self.clock.monotonic() - w.seen[13].start_mono, 0.6)
        self.clock.advance(launcher.GUARD_DEADLINE_S + 0.5)
        w.tick()
        self.assertEqual(self.fake.terminated, [13])

    def test_a_game_that_was_there_but_unreadable_keeps_its_age(self):
        # It was listed at earlier looks and couldn't be opened: it is older than the time since the last look.
        w = self.watcher(expect="lab")
        w.tick()
        self.add_game(13, self.lab_args())
        with mock.patch.object(watch.procs, "open_process", lambda pid: None):
            w.tick()
            self.clock.advance(3)
            w.tick()
        self.clock.advance(2)
        w.tick()
        self.assertAlmostEqual(self.clock.monotonic() - w.seen[13].start_mono, 5, delta=0.5)

    def game_in_front(self, hwnd=0x1234, booted=True):
        self.add_game(10, self.ours_args(self.run_dir))
        w = self.watcher()
        w.tick()
        self.assertEqual(w.game.pid, 10)
        w.booting = not booted                  # the flow clears it at hello
        self.fake.fg_hwnd, self.fake.hwnd_pid[hwnd] = hwnd, 10
        return w

    def test_first_visible_game_window_is_timed_once_even_behind_another_window(self):
        w = self.game_in_front(booted=False)
        self.fake.fg_hwnd = 0
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.clock.advance(0.25)
        expected = round(1000 * (self.clock.monotonic() - w.game.start_mono))
        w.tick()
        self.clock.advance(0.25)
        w.tick()
        seen = [r["data"] for r in self.watch_log(self.run_dir) if r["kind"] == "window_seen"]
        self.assertEqual(seen, [{"elapsedMs": expected}])
        self.assertNotIn("harness.focus_stolen", self.kinds(self.run_dir))

    def test_focus_stolen_demoted_and_logged(self):
        w = self.game_in_front()
        w.tick()
        self.assertEqual(self.fake.demoted, [0x1234])
        records = [r for r in self.watch_log(self.run_dir) if r["kind"] == "harness.focus_stolen"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["data"]["pid"], 10)

    # LIVE A: the game's window takes the foreground when Unity creates it, before the plugin is up.
    def test_a_window_in_front_during_boot_is_stolen_even_while_he_types(self):
        w = self.game_in_front(booted=False)
        self.fake.idle = 300                    # he is typing somewhere else; he didn't pick a window that just appeared
        w.tick()
        self.assertEqual(self.fake.demoted, [0x1234])
        self.assertIn("harness.focus_stolen", self.kinds(self.run_dir))
        self.assertNotIn("focus_user", self.kinds(self.run_dir))

    def test_a_foreground_given_back_is_logged_with_how_long_it_was_held(self):
        w = self.game_in_front()
        w.tick()
        self.clock.advance(0.25)
        self.fake.fg_hwnd = 0x99                # someone else's window again
        w.tick()
        back = [r for r in self.watch_log(self.run_dir) if r["kind"] == "harness.focus_returned"]
        self.assertEqual(len(back), 1, self.kinds(self.run_dir))
        self.assertEqual(back[0]["data"]["hwnd"], 0x1234)
        self.assertAlmostEqual(back[0]["data"]["heldMs"], 250, delta=5)
        w.tick()
        self.assertEqual(self.kinds(self.run_dir).count("harness.focus_returned"), 1)

    def test_focus_user_initiated_not_demoted(self):
        w = self.game_in_front()
        self.fake.idle = 300
        w.tick()
        w.tick()
        self.assertEqual(self.fake.demoted, [])
        self.assertIn("focus_user", self.kinds(self.run_dir))
        self.assertNotIn("harness.focus_stolen", self.kinds(self.run_dir))

    def test_focus_stolen_is_demoted_whoever_owns_input(self):     # M2 review: Human is the plugin's default owner
        w = self.game_in_front()
        w.owner = "Human"
        w.tick()
        self.assertEqual(self.fake.demoted, [0x1234])
        self.assertIn("harness.focus_stolen", self.kinds(self.run_dir))

    def test_focus_he_gave_is_left_alone_when_human_owns_input(self):
        w = self.game_in_front()
        w.owner = "Human"
        self.fake.idle = 300
        w.tick()
        w.tick()
        self.assertEqual(self.fake.demoted, [])
        self.assertIn("focus_user", self.kinds(self.run_dir))

    def test_another_apps_clip_is_logged_once_and_not_as_the_harness(self):
        # His own full-screen game confines the cursor while a run goes on behind it (round 5, 2026-12-10).
        w = self.game_in_front(hwnd=0)
        self.fake.clip = (100, 100, 1380, 820)
        w.tick()
        w.tick()
        self.assertNotIn("harness.cursor_clipped", self.kinds(self.run_dir))
        clipped = [r for r in self.watch_log(self.run_dir) if r["kind"] == "cursor_clip_other"]
        self.assertEqual(len(clipped), 1)
        self.assertEqual(clipped[0]["data"]["rect"], [100, 100, 1380, 820])
        self.assertEqual(self.fake.released, [])              # no window of the game's matches it: not ours to free

    def released_log(self):
        return [r["data"] for r in self.watch_log(self.run_dir) if r["kind"] == "harness.cursor_released"]

    def test_clip_is_games_rows(self):
        full, client = (-3840, 0, 2560, 1611), (-1912, 179, -632, 899)     # the rects LIVE A recorded on his PC
        yes = [(-1912, 179, -632, 899), (-1272, 539, -1272, 539), (-632, 899, -632, 899)]
        no = [full, (-631, 899, -631, 899), (0, 0, 1280, 720), (-1800, 200, -700, 800)]
        self.assertEqual([watch.clip_is_games(c, client, full) for c in yes], [True] * 3)
        self.assertEqual([watch.clip_is_games(c, client, full) for c in no], [False] * 4)
        self.assertTrue(watch.clip_is_games((-3840, 100, -3000, 820), (-3900, 100, -3000, 820), full))   # clamped
        self.assertFalse(watch.clip_is_games((-1272, 539, -1272, 539), None, full))
        self.assertFalse(watch.clip_is_games((1, 2), client, full))

    def test_cursor_freed_when_game_clips_in_background(self):
        w = self.game_in_front(hwnd=0)                        # the game runs, something else is in front
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.clip = (740, 460, 740, 460)                 # locked to the window's center
        w.tick()
        self.assertEqual(self.fake.released, [(740, 460, 740, 460)])
        self.assertEqual(self.released_log(), [{"rect": [740, 460, 740, 460], "afterExit": False}])
        self.assertEqual(self.fake.clip, self.fake.vs)

    def test_cursor_freed_when_owner_is_human_but_game_is_behind(self):
        w = self.game_in_front(hwnd=0)
        w.owner = "Human"                                     # the default owner; Unity still locked it (LIVE A)
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.clip = (100, 100, 1380, 820)
        w.tick()
        self.assertEqual(self.fake.released, [(100, 100, 1380, 820)])

    def test_cursor_left_alone_while_he_plays_the_lab_game(self):
        w = self.game_in_front()                              # the game's window is in front,
        self.fake.idle = 300                                  # because he just clicked it,
        w.owner = "Human"                                     # and his own mouse and keys drive the game
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.clip = (740, 460, 740, 460)
        w.tick()
        self.fake.idle = 60000
        w.tick()
        self.assertEqual(self.fake.released, [])
        self.assertNotIn("harness.cursor_clipped", self.kinds(self.run_dir))

    def test_cursor_freed_when_the_game_took_the_front_itself(self):
        w = self.game_in_front()                              # in front with no input of his: stolen
        w.owner = "Human"
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.clip = (740, 460, 740, 460)
        w.tick()
        self.assertEqual(self.fake.released, [(740, 460, 740, 460)])
        self.assertEqual(self.fake.demoted, [0x1234])

    def test_cursor_freed_when_he_is_in_front_but_claude_owns_input(self):
        w = self.game_in_front()
        self.fake.idle = 300                                  # he clicked the window; the owner isn't Human
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.clip = (740, 460, 740, 460)
        w.tick()
        self.assertEqual(self.fake.released, [(740, 460, 740, 460)])
        self.assertEqual(self.fake.demoted, [])

    def test_cursor_clip_of_another_app_left_alone(self):
        w = self.game_in_front(hwnd=0)
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.clip = (2000, 0, 3840, 1080)                # someone else's rectangle
        w.tick()
        self.assertEqual(self.fake.released, [])
        self.assertEqual(self.released_log(), [])
        self.assertNotIn("harness.cursor_clipped", self.kinds(self.run_dir))

    def test_a_clip_seen_before_the_games_window_is_still_blamed_once_it_matches(self):
        w = self.game_in_front(hwnd=0)
        self.fake.clip, self.fake.release_ok = (740, 460, 740, 460), False
        w.tick()                                              # no window rect known yet: someone else's, as far as it knows
        self.assertNotIn("harness.cursor_clipped", self.kinds(self.run_dir))
        self.fake.client[10] = [(100, 100, 1380, 820)]
        w.tick()
        self.assertIn("harness.cursor_clipped", self.kinds(self.run_dir))

    def test_lock_before_window_stays_ambiguous_through_move_and_exit(self):
        w = self.game_in_front(hwnd=0)
        point = (740, 460, 740, 460)
        self.fake.clip = point
        w.tick()
        self.clock.advance(4.4)
        self.fake.client[10] = [(2000, 0, 3200, 720)]
        w.tick()
        self.clock.advance(19.1)
        self.fake.client[10] = [(100, 100, 1380, 820)]
        w.tick()
        w.tick()
        w.cursor_after_exit()
        self.assertEqual(self.fake.clip, point)
        self.assertEqual(self.fake.released, [])
        self.assertEqual(self.released_log(), [])
        records = [r for r in self.watch_log(self.run_dir) if r["kind"] == "harness.cursor_clipped"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["data"]["ownership"], "ambiguous")
        self.fake.clip = self.fake.vs
        w.tick()
        self.fake.clip = point
        w.tick()
        self.assertEqual(self.fake.released, [point])
        self.assertEqual(self.kinds(self.run_dir).count("harness.cursor_clipped"), 2)

    def test_clip_already_set_on_attach_is_left_alone_even_if_first_tick_matches(self):
        self.fake.clip = (100, 100, 1380, 820)
        self.fake.client[10] = [self.fake.clip]
        self.game_in_front(hwnd=0)
        self.assertEqual(self.fake.released, [])
        self.assertEqual(self.kinds(self.run_dir).count("harness.cursor_clipped"), 1)

    def test_foreground_app_also_covers_point(self):
        w = self.game_in_front(hwnd=0)
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.fg_hwnd, self.fake.hwnd_pid[99] = 99, 22
        self.fake.client[22] = [(0, 0, 1920, 1080)]
        self.fake.clip = (740, 460, 740, 460)
        w.tick()
        self.fake.fg_hwnd = 0
        w.tick()
        self.assertEqual(self.fake.released, [])
        self.assertEqual(self.kinds(self.run_dir).count("harness.cursor_clipped"), 1)
        self.fake.clip = (100, 100, 1380, 820)
        w.tick()
        self.assertEqual(self.fake.released, [(100, 100, 1380, 820)])

    def test_never_release_a_replacement_clip(self):
        w = self.game_in_front(hwnd=0)
        self.fake.client[10] = [(100, 100, 1380, 820)]
        point = (740, 460, 740, 460)
        self.fake.clip = (2000, 0, 3200, 720)
        with mock.patch.object(watch.procs, "clip_rect", side_effect=[point, self.fake.clip]):
            w.tick()
        self.assertEqual(self.fake.released, [])
        self.assertIn("harness.cursor_clipped", self.kinds(self.run_dir))

    def test_unreadable_initial_clip_does_not_prove_a_new_lock(self):
        self.fake.clip = (740, 460, 740, 460)
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.add_game(10, self.ours_args(self.run_dir))
        with mock.patch.object(watch.procs, "clip_rect", side_effect=real_procs.ProcError("unavailable")):
            w = self.watcher()
        w.tick()
        self.assertEqual(self.fake.released, [])
        self.assertIn("harness.cursor_clipped", self.kinds(self.run_dir))

    def test_cursor_freed_after_exit_at_the_windows_old_place(self):
        w = self.game_in_front(hwnd=0)
        self.fake.client[10] = [(1, 31, 1281, 751)]           # where the window opened
        w.tick()
        self.fake.client[10] = [(100, 100, 1380, 820)]        # where it was moved to
        w.tick()
        self.fake.client[10] = []                             # the game is gone, and so is its window
        self.fake.clip = (1281, 751, 1281, 751)               # the point it left behind at the old place
        w.cursor_after_exit()
        self.assertEqual(self.fake.released, [(1281, 751, 1281, 751)])
        self.assertEqual(self.released_log(), [{"rect": [1281, 751, 1281, 751], "afterExit": True}])

    def test_cursor_after_exit_frees_even_when_owner_was_human_in_front(self):
        w = self.game_in_front()
        self.fake.idle = 300
        w.owner = "Human"
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.clip = (740, 460, 740, 460)
        w.tick()
        self.assertEqual(self.fake.released, [])
        w.cursor_after_exit()
        self.assertEqual(self.fake.released, [(740, 460, 740, 460)])

    def test_cursor_release_refused_is_not_logged_as_freed(self):
        w = self.game_in_front(hwnd=0)
        self.fake.client[10] = [(100, 100, 1380, 820)]
        self.fake.clip, self.fake.release_ok = (740, 460, 740, 460), False
        w.tick()
        self.assertEqual(self.released_log(), [])
        self.assertIn("harness.cursor_clipped", self.kinds(self.run_dir))


class UnattachedTests(HostTestCase):
    def no_process(self):
        create = self.fake.on_create

        def delay(argv, cwd, hidden):
            if argv[0] == str(self.P.steam_exe):
                return self.fake.spawn("steam.exe", argv[0], alive=False).pid
            return create(argv, cwd, hidden)

        self.fake.on_create = delay
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        run = self.run_dirs()[-1]
        self.assertNotIn("pid", jsonio.read(run / "run.json"))
        self.assertIsNotNone(lab.lock_info(self.P))
        return run

    def check_result(self, run, status):
        stop = jsonio.read(run / "stop.json")
        self.assertTrue(stop["failure"])
        self.assertIsNone(stop["diffAfterSettle"]["registry"])
        self.assertFalse(launcher.unchanged(stop["diffAfterSettle"]))
        self.assertEqual(stop["registryAfterSettle"], status)
        self.assertTrue((run / "keep").is_file())
        self.assertIsNone(lab.lock_info(self.P))
        text, ok = launcher.ended_report(self.P, run.name)
        self.assertFalse(ok)
        self.assertIn("registry snapshot", text)

    def test_never_started(self):
        run = self.no_process()
        with mock.patch.object(baseline, "_regwatch", return_value={"status": "match"}) as read:
            self.clock.advance(launcher.QUIET_S + 5)
            read.assert_called_once()
        self.check_result(run, "match")

    def test_late_process_restarts_quiet_period_before_comparison(self):
        run = self.no_process()
        with mock.patch.object(baseline, "_regwatch", return_value={"status": "changed"}) as read:
            self.clock.advance(180)
            late = self.fake.spawn(GAME_EXE, self.P.game_exe, game_cmdline(self.P, []), ppid=STEAM_PID)
            self.clock.advance(160)
            self.assertIn(late.pid, self.fake.terminated)
            self.assertIsNotNone(lab.lock_info(self.P))
            read.assert_not_called()
            self.clock.advance(launcher.QUIET_S - 150)
            read.assert_called_once()
        self.check_result(run, "changed")

    def test_failed_read_cannot_verify_or_hold_lock_forever(self):
        run = self.no_process()
        with mock.patch.object(baseline, "_regwatch", side_effect=baseline.BaselineError("unavailable")):
            self.clock.advance(launcher.QUIET_S + 5)
        self.check_result(run, "unverified")

    def test_game_start_during_read_invalidates_the_result(self):
        run = self.no_process()
        def read(*args):
            self.fake.spawn(GAME_EXE, self.P.game_exe, game_cmdline(self.P, []), ppid=STEAM_PID)
            return {"status": "match"}
        with mock.patch.object(baseline, "_regwatch", side_effect=read):
            self.clock.advance(launcher.QUIET_S + 5)
        self.assertIsNotNone(lab.lock_info(self.P))
        self.assertNotIn("registryAfterSettle", jsonio.read(run / "stop.json"))
        with mock.patch.object(baseline, "_regwatch", return_value={"status": "changed"}):
            self.clock.advance(launcher.QUIET_S + 5)
        self.check_result(run, "changed")

    def test_timeout_skips_comparison(self):
        run = self.no_process()
        set_manifest(self.P, state="6")
        with mock.patch.object(baseline, "_regwatch") as read:
            self.clock.advance(launcher.QUIET_MAX_S + 5)
            read.assert_not_called()
        self.check_result(run, "unverified")

    def test_attached_game_uses_only_regular_watcher(self):
        self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        with mock.patch.object(baseline, "_regwatch") as read:
            self.clock.advance(launcher.QUIET_S + 5)
            read.assert_not_called()
        self.assertNotIn("registryAfterSettle", jsonio.read(self.run_dirs()[-1] / "stop.json"))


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
        # saves-files-3: the first save check isn't the last word after a failed launch
        self.assertIn("The check after Steam settles is still to come", str(cm.exception))
        self.assertIn("rp status shows it", str(cm.exception))

    def test_guard_unfinished(self):
        self.script.finished = False
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't finish", str(cm.exception))

    def step_wall_clock_back(self, after_s=5.0, by_s=3600.0):
        """Moves the wall clock back once, after_s into the launch, as a time sync would."""
        at = self.clock.monotonic() + after_s

        def step():
            if self.clock.monotonic() >= at:
                self.clock.remove(step)
                self.clock.now -= by_s
        self.clock.add(step)

    def test_the_guard_deadline_ignores_a_wall_clock_step(self):
        self.script.guard_at = None
        self.step_wall_clock_back()
        start = self.clock.monotonic()
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't run", str(cm.exception))
        self.assertLess(self.clock.monotonic() - start, launcher.GUARD_DEADLINE_S + 60)

    def test_the_hello_deadline_ignores_a_wall_clock_step(self):
        self.script.hello_at = None
        self.step_wall_clock_back()
        start = self.clock.monotonic()
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the game didn't say hello within", str(cm.exception))
        self.assertLess(self.clock.monotonic() - start, launcher.HELLO_NO_MMHOOK_S + 60)

    HOOKGEN_DONE = "[Info] Starting HookGenerator\r\n[Info] Done.\r\n"

    def test_guard_deadline_outlasts_hookgen_done(self):      # M2 review: protocol-seams-1
        self.script.log_text = "[Info] Starting HookGenerator\r\n"
        self.script.log_later = (100, self.HOOKGEN_DONE)      # a new profile's first boot builds MMHOOK
        self.script.guard_at, self.script.hello_at = 103, 110  # the guard finishes a few seconds after Done.
        handle = self.launch()
        self.assertEqual(self.fake.terminated, [])
        self.assertTrue(self.fake.table[handle.pid].alive)

    def test_guard_gets_thirty_seconds_after_hookgen_done_and_no_more(self):
        self.script.log_text = "[Info] Starting HookGenerator\r\n"
        self.script.log_later = (100, self.HOOKGEN_DONE)
        self.script.guard_at = self.script.hello_at = None
        t0 = self.clock.time()
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't run", str(cm.exception))
        self.assertEqual(self.fake.terminated, [self.game_pid()])
        waited = self.fake.terminated_at[0] - t0
        self.assertGreaterEqual(waited, 100 + launcher.GUARD_DEADLINE_S)
        self.assertLess(waited, 100 + launcher.GUARD_DEADLINE_S + 5)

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

    PATCHING = ("[Message:   BepInEx] Preloader started\r\n"
                "[Info   :   BepInEx] Loaded 1 patcher method from [RunPilot.Guard 0.2.0.0]\r\n"
                "[Info   :   BepInEx] 4 patcher plugins loaded\r\n")

    def test_a_busy_pc_gets_longer_while_bepinex_is_still_patching(self):
        self.script.log_text = self.PATCHING                 # the guard is loaded, and no game code runs yet
        self.script.guard_at, self.script.hello_at = 70, 90
        handle = self.launch()
        self.assertEqual(self.fake.terminated, [])
        self.assertTrue(self.fake.table[handle.pid].alive)

    def test_the_longer_wait_begins_again_after_hookgen(self):
        """A new profile's first boot on a busy PC: HookGenerator is done, and BepInEx patches on for a minute."""
        self.script.log_text = self.PATCHING + "[Info] Starting HookGenerator\r\n"
        self.script.log_later = (100, self.PATCHING + self.HOOKGEN_DONE)
        self.script.guard_at, self.script.hello_at = 160, 165
        handle = self.launch()
        self.assertEqual(self.fake.terminated, [])
        self.assertTrue(self.fake.table[handle.pid].alive)

    def test_the_longer_wait_ends_at_its_own_limit(self):
        self.script.log_text = self.PATCHING
        self.script.guard_at = self.script.hello_at = None
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't run", str(cm.exception))
        started = unix_time(self.fake.table[self.game_pid()].created)
        waited = self.fake.terminated_at[0] - started
        self.assertGreaterEqual(waited, launcher.PRELOADER_LIMIT_S)
        self.assertLess(waited, launcher.PRELOADER_LIMIT_S + 2)

    def test_a_finished_preloader_without_a_finished_guard_ends_at_once(self):
        self.script.log_text = self.PATCHING
        self.script.log_later = (8, self.PATCHING + "[Message:   BepInEx] Preloader finished\r\n")
        self.script.guard_at = self.script.hello_at = None    # the game's own code starts now, unguarded
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        self.assertIn("the guard didn't run", str(cm.exception))
        started = unix_time(self.fake.table[self.game_pid()].created)
        self.assertLess(self.fake.terminated_at[0] - started, 10)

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

    def test_watch_frees_the_cursor_as_soon_as_the_game_exits(self):
        handle = self.launch()
        crash = self.fake.spawn("UnityCrashHandler64.exe", self.P.game_dir / "UnityCrashHandler64.exe",
                                '"%s" --attach %d 0x1234' % (self.P.game_dir / "UnityCrashHandler64.exe", handle.pid),
                                ppid=handle.pid)
        self.fake.client[handle.pid] = [(100, 100, 1380, 820)]
        self.clock.advance(1)
        self.script.exit()
        self.fake.client[handle.pid] = []
        self.fake.clip = (740, 460, 740, 460)                 # the lock the dead game left behind
        self.clock.advance(1)
        self.assertEqual(self.fake.released, [(740, 460, 740, 460)])
        self.assertNotIn(crash.pid, self.fake.terminated)     # freed before the wait for its helpers is over
        released = [r["data"] for r in self.watch_log(handle.run_dir)
                    if r["kind"] == "harness.cursor_released"]
        self.assertEqual(released, [{"rect": [740, 460, 740, 460], "afterExit": True}])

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


class ReviewFixTests(HostTestCase):
    """Task 15 review fixes: holds survive watcher errors, a watcher without the lock ends nothing, the hello
    limit follows this boot, an exit before hello is a failure, and the quiet hold outlasts one error."""

    def hold(self):
        handle = self.launch()
        self.api.on_call["input.release"] = lambda args: {}
        self.api.on_call["time.scale"] = lambda args: {"timeScale": args.get("value")}
        target = self.P.remote_dir / "UserProfiles" / (fixtures.HIS_GUID + ".xml")
        target.write_bytes(fixtures.HIS_XML + b"<!-- changed -->")
        self.assertTrue(launcher.stop(self.P, handle)["held"])
        return handle

    def test_held_run_survives_watcher_errors(self):            # review #3
        handle = self.hold()
        game = self.fake.table[handle.pid]
        with mock.patch.object(self.fake, "listener_pid", side_effect=real_procs.ProcError("access denied")):
            self.clock.advance(5)                                 # a renew hits a Win32 error
        self.assertIn("renew_skipped", self.kinds(handle.run_dir))
        tmm = self.P.tmm_profiles / "Default" / "BepInEx" / "core" / "BepInEx.Preloader.dll"
        self.add_game(4321, ["--doorstop-enable", "true", "--doorstop-target", str(tmm)])
        self.clock.advance(2)                                     # his own game starts during the hold
        self.assertTrue(game.alive)
        self.assertEqual(self.fake.terminated, [])
        self.assertTrue((handle.run_dir / "held.json").exists())
        self.assertFalse((handle.run_dir / "stop.json").exists())
        self.assertEqual(lab.lock_info(self.P)["runId"], handle.run_id)
        renews = len([c for c in self.api.calls if c["path"] == "/v1/lease" and c["body"].get("op") == "renew"])
        self.clock.advance(5)
        self.assertGreater(len([c for c in self.api.calls if c["path"] == "/v1/lease"
                                and c["body"].get("op") == "renew"]), renews, "the hold keeps renewing")

    def test_his_own_game_next_to_a_held_one_does_not_cost_it_its_lease(self):
        """The watcher takes a second game for a fault on every look, and the lease is kept all the same (#247)."""
        def renews():
            return len([c for c in self.api.calls if c["path"] == "/v1/lease" and c["body"].get("op") == "renew"])
        handle = self.hold()
        self.add_game(4321, [])
        self.clock.advance(2)
        self.assertIn("held_error", self.kinds(handle.run_dir), "the second game is a fault")
        before = renews()
        self.clock.advance(20)
        self.assertGreaterEqual(renews() - before, 8)
        self.assertTrue(self.fake.table[handle.pid].alive and self.fake.table[4321].alive)

    def test_a_held_run_gets_a_new_lease_when_its_own_lapsed(self):
        """Nobody can renew a lapsed lease, and the orphan exit counts from there: the game would end itself, and Steam
        would upload the changed file without his answer."""
        handle = self.hold()
        before = jsonio.read(handle.run_dir / "held.json")
        self.api.lapse()
        self.clock.advance(5)
        live, held = self.api._live_lease(), jsonio.read(handle.run_dir / "held.json")
        self.assertIsNotNone(live, "nobody has the lease: the game ends itself without his answer")
        self.assertNotEqual(live["id"], before["leaseId"])
        self.assertEqual(held, dict(before, leaseId=live["id"]), "rp stop --yes quits with the lease in held.json")
        result = launcher.stop(self.P, launcher.attach(self.P, handle.run_id, lease=False), yes=True)
        self.assertEqual((result["exit"]["reason"], self.fake.terminated), ("quit-requested", []))

    def test_a_hold_says_once_why_it_could_not_renew(self):
        """And again when the trouble comes back. In between the lease lived on, and there was nothing to say."""
        handle = self.hold()
        for why, answer in (("access denied", {"side_effect": real_procs.ProcError("access denied")}),
                            ("the API listener isn't the game's", {"return_value": None}),
                            ("the API listener isn't the game's", {"return_value": handle.pid + 1})):
            seen, asked = len(self.watch_log(handle.run_dir)), len(self.api.calls)
            with mock.patch.object(self.fake, "listener_pid", **answer):
                self.clock.advance(7)
            self.assertEqual(len(self.api.calls), asked, "whoever listens there isn't asked")
            self.clock.advance(20)
            said = [(r["kind"], r["data"]) for r in self.watch_log(handle.run_dir)[seen:]]
            self.assertEqual(said, [("renew_skipped", {"why": why})])
            self.assertIn(len(self.api.calls) - asked, (10, 11), "every 2 s")

    def test_a_hold_waits_for_a_lease_that_somebody_else_has(self):
        handle = self.hold()
        other = self.api.lapse(to="somebody")
        self.clock.advance(20)
        self.assertEqual(self.api._live_lease()["id"], other)
        said = [r["data"] for r in self.watch_log(handle.run_dir) if r["kind"] == "renew_failed"]
        self.assertEqual(said, [{"kind": "conflict"}], "one line for as long as it goes on")
        self.api.lapse()
        self.clock.advance(5)
        self.assertEqual(self.api._live_lease()["id"], jsonio.read(handle.run_dir / "held.json")["leaseId"])

    def test_watch_without_the_lock_ends_nothing(self):           # review #4
        run_dir = self.new_run()
        self.add_game(4322, self.ours_args(run_dir))
        run = watch.Run(str(run_dir), clock=self.clock)
        for _ in range(int(watch.ADOPT_WAIT_S / 0.25) + 8):
            run.step()
            self.clock.advance(0.25)
        self.assertTrue(run.done)
        self.assertEqual(self.fake.terminated, [])
        self.assertIn("lock_not_held", self.kinds(run_dir))
        self.assertNotIn("watching", self.kinds(run_dir))

    def test_watch_refuses_a_collected_run(self):                # review #4
        run_dir = self.new_run()
        jsonio.write_atomic(run_dir / "stop.json", {"exit": "gone"})
        with lab.Lock(self.P, run_dir.name) as lock:
            run = watch.Run(str(run_dir), clock=self.clock)
            run.step()
            self.assertTrue(run.done)
        self.assertNotIn("watching", self.kinds(run_dir))

    def test_hello_waits_longer_after_hookgen_ran(self):          # review #8
        mmhook = profile_dir(self.P, "smoke") / "BepInEx" / "plugins" / "MMHOOK"
        mmhook.mkdir(parents=True, exist_ok=True)
        (mmhook / "MMHOOK_RoR2.dll").write_bytes(b"MZ")            # HookGenerator has written it this boot
        self.script.log_text = "[Info] Starting HookGenerator\r\n"
        self.script.guard_at, self.script.hello_at = 250, 400
        handle = self.launch()
        self.assertEqual(self.fake.terminated, [])
        self.assertTrue(self.fake.table[handle.pid].alive)

    def test_after_hello_a_window_he_clicks_is_his(self):         # boot is over at hello
        handle = self.launch()
        self.fake.idle = 300
        self.fake.fg_hwnd, self.fake.hwnd_pid[0x77] = 0x77, handle.pid
        self.clock.advance(1)
        self.assertIn("focus_user", self.kinds(handle.run_dir))
        self.assertEqual(self.fake.demoted, [])

    def after_exit(self, end):
        """Launches, ends the game with end(script, run_dir), lets the watcher collect: (stop.json, run dir)."""
        handle = self.launch()
        self.clock.advance(1)
        end(self.script, handle.run_dir)
        self.clock.advance(launcher.CHILD_GRACE_S + 2)
        return jsonio.read(handle.run_dir / "stop.json"), handle.run_dir

    def assert_quiet_hold(self, run_dir):
        info = lab.lock_info(self.P)
        self.assertIsNotNone(info, "the lock is released: no quiet hold")
        self.assertEqual((info["runId"], info["alive"]), (run_dir.name, True))
        self.assertIn("settling", self.kinds(run_dir))

    def test_safety_exit_after_hello_is_a_failure_with_a_quiet_hold(self):   # M2 review: protocol-seams-3
        for reason in ("signin-not-lab", "lobby"):
            with self.subTest(reason=reason):
                self.setUp()
                stop, run_dir = self.after_exit(lambda script, d, r=reason: script.exit(r, code=3))
                self.assertIn(reason, stop.get("failure") or "", stop)
                self.assert_quiet_hold(run_dir)
                self.tearDown()
        self.setUp()

    def test_crash_after_hello_is_a_failure_with_a_quiet_hold(self):
        def crash(script, run_dir):
            script.proc.alive, script.proc.code = False, -1073741819      # no exit.json
        stop, run_dir = self.after_exit(crash)
        self.assertIn("without an exit record", stop.get("failure") or "", stop)
        self.assert_quiet_hold(run_dir)

    # An error while the run was collected was only logged, and the lab was let go with no save check and no stop.json.
    CLEAN_REGISTRY = {"changed": [], "added": [], "removed": [], "lastWriteChanged": False, "unityKeyAppeared": False,
                      "deviceId": "unchanged"}

    def quits(self, script, run_dir):
        jsonio.write_atomic(run_dir / "registry-check.json", self.CLEAN_REGISTRY)     # the fake host has no regwatch
        script.exit("quit-requested")

    def test_a_collect_that_fails_still_checks_the_saves(self):
        with mock.patch.object(launcher, "collect", side_effect=RuntimeError("boom")):
            stop, run_dir = self.after_exit(self.quits)
        self.assertIsInstance(stop, dict, "no stop.json: nobody would know the check is missing")
        self.assertTrue(launcher.unchanged(stop["diff"]), stop)
        self.assertEqual(stop["collectError"], "RuntimeError")
        self.assertTrue((run_dir / "keep").exists())
        self.assertIsNone(lab.lock_info(self.P), "the lab is let go all the same")

    def test_a_game_the_watcher_ended_is_no_crash_after_a_failed_collect_either(self):
        self.script.guard_at = None
        with mock.patch.object(launcher, "collect", side_effect=RuntimeError("boom")), \
                self.assertRaises(launcher.LaunchError):
            self.launch()
        self.assertEqual(jsonio.read(self.run_dirs()[-1] / "stop.json")["exit"], "terminated")

    def test_a_launch_error_from_the_collect_is_no_reason_to_try_for_ever(self):
        """A step that raises one ends the game; here the game is gone, and the step came round again without end."""
        with mock.patch.object(launcher, "collect", side_effect=launcher.LaunchError("boom")) as collect:
            stop, _ = self.after_exit(self.quits)
        self.assertEqual(collect.call_count, 1)
        self.assertTrue(launcher.unchanged(stop["diff"]), stop)
        self.assertIsNone(lab.lock_info(self.P))

    def test_a_save_check_that_fails_with_the_collect_is_said(self):
        self.verify.side_effect = baseline.BaselineError("no manifest")
        stop, run_dir = self.after_exit(lambda script, d: script.exit("quit-requested"))
        self.assertIsInstance(stop, dict)
        self.assertIn("no manifest", stop["diff"]["error"])
        self.assertTrue((run_dir / "keep").exists())
        self.assertFalse(launcher.ended_report(self.P, run_dir.name)[1])

    def test_a_crash_whose_collect_fails_is_checked_again_once_steam_settles(self):
        def crash(script, run_dir):
            jsonio.write_atomic(run_dir / "registry-check.json", self.CLEAN_REGISTRY)
            script.proc.alive, script.proc.code = False, -1073741819
        with mock.patch.object(launcher, "collect", side_effect=RuntimeError("boom")):
            stop, run_dir = self.after_exit(crash)
        self.assertIn("without an exit record", stop.get("failure") or "", stop)
        self.assert_quiet_hold(run_dir)
        self.clock.advance(launcher.QUIET_S + 5)
        stop = jsonio.read(run_dir / "stop.json")
        self.assertTrue(launcher.unchanged(stop["diffAfterSettle"]), stop)
        self.assertEqual(stop["collectError"], "RuntimeError")

    def test_an_error_after_stop_json_keeps_what_it_says(self):
        real = launcher.collect

        def late(*args, **kw):
            real(*args, **kw)
            raise RuntimeError("boom")
        with mock.patch.object(launcher, "collect", side_effect=late):
            stop, run_dir = self.after_exit(lambda script, d: script.exit("quit-requested"))
        self.assertEqual(stop["exit"]["reason"], "quit-requested")
        self.assertEqual(stop["collectError"], "RuntimeError")
        self.assertEqual(self.verify.call_count, 1, "the check that was made counts")

    def test_clean_exits_release_the_lock_at_once(self):
        for reason in ("quit-requested", "orphan", "quit-intercepted"):
            with self.subTest(reason=reason):
                self.setUp()
                stop, run_dir = self.after_exit(lambda script, d, r=reason: script.exit(r))
                self.assertIsNone(stop.get("failure"), stop)
                self.assertIsNone(lab.lock_info(self.P))
                self.tearDown()
        self.setUp()

    def test_a_game_rp_stop_had_to_end_isnt_a_crash(self):
        def killed_by_stop(script, run_dir):
            jsonio.write_atomic(run_dir / "stopping.json", {"by": "rp stop"})
            script.proc.alive, script.proc.code = False, 1
        stop, run_dir = self.after_exit(killed_by_stop)
        self.assertIsNone(stop.get("failure"), stop)
        self.assertIsNone(lab.lock_info(self.P))

    def test_exit_before_hello_is_a_failure_with_a_quiet_hold(self):    # review #9
        self.script.hello_at = None

        def die():
            proc = self.script.proc
            if proc is not None and proc.alive and self.clock.time() - self.script.t0 >= 2.5:
                self.script.exit("guard:LoadUserProfiles: not armed")
                self.clock.remove(die)

        self.clock.add(die)
        with self.assertRaises(launcher.LaunchError) as cm:
            self.launch()
        run_dir = self.run_dirs()[-1]
        stop = jsonio.read(run_dir / "stop.json")
        self.assertIn("guard:LoadUserProfiles: not armed", stop.get("failure") or "", stop)
        self.assertIn("guard:LoadUserProfiles: not armed", str(cm.exception))
        info = lab.lock_info(self.P)
        self.assertEqual((info["runId"], info["alive"]), (run_dir.name, True), "the quiet hold follows")
        self.assertIn("settling", self.kinds(run_dir))

    def test_quiet_hold_outlasts_one_error(self):                 # review #10
        self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        run_dir = self.run_dirs()[-1]
        verifies = self.verify.call_count
        with mock.patch.object(launcher, "state_flags", side_effect=PermissionError("appmanifest is being rewritten")):
            self.clock.advance(2)
        self.assertIsNotNone(lab.lock_info(self.P), "one error must not release the hold")
        self.clock.advance(launcher.QUIET_S + 5)
        self.assertIsNone(lab.lock_info(self.P))
        self.assertEqual(self.verify.call_count, verifies + 1, "the settle check still ran")
        self.assertIn("diffAfterSettle", jsonio.read(run_dir / "stop.json"))

    def test_a_file_steam_keeps_open_only_delays_the_settle_check(self):
        """Giving the check up over that let the next launch take its baseline over whatever Steam had changed."""
        self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        run_dir, verifies = self.run_dirs()[-1], self.verify.call_count
        with mock.patch.object(launcher, "state_flags", side_effect=launcher.SteamFileLocked("Steam has it locked")):
            self.clock.advance(launcher.QUIET_S + 30)
            self.assertIsNotNone(lab.lock_info(self.P), "the check was given up")
            self.clock.advance(launcher.QUIET_MAX_S)
        self.assertIsNone(lab.lock_info(self.P), "the hold has no upper bound")
        stop = jsonio.read(run_dir / "stop.json")
        self.assertEqual(self.verify.call_count, verifies + 1)
        self.assertNotIn("error", stop["diffAfterSettle"])
        self.assertIs(stop["settleTimedOut"], True)

    lasting_error = PermissionError("appmanifest locked")

    def test_quiet_hold_gives_up_on_a_lasting_launch_error_too(self):
        self.lasting_error = launcher.LaunchError("no such run")
        self.test_quiet_hold_gives_up_on_a_lasting_error_but_keeps_the_run()

    def test_quiet_hold_gives_up_on_a_lasting_error_but_keeps_the_run(self):   # review #10
        self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        run_dir = self.run_dirs()[-1]
        with mock.patch.object(launcher, "state_flags", side_effect=self.lasting_error):
            self.clock.advance(launcher.QUIET_S + 30)
        self.assertIsNone(lab.lock_info(self.P))
        settle = jsonio.read(run_dir / "stop.json")["diffAfterSettle"]
        self.assertIn("the settle check didn't run", settle["error"])
        self.assertTrue((run_dir / "keep").exists())
        self.assertIn("the settle check didn't run", launcher.last_run_warning(self.P) or "",
                      "the next launch hides what it would have found")

    # M2 review (pc-processes-quiet-hold-endless): Steam that never settles must not hold the lab, or keep the
    # PC awake, for ever.
    def test_quiet_hold_is_capped_when_steam_never_settles(self):
        self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        run_dir = self.run_dirs()[-1]
        verifies = self.verify.call_count
        set_manifest(self.P, state="6")                                  # an update that never finishes
        self.clock.advance(launcher.QUIET_MAX_S - 20)
        self.assertIsNotNone(lab.lock_info(self.P))
        self.clock.advance(40)
        self.assertIsNone(lab.lock_info(self.P), "the hold has no upper bound")
        stop = jsonio.read(run_dir / "stop.json")
        self.assertEqual(self.verify.call_count, verifies + 1, "the saves are still checked before the release")
        self.assertIn("diffAfterSettle", stop)
        self.assertIs(stop.get("settleTimedOut"), True)
        self.assertTrue((run_dir / "keep").exists())
        text, ok = launcher.ended_report(self.P, run_dir.name)
        self.assertIn("Steam hadn't gone quiet", text)
        self.assertFalse(ok, "a check made before Steam settled proves nothing")

    def test_the_pc_may_sleep_during_the_quiet_hold(self):
        self.script.guard_at = None
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        self.assertIsNotNone(lab.lock_info(self.P))
        self.assertIs(self.fake.awake[-1], False, self.fake.awake)


if __name__ == "__main__":
    unittest.main()
