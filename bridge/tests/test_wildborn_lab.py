"""Offline regression cases for the Wildborn watcher wrapper (#128)."""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runpilot import config, scenario

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("wildborn_lab", ROOT / "tools/wildborn_lab.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
PASS = "| 1 | moves | **PASS** | yes |\n"
NO_DATA = "| 2 | riding | **NO DATA** | no mount |\n"
FAILED = "| 3 | rests | **FAIL** | no |\n"


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lab = Path(temp.name)
        self.report = self.lab / "report.md"

    def test_no_report(self):
        self.assertFalse(runner.usable(self.report, 0))

    def test_bad_report(self):
        for content in (b"", b"no checks", b"\xff", NO_DATA.encode(), (PASS + FAILED).encode()):
            with self.subTest(content=content):
                self.report.write_bytes(content)
                self.assertFalse(runner.usable(self.report, 0))

    def test_partial_scenario(self):
        self.report.write_text(PASS + NO_DATA, encoding="utf-8")
        self.assertTrue(runner.usable(self.report, 0))
        self.assertFalse(runner.usable(self.report, 2))

    def test_table_verdict(self):
        folder = self.lab / "wildborn-foot-1"
        folder.mkdir()
        for body, code in ((PASS + NO_DATA, 0), (PASS + FAILED, 1), ("", 1), (NO_DATA, 1)):
            (folder / "a.report.md").write_text(body, encoding="utf-8")
            self.assertEqual(runner.table(self.lab, []), code)

    def test_incomplete_marker_wins_over_partial_pass(self):
        folder = self.lab / "partial"
        folder.mkdir()
        (folder / "incomplete").touch()
        (folder / "a.report.md").write_text(PASS, encoding="utf-8")
        self.assertEqual(runner.table(self.lab, []), 1)

    def test_structured_shutdown_ignores_display_redaction(self):
        paths = self.paths()
        # Matching the run name in CLI output used to time out on this result.
        clean = ("run <profile name> ended", True)
        for report, lock, expected in ((clean, None, True), (None, None, False),
                                       (("unchanged at first, changed later", False), None, False),
                                       (clean, {"runId": "test", "alive": True}, False),
                                       (clean, {"unreadable": True}, False),
                                       (clean, {"runId": "other", "alive": True}, False)):
            with self.subTest(report=report, lock=lock), patch.object(runner, "LATE_WAIT_S", -1), \
                    patch.object(runner.launcher, "ended_report", return_value=report), \
                    patch.object(runner.launcher, "held_info", return_value=None), \
                    patch.object(runner.lab, "lock_info", return_value=lock):
                self.assertEqual(runner.saves_clean(paths, "test"), expected)

    def test_waits_for_watcher_to_finish(self):
        with patch.object(runner.lab, "lock_info", side_effect=[{"runId": "test", "alive": True}, None]), \
                patch.object(runner.launcher, "ended_report", return_value=("verified", True)), \
                patch.object(runner.launcher, "held_info", return_value=None), patch.object(runner.time, "sleep") as wait:
            self.assertTrue(runner.saves_clean(self.paths(), "test"))
            wait.assert_called_once()

    def test_held_run_never_proceeds(self):
        with patch.object(runner.lab, "lock_info", return_value={"runId": "test", "alive": True}), \
                patch.object(runner.launcher, "held_info", return_value={"owner": "tester"}), \
                patch.object(runner.time, "sleep") as wait:
            self.assertFalse(runner.saves_clean(self.paths(), "test"))
            wait.assert_not_called()

    def paths(self):
        return config.load({"USERPROFILE": str(self.lab), "RUNPILOT_STEAM_ID3": "1",
                            "RUNPILOT_LAB": str(self.lab / "isolated")})

    def test_invalid_profile_before_launch(self):
        source = self.lab / "bad.yaml"
        source.write_text("name: example\nprofile:\n  name: ../other\n", encoding="utf-8")
        with patch.object(runner, "python") as execute, self.assertRaises(scenario.ScenarioError):
            runner.run_one(ROOT, self.lab / "watcher", source, self.paths())
        execute.assert_not_called()

    def test_config_restored_only_after_clean_shutdown(self):
        paths = self.paths()
        settings = paths.lab_root / "profiles/wildborn/BepInEx/config/com.Mentalize.WildbornSpike.cfg"
        settings.parent.mkdir(parents=True)
        for clean in (True, False):
            settings.write_bytes(b"old")
            def launch(*args, **kwargs):
                settings.write_bytes(b"new")
                (paths.lab_root / "runs" / ("test-wildborn-" + str(clean))).mkdir(parents=True)
                return subprocess.CompletedProcess([], 1, "", "")
            with patch.object(runner, "python", side_effect=launch), patch.object(runner, "saves_clean", return_value=clean), \
                    patch.object(runner.time, "sleep"):
                call = (ROOT, Path("watcher"), ROOT / "scenarios/wildborn-boot.yaml", paths)
                if clean:
                    self.assertEqual(runner.run_one(*call), 1)
                else:
                    with self.assertRaises(SystemExit) as failure:
                        runner.run_one(*call)
                    self.assertEqual(failure.exception.code, runner.UNCLEAN)
                self.assertEqual(settings.read_bytes(), b"old" if clean else b"new")
