"""The rp command line (plan Task 15): doctor, call's argument sources, and rp.py from any folder."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runpilot import baseline, cli, config, jsonio, launcher
from tests import test_scenario
from tests.fake_host import HostTestCase, world_env

REPO = Path(__file__).resolve().parents[2]
ANY_TEXT = "\u52a0\u8f7d caf\u00e9 \U0001f600 \x81"         # a pipe's code page here has the second word only


def pipe():
    """What Python gives a command on a Western PC whose output goes into another program or a file."""
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252")


def piped(stream):
    return stream.buffer.getvalue().decode("cp1252").splitlines()


class DoctorTests(HostTestCase):
    def run_cli(self, *argv, stdin=None):
        out = io.StringIO()
        with mock.patch.dict(os.environ, world_env(self.root)), mock.patch.object(cli, "hopoo_views", lambda paths: None):
            code = cli.main(list(argv), out=out, stdin=stdin)
        return code, out.getvalue().splitlines()

    def test_doctor_prints_ready(self):
        code, lines = self.run_cli("doctor", "smoke")
        self.assertEqual(code, 0)
        self.assertTrue(lines[-1].endswith("ready to launch"), lines)
        self.assertRegex(lines[-1], r"^\d{1,2}:\d{2}:\d{2} [AP]M ")

    def test_doctor_lists_problems(self):
        self.fake.steam = False
        code, lines = self.run_cli("doctor", "smoke")
        self.assertEqual(code, 1)
        self.assertTrue(any(line.endswith("Steam isn't running") for line in lines), lines)
        self.assertNotIn("ready to launch", lines[-1])

    def test_doctor_warns_about_stale_registry_shadow(self):
        out = io.StringIO()
        views = {"inside": {"a": 1}, "outside": {"a": 2}}
        with mock.patch.dict(os.environ, world_env(self.root)), mock.patch.object(cli, "hopoo_views", lambda paths: views):
            cli.main(["doctor", "smoke"], out=out)
        self.assertIn("stale copy", out.getvalue())

    def test_hopoo_views_paths_pass_regwatch(self):          # review #15: regwatch's own argument check
        import regwatch
        checked = []

        def run(argv, **kw):
            regwatch._parse(argv[4:])
            checked.append("inside")
            jsonio.write_atomic(Path(argv[-1]), {"values": {"a": 1}})
            return subprocess.CompletedProcess(argv, 0)

        def outside(paths, run_dir, args, result, key):
            regwatch._parse(args)
            checked.append("outside")
            return {"values": {"a": 1}}

        with mock.patch.object(subprocess, "run", run), mock.patch.object(baseline, "_regwatch", outside):
            views = cli.hopoo_views(self.P)
        self.assertEqual(checked, ["inside", "outside"])
        self.assertEqual(views, {"inside": {"a": 1}, "outside": {"a": 1}})
        self.assertEqual([p.name for p in (self.P.lab_root / "tmp").iterdir()], [], "the doctor's folder is removed")


class CallTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        test = self

        class Client:
            def call(self, command, args=None, **kw):
                test.calls.append((command, args, kw.get("lease_id")))
                return {"ok": command}

        class Keeper:
            lease_id = "lease-1"

            def stop(self, release=True):
                test.stopped = release

        self.handle = mock.Mock(run_id="20261209-101500-smoke", client=Client(), keeper=Keeper())
        tmp = tempfile.mkdtemp(prefix="rp-cli-")
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        self.tmp = Path(tmp)
        patcher = mock.patch.object(launcher, "attach", lambda paths, run_id=None, lease=True: self.handle)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(config, "load", lambda env=None: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_call_reads_json_file_and_stdin(self):
        args_file = self.tmp / "args.json"
        args_file.write_text('{"value": 0, "name": "caf\\u00e9"}', encoding="utf-8")
        out = io.StringIO()
        self.assertEqual(cli.main(["call", "time.scale", "--json-file", str(args_file)], out=out), 0)
        self.assertEqual(cli.main(["call", "time.scale", "--json-file", "-"], out=out,
                                  stdin=io.StringIO('{"value": 0, "name": "caf\\u00e9"}')), 0)
        self.assertEqual(cli.main(["call", "time.scale", '{"value": 0, "name": "caf\\u00e9"}'], out=out), 0)
        expected = ("time.scale", {"value": 0, "name": "café"}, "lease-1")
        self.assertEqual(self.calls, [expected] * 3)
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1]), {"ok": "time.scale"})

    def test_an_answer_stays_json_in_a_pipe_that_lacks_its_characters(self):
        self.handle.client.call = lambda *args, **kw: {"text": ANY_TEXT}
        out = pipe()
        self.assertEqual(cli.main(["call", "game.status"], out=out), 0)
        self.assertEqual(json.loads(piped(out)[-1]), {"text": ANY_TEXT})

    def test_call_refuses_bad_json(self):
        out = io.StringIO()
        self.assertEqual(cli.main(["call", "time.scale", "{value: 0}"], out=out), 2)
        self.assertEqual(self.calls, [])


class MembersTests(unittest.TestCase):
    """rp doctor --members runs the member suite against the game's files."""

    def members(self, **ps):
        out, recorded = io.StringIO(), []
        with mock.patch.object(cli.procs, "run_ps", **ps), \
                mock.patch.object(launcher, "app_state", lambda paths: {"buildid": "27247517"}), \
                mock.patch.object(launcher, "record_members_checked", lambda paths, build: recorded.append(build)):
            ok = cli._members(mock.Mock(repo_root=Path("C:/repo")), cli.Out(out))
        return ok, out.getvalue(), recorded

    def test_a_missing_shortcut_is_said_and_stops_nothing(self):
        ok, text, recorded = self.members(return_value="PASS method RoR2.A\nNOTE field RoR2.B.C: no field C on RoR2.B\n"
                                                       "RESULT members pass=1 fail=0\nAll suites passed: members")
        self.assertEqual((ok, recorded), (True, ["27247517"]))
        self.assertIn("the game changed something RunPilot starts faster with: field RoR2.B.C: no field C on RoR2.B", text)
        self.assertNotIn("PASS", text)

    def test_a_missing_member_stops_the_lab(self):
        ok, text, recorded = self.members(side_effect=cli.procs.ProcError("FAIL method RoR2.A: no method A"))
        self.assertEqual((ok, recorded), (False, []))
        self.assertIn("FAIL method RoR2.A: no method A", text)


class StopTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("load", lambda env=None: None),):
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.handle = mock.Mock(run_id="20261209-101500-smoke")

    def stop_with(self, result=None, attach_error=None, orphaned=False, collected=None, report=None, argv=None):
        calls = {}

        def ended_report(paths, run_id=None):
            calls["report"] = run_id
            return report

        def attach(paths, run_id=None, lease=True):
            if attach_error:
                raise launcher.LaunchError(attach_error)
            return self.handle

        def collect(paths, run_id, terminated=False, failure=None):
            calls["collect"] = (run_id, failure)
            return collected

        out = io.StringIO()
        with mock.patch.object(launcher, "attach", attach), \
                mock.patch.object(launcher, "stop", lambda paths, handle, yes=False, say=None: result), \
                mock.patch.object(launcher, "orphaned_run", lambda paths, run_id: orphaned), \
                mock.patch.object(launcher, "live_run", lambda paths: None), \
                mock.patch.object(launcher, "ended_report", ended_report), \
                mock.patch.object(launcher, "collect", collect):
            code = cli.main(argv or ["stop", "20261209-101500-smoke"], out=out)
        return code, out.getvalue(), calls

    # M2 review (saves-files-2): a run that ended by itself was collected with nobody reading the output.
    def test_stop_on_a_run_that_ended_by_itself_prints_its_save_check(self):
        code, text, calls = self.stop_with(attach_error="run 20261209-101500-smoke's game isn't running",
                                           report=("run 20261209-101500-smoke ended: orphan. Your saves and "
                                                   "settings didn't change", True))
        self.assertEqual(code, 0)
        self.assertEqual(calls["report"], "20261209-101500-smoke")
        self.assertIn("ended: orphan. Your saves and settings didn't change", text)
        self.assertNotIn("isn't running", text)

    def test_stop_on_an_ended_run_whose_saves_changed_exits_1(self):
        code, text, _ = self.stop_with(attach_error="run 20261209-101500-smoke's game isn't running",
                                       report=("run 20261209-101500-smoke ended: gone. Your saves and settings "
                                               "changed:\n- Changed: x", False))
        self.assertEqual(code, 1)
        self.assertIn("- Changed: x", text)

    def status_of_a_live_run(self, held, attach_error=None):
        """rp status for a live run whose folder holds held.json (or not), in a temp lab."""
        import tempfile
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        run_id = "20261209-101500-smoke"
        run_dir = Path(tmp.name) / "runs" / run_id
        run_dir.mkdir(parents=True)
        if held is not None:
            (run_dir / "held.json").write_text(json.dumps(held), encoding="utf-8")
        self.handle.pid = 4242
        self.handle.client.health.return_value = {"frame": 9, "owner": "Autopilot", "ready": True}

        def attach(paths, run_id=None, lease=True):
            if attach_error:
                raise launcher.LaunchError(attach_error)
            return self.handle

        out = io.StringIO()
        with mock.patch.object(config, "load", lambda env=None: mock.Mock(lab_root=Path(tmp.name))), \
                mock.patch.object(cli.lab, "lock_info", lambda paths: {"runId": run_id, "alive": True}), \
                mock.patch.object(launcher, "live_run", lambda paths: run_id), \
                mock.patch.object(launcher, "ended_report", lambda paths, run_id=None: None), \
                mock.patch.object(launcher, "attach", attach):
            code = cli.main(["status"], out=out)
        return code, out.getvalue()

    def test_status_names_a_held_run_and_the_lease_owner(self):
        held = {"leaseId": "L" * 20, "owner": "cli", "steamChanged": ["remote/a"], "since": "2026-12-09T23:42:07-05:00"}
        code, text = self.status_of_a_live_run(held)
        self.assertEqual(code, 0)
        self.assertIn("run 20261209-101500-smoke is held for your decision since 11:42 PM (lease owner cli); "
                      "rp stop 20261209-101500-smoke --yes ends it", text)
        self.assertIn("input owner Autopilot", text)                # health's owner is who drives the input
        self.assertNotIn("lease owner Autopilot", text)
        self.assertNotIn("L" * 20, text)

    def test_status_names_a_held_run_whose_game_does_not_answer(self):
        code, text = self.status_of_a_live_run({"leaseId": None, "owner": None, "since": "x"},
                                               attach_error="run 20261209-101500-smoke's game isn't running")
        self.assertIn("is held for your decision; rp stop 20261209-101500-smoke --yes ends it", text)

    def test_status_of_a_run_that_is_not_held_says_nothing_about_a_hold(self):
        code, text = self.status_of_a_live_run(None)
        self.assertNotIn("held", text)
        self.assertIn("input owner Autopilot", text)

    def test_status_shows_the_newest_ended_runs_checks_when_nothing_is_live(self):     # saves-files-3
        out = io.StringIO()
        report = ("run 20261209-101500-smoke ended: gone (the guard didn't run). Your saves and settings didn't "
                  "change\nAfter Steam settled: Your saves and settings changed:\n- Changed: remote/a", False)
        with mock.patch.object(cli.lab, "lock_info", lambda paths: None), \
                mock.patch.object(launcher, "live_run", lambda paths: None), \
                mock.patch.object(launcher, "ended_report", lambda paths, run_id=None: report):
            code = cli.main(["status"], out=out)
        self.assertEqual(code, 0)
        self.assertIn("no run is live", out.getvalue())
        self.assertIn("After Steam settled: Your saves and settings changed:", out.getvalue())
        self.assertIn("- Changed: remote/a", out.getvalue())

    def test_launch_says_first_what_changed_after_the_last_run_settled(self):
        out = io.StringIO()
        handle = mock.Mock(run_id="20261209-111500-smoke", pid=77, boot=["ready in 41 s: 2 to the process"])
        with mock.patch.object(launcher, "settle_warning", lambda paths: "after run X ended and Steam settled: "
                               "Your saves and settings changed:\n- Changed: remote/a"), \
                mock.patch.object(launcher, "launch", lambda paths, profile, **kw: handle):
            code = cli.main(["launch", "smoke", "--reason", "test"], out=out)
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 0)
        self.assertIn("after run X ended and Steam settled", lines[0])
        self.assertTrue(any("checking the PC" in line for line in lines[1:]), lines)
        self.assertTrue(lines[-1].endswith("ready in 41 s: 2 to the process"), lines)

    def test_launch_ends_well_whatever_a_mod_logs(self):
        """The game is up by then, and the line after a long silence can be any mod's."""
        out = pipe()
        handle = mock.Mock(run_id="20261209-111500-smoke", pid=77,
                           boot=["the line after it: " + ANY_TEXT, "the PC was busy: 97%"])
        with mock.patch.object(launcher, "settle_warning", lambda paths: None), \
                mock.patch.object(launcher, "launch", lambda paths, profile, **kw: handle):
            self.assertEqual(cli.main(["launch", "smoke", "--reason", "test"], out=out), 0)
        gap, busy = piped(out)[-2:]
        self.assertTrue(gap.endswith(" the line after it: \\u52a0\\u8f7d caf\u00e9 \\ud83d\\ude00 \\u0081"), gap)
        self.assertTrue(busy.endswith(" the PC was busy: 97%"), busy)

    def launch_with(self, *argv):
        asked, err = [], io.StringIO()
        handle = mock.Mock(run_id="20261209-111500-smoke", pid=77, boot=[])
        with mock.patch.object(launcher, "settle_warning", lambda paths: None), \
                mock.patch.object(launcher, "launch", lambda paths, profile, **kw: asked.append(kw["scenario"]) or handle):
            code = cli.main(["launch", "smoke", "--reason", "test"] + list(argv), out=io.StringIO(), messages=err)
        return code, asked, err.getvalue()

    def test_launch_hands_on_the_start_it_is_asked_for(self):
        self.assertEqual(self.launch_with(), (0, [{"start": None}], ""))
        self.assertEqual(self.launch_with("--start", "game"), (0, [{"start": "game"}], ""))
        self.assertEqual(self.launch_with("--without", "assets, splash"), (0, [{"start": {"without": ["splash", "assets"]}}], ""))

    def test_launch_refuses_a_start_there_isnt(self):
        for argv, why in ((("--without", "nitro"), "late-steps"), (("--start", "fast"), "game"),
                          (("--start", "game", "--without", "splash"), "not allowed with")):
            code, asked, err = self.launch_with(*argv)
            self.assertEqual((code, asked), (2, []))
            self.assertIn(why, err)

    def test_stop_without_a_run_reports_the_newest_ended_run(self):
        code, text, calls = self.stop_with(attach_error="no run is live", argv=["stop"],
                                           report=("run 20261209-101500-smoke ended: quit-intercepted. ok", True))
        self.assertEqual(code, 0)
        self.assertIsNone(calls["report"])
        self.assertIn("ended: quit-intercepted", text)

    def test_held_by_a_failed_steam_check_says_so(self):
        code, text, _ = self.stop_with({"held": True, "paused": False, "steam_changed": [],
                                        "steam_error": "PermissionError: remotecache.vdf"})
        self.assertEqual(code, 3)
        self.assertIn("the Steam check failed", text)
        self.assertIn("PermissionError: remotecache.vdf", text)
        self.assertIn("rp stop 20261209-101500-smoke --yes", text)

    def test_an_unwatched_hold_warns_that_it_wont_last(self):          # M2 review: protocol-seams-2
        code, text, _ = self.stop_with({"held": True, "paused": True, "steam_changed": ["a"], "unwatched": True})
        self.assertEqual(code, 3)
        self.assertIn("its watcher is gone", text)
        code, text, _ = self.stop_with({"held": True, "paused": True, "steam_changed": ["a"], "unwatched": False})
        self.assertNotIn("its watcher is gone", text)

    def test_stop_collects_a_run_whose_watcher_and_game_are_gone(self):     # review #17
        clean = {"exit": "gone", "failure": "the watcher and the game were gone",
                 "diff": {"changed": [], "added": [], "removed": [], "registry": {"ok": True}}}
        with mock.patch.object(launcher, "unchanged", lambda diff: True), \
                mock.patch.object(launcher, "failure_text", lambda reason, stop, run_id: reason + ". collected"):
            code, text, calls = self.stop_with(attach_error="run 20261209-101500-smoke's game isn't running",
                                               orphaned=True, collected=clean)
        self.assertEqual(calls["collect"], ("20261209-101500-smoke", "the watcher and the game were gone"))
        self.assertEqual(code, 0)
        self.assertIn("collected", text)

    def test_stop_collecting_an_orphaned_run_says_why_the_game_ended(self):
        # The guard's early exit record is found by this collect: the reason belongs in what stop prints.
        collected = {"exit": {"reason": "guard:the session file is missing", "code": 1, "early": True},
                     "failure": "the watcher and the game were gone", "diff": None}
        with mock.patch.object(launcher, "unchanged", lambda diff: True):
            code, text, _ = self.stop_with(attach_error="run 20261209-101500-smoke's game isn't running",
                                           orphaned=True, collected=collected)
        self.assertIn("the game ended: guard:the session file is missing", text)
        self.assertEqual(code, 0)

    def test_stop_still_fails_when_the_run_is_not_orphaned(self):
        code, text, calls = self.stop_with(attach_error="run 20261209-101500-smoke's game hasn't said hello")
        self.assertEqual(code, 1)
        self.assertNotIn("collect", calls)
        self.assertIn("hasn't said hello", text)


