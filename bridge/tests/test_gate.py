"""The Update Gate's reckoning: what one played game says, which games on file stand in for a launch, what two sides say
next to each other, and the search for the update that did it. Nothing here starts a game; the run records are small
ones in the shape results.json has."""

import json
import tempfile
import unittest
from pathlib import Path

from runpilot import gate, profiles
from tests import fixtures

MARKER = {"files": {"winhttp.dll": "11", "BepInEx/plugins/Owner-ModA/A.dll": "22",
                    "BepInEx/plugins/Owner-ModB/B.dll": "33"},
          "toggles": {}, "runpilot": {"guard": "g1", "dll": "d1", "core": "c1"}, "created": "2026-12-17T01:00:00",
          "packages": {"Owner-ModA": "1.0.0", "Owner-ModB": "1.0.0"}}
PLUGINS = [{"guid": "owner.moda", "name": "ModA", "version": "1.0.0", "file": "plugins\\Owner-ModA\\A.dll"},
           {"guid": "owner.modb", "name": "ModB", "version": "1.0.0", "file": "plugins\\Owner-ModB\\sub\\B.dll"}]


def rec(sig, text="it broke", level="error", **over):
    return dict({"seq": 1, "t": 1.0, "frame": 0, "level": level, "source": "ModA", "plugin": "owner.moda", "sig": sig,
                 "text": text, "stack": None, "repeat": 1}, **over)


def loading(*names):
    """The loader's lines for these plugins, which it writes before it starts each."""
    return [rec("l%d" % i, "Loading [%s]" % name, "info", source="BepInEx", plugin=None, startup=True)
            for i, name in enumerate(names)]


def variant(**over):
    """A played run's record: one error while the game started, one in play that came three times."""
    return dict({"variant": "default", "run_id": "20261217-010000-gate-default", "error": None, "manifest": {"seed": 7},
                 "hello": {"plugins": PLUGINS}, "phases": {"play": {"status": "ok", "why": None}}, "events": [],
                 "startup_logs": [rec("hi", "BepInEx 5.4.21.0", "message", source="BepInEx", plugin=None, startup=True),
                                  *loading("ModA 1.0.0"), rec("aa", startup=True)],
                 "results": {"autopilot": {"ended": "done", "seconds": 180}},
                 "logs": [rec("warn", level="warning", boot=True), *(dict(r, boot=True) for r in loading("ModB 1.0.0")),
                          rec("bb", "in play\nmore of it", t=90.0, repeat=3)],
                 "logs_dropped": 0, "exit": {"reason": "quit-requested", "code": 0}}, **over)


def facts(marker=MARKER, saves=None, plays="s1", **over):
    return gate.facts(variant(**over), marker, "27247517", 180, "before", "set1", "2026-12-17T01:00:00-05:00",
                      saves=saves, plays=plays)


def row(run, **over):
    return dict(facts(run_id=run), **over)


