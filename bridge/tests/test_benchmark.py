"""Autopilot benchmark planning, safety and measurement, without a game."""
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

    def test_all_uses_live_roster_once_and_retains_checks(self):
        def play(paths, jobs, say):
            for job in jobs:
                spec = job.sc
                case = bench.Case(spec.run["survivor"], 12, "golemplains", 1, 1)
                job.rs = example(case)
                self.assertEqual(8, spec.check_count)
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
