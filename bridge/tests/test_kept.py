"""Issue #89: keeping a game warm at the title across commands, leaving a failed step open for inspection,
starting a new launch while the last result is read, and ensuring a kept game never gives the final verdict."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runpilot import (baseline, checks, cli, client, drafts, jsonio, lab, launcher, mcp_server, procs, profiles,
                      ready, redact, report, rounds, scenario, steps, watch)
from tests import fake_game, fake_host, fixtures, test_mcp, test_redact, test_report, test_rounds, test_scenario

SHORT = test_rounds.SHORT
TRACE = "BepInEx/trace*.json"
BASE = test_rounds.BASE


class KeptWarmReuseTests(test_rounds.RoundsTestCase):
    """Keeping a game warm at the title with --keep and reusing it in the next command."""

    def setUp(self):
        super().setUp()
        self.attaches = []
        self.started_runs = []
        real_close = test_scenario.FakeHandle.close

        def release_close(handle, release=True):
            real_close(handle, release=release)
            if release and handle.keeper is not None and handle.keeper.lease_id is not None:
                try:
                    handle.client.lease("release", "rp", handle.keeper.lease_id)
                except client.RunPilotError:
                    pass
                handle.keeper.lease_id = None

        patcher = mock.patch.object(test_scenario.FakeHandle, "close", release_close)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(launcher, "attach", self.fake_attach)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(launcher, "start", self.fake_start)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(launcher, "await_ready", self.fake_await_ready)
        patcher.start()
        self.addCleanup(patcher.stop)
        self._pending_started = {}

    def fake_attach(self, paths, run_id=None, lease=True):
        self.attaches.append((run_id, lease))
        handle = next((h for h in reversed(self.handles) if run_id is None or h.run_id == run_id), None)
        if handle is None:
            raise launcher.LaunchError("no run is live")
        if lease:
            launcher.refuse_held(handle.run_id, handle.run_dir)
        if handle.proc.wait(0):
            raise launcher.LaunchError("run %s's game isn't running" % handle.run_id)
        handle.closed = False
        if lease:
            handle.keeper = test_scenario.FakeKeeper(handle.client.lease("acquire", "rp")["lease"]["id"])
        return handle

    def fake_start(self, paths, profile, label="", reason="", scenario=None, **kw):
        run_id = "20261209-10150%d-%s" % (len(self.handles) + len(self._pending_started), profile)
        run_dir = self.P.lab_root / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        self.started_runs.append({"run_id": run_id, "profile": profile, "label": label, "reason": reason,
                                  "scenario": scenario})
        self._pending_started[run_id] = (profile, label, reason, scenario)
        return launcher.Started(paths, run_id, run_dir, None)

    def fake_await_ready(self, paths, run_id):
        info = self._pending_started.pop(run_id, None)
        if info is None:
            raise launcher.LaunchError("no starting run %s" % run_id)
        profile, label, reason, sc_info = info
        handle = self.fake_launch(paths, profile, label=label, reason=reason, scenario=sc_info)
        # Keep the same run_id and run_dir that start() returned.
        handle.run_id = run_id
        handle.run_dir = self.P.lab_root / "runs" / run_id
        handle.run_dir.mkdir(parents=True, exist_ok=True)
        return handle

    def test_prelaunch_keeps_collect(self):
        job = self.job(SHORT + "\ncollect: ['" + TRACE + "']\n", variants=None)
        self.play(job, prelaunch=True)
        self.assertIn(TRACE, self.launches[0]["scenario"].get("collect", []))
        self.assertTrue(self.started_runs, "Expected the second variant to prelaunch")
        self.assertIn(TRACE, self.started_runs[0]["scenario"].get("collect", []),
                      "The first launch requested the trace, the second lost it")
        self.assertIn(TRACE, self.started_runs[-1]["scenario"]["collect"])
        starting = launcher.kept_info(self.P, self.started_runs[-1]["run_id"])
        self.assertIn(TRACE, starting["collect"])

    def test_collect_refuses_a_starting_game_without_the_baseline(self):
        self.play(self.job(), prelaunch=True)
        run_id = self.started_runs[0]["run_id"]
        kept = launcher.kept_info(self.P, run_id)
        kept.pop("collect", None)     # also covers starting records written by older builds
        job = self.job(SHORT + "\ncollect: ['" + TRACE + "']\n")
        player = rounds._Player(self.P, [job], False, self.said.append, True)
        self.assertIn("baseline", player._kept_mismatch(run_id, kept, player.todo[0]))

    def test_collect_includes_later_jobs_sharing_a_prelaunch(self):
        first = self.job(variants=("mod-off",))
        second = self.job()
        third = self.job(SHORT + "\ncollect: ['" + TRACE + "']\n")
        self.play(first, second, third, prelaunch=True)
        self.assertEqual(self.started_runs[0]["scenario"]["collect"], [TRACE])
        self.assertEqual(len(self.launches), 2)

    def test_warm_job_must_cover_later_jobs_too(self):
        self.play(self.job(), keep=True)
        self.play(self.job(), self.job(SHORT + "\ncollect: ['" + TRACE + "']\n"))
        self.assertEqual(len(self.launches), 2)
        self.assertEqual(self.launches[1]["scenario"]["collect"], [TRACE])

    def test_collect_finalizes_earlier_sets_with_their_own_patterns(self):
        text = SHORT + "\ncollect: ['" + TRACE + "', 'BepInEx/missing.log']\n"
        [first] = self.play(self.job(text), keep=True)
        run_id = first["variants"][0]["run_id"]
        trace = {"source": "BepInEx/trace1.json"}
        self.stop_answers[run_id] = {
            "runId": run_id, "exit": {"reason": "quit-requested"}, "diff": dict(self.CLEAN),
            "collectedFiles": [trace, {"source": "BepInEx/unrelated.txt"}],
            "collectMissing": ["BepInEx/missing.log"],
        }
        [second] = self.play(self.job(SHORT + "\ncollect: ['" + TRACE + "']\n"))
        self.assertEqual(len(self.launches), 1)
        before = self.written(first)["variants"][0]
        after = second["variants"][0]
        self.assertEqual(before["collected_files"], [trace])
        self.assertEqual(before["collect_missing"], ["BepInEx/missing.log"])
        self.assertEqual(after["collected_files"], [trace])
        self.assertEqual(after["collect_missing"], [])

    def test_new_trace_request_needs_a_baseline(self):
        self.play(self.job(), keep=True)
        job = self.job(SHORT + "\ncollect: ['" + TRACE + "']\n")
        self.play(job)
        self.assertEqual(len(self.launches), 2,
                         "An already-running game without a trace baseline was reused")
        self.assertIn(TRACE, self.launches[1]["scenario"].get("collect", []))

    def test_keep_leaves_game_at_title_and_next_command_reuses_it(self):
        # Command 1: run with keep=True
        [rs1] = self.play(self.job(), keep=True)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.stops, [], "kept game is not stopped")
        self.assertEqual(self.commands(self.games[0])[-1], "run.end")
        self.assertTrue(self.handles[0].closed, "lease released so next command or rp stop can attach")
        run_id = rs1["variants"][0]["run_id"]
        kept = launcher.kept_info(self.P, run_id)
        self.assertIsNotNone(kept)
        self.assertEqual(kept["state"], "title")
        self.assertEqual(kept["runs"], 1)
        self.assertNotIn("token", json.dumps(kept))
        self.assertNotIn("leaseId", json.dumps(kept))
        # While open, set 1 is pending and NEVER PASS.
        self.assertTrue(rs1["variants"][0].get("pending"))
        self.assertTrue(rs1["variants"][0]["game"]["kept"])
        self.assertEqual(rs1["verdicts"]["mod-on"], "INCONCLUSIVE")
        self.assertEqual(report.overall(rs1)[0], "INCONCLUSIVE")

        # Command 2: matching scenario reuses the warm game and stops it at the end.
        [rs2] = self.play(self.job())
        self.assertEqual(len(self.launches), 1, "no second launch")
        self.assertEqual(self.stops, [run_id], "game stopped once at the end of command 2")
        self.assertIsNone(launcher.kept_info(self.P, run_id), "kept.json cleared at stop")
        self.assertEqual(rs2["variants"][0]["run_id"], run_id)
        self.assertEqual(rs2["variants"][0]["game"]["nth"], 2)
        self.assertTrue(rs2["variants"][0]["game"]["kept"])
        self.assertTrue(rs2["variants"][0]["startup_logs"], "startup logs from run 1 carried over")
        # Both sets have the final save check, and NEITHER grades PASS (kept game never gives final verdict).
        rs1_final = self.written(rs1)
        self.assertNotIn("pending", rs1_final["variants"][0])
        saves1 = next(r for r in rs1_final["rows"]["mod-on"] if r.get("kind") == "saves_unchanged")
        self.assertEqual(saves1["status"], "PASS")
        self.assertEqual(rs1_final["verdicts"]["mod-on"], "INCONCLUSIVE")
        self.assertEqual(report.overall(rs1_final)[0], "INCONCLUSIVE")
        saves2 = next(r for r in rs2["rows"]["mod-on"] if r.get("kind") == "saves_unchanged")
        self.assertEqual(saves2["status"], "PASS")
        self.assertEqual(rs2["verdicts"]["mod-on"], "INCONCLUSIVE")
        self.assertEqual(report.overall(rs2)[0], "INCONCLUSIVE")

    def test_kept_game_enforces_four_run_limit_across_commands(self):
        # Play 3 runs with keep=True (runs 1, 2, 3), then 4th run with keep=True cannot stay open.
        for expected_nth in (1, 2, 3):
            [rs] = self.play(self.job(), keep=True)
            self.assertEqual(rs["variants"][0]["game"]["nth"], expected_nth)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.stops, [])
        [rs4] = self.play(self.job(), keep=True)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(rs4["variants"][0]["game"]["nth"], 4)
        self.assertEqual(len(self.stops), 1, "4th run stops instead of keeping")
        self.assertIsNone(launcher.find_kept(self.P)[1])

    def test_mismatching_toggles_stops_warm_game_and_launches_fresh(self):
        [rs1] = self.play(self.job(variants=("mod-on",)), keep=True)
        run1 = rs1["variants"][0]["run_id"]
        [rs2] = self.play(self.job(variants=("mod-off",)))
        self.assertEqual(len(self.launches), 2)
        self.assertEqual(self.stops[0], run1)
        self.assertNotEqual(rs2["variants"][0]["run_id"], run1)
        self.assertFalse((rs2["variants"][0].get("game") or {}).get("kept", False))
        self.assertEqual(rs2["verdicts"]["mod-off"], "PASS")
        # Command 1's set was finalized when its warm game stopped.
        rs1_final = self.written(rs1)
        self.assertNotIn("pending", rs1_final["variants"][0])
        self.assertEqual(next(r for r in rs1_final["rows"]["mod-on"] if r.get("kind") == "saves_unchanged")["status"], "PASS")

    def test_fresh_flag_stops_warm_game_and_gives_final_pass(self):
        [rs1] = self.play(self.job(), keep=True)
        run1 = rs1["variants"][0]["run_id"]
        [rs2] = self.play(self.job(variants=None), fresh=True)
        self.assertEqual(len(self.launches), 3, "1 kept + 2 fresh A/B launches")
        self.assertEqual(self.stops[0], run1)
        self.assertEqual(rs2["verdicts"], {"mod-off": "PASS", "mod-on": "PASS"})
        self.assertEqual(report.overall(rs2)[0], "PASS")

    def test_outside_mutating_call_disqualifies_warm_game_but_readonly_allows_reuse(self):
        [rs1] = self.play(self.job(), keep=True)
        run_dir = self.handles[0].run_dir
        # Read-only call in calls.jsonl -> still reused!
        jsonio.append_jsonl(run_dir / "calls.jsonl", {"command": "state.get", "by": "rp", "ok": True})
        [rs2] = self.play(self.job(), keep=True)
        self.assertEqual(len(self.launches), 1, "read-only call does not block reuse")
        self.assertEqual(rs2["variants"][0]["game"]["nth"], 2)
        # Mutating call in calls.jsonl -> stops warm game and launches fresh!
        jsonio.append_jsonl(run_dir / "calls.jsonl", {"command": "console.run", "by": "rp", "ok": True})
        [rs3] = self.play(self.job())
        self.assertEqual(len(self.launches), 2, "mutating call outside scenario forces fresh launch")
        self.assertEqual(rs3["verdicts"]["mod-on"], "PASS")

    def test_steam_change_before_reuse_holds_and_stops_play(self):
        [rs1] = self.play(self.job(), keep=True)
        run1 = rs1["variants"][0]["run_id"]
        self.steam_changed = ["remote/UserProfiles/x.xml"]
        self.stop_answers[run1] = {"held": True, "steam_changed": ["remote/UserProfiles/x.xml"], "paused": True}
        sets = self.play(self.job())
        self.assertEqual(sets, [], "second command did not launch after held stop")
        self.assertEqual(len(self.launches), 1)
        self.assertIn("held for your decision", self.over)
        self.assertIsNotNone(self.written(rs1)["held"])

    # On exit code 3 alone the MCP server puts "STOP and tell Mentalize" first (#247).
    def scenario_run(self):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(["scenario", "run", str(self.write(SHORT)), "--variant", "mod-on"], out=out)
        return code, out.getvalue()

    def test_a_kept_game_whose_stop_is_held_gives_the_next_command_exit_code_3(self):
        """No result set of that command shows it, because none of its games started."""
        [rs1] = self.play(self.job(), keep=True)
        run1 = rs1["variants"][0]["run_id"]
        self.steam_changed = ["remote/UserProfiles/x.xml"]
        self.stop_answers[run1] = {"held": True, "steam_changed": self.steam_changed, "paused": True}
        code, text = self.scenario_run()
        self.assertEqual((code, len(self.launches)), (3, 1), text)
        self.assertIn("rp stop %s --yes ends it" % run1, text)

    def test_a_kept_game_that_was_held_meanwhile_gives_exit_code_3_too(self):
        [rs1] = self.play(self.job(), keep=True)
        jsonio.write_atomic(self.handles[0].run_dir / "held.json", {"steamChanged": ["a"]})
        code, text = self.scenario_run()
        self.assertEqual((code, len(self.launches)), (3, 1), text)
        self.assertIn("rp stop %s --yes ends it" % rs1["variants"][0]["run_id"], text)

    def test_a_starting_game_that_was_held_meanwhile_ends_the_play_and_stays_as_it_is(self):
        """Taken over, waited for or in the way: the run is his to decide on (#247)."""
        self.play(self.job(), prelaunch=True)
        run2 = self.started_runs[0]["run_id"]
        with mock.patch.object(launcher, "await_ready", side_effect=launcher.InUse("somebody else drives run %s" % run2)):
            self.assertEqual(self.play(self.job()), [])
        self.assertEqual((self.over, len(self.launches)), ("somebody else drives run %s" % run2, 1))
        self.assertEqual(launcher.kept_info(self.P, run2)["state"], "starting")
        held = launcher.HeldRun(launcher.held_text(run2))
        jsonio.write_atomic(self.P.lab_root / "runs" / run2 / "held.json", {"steamChanged": ["a"]})
        for variants in (("mod-on",), ("mod-off",)):         # the kept game fits the first, and is in the second's way
            with self.subTest(variants=variants), mock.patch.object(launcher, "await_ready", side_effect=held), \
                    mock.patch.object(launcher, "attach", side_effect=held):
                self.assertEqual(self.play(self.job(variants=variants)), [])
                self.assertEqual(self.over, launcher.held_text(run2))
                self.assertEqual(len(self.launches), 1)
                self.assertEqual(launcher.kept_info(self.P, run2)["state"], "starting")

    def test_a_prestarted_game_that_was_held_or_taken_meanwhile_ends_the_play(self):
        for kind in (launcher.HeldRun, launcher.InUse):
            with self.subTest(kind=kind.__name__):
                def gone(paths, run_id):
                    raise kind(launcher.held_text(run_id))
                launches, starts = len(self.launches), len(self.started_runs)
                with mock.patch.object(launcher, "await_ready", gone):
                    self.play(self.job(variants=None), prelaunch=True)
                run2 = self.started_runs[-1]["run_id"]
                self.assertEqual((self.over, len(self.launches), len(self.started_runs)),
                                 (launcher.held_text(run2), launches + 1, starts + 1))
                self.assertEqual(launcher.kept_info(self.P, run2)["state"], "starting")
                launcher.clear_kept(self.P, run2)

    def test_dirty_save_when_stopping_warm_game_refuses_next_launch(self):
        [rs1] = self.play(self.job(variants=("mod-on",)), keep=True)
        run1 = rs1["variants"][0]["run_id"]
        self.stop_answers[run1] = {"runId": run1, "exit": {"reason": "quit-requested", "code": 0},
                                   "diff": dict(self.CLEAN, changed=["real.xml"]), "focus": []}
        sets = self.play(self.job(variants=("mod-off",)))
        self.assertEqual(sets, [])
        self.assertEqual(len(self.launches), 1)
        self.assertIn("isn't clean", self.over)
        self.assertEqual(self.written(rs1)["verdicts"]["mod-on"], "FAIL")

    def test_keep_refuses_fresh_scenario(self):
        text = SHORT.replace("watch:", "fresh: true\nwatch:")
        [rs] = self.play(self.job(text), keep=True)
        self.assertEqual(len(self.stops), 1, "fresh scenario is stopped, not kept")
        self.assertIsNone(launcher.find_kept(self.P)[1])
        self.assertEqual(rs["verdicts"]["mod-on"], "PASS")

    def test_keep_on_fail_leaves_failed_step_open_for_inspection(self):
        def fail_act(n, game, args):
            raise fake_game.GameError("internal", 500, "skill failed")
        self.each_run("act", fail_act)
        [rs] = self.play(self.job(), self.job(), keep_on_fail=True)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.stops, [], "failed run left open, not closed")
        self.assertNotIn("run.end", self.commands(self.games[0]), "stays in the failed run, not sent to title")
        self.assertTrue(self.handles[0].closed, "lease released for inspection")
        run_id = rs["variants"][0]["run_id"]
        kept = launcher.kept_info(self.P, run_id)
        self.assertEqual(kept["state"], "failed")
        self.assertIn("skill failed", kept["reason"])
        self.assertIn("left open after a failed step", self.over)
        self.assertTrue(rs["variants"][0].get("pending"))
        self.assertEqual(rs["verdicts"]["mod-on"], "FAIL")

    def test_keep_on_fail_still_holds_if_steam_changed(self):
        def fail_act(n, game, args):
            self.steam_changed = ["remote/UserProfiles/x.xml"]
            raise fake_game.GameError("internal", 500, "skill failed")
        self.each_run("act", fail_act)
        run1 = "20261209-101500-demo"
        self.stop_answers[run1] = {"held": True, "steam_changed": ["remote/UserProfiles/x.xml"], "paused": True}
        [rs] = self.play(self.job(), keep_on_fail=True)
        self.assertEqual(self.stops, [run1], "Steam change triggers normal stop/hold, never left as failed-open")
        self.assertIsNotNone(rs["held"])
        self.assertIsNone(launcher.kept_info(self.P, run1))

    def test_keep_on_fail_still_collects_when_game_died(self):
        self.each_run("act", lambda n, game, args: self.dies(game))
        [rs] = self.play(self.job(), keep_on_fail=True)
        self.assertIsNotNone(self.collected)
        self.assertIsNone(launcher.find_kept(self.P)[1])
        self.assertNotIn("pending", rs["variants"][0])

    def test_prelaunch_starts_next_launch_after_clean_stop_and_next_command_uses_it(self):
        order = []
        real_write = rounds._Player._write

        def track_write(player, job):
            if job.rs and job.rs["variants"] and not job.rs["variants"][0].get("pending"):
                order.append("final_write")
            return real_write(player, job)

        real_start = self.fake_start

        def track_start(*a, **kw):
            order.append("prelaunch_start")
            return real_start(*a, **kw)

        with mock.patch.object(rounds._Player, "_write", track_write), \
                mock.patch.object(launcher, "start", track_start):
            [rs1] = self.play(self.job(), prelaunch=True)
        self.assertEqual(rs1["verdicts"]["mod-on"], "PASS")
        self.assertEqual(len(self.started_runs), 1)
        # Prelaunch started AFTER stop returned clean and BEFORE final grading/write finished!
        self.assertEqual(order, ["prelaunch_start", "final_write"])
        run2 = self.started_runs[0]["run_id"]
        kept = launcher.kept_info(self.P, run2)
        self.assertEqual(kept["state"], "starting")
        self.assertEqual(kept["runs"], 0)

        # Next command attaches to that starting launch via await_ready and gets a fresh PASS!
        [rs2] = self.play(self.job())
        self.assertEqual(rs2["variants"][0]["run_id"], run2)
        self.assertEqual(rs2["variants"][0]["game"]["nth"], 1)
        self.assertFalse((rs2["variants"][0].get("game") or {}).get("kept", False))
        self.assertEqual(rs2["verdicts"]["mod-on"], "PASS")
        self.assertIsNone(launcher.find_kept(self.P)[1])

    def test_prelaunch_overlaps_variant_two_with_variant_one_grading(self):
        [rs] = self.play(self.job(variants=None), prelaunch=True)
        # Variant 1 launched normally, variant 2 prelaunched right after variant 1 stopped, plus post-run prelaunch.
        self.assertEqual(len(self.started_runs), 2)
        self.assertEqual(rs["verdicts"], {"mod-off": "PASS", "mod-on": "PASS"})
        self.assertTrue(rs["comparable"])

    def test_prelaunch_does_not_start_after_dirty_save(self):
        run1 = "20261209-101500-demo"
        self.stop_answers[run1] = {"runId": run1, "exit": {"reason": "quit-requested", "code": 0},
                                   "diff": dict(self.CLEAN, changed=["real.xml"]), "focus": []}
        self.play(self.job(), prelaunch=True)
        self.assertEqual(self.started_runs, [], "never prelaunch after dirty saves")

    def test_kept_game_disqualified_when_not_at_title(self):
        [rs1] = self.play(self.job(), keep=True)
        self.games[0].hello["stage"] = "run"
        [rs2] = self.play(self.job())
        self.assertEqual(len(self.launches), 2, "game not at title is stopped and replaced")
        self.assertEqual(rs2["verdicts"]["mod-on"], "PASS")

    def test_kept_game_disqualified_when_memory_grew_on_low_memory_pc(self):
        [rs1] = self.play(self.job(), keep=True)
        self.handles[0].proc.mb += rounds.GROWN_MB
        with mock.patch.object(rounds.procs, "free_mb", return_value=rounds.FREE_MB - 1):
            [rs2] = self.play(self.job())
        self.assertEqual(len(self.launches), 2)
        self.assertEqual(rs2["verdicts"]["mod-on"], "PASS")

    def test_kept_game_disqualified_when_start_mode_or_console_allow_differs(self):
        [rs1] = self.play(self.job(), keep=True)
        [rs2] = self.play(self.job(SHORT + "start: game\n"))
        self.assertEqual(len(self.launches), 2, "different start mode forces fresh launch")
        self.launches.clear()
        self.play(self.job(), keep=True)
        need_console = SHORT.replace("watch:", "console_allow: [demo_cmd]\nfresh: false\nwatch:")
        self.play(self.job(need_console))
        self.assertEqual(len(self.launches), 2, "missing console_allow forces fresh launch")

    def test_failed_open_run_is_not_reused_or_autoclosed_by_next_command(self):
        self.each_run("act", lambda n, game, args: (_ for _ in ()).throw(fake_game.GameError("internal", 500, "boom")))
        [rs1] = self.play(self.job(), keep_on_fail=True)
        run1 = rs1["variants"][0]["run_id"]
        self.assertEqual(launcher.kept_info(self.P, run1)["state"], "failed")
        # Next scenario run MUST NOT auto-stop or reuse the failed run; its launch hits preflight refusal.
        self.fail_launch = {"mod-on"}
        self.play(self.job())
        self.assertEqual(self.stops, [], "failed-open run was never auto-stopped")
        self.assertEqual(launcher.kept_info(self.P, run1)["state"], "failed")

    def test_ab_scenario_reuses_matching_warm_variant_first(self):
        [rs1] = self.play(self.job(variants=("mod-on",)), keep=True)
        run1 = rs1["variants"][0]["run_id"]
        # Full A/B (mod-off, mod-on): mod-on matches the warm game and reuses it first, then mod-off gets a fresh launch.
        [rs2] = self.play(self.job(variants=None))
        self.assertEqual(len(self.launches), 2, "only 1 new launch for mod-off; mod-on reused warm game")
        by_v = {v["variant"]: v for v in rs2["variants"]}
        self.assertEqual(by_v["mod-on"]["run_id"], run1)
        self.assertTrue(by_v["mod-on"]["game"]["kept"])
        self.assertNotEqual(by_v["mod-off"]["run_id"], run1)
        self.assertEqual(report.overall(rs2)[0], "INCONCLUSIVE", "A/B with a reused variant never grades PASS")


