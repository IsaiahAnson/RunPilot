"""What the Update Gate tells the owner: the lines on the console and the page, from results made by hand, and the
commands that show them, with the fake game of test_gate_run."""

import json
import os
import re
import unittest
from pathlib import Path

from runpilot import gate_report, jsonio, redact
from tests import test_gate_run, test_redact

A, B, C, D = "Owner-ModA", "Owner-ModB", "Owner-ModC", "Owner-ModD"
TEXT = "NullReferenceException: the hook has no owner"
SAID = """\
hold: 1 of 3 updates breaks something. 1 update not tested
  hold        Owner-ModA 1.2.0 → 1.3.0   new at start, 2 of 2 runs: NullReferenceException: the hook has no owner
  clear       Owner-ModB 2.0.1 → 2.0.2   no new errors in 2 starts and 6 minutes of play
  not tested  Owner-ModC 1.0.0 → 1.1.0   the lab keeps it off: it may write outside the profile
before: 2 runs from Dec 10, on file · after: 2 runs · search: 4 runs
1 error was seen in one run only · 3 known harmless errors ignored"""


def rec(text=TEXT, **over):
    return dict({"n": 3, "level": "error", "source": "ModA", "plugin": "com.Owner.ModA", "text": text, "runs": 2,
                 "of": 2, "least": 1, "where": "boot"}, **over)


def compared(**over):
    return dict({"new": {}, "louder": {}, "lost": [], "no_start": False, "once": {}, "gone": {}, "ignored": []}, **over)


def runs(day, n=2, **over):
    return [dict({"run": "202612%02d-10150%d-gate" % (day, i), "set": "s", "at": "2026-12-%02dT21:4%d:00-05:00" % (day, i),
                  "reached": "played", "why": None, "dropped": 0, "runpilot": "r", "build": "1", "on_file": False},
                 **over) for i in range(n)]


def searched(packages, breaks, day=17):
    return dict(runs(day, 1)[0], packages=packages, breaks=breaks)


def result(**over):
    """One update of three breaks the pack, one was played without it, and the lab can't have the third."""
    return dict({
        "id": "20261217-214000", "at": "2026-12-17T21:40:00-05:00", "source": "Default", "updates_from": "Updates",
        "play": 180, "changes": {"updates": {A: ["1.2.0", "1.3.0"], B: ["2.0.1", "2.0.2"], C: ["1.0.0", "1.1.0"]},
                                 "added": {}, "untakeable": {}, "notes": []},
        "before": runs(10, on_file=True), "after": runs(17), "before_from": "2026-12-10T21:40:00-05:00",
        "search": [searched([A], ["5ce97e12"]), *(searched([B], []) for _ in range(3))],
        "comparison": compared(new={"5ce97e12": rec()}, once={"0a": rec("seen once", runs=1)}, ignored=["1", "2", "3"]),
        "later": [], "word": "hold", "why": "1 new error",
        "untested": {C: "the lab keeps it off: it may write outside the profile"},
        "held": [[A]], "left": [B], "exact": True, "wide": False, "left_clear": True,
        "left_why": "no new errors in 2 starts and 6 minutes of play", "stopped": None, "launches": 6, "notes": []}, **over)


def clear(**over):
    return result(**dict({"word": "clear", "why": "no new errors in 2 starts and 6 minutes of play", "held": [], "left": [],
                          "left_clear": False, "left_why": None, "comparison": compared(), "search": [],
                          "launches": 2}, **over))


class ReportTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home, self.env, self.P = test_redact.make(self)

    def said(self, r):
        return "\n".join(gate_report.lines(r))

    def page(self, r):
        target = gate_report.write(self.P, r, redact.Context.load(self.P, self.env))
        # assert_writable hands back the real path, which spells out a short temp name such as RUNNER~1
        self.assertEqual(target, Path(os.path.realpath(self.P.lab_root / "gate" / r["id"] / "index.html")))
        return target.read_text("utf-8")

    def line(self, r, name):
        """The console's line for a package, with its spaces run together."""
        return next(" ".join(line.split()) for line in gate_report.lines(r) if " %s " % name in line)


