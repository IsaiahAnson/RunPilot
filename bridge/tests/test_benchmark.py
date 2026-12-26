"""Autopilot benchmark planning, safety and measurement, without a game."""
import csv
from dataclasses import asdict
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from runpilot import benchmark as bench, benchmark_report as report, cli, jsonio, scenario
from tests.fake_host import make_lab


def event(kind, gt, **data):
    return {"kind": kind, "gt": gt, "data": data}


def example(case, loss=False):
    events = [event("stage.start", 0, scene=case.scene),
              event("input.owner", 1, owner="Autopilot"),
              event("autopilot.begin", 2, speed=case.speed, charge="full", loot="full", until={"stage": case.stages+1}),
              event("autopilot.roster", 2, bodies=["MercBody", "CommandoBody", "MercBody"]),
              event("teleporter.state", 50, state="charging"),
              event("autopilot.combat", 50, bossVisible=True, bossTarget=True),
              event("autopilot.combat", 66, bossVisible=False, bossTarget=False)]
    if loss:
        events += [event("autopilot.goal", 68, goal="Retreat"), event("character.death", 70, player=True),
                   event("autopilot.goal", 71, goal="Wait"), event("run.gameover", 72)]
    else:
        events += [event("boss.defeated", 70), event("teleporter.state", 140, state="charged"),
                   event("stage.complete", 150, scene=case.scene), event("stage.start", 150, scene="goolake")]
    m = dict(seed=case.seed, runSeedRead=case.seed, survivor=case.survivor, stage=case.scene, level="L0", pod=False,
             god="off", difficulty="Easy", game={"buildId": "123"}, applied=[{"ok": True}])
    v = dict(manifest=m, events=events, events_dropped=0,
             build={"runpilot": {"RunPilot.dll": "a", "RunPilot.Core.dll": "b"}})
    return dict(set_id="trial", variants=[v], verdicts={"default": "FAIL" if loss else "PASS"},
                rows={"default": [dict(kind=k, status="PASS") for k in report.SAFETY]})