class TestRunnerTests(unittest.TestCase):
    def test_a_python_that_cannot_start_fails_the_run_with_a_clear_line(self):
        env = dict(os.environ, RUNPILOT_PYTHON=r"C:\nowhere\python.exe")
        result = subprocess.run(["powershell", "-NoProfile", "-File", str(REPO / "tools" / "run_tests.ps1"),
                                 "-Only", "bridge"], env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("Python couldn't start", result.stdout)
        self.assertIn("FAILED: bridge", result.stdout)
        self.assertNotIn("All suites passed", result.stdout)


class ScenarioExitTests(test_scenario.ScenarioTestCase):
    """rp scenario run exits 0 only when every variant it was asked to run was checked and passed."""

    UNCHECKED = test_scenario.ONE_PHASE.replace("  all:\n    - saves_unchanged: {}\n", "")

    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_a_variant_that_ran_with_no_checks_is_not_a_pass(self):
        self.assertNotIn("saves_unchanged", self.UNCHECKED)
        code, text = self.run_cli("scenario", "run", str(self.write(self.UNCHECKED)), "--variant", "mod-off")
        self.assertIn("mod-off: SKIP (0 of 0 rows pass)", text)
        self.assertIn("nothing was checked for mod-off, so this set is not a pass", text)
        self.assertEqual(code, 1, text)

    def test_a_variant_left_out_on_purpose_does_not_fail_the_set(self):
        code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("mod-on: SKIP", text)
        self.assertNotIn("nothing was checked", text)
        self.assertEqual(code, 0, text)


class EntryTests(unittest.TestCase):
    def test_rp_runs_from_another_folder(self):
        with tempfile.TemporaryDirectory() as other:
            result = subprocess.run([sys.executable, "-B", "-I", str(REPO / "bridge" / "rp.py"), "--help"], cwd=other,
                                    capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        for word in ("launch", "stop", "status", "doctor", "call", "selftest", "registry"):
            self.assertIn(word, result.stdout)


if __name__ == "__main__":
    unittest.main()
