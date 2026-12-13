"""Reports (plan Task 26): what the page holds, what it never holds, and the report command."""

import hashlib
import os
import io
import json
import re
import unittest
from unittest import mock

from runpilot import cli, picture, redact, report, rounds, scenario
from tests import fixtures, test_redact, test_scenario

RUNS = {"mod-off": "20261209-234200-demo", "mod-on": "20261209-234300-demo"}
JPEG = b"\xff\xd8\xff\xe0" + b"frame-bytes" * 8
DIFF_OK = {"changed": [], "added": [], "removed": [], "steam": [], "guard": [],
           "registry": {"added": [], "changed": [], "removed": [], "deviceId": "unchanged"}}


def make_rs(paths, home, held=False):
    """A two-variant result set whose records carry every personal value, with run folders on disk."""
    variants = []
    for i, (name, run_id) in enumerate(RUNS.items()):
        run = paths.lab_root / "runs" / run_id
        fixtures.put(run / "run.json", json.dumps({"token": "tok-%d-" % i + "Zz9" * 12}).encode())
        fixtures.put(run / "frames" / "234201-start-path.jpg", JPEG)
        fixtures.put(run / "frames" / "234202-with-hud.jpg", JPEG)
        fixtures.put(run / "crash" / "crash.dmp", b"MDMP secret memory")
        fixtures.put(run / "frames" / "inside.dmp", b"MDMP secret memory")
        fixtures.put(run / "crash" / "outside.jpg", b"OUTSIDE-THE-FRAMES-FOLDER")
        v = rounds.blank(name, 1, ["main"])
        v.update(
            run_id=run_id,
            manifest={"runId": run_id, "level": "L1", "seed": 4242, "survivor": "TreebotBody",
                      "loadout": {"special": "TreebotBodyFireFlower2"},
                      "game": {"version": "1.5.1", "buildId": "26929763"},
                      "profile": {"name": "demo", "pluginsHash": "abc123"},
                      "plugins": ["com.Some.AncientScepter@2.1.0", "com.Other.Mod@1.0.0"]},
            phases={"main": {"status": "done", "why": None}},
            events=[{"seq": 1, "wall": "2026-12-09T23:42:07-05:00", "kind": "harness.mark", "data": {"name": "respawn-a"}},
                    {"seq": 2, "wall": "2026-12-09T23:42:09-05:00", "kind": "harness.guard_blocked",
                     "data": {"what": "lobby", "firstPlugin": "com.Some.Mod"}},
                    {"seq": 3, "wall": "2026-12-09T23:42:10-05:00", "kind": "harness.guard_blocked",
                     "data": {"what": "OutputBadFileResults", "files": ["x"]}},
                    {"seq": 4, "wall": "2026-12-09T23:42:11-05:00", "kind": "chat.message",
                     "data": {"text": "Night Owl joined"}}],
            logs=[{"seq": 5, "level": "error", "source": "Unity Log", "plugin": "com.Some.Mod", "sig": "aa11",
                   "text": "<script>alert(1)</script> at %s\\AppData\\x.log for UserProfile Fake Player" % home,
                   "stack": "A.B.C ()\nD.E.F ()", "repeat": 3},
                  {"seq": 6, "level": "error", "source": "Unity Log", "plugin": "com.Some.Mod", "sig": "aa11",
                   "text": "<script>alert(1)</script> again", "stack": "", "repeat": 1},
                  {"seq": 7, "level": "info", "source": "x", "plugin": None, "sig": "bb22", "text": "quiet line"}],
            frames=[{"name": "start-path", "phase": "main", "hud": False, "path": str(run / "frames" / "234201-start-path.jpg")},
                    {"name": "with-hud", "phase": "main", "hud": True, "path": str(run / "frames" / "234202-with-hud.jpg")},
                    {"name": "escape", "phase": "main", "hud": False, "path": str(run / "crash" / "crash.dmp")},
                    {"name": "dump-in-frames", "phase": "main", "hud": False, "path": str(run / "frames" / "inside.dmp")},
                    {"name": "jpg-elsewhere", "phase": "main", "hud": False, "path": "../crash/outside.jpg"}],
            toggled_plugins=["com.Some.AncientScepter"],
            stop={"runId": run_id, "exit": {"reason": "quit-requested", "code": 0}, "diff": DIFF_OK, "focus": []},
            exit={"reason": "quit-requested", "code": 0})
        variants.append(v)
    rows = {name: [
        {"name": "log: no errors from com.Some.AncientScepter", "kind": "log", "status": "PASS" if name == "mod-on" else "FAIL",
         "expect": "no matching line", "evidence": ["3 lines, first seq 5", "steam [U:1:12345] mail a@b.example"], "data": {}},
        {"name": "state: group-a rooted", "kind": "state", "status": "FAIL", "expect": "rooted within 2 s",
         "evidence": ["no data: no sample named group-a"], "data": {}},
        {"name": "didn't take your PC", "kind": "his_pc", "status": "PASS", "expect": "no stolen focus",
         "evidence": ["the watcher saw no stolen focus and no clipped cursor"], "data": {}}] for name in RUNS}
    rs = {"set_id": "20261209-234200-demo", "scenario": "demo", "issue": "Owner/Repo#3", "regression": ["Owner/Repo#1"],
          "created": "2026-12-09T23:42:00-05:00", "variants": variants, "rows": rows,
          "verdicts": {"mod-off": "FAIL", "mod-on": "FAIL"}, "comparable": True, "diffs": [], "held": None,
          "profile_kind": "minimal", "sideload_md5": ["4574d223c03d97f1751321bdc1763d5e"]}
    if held:
        rs["variants"] = variants[:1]
        variants[0]["stop"] = {"held": True, "steam_changed": ["remote/UserProfiles/x.xml"], "paused": True}
        rs["held"] = {"variant": "mod-off", "run_id": RUNS["mod-off"], "steam_changed": ["remote/UserProfiles/x.xml"],
                      "paused": True}
    return rs


