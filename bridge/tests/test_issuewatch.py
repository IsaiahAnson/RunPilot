"""The issue watcher: what one round's events say about the open issues that only show once in a while, the
ledger that outlives the lab's run folders, and the lines rp issues prints."""

import io
import os
import unittest
from unittest import mock

from runpilot import cli, config, issuewatch, jsonio, scenario
from tests import test_scenario
from tests.fake_host import HostTestCase, world_env


def ev(kind, gt, **data):
    return {"kind": kind, "gt": gt, "data": data}


def two_stages(stage2=300.0, charge2=95.0, extra=()):
    """A clean round of the two-stage scenario: stage 1 for 200 s, stage 2 for stage2 s, each teleporter charged."""
    events = [ev("stage.start", 0.0, scene="golemplains"), ev("autopilot.goal", 1.0, goal="SaveUp"),
              ev("teleporter.state", 100.0, state="charging"), ev("teleporter.state", 190.0, state="charged"),
              ev("stage.start", 200.0, scene="ancientloft"),
              ev("teleporter.state", 350.0, state="charging"), ev("teleporter.state", 350.0 + charge2, state="charged"),
              ev("stage.start", 200.0 + stage2, scene="frozenwall")]
    return sorted(events + list(extra), key=lambda e: e["gt"])


def row(run="r1", **over):
    return dict(issuewatch.facts(run, two_stages()), **over)