class KeptLauncherAndWatchTests(fake_host.HostTestCase):
    """Real launcher preflight, await_ready, stop_starting, collect and watch settle with kept.json."""

    CLEAN_DIFF = {"changed": [], "added": [], "removed": [], "steam": [], "guard": [],
                  "registry": {"added": [], "changed": [], "removed": [], "deviceId": "unchanged"}}

    def setUp(self):
        super().setUp()
        self.diff = dict(self.CLEAN_DIFF)
        self._patch(baseline, "verify", lambda paths, run_dir: dict(self.diff))

    def _step_until(self, cond, limit=200):
        for _ in range(limit):
            if cond():
                return
            self.clock.sleep(0.5)
        self.fail("watcher condition not met")

    def _write_pending_set(self, run_id, variant="mod-on", kept=True):
        set_id = "20261213-101500-demo"
        v = rounds.blank(variant, 1, ["main"])
        v.update(run_id=run_id, manifest={"seed": 1}, game={"nth": 1, "kept": kept}, pending=True,
                 phases={"main": {"status": "ok", "why": None}})
        rs = {"set_id": set_id, "scenario": "demo", "created": "2026-12-13T10:15:00-05:00",
              "variants": [v], "rows": {variant: [
                  {"name": "saves unchanged", "kind": "saves_unchanged", "status": "INCONCLUSIVE",
                   "expect": "", "evidence": ["the game is still running; its stop answers this"], "data": {}},
                  {"name": checks.KEPT_GAME, "status": "INCONCLUSIVE", "expect": "", "evidence": ["kept"], "data": {}},
              ]},
              "verdicts": {variant: "INCONCLUSIVE"}, "comparable": None, "diffs": [], "held": None}
        out = self.P.lab_root / "results" / set_id / "results.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_atomic(out, rs)
        return set_id, out

    def test_preflight_refuses_while_failed_run_is_open(self):
        handle = self.launch()
        launcher.write_kept(self.P, handle.run_id, {"state": "failed", "runId": handle.run_id,
                                                    "profile": self.profile, "reason": "step 2 failed"})
        problems = launcher.preflight(self.P, self.profile, end_stale=False)
        self.assertTrue(any("left open after a failed step" in p and handle.run_id in p for p in problems), problems)

    def test_stop_on_kept_run_runs_save_check_and_finalizes_set(self):
        handle = self.launch()
        set_id, out = self._write_pending_set(handle.run_id)
        launcher.write_kept(self.P, handle.run_id, {
            "state": "title", "runId": handle.run_id, "profile": self.profile, "runs": 1,
            "sets": [{"set_id": set_id, "variant": "mod-on", "start": 100.0, "asked_saves": True}],
        })
        handle.close(release=True)
        attached = launcher.attach(self.P, handle.run_id)
        result = launcher.stop(self.P, attached)
        self.assertTrue(launcher.unchanged(result["diff"]), result["diff"])
        self.assertIsNone(launcher.kept_info(self.P, handle.run_id))
        self.assertEqual(result["keptWhenEnded"]["state"], "title")
        rs = jsonio.read(out)
        self.assertNotIn("pending", rs["variants"][0])
        saves = next(r for r in rs["rows"]["mod-on"] if r.get("kind") == "saves_unchanged")
        self.assertEqual(saves["status"], "PASS")
        self.assertEqual(rs["verdicts"]["mod-on"], "INCONCLUSIVE", "kept game still never grades PASS")

    def test_orphan_exit_collects_and_finalizes_kept_set(self):
        handle = self.launch()
        set_id, out = self._write_pending_set(handle.run_id)
        launcher.write_kept(self.P, handle.run_id, {
            "state": "title", "runId": handle.run_id, "profile": self.profile, "runs": 1,
            "sets": [{"set_id": set_id, "variant": "mod-on", "start": 100.0, "asked_saves": True}],
        })
        handle.close(release=True)
        # Simulate plugin orphan exit and watcher stepping to collect.
        self.script.exit("orphan", code=0)
        self._step_until(lambda: self.watchers[0].done)
        self.assertIsNone(launcher.kept_info(self.P, handle.run_id))
        rs = jsonio.read(out)
        self.assertEqual(rs["variants"][0]["exit"], {"reason": "orphan", "code": 0})
        self.assertEqual(next(r for r in rs["rows"]["mod-on"] if r.get("kind") == "saves_unchanged")["status"], "PASS")
        self.assertEqual(rs["verdicts"]["mod-on"], "INCONCLUSIVE")

    def test_crash_settle_updates_kept_set_after_quiet_period(self):
        handle = self.launch()
        set_id, out = self._write_pending_set(handle.run_id)
        launcher.write_kept(self.P, handle.run_id, {
            "state": "title", "runId": handle.run_id, "profile": self.profile, "runs": 1,
            "sets": [{"set_id": set_id, "variant": "mod-on", "start": 100.0, "asked_saves": True}],
        })
        handle.close(release=True)
        # Crash without exit.json -> watcher collects, then waits QUIET_S and writes diffAfterSettle.
        self.fake.table[handle.pid].alive = False
        self.fake.table[handle.pid].code = 1
        self._step_until(lambda: (handle.run_dir / "stop.json").exists())
        rs_mid = jsonio.read(out)
        self.assertEqual(rs_mid["verdicts"]["mod-on"], "FAIL", "before settle check completes, saves fail as to come")
        # Now let Steam settle with a dirty save change!
        self.diff = dict(self.CLEAN_DIFF, changed=["after-settle.xml"])
        self.clock.tick(launcher.QUIET_S + 2)
        self._step_until(lambda: self.watchers[0].done)
        rs_after = jsonio.read(out)
        saves = next(r for r in rs_after["rows"]["mod-on"] if r.get("kind") == "saves_unchanged")
        self.assertEqual(saves["status"], "FAIL")
        self.assertTrue(any("after-settle.xml" in e for e in saves["evidence"]), saves["evidence"])

    def test_start_no_wait_and_await_ready(self):
        started = launcher.start(self.P, self.profile, reason="background warm start")
        if started.watcher is not None:
            started.watcher.close()
        handle = launcher.await_ready(self.P, started.run_id)
        self.handles.append(handle)
        self.assertEqual(handle.run_id, started.run_id)
        self.assertIsNotNone(handle.keeper.lease_id)
        result = launcher.stop(self.P, handle)
        self.assertTrue(launcher.unchanged(result["diff"]), result["diff"])

    # A run from rp launch --no-wait stays "starting" until a scenario takes it, also once its game is at the title. Nothing
    # but rp stop --yes may end it while it is held (#247).
    def rp(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda *a, **kw: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def held_while_starting(self):
        handle = self.launch()
        launcher.write_kept(self.P, handle.run_id, {"state": "starting", "runId": handle.run_id, "profile": self.profile})
        handle.close(release=True)
        self._patch(baseline, "steam_check", lambda paths, run_dir: ["remote/x"])
        code, text = self.rp("stop", handle.run_id)
        self.assertEqual(code, 3, text)
        return handle

    def assert_still_held(self, handle):
        self.clock.sleep(5)                              # its watcher sees whatever was asked of it
        self.assertTrue(self.fake.table[handle.pid].alive, "the held game was ended")
        self.assertEqual(self.fake.terminated, [])
        left = {p.name for p in handle.run_dir.iterdir()}
        self.assertIn("held.json", left)
        self.assertEqual(left & {"failed.json", "stopping.json", "stop.json"}, set())

    def test_a_second_rp_stop_leaves_a_held_starting_game_alone(self):
        handle = self.held_while_starting()
        for argv in (["stop"], ["stop", handle.run_id]):
            with self.subTest(argv=argv):
                code, text = self.rp(*argv)
                self.assertEqual(code, 3, text)
                self.assertIn(launcher.held_text(handle.run_id), text)
                self.assertNotIn("stopping", text)
                self.assert_still_held(handle)
        code, text = self.rp("stop", handle.run_id, "--yes")
        self.assertEqual(code, 0, text)
        self.assertFalse(self.fake.table[handle.pid].alive)

    def test_stop_starting_leaves_a_held_game_alone(self):
        handle = self.held_while_starting()
        with self.assertRaises(launcher.HeldRun):
            launcher.stop_starting(self.P, handle.run_id)
        self.assert_still_held(handle)

    def yes_ends_it_unanswered(self, watched, listener):
        self._patch(baseline, "verify", lambda *a, **kw: dict(test_scenario.ScenarioTestCase.CLEAN))
        handle = self.held_while_starting()
        if not watched:
            self.clock.remove(self.watchers[-1].step)
            self.watchers[-1].lock.release()
        asked = len(self.api.calls)
        with mock.patch.object(self.fake, "listener_pid", lambda port: listener):
            code, text = self.rp("stop", handle.run_id)
            self.assertEqual(code, 3, text)
            self.assertTrue(self.fake.table[handle.pid].alive)
            code, text = self.rp("stop", handle.run_id, "--yes")
        self.assertEqual(code, 0, text)
        self.assertIn("the game ended: terminated", text)
        self.assertEqual(self.fake.terminated, [handle.pid])
        self.assertEqual(len(self.api.calls), asked, "whoever listens there isn't given the token")
        self.assertTrue((handle.run_dir / "stop.json").exists())
        self.assertFalse((handle.run_dir / "held.json").exists())

    # Nothing else may end a held game, so his yes has to, also when its API gives no answer (#247).
    def test_yes_ends_a_held_game_that_does_not_answer(self):
        self.yes_ends_it_unanswered(watched=True, listener=None)

    def test_yes_ends_a_held_game_whose_watcher_is_gone_too(self):
        self.yes_ends_it_unanswered(watched=False, listener=None)

    def test_yes_ends_a_held_game_whose_port_another_program_has(self):
        self.yes_ends_it_unanswered(watched=False, listener=4711)

    def test_yes_on_a_run_nobody_held_does_not_end_it_unasked(self):
        handle = self.launch()
        handle.close(release=True)
        with mock.patch.object(self.fake, "listener_pid", lambda port: None):
            code, text = self.rp("stop", handle.run_id, "--yes")
        self.assertEqual(code, 1, text)
        self.assertIn("doesn't listen", text)
        self.assertTrue(self.fake.table[handle.pid].alive, "it had no look at Steam's file")

    def test_a_yes_that_reaches_nothing_leaves_the_run_held(self):
        handle = self.held_while_starting()
        with mock.patch.object(launcher, "_open_game", side_effect=launcher.LaunchError("access is denied")):
            code, text = self.rp("stop", handle.run_id, "--yes")
        self.assertEqual(code, 3, text)
        self.assertIn("failed: access is denied; " + launcher.held_text(handle.run_id), text)
        self.assert_still_held(handle)

    def yes_cannot_end_it(self, watched):
        handle = self.held_while_starting()
        if not watched:
            self.clock.remove(self.watchers[-1].step)
            self.watchers[-1].lock.release()
        with mock.patch.object(self.fake, "listener_pid", lambda port: None), \
                mock.patch.object(fake_host.FakeHandle, "terminate", side_effect=procs.ProcError("access is denied")):
            code, text = self.rp("stop", handle.run_id, "--yes")
        self.assertEqual(code, 3, text)
        self.assertIn(launcher.held_text(handle.run_id), text)
        self.assertTrue(self.fake.table[handle.pid].alive and launcher.is_held(handle.run_dir))
        self.assertFalse((handle.run_dir / "stop.json").exists(), "its saves can't be checked while it runs")

    def test_a_held_game_that_yes_cannot_end_is_still_held(self):
        self.yes_cannot_end_it(watched=True)

    def test_a_held_game_that_yes_cannot_end_is_still_held_without_its_watcher(self):
        self.yes_cannot_end_it(watched=False)

    def test_a_play_says_that_a_game_with_an_answered_hold_is_closing(self):
        handle = self.launch()
        self._patch(baseline, "steam_check", lambda paths, run_dir: ["remote/x"])
        self.script.close_s = 3000
        for code in (3, 1):                              # held from another window, and answered there
            self.assertEqual(self.rp("stop", handle.run_id, "--yes")[0], code)
            self.api.lapse()                             # the play was busy, so the watcher has the lease
            self.clock.sleep(5)
        result = launcher.stop(self.P, handle)
        self.assertEqual((result.get("held"), result.get("closing")), (None, True))

    def test_a_hold_whose_record_cannot_be_read_ends_on_the_second_yes(self):
        """The first one writes a good record, with what Steam's file is like now (#247)."""
        handle = self.held_while_starting()
        fixtures.put(handle.run_dir / "held.json", b"{")
        self.assertEqual(self.rp("stop", handle.run_id, "--yes")[0], 3)
        self.assertEqual(jsonio.read(handle.run_dir / "held.json")["steamChanged"], ["remote/x"])
        code, text = self.rp("stop", handle.run_id, "--yes")
        self.assertFalse(self.fake.table[handle.pid].alive, text)
        self.assertFalse(launcher.is_held(handle.run_dir), text)

    def test_an_answered_hold_does_not_ask_again_while_the_game_closes(self):
        handle = self.held_while_starting()
        self.script.close_s = 3000                       # a full PC: the process stays for minutes
        code, text = self.rp("stop", handle.run_id, "--yes")
        self.assertEqual(code, 1, text)
        self.fake.listener.clear()                       # its listener went with the exit
        for argv in (["stop", handle.run_id, "--yes"], ["stop", handle.run_id], ["stop"]):
            with self.subTest(argv=argv):
                code, text = self.rp(*argv)
                self.assertEqual(code, 1, text)
                self.assertIn("still closing", text)
                self.assertNotRegex(text, "your decision|through its process")

    def test_a_starting_game_that_somebody_drives_is_not_ended(self):
        """It is up, so its end needs the Steam check first, and the one who drives it isn't asked (#247)."""
        self._patch(launcher, "LEASE_WAIT_S", 0.2)
        handle = self.launch()
        launcher.write_kept(self.P, handle.run_id, {"state": "starting", "runId": handle.run_id, "profile": self.profile})
        handle.close(release=True)
        handle.client.lease("acquire", "mcp")
        code, text = self.rp("stop", handle.run_id)
        self.assertEqual(code, 1, text)
        self.assertIn("couldn't take run %s's lease" % handle.run_id, text)
        with self.assertRaisesRegex(launcher.InUse, "couldn't take run.*its game goes on.*rp stop %s" % handle.run_id):
            launcher.await_ready(self.P, handle.run_id)
        self.clock.sleep(5)
        self.assertTrue(self.fake.table[handle.pid].alive, "ended without a look at Steam's file")
        self.assertEqual(self.fake.terminated, [])
        self.assertFalse((handle.run_dir / "failed.json").exists() or (handle.run_dir / "stop.json").exists())

    def test_waiting_for_a_held_game_leaves_it_alone(self):
        handle = self.held_while_starting()
        with self.assertRaises(launcher.HeldRun) as cm:
            launcher.await_ready(self.P, handle.run_id)
        self.assertEqual(str(cm.exception), launcher.held_text(handle.run_id), "said once")
        self.assert_still_held(handle)
        slow = launcher.LaunchError("the wait for the title screen took longer than 600 s")
        with mock.patch.object(launcher, "_await_ready", side_effect=slow), self.assertRaises(launcher.HeldRun) as cm:
            launcher.await_ready(self.P, handle.run_id)              # it was held while this waited
        self.assertEqual(str(cm.exception), "%s; %s" % (slow, launcher.held_text(handle.run_id)), "both are news")
        self.assert_still_held(handle)

    def test_a_launch_whose_game_was_held_while_it_waited_leaves_it_alone(self):
        def wait(paths, s):
            self.clock.sleep(5)
            jsonio.write_atomic(s.run_dir / "held.json", {"steamChanged": ["a"], "since": "t"})
            raise launcher.LaunchError("the wait for the title screen took longer than 600 s")
        with mock.patch.object(launcher, "_await_ready", wait), self.assertRaises(launcher.HeldRun):
            self.launch()
        self.assertEqual(self.fake.terminated, [])
        self.assertTrue(self.fake.table[self.game_pid()].alive)

    def test_stop_starting_stops_run_before_hello(self):
        self.script.hello_s = None
        started = launcher.start(self.P, self.profile, reason="stop early")
        if started.watcher is not None:
            started.watcher.close()
        result = launcher.stop_starting(self.P, started.run_id)
        self.assertEqual(result.get("failure"), "stopped before hello")
        self.assertTrue((started.run_dir / "stop.json").exists())


class KeptVerdictAndReportTests(unittest.TestCase):
    """A kept game never gives the final verdict in checks, reports, or drafts."""

    def setUp(self):
        self.tmp, self.home, self.env, self.P = test_redact.make(self)
        self.ctx = redact.Context.load(self.P, self.env)

    def test_report_overall_refuses_pass_for_kept_game_even_if_verdicts_say_pass(self):
        rs = test_report.passing(test_report.make_rs(self.P, self.home))
        rs["variants"][1]["game"] = {"nth": 2, "kept": True}
        word, sentence = report.overall(rs)
        self.assertEqual(word, "INCONCLUSIVE")
        self.assertIn("kept game", sentence)
        self.assertIn("--fresh", sentence)
        # But a FAIL stays FAIL, never downgraded to INCONCLUSIVE!
        rs["verdicts"]["mod-on"] = "FAIL"
        self.assertEqual(report.overall(rs)[0], "FAIL")

    def test_report_and_drafts_name_kept_game_and_never_pass(self):
        rs = test_report.passing(test_report.make_rs(self.P, self.home))
        rs["variants"][1]["game"] = {"nth": 2, "kept": True}
        rs["rows"]["mod-on"].append({
            "name": checks.KEPT_GAME, "status": "INCONCLUSIVE", "expect": "a fresh game of its own (--fresh)",
            "evidence": ["ran in a kept game (run 2 in demo); a fresh launch (--fresh) is the final verdict"], "data": {},
        })
        rs["verdicts"]["mod-on"] = "INCONCLUSIVE"
        md, page = report.write(self.P, rs, self.ctx)
        for text in (md.read_text(encoding="utf-8"), page.read_text(encoding="utf-8")):
            self.assertIn("A kept game never gives the final verdict", text)
        tr = drafts.testing_round(rs, self.ctx)
        ic = drafts.issue_comment(rs, 3, self.ctx)
        self.assertIn("A kept game never gives the final verdict", tr)
        self.assertIn("kept game", ic)
        self.assertNotIn("every check passed", ic)


class KeptCliAndMcpTests(test_rounds.RoundsTestCase):
    """CLI flags (--keep, --keep-on-fail, --prelaunch, launch --no-wait, status) and MCP scenario_run."""

    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_fresh_and_keep_together_is_refused(self):
        path = self.write(SHORT)
        code, text = self.run_cli("scenario", "run", str(path), "--variant", "mod-on", "--fresh", "--keep")
        self.assertEqual(code, 2)
        self.assertIn("--fresh and --keep", text)

    def test_cli_keep_exits_0_when_checks_pass_and_says_not_final_verdict(self):
        path = self.write(SHORT)
        code, text = self.run_cli("scenario", "run", str(path), "--variant", "mod-on", "--keep")
        self.assertEqual(code, 0, text)
        self.assertIn("never gives the final verdict", text)
        self.assertIn("still open", text)

    def test_cli_keep_on_fail_exits_1_and_leaves_run_open(self):
        self.each_run("act", lambda n, game, args: (_ for _ in ()).throw(fake_game.GameError("internal", 500, "boom")))
        path = self.write(SHORT)
        code, text = self.run_cli("scenario", "run", str(path), "--variant", "mod-on", "--keep-on-fail")
        self.assertEqual(code, 1, text)
        self.assertEqual(self.stops, [])
        self.assertIn("left open after a failed step", text)

    def test_a_held_run_that_keeps_the_games_from_starting_gives_exit_code_3(self):
        """It can be another command's, whose result sets this one never sees (#247)."""
        run_id, path = "20261209-090000-other", str(self.write(SHORT))
        held = self.P.lab_root / "runs" / run_id / "held.json"
        held.parent.mkdir(parents=True)

        def run():
            return self.run_cli("scenario", "run", path, "--variant", "mod-on", "--fresh")
        self.fail_launch = {"mod-on"}
        self.assertEqual(run()[0], 1)
        jsonio.write_atomic(held, {"steamChanged": ["a"]})
        code, text = run()
        self.assertEqual(code, 3, text)
        self.assertIn("rp stop %s --yes ends it" % run_id, text)
        with mock.patch.object(ready, "make", side_effect=profiles.ProfileError("the lab is locked by run %s" % run_id)):
            code, text = run()
        self.assertEqual(code, 3, text)
        self.assertIn("rp stop %s --yes ends it" % run_id, text)
        self.fail_launch = set()
        self.assertEqual(run()[0], 0, "a command that played all it was asked to has nothing to stop for")

    def test_cli_launch_no_wait_starts_and_writes_kept_starting(self):
        started = launcher.Started(self.P, "20261213-101500-demo", self.P.lab_root / "runs" / "20261213-101500-demo", None)
        started.run_dir.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(launcher, "start", return_value=started) as m_start:
            code, text = self.run_cli("launch", "demo", "--reason", "warm up", "--no-wait")
        self.assertEqual(code, 0, text)
        m_start.assert_called_once()
        self.assertIn("starting in the background", text)
        kept = launcher.kept_info(self.P, started.run_id)
        self.assertEqual(kept["state"], "starting")
        self.assertEqual(kept["profile"], "demo")

    def test_cli_status_reports_kept_states(self):
        run_id = "20261213-101500-demo"
        (self.P.lab_root / "runs" / run_id).mkdir(parents=True, exist_ok=True)
        for state, expect in (("title", "kept at the title"), ("failed", "left open after a failed step"),
                              ("starting", "starting in the background")):
            with self.subTest(state=state):
                launcher.write_kept(self.P, run_id, {"state": state, "runId": run_id, "profile": "demo", "runs": 2})
                with mock.patch.object(lab, "lock_info", return_value={"runId": run_id, "alive": True}), \
                        mock.patch.object(launcher, "attach", side_effect=launcher.LaunchError("hasn't said hello")):
                    code, text = self.run_cli("status")
                self.assertEqual(code, 0)
                self.assertIn(expect, text)

    def test_cli_stop_stops_starting_run_before_hello(self):
        run_id = "20261213-101500-demo"
        (self.P.lab_root / "runs" / run_id).mkdir(parents=True, exist_ok=True)
        launcher.write_kept(self.P, run_id, {"state": "starting", "runId": run_id, "profile": "demo"})
        clean_stop = {"runId": run_id, "exit": "terminated", "diff": dict(self.CLEAN),
                      "failure": "stopped before hello"}
        with mock.patch.object(launcher, "attach", side_effect=launcher.LaunchError("hasn't said hello")), \
                mock.patch.object(launcher, "live_run", return_value=run_id), \
                mock.patch.object(launcher, "_watcher_alive", return_value=True), \
                mock.patch.object(launcher, "stop_starting", return_value=clean_stop) as m_stop:
            code, text = self.run_cli("stop")
        self.assertEqual(code, 0, text)
        m_stop.assert_called_once_with(self.P, run_id)
        self.assertIn("stopping starting run", text)


class KeptMcpTests(test_mcp.McpTestCase):
    def test_mcp_scenario_run_passes_new_flags_and_rejects_fresh_plus_keep(self):
        sc_path = self.tmp / "demo.yaml"
        sc_path.write_text(SHORT, encoding="utf-8")
        # fresh + keep refused
        err, text, _ = self.call("scenario_run", {"file": str(sc_path), "fresh": True, "keep": True})
        self.assertTrue(err)
        self.assertIn("fresh and keep", text)
        # flags forwarded to CLI
        self.attach_error = "no run is live"
        got_argv = []

        def fake_cli(argv, progress=None):
            got_argv.append([str(a) for a in argv])
            return 0, ["result set 20261213-101500-demo"]

        with mock.patch.object(self.server, "cli", fake_cli):
            err, text, _ = self.call("scenario_run", {"file": str(sc_path), "keep": True, "keep_on_fail": True,
                                                      "prelaunch": True, "wait_s": 5})
        self.assertFalse(err, text)
        self.assertEqual(got_argv[0], ["scenario", "run", str(sc_path), "--keep", "--keep-on-fail", "--prelaunch"])

    def test_mcp_scenario_run_releases_warm_title_game_but_refuses_failed_open(self):
        sc_path = self.tmp / "demo.yaml"
        sc_path.write_text(SHORT, encoding="utf-8")
        run_dir = self.P.lab_root / "runs" / test_mcp.RUN
        run_dir.mkdir(parents=True, exist_ok=True)

        # state == "failed": refused as busy
        launcher.write_kept(self.P, test_mcp.RUN, {"state": "failed", "runId": test_mcp.RUN, "profile": "demo"})
        err, text, _ = self.call("scenario_run", {"file": str(sc_path)})
        self.assertTrue(err)
        self.assertIn("busy", text)

        # state == "title": server drops its lease so scenario_run can reuse the warm game
        launcher.write_kept(self.P, test_mcp.RUN, {"state": "title", "runId": test_mcp.RUN, "profile": "demo", "runs": 1})
        with mock.patch.object(self.server, "cli", return_value=(0, ["ok"])):
            err, text, _ = self.call("scenario_run", {"file": str(sc_path), "wait_s": 5})
        self.assertFalse(err, text)
        self.assertIsNone(self.server.handle, "server released handle for scenario_run")


if __name__ == "__main__":
    unittest.main()