class BenchmarkTests(unittest.TestCase):
    case = bench.Case("HuntressBody", 37, "golemplains", 1, 1)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = make_lab(self.root, "smoke")

    def command(self, *args):
        out = io.StringIO()
        with mock.patch.object(bench.config, "load", return_value=self.paths):
            code = cli.main(["benchmark", *args], out=out, messages=out)
        return code, out.getvalue()

    def test_stage_does_not_rescan_the_whole_trace_for_each_kind(self):
        class CountedTrace(list):
            passes = 0

            def __iter__(self):
                self.passes += 1
                return super().__iter__()

        trace = CountedTrace([
            event("stage.start", 0, scene="golemplains"),
            event("teleporter.state", 1, state="idle"),
            event("teleporter.state", 2, state="charging"),
            event("teleporter.state", 3, state="charging"),
            event("character.death", 4, player=False),
            event("character.death", 5, player=True, killer="first"),
            event("character.death", 5, player=True, killer="second"),
        ])
        stage = report.stage(trace, False)
        self.assertEqual((stage["to_charge"], stage["duration"], stage["killer"]), (2, 5, "first"))
        self.assertLessEqual(trace.passes, 2)  # Group by kind, then select the observed time window.

    def test_quick_is_a_fixed_accelerated_screen(self):
        with mock.patch.object(bench.rounds, "play") as play:
            code, output = self.command("--quick", "--dry-run")
            self.assertEqual(0, code, output)
            self.assertEqual(output.count("clear 1 at 3x"), 4)
            self.assertIn("MercBody on snowyforest seed 370983", output)
            self.assertIn("MercBody on blackbeach seed 708035", output)
            self.assertIn("HuntressBody on snowyforest seed 708035", output)
            self.assertIn("CommandoBody on golemplains seed 464825", output)
            self.assertIn("development", output)
            def settings(text):
                return [line.split(" on ", 1)[1] for line in text.splitlines() if " on " in line]
            self.assertEqual(settings(output), settings(self.command("--quick", "--dry-run")[1]))
            code, limited = self.command("--quick", "--limit", "1", "--dry-run")
            self.assertEqual((code, limited.count("clear 1 at 3x")), (0, 1))
            for option in ("--seed", "--speed", "--stages", "--repeat"):
                code, message = self.command("--quick", option, "1")
                self.assertNotEqual(0, code, message)
            play.assert_not_called()

    def test_report_separates_launches_and_loss_resets_from_gameplay(self):
        rows = []
        for n in range(1, 4):
            rs = example(self.case, loss=n == 1)
            v = rs["variants"][0]
            v.update(game=dict(nth=n, afterLoss=n == 2, privateMb=12345), times=dict(start=5.5))
            if n == 1:
                v["times"].update(launch=41.12, back=2.2)
            rows.append(report.measure(asdict(self.case), rs))
        self.assertEqual(["loss", "pass", "pass"], [r["status"] for r in rows])
        self.assertEqual(dict(slot=1, after_loss=False, launch_s=41.12, start_s=5.5, return_s=2.2), rows[0]["session"])
        self.assertTrue(rows[1]["session"]["after_loss"])
        self.assertIsNone(rows[2]["session"]["launch_s"])
        report.write(self.root, [self.case]*3, rows, None, str)
        page = (self.root / "index.html").read_text(encoding="utf8")
        self.assertIn("Game starts (wall seconds)", page)
        self.assertIn("Cold launches</td><td>1", page)
        self.assertIn("Same game</td><td>2", page)
        self.assertIn("After loss</td><td>1", page)
        self.assertIn("41.12", page)
        self.assertNotIn("12345", page)

    def test_report_omits_unknown_session_or_invalid_wall_time_without_altering_score(self):
        rs = example(self.case)
        v = rs["variants"][0]
        for game in (None, [], {"nth": True}, {"nth": -1}, {"nth": "2"}):
            v["game"] = game
            row = report.measure(asdict(self.case), rs)
            self.assertNotIn("session", row)
            self.assertEqual("pass", row["status"])
        report.write(self.root, [self.case], [row], None, str)
        self.assertNotIn("Game starts", (self.root / "index.html").read_text(encoding="utf8"))
        v.update(game=dict(nth=2, afterLoss="false"), times=dict(launch=44, start=float("nan"), back=-1))
        row = report.measure(asdict(self.case), rs)
        self.assertEqual(dict(slot=2, after_loss=False, launch_s=None, start_s=None, return_s=None), row["session"])

    def test_reuse_after_loss_is_an_execution_option(self):
        with mock.patch.object(bench.rounds, "play", return_value=([], None)) as play:
            code, output = self.command("--seed", "123", "--survivors", "Mercenary", "Huntress", "--reuse-after-loss")
            self.assertTrue(play.called, output)
            self.assertTrue(all(j.reuse_after_loss for j in play.call_args.args[1]))
            self.command("--seed", "123")
            self.assertFalse(any(j.reuse_after_loss for j in play.call_args.args[1]))
            play.reset_mock()
            self.assertNotEqual(0, self.command("--list", "--reuse-after-loss")[0])
            play.assert_not_called()

    def test_planning_is_offline_and_reproducible(self):
        with mock.patch.object(bench.rounds, "play") as play:
            code, output = self.command("--seed", "17", "--seed", "20", "--survivors", "HuntressBody", "MercBody",
                                        "--maps", "snowyforest", "blackbeach", "--stages", "2", "--dry-run")
            self.assertEqual(0, code, output)
            self.assertEqual(4, len(output.splitlines()))
            self.assertIn("HuntressBody on snowyforest seed 17, clear 2", output)
            self.assertIn("MercBody on blackbeach seed 20", output)
            _, output = self.command("--seeds", "3", "--cross", "--dry-run")
            self.assertEqual(27, len(output.splitlines()))
            self.assertEqual(3, len({s.split(" seed ")[1].split(",")[0] for s in output.splitlines()}))
            play.assert_not_called()

    def test_core_study_is_three_and_extra_survivors_are_opt_in(self):
        with mock.patch.object(bench.rounds, "play") as play:
            for options in ([], ["--survivors", "core"]):
                code, lines = self.command("--seed", "18", *options, "--dry-run")
                self.assertEqual(0, code, lines)
                self.assertEqual(["CommandoBody", "HuntressBody", "MercBody"],
                                 [s.split(" on ")[0].split()[-1] for s in lines.splitlines()])
            code, lines = self.command("--seed", "18", "--survivors", "core", "Bandit", "--dry-run")
            self.assertEqual(0, code, lines)
            self.assertEqual(4, len(lines.splitlines()))
            self.assertIn("Bandit2Body", lines)
            code, lines = self.command("--seed", "18", "--survivors", "mercenary", "MUL-T", "CustomBody", "--dry-run")
            self.assertEqual(0, code, lines)
            for body in ("MercBody", "ToolbotBody", "CustomBody"):
                self.assertIn(body + " on ", lines)
            play.assert_not_called()

    def test_replay_is_data_only(self):
        path = self.root / "plan.json"
        for bad in ({"speed": 9}, {"seed": True}, {"seed": 0}, {"scene": "../escape"}, {"stages": -1},
                    {"survivor": "miss\nname"}, {"phases": {"play": []}}):
            jsonio.write_atomic(path, [dict(asdict(self.case), **bad)])
            with mock.patch.object(bench.rounds, "play") as play:
                self.assertNotEqual(0, self.command("--replay", str(path))[0])
                play.assert_not_called()
        jsonio.write_atomic(path, [asdict(self.case)])
        self.assertNotEqual(0, self.command("--replay", str(path), "--stages", "3")[0])
        self.assertEqual(0, self.command("--replay", str(path), "--dry-run")[0])

    def test_one_charge_cannot_count_for_two_stages(self):
        c = bench.Case("MercBody", 40, "blackbeach", 2, 1)
        rs = example(c)
        self.assertEqual("incomplete", report.measure(asdict(c), rs)["status"])
        ev = rs["variants"][0]["events"]
        ev.extend([event("teleporter.state", 190, state="charging"), event("boss.defeated", 205),
                   event("teleporter.state", 280, state="charged"), event("stage.complete", 290, scene="goolake"),
                   event("stage.start", 290, scene="wispgraveyard")])
        data = report.measure(asdict(c), rs)
        self.assertEqual("pass", data["status"])
        self.assertEqual([150, 140], [s["duration"] for s in data["stages"]])
        self.assertEqual(16, data["stages"][0]["boss_target"])
        next(e for e in ev if e["kind"] == "boss.defeated")["gt"] = 28       # shrine before the teleporter
        self.assertEqual("incomplete", report.measure(asdict(c), rs)["status"])

    def test_a_green_scenario_without_evidence_cannot_pass(self):
        for change in (lambda v: v.update(events_dropped=1), lambda v: v.update(pending=True),
                       lambda v: v["manifest"].update(runSeedRead=15), lambda v: v.update(build=None),
                       lambda v: v["events"].pop(1), lambda v: v["events"].pop(7),
                       lambda v: v["events"].append(event("teleporter.filled", 120))):
            rs = example(self.case)
            change(rs["variants"][0])
            self.assertEqual("incomplete", report.measure(asdict(self.case), rs)["status"])
        rs = example(self.case)
        rs["rows"]["default"].pop()
        self.assertEqual("incomplete", report.measure(asdict(self.case), rs)["status"])

    def test_loss_flags_last_goal_and_drafts_redact_and_escape(self):
        result = example(self.case, True)
        result["set_id"] = "private<test>"
        row = report.measure(asdict(self.case), result)
        self.assertEqual("loss", row["status"])
        self.assertIn("death during retreat", row["stages"][0]["flags"])
        report.write(self.root, [self.case]*2, [row, row], None, lambda s: s.replace("private", "clean"))
        self.assertIn("clean&lt;test&gt;", (self.root / "index.html").read_text(encoding="utf-8"))
        self.assertTrue((self.root / "draft-death-during-retreat.md").exists())
        for path in self.root.glob("*.*"):
            if path.is_file() and path.suffix in (".json", ".md", ".html"):
                self.assertNotIn("private<test>", path.read_text(encoding="utf-8"))

    def test_new_watch_flags_even_when_run_passes(self):
        rs = example(self.case)
        ev = rs["variants"][0]["events"]
        ev.insert(3, event("autopilot.reward", 10, why="deadline"))
        ev.insert(3, event("autopilot.fall", 8, sawEdge=True))
        for e in ev:
            if e["gt"] >= 140:
                e["gt"] += 35
        result = report.measure(asdict(self.case), rs)
        self.assertEqual("pass", result["status"])
        self.assertTrue({"unconfirmed chest reward", "fall after edge warning", "charge took at least 120s"}
                        <= set(result["stages"][0]["flags"]))

    def test_stage_diagnostics_preserve_unknowns_and_measure_stalls(self):
        plain = report.measure(asdict(self.case), example(self.case))["stages"][0]
        self.assertIsNone(plain["reward_median_s"])
        self.assertIsNone(plain["longest_charge_stall_s"])
        rs = example(self.case)
        ev = rs["variants"][0]["events"]
        ev.extend([event("autopilot.where", t, zone=zone, charge=charge) for t, zone, charge in
                   [(60, 0.6, .1), (70, 1.2, .2), (80, 1.4, .2), (90, 1.1, .2), (100, 0.8, .3)]])
        ev.extend([event("autopilot.reward", 20, why="pickup", seconds=3.4),
                   event("autopilot.reward", 25, why="deadline", seconds=10.0),
                   event("autopilot.reward", 28, why="pickup", seconds=1.2)])
        ev.sort(key=lambda e: e["gt"])
        s = report.measure(asdict(self.case), rs)["stages"][0]
        self.assertEqual(2.3, s["reward_median_s"])
        self.assertEqual(2, s["rewards_picked_up"])
        self.assertEqual(3, s["reward_windows"])
        self.assertEqual(20, s["longest_charge_stall_s"])
        self.assertEqual(3, s["outside_samples"])
        self.assertEqual(5, s["zone_samples"])
        self.assertIn("charge stopped advancing", s["flags"])

    def test_style_changes_are_visible_in_reports_without_guessing_for_old_archives(self):
        rs = example(self.case)
        old = report.measure(asdict(self.case), rs)
        self.assertEqual([], old["stages"][0]["styles"])
        data = dict(style="Adaptive", source="primary", band="Melee", near=1.5, far=4,
                    secondary="Ranged", special="Unknown", utility="Manual")
        events = rs["variants"][0]["events"]
        events[3:3] = [event("autopilot.style", 2, **data), event("autopilot.style", 3, **data),
                       event("autopilot.style", 4, **dict(data, band="Long", near=20, far=36))]
        row = report.measure(asdict(self.case), rs)
        self.assertEqual(["Melee", "Long"], [d["band"] for d in row["stages"][0]["styles"]])
        report.write(self.root, [self.case], [row], None, str)
        html = (self.root / "index.html").read_text(encoding="utf8")
        self.assertIn("Melee 1.5–4 m", html)
        self.assertIn("Long 20–36 m", html)
        with (self.root / "stages.csv").open(encoding="utf-8-sig", newline="") as f:
            self.assertIn("Melee 1.5–4 m", next(csv.DictReader(f))["preferred_range"])

    def test_missing_requested_style_evidence_is_incomplete_even_after_death(self):
        for died in (True, False):
            rs = example(self.case, loss=died)
            rs["rows"]["default"].append({"kind": "event", "name": "event: autopilot.style", "status": "PASS"})
            rs["variants"][0]["events"].insert(3, event("autopilot.style", 3, near=12, far=4))
            self.assertEqual("incomplete", report.measure(asdict(self.case), rs)["status"])

    def test_replay_subsets_and_spreadsheet_safe_stage_export(self):
        rs = example(self.case, True)
        next(e for e in rs["variants"][0]["events"] if e["kind"] == "character.death")["data"]["killer"] = "=1+2"
        loss = report.measure(asdict(self.case), rs)
        extra = bench.Case("MercBody", 31, "blackbeach", 1, 1)
        rs = example(extra)
        rs["variants"][0]["events"].insert(3, event("autopilot.fall", 12, sawEdge=True))
        flagged = report.measure(asdict(extra), rs)
        pending = report.measure(asdict(extra), {})
        report.write(self.root, [self.case, extra, extra], [loss, flagged, pending], "incomplete", str)
        self.assertEqual([asdict(self.case)], jsonio.read(self.root / "losses.json"))
        self.assertEqual([asdict(self.case), asdict(extra)], jsonio.read(self.root / "flagged.json"))
        with (self.root / "stages.csv").open(encoding="utf-8-sig", newline="") as f:
            first, second = csv.DictReader(f)
        self.assertEqual("'=1+2", first["killer"])
        self.assertEqual("fall after edge warning", second["flags"])
        self.assertEqual("pass", second["status"])
        html = (self.root / "index.html").read_text(encoding="utf8")
        self.assertIn("losses.json", html)
        self.assertIn("1 of 2 scored trials passed", html)

    def test_missing_result_or_extra_variants_are_never_scored(self):
        for key, value in (("set_id", None), ("variants", example(self.case)["variants"] * 2)):
            rs = example(self.case)
            rs[key] = value
            self.assertEqual("incomplete", report.measure(asdict(self.case), rs)["status"])

    def test_all_uses_live_roster_once_and_retains_checks(self):
        def play(paths, jobs, say):
            for job in jobs:
                spec = job.sc
                case = bench.Case(spec.run["survivor"], 12, "golemplains", 1, 1)
                job.rs = example(case)
                self.assertEqual(9, spec.check_count)
            return [j.rs for j in jobs], None
        with mock.patch.object(bench.rounds, "play", side_effect=play):
            code, output = self.command("--survivors", "all", "--seed", "12")
        self.assertEqual(0, code, output)
        dest, = (self.paths.lab_root / "benchmarks").iterdir()
        self.assertEqual(["CommandoBody", "MercBody"], [x["survivor"] for x in jsonio.read(dest / "plan.json")])
        self.assertEqual(2, len(jsonio.read(dest / "results.json")["trials"]))
        self.assertTrue((dest / "index.html").is_file())
        self.assertEqual(2, len(list(dest.glob("*.yaml"))))
        self.assertFalse(list(dest.glob("draft*")))

    def test_held_or_refused_stops_next_batch(self):
        for held in (False, True):
            def stop(paths, jobs, say):
                if held:
                    jobs[0].rs = {"held": {"run_id": "r1"}}
                else:
                    jobs[0].refused = "setup failed"
                return [], "halt"
            with mock.patch.object(bench.rounds, "play", side_effect=stop) as play:
                code, output = self.command("--seeds", "2")
                self.assertEqual(3 if held else 1, code, output)
                play.assert_called_once()
                self.assertIn("held for your decision" if held else "setup failed", output)

    def test_a_hold_that_no_trial_shows_ends_it_as_held_too(self):
        """It can come from the stop of a game that an earlier command kept, or refuse a launch (#247)."""
        run_id = "20261209-101500-kept"
        held = self.paths.lab_root / "runs" / run_id / "held.json"
        held.parent.mkdir(parents=True)
        jsonio.write_atomic(held, {"steamChanged": ["a"]})
        for over in ("run %s is held for your decision" % run_id, None):
            with self.subTest(over=over), \
                    mock.patch.object(bench.rounds, "play", side_effect=lambda paths, jobs, say: ([], over)) as play:
                code, output = self.command("--seeds", "2")
                self.assertEqual(3, code, output)
                play.assert_called_once()
                self.assertIn("rp stop %s --yes ends it" % run_id, output)
                newest = max((self.paths.lab_root / "benchmarks").iterdir(), key=lambda p: p.stat().st_mtime_ns)
                self.assertEqual("held", jsonio.read(newest / "results.json")["stopped"])

    def test_all_without_catalog_is_refused(self):
        with self.assertRaises(scenario.ScenarioError):
            bench.expand([self.case], [])

    def test_resume_rechecks_archived_result_and_keeps_losses(self):
        ident = "20260101-010101-abcd1234"
        source = self.paths.lab_root / "benchmarks" / ident
        source.mkdir(parents=True)
        jsonio.write_atomic(source / "plan.json", [asdict(self.case)] * 2)
        jsonio.write_atomic(source / "results.json", {"trials": [{"status": "pass", "result": "trial"}]})
        with mock.patch.object(bench.report, "load", return_value=example(self.case, True)):
            code, output = self.command("--resume", ident, "--dry-run")
            self.assertEqual(0, code, output)
            self.assertIn("verified 1 of 2", output)
            self.assertEqual(1, output.count("seed 37"))
        wrong = example(self.case)
        wrong["variants"][0]["manifest"]["runSeedRead"] = 28
        with mock.patch.object(bench.report, "load", return_value=wrong), mock.patch.object(bench.rounds, "play") as play:
            self.assertNotEqual(0, self.command("--resume", ident)[0])
            self.assertNotEqual(0, self.command("--resume", "../other")[0])
            play.assert_not_called()

    def test_different_builds_flag_the_summary(self):
        a = report.measure(asdict(self.case), example(self.case))
        self.assertFalse(report.mixed([a, a]))
        self.assertTrue(report.mixed([a, dict(a, core="other")]))

    def test_bounded_roster_resume_keeps_the_whole_plan(self):
        played = []
        archived = {}

        def play(paths, jobs, say):
            for job in jobs:
                run = job.sc.run
                c = bench.Case(run["survivor"], run["seed"], run["stage"], 1, 1)
                played.append(c)
                key = "run-%d" % len(played)
                job.rs = archived[key] = dict(example(c, loss=len(played) == 1), set_id=key)
            return list(archived.values()), None

        with mock.patch.object(bench.rounds, "play", side_effect=play), \
                mock.patch.object(bench.report, "load", side_effect=lambda paths, key: archived[key]):
            code, output = self.command("--survivors", "all", "--seed", "22", "--repeat", "2", "--limit", "1")
            self.assertEqual(4, code, output)
            dest, = (self.paths.lab_root / "benchmarks").iterdir()
            self.assertEqual(4, len(jsonio.read(dest / "plan.json")))
            self.assertEqual(1, len(played))
            self.assertEqual("paused", jsonio.read(dest / "results.json")["stopped"])
            self.assertIn(dest.name, self.command("--list")[1])
            code, output = self.command("--resume", dest.name, "--limit", "2")
            self.assertEqual(4, code, output)
            self.assertEqual(["CommandoBody", "MercBody", "CommandoBody"], [sc.survivor for sc in played])
            newer, = (d for d in dest.parent.iterdir() if d != dest)
            code, output = self.command("--resume", newer.name)
            self.assertEqual(1, code, output)   # first loss counts
            self.assertEqual(4, len(played))
            self.assertEqual("MercBody", played[-1].survivor)

    def test_resume_only_retries_missing_evidence_even_mid_batch(self):
        ident = "20260201-010101-abcd1234"
        source = self.paths.lab_root / "benchmarks" / ident
        source.mkdir(parents=True)
        second = bench.Case("MercBody", 42, "blackbeach", 1, 1)
        jsonio.write_atomic(source / "plan.json", [asdict(self.case), asdict(second)])
        jsonio.write_atomic(source / "results.json", {"trials": [
            {"status": "incomplete"}, {"status": "pass", "result": "trial"}]})
        with mock.patch.object(bench.report, "load", return_value=example(second, True)), \
                mock.patch.object(bench.rounds, "play") as play:
            code, output = self.command("--resume", ident, "--dry-run")
            self.assertEqual(0, code, output)
            self.assertIn("seed 37", output)
            self.assertNotIn("seed 42", output)
            play.assert_not_called()

    def test_bad_batches_never_launch(self):
        with mock.patch.object(bench.rounds, "play") as play:
            for args in (["--limit", "0"], ["--repeat", "-1"], ["--repeat", "334"], ["--list", "--seed", "1"],
                         ["--compare", "a", "b", "--limit", "4"]):
                self.assertNotEqual(0, self.command(*args)[0])
            play.assert_not_called()

    def test_offline_report_on_a_partial_batch_rechecks_evidence_and_cannot_launch(self):
        source = self.paths.lab_root / "benchmarks" / "20260201-010101-abcd1234"
        source.mkdir(parents=True)
        jsonio.write_atomic(source / "plan.json", [asdict(self.case)] * 2)
        saved = {"trials": [{"status": "incomplete", "result": "trial"}], "requested": 2}
        jsonio.write_atomic(source / "results.json", saved)
        with mock.patch.object(bench.report, "load", return_value=example(self.case, True)), \
                mock.patch.object(bench.rounds, "play") as play:
            code, output = self.command("--report", source.name)
            self.assertEqual(0, code, output)
            self.assertNotEqual(0, self.command("--report", source.name, "--limit", "3")[0])
            play.assert_not_called()
        dest, = (d for d in source.parent.iterdir() if d != source)
        self.assertEqual(saved, jsonio.read(source / "results.json"))
        fresh = jsonio.read(dest / "results.json")
        self.assertEqual(2, fresh["requested"])
        self.assertEqual("loss", fresh["trials"][0]["status"])
        self.assertEqual("paused", fresh["stopped"])
        self.assertEqual([asdict(self.case)], jsonio.read(dest / "losses.json"))
        self.assertEqual(0, self.command("--replay", str(dest / "losses.json"), "--dry-run")[0])

    def test_unfinished_discovery_cannot_resume_as_a_commando_only_study(self):
        def play(paths, jobs, say):
            jobs[0].refused = "first launch refused"
            return [], "halt"
        with mock.patch.object(bench.rounds, "play", side_effect=play):
            self.assertEqual(1, self.command("--survivors", "all")[0])
        source, = (self.paths.lab_root / "benchmarks").iterdir()
        with mock.patch.object(bench.rounds, "play") as second:
            self.assertNotEqual(0, self.command("--resume", source.name)[0])
            second.assert_not_called()