class FactsTests(unittest.TestCase):
    def test_a_clean_round(self):
        f = issuewatch.facts("r1", two_stages())
        self.assertEqual((f["run"], f["autopilot"], f["stages"]), ("r1", True, 3))
        self.assertEqual((f["stage2S"], f["charge2S"]), (300.0, 95.0))
        self.assertEqual((f["chestGiveUps"], f["pickupGiveUps"], f["pickupSwitches"], f["pickupSkips"]), (0, 0, 0, 0))

    def test_a_round_that_ends_on_stage_one_has_no_stage_two_numbers(self):
        f = issuewatch.facts("r1", [ev("stage.start", 0.0), ev("autopilot.goal", 1.0, goal="Loot")])
        self.assertEqual((f["stages"], f["stage2S"], f["charge2S"]), (1, None, None))

    def test_a_round_without_the_autopilot(self):
        self.assertFalse(issuewatch.facts("r1", [ev("stage.start", 0.0), ev("run.start", None, seed="7")])["autopilot"])

    def test_stage_two_charge_is_read_from_stage_two_only(self):
        f = issuewatch.facts("r1", two_stages(charge2=147.0))
        self.assertEqual(f["charge2S"], 147.0)

    def test_a_charge_that_never_ends_has_no_number(self):
        events = [e for e in two_stages() if not (e["kind"] == "teleporter.state" and e["gt"] > 400)]
        self.assertIsNone(issuewatch.facts("r1", events)["charge2S"])

    def test_chest_give_ups_count_the_worst_chest(self):
        stuck = [ev("autopilot.stuck", 210.0 + i, goal="Loot", target="Chest1", id="Chest1#-5", why="out of patience")
                 for i in range(3)]
        stuck.append(ev("autopilot.stuck", 220.0, goal="Loot", target="Chest1", id="Chest1#-9", why="out of patience"))
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=stuck))["chestGiveUps"], 3)

    def test_pickup_give_ups_leave_out_no_path(self):
        stuck = [ev("autopilot.stuck", 50.0, goal="Pickup", target="GenericPickup#-1"),                 # an old build: no why
                 ev("autopilot.stuck", 60.0, goal="Pickup", target="GenericPickup#-2", why="there, not taken"),
                 ev("autopilot.stuck", 70.0, goal="Pickup", target="GenericPickup#-3", why="no path"),
                 ev("autopilot.stuck", 80.0, goal="GoToTeleporter", target="teleporter", why="no closer in 30 s")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=stuck))["pickupGiveUps"], 2)

    def test_pickup_switches_count_per_item(self):
        # To the teleporter, off for item a, back, off for a again, back: four changes for a. Item b: two.
        seq = [("GoToTeleporter", None), ("Pickup", "a"), ("GoToTeleporter", None), ("Pickup", None),
               ("GoToTeleporter", None), ("Pickup", "b"), ("Fight", None), ("Pickup", None), ("GoToTeleporter", None)]
        extra, t = [], 20.0
        for goal, item in seq:
            extra.append(ev("autopilot.goal", t, goal=goal))
            if item:
                extra.append(ev("autopilot.fetch", t + 0.01, target=item, name="GenericPickup"))
            t += 2
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSwitches"], 4)

    def test_a_pickup_on_the_way_is_two_changes(self):
        extra = [ev("autopilot.goal", 20.0, goal="GoToTeleporter"), ev("autopilot.goal", 22.0, goal="Pickup"),
                 ev("autopilot.fetch", 22.0, target="a"), ev("autopilot.goal", 23.0, goal="GoToTeleporter")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSwitches"], 2)

    def test_a_pickup_goal_without_a_known_item_counts_for_no_item(self):
        extra = []
        for i, goal in enumerate(["GoToTeleporter", "Pickup", "GoToTeleporter", "Pickup", "GoToTeleporter"]):
            extra.append(ev("autopilot.goal", 20.0 + i, goal=goal))
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSwitches"], 0)

    def test_a_change_of_item_within_one_pickup_goal_splits_it(self):
        extra = [ev("autopilot.goal", 20.0, goal="GoToTeleporter"), ev("autopilot.goal", 21.0, goal="Pickup"),
                 ev("autopilot.fetch", 21.0, target="a"), ev("autopilot.fetch", 22.0, target="b"),
                 ev("autopilot.goal", 23.0, goal="GoToTeleporter")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSwitches"], 1)

    def test_a_pickup_left_and_dropped_is_one_pickup(self):
        extra = [ev("autopilot.skip", 30.0, target="GenericPickup#-4", item="x", why="needs the interact button"),
                 ev("autopilot.drop", 30.5, target="GenericPickup#-4", why="needs the interact button")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSkips"], 1)

    def test_odd_values_in_events_do_not_raise(self):
        extra = [ev("autopilot.stuck", 30.0, goal="Loot", target=["a"], id=["b"]),
                 ev("autopilot.goal", 31.0, goal="Pickup"), ev("autopilot.fetch", 31.0, target=["c"]),
                 ev("autopilot.skip", 32.0, target={"d": 1})]
        f = issuewatch.facts("r1", two_stages(extra=extra))
        self.assertEqual((f["chestGiveUps"], f["pickupSkips"]), (1, 1))

    def test_pickups_left_for_the_interact_button_are_counted(self):
        extra = [ev("autopilot.skip", 30.0, target="GenericPickup#-4", item="MiscPickupIndex.LunarCoin1",
                    why="needs the interact button"),
                 ev("autopilot.drop", 40.0, target="GenericPickup#-5", why="needs the interact button"),
                 ev("autopilot.drop", 50.0, target="GenericPickup#-6", why="too far")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSkips"], 2)

    def test_listener_rebuilds_come_from_the_log(self):
        logs = [{"level": "warning", "text": "RunPilot: the listener failed two self-probes; rebuilding it"},
                {"level": "info", "text": "something else"}]
        self.assertEqual(issuewatch.facts("r1", two_stages(), logs)["listenerRebuilds"], 1)
        self.assertEqual(issuewatch.facts("r1", two_stages())["listenerRebuilds"], 0)


class ReportTests(unittest.TestCase):
    def line(self, rows, issue):
        return next(l for l in issuewatch.report(rows) if l.startswith("#%d " % issue))

    def test_no_rounds(self):
        self.assertEqual(issuewatch.report([]), ["issue watch: no round on file yet"])

    def test_the_first_line_counts_the_rounds(self):
        lines = issuewatch.report([row("20261211-152119-smoke-default"), row("20261211-153640-smoke-default")])
        self.assertEqual(lines[0], "issue watch: 2 rounds on file, 20261211-152119-smoke-default to "
                                   "20261211-153640-smoke-default")

    def test_a_met_done_when(self):
        rows = [row("r%02d" % i) for i in range(12)]
        self.assertEqual(self.line(rows, 49), "#49 stage 2 charge of 120 s or more: in 0 of 12 rounds; "
                                              "12 clean in a row, 10 asked: met")

    def test_a_shown_round_ends_the_streak(self):
        rows = [row("r%02d" % i) for i in range(12)]
        rows[8] = row("r08", charge2S=147.0)
        self.assertEqual(self.line(rows, 49), "#49 stage 2 charge of 120 s or more: in 1 of 12 rounds, last r08; "
                                              "3 clean in a row, 10 asked")

    def test_rounds_that_say_nothing_are_left_out(self):
        rows = [row("r1"), row("r2", stages=1, stage2S=None, charge2S=None), row("r3", autopilot=False)]
        self.assertIn("in 0 of 1 rounds", self.line(rows, 49))

    def test_issue_46_is_a_chest_given_up_on_twice_and_not_a_long_stage(self):
        # A long stage 2 is fine when it finds more to buy (decided 2026-12-12).
        rows = [row("r1", stage2S=600.0), row("r2", chestGiveUps=2), row("r3", chestGiveUps=1), row("r4")]
        self.assertIn("in 1 of 4 rounds, last r2; 2 clean in a row", self.line(rows, 46))
        self.assertNotIn("400", self.line(rows, 46))

    def test_issue_48_is_a_give_up_or_too_many_changes_and_says_the_skips(self):
        rows = [row("r1", pickupGiveUps=1), row("r2", pickupSwitches=4), row("r3", pickupSwitches=2, pickupSkips=1),
                row("r4", pickupSkips=2)]
        line = self.line(rows, 48)
        self.assertIn("in 2 of 4 rounds, last r2; 2 clean in a row, 10 asked", line)
        self.assertTrue(line.endswith("; left for the interact button 3 times in 2 rounds"), line)

    def test_issue_25_counts_every_round(self):
        rows = [row("r1", autopilot=False, stages=1), row("r2", listenerRebuilds=1), row("r3")]
        self.assertIn("in 1 of 3 rounds, last r2; 1 clean in a row", self.line(rows, 25))

    def test_an_old_row_without_a_newer_field_still_reads(self):
        old = row("r1")
        del old["pickupSkips"], old["listenerRebuilds"]
        self.assertEqual(len(issuewatch.report([old])), 1 + len(issuewatch.WATCHES))


class LedgerTests(HostTestCase):
    def paths(self):
        with mock.patch.dict(os.environ, world_env(self.root)):
            return config.load()

    def make_run(self, paths, run_id, events, logs=(), stopped=True):
        folder = paths.lab_root / "runs" / run_id
        folder.mkdir(parents=True)
        if stopped:
            jsonio.write_atomic(folder / "stop.json", {"runId": run_id})
        for e in events:
            jsonio.append_jsonl(folder / "events.jsonl", e)
        for l in logs:
            jsonio.append_jsonl(folder / "logs.jsonl", l)
        return folder

    def test_record_writes_one_row_per_run(self):
        paths = self.paths()
        self.make_run(paths, "20261211-152119-smoke-default", two_stages(charge2=130.0))
        first = issuewatch.record(paths, "20261211-152119-smoke-default")
        self.assertEqual(first["charge2S"], 130.0)
        self.assertIsNone(issuewatch.record(paths, "20261211-152119-smoke-default"))      # already on file
        self.assertEqual([r["run"] for r in issuewatch.rounds(paths)], ["20261211-152119-smoke-default"])

    def test_record_of_a_run_without_events_writes_nothing(self):
        paths = self.paths()
        (paths.lab_root / "runs" / "20261211-000000-smoke-default").mkdir(parents=True)
        self.assertIsNone(issuewatch.record(paths, "20261211-000000-smoke-default"))
        self.assertEqual(issuewatch.rounds(paths), [])

    def test_a_run_that_is_still_live_is_not_recorded(self):
        paths = self.paths()
        folder = self.make_run(paths, "20261211-152119-smoke-default", two_stages()[:3], stopped=False)
        self.assertIsNone(issuewatch.record(paths, "20261211-152119-smoke-default"))
        self.assertEqual(issuewatch.backfill(paths), 0)
        jsonio.write_atomic(folder / "stop.json", {"runId": "20261211-152119-smoke-default"})
        self.assertEqual(issuewatch.backfill(paths), 1)

    def test_a_cut_last_line_is_skipped(self):
        paths = self.paths()
        folder = self.make_run(paths, "20261211-152119-smoke-default", two_stages())
        with open(folder / "events.jsonl", "ab") as f:
            f.write(b'{"kind":"autopilot.stuck","gt":5')
        self.assertEqual(issuewatch.record(paths, "20261211-152119-smoke-default")["stages"], 3)

    def test_every_run_of_a_shared_game_is_a_round_of_its_own(self):
        """Its stages, its clock and its log lines, not the game's: the run clock begins again with each run."""
        paths = self.paths()
        events, t = [{"kind": "harness.ready", "t": 1.0}], 10.0
        for charge in (90.0, 130.0, 90.0):
            events.append({"kind": "run.start", "gt": None})
            events += [dict(e) for e in two_stages(charge2=charge)] + [{"kind": "run.end", "gt": 999.0}]
        for e in events[1:]:
            t += 1.0
            e["t"] = t
        starts = [e["t"] for e in events if e["kind"] == "run.start"]
        logs = [{"text": "the listener died; rebuilding it", "t": at + 0.5} for at in starts[1:]] + [{"text": "no clock"}]
        self.make_run(paths, "20261213-010000-smoke", events, logs=logs)
        first = issuewatch.record(paths, "20261213-010000-smoke")
        rows = issuewatch.rounds(paths)
        self.assertEqual(first, rows[0])
        self.assertEqual([r["run"] for r in rows],
                         ["20261213-010000-smoke", "20261213-010000-smoke#02", "20261213-010000-smoke#03"])
        self.assertEqual([r["stages"] for r in rows], [3, 3, 3])
        self.assertEqual([r["charge2S"] for r in rows], [90.0, 130.0, 90.0])
        self.assertEqual([r["listenerRebuilds"] for r in rows], [0, 1, 1])
        self.assertEqual(issuewatch.backfill(paths), 0, "the game is on file")

    def test_backfill_takes_the_runs_not_on_file_and_keeps_the_order(self):
        paths = self.paths()
        self.make_run(paths, "20261211-153640-smoke-default", two_stages())
        self.make_run(paths, "20261211-152119-smoke-default", two_stages())
        issuewatch.record(paths, "20261211-153640-smoke-default")
        self.assertEqual(issuewatch.backfill(paths), 1)
        self.assertEqual([r["run"] for r in issuewatch.rounds(paths)],
                         ["20261211-152119-smoke-default", "20261211-153640-smoke-default"])
        self.assertEqual(issuewatch.backfill(paths), 0)

    def test_the_ledger_outlives_the_run_folder(self):
        import shutil
        paths = self.paths()
        folder = self.make_run(paths, "20261211-152119-smoke-default", two_stages())
        issuewatch.backfill(paths)
        shutil.rmtree(folder)
        self.assertEqual(issuewatch.backfill(paths), 0)
        self.assertEqual(len(issuewatch.rounds(paths)), 1)

    def test_rp_issues_prints_the_table(self):
        paths = self.paths()
        self.make_run(paths, "20261211-152119-smoke-default", two_stages())
        out = io.StringIO()
        with mock.patch.dict(os.environ, world_env(self.root)):
            code = cli.main(["issues"], out=out)
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 0)
        self.assertTrue(lines[0].endswith("issue watch: 1 round on file, 20261211-152119-smoke-default"), lines)
        self.assertEqual(len(lines), 1 + len(issuewatch.WATCHES))


class RunnerTests(test_scenario.ScenarioTestCase):
    """Every scenario run feeds the ledger, whatever it was run for."""

    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_a_scenario_run_records_each_run(self):
        with mock.patch.object(issuewatch, "record", return_value=None) as record:
            rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE))
        self.assertEqual([c.args[1] for c in record.call_args_list], [v["run_id"] for v in rs["variants"]])
        self.assertNotIn("watch_error", rs)

    def test_a_ledger_that_cannot_be_written_does_not_lose_the_set(self):
        with mock.patch.object(issuewatch, "record", side_effect=OSError("disk full")):
            rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE))
        self.assertEqual(rs["watch_error"], "the issue watch couldn't record this set: disk full")
        self.assertEqual(jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json")["watch_error"],
                         rs["watch_error"])

    def test_a_refused_ledger_path_does_not_lose_the_set(self):
        with mock.patch.object(issuewatch, "record", side_effect=config.UnsafePathError("refusing to write there")):
            rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE))
        self.assertIn("refusing to write there", rs["watch_error"])
        self.assertIsNotNone(jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json"))

    def test_the_set_is_on_disk_before_the_ledger_is_touched(self):
        seen = []

        def record(paths, run_id):
            seen.append(sorted(p.name for p in (self.P.lab_root / "results").glob("*/results.json")))
            raise TypeError("unhashable")
        with mock.patch.object(issuewatch, "record", record):
            rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE), variants=["mod-off"])
        self.assertEqual(seen, [["results.json"]])
        self.assertIn("unhashable", rs["watch_error"])

    def test_a_real_round_goes_from_the_run_folder_to_the_printed_table(self):
        real_stop = scenario.launcher.stop

        def stop(paths, handle, *a, **kw):
            result = real_stop(paths, handle, *a, **kw)
            folder = self.P.lab_root / "runs" / handle.run_id
            folder.mkdir(parents=True, exist_ok=True)
            for e in two_stages(charge2=130.0):
                jsonio.append_jsonl(folder / "events.jsonl", e)
            jsonio.write_atomic(folder / "stop.json", {"runId": handle.run_id})
            return result
        with mock.patch.object(scenario.launcher, "stop", stop):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("#49 stage 2 charge of 120 s or more: in 1 of 1 rounds, last 20261209-101500-demo", text)

    def test_a_ledger_that_cannot_be_read_does_not_fail_a_set(self):
        with mock.patch.object(issuewatch, "record", return_value=None), \
                mock.patch.object(issuewatch, "rounds", side_effect=PermissionError("in use")):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertEqual(code, 0, text)
        self.assertIn("the issue watch couldn't read its ledger: in use", text)

    def test_rp_issues_says_when_the_ledger_cannot_be_read(self):
        with mock.patch.object(issuewatch, "backfill", side_effect=PermissionError("in use")):
            code, text = self.run_cli("issues")
        self.assertEqual(code, 1)
        self.assertIn("the issue watch couldn't read its ledger: in use", text)

    def test_rp_scenario_run_prints_the_table_after_an_autopilot_round(self):
        rows = lambda paths: [row("20261209-101500-demo")]
        with mock.patch.object(issuewatch, "rounds", rows), mock.patch.object(issuewatch, "record", return_value=None):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("issue watch: 1 round on file, 20261209-101500-demo", text)
        self.assertIn("#49 stage 2 charge of 120 s or more: in 0 of 1 rounds", text)

    def test_rp_scenario_run_without_an_autopilot_round_prints_no_table(self):
        rows = lambda paths: [row("20261209-101500-demo", autopilot=False), row("20261208-000000-other")]
        with mock.patch.object(issuewatch, "rounds", rows), mock.patch.object(issuewatch, "record", return_value=None):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertNotIn("issue watch", text)

    def test_rp_scenario_run_says_when_the_ledger_could_not_be_written(self):
        with mock.patch.object(issuewatch, "record", side_effect=OSError("disk full")):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("the issue watch couldn't record this set: disk full", text)


if __name__ == "__main__":
    unittest.main()
