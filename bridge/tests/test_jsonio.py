import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from runpilot import jsonio
from tests import fake_host

BRIDGE = Path(__file__).resolve().parents[1]
E_ACUTE = chr(0xE9)
LINE_SEP, PARA_SEP = chr(0x2028), chr(0x2029)


class JsonIoTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def names(self):
        return sorted(p.name for p in self.dir.iterdir())

    def test_write_atomic_replaces(self):
        p = self.dir / "state.json"
        jsonio.write_atomic(p, {"a": 1})
        jsonio.write_atomic(str(p), {"a": 2, "s": "caf" + E_ACUTE})
        self.assertEqual(jsonio.read(p), {"a": 2, "s": "caf" + E_ACUTE})
        self.assertIn(("caf" + E_ACUTE).encode("utf-8"), p.read_bytes())
        self.assertEqual(self.names(), ["state.json"])

    def test_write_atomic_keeps_old_file_on_bad_object(self):
        p = self.dir / "state.json"
        jsonio.write_atomic(p, {"a": 1})
        with self.assertRaises(TypeError):
            jsonio.write_atomic(p, {"b": object()})
        with self.assertRaises(ValueError):
            jsonio.write_atomic(p, {"b": float("nan")})   # the plugin's parser refuses NaN
        self.assertEqual(jsonio.read(p), {"a": 1})
        self.assertEqual(self.names(), ["state.json"])

    def test_write_atomic_waits_for_a_reader(self):
        # a reader's open handle blocks the replace on Windows until it closes
        p = self.dir / "run.json"
        jsonio.write_atomic(p, {"a": 1})
        f = open(p, "rb")
        self.addCleanup(f.close)
        fake_host.fake_time(self, jsonio).after(0.15, f.close)
        jsonio.write_atomic(p, {"a": 2})
        self.assertEqual(jsonio.read(p), {"a": 2})
        self.assertEqual(self.names(), ["run.json"])

    def test_write_atomic_gives_up_on_a_held_file(self):
        p = self.dir / "run.json"
        jsonio.write_atomic(p, {"a": 1})
        clock = fake_host.fake_time(self, jsonio)
        started = clock.monotonic()
        with open(p, "rb"):
            with self.assertRaises(PermissionError):
                jsonio.write_atomic(p, {"a": 2})
        self.assertAlmostEqual(clock.monotonic() - started, jsonio.REPLACE_WAIT_S, delta=0.1)
        self.assertEqual(jsonio.read(p), {"a": 1})
        self.assertEqual(self.names(), ["run.json"])

    def test_read_missing_gives_default(self):
        self.assertIsNone(jsonio.read(self.dir / "nope.json"))
        self.assertEqual(jsonio.read(self.dir / "nope.json", default={"x": 1}), {"x": 1})

    def test_read_takes_a_bom_and_refuses_junk(self):
        p = self.dir / "bom.json"
        p.write_bytes(b'\xef\xbb\xbf{"a": 1}')
        self.assertEqual(jsonio.read(p), {"a": 1})
        p.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            jsonio.read(p, default={})

    def test_append_jsonl(self):
        p = self.dir / "events.jsonl"
        records = [{"n": 1, "s": "a\nb"}, {"n": 2, "s": "caf" + E_ACUTE}, {"n": 3, "s": "a" + LINE_SEP + "b" + PARA_SEP + "c\x85d"}]
        for r in records:
            jsonio.append_jsonl(p, r)
        raw = p.read_bytes()
        self.assertEqual(raw.count(b"\n"), 3)
        self.assertNotIn(b"\r", raw)
        # str.splitlines also splits at U+2028, U+2029 and U+0085, so those stay escaped
        self.assertEqual([json.loads(x) for x in raw.decode("utf-8").splitlines()], records)
        with self.assertRaises(ValueError):
            jsonio.append_jsonl(p, {"n": float("inf")})
        self.assertEqual(p.read_bytes(), raw)

    def test_lines_of_several_processes_stay_whole(self):
        """rp call, the MCP server and a scenario write to the same calls.jsonl, and nothing keeps them apart."""
        p, go, n = self.dir / "calls.jsonl", self.dir / "go", 1500
        code = ("import os, sys\nsys.path.insert(0, sys.argv[1])\nfrom runpilot import jsonio\n"
                "path, go, who, n = sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5])\n"
                "open(go + who, 'x').close()\nwhile not os.path.exists(go): pass\n"
                "for i in range(n): jsonio.append_jsonl(path, {'who': who, 'n': i, 'pad': 'x' * (i * 7 % 90)})")
        writers = [subprocess.Popen([sys.executable, "-B", "-I", "-c", code, str(BRIDGE), str(p), str(go), who, str(n)])
                   for who in ("a", "b", "c")]
        try:
            deadline = time.monotonic() + 60
            while not all((self.dir / ("go" + who)).exists() for who in "abc"):
                self.assertLess(time.monotonic(), deadline, "a writer never started")
                time.sleep(0.01)
            go.write_bytes(b"")
            self.assertEqual([w.wait(120) for w in writers], [0, 0, 0])
        finally:
            for w in writers:
                w.kill()
                w.wait()
        seen, broken = {"a": [], "b": [], "c": []}, 0
        for line in p.read_bytes().split(b"\n")[:-1]:
            try:
                record = json.loads(line)
                seen[record["who"]].append(record["n"])
            except ValueError:
                broken += 1
        self.assertEqual((broken, {who: len(got) for who, got in seen.items()}), (0, {"a": n, "b": n, "c": n}))
        self.assertTrue(all(got == list(range(n)) for got in seen.values()), "a writer's own lines are out of order")

    def test_append_says_why_it_cannot(self):
        with self.assertRaises(FileNotFoundError):
            jsonio.append_jsonl(self.dir / "gone" / "x.jsonl", {})
        (self.dir / "folder.jsonl").mkdir()
        with self.assertRaises(OSError):
            jsonio.append_jsonl(self.dir / "folder.jsonl", {})


if __name__ == "__main__":
    unittest.main()