class ImpactTests(unittest.TestCase):
    def sample(self, *events, death=40):
        return report.stage([event("stage.start", 10, scene="a"), *events,
                             event("character.death", death, player=True)], False)

    def test_detonation_can_kill_without_a_warning_or_a_big_hit(self):
        s = self.sample(event("autopilot.goal", 31, goal="Retreat"),
                        event("autopilot.novaImpact", 40, blasts=1, hit=True, reports=1, damage=3.5,
                              coreBlocked=True, surfaceBlocked=False, tracked=True, searches=0, routes=0),
                        event("autopilot.novaImpact", 41, hit=False, blasts=1))
        i, = s["nova_impacts"]
        self.assertEqual((i["at_s"], i["hit"], i["damage"], i["retreat_s"]), (30, True, 3.5, 0))
        self.assertEqual((i["core_blocked"], i["surface_blocked"]), (True, False))
        self.assertIsNone(i["lead_s"])
        self.assertEqual(i["searches"], 0)
        self.assertEqual(s["warnings"], [])
        self.assertIn("Nova impacts", report.warning_table([("One", {"stages": [s]})]))

    def test_nova_cover_separates_arrival_obstruction_and_blast(self):
        plan = dict(metres=7, samples=44, arrivalS=.58, blockedS=.596)
        data = dict(tracked=True, searches=2, routes=1, plans=[plan], blasts=1, hit=True)
        s = self.sample(event("autopilot.novaImpact", 24, **data))
        impact, = s["nova_impacts"]
        self.assertEqual(impact["plans"], [plan])
        self.assertTrue(impact["hit"])
        html = report.warning_table([("One", {"stages": [s]})])
        self.assertIn("Selected Nova cover routes", html)
        self.assertIn("<td>0.596</td>", html)

    def test_nova_cover_missing_incomplete_and_empty_plans(self):
        plan = dict(metres=4, samples=20, arrivalS=None, blockedS=0)
        data = dict(tracked=True, searches=2, routes=1, blasts=1, hit=True)

        def plans(**overrides):
            result = self.sample(event("autopilot.novaImpact", 24, **(data | overrides)))
            return result["nova_impacts"][0]["plans"]

        self.assertEqual(plans(plans=[plan]), [plan])
        self.assertIsNone(plans())
        self.assertIsNone(plans(tracked=False, plans=[plan]))
        self.assertIsNone(plans(plans=[]))
        self.assertIsNone(plans(plans=[dict(plan, samples=0)]))
        self.assertIsNone(plans(plans=[dict(plan, metres=8)]))
        self.assertIsNone(plans(plans=[dict(plan, arrivalS=float("nan"))]))
        self.assertIsNone(plans(plans=[{k: v for k, v in plan.items() if k != "arrivalS"}]))
        self.assertEqual(plans(routes=0, plans=[]), [])

    def test_nova_shelter_counts_do_not_imply_a_miss(self):
        data = dict(tracked=True, searches=2, probes=96, probeCells=57, passing=7,
                    shelterCells=5, shortCells=3, tenCells=3, withinWalk=3, beforeImpact=1,
                    unknownSpeed=0, blasts=1, hit=True)
        s = self.sample(event("autopilot.novaImpact", 24, **data))
        i, = s["nova_impacts"]
        self.assertTrue(i["hit"])
        self.assertEqual(i["coverage"]["beforeImpact"], 1)
        self.assertEqual(i["coverage"]["shelterCells"], 5)
        self.assertIn("Nova shelter options", report.warning_table([("One", {"stages": [s]})]))
        for change in ({"tracked": False}, {"passing": True}, {"probes": -1}, {"probeCells": 99},
                       {"shortCells": 6}, {"withinWalk": 6}, {"beforeImpact": 4}, {"unknownSpeed": 8}):
            s = self.sample(event("autopilot.novaImpact", 24, **{**data, **change}))
            self.assertIsNone(s["nova_impacts"][0]["coverage"])

    def test_old_nova_reports_and_zero_options_are_different(self):
        s = self.sample(event("autopilot.novaImpact", 25, tracked=True, searches=2),
                        event("autopilot.novaImpact", 29, tracked=True, searches=2, probes=96,
                              probeCells=50, passing=0, shelterCells=0, shortCells=0, tenCells=0,
                              withinWalk=0, beforeImpact=0, unknownSpeed=0))
        a, b = s["nova_impacts"]
        self.assertIsNone(a["coverage"])
        self.assertEqual(b["coverage"]["beforeImpact"], 0)

    def test_nova_contact_excludes_missing_and_unseen_data(self):
        base = dict(tracked=True, leadS=2.5, primaryRequested=False, outgoingReports=2, outgoingDamage=15.5)
        def sample(**changes):
            stage = self.sample(event("autopilot.novaImpact", 24, **{**base, **changes}))
            return stage["nova_impacts"][0]["contact"]
        self.assertEqual(sample(), {"primary": False, "reports": 2, "damage": 15.5})
        self.assertEqual(sample(primaryRequested=True, outgoingReports=0, outgoingDamage=0),
                         {"primary": True, "reports": 0, "damage": 0})
        for change in (dict(tracked=False), dict(leadS=None), dict(primaryRequested=1),
                       dict(outgoingReports=True), dict(outgoingReports=0), dict(outgoingDamage=-1),
                       dict(outgoingReports=-1), dict(outgoingDamage=None), dict(outgoingDamage=float("nan"))):
            self.assertIsNone(sample(**change), change)
        old = self.sample(event("autopilot.novaImpact", 25, tracked=True, leadS=2))
        self.assertIsNone(old["nova_impacts"][0]["contact"])
        self.assertIn("Damage to Vagrant", report.warning_table([("One", {"stages": [old]})]))

    def test_separate_impacts_retreat_and_damage_reports(self):
        s = self.sample(event("autopilot.goal", 21, goal="Retreat"),
                        event("autopilot.novaImpact", 24, blasts=1, hit=False, reports=0, tracked=True,
                              searches=4, routes=1, leadS=2.5, surfaceBlocked=True, plannedBlocked=False),
                        event("autopilot.goal", 26, goal="Fight"),
                        event("autopilot.novaImpact", 35, blasts=1, hit=True, reports=1, damage=0))
        a, b = s["nova_impacts"]
        self.assertEqual((a["hit"], a["damage"], a["retreat_s"]), (False, None, 2))
        self.assertEqual((a["routes"], a["searches"], a["lead_s"], a["planned_blocked"]), (1, 4, 2.5, False))
        self.assertEqual((b["hit"], b["damage"], b["retreat_s"]), (True, 0, 0))

    def test_no_guess_from_ambiguous_or_missing_evidence(self):
        s = self.sample(event("autopilot.novaImpact", 24, blasts=2, hit=True, reports=0, damage=0,
                              coreBlocked=1, surfaceBlocked="true", searches=0, leadS=True, tracked=False),
                        event("autopilot.novaImpact", 26, blasts=True, hit=False, reports=1, damage=-3,
                              tracked=True, searches=1, routes=2))
        for i in s["nova_impacts"]:
            for key in ("hit", "damage", "lead_s", "routes", "retreat_s", "core_blocked", "surface_blocked"):
                self.assertIsNone(i[key])
        self.assertIsNone(s["nova_impacts"][0]["searches"])
        self.assertEqual(self.sample(event("autopilot.combat", 24, danger="Nova"))["nova_impacts"], [])
        self.assertEqual(report.warning_table([("Old", {"stages": [{"scene": "old"}]})]), "")