class FactsTests(unittest.TestCase):
    def test_duplicate_plugins_count_distinct_ids_in_one_start_and_need_a_single_before(self):
        moved = dict(PLUGINS[0], guid="new.moda", file="plugins/New-ModA/ModA.dll")

        def start(*extra):
            return facts(hello={"plugins": [*PLUGINS, *extra]})

        once = start(dict(PLUGINS[0]))
        twice = start(moved)
        self.assertEqual(gate.duplicates([once, once], [once, once]), {})
        self.assertEqual(gate.duplicates([once, twice], [twice, twice]), {})
        self.assertEqual(gate.duplicates([], [twice]), {})
        self.assertEqual(gate.duplicates([once], [twice, twice]), {"Owner-ModA": {"ModA": 2}, "New-ModA": {"ModA": 2}})

    def test_a_played_game(self):
        found = facts()
        self.assertEqual((found["reached"], found["dropped"], found["build"], found["play"]),
                         ("played", 0, "27247517", 180))
        self.assertEqual((found["run"], found["set"], found["side"], found["at"]),
                         ("20261217-010000-gate-default", "set1", "before", "2026-12-17T01:00:00-05:00"))
        self.assertEqual({s: r["n"] for s, r in found["boot"].items()}, {"aa": 1})
        self.assertEqual({s: r["n"] for s, r in found["inplay"].items()}, {"bb": 3})
        self.assertEqual(found["inplay"]["bb"], {"n": 3, "level": "error", "source": "ModA", "plugin": "owner.moda",
                                                 "text": "in play"})
        self.assertEqual((found["loaded"], found["broken"], found["off"]), (["Owner-ModA", "Owner-ModB"], [], []))
        self.assertEqual(found["packages"], {"Owner-ModA": "1.0.0", "Owner-ModB": "1.0.0"})
        self.assertTrue(gate.complete(found))

    def test_missing_data_is_never_complete(self):
        none = {"error": "the launch failed: x", "manifest": None, "hello": None, "logs": [], "startup_logs": [],
                "run_id": None, "phases": {"play": {"status": "not_run", "why": None}}}
        stop = {"runId": "r9", "exit": {"reason": "gone"}}
        for over, reached, why in (
                (none, "refused", "the launch failed: x"),
                (dict(none, launch_stop=stop), "nothing", "the launch failed: x"),
                (dict(none, launch_stop=stop, error="the launch failed: steam init failed. Saves ok"), "refused",
                 "steam init"),
                (dict(none, hello={"plugins": PLUGINS}, error="run.start failed: got bazaar"), "run", "got bazaar"),
                ({"phases": {"play": {"status": "error", "why": "the game ended"}}}, "run", "the game ended"),
                ({"phases": {}}, "run", "play"),
                ({"error": "the game ended after its last step"}, "run", "after its last step"),
                ({"startup_logs": []}, "run", "start-up log"),
                ({"startup_logs": loading("ModB 1.0.0")}, "run", "no line for 1 of 2 mods"),
                ({"hello": {"plugins": []}}, "run", "the game listed no mods"),
                ({"results": {}}, "run", "how long it played"),
                ({"results": {"autopilot": {"ended": "done"}}}, "run", "how long it played"),
                ({"results": {"autopilot": {"ended": "run over", "seconds": 4}}}, "run", "the run was over after 4 s"),
                ({"results": {"autopilot": {"ended": "done", "seconds": 90}}}, "run", "after 90 s"),
                ({"results": {"autopilot": {"ended": "run over", "seconds": 180}}}, "run", "after 180 s"),
                ({"saves": "the save check of run r1 isn't clean"}, "played", "isn't clean"),
                ({"logs_dropped": 4}, "played", "4 log records")):
            with self.subTest(over):
                found = facts(**over)
                self.assertEqual(found["reached"], reached)
                self.assertIn(why, found["why"])
                self.assertFalse(gate.complete(found))

    def test_runpilot_itself_has_no_line_in_the_start_up_log(self):
        """What is read back ends where RunPilot is loaded."""
        own = {"guid": profiles.RUNPILOT_GUID, "name": "RunPilot", "version": "0.2.0", "file": "plugins\\RunPilot\\R.dll"}
        self.assertTrue(gate.complete(facts(hello={"plugins": [*PLUGINS, own]})))

    def test_a_row_that_says_nothing_about_the_saves_is_not_complete(self):
        self.assertTrue(gate.complete(row("r1")))
        self.assertFalse(gate.complete({k: v for k, v in row("r1").items() if k != "saves"}))

    def test_a_launch_without_a_run_of_its_own_still_has_a_name(self):
        none = {"manifest": None, "hello": None, "run_id": None, "error": "the launch failed: x"}
        self.assertEqual(facts(**none)["run"], "set1")
        self.assertEqual(facts(launch_stop={"runId": "r9"}, **none)["run"], "r9")

    def test_an_error_at_start_and_in_play_is_one_error(self):
        """It would be reported twice, and one that floods the log in play only would never count as louder."""
        found = facts(logs=[rec("aa", t=90.0, repeat=400)], events=[{"kind": "run.start", "t": 50.0}])
        self.assertEqual(({s: r["n"] for s, r in found["boot"].items()}, found["inplay"]), ({"aa": 401}, {}))

    def test_an_error_without_a_signature_goes_by_its_first_line(self):
        long = "x" * 900
        found = facts(logs=[rec(None, long + "\nrest", t=9.0), rec(None, long, t=9.0)],
                      events=[{"kind": "run.start", "t": 5.0}])
        self.assertEqual([(r["n"], r["text"]) for r in found["inplay"].values()], [(2, long)])
        self.assertRegex([*found["inplay"]][0], r"^raw:[0-9a-f]{8}$")

    def test_a_mod_that_could_not_start_is_broken_and_not_loaded(self):
        loader = dict(source="BepInEx", plugin=None, startup=True)
        start = [rec("l1", "Loading [ModB 1.0.0]", "info", **loader),
                 rec("e1", "TypeLoadException: a type is gone", stack="BepInEx.Bootstrap.Chainloader.Start ()",
                     plugin=None, source="Unity", startup=True)]
        found = facts(startup_logs=start)
        self.assertEqual((found["broken"], found["loaded"]), (["Owner-ModB"], ["Owner-ModA"]))
        threw = rec("e2", "NullReferenceException", stack="ModA.Plugin.Awake ()", exception=True, startup=True)
        self.assertEqual(facts(startup_logs=[threw])["broken"], [])                 # it threw, but it runs

    def test_a_mod_the_loader_left_out_is_broken_too(self):
        """Its dependency may be one of the mods the lab keeps off. The game doesn't list it then."""
        left_out = rec("e3", "Could not load [Mod C 2.0.0] because it has missing dependencies: kina.interface",
                       source="BepInEx", plugin=None, startup=True)
        marker = dict(MARKER, packages=dict(MARKER["packages"], **{"Other-Mod_C": "2.0.0"}))
        self.assertEqual(facts(marker, startup_logs=[left_out])["broken"], ["Other-Mod_C"])

    def test_the_pack_is_its_files_and_what_is_off(self):
        self.assertEqual(gate.pack_of(MARKER), gate.pack_of(dict(MARKER, created="later", runpilot={"dll": "other"})))
        turned = dict(reversed(MARKER["files"].items()))
        self.assertEqual(gate.pack_of(MARKER), gate.pack_of(dict(MARKER, files=turned)))
        off = dict(MARKER, toggles={"plugins/Owner-ModA": "off"})
        self.assertNotEqual(gate.pack_of(MARKER), gate.pack_of(off))
        self.assertNotEqual(gate.pack_of(MARKER), gate.pack_of(dict(MARKER, files={"winhttp.dll": "11"})))
        self.assertEqual(facts(off)["off"], ["Owner-ModA"])

    def test_another_runpilot_build_is_another_key(self):
        other = dict(MARKER, runpilot=dict(MARKER["runpilot"], dll="d2"))
        self.assertNotEqual(gate.key(facts(other)), gate.key(facts()))

    def test_a_run_that_played_something_else_is_another_key(self):
        self.assertNotEqual(gate.key(facts(plays="s2")), gate.key(facts()))
        self.assertEqual(gate.plays_of({"run": {"seed": 7}}), gate.plays_of({"run": {"seed": 7}}))
        self.assertNotEqual(gate.plays_of({"run": {"seed": 7}}), gate.plays_of({"run": {"seed": 8}}))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.P = fixtures.make_world(Path(tmp.name))
        self.P.lab_root.mkdir(parents=True, exist_ok=True)
        self.file = self.P.lab_root / "update-gate.jsonl"

    def test_stand_ins_are_complete_and_have_the_same_key(self):
        a, b, short = row("r1"), row("r2"), row("r3", reached="refused")
        self.assertEqual(gate.stand_ins([a, b, short], gate.key(a)), [b, a])
        self.assertEqual(gate.stand_ins([a, b, row("r4")], gate.key(a)), [row("r4"), b])
        self.assertEqual(gate.stand_ins([a, b, row("r4")], gate.key(a), want=3), [row("r4"), b, a])
        for other in ({"build": "1"}, {"play": 10}, {"pack": "x"}, {"runpilot": "x"}, {"plays": "x"}):
            self.assertEqual(gate.stand_ins([a, dict(b, **other)], gate.key(a)), [a], other)

    def test_a_short_search_never_looks_past_an_unfinished_start_of_either_length(self):
        full, short = row("r1"), row("r2", play=10, plays="short")
        for early, latest in ((full, short), (short, full)):
            rows = [early, dict(latest, reached="timeout")]
            self.assertEqual(gate.stand_ins(rows, gate.key(short), also=gate.key(full)), [])
        self.assertEqual(gate.stand_ins([short], gate.key(full)), [])

    def test_nothing_from_before_a_run_that_did_not_finish_stands_in(self):
        """One crash in two starts would be gone with the next call otherwise."""
        a, b, c = row("r1"), row("r2"), row("r4")
        for over in ({"reached": "nothing"}, {"reached": "run"}, {"dropped": 1}, {"saves": "not clean"}):
            with self.subTest(over):
                bad = row("r3", **over)
                self.assertEqual(gate.stand_ins([a, b, bad, c], gate.key(a)), [c])
                self.assertEqual(gate.unfinished([a, bad, c, row("r5", reached="refused")], gate.key(a)), [bad])
                self.assertEqual(gate.stand_ins([a, b, dict(bad, pack="x"), c], gate.key(a)), [c, b])

    def test_a_row_goes_on_file_once(self):
        self.assertEqual(gate.rows(self.P), [])
        for found in (row("r1"), row("r2"), row("r1", side="after")):
            gate.record(self.P, found)
        self.assertEqual(gate.rows(self.P), [row("r1"), row("r2")])
        self.assertEqual(gate.key(gate.rows(self.P)[0]), gate.key(row("r1")))

    def test_a_torn_last_line_is_skipped(self):
        """A PC that goes off in the middle of a write leaves half a line. The next row must not be glued to it."""
        gate.record(self.P, row("r1"))
        with open(self.file, "ab") as f:
            f.write(json.dumps(row("r2")).encode("utf-8")[:80])
        self.assertEqual([r["run"] for r in gate.rows(self.P)], ["r1"])
        gate.record(self.P, row("r3"))
        self.assertEqual([r["run"] for r in gate.rows(self.P)], ["r1", "r3"])

    def test_the_ignore_list(self):
        self.assertEqual(gate.ignored(self.P), {})
        gate.ignore(self.P, "aa11", "harmless: the mod says so itself", "2026-12-17")
        file = self.P.lab_root / "update-gate-ignore.txt"
        self.assertEqual(file.read_text("utf-8"), "aa11  2026-12-17  harmless: the mod says so itself\n")
        file.write_text("# mine\n\n" + file.read_text("utf-8") + "torn\nbb22  2026-12-01  old", "utf-8")
        gate.ignore(self.P, "bb22", "still there\nin two lines", "2026-12-18")
        self.assertEqual(gate.ignored(self.P), {"aa11": "harmless: the mod says so itself", "torn": "",
                                                "bb22": "still there in two lines"})
        self.assertTrue(file.read_text("utf-8").startswith("# mine\n\naa11"))


