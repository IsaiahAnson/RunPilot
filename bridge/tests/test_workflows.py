"""Check the workflow inventory and the source of the review command (#125)."""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


class WorkflowTests(unittest.TestCase):
    def test_review_failure_shows_only_a_fixed_category(self):
        import json
        import os
        import subprocess
        import sys
        import tempfile

        steps = yaml.safe_load((ROOT / ".github/workflows/claude-review.yml").read_text(encoding="utf-8"))["jobs"]["review"]["steps"]
        diagnostic = next((s for s in steps if s.get("id") == "review_failure"), None)
        self.assertIsNotNone(diagnostic)
        self.assertEqual(diagnostic["if"], "failure() && steps.claude.outcome == 'failure'")
        model = next(s for s in steps if s.get("id") == "claude")
        self.assertNotIn("continue-on-error", model)
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "claude-execution-output.json"
            warning = "Claude review failure category"
            result = {"type": "result", "is_error": True, "result": "private data - credit balance is too low"}
            for data, expected in (
                    (None, "unknown"),
                    ("unreadable private data", "unknown"),
                    (json.dumps([result]), "billing"),
                    (json.dumps([dict(result, result="API Error: 429 private data")]), "rate limit"),
                    (json.dumps(dict(result, result="invalid x-api-key private data")), "authentication"),
                    (json.dumps([dict(result, result="overloaded_error private data")]), "service unavailable"),
                    (json.dumps([dict(result, type="user")]), "unknown"),
                    (json.dumps([dict(result, is_error=False)]), "unknown"),
                    (json.dumps([dict(result, result="private data")]), "unknown")):
                if data is not None:
                    log.write_text(data, encoding="utf-8")
                env = {k: v for k, v in os.environ.items() if k.upper() == "SYSTEMROOT"}
                run = subprocess.run([sys.executable, "-B", "-I", "-"], text=True, input=diagnostic["run"],
                                     cwd=tmp, env=dict(env, RUNNER_TEMP=tmp), capture_output=True, timeout=10)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(run.stderr, "")
                self.assertEqual(run.stdout.strip(), f"{warning} = {expected}")

    def test_review_uses_local_name_for_local_source(self):
        import json
        file = ROOT / ".github/workflows/claude-review.yml"
        steps = yaml.safe_load(file.read_text(encoding="utf-8"))["jobs"]["review"]["steps"]
        script = next(s["run"] for s in steps if s.get("id") == "marketplace")
        plugin = next(s["with"]["plugins"] for s in steps if "plugins" in s.get("with", {}))
        self.assertEqual(plugin, "code-review@runpilot-review")
        docs = script.split("<<'MANIFEST'\n")[1].split("\nMANIFEST")[0]
        local = json.loads(docs)
        self.assertEqual(local["name"], plugin.split("@")[1])
        self.assertEqual(local["plugins"], [{"name": "code-review", "source": "./plugins/code-review"}])
        self.assertIn('cp -R "$path/plugins/code-review" "$local/plugins/"', script)
        self.assertIn('echo "path=$local" >> "$GITHUB_OUTPUT"', script)

    def test_inventory_covers_every_workflow(self):
        guide = (ROOT / "docs/TESTING.md").read_text(encoding="utf-8")
        listed = re.findall(r"\(\.\./\.github/workflows/([^/)]+\.ya?ml)\)", guide)
        files = [p.name for p in (ROOT / ".github/workflows").glob("*.y*ml")]
        self.assertCountEqual(listed, files)

    def test_review_installs_from_pinned_checkout(self):
        file = ROOT / ".github/workflows/claude-review.yml"
        review = yaml.safe_load(file.read_text(encoding="utf-8"))["jobs"]["review"]
        steps = review["steps"]
        consumer = next(i for i, step in enumerate(steps) if "plugins" in step.get("with", {}))
        source = steps[consumer]["with"]["plugin_marketplaces"]
        self.assertEqual(source, "${{ steps.marketplace.outputs.path }}")
        setup = next(s for s in steps[:consumer] if s.get("id") == "marketplace")
        self.assertRegex(setup["env"]["REVISION"], r"^[0-9a-f]{40}$")
        self.assertIn('checkout --quiet --detach "$REVISION"', setup["run"])
        self.assertEqual(review["permissions"]["contents"], "read")