class WordTests(ReportTestCase):
    def test_gate_search_headline_reports_incomplete_coverage(self):
        for r in (clear(), result()):
            self.assertIn("1 update not tested", gate_report.headline(r)[1])
        self.assertNotIn("not tested", gate_report.headline(clear(untested={}))[1])
        self.assertIn("2 updates not tested", gate_report.headline(result(left_clear=False))[1])

    def test_the_three_words_each_have_their_line(self):
        self.assertEqual(self.said(result()), SAID)
        page = self.page(result())
        for words in ("1 of 3 updates breaks something", "1.2.0 → 1.3.0", "the lab keeps it off", "5ce97e12",
                      "no new errors in 2 starts and 6 minutes of play"):
            self.assertIn(words, page)

    def test_clear_never_says_safe(self):
        for r in (clear(), result(), result(word="not tested", why="the game was updated meanwhile", held=[], left=[])):
            with self.subTest(r["word"]):
                self.assertTrue(self.said(r).startswith(r["word"]))
                self.assertNotIn("safe", (self.said(r) + self.page(r)).casefold())

    def test_clear_updates_say_what_was_seen(self):
        self.assertEqual(self.line(clear(), B),
                         "clear Owner-ModB 2.0.1 → 2.0.2 no new errors in 2 starts and 6 minutes of play")
        self.assertTrue(self.line(clear(), C).startswith("not tested"), "also when the rest is clear")

    def test_a_search_that_ran_out_says_so(self):
        changes = dict(result()["changes"], updates={n: ["1.0.0", "1.1.0"] for n in (A, B, C, D)})
        r = result(changes=changes, held=[[A, B, C, D]], left=[], exact=False, wide=True, left_clear=False, untested={})
        for out in (self.said(r), self.page(r)):
            self.assertIn("not narrowed further: one of these 4", out)
            self.assertIn(TEXT, out, "what broke is said all the same")
        self.assertIn("at least 1 of 4 updates breaks something", self.said(r))

    def test_only_the_last_one_on_hold_is_not_narrowed_further(self):
        changes = dict(result()["changes"], updates={n: ["1.0.0", "1.1.0"] for n in (A, B, C, D)})
        r = result(changes=changes, held=[[A], [B, C, D]], left=[], exact=False, wide=True, left_clear=False, untested={})
        self.assertIn("at least 2 of 4 updates break something", self.said(r))
        self.assertNotIn("not narrowed", self.line(r, A))
        self.assertIn("one of these 3", self.line(r, D))

    def test_the_break_next_to_an_update_is_its_own(self):
        """C broke something else while A was in, and couldn't be tested without it."""
        broke = compared(new={"0c": rec("from C"), "5ce97e12": rec("from A")})
        r = result(comparison=broke, search=[searched([A, C], ["0c", "5ce97e12"]), searched([A], ["5ce97e12"])])
        self.assertIn("from A", self.line(r, A))
        self.assertNotIn("from C", self.line(r, A))

    def test_a_group_on_hold_has_its_own_break_also_when_one_of_it_was_not_tested(self):
        broke = compared(new={"0b": rec("from B"), "5ce97e12": rec("from A")})
        r = result(comparison=broke, held=[[A, C], [B]], left=[], left_clear=False,
                   search=[searched([A, C], ["5ce97e12"]), searched([B, C], ["0b"])])
        self.assertIn("from A", self.line(r, A))
        self.assertIn("from B", self.line(r, B))

    def test_updates_that_cannot_be_played_apart_are_one_at_least(self):
        changes = dict(result()["changes"], updates={n: ["1.0.0", "1.1.0"] for n in (A, B, C, D)})
        r = result(changes=changes, held=[[A, B], [C]], tied=[[A, B]], left=[D], untested={})
        self.assertIn("at least 2 of 4 updates break something", self.said(r))
        for name, said in ((A, True), (B, True), (C, False)):
            self.assertEqual("not narrowed further: one of these 2" in self.line(r, name), said)

    def test_a_break_that_only_all_the_updates_showed_is_told(self):
        r = result(comparison=compared(new={"5ce97e12": rec(), "0f": rec("from nobody")}))
        self.assertIn("1 more error came with all the updates, and no smaller set showed it", self.said(r))
        self.assertNotIn("no smaller set", self.said(dict(r, search=[])))

    def test_an_error_that_decided_is_not_one_seen_once(self):
        once = compared(once={"5ce97e12": rec("seen once", runs=1)})
        r = result(comparison=compared(new={"5ce97e12": rec()}), later=[once])
        self.assertNotIn("in one run only", self.said(r))
        self.assertNotIn("in one run only", self.page(r))

    def test_an_error_seen_once_without_the_ones_on_hold_is_told(self):
        r = result(later=[compared(once={"0a": rec("seen once", runs=1), "0c": rec("from B", runs=1)})])
        self.assertIn("2 errors were seen in one run only", self.said(r))
        self.assertIn("from B", self.page(r))

    def test_one_culprit_is_named_also_when_the_search_ran_out_after_it(self):
        r = result(exact=False, left_clear=False, left_why=None)
        self.assertNotIn("not narrowed", self.said(r))
        self.assertTrue(self.line(r, A).startswith("hold"))

    def test_what_is_left_without_a_run_is_not_called_clear(self):
        r = result(left_clear=False, left_why=None, exact=False)
        self.assertEqual(self.line(r, B),
                         "not tested Owner-ModB 2.0.1 → 2.0.2 not played to the end without the updates on hold")
        self.assertNotIn(">clear<", self.page(r))

    def test_not_tested_calls_nothing_clear_and_says_why_once(self):
        r = result(word="not tested", why="the game was updated meanwhile", held=[], left=[], left_clear=False,
                   left_why=None, comparison=compared())
        self.assertIn("not tested: the game was updated meanwhile", self.said(r))
        self.assertEqual([self.line(r, n).startswith("not tested") for n in (A, B, C)], [True] * 3)
        self.assertEqual(self.said(r).count("the game was updated meanwhile"), 1)

    def test_a_gate_that_was_cut_off_has_no_answer(self):
        r = result(word=None, why=None, held=[], left=[], comparison=None, before=[], after=[], untested={}, search=[],
                   launches=1, before_from=None)
        for out in (self.said(r), self.page(r)):
            self.assertIn("not tested", out)
            self.assertIn("stopped before it had an answer", out)