def err(n=1, text="it broke"):
    return {"n": n, "level": "error", "source": "ModA", "plugin": "owner.moda", "text": text}


class CompareTests(unittest.TestCase):
    def test_new_needs_two_after_runs_and_no_before_run(self):
        before = [row("b1"), row("b2", inplay={"dd": err()})]
        after = [row("a1", boot={"cc": err()}, inplay={"dd": err(), "ee": err()}), row("a2", boot={"cc": err(4)})]
        c = gate.compare(before, after)
        self.assertEqual(([*c.new], [*c.once], c.new["cc"]["where"], c.new["cc"]["runs"], c.new["cc"]["n"]),
                         (["cc"], ["ee"], "boot", 2, 4))
        self.assertEqual((c.once["ee"]["where"], c.once["ee"]["text"], [*c.gone]), ("inplay", "it broke", ["aa"]))
        self.assertTrue(gate.broke(c))

    def test_an_error_that_is_not_always_at_the_start_needs_the_whole_play(self):
        c = gate.compare([row("b1"), row("b2")], [row("a1", boot={"cc": err()}), row("a2", inplay={"cc": err()})])
        self.assertEqual(c.new["cc"]["where"], "inplay")

    def test_one_sighting_decides_nothing(self):
        self.assertFalse(gate.broke(gate.compare([row("b1"), row("b2")], [row("a1", inplay={"ee": err()}), row("a2")])))

    def test_an_error_that_loops_now_is_louder(self):
        before = [row("b1", inplay={"dd": err(9)}), row("b2", inplay={"dd": err(3)})]

        def after(*counts):
            return [row("a%d" % i, inplay={"dd": err(n)}) for i, n in enumerate(counts)]
        c = gate.compare(before, after(4000, 120))
        self.assertEqual(([*c.louder], [*c.new], [*c.once]), (["dd"], [], []))
        for counts, once in (((99, 99), []), ((4000, 9), ["dd"])):     # under a hundred lines, and loud in one run only
            c = gate.compare(before, after(*counts))
            self.assertEqual((gate.broke(c), [*c.once]), (False, once), counts)
        noisy = [row("b%d" % i, inplay={"dd": err(50)}) for i in range(2)]
        self.assertEqual([[*gate.compare(noisy, after(n, n)).louder] for n in (300, 500)], [[], ["dd"]])

    def test_a_mod_that_stops_loading_without_a_word_is_lost(self):
        after = [row("a1", loaded=["Owner-ModA"]), row("a2", loaded=["Owner-ModA"])]
        self.assertEqual(gate.compare([row("b1"), row("b2")], after).lost, ["Owner-ModB"])
        self.assertEqual(gate.compare([row("b1"), row("b2", loaded=[])], after).lost, [])
        self.assertEqual(gate.compare([row("b1"), row("b2")], [after[0], row("a2")]).lost, [])
        unseen = row("b2", loaded=[], reached="refused")                                # no game, so no list of plugins
        self.assertEqual(gate.compare([row("b1"), unseen], after).lost, ["Owner-ModB"])
        none = [row("a%d" % i, loaded=[], reached="refused") for i in range(2)]
        self.assertFalse(gate.broke(gate.compare([row("b1"), row("b2")], none)))

    def test_an_ignored_signature_is_counted_and_never_decides(self):
        c = gate.compare([row("b1"), row("b2")], [row("a", boot={"cc": err()})] * 2, ignore={"cc"})
        self.assertEqual((c.ignored, gate.broke(c)), (["cc"], False))

    def test_shown_in_finds_the_same_break_in_one_more_run(self):
        before = [row("b%d" % i, inplay={"bb": err(), "dd": err(9)}) for i in range(2)]
        for after, same, other, what in (
                ({"boot": {"cc": err()}}, {"boot": {"cc": err()}}, {"boot": {"xx": err()}}, "cc"),
                ({"boot": {"cc": err()}}, {"inplay": {"cc": err()}}, {}, "cc"),
                ({"inplay": {"dd": err(500)}}, {"inplay": {"dd": err(101)}}, {"inplay": {"dd": err(99)}}, "dd"),
                ({"loaded": ["Owner-ModA"]}, {"loaded": ["Owner-ModA"]}, {}, "Owner-ModB"),
                ({"loaded": ["Owner-ModA"]}, {"loaded": ["Owner-ModA"]}, {"loaded": [], "reached": "refused"}, "Owner-ModB"),
                ({"loaded": [], "reached": "nothing"}, {"reached": "nothing"}, {"reached": "refused"}, gate.NO_START)):
            with self.subTest(after):
                c = gate.compare(before, [row("a%d" % i, **after) for i in range(2)])
                self.assertTrue(gate.broke(c))
                self.assertEqual([gate.shown_in(c, row("s", **over)) for over in (same, other)], [[what], []])

    def test_a_mod_that_the_lab_has_off_shows_no_break_by_not_loading(self):
        one = {"loaded": ["Owner-ModA"]}
        c = gate.compare([row("b1"), row("b2")], [row("a1", **one), row("a2", **one)])
        self.assertEqual([gate.shown_in(c, row("s", off=off, **one)) for off in ([], ["Owner-ModB"])], [["Owner-ModB"], []])


