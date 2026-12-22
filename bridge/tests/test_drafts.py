"""Drafts (plan Task 26): what a TESTING.md round and an issue comment say, and what they never say."""

import unittest

from runpilot import drafts, redact
from tests import test_redact, test_report


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home, self.env, self.P = test_redact.make(self)
        self.RS = test_report.make_rs(self.P, self.home)
        self.ctx = redact.Context.load(self.P, self.env)

    def test_drafts_say_bot_round_and_no_label_claim(self):
        d = drafts.testing_round(self.RS)
        self.assertIn("RunPilot bot round (isolated profile)", d)
        self.assertNotIn("tested-in-game", d)
        self.assertNotIn("Generated with", d)
        c = drafts.issue_comment(self.RS, 3)
        self.assertIn("RunPilot bot round (isolated profile)", c)
        self.assertIn("Isolated: minimal lab profile", c)
        self.assertNotIn("Generated with", c)
        self.assertNotIn('"', c)
        self.assertLess(len(c), 900)

    def test_drafts_refer_to_issue_survivor_and_skill(self):
        for d in (drafts.testing_round(self.RS), drafts.issue_comment(self.RS, 3)):
            for want in ("#3", "TreebotBody", "TreebotBodyFireFlower2"):
                self.assertIn(want, d)
            self.assertNotIn("scepter", d.casefold())

    def test_comment_does_not_contradict_the_data(self):
        ok = {"mod-off": "PASS", "mod-on": "PASS"}
        c = drafts.issue_comment(dict(self.RS, comparable=False, diffs=["seed 1 vs 2"], verdicts=ok), 3)
        self.assertNotIn("at least one check failed", c)
        self.assertIn("can't be compared", c)
        rows = {"mod-off": [{"name": "a", "kind": "log", "status": "PASS", "expect": "", "evidence": ["x"], "data": {}}],
                "mod-on": [{"name": "a", "kind": "log", "status": "PASS", "expect": "", "evidence": ["x"], "data": {}},
                           {"name": "f", "kind": "screen", "status": "LOOK", "expect": "", "evidence": ["f.jpg"], "data": {}}]}
        c = drafts.issue_comment(dict(self.RS, comparable=True, verdicts=ok, rows=rows), 3)
        self.assertNotIn("every check passed", c)
        self.assertIn("1 frame still needs a look", c)
        c = drafts.issue_comment(dict(self.RS, comparable=None, verdicts={"mod-off": "SKIP", "mod-on": "PASS"}), 3)
        self.assertIn("mod-off didn't run", c)
        self.assertNotIn("didn't reach the condition", c)

    def partial(self, **phases):
        """The set as --phase grab leaves it; phases are the states of the phases played."""
        row = {"name": "every phase was played", "status": "INCONCLUSIVE", "expect": "", "evidence": ["x"], "data": {}}
        variants = [dict(v, phases=dict({"throw": {"status": "not_run", "why": "left out"}},
                                        **{p: {"status": s, "why": None} for p, s in phases.items()}))
                    for v in self.RS["variants"]]
        more = [dict(row, name="INCONCLUSIVE %s: it landed too far" % p) for p, s in phases.items() if s == "inconclusive"]
        rows = {v["variant"]: [row] + more + [{"name": "e", "kind": "event", "status": "PASS", "expect": "", "evidence": [],
                                     "data": {}}] for v in variants}
        return dict(self.RS, phases=["grab"], variants=variants, rows=rows, comparable=True,
                    verdicts={v["variant"]: "INCONCLUSIVE" for v in variants})

    def test_a_set_of_some_phases_says_so(self):
        rs = self.partial(grab="ok")
        for d in (drafts.testing_round(rs), drafts.issue_comment(rs, 3)):
            self.assertIn("only grab was played and throw was left out", d)
        self.assertNotIn("didn't reach the condition", drafts.issue_comment(rs, 3))
        c = drafts.issue_comment(self.partial(grab="inconclusive"), 3)
        self.assertIn("didn't reach the condition", c, "that is true as well then")
        self.assertIn("only grab was played", c)
        self.assertNotIn("left out", drafts.testing_round(self.RS) + drafts.issue_comment(self.RS, 3))

    def test_a_mod_that_the_lab_left_without_another_is_the_reason(self):
        """In the draft's own words: the check's text names the mods."""
        rs = test_report.passing(self.RS)
        start = {"name": "the mods started without errors", "kind": "startup_threw", "status": "INCONCLUSIVE",
                 "expect": "", "evidence": ["Some Mod 1.0.0 needs Owner-Saver, which the lab keeps off"],
                 "data": {"untested": 1}}
        rs["rows"]["mod-on"].append(start)
        rs["verdicts"]["mod-on"] = "INCONCLUSIVE"
        c = drafts.issue_comment(rs, 3)
        self.assertIn("a mod needs one that the lab keeps off, so it is inconclusive", c)
        self.assertNotIn("didn't reach the condition", c)
        self.assertNotIn("Owner-Saver", c)
        rs["rows"]["mod-on"].append(dict(start, name="INCONCLUSIVE throw: it landed too far", kind=None, data={}))
        self.assertIn("didn't reach the condition", drafts.issue_comment(rs, 3), "that is true as well then")

    def test_a_result_nobody_can_read_is_not_explained_away(self):
        rs = test_report.passing(self.RS)
        rs["rows"]["mod-on"][0]["status"] = "DIM"
        c = drafts.issue_comment(rs, 3)
        self.assertIn("can't be read as a pass", c)
        self.assertNotIn("didn't reach the condition", c)
        rs["verdicts"]["mod-on"] = rs["rows"]["mod-on"][0]["status"] = "INCONCLUSIVE"
        self.assertIn("didn't reach the condition", drafts.issue_comment(rs, 3), "that one can be read")

    def test_a_pass_that_never_looked_at_the_mod_says_so(self):
        said = "no behaviour check: this shows the mod loads, not that it works"
        rs = test_report.passing(self.RS)
        for text in (drafts.testing_round(rs), drafts.issue_comment(rs, 3)):
            self.assertNotIn(said, text)
        for rows in rs["rows"].values():
            rows[:] = [dict(rows[0], kind="saves_unchanged")]
        for text in (drafts.testing_round(rs), drafts.issue_comment(rs, 3)):
            self.assertIn(said, text)
        rs["verdicts"]["mod-on"] = rs["rows"]["mod-on"][0]["status"] = "FAIL"
        for text in (drafts.testing_round(rs), drafts.issue_comment(rs, 3)):
            self.assertNotIn(said, text, "it doesn't even show that")

    def test_round_layout(self):
        d = drafts.testing_round(self.RS).splitlines()
        self.assertEqual(d[0], "## 2026-12-09: RunPilot bot round (isolated profile) for v2.1.0")
        text = "\n".join(d)
        for want in ("Game 1.5.1 (build 26929763)", "minimal lab profile", "md5 `4574d223c03d97f1751321bdc1763d5e`",
                     "Evidence level: Isolated: minimal lab profile", "re-checks #1",
                     "| Check | mod-off | mod-on |", "| log | FAIL | PASS |", "| state | FAIL | FAIL |",
                     "- **Seen** (bot round)", "- **Narrowed** (bot round)", "- **Isolated** (bot round)",
                     "- **Not proven**"):
            self.assertIn(want, text)

    def test_what_broke_the_start_comes_first(self):
        for kind, want in (("startup_threw", "a mod had an error while the game started"),
                           ("mod_applied", "a side-loaded mod said that it wasn't applied in full")):
            with self.subTest(kind):
                rs = test_report.make_rs(self.P, self.home)
                row = {"name": "x", "kind": kind, "expect": "", "data": {}}
                rs["rows"]["mod-off"].append(dict(row, status="PASS", evidence=[]))
                rs["rows"]["mod-on"].insert(0, dict(row, status="FAIL", evidence=["com.Some.Mod threw"]))
                text = drafts.testing_round(rs)
                table = [line for line in text.splitlines() if line.startswith("|")]
                self.assertEqual(table[2], "| %s | PASS | FAIL |" % kind)
                self.assertIn("- **Seen** (bot round): %s (mod-on)" % want, text)
                self.assertIn("Result: %s (mod-on)" % want, drafts.issue_comment(rs, 3))
                self.assertNotIn("com.Some", text + drafts.issue_comment(rs, 3))

    def test_round_names_no_check_text_guid_or_profile(self):
        d = drafts.testing_round(self.RS)
        for bad in ("com.Some", "group-a", "rooted", "Unity Log", "demo", "pluginsHash", "abc123", ".dll"):
            self.assertNotIn(bad, d, bad)

    def test_version_falls_back_to_the_build_md5(self):
        for v in self.RS["variants"]:
            v["toggled_plugins"] = []
        self.assertIn("for build 4574d223", drafts.testing_round(self.RS).splitlines()[0])
        self.RS["sideload_md5"] = []
        self.assertIn("for this build", drafts.testing_round(self.RS).splitlines()[0])

    def test_settings_that_are_not_the_defaults_are_named(self):
        def drafted(*found):
            self.RS["variants"][1]["settings"] = [
                dict(file="com.Some.AncientScepter.cfg", key=k, default=d, saved=s) for k, d, s in found]
            return drafts.testing_round(self.RS, self.ctx), drafts.issue_comment(self.RS, 3, self.ctx)
        for d in drafted(("[Horn] Mode", "Hold", "Free"), ("[Horn] Folder", "", str(self.home))):
            self.assertIn(". 2 settings differ from this build's defaults: [Horn] Mode = Free (default Hold), "
                          "[Horn] Folder = %USERPROFILE% (default empty).", d)
            self.assertNotIn("com.Some", d, "the file has the plugin's GUID for a name")
        text, comment = drafted(*[("[Horn] Key%d" % i, "0", 'say "%s"' % ("x" * 99)) for i in range(30)])
        self.assertRegex(text, r"30 settings differ from this build's defaults: .*, and \d+ more\.")
        self.assertRegex(comment, r"30 settings differ from this build's defaults: .*, and \d+ more\.")
        self.assertLess(len(comment), 900)
        self.assertNotIn('"', comment)
        for d in drafted():
            self.assertNotIn("this build's default", d)

    def test_variants_with_other_settings_differ_in_more_than_the_toggle(self):
        def drafted(*per_variant):
            for v, saved in zip(self.RS["variants"], per_variant):
                v.update(build={"sideloads": [{"to": "plugins/P/P.dll", "on": True}]}, settings_unread=[],
                         settings=[dict(key="[Horn] Mode", default="Hold", saved=s) for s in saved])
            return drafts.testing_round(self.RS, self.ctx), drafts.issue_comment(self.RS, 3, self.ctx)
        for d in drafted(["Free"], []):
            self.assertIn(" mod-off: 1 setting differs from this build's default: [Horn] Mode = Free (default Hold); "
                          "mod-on: no setting differs.", d)
            self.assertIn("differ only in the toggle and in the settings named above", d)
        for per_variant in ((["Free"], ["Free"]), ([], [])):
            for d in drafted(*per_variant):
                self.assertRegex(d, r"differ only in the toggle\.")

    def test_not_comparable_and_held_are_said(self):
        self.RS["comparable"] = False
        self.assertIn("not comparable", drafts.testing_round(self.RS))
        held = test_report.make_rs(self.P, self.home, held=True)
        self.assertIn("held before", drafts.testing_round(held))
        self.assertIn("held before it finished", drafts.issue_comment(held, 3))

    def test_a_shared_game_is_said(self):
        for text in (drafts.testing_round(self.RS), drafts.issue_comment(self.RS, 3)):
            self.assertNotIn("its game", text)
        self.RS["variants"][1]["game"] = {"nth": 3}
        for text in (drafts.testing_round(self.RS), drafts.issue_comment(self.RS, 3)):
            self.assertIn("Run 3 in its game: mod-on.", text)

    def test_drafts_go_through_redaction(self):
        self.RS["variants"][0]["manifest"]["survivor"] = "Fake Player"
        self.assertIn("Fake Player", drafts.testing_round(self.RS))
        self.assertNotIn("Fake Player", drafts.testing_round(self.RS, self.ctx))
        self.assertIn("<profile name>", drafts.issue_comment(self.RS, 3, self.ctx))


if __name__ == "__main__":
    unittest.main()