class WhyTests(ReportTestCase):
    def test_each_held_update_gets_the_error_that_its_own_run_showed(self):
        r = result(held=[[A], [B]], left=[], left_clear=False,
                   comparison=compared(new={"aa": rec("from A"), "bb": rec("from B")}),
                   search=[searched([A], ["aa"]), searched([B], ["bb"])])
        self.assertIn("2 of 3 updates break something", self.said(r))
        self.assertTrue(self.line(r, A).endswith("from A"), self.line(r, A))
        self.assertTrue(self.line(r, B).endswith("from B"), self.line(r, B))

    def test_an_error_that_another_one_hid_is_found_too(self):
        r = result(held=[[A], [B]], left=[], left_clear=False, later=[compared(new={"bb": rec("from B", where="inplay")})],
                   search=[searched([A], ["5ce97e12"]), searched([B], []), searched([B], ["bb"])])
        self.assertTrue(self.line(r, B).endswith("new in play, 2 of 2 runs: from B"), self.line(r, B))
        self.assertIn("from B", self.page(r))

    def test_every_kind_of_break_has_its_words(self):
        for c, why, words in (
                (compared(louder={"aa": rec("again", n=5000, runs=2, of=3, where="inplay")}), "1 louder error",
                 "louder in play, 5000 times in a run, 2 of 3 runs: again"),
                (compared(lost=[D]), "Owner-ModD no longer loads", "Owner-ModD no longer loads"),
                (compared(no_start=True), "the pack doesn't start with these updates: it ended",
                 "the pack doesn't start with it: it ended"),
                (compared(new={"aa": rec("one"), "bb": rec("two"), "cc": rec("three")}), "3 new errors",
                 "new at start, 2 of 2 runs: one (and 2 more)")):
            with self.subTest(why):
                r = result(comparison=c, why=why, search=[], after=runs(17, why="it ended", reached="nothing"))
                self.assertEqual(self.line(r, A), "hold Owner-ModA 1.2.0 → 1.3.0 " + words)
                self.assertIn(words.split(": ")[0].replace("'", "&#x27;"), self.page(r))

    def test_updates_that_are_held_together_name_each_other(self):
        r = result(held=[[A, B]], left=[], left_clear=False, search=[])
        self.assertIn("2 of 3 updates break something", self.said(r))
        self.assertIn("held together with Owner-ModB", self.line(r, A))

    def test_a_package_that_comes_along_or_cannot_be_taken_is_listed(self):
        changes = dict(result()["changes"], added={D: "0.9.0"}, untakeable={"Owner-Loader": "5.5 has no folder of its own"})
        r = clear(changes=changes, untested={"Owner-Loader": "5.5 has no folder of its own"})
        self.assertEqual(self.line(r, D).split(" no new")[0], "clear Owner-ModD (none) → 0.9.0")
        self.assertEqual(self.line(r, "Owner-Loader"), "not tested Owner-Loader 5.5 has no folder of its own")
        off = dict(changes, untakeable=dict(changes["untakeable"], **{D: "the lab turns it off"}))
        self.assertIn("1 of 4 updates breaks", self.said(result(changes=off)), "three and the loader; D is no update")

    def test_a_hold_that_ended_early_says_what_ended_it(self):
        r = result(stopped="Steam's cloud copy changed during the run", left_clear=False, left_why=None)
        self.assertIn("the gate ended early: Steam's cloud copy changed during the run", self.said(r))
        self.assertIn("the gate ended early", self.page(r))

    def test_what_else_differs_between_the_profiles_is_noted(self):
        r = result(notes=["Owner-ModD is older in the updates profile: 1.0.0, not 1.1.0"])
        for out in (self.said(r), self.page(r)):
            self.assertIn("Owner-ModD is older in the updates profile", out)

    def test_the_count_of_runs_says_which_were_on_file(self):
        mixed = runs(10, 1, on_file=True) + runs(17, 1)
        for before, words in ((runs(17), "before: 2 runs ·"), (mixed, "before: 2 runs, 1 of them from Dec 10, on file ·")):
            with self.subTest(words):
                self.assertIn(words, self.said(result(before=before)))
        days = runs(12, 1, on_file=True) + runs(10, 1, on_file=True)
        self.assertIn("before: 2 runs from Dec 10, on file", self.said(result(before=days)), "the oldest counts")
        self.assertIn("after: 2 runs from Dec 17, on file", self.said(clear(after=runs(17, on_file=True), launches=0)))
        self.assertNotIn("search", self.said(clear()))