class LastBuildTests(unittest.TestCase):
    def asked(self, *given):
        found = [row("r%d" % i, **dict({"pack": "p", "play": 180}, **over)) for i, over in enumerate(given)]
        return [r["run"] for r in gate.last_build(found, "p", "3", 180, "s1")]

    def test_the_last_other_build_with_two_whole_runs_of_the_same_game(self):
        old, newer = {"build": "1"}, {"build": "2"}
        for name, given, runs in (
                ("the newest side", (old, old, newer, newer), ["r3", "r2"]),
                ("one run is no side", (old, old, newer), ["r1", "r0"]),
                ("this build is not the last one", (old, old, {"build": "3"}, {"build": "3"}), ["r1", "r0"]),
                ("a run that ended early", (old, dict(old, reached="run")), []),
                ("another pack", (dict(old, pack="q"), dict(old, pack="q")), []),
                ("another time played", (dict(old, play=10), dict(old, play=10)), []),
                ("another route", (dict(old, plays="x"), dict(old, plays="x")), []),
                ("a crash since: that build can't be played again", (old, old, dict(old, reached="nothing")), ["r1", "r0"]),
                ("an unknown build", ({"build": None}, {"build": None}), []),
                ("nothing", (), [])):
            with self.subTest(name):
                self.assertEqual(self.asked(*given), runs)