def passing(rs):
    """The same set with every row and verdict a pass."""
    for rows in rs["rows"].values():
        for row in rows:
            row["status"] = "PASS"
    rs["verdicts"] = dict.fromkeys(rs["verdicts"], "PASS")
    return rs


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home, self.env, self.P = test_redact.make(self)
        self.ctx = redact.Context.load(self.P, self.env)
        self.ctx = redact.Context(**dict(self.ctx.__dict__, tokens=()))      # tokens are added by make_rs below

    def build(self, **kw):
        rs = make_rs(self.P, self.home, **kw)
        ctx = redact.Context.load(self.P, self.env)
        md, page = report.write(self.P, rs, ctx)
        return rs, md.read_text(encoding="utf-8"), page.read_text(encoding="utf-8")

    def test_html_escapes_log_text(self):
        _, md, page = self.build()
        self.assertNotIn("<script>alert", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("&times;4", page, "the two records of one signature are one excerpt")
        self.assertNotIn("quiet line", page)

    def test_what_the_game_wrote_at_its_start_says_so(self):
        """A run that shared its game holds those records too, and it didn't make them."""
        rs = make_rs(self.P, self.home)
        v = rs["variants"][0]
        v["logs"] = [{"text": "hook not applied", "level": "error", "sig": "a1", "boot": True}]
        v["events"] = [{"kind": "harness.ready", "data": {}, "wall": "2026-12-09T10:15:00-05:00", "boot": True}]
        _, path = report.write(self.P, rs, redact.Context.load(self.P, self.env))
        page = path.read_text(encoding="utf-8")
        self.assertIn("signature a1, first logged while the game started", page)
        self.assertIn("harness.ready (while the game started)", page)

    def test_redaction_removes_personal_ids(self):
        _, md, page = self.build()
        for text in (md, page):
            low = text.casefold()
            for gone in (str(self.home), test_redact.USER, test_redact.ID64, "[u:1:12345]", "b.example", "Fake Player",
                         "Night Owl"):
                self.assertNotIn(gone.casefold(), low, gone)
        self.assertIn("%USERPROFILE%", page)

    def test_redaction_replaces_run_tokens(self):
        rs = make_rs(self.P, self.home)
        token = json.loads((self.P.lab_root / "runs" / RUNS["mod-on"] / "run.json").read_text())["token"]
        rs["variants"][0]["logs"].append({"level": "error", "sig": "cc", "text": "Bearer " + token})
        md, page = report.write(self.P, rs, redact.Context.load(self.P, self.env))
        self.assertNotIn(token, page.read_text(encoding="utf-8"))
        self.assertIn("Bearer &lt;token&gt;", page.read_text(encoding="utf-8"))

    def test_report_has_no_network_refs(self):
        _, _, page = self.build()
        for bad in ("<link", "<script", "@import", "url(http", "http://", "https://", "src=\"//"):
            self.assertNotIn(bad, page, bad)
        self.assertEqual(re.findall(r'src="(?!data:image/jpeg;base64,)', page), [])

    def test_times_are_12_hour(self):
        _, md, page = self.build()
        self.assertIn("11:42:07 PM", page)
        self.assertIn("Dec 9, 2026 at 11:42 PM", page)
        self.assertNotIn("23:42", page)
        self.assertNotIn("23:42", md)

    def test_missing_data_row_shows_fail(self):
        _, md, page = self.build()
        self.assertRegex(page, r'(?s)state: group-a rooted</th>.*?<span class="chip FAIL">FAIL</span>'
                               r'<ul><li>no data: no sample named group-a</li>')
        self.assertIn("FAIL: no data: no sample named group-a", md)

    def test_hud_on_frames_not_embedded(self):
        _, _, page = self.build()
        self.assertEqual(page.count("data:image/jpeg;base64,"), 2, "one HUD-off frame per variant")
        self.assertIn("234202-with-hud.jpg", page)
        self.assertIn("HUD on, so it is named only", page)

    def test_every_screen_check_has_its_own_row(self):
        """Two references called view.png in two folders: the one that fails was missing from the report."""
        rs = make_rs(self.P, self.home)
        for folder, status in (("stage1", "PASS"), ("stage2", "FAIL")):
            name, expect = picture.title({"frame": "after", "matches": str(self.home / folder / "view.png"), "max_changed": 0.08})
            rs["rows"]["mod-on"].append({"name": name, "kind": "screen", "status": status, "expect": expect,
                                         "evidence": ["compared with %s" % folder], "data": {}})
        files = report.write(self.P, rs, self.ctx)
        md, page = (f.read_text(encoding="utf-8") for f in files)
        for text in (md, page):
            self.assertIn("compared with stage1", text)
            self.assertIn("compared with stage2", text)
            self.assertNotIn(str(self.home).casefold(), text.casefold())
        self.assertIn("FAIL: compared with stage2", md)

    def test_a_black_frame_is_called_black(self):
        rs = make_rs(self.P, self.home)
        rs["variants"][0]["frames"][0].update(brightness=0.12, fade=1.4)
        rs["variants"][1]["frames"][0].update(brightness=117.26, fade=0)
        _, page = report.write(self.P, rs, self.ctx)
        captions = [line for line in page.read_text(encoding="utf-8").splitlines() if "<figcaption>" in line]
        self.assertEqual(len(captions), 2)
        self.assertIn("phase main; the picture is black: brightness 0.12 of 255, fade 1.4 left", captions[0])
        self.assertNotIn("black", captions[1])

    def test_no_dmp_in_outputs(self):
        import base64
        _, md, page = self.build()
        self.assertNotIn(base64.b64encode(b"MDMP secret memory").decode()[:16], page)
        self.assertNotIn("MDMP", page)
        self.assertNotIn(base64.b64encode(b"OUTSIDE-THE-FRAMES-FOLDER").decode()[:16], page)
        self.assertEqual(page.count('src="data:'), 2)
        names = [p.name for p in (self.P.lab_root / "results").rglob("*") if p.is_file()]
        self.assertEqual(sorted(names), ["report.html", "report.md"])

    def test_sections_come_in_order(self):
        _, _, page = self.build()
        marks = ['aria-label="Verdict"', 'id="checks"', 'id="timeline"', 'id="logs"', 'id="frames"', 'id="manifest"',
                 'id="safety"']
        spots = [page.index(m) for m in marks]
        self.assertEqual(spots, sorted(spots))
        self.assertIn("Isolated: minimal lab profile", page)
        self.assertIn('<meta name="color-scheme" content="light dark">', page)

    def test_report_keeps_its_runs(self):
        self.build()
        for run_id in RUNS.values():
            self.assertTrue((self.P.lab_root / "runs" / run_id / "keep").is_file())

    def test_save_safety_lists_guard_blocked(self):
        _, md, page = self.build()
        safety = page[page.index('id="safety"'):]
        self.assertIn("Your saves and settings didn&#x27;t change", safety)
        self.assertIn("lobby, first plugin com.Some.Mod (1)", safety)
        self.assertNotIn("OutputBadFileResults", safety)
        self.assertIn("Didn&#x27;t take your PC", safety)
        self.assertIn("blocked lobby from com.Some.Mod (1)", md)

    def test_changed_saves_are_listed(self):
        rs = make_rs(self.P, self.home)
        rs["variants"][1]["stop"]["diff"] = dict(DIFF_OK, changed=["locallow/Prefs.xml"])
        rs["variants"][0]["stop"] = None
        _, page = report.write(self.P, rs, redact.Context.load(self.P, self.env))
        text = page.read_text(encoding="utf-8")
        self.assertIn("Changed: locallow/Prefs.xml", text)
        self.assertIn("No stop record: the save check didn&#x27;t run", text)

    def test_a_game_still_closing_is_not_an_unchecked_one(self):
        self.assertIn("still closing", report.safety({"stop": {"closing": True, "diff": None}}))
        self.assertIn("still running", report.safety({"stop": {"runId": "r1", "running": True}}))

    def test_what_broke_the_start_leads_the_checks(self):
        """One variant's mod threw while the game started. Nothing below that row means much, so it isn't below them."""
        rs = make_rs(self.P, self.home)
        bad = {"name": "the mods started without errors", "kind": "startup_threw", "status": "FAIL", "expect": "no error",
               "evidence": ["Some Mod threw in SomePlugin.Start"], "data": {}}
        rs["rows"]["mod-off"].append(dict(bad, status="PASS", evidence=["nothing"]))
        rs["rows"]["mod-on"].insert(0, bad)
        md, page = report.write(self.P, rs, redact.Context.load(self.P, self.env))
        table = [line for line in md.read_text(encoding="utf-8").splitlines() if line.startswith("|")]
        self.assertIn("Some Mod threw in SomePlugin.Start", table[2])
        body = page.read_text(encoding="utf-8").partition("<tbody>")[2]
        self.assertLess(body.index("the mods started without errors"), body.index("log: no errors from"))
        rs["rows"]["mod-on"][0]["status"] = "PASS"
        self.assertEqual(report._row_names(rs, list(RUNS))[0], "log: no errors from com.Some.AncientScepter",
                         "one that passes stays where it is")

    def test_what_was_logged_at_the_start_is_among_the_excerpts(self):
        """The error that broke a start is there, before the run's own lines begin."""
        rs = make_rs(self.P, self.home)
        v = rs["variants"][1]
        was = dict(v["logs"][0], repeat=1, stack="")
        v["startup_logs"] = [dict(was, sig="cc33", text="the patcher threw")]
        v["logs"].insert(0, dict(was, sig="dd44", text="a plugin threw", repeat=9, boot=True))
        groups, more = report.log_groups(v)
        self.assertEqual(([(count, r["sig"]) for count, r in groups], more), ([(9, "dd44"), (4, "aa11"), (1, "cc33")], 0))
        page = report.write(self.P, rs, self.ctx)[1].read_text(encoding="utf-8")
        for want in ("the patcher threw", "a plugin threw"):
            self.assertIn(want, page)

    def test_a_run_that_shared_its_game_says_so(self):
        """It can pass or fail because of the run before it, so it isn't the last word."""
        rs, md, page = self.build()
        self.assertNotIn("its game", md + page)
        rs["variants"][1]["game"] = {"nth": 2}
        said = "Run 2 in its game: mod-on. A run in a game of its own (--fresh) is the final proof."
        self.assertEqual(report.shared(rs), said)
        for path in report.write(self.P, rs, redact.Context.load(self.P, self.env)):
            self.assertIn(said, path.read_text(encoding="utf-8"))

    def test_a_game_that_started_another_way_says_so(self):
        rs, _, _ = self.build()
        for v in rs["variants"]:
            v["start"] = "The lab's start without splash, assets"
        said = "The lab's start without splash, assets: mod-off, mod-on."
        self.assertEqual(report.shared(rs), said)
        rs["variants"][1].update(game={"nth": 2}, start="The game's own start")
        self.assertEqual(report.shared(rs), "Run 2 in its game: mod-on. A run in a game of its own (--fresh) is the final proof. "
                         "The lab's start without splash, assets: mod-off. The game's own start: mod-on.")
        rs["variants"][1].update(game={"nth": 1}, start=rs["variants"][0]["start"])
        md, page = report.write(self.P, rs, redact.Context.load(self.P, self.env))
        self.assertIn(said, md.read_text(encoding="utf-8"))
        self.assertIn(said.replace("'", "&#x27;"), page.read_text(encoding="utf-8"))

    def test_held_set_verdict(self):
        rs, md, page = self.build(held=True)
        word, sentence = report.overall(rs)
        self.assertTrue(sentence.startswith("Held for your decision"))
        for want in (RUNS["mod-off"], "remote/UserProfiles/x.xml", "The game is paused"):
            self.assertIn(want, sentence)
        self.assertIn("Held for your decision", page)
        self.assertTrue(md.splitlines()[2].startswith("Held for your decision"))

    def test_verdict_words(self):
        rs = make_rs(self.P, self.home)
        self.assertEqual(report.overall(rs)[0], "FAIL")
        passing(rs)
        self.assertEqual(report.overall(rs), ("PASS", "PASS: mod-off PASS, mod-on PASS"))
        rs["comparable"], rs["diffs"] = False, ["seed 1 vs 2"]
        self.assertEqual(report.overall(rs)[0], "FAIL")
        self.assertIn("Not comparable", report.overall(rs)[1])
        rs["comparable"], rs["verdicts"] = True, {"mod-off": "PASS", "mod-on": "INCONCLUSIVE"}
        self.assertEqual(report.overall(rs)[0], "INCONCLUSIVE")

    def test_a_word_nobody_knows_is_not_a_pass(self):
        """A newer check, or a set somebody edited. Whatever it means, it isn't a pass."""
        def set_row(rs, word):
            rs["rows"]["mod-on"][1]["status"] = word
        for what, change, named in (
                ("a verdict", lambda rs: rs["verdicts"].update({"mod-on": "DIM"}), "mod-on DIM"),
                ("a row", lambda rs: set_row(rs, "DIM"), "mod-on: DIM state: group-a rooted"),
                ("a row that was skipped", lambda rs: set_row(rs, "SKIP"), "mod-on: SKIP state: group-a rooted"),
                ("a row that failed under a pass", lambda rs: set_row(rs, "FAIL"), "mod-on: FAIL state: group-a rooted"),
                ("no verdict at all", lambda rs: rs.update(verdicts={}), "nothing was graded")):
            with self.subTest(what):
                rs = passing(make_rs(self.P, self.home))
                change(rs)
                word, sentence = report.overall(rs)
                self.assertEqual(word, "INCONCLUSIVE")
                self.assertIn(named, sentence)
        rs = passing(make_rs(self.P, self.home))
        set_row(rs, "LOOK")
        self.assertEqual(report.overall(rs)[0], "PASS", "a frame to look at")

    def test_a_pass_that_never_looked_at_the_mod_says_so(self):
        said = "no behaviour check: this shows the mod loads, not that it works"
        rs = passing(make_rs(self.P, self.home))
        self.assertNotIn(said, report.overall(rs)[1])
        around = ("saves_unchanged", "single_player", "pc_untouched", "no_new_errors", "plugin_loaded", "startup_threw",
                  "mod_applied")
        for rows in rs["rows"].values():
            rows[:] = [dict(rows[0], name=kind, kind=kind) for kind in around]
        self.assertEqual(report.overall(rs), ("PASS", "PASS: mod-off PASS, mod-on PASS; " + said))
        for path in report.write(self.P, rs, redact.Context.load(self.P, self.env)):
            self.assertIn(said, path.read_text(encoding="utf-8"))
        rs["rows"]["mod-on"].append(dict(rs["rows"]["mod-on"][0], name="log: x", kind="log"))
        self.assertNotIn(said, report.overall(rs)[1])
        rs["rows"]["mod-on"].pop()
        rs["verdicts"]["mod-on"] = rs["rows"]["mod-on"][0]["status"] = "FAIL"
        self.assertNotIn(said, report.overall(rs)[1], "it doesn't even show that")

    def test_the_report_holds_the_scenario_it_played(self):
        text = "name: demo   # <b>for</b> Night Owl\r\nsteps:\r\n  - tap: special   # ``` and | too\r\n"
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        rs = make_rs(self.P, self.home)
        rs["scenario_file"] = {"name": "demo.yaml", "sha256": sha, "text": text}
        md, page = (p.read_text(encoding="utf-8") for p in report.write(self.P, rs, redact.Context.load(self.P, self.env)))
        self.assertIn("Scenario file: [`demo.yaml`](#scenario-as-played), sha256 `%s`." % sha, md)
        self.assertIn("\n## Scenario as played\n\n````yaml\nname: demo   # <b>for</b> <steam name>\nsteps:\n"
                      "  - tap: special   # ``` and | too\n````\n", md)
        self.assertIn('<p>Scenario file: <a href="#scenario-text">demo.yaml</a>, sha256 <code>%s</code>.</p>' % sha, page)
        self.assertLess(page.index('id="safety"'), page.index('id="scenario"'))
        shown = re.search(r'(?s)<details><summary>[^<]*</summary><pre id="scenario-text"><code>(.*?)</code></pre></details>',
                          page).group(1)
        self.assertEqual(shown, "name: demo   # &lt;b&gt;for&lt;/b&gt; &lt;steam name&gt;\nsteps:\n"
                                "  - tap: special   # ``` and | too\n")

    def test_a_set_from_before_its_scenario_was_kept_still_has_a_report(self):
        for odd in ({}, {"scenario_file": None}, {"scenario_file": {"name": "demo.yaml"}}):
            rs = dict(make_rs(self.P, self.home), **odd)
            fixtures.put(self.P.lab_root / "results" / rs["set_id"] / "results.json", json.dumps(rs).encode("utf-8"))
            for path in report.write(self.P, report.load(self.P, rs["set_id"]), redact.Context.load(self.P, self.env)):
                text = path.read_text(encoding="utf-8")
                self.assertIn("Scenario file: not on record.", text)
                self.assertNotIn("as played", text)

    def test_a_variant_that_did_not_run_is_not_a_pass(self):
        rs = make_rs(self.P, self.home)
        rs["comparable"], rs["verdicts"] = None, {"mod-off": "SKIP", "mod-on": "PASS"}
        word, sentence = report.overall(rs)
        self.assertEqual(word, "INCONCLUSIVE")
        self.assertIn("mod-off didn't run", sentence)

    def test_report_says_bot_round(self):
        _, md, page = self.build()
        for text in (md, page):
            self.assertIn("RunPilot bot round (isolated profile)", text)

    def test_a_cut_never_splits_a_personal_value(self):
        rs = make_rs(self.P, self.home)
        rs["variants"][0]["logs"].append({"seq": 9, "level": "error", "source": "s", "plugin": None, "sig": "cut1",
                                          "text": "y" * 154 + " Night Owl said hi", "stack": "", "repeat": 9})
        rs["rows"]["mod-off"][0]["evidence"] = ["z" * (report.EVIDENCE_CHARS - 5) + " Night Owl " + "q" * 900]
        md, page = report.write(self.P, rs, redact.Context.load(self.P, self.env))
        for text in (md.read_text(encoding="utf-8"), page.read_text(encoding="utf-8")):
            self.assertNotIn("Night", text)
            self.assertNotIn("q" * 600, text)

    def played_with(self, *found, unread=(), to="patchers/P/P.dll"):
        """The line of report.md that says which settings the variants were played with: found has them for mod-off and
        mod-on, None for one that had the side-loaded file off. One that isn't in it didn't get into the game."""
        rs = make_rs(self.P, self.home)
        for v, keys in zip(rs["variants"], found):
            v.update(build={"runpilot": {}, "sideloads": [{"to": to, "on": keys is not None, "md5": "", "sha256": ""}]},
                     settings=[dict(file="com.Some.AncientScepter.cfg", key=k, default=d, saved=s)
                               for k, d, s in keys or ()],
                     settings_unread=[*unread] if keys is not None else [])
        return report._markdown(rs, self.ctx).splitlines()[6]

    def test_settings_that_are_not_the_defaults_are_named(self):
        one, two = ("[Horn] Mode", "Hold", "Free"), ("[Horn] Length", "", "2")
        both = ("2 settings differ from this build's defaults: [Horn] Mode = Free (default Hold), "
                "[Horn] Length = 2 (default empty)")
        self.assertEqual(self.played_with(None, [one, two]), both + ".")
        self.assertEqual(self.played_with([one, two], [one, two]), both + ".")
        self.assertEqual(self.played_with([one], [one, two]), "mod-off: 1 setting differs from this build's default: "
                                                              "[Horn] Mode = Free (default Hold); mod-on: %s." % both)
        for off in (None, []):
            self.assertEqual(self.played_with(off, []),
                             "No setting of what was side-loaded differs from this build's defaults.")
        self.assertEqual(self.played_with(None, [one], unread=["patchers/P/P.dll"]),
                         "1 setting differs from this build's default: [Horn] Mode = Free (default Hold). "
                         "Settings not on record: P.dll.")
        self.assertNotIn("setting", report._markdown(make_rs(self.P, self.home), self.ctx).split("## Save safety")[0],
                         "a set from before they were on record")

    def test_a_setting_that_only_one_variant_had_is_named_with_it(self):
        """A command of one run can save a setting, and the next variant then starts with that."""
        one = ("[Horn] Mode", "Hold", "Free")
        differs = "1 setting differs from this build's default: [Horn] Mode = Free (default Hold)"
        self.assertEqual(self.played_with([one], []), "mod-off: %s; mod-on: no setting differs." % differs)
        self.assertEqual(self.played_with([], [one]), "mod-off: no setting differs; mod-on: %s." % differs)
        changed = dict(key="K", default="1", saved="2")
        rs = {"variants": [dict(variant="a", build=None, settings=[changed], settings_unread=[]),
                           dict(variant="b", build=None, settings=[], settings_unread=["every sideload"])]}
        self.assertEqual(report.settings(rs, str),
                         "a: 1 setting differs from this build's default: K = 2 (default 1); b: settings not on record")

    def test_settings_that_nobody_read_are_not_said_to_be_the_defaults(self):
        for found, unread in (((None, []), ["patchers/P/P.dll"]), ((None,), ()), ((None, None), ())):
            self.assertEqual(self.played_with(*found, unread=unread), "Settings not on record: P.dll.", found)
        self.assertNotIn("etting", self.played_with([], [], to="plugins/P/notes.txt"), "only a DLL has settings")

    def test_a_long_list_of_settings_is_cut_and_counted(self):
        line = self.played_with(None, [("[S] Key%d" % i, "0", "x" * 500) for i in range(40)])
        self.assertTrue(line.startswith("40 settings differ from this build's defaults: [S] Key0 = xxx"), line)
        self.assertRegex(line, r", and \d+ more\.$")
        shown = line.count("(default 0)")
        self.assertIn("and %d more" % (40 - shown), line)
        self.assertGreater(shown, 5)
        self.assertLess(len(line), 1200)

    def test_settings_are_redacted_before_they_are_cut(self):
        line = self.played_with(None, [("[S] Folder", str(self.home) + "\\a|b", "y" * 55 + " Night Owl said hi")])
        self.assertIn("(default %USERPROFILE%\\a\\|b)", line)
        self.assertNotIn("Night", line)

    def test_what_was_done_to_the_lab_first_is_named(self):
        """A rebuild can take in other versions of the mods, which nothing else in the report would show."""
        rs = make_rs(self.P, self.home)
        plain = report._markdown(rs, self.ctx)
        self.assertNotIn("Before the first launch", plain)
        rs["prepared"] = []
        self.assertEqual(report._markdown(rs, self.ctx), plain)
        rs["prepared"] = ["the profile held P.dll 1a2b3c4d; rebuilt it with 5f731dee as the scenario asks",
                          "the rebuild also took in what has changed in Default: Some-Mod 1.0.0 \u2192 1.1.0",
                          "a|b in %s " % self.home + "x" * 900]
        lines = report._markdown(rs, self.ctx).splitlines()
        at = lines.index("Before the first launch:")
        self.assertEqual(lines[at - 1:at + 3], ["", "Before the first launch:", "", "- " + rs["prepared"][0]])
        self.assertEqual(lines[at + 3], "- " + rs["prepared"][1])
        self.assertTrue(lines[at + 4].startswith("- a\\|b in %USERPROFILE% xxx"), lines[at + 4][:80])
        self.assertLess(len(lines[at + 4]), 500)
        self.assertEqual(lines[at + 5], "")
        self.assertIn("| Check |", "\n".join(lines[at + 6:at + 9]))

    def test_load_refuses_names_outside_results(self):
        for bad in ("..", "../runs/x", "a/b", ""):
            with self.assertRaises(ValueError, msg=bad):
                report.load(self.P, bad)
        with self.assertRaises(FileNotFoundError):
            report.load(self.P, "20261209-000000-none")


class ReportCommandTests(test_scenario.ScenarioTestCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_the_ring_title_and_note_are_redacted(self):
        home = redact.Context.load(self.P).home
        rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE))
        code, text = self.run_cli("report", rs["set_id"], "--ring", "--keep", "--title", "Round from %s\\lab" % home,
                                  "--note", "logs under %s/x" % home.replace("\\", "/"))
        self.assertEqual(code, 0)
        side = [json.loads(p.read_text(encoding="utf-8")) for p in self.P.artifacts_dir.glob("*.json")]
        self.assertEqual([(d["title"], d["note"]) for d in side],
                         [("Round from %USERPROFILE%\\lab", "logs under %USERPROFILE%/x")])
        self.assertIn("added to the OS ring as Round from %USERPROFILE%\\lab", text)

    def test_token_in_no_output(self):
        token = test_scenario.TOKEN
        rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE))
        self.assertEqual(rs["profile_kind"], "minimal")
        self.assertEqual(rs["rows"]["mod-on"][-1]["kind"], "log")
        for v in rs["variants"]:
            fixtures.put(self.P.lab_root / "runs" / v["run_id"] / "run.json", json.dumps({"token": token}).encode())
        code, text = self.run_cli("report", rs["set_id"], "--ring", "--title", "Demo round")
        self.assertEqual(code, 0, text)
        self.assertIn("added to the OS ring as Demo round", text)
        folder = self.P.lab_root / "results" / rs["set_id"]
        made = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
        self.assertEqual(made, ["drafts/TESTING-round.md", "drafts/issue-3.md", "report.html", "report.md", "results.json"])
        holders = []
        for root in (self.P.lab_root, self.P.artifacts_dir):
            for p in root.rglob("*"):
                if p.is_file() and token in p.read_bytes().decode("utf-8", "replace"):
                    holders.append(p.name)
        self.assertEqual(sorted(set(holders)), ["run.json"])
        for v in rs["variants"]:
            self.assertTrue((self.P.lab_root / "runs" / v["run_id"] / "keep").is_file())
        ring_pages = sorted(p.name for p in self.P.artifacts_dir.iterdir())
        self.assertEqual(len(ring_pages), 2)
        self.assertRegex(ring_pages[0], r"^runpilot-demo-\d{8}-\d{4}\.html$")

    def test_report_of_unknown_set_fails(self):
        code, text = self.run_cli("report", "20261209-000000-none")
        self.assertEqual(code, 1)
        self.assertIn("failed: no result set named", text)
        code, text = self.run_cli("report", "..")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