def game(**over):
    """The same pack on a newer build of the game. There are no updates in it, and so no changes."""
    r = result(game={"old": "1", "new": "2"}, named={"aa": [A, B], "bb": []}, held=[], left=[], left_clear=False,
               left_why=None, untested={}, search=[], why="2 new errors",
               comparison=compared(new={"aa": rec("from A"), "bb": rec("from nobody")}, gone={"cc": rec("no more")}))
    del r["changes"], r["updates_from"]
    return dict(r, **over)


class GameUpdateTests(ReportTestCase):
    def test_a_game_update_names_the_mods_that_each_error_names(self):
        self.assertEqual(self.said(game()), """\
hold: game build 2 breaks something: 2 new errors
  Owner-ModA, Owner-ModB: new at start, 2 of 2 runs: from A
  no mod named: new at start, 2 of 2 runs: from nobody
before: 2 runs from Dec 10, on file · after: 2 runs
1 error is gone on the new build""")

    def test_its_page_has_the_builds_and_no_list_of_updates(self):
        page = self.page(game())
        for words in ("Update Gate, game build 2: hold", "from A", "Owner-ModA, Owner-ModB", "no mod named", "Game build"):
            self.assertIn(words, page)
        self.assertNotIn("What to install", page)
        self.assertNotIn("with the updates", page)

    def test_a_mod_that_no_longer_loads_is_named(self):
        r = game(comparison=compared(lost=[D]), named={D: [D]}, why="Owner-ModD no longer loads")
        self.assertIn("\n  Owner-ModD: Owner-ModD no longer loads\n", self.said(r))

    def test_no_answer_on_a_game_update(self):
        r = game(word="not tested", why="no run from before", comparison=None, before=[], after=[], named={})
        for out in (self.said(r), self.page(r)):
            self.assertIn("no run from before", out)