class WarningTests(unittest.TestCase):
    def measure(self, *events, end=80, death=False):
        tail = event("character.death", end, player=True) if death else event("stage.complete", end, scene="a")
        return report.stage([event("stage.start", 10, scene="a"), event("teleporter.state", 20, state="charging"),
                             *events, tail], False)["warnings"]

    def test_sampled_damage_does_not_include_lead_in_or_post_death(self):
        w, = self.measure(event("autopilot.cover", 22, seeking=True),
                          event("autopilot.combat", 25, danger="Nova", bossVisible=True, bossHp=.22, hp=.41),
                          event("damage.summary", 26, bossDealt=70, taken=21),
                          event("autopilot.combat", 27, danger="Nova"),
                          event("damage.summary", 28, bossDealt=0, taken=12),
                          event("damage.summary", 29, bossDealt=90, taken=31), end=28.5, death=True)
        self.assertEqual((w["kind"], w["at_s"], w["boss_hp"], w["hp"]), ("Nova", 15, .22, .41))
        self.assertEqual((w["samples"], w["boss_damage"], w["taken"]), (1, 0, 12))
        self.assertTrue(w["cover_requested"])
        self.assertFalse(w["survived_5s"])

    def test_heartbeat_is_one_warning_and_later_warning_gets_its_own_window(self):
        first, second = self.measure(event("autopilot.combat", 21, danger="Laser"),
                                     event("autopilot.combat", 28, danger="Laser"),
                                     event("autopilot.combat", 29, danger="None"),
                                     event("autopilot.combat", 35, danger="Laser"), end=37)
        self.assertTrue(first["survived_5s"])
        self.assertIsNone(second["survived_5s"])
        self.assertIsNone(first["boss_damage"])
        self.assertIsNone(first["taken"])
        self.assertEqual(first["samples"], 0)

    def test_no_guess_from_malformed_samples_or_missing_boss(self):
        w, = self.measure(event("autopilot.combat", 25, danger="Nova", bossVisible=False, bossHp=.1),
                          event("damage.summary", 27, bossDealt=True, taken=3),
                          event("damage.summary", 29, bossDealt=3, taken=-1))
        self.assertIsNone(w["boss_hp"])
        self.assertIsNone(w["boss_damage"])
        self.assertIsNone(w["taken"])
        self.assertEqual(self.measure(event("autopilot.combat", 19, danger="Nova"),
                                      event("teleporter.state", 27, state="charged"),
                                      event("autopilot.combat", 30, danger="Laser")), [])

    def test_no_double_count_on_flicker_and_no_zero_from_missing_fields(self):
        w, = self.measure(event("autopilot.combat", 25, danger="Nova"),
                          event("autopilot.combat", 26, danger="None"),
                          event("autopilot.combat", 27, danger="Nova"),
                          event("damage.summary", 29, taken=8),
                          event("autopilot.cover", 30, seeking=True), end=30, death=True)
        self.assertEqual(w["taken"], 8)
        self.assertIsNone(w["boss_damage"])
        self.assertTrue(w["cover_requested"])
        self.assertFalse(w["survived_5s"])


