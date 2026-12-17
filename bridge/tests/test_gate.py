"""The Update Gate's ledger: what one played game says, and which games on file stand in for a launch. Nothing here
starts a game; the run records are small ones in the shape results.json has."""

import json
import tempfile
import unittest
from pathlib import Path

from runpilot import gate
from tests import fixtures

MARKER = {"files": {"winhttp.dll": "11", "BepInEx/plugins/Owner-ModA/A.dll": "22", "BepInEx/plugins/Owner-ModB/B.dll": "33"},
          "toggles": {}, "runpilot": {"guard": "g1", "dll": "d1", "core": "c1"}, "created": "2026-12-17T01:00:00",
          "packages": {"Owner-ModA": "1.0.0", "Owner-ModB": "1.0.0"}}
PLUGINS = [{"guid": "owner.moda", "name": "ModA", "version": "1.0.0", "file": "plugins\\Owner-ModA\\A.dll"},
           {"guid": "owner.modb", "name": "ModB", "version": "1.0.0", "file": "plugins\\Owner-ModB\\sub\\B.dll"}]


def rec(sig, text="it broke", level="error", **over):
    return dict({"seq": 1, "t": 1.0, "frame": 0, "level": level, "source": "ModA", "plugin": "owner.moda", "sig": sig,
                 "text": text, "stack": None, "repeat": 1}, **over)


def variant(**over):
    """A played run's record: one error while the game started, one in play that came three times."""
    return dict({"variant": "default", "run_id": "20261217-010000-gate-default", "error": None, "manifest": {"seed": 7},
                 "hello": {"plugins": PLUGINS}, "phases": {"play": {"status": "ok", "why": None}}, "events": [],
                 "startup_logs": [rec("hi", "BepInEx 5.4.21.0", "message", source="BepInEx", plugin=None, startup=True),
                                  rec("aa", startup=True)],
                 "logs": [rec("warn", level="warning", boot=True), rec("bb", "in play\nmore of it", t=90.0, repeat=3)],
                 "logs_dropped": 0, "exit": {"reason": "quit-requested", "code": 0}}, **over)


def facts(marker=MARKER, **over):
    return gate.facts(variant(**over), marker, "27247517", 180, "before", "set1", "2026-12-17T01:00:00-05:00")


def row(run, **over):
    return dict(facts(run_id=run), **over)


class FactsTests(unittest.TestCase):
    def test_a_played_game(self):
        found = facts()
        self.assertEqual((found["reached"], found["dropped"], found["build"], found["play"]), ("played", 0, "27247517", 180))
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
                (dict(none, launch_stop=stop, error="the launch failed: steam init failed. Saves ok"), "refused", "steam init"),
                (dict(none, hello={"plugins": PLUGINS}, error="run.start failed: got bazaar"), "run", "got bazaar"),
                ({"phases": {"play": {"status": "error", "why": "the game ended"}}}, "run", "the game ended"),
                ({"phases": {}}, "run", "play"),
                ({"error": "the game ended after its last step"}, "run", "after its last step"),
                ({"startup_logs": []}, "run", "start-up log"),
                ({"logs_dropped": 4}, "played", "4 log records")):
            with self.subTest(over):
                found = facts(**over)
                self.assertEqual(found["reached"], reached)
                self.assertIn(why, found["why"])
                self.assertFalse(gate.complete(found))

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
        self.assertEqual({s: (r["n"], r["text"]) for s, r in found["inplay"].items()}, {"raw:" + long: (2, long)})

    def test_a_mod_that_could_not_start_is_broken_and_not_loaded(self):
        loader = dict(source="BepInEx", plugin=None, startup=True)
        start = [rec("l1", "Loading [ModB 1.0.0]", "info", **loader),
                 rec("e1", "TypeLoadException: a type is gone", stack="BepInEx.Bootstrap.Chainloader.Start ()", plugin=None,
                     source="Unity", startup=True)]
        found = facts(startup_logs=start)
        self.assertEqual((found["broken"], found["loaded"]), (["Owner-ModB"], ["Owner-ModA"]))
        threw = rec("e2", "NullReferenceException", stack="ModA.Plugin.Awake ()", exception=True, startup=True)
        self.assertEqual(facts(startup_logs=[threw])["loaded"], ["Owner-ModA", "Owner-ModB"])       # it threw, but it runs

    def test_a_mod_the_loader_left_out_is_broken_too(self):
        """Its dependency may be one of the mods the lab keeps off. The game doesn't list it then."""
        left_out = rec("e3", "Could not load [Mod C 2.0.0] because it has missing dependencies: kina.interface",
                       source="BepInEx", plugin=None, startup=True)
        marker = dict(MARKER, packages=dict(MARKER["packages"], **{"Other-Mod_C": "2.0.0"}))
        self.assertEqual(facts(marker, startup_logs=[left_out])["broken"], ["Other-Mod_C"])

    def test_the_pack_is_its_files_and_what_is_off(self):
        self.assertEqual(gate.pack_of(MARKER), gate.pack_of(dict(MARKER, created="later", runpilot={"dll": "other"})))
        self.assertEqual(gate.pack_of(MARKER), gate.pack_of(dict(MARKER, files=dict(reversed(MARKER["files"].items())))))
        off = dict(MARKER, toggles={"plugins/Owner-ModA": "off"})
        self.assertNotEqual(gate.pack_of(MARKER), gate.pack_of(off))
        self.assertNotEqual(gate.pack_of(MARKER), gate.pack_of(dict(MARKER, files={"winhttp.dll": "11"})))
        self.assertEqual(facts(off)["off"], ["Owner-ModA"])

    def test_another_runpilot_build_is_another_key(self):
        other = dict(MARKER, runpilot=dict(MARKER["runpilot"], dll="d2"))
        self.assertNotEqual(gate.key(facts(other)), gate.key(facts()))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.P = fixtures.make_world(Path(tmp.name))
        self.P.lab_root.mkdir(parents=True, exist_ok=True)
        self.file = self.P.lab_root / "update-gate.jsonl"

    def test_stand_ins_are_complete_and_have_the_same_key(self):
        a, b, short = row("r1"), row("r2"), row("r3", reached="run")
        self.assertEqual(gate.stand_ins([a, b, short], gate.key(a)), [b, a])
        self.assertEqual(gate.stand_ins([a, b, row("r4")], gate.key(a)), [row("r4"), b])
        self.assertEqual(gate.stand_ins([a, b, row("r4")], gate.key(a), want=3), [row("r4"), b, a])
        for other in ({"build": "1"}, {"play": 10}, {"pack": "x"}, {"runpilot": "x"}, {"dropped": 1}):
            self.assertEqual(gate.stand_ins([a, dict(b, **other)], gate.key(a)), [a], other)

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


if __name__ == "__main__":
    unittest.main()