class JudgeTests(unittest.TestCase):
    ONE = {"Owner-ModA": ("1.0.0", "1.1.0")}
    TWO = dict(ONE, **{"Owner-ModB": ("1.0.0", "1.1.0")})

    def judged(self, before=({}, {}), after=({}, {}), updates=ONE, off=(), untakeable=None, plugged=()):
        before, after = ([row("%s%d" % (side, i), **over) for i, over in enumerate(rows)]
                         for side, rows in (("b", before), ("a", after)))
        changes = gate.Changes(updates, {}, untakeable or {}, [])
        return gate.judge(before, after, gate.compare(before, after), changes, off, plugged)

    def test_verdicts(self):
        nothing = {"reached": "nothing", "why": "the game exited", "loaded": [], "boot": {}, "inplay": {}}
        refused = dict(nothing, reached="refused", why="the launch failed: Steam isn't running")
        early = {"reached": "run", "why": "the game ended in the middle"}
        new, broken = {"boot": {"cc": err()}}, {"broken": ["Owner-ModA"], "loaded": ["Owner-ModB"]}
        asleep = "it doesn't start in the lab, with or without the update"
        unseen, unlisted = "the game doesn't load it, with or without the update", {"loaded": ["Owner-ModB"]}
        patchy = "the game didn't load it in every run with the update"
        for name, given, word, why, untested in (
                ("no break", {}, "clear", "2 starts and 6 minutes", {}),
                ("a new error", {"after": (new, new)}, "hold", "1 new error", {}),
                ("a dead start", {"after": (nothing, nothing)}, "hold", "doesn't start with these updates", {}),
                ("refused", {"after": (refused, refused)}, "not tested", "Steam isn't running", {}),
                ("one of two", {"after": ({}, nothing)}, "not tested", "only 1 of 2 runs", {}),
                ("half a before side", {"before": ({}, early)}, "not tested", "without the updates", {}),
                ("no before side", {"before": ()}, "not tested", "without the updates", {}),
                ("a third run that ended early", {"after": ({}, {}, early)}, "not tested", "ended in the middle", {}),
                ("dropped", {"after": ({}, {"dropped": 4, "why": "4 were dropped"})}, "not tested", "--play", {}),
                ("a game update", {"after": ({"build": "2"}, {"build": "2"})}, "not tested", "game was updated", {}),
                ("a build of ours", {"after": ({"runpilot": "x"},) * 2}, "not tested", "RunPilot's build changed", {}),
                ("off", {"off": ["Owner-ModA"]}, "not tested", "no update", {"Owner-ModA": "the lab keeps it off"}),
                ("off, and so nothing was played", {"before": (), "after": (), "off": ["Owner-ModA"]}, "not tested",
                 "no update", {"Owner-ModA": "the lab keeps it off"}),
                ("broken anyway", {"before": (broken, broken), "after": (broken, broken)}, "not tested", "no update",
                 {"Owner-ModA": asleep}),
                ("one broken of two", {"before": (broken, broken), "after": (broken, broken), "updates": self.TWO},
                 "clear", "", {"Owner-ModA": asleep}),
                ("an update mends it", {"before": (broken, broken)}, "clear", "", {}),
                ("never loaded", {"before": (unlisted,) * 2, "after": (unlisted,) * 2, "plugged": ["Owner-ModA"]},
                 "not tested", "no update", {"Owner-ModA": unseen}),
                ("never loaded, one of two", {"before": (unlisted,) * 2, "after": (unlisted,) * 2, "updates": self.TWO,
                                              "plugged": [*self.TWO]}, "clear", "", {"Owner-ModA": unseen}),
                ("a library has no plugin to load", {"before": (unlisted,) * 2, "after": (unlisted,) * 2}, "clear", "", {}),
                ("not loaded any more, and once so before the update", {"before": ({}, {}, unlisted), "after": (unlisted,) * 2,
                                                                        "plugged": ["Owner-ModA"]},
                 "not tested", "no update", {"Owner-ModA": patchy}),
                ("loaded in one run of two", {"after": ({}, unlisted), "plugged": ["Owner-ModA"]}, "not tested", "no update",
                 {"Owner-ModA": patchy}),
                ("loaded in one run of two, one of two", {"after": ({}, unlisted), "plugged": [*self.TWO],
                                                          "updates": self.TWO}, "clear", "", {"Owner-ModA": patchy}),
                ("loaded in one run of two, and it breaks", {"after": (new, dict(unlisted, **new)),
                                                             "plugged": ["Owner-ModA"]},
                 "hold", "1 new error", {"Owner-ModA": patchy}),
                ("lost", {"after": (unlisted,) * 2, "plugged": ["Owner-ModA"]}, "hold", "Owner-ModA no longer loads", {}),
                ("loaded since the update", {"before": (unlisted,) * 2, "plugged": ["Owner-ModA"]}, "clear", "", {}),
                ("a game that never came up lists nothing", {"before": (unlisted,) * 2, "after": (nothing, nothing),
                                                             "plugged": ["Owner-ModA"]},
                 "hold", "doesn't start", {}),
                ("a dirty save check", {"after": ({}, {"saves": "not clean", "why": "not clean"})}, "not tested",
                 "not clean", {}),
                ("a break and half a side", {"after": (new, dict(early, **new))}, "hold", "1 new error", {}),
                ("a break of nobody's", {"after": (new, new), "off": ["Owner-ModA"]}, "not tested", "no update",
                 {"Owner-ModA": "the lab keeps it off"})):
            with self.subTest(name):
                found = self.judged(**given)
                self.assertEqual((found["word"], found["untested"]), (word, untested))
                self.assertIn(why, found["why"])

    def test_what_cannot_be_taken_is_untested_too(self):
        why = {"b-BepInExPack": "it has no folder of its own"}
        found = self.judged(untakeable=why)
        self.assertEqual((found["word"], found["untested"]), ("clear", why))

    def test_an_error_names_the_mods_whose_name_it_has(self):
        packages = ["Owner-ModA", "RiskofThunder-R2API_Core", "Owner-UI", "Some-Other"]
        for over, names in (({"plugin": "com.owner.ModA", "source": "x"}, ["Owner-ModA"]),
                            ({"plugin": None, "source": "R2API Core"}, ["RiskofThunder-R2API_Core"]),
                            ({"plugin": None, "source": "x", "text": "Mod A: no UI"}, ["Owner-ModA"]),
                            ({"plugin": None, "source": None, "text": "it broke"}, [])):
            with self.subTest(over):
                self.assertEqual(gate.named(dict(err(), **over), packages), names)


