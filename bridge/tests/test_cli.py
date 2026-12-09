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

from runpilot import cli, config, launcher
from tests.fake_host import HostTestCase, world_env

REPO = Path(__file__).resolve().parents[2]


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

    def test_call_refuses_bad_json(self):
        out = io.StringIO()
        self.assertEqual(cli.main(["call", "time.scale", "{value: 0}"], out=out), 2)
        self.assertEqual(self.calls, [])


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
