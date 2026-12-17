"""Round 61 needs the control, actual contact, and recovery on the same attempt."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("wildborn_lab", ROOT / "tools/wildborn_lab.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class SlideTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "wildborn-slide-1"
        self.folder.mkdir()
        self.report = self.folder / "trace-test.report.md"
        self.report.write_text("".join(
            f"| {n} | watched | **PASS** | yes |\n" for n in range(1, 5)), encoding="utf-8")
        self.trace = self.folder / "trace-test.jsonl"
        self.events = [dict(ev="run_start", slideOff=8, survivor="WildbornBody")]
        for i, speed in enumerate([0, 8, 8]):
            if i < 2:
                self.events.append(dict(ev="slideoff_cmd", push=speed))
            self.events.extend([
                dict(ev="hurt_cmd", hp=.2),
                dict(ev="retreat", hp=.2),
                dict(ev="onyou_cmd", side=0, up=0),
                dict(ev="stood_on_you", secs=.36 if speed else 3.2, rest=True, who="you", how="off", push=speed),
                dict(ev="snap", grounded=True, ownerDist=3.6, hp=.42, enemies=3 if i == 2 else 0),
                dict(ev="retreat_end", hp=.52, after=4.2),
            ])

    def grade(self, events):
        self.trace.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        return runner.usable(self.report, 0)

    def test_paired_rest(self):
        self.assertTrue(self.grade(self.events))

    def test_no_raw_evidence(self):
        self.assertFalse(runner.usable(self.report, 0))
        self.assertFalse(self.grade([]))
        self.trace.write_text("not JSON", encoding="utf-8")
        self.assertFalse(runner.usable(self.report, 0))

    def test_old_behavior_must_be_observed(self):
        self.events[5]["secs"] = .4
        self.assertFalse(self.grade(self.events))

    def test_interruption_cannot_borrow_recovery(self):
        self.events[14] = dict(ev="down")
        self.assertFalse(self.grade(self.events))

    def test_off_but_not_healed(self):
        self.events[-1]["hp"] = .41
        self.assertFalse(self.grade(self.events))

    def test_missing_or_wrong_contact(self):
        for field, value in (("who", "friend"), ("rest", False), ("push", 0),
                             ("secs", 1.4), ("secs", 0), ("how", "placed")):
            with self.subTest(field=field):
                events = list(self.events)
                events[12] = dict(events[12], **{field: value})
                self.assertFalse(self.grade(events))

    def test_saw_beast_beside_the_player(self):
        self.events[13]["onYou"] = "you"
        self.assertFalse(self.grade(self.events))

    def test_pressure_requires_enemies(self):
        self.events[-2]["enemies"] = 0
        self.assertFalse(self.grade(self.events))

    def test_extra_health_command_cannot_complete_a_rest(self):
        self.events.insert(-1, dict(ev="hurt_cmd", hp=1))
        self.assertFalse(self.grade(self.events))

    def test_repeated_health_commands_require_new_contact(self):
        self.events.insert(-1, dict(ev="hurt_cmd", hp=.2))
        self.assertFalse(self.grade(self.events))

    def test_watcher_error_is_not_a_pass(self):
        with self.report.open("a", encoding="utf-8") as f:
            f.write("| 5 | helper failed | **ERROR** | unexpected |\n")
        self.assertFalse(self.grade(self.events))

    def test_missing_required_row_is_not_filled_by_another(self):
        with self.report.open("a", encoding="utf-8") as f:
            f.write("| 1 | second copy | **PASS** | yes |\n")
        self.assertFalse(self.grade(self.events))

    def test_watcher_and_raw_checks_are_both_needed(self):
        self.report.write_text("| 1 | watched | **PASS** | yes |\n", encoding="utf-8")
        self.assertFalse(self.grade(self.events))
        self.assertEqual(1, runner.table(self.folder.parent, []))