def mod(name, version, enabled=True, deps=()):
    return profiles.Mod(name, version, enabled, [*deps])


def everywhere(name):
    return True


class ChangesTests(unittest.TestCase):
    def test_newer_versions_are_updates_and_the_rest_is_named(self):
        main = [mod("O-A", "1.9.0"), mod("O-B", "2.0.0"), mod("O-C", "1.0.0"), mod("O-D", "1.0.0"),
                mod("b-BepInExPack", "5.4.0"), mod("O-Same", "1.0.0")]
        new = [mod("O-A", "1.10.0"), mod("O-B", "1.0.0"), mod("O-C", "1.1.0", enabled=False), mod("O-X", "1.0.0"),
               mod("b-BepInExPack", "5.5.0"), mod("O-Same", "1.0.0")]
        c = gate.changes(main, new, lambda name: name != "b-BepInExPack")
        self.assertEqual((c.updates, c.added, [*c.untakeable]),
                         ({"O-A": ("1.9.0", "1.10.0")}, {}, ["b-BepInExPack"]))
        self.assertEqual([next(n for n in ("O-B", "O-C", "O-D", "O-X") if n in note) for note in c.notes],
                         ["O-B", "O-C", "O-D", "O-X"])          # older, disabled, missing, extra

    def test_what_the_lab_never_holds_is_no_update(self):
        gui = "RiskofThunder-BepInEx_GUI"
        c = gate.changes([mod(gui, "3.0.2")], [mod(gui, "3.0.3")], everywhere)
        self.assertEqual(c, gate.Changes({}, {}, {}, []))

    def test_a_mod_that_is_off_stays_off(self):
        main = [mod("O-Off", "1.0.0", enabled=False), mod("O-A", "1.0.0")]
        c = gate.changes(main, [mod("O-Off", "1.1.0"), mod("O-A", "1.0.0")], everywhere)
        self.assertEqual((c.updates, c.added, len(c.notes)), ({}, {}, 1))
        c = gate.changes(main, [mod("O-Off", "1.1.0"), mod("O-A", "1.1.0", deps=["O-Off-1.1.0"])], everywhere)
        self.assertEqual((c.updates, c.added, c.notes), ({"O-A": ("1.0.0", "1.1.0")}, {"O-Off": "1.1.0"}, []))

    def test_a_new_dependency_goes_with_the_update_that_needs_it(self):
        main = [mod("O-A", "1.0.0"), mod("O-B", "1.0.0")]
        new = [mod("O-Lib", "1.0.0", deps=["O-Deep-1.0.0"]), mod("O-Deep", "1.0.0"),
               mod("O-A", "1.1.0", deps=["O-Lib-1.0.0"]), mod("O-B", "1.1.0")]
        c = gate.changes(main, new, everywhere)
        self.assertEqual(c.added, {"O-Lib": "1.0.0", "O-Deep": "1.0.0"})
        self.assertEqual(gate.groups(c, main, new), [("O-A", "O-Lib", "O-Deep"), ("O-B",)])

    def test_an_update_that_lists_an_older_dependency_stays_apart(self):
        main = [mod("O-Lib", "1.0.0"), mod("O-A", "1.0.0"), mod("O-B", "1.0.0")]
        new = [mod("O-Lib", "2.0.0"), mod("O-A", "1.1.0", deps=["O-Lib-1.0.0"]),
               mod("O-B", "1.1.0", deps=["O-Lib-2.0.0"])]
        c = gate.changes(main, new, everywhere)
        self.assertEqual(gate.groups(c, main, new), [("O-Lib", "O-B"), ("O-A",)])