class PageTests(ReportTestCase):
    def test_the_page_is_redacted(self):
        bad = "IOException: %s\\AppData\\x.log is in use by Night Owl" % self.home
        page = self.page(result(comparison=compared(new={"5ce97e12": rec(bad)})))
        for gone in (str(self.home), test_redact.USER, "Night Owl"):
            self.assertNotIn(gone.casefold(), page.casefold())
        self.assertIn("%USERPROFILE%", page)
        for over in ({"stopped": bad}, {"notes": [bad]}, {"word": "not tested", "why": bad}, {"untested": {C: bad}},
                     {"after": runs(17, reached="run", why=bad)}, {"left_why": bad}, {"duplicates": {B: {bad: 2}}}):
            with self.subTest([*over][0]):
                page = self.page(result(**over))
                self.assertIn("is in use by", page)
                self.assertNotIn(str(self.home).casefold(), page.casefold())
                self.assertNotIn("night owl", page.casefold())

    def test_a_long_error_is_redacted_before_it_is_cut(self):
        ctx = redact.Context.load(self.P, self.env)
        for pad in range(60, 170):
            text = "x" * pad + " Night Owl " + "y" * 300
            said = "\n".join(gate_report.lines(result(comparison=compared(new={"5ce97e12": rec(text)})),
                                               lambda s: redact.text(s, ctx)))
            self.assertNotRegex(said, "x Ni|x Night")
        for pad in range(gate_report.PAGE_CHARS - 12, gate_report.PAGE_CHARS + 1):
            text = "x" * pad + " Night Owl " + "y" * 300
            self.assertNotRegex(self.page(result(comparison=compared(new={"5ce97e12": rec(text)}))), "x N")
        self.assertLess(max(map(len, said.splitlines())), 260)

    def test_the_page_escapes_log_text(self):
        page = self.page(result(comparison=compared(new={"5ce97e12": rec("<script>alert(1)</script>")})))
        self.assertNotIn("<script", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_the_page_lists_every_error_and_run_with_12_hour_times(self):
        page = self.page(result(comparison=compared(new={"aa": rec()}, once={"bb": rec("seen once", runs=1)},
                                                    gone={"cc": rec("no more")}, ignored=["dd"])))
        for words in ("seen once", "no more", "dd", "20261210-101500-gate", "9:41 PM", "Dec 17, 2026 at 9:40 PM"):
            self.assertIn(words, page)
        self.assertNotRegex(page, r"\b21:4\d")

    def test_every_table_can_be_read_on_a_phone_and_by_a_screen_reader(self):
        page = self.page(result())
        tables = re.findall(r'<div class="table-wrapper" tabindex="0" role="region" aria-labelledby="([\w-]+)"><table>', page)
        self.assertEqual(len(tables), page.count("<table"))
        for name in tables:
            self.assertIn('<caption id="%s">' % name, page)
        self.assertEqual(len(re.findall(r"<td(?! data-label=)(?! colspan=)", page)), 0)
        self.assertIn("table,caption,thead,tbody,tr,th,td{display:block}", page, "a caption is as wide as its card")
        self.assertIn('<span class="long">%s</span></th>' % TEXT, page, "a long type name breaks anywhere")


class CommandTests(test_gate_run.GateTestCase):
    def sidecars(self):
        return [json.loads(p.read_text("utf-8")) for p in self.P.artifacts_dir.glob("*.json")]

    def test_ring_exports_the_page_with_its_sidecar(self):
        code, text = self.gate("run", "--ring")
        self.assertEqual(code, 0, text)
        side = self.sidecars()
        self.assertEqual([(d["title"], d["kind"], d["note"]) for d in side],
                         [("Update Gate: clear", "report", "no new errors in 2 starts and 6 minutes of play")])
        pages = [*self.P.artifacts_dir.glob("runpilot-update-gate-*.html")]
        self.assertEqual([p.read_bytes() for p in pages],
                         [(self.P.lab_root / "gate" / self.result()["id"] / "index.html").read_bytes()])
        self.assertIn("added to the OS ring as Update Gate: clear", text)

    def test_without_ring_the_page_stays_in_the_lab(self):
        code, text = self.gate("run")
        self.assertEqual((code, self.P.artifacts_dir.exists() and self.sidecars() or []), (0, []), text)
        self.assertIn("index.html", text)

    def test_last_shows_the_newest_gate_again(self):
        self.assertEqual(self.gate("last")[0], 2, "there is none yet")
        self.gate("run")
        self.errors = lambda taken: [test_gate_run.ERROR] if test_gate_run.SCEPTER in taken else []
        self.gate("run", "--fresh")
        launches = len(self.taken)
        code, text = self.gate("last", "--ring")
        self.assertEqual((code, len(self.taken)), (0, launches))
        self.assertIn("hold: 1 of 2 updates breaks something", text)
        self.assertEqual([d["title"] for d in self.sidecars()], ["Update Gate: hold"])

    def test_nothing_to_update_writes_no_page(self):
        self.bump({})
        code, text = self.gate("run", "--ring")
        self.assertEqual((code, self.sidecars() if self.P.artifacts_dir.exists() else []), (0, []), text)
        self.assertIn("no updates", text)

    def test_the_run_prints_the_same_lines_as_last(self):
        self.errors = lambda taken: [test_gate_run.ERROR] if test_gate_run.SCEPTER in taken else []
        _, text = self.gate("run")
        for line in gate_report.lines(jsonio.read(sorted((self.P.lab_root / "gate").glob("*/gate.json"))[-1])):
            self.assertIn(line, text)


if __name__ == "__main__":
    unittest.main()
