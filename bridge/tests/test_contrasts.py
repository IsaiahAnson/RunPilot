"""Paired observations use the same selectors and must show distinct behavior."""
from pathlib import Path
import tempfile
import unittest

import yaml

from runpilot import checks, drafts, report, scenario


class Contrasts(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.file = Path(work.name) / "pair.yaml"
        self.base = dict(name="effect", profile=dict(name="tiny", kind="minimal", source="Default"),
                         variants={v: dict(toggle={"plugins/Example": v == "changed"}) for v in ("base", "changed")},
                         run=dict(survivor="CustomBody", seed=37, stage="golemplains", pod=False, level="L0"),
                         steps=[dict(mark="trigger"), dict(wait=dict(seconds=1))],
                         checks={"changed": [dict(log=dict(text="ready"))]})
        self.pair = dict(event=dict(kind="item.pickup", after="trigger"),
                         outcomes=dict(base=dict(max=0), changed=dict(min=1)))

    def load(self, pair=None):
        data = dict(self.base, contrasts={"item-returned": self.pair if pair is None else pair})
        self.file.write_text(yaml.safe_dump(data), encoding="utf8")
        return scenario.Scenario.load(self.file)

    def test_shared_selector_and_fresh_games(self):
        sc = self.load()
        self.assertTrue(sc.fresh)
        self.assertEqual(3, sc.check_count)
        for variant in sc.variant_names:
            c = sc.checks[variant][-1]
            self.assertEqual("item-returned", c["contrast"])
            self.assertEqual("trigger", c["args"]["after"])
        self.assertEqual("log", sc.checks["changed"][0]["kind"])

    def test_bad_pair_does_not_launch(self):
        for pair in (None, {}, [], dict(self.pair, outcomes={"changed": dict(min=1)}),
                     dict(self.pair, outcomes=dict(base=dict(max=0), unknown=dict(min=1))),
                     dict(self.pair, outcomes=dict(base=dict(min=1), changed=dict(min=1))),
                     dict(self.pair, outcomes=dict(base=dict(max=0), changed=dict(kind="purchase", min=1))),
                     dict(self.pair, event=dict(kind="item.pickup", after="missing")),
                     dict(self.pair, event=dict(kind="item.pickup", max=0)),
                     dict(self.pair, state=dict(path="manifest.seed")), dict(self.pair, outcomes=[])):
            with self.subTest(pair=pair), self.assertRaises(scenario.ScenarioError):
                self.load(pair if pair is not None else "missing")
        self.base["fresh"] = False
        with self.assertRaises(scenario.ScenarioError):
            self.load()

    def test_identical_toggles_cannot_prove_a_change(self):
        self.base["variants"]["changed"] = self.base["variants"]["base"]
        with self.assertRaises(scenario.ScenarioError):
            self.load()

    def test_outcome_must_distinguish_effect_in_recorded_data(self):
        pair = dict(state=dict(path="manifest.seed"), outcomes=dict(
            base=dict(op="le", value=37), changed=dict(op="ge", value=37)))
        check = self.load(pair).checks["base"][-1]
        def grade(value):
            return checks._graded(check, dict(manifest=value))
        self.assertEqual("PASS", grade(dict(seed=36))["status"])
        self.assertEqual("FAIL", grade(dict(seed=38))["status"])
        self.assertEqual("FAIL", grade(dict(seed=37))["status"])
        self.assertEqual("FAIL", grade({})["status"])

    def test_zero_requires_recording_and_opposite_side_must_reproduce(self):
        sc = self.load()
        def grade(variant, evidence):
            return checks._graded(sc.checks[variant][-1], evidence)
        v = dict(events=[dict(kind="stage.start", t=2)], events_dropped=0,
                 markers=[dict(name="trigger", t=1)])
        self.assertEqual("PASS", grade("base", v)["status"])
        self.assertEqual("FAIL", grade("changed", v)["status"])
        for bad in (dict(v, events=[]), dict(v, events_dropped=1), dict(v, events=None), dict(v, markers={})):
            self.assertEqual("FAIL", grade("base", bad)["status"])
        v["events"].append(dict(kind="item.pickup", t=2, data={}))
        self.assertEqual("PASS", grade("changed", v)["status"])
        self.assertEqual("FAIL", grade("base", v)["status"])

    def test_named_observation_in_draft_despite_different_row_orders(self):
        sc = self.load()
        variants = [dict(variant=name, manifest=dict(seed=37), game=dict(nth=1),
                         toggles=scenario.toggles(sc, name), markers=[dict(name="trigger", t=1)],
                         events=[dict(kind="stage.start" if name == "base" else "item.pickup", t=2)],
                         events_dropped=0) for name in sc.variant_names]
        rs = checks.grade(sc, dict(variants=variants))
        table = "\n".join(drafts._kind_table(rs))
        self.assertIn("item-returned", table)
        self.assertEqual(1, table.count("item-returned"))
        self.assertIn("| contrast item-returned | PASS | PASS |", table)
        for name in sc.variant_names:
            self.assertIn("item-returned", next(r["name"] for r in rs["rows"][name] if r.get("kind") == "event"))
        partial = checks.grade(sc, dict(variants=variants[:1]))
        self.assertNotEqual("PASS", report.overall(partial)[0])

    def test_report_names_both_outcomes_when_they_differ(self):
        rows = {"base": [dict(name="contrast bloom", expect="all unchanged")],
                "changed": [dict(name="contrast bloom", expect="all dropped")]}
        for name, want in (("base", "all unchanged"), ("changed", "all dropped")):
            self.assertIn(name + " = " + want, report._expectation(dict(rows=rows), list(rows), "contrast bloom"))
        rows["changed"][0]["expect"] = "all unchanged"
        self.assertEqual("all unchanged", report._expectation(dict(rows=rows), list(rows), "contrast bloom"))

    def test_control_and_candidate_must_run_as_planned(self):
        sc = self.load()
        v = dict(variant="base", toggles={"plugins/Example": False}, game={"nth": 1},
                 markers=[dict(name="trigger", t=1)], events=[dict(kind="stage.start", t=2)], events_dropped=0)
        def outcome(vr):
            rs = checks.grade(sc, dict(variants=[vr]))
            return next(r["status"] for r in rs["rows"]["base"] if r.get("contrast"))
        self.assertEqual("PASS", outcome(v))
        self.assertEqual("FAIL", outcome(dict(v, toggles={"plugins/Example": True})))
        self.assertEqual("FAIL", outcome(dict(v, game={"nth": 2})))
        self.assertEqual("FAIL", outcome(dict(v, game={})))
        self.assertEqual("FAIL", outcome(dict(v, toggles={})))

    def test_no_zero_from_before_the_mark_or_incomplete_recording(self):
        sc = self.load()
        v = dict(events=[dict(kind="stage.start", t=.5)], events_dropped=0, markers=[dict(name="trigger", t=1)])
        self.assertEqual("FAIL", checks._graded(sc.checks["base"][-1], v)["status"])

    def test_log_and_series_are_validated_with_existing_rules(self):
        sc = self.load(dict(log=dict(contains="returned"), outcomes=self.pair["outcomes"]))
        v = dict(logs=[dict(t=2, message="ready")], logs_dropped=0)
        self.assertEqual("PASS", checks._graded(sc.checks["base"][-1], v)["status"])
        self.assertEqual("FAIL", checks._graded(sc.checks["base"][-1], dict(v, logs_dropped=1))["status"])
        with self.assertRaises(scenario.ScenarioError):
            self.load(dict(series=dict(of="bad.hp"), outcomes=dict(
                base=dict(expect="unchanged"), changed=dict(expect="dropped_on_all"))))

    def test_real_flower_scenario_checks_the_same_groups_on_both_sides(self):
        root = Path(__file__).resolve().parents[2]
        sc = scenario.Scenario.load(root / "scenarios" / "ancientscepter-flower.yaml")
        def damage(variant, health=None):
            c = next(c for c in sc.checks[variant] if c.get("contrast") == "outlived-damage")
            samples = []
            if health is not None:
                players = {"custom-body": {"hp": [[1., 80], [2., health]]}}
                samples.append(dict(afterT=.5, result=dict(series={"group-b": players})))
            return checks._graded(c, dict(samples=samples))["status"]
        self.assertEqual("PASS", damage("patch-off", 80))
        self.assertEqual("FAIL", damage("patch-on", 80))
        self.assertEqual("PASS", damage("patch-on", 56))
        self.assertEqual("FAIL", damage("patch-off", 56))
        self.assertEqual("FAIL", damage("patch-on"))
