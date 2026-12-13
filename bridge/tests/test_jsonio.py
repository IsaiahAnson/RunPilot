import json
import tempfile
import unittest
from pathlib import Path

from runpilot import jsonio
from tests import fake_host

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


if __name__ == "__main__":
    unittest.main()
