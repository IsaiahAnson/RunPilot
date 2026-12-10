"""Ring export (plan Task 26): slugs, the sidecar, and never overwriting a different page."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from runpilot import ring
from tests import fixtures

NOW = datetime.fromisoformat("2026-12-09T23:42:00-05:00")


class RingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rp-ring-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.P = fixtures.make_world(self.tmp)
        self.page = self.tmp / "report.html"
        self.page.write_bytes(b"<!DOCTYPE html><title>one</title>")

    def export(self, **kw):
        return ring.export(self.P, self.page, "Demo round", "what it found", ring.DEFAULT_SVG, "Demo Flower", now=NOW, **kw)

    def test_ring_sidecar_shape_and_slugs(self):
        stamped = self.export()
        self.assertEqual(stamped, self.P.artifacts_dir / "runpilot-demo-flower-20261209-2342.html")
        self.assertEqual(stamped.read_bytes(), self.page.read_bytes())
        side = json.loads(stamped.with_suffix(".json").read_text(encoding="utf-8"))
        self.assertEqual(side, {"title": "Demo round", "icon": "report", "kind": "report",
                                "created": "2026-12-09T23:42:00-05:00", "note": "what it found", "svg": ring.DEFAULT_SVG})
        kept = self.export(keep=True)
        self.assertEqual(kept.name, "runpilot-demo-flower.html")

    def test_never_overwrites_a_different_page(self):
        first = self.export(keep=True)
        self.assertEqual(self.export(keep=True), first, "the same page again reuses its name")
        self.page.write_bytes(b"<!DOCTYPE html><title>two</title>")
        second = self.export(keep=True)
        self.assertEqual(second.name, "runpilot-demo-flower-2.html")
        self.assertIn(b"one", first.read_bytes())
        self.page.write_bytes(b"<!DOCTYPE html><title>three</title>")
        self.assertEqual(self.export(keep=True).name, "runpilot-demo-flower-3.html")
        self.assertEqual(len(list(self.P.artifacts_dir.glob("*.json"))), 3)

    def test_icon_is_plain_shapes(self):
        self.assertLessEqual(ring.DEFAULT_SVG.count("<"), 4)
        for bad in ('<rect fill="red" x="1"/>', '<path stroke="#000" d="M1 1"/>', "<path d='M1 1'/>" * 5, "",
                    '<script>x</script><rect x="1"/>', '<rect style="x" x="1"/>'):
            with self.assertRaises(ValueError, msg=bad):
                ring.export(self.P, self.page, "t", "n", bad, "demo", now=NOW)
        self.assertEqual(list(self.P.artifacts_dir.glob("*")) if self.P.artifacts_dir.exists() else [], [])


if __name__ == "__main__":
    unittest.main()