class SplitTests(unittest.TestCase):
    def world(self, *bad, spent_at=None):
        """A shows() for split: a set breaks when it holds every letter of one of bad. asked has the sets in order."""
        self.asked = []

        def shows(some):
            some = [*some]
            self.assertNotIn(some, self.asked, "a set was played twice")
            if spent_at == len(self.asked) + 1:
                raise gate.Spent()
            self.asked.append(some)
            return any(set(b) <= set(some) for b in bad)
        return shows

    def test_one_of_two(self):
        for bad, good in ("AB", "BA"):
            self.assertEqual(gate.split("AB", self.world(bad)), gate.Split([[bad]], [good], True, False))
            self.assertEqual(len(self.asked), 2)

    def test_one_of_sixteen(self):
        every = "ABCDEFGHIJKLMNOP"
        for bad in every:
            found = gate.split(every, self.world(bad))
            self.assertEqual(found, gate.Split([[bad]], [x for x in every if x != bad], True, False))
            self.assertLessEqual(len(self.asked), 9)

    def test_one_alone_needs_no_launch(self):
        self.assertEqual((gate.split("A", self.world("A")), self.asked), (gate.Split([["A"]], [], True, False), []))

    def test_two_culprits(self):
        self.assertEqual(gate.split("ABCD", self.world("A", "D")), gate.Split([["A"], ["D"]], ["B", "C"], True, False))

    def test_two_that_only_break_together(self):
        self.assertEqual(gate.split("AB", self.world("AB")), gate.Split([["A", "B"]], [], True, False))

    def test_gate_search_shrinks_a_break_that_needs_both_halves(self):
        self.assertEqual(gate.split("ABCD", self.world("AD")), gate.Split([["A", "D"]], ["B", "C"], True, False))
        short = gate.split("ABCD", self.world("AD", spent_at=5))
        self.assertEqual(short, gate.Split([["A", "C", "D"]], ["B"], False, True))

    def test_gate_search_rechecks_a_tie_when_a_member_can_be_played_alone(self):
        def shows(some):
            if ("A" in some) != ("C" in some):
                return None
            return "B" in some

        def tied(parts, *halves):
            return [["A", "B", "C"], ["D"]]

        self.assertEqual(gate.split("ABCD", shows, tied), gate.Split([["B"]], ["A", "C", "D"], True, False))

    def test_a_set_that_says_nothing(self):
        """None is no answer: it doesn't clear a half, and two halves without a yes aren't called a break of both."""
        for every, answers, found in (
                ("AB", {"A": None, "B": True}, ([["B"]], ["A"], True, False)),
                ("AB", {"A": None, "B": False}, ([["A", "B"]], [], False, True)),
                ("AB", {"A": False, "B": None}, ([["A", "B"]], [], False, True)),
                ("ABCD", {"AB": True, "A": None, "B": None}, ([["A", "B"]], ["C", "D"], False, True)),
                ("ABCD", {"AB": None, "CD": True, "C": True, "ABD": False}, ([["C"]], ["A", "B", "D"], True, False))):
            with self.subTest(answers):
                self.assertEqual(gate.split(every, lambda some: answers["".join(some)]), gate.Split(*found))

    def test_groups_that_are_tied_are_looked_at_as_one(self):
        """A and C can't be played apart, and they were in different halves."""
        def tie(parts, *halves):
            self.assertEqual(halves, (["A", "B"], ["C", "D"]))
            return [["A", "C"], ["B"], ["D"]]
        for bad, held, left, tied in (("AC", [["A", "C"]], ["B", "D"], [["A", "C"]]), ("D", [["D"]], ["A", "B", "C"], [])):
            def shows(some):
                return None if ("A" in some) != ("C" in some) else {*bad} <= {*some}
            with self.subTest(bad):
                self.assertEqual(gate.split("ABCD", shows, tie), gate.Split(held, left, True, False, tied))

    def test_no_launch_left(self):
        self.assertEqual(gate.split("ABCDEFGH", self.world("C", spent_at=3)),
                         gate.Split([["A", "B", "C", "D"]], ["E", "F", "G", "H"], False, True))
        self.assertEqual(gate.split("AB", self.world("A", spent_at=2)), gate.Split([["A"]], ["B"], False, False))


if __name__ == "__main__":
    unittest.main()