class ComparisonTests(unittest.TestCase):
    old = "20261210-123456-001122aa"
    new = "20261211-234500-ffee1234"
    a = bench.Case("HuntressBody", 37, "golemplains", 1, 1)
    b = bench.Case("MercBody", 47, "blackbeach", 1, 1)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = make_lab(Path(tmp.name), "smoke")
        self.base = self.paths.lab_root / "benchmarks"
        self.evidence = {}

    def save(self, ident, *items):
        dest = self.base / ident
        dest.mkdir(parents=True)
        trials = []
        for i, (case, outcome) in enumerate(items):
            if outcome is None:
                trials.append({"status": "incomplete"})
                continue
            key = ident + "-%d" % i
            rs = dict(example(case, loss=outcome == "loss"), set_id=key)
            rs["variants"][0]["build"]["runpilot"]["RunPilot.dll"] = ident[-8:]
            self.evidence[key] = rs
            trials.append({"status": "pass", "result": key})  # the archived events decide
        jsonio.write_atomic(dest / "plan.json", [asdict(c) for c, _ in items])
        jsonio.write_atomic(dest / "results.json", {"trials": trials, "requested": len(items)})

    def compare(self, *args):
        out = io.StringIO()
        with mock.patch.object(bench.config, "load", return_value=self.paths), \
                mock.patch.object(bench.report, "load", side_effect=lambda paths, key: self.evidence[key]), \
                mock.patch.object(bench.rounds, "play") as play:
            code = cli.main(["benchmark", "--compare", self.old, self.new, *args], out=out, messages=out)
            play.assert_not_called()
        return code, out.getvalue()

    def test_observe_filters_decisions_and_replays_only_exposed_pairs(self):
        for ident in (self.old, self.new):
            self.save(ident, (self.a, "pass"), (self.b, "loss"), (self.a, "pass"))
        stream = self.evidence[self.new + "-1"]["variants"][0]["events"]
        for t, metres, phase in ((55, 4, "selected"), (60, 4, "selected"), (61, 4, "occluded"),
                                 (62, 10, "selected"), (71, 4, "selected")):
            stream.append(event("autopilot.novaCover", t, metres=metres, phase=phase, unrelated="never publish"))
        stream.sort(key=lambda e: e["gt"])
        code, output = self.compare("--observe", "autopilot.novaCover", "--where", "phase=selected", "--where", "metres=4")
        self.assertEqual(0, code, output)
        path, = self.base.glob("*/comparison.json")
        result = jsonio.read(path)
        self.assertEqual(result["observation"]["after_cases"], 1)
        self.assertEqual(result["observation"]["before_cases"], 0)
        self.assertEqual(result["pairs"][1]["after"]["observed"], 2)
        self.assertEqual(result["pairs"][1]["after"]["status"], "loss")
        self.assertEqual(jsonio.read(path.parent / "observed.json"), [asdict(self.b)])
        self.assertNotIn("never publish", path.read_text(encoding="utf-8"))
        self.assertIn("observed.json", (path.parent / "index.html").read_text(encoding="utf-8"))

    def test_no_candidate_observation_does_not_credit_an_improvement(self):
        self.save(self.old, (self.a, "loss"), (self.b, None))
        self.save(self.new, (self.a, "pass"), (self.b, "pass"))
        for key in (self.old + "-0", self.new + "-1"):
            self.evidence[key]["variants"][0]["events"][5]["data"]["danger"] = "Nova"
        code, output = self.compare("--observe", "autopilot.combat", "--where", "danger=Nova")
        self.assertEqual(1, code, output)
        self.assertIn("No matching candidate event", output)
        path, = self.base.glob("*/comparison.json")
        data = jsonio.read(path)
        self.assertEqual(data["counts"], {"improved": 1})
        self.assertEqual(data["observation"]["after_cases"], 0)
        self.assertEqual(data["excluded"], [1, 1])

    def test_boolean_filters_and_only_the_requested_stages(self):
        events = [event("autopilot.cover", 0, seeking=True), event("autopilot.begin", 1),
                  event("autopilot.cover", 2, seeking=False), event("autopilot.cover", 3),
                  event("stage.complete", 4), event("autopilot.cover", 5, seeking=True),
                  event("stage.complete", 6), event("autopilot.cover", 7, seeking=True)]
        query = dict(kind="autopilot.cover", fields={"seeking": "true"})
        self.assertEqual(bench.observations(events, query, 1), 0)
        self.assertEqual(bench.observations(events, query, 2), 1)
        query["fields"]["seeking"] = "false"
        self.assertEqual(bench.observations(events, query, 1), 1)

    def test_observe_is_offline_only_and_rejects_ambiguous_filters(self):
        for args in (["--where", "hp=1"], ["--observe", "other.kind"], ["--observe", "autopilot."],
                     ["--observe", "autopilot.cover", "--where", "seeking"],
                     ["--observe", "autopilot.cover", "--where", "a=1", "--where", "a=2"]):
            with self.subTest(args=args):
                self.assertNotEqual(0, self.compare(*args)[0])
        with mock.patch.object(bench.rounds, "play") as play:
            out = io.StringIO()
            self.assertNotEqual(0, cli.main(["benchmark", "--observe", "autopilot.cover"], out=out, messages=out))
            play.assert_not_called()

    def test_regrades_matches_by_case_and_exports_regressions(self):
        self.save(self.old, (self.a, "pass"), (self.b, "loss"), (self.a, "loss"))
        self.save(self.new, (self.b, "pass"), (self.a, "loss"), (self.a, "loss"))
        code, output = self.compare()
        self.assertEqual(1, code, output)
        report_dir, = (p.parent for p in self.base.glob("*/comparison.json"))
        data = jsonio.read(report_dir / "comparison.json")
        self.assertEqual(["regressed", "improved", "unchanged"], [p["change"] for p in data["pairs"]])
        self.assertEqual([asdict(self.a)], jsonio.read(report_dir / "regressions.json"))
        with (report_dir / "comparison.csv").open(encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual("survivor seed scene stages speed repeat change before after clears_before clears_after "
                         "first_stage_delta_s to_charge_delta_s charge_delta_s boss_delta_s flags_added flags_removed "
                         "result_before result_after".split(), list(rows[0]))
        self.assertEqual([p["after"]["result"] for p in data["pairs"]], [row["result_after"] for row in rows])
        self.assertIn("HuntressBody", (report_dir / "index.html").read_text(encoding="utf8"))

    def test_warning_comparison_keeps_one_sided_exposure_and_all_losses(self):
        for ident in (self.old, self.new):
            self.save(ident, (self.a, "loss"), (self.b, "pass"), (self.a, "pass"), (self.b, "loss"))
        for ident, indexes in ((self.old, [0, 1]), (self.new, [0, 2])):
            for i in indexes:
                events = self.evidence[ident + "-" + str(i)]["variants"][0]["events"]
                events.append(event("autopilot.combat", 67, danger="Nova"))
                events.sort(key=lambda e: e["gt"])
        code, output = self.compare()
        self.assertEqual(code, 0, output)
        path, = self.base.glob("*/comparison.json")
        result = jsonio.read(path)
        self.assertEqual(result["counts"], {"unchanged": 4})
        self.assertEqual(result["warning_pairs"]["Nova"], dict(both=1, before_only=1, after_only=1, neither=1,
                                                               survived_before=0, survived_after=0, known_pairs=1))
        self.assertEqual(jsonio.read(path.parent / "nova.json"), [asdict(self.a), asdict(self.b), asdict(self.a)])
        self.assertFalse((path.parent / "laser.json").exists())
        self.assertIn("nova.json", (path.parent / "index.html").read_text(encoding="utf-8"))

    def test_unknown_outcome_excludes_both_sides_from_warning_survival_only(self):
        def row(outcome):
            return dict(stages=[dict(warnings=[dict(kind="Laser", survived_5s=outcome)])])
        pair = dict(before=row(None), after=row(True))
        result = bench.benchmark_compare.exposures([pair], "Laser")
        self.assertEqual((result["both"], result["known_pairs"], result["survived_after"]), (1, 0, 0))

    def test_pairs_do_not_slide_over_incomplete_repeats_or_count_unmatched_wins(self):
        self.save(self.old, (self.a, None), (self.a, "loss"), (self.b, "pass"))
        self.save(self.new, (self.a, "loss"), (self.a, "pass"))
        code, output = self.compare()
        self.assertEqual(0, code, output)
        path, = self.base.glob("*/comparison.json")
        data = jsonio.read(path)
        pair, = data["pairs"]
        self.assertEqual("improved", pair["change"])
        self.assertEqual(2, pair["occurrence"])
        self.assertEqual([2, 1], data["excluded"])
        self.assertFalse((path.parent / "regressions.json").exists())

    def test_shared_results_cannot_serve_as_an_independent_replay(self):
        self.save(self.old, (self.a, "pass"))
        self.save(self.new, (self.a, "pass"))
        jsonio.write_atomic(self.base / self.new / "results.json", jsonio.read(self.base / self.old / "results.json"))
        self.assertNotEqual(0, self.compare()[0])
        self.assertFalse(list(self.base.glob("*/comparison.json")))

    def test_no_pairs_across_speeds_maps_seeds_survivors_or_build_mismatches(self):
        self.save(self.old, (self.a, "pass"))
        changed = [bench.Case(**dict(asdict(self.a), **kw)) for kw in
                   (dict(seed=900), dict(speed=2), dict(survivor="MercBody"), dict(scene="blackbeach"))]
        self.save(self.new, *((c, "pass") for c in changed))
        self.assertNotEqual(0, self.compare()[0])
        self.assertFalse(list(self.base.glob("*/comparison.json")))

    def test_mixed_or_different_game_builds_refused_even_with_matches(self):
        self.save(self.old, (self.a, "pass"), (self.b, "pass"))
        self.save(self.new, (self.a, "pass"), (self.b, "pass"))
        for key, rs in self.evidence.items():
            if key.startswith(self.new):
                rs["variants"][0]["manifest"]["game"]["buildId"] = "987"
                self.assertNotEqual(0, self.compare()[0])
        self.assertFalse(list(self.base.glob("*/comparison.json")))

    def test_time_differences_only_compare_completed_first_stages(self):
        self.save(self.old, (self.a, "pass"), (self.b, "loss"))
        self.save(self.new, (self.a, "pass"), (self.b, "pass"))
        for e in self.evidence[self.new + "-0"]["variants"][0]["events"]:
            if e["gt"] >= 140:
                e["gt"] += 12
        code, output = self.compare()
        self.assertEqual(0, code, output)
        path, = self.base.glob("*/comparison.json")
        a, b = jsonio.read(path)["pairs"]
        self.assertEqual(12, a["first_clear_deltas"]["charge"])
        self.assertEqual(12, a["first_clear_deltas"]["duration"])
        self.assertEqual({}, b["first_clear_deltas"])
