"""Checks (plan Task 25): grading a variant's recorded logs, events, samples and stop record into rows with
evidence, comparing two variants' manifests, and grading a whole result set."""

import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from runpilot import checks, rounds, scenario

MANIFEST = {"runId": "r1", "level": "L1", "seed": 4242, "runSeedRead": 4242,
            "game": {"version": "1.5.1", "buildId": "1"}, "profile": {"name": "demo", "pluginsHash": "aa"},
            "plugins": ["com.rune580.riskofoptions@2.8.2", "com.Some.Mod@1.1.38"], "survivor": "TreebotBody",
            "stage": "golemplains", "rules": {"Difficulty": "Easy"}, "god": "master",
            "applied": [{"what": "seed", "want": 4242, "got": 4242, "ok": True}]}
REG = {"added": [], "changed": [], "removed": [], "lastWriteChanged": False, "unityKeyAppeared": False,
       "deviceId": "unchanged",
       "early": {"added": [], "changed": [], "removed": [], "lastWriteChanged": False}}
STOP = {"runId": "r1", "exit": {"reason": "quit-requested", "code": 0},
        "diff": {"changed": [], "added": [], "removed": [], "steam": [], "guard": [], "registry": REG},
        "registry": REG, "steam": [], "focus": [], "logs": {"watch": True}}
MARK = {"name": "respawn-a", "seq": 40, "t": 100.0, "eventCursor": 40, "logCursor": 7}
HOOK = "On_TreebotFlower2RootPulse"


def L(text, t=10.0, level="info", source="Unity Log", plugin=None, stack="", repeat=1, startup=False):
    rec = {"seq": 1, "t": t, "level": level, "source": source, "plugin": plugin, "text": text, "stack": stack,
           "repeat": repeat}
    if startup:
        rec["startup"] = True
    return rec


def E(kind, t=10.0, seq=1, source=None, **data):
    rec = {"seq": seq, "t": t, "kind": kind, "data": data}
    if source:
        rec["source"] = source
    return rec


def S(target, members, field="hp"):
    return {"id": "sample", "phase": "main", "targets": [target], "fields": [field],
            "result": {"series": {target: {m: {field: pts} for m, pts in members.items()}}, "points": 1}}


def V(variant="patch-on", **kw):
    v = rounds.blank(variant, 1, ["main"])
    v["phases"]["main"]["status"] = "ok"
    v.update(run_id="r1", manifest=copy.deepcopy(MANIFEST), stop=copy.deepcopy(STOP), exit=dict(STOP["exit"]),
             markers=[dict(MARK)])
    v.update(kw)
    return v


def ev(check_kind, vr, /, **args):
    return checks.evaluate({"kind": check_kind, "args": args}, vr)


class LogTests(unittest.TestCase):
    def test_text_pass_and_fail(self):
        vr = V(logs=[L("Ancient thing found (1.1.38)")])
        row = ev("log", vr, text="found (1.1.38)")
        self.assertEqual(row.status, "PASS")
        self.assertIn("Ancient thing found (1.1.38)", row.evidence[0])
        self.assertEqual(ev("log", vr, text="never said").status, "FAIL")

    def test_pattern_and_level_and_plugin(self):
        vr = V(logs=[L("NullReferenceException: x", level="error", plugin="com.Some.Mod"), L("fine")])
        self.assertEqual(ev("log", vr, pattern=r"Null\w+Exception", level="ERROR", plugin="COM.some.mod").status, "PASS")
        self.assertEqual(ev("log", vr, pattern=r"Null\w+Exception", level="warning").status, "FAIL")
        self.assertEqual(ev("log", vr, level="error", max=0).status, "FAIL")
        self.assertEqual(ev("log", vr, level="fatal", max=0).status, "PASS")

    def test_counts_include_repeat(self):
        vr = V(logs=[L("boom", repeat=3)])
        self.assertEqual(ev("log", vr, text="boom", min=3).status, "PASS")
        self.assertEqual(ev("log", vr, text="boom", max=2).status, "FAIL")
        self.assertEqual(ev("log", vr, text="boom", min=4).status, "FAIL")

    def test_contains_any(self):
        vr = V(logs=[L("x", stack="at A.On_Enter ()")])
        self.assertEqual(ev("log", vr, contains_any=["On_Pulse", "On_Enter"]).status, "PASS")
        self.assertEqual(ev("log", vr, contains_any=["On_Pulse", "On_Enter"], max=0).status, "FAIL")
        self.assertEqual(ev("log", vr, contains_any=["On_Pulse"]).status, "FAIL")

    def test_after_reads_live_records_from_the_marker(self):
        vr = V(logs=[L("early", t=99.0), L("late", t=100.5)], startup_logs=[L("early", startup=True)])
        self.assertEqual(ev("log", vr, text="late", after="respawn-a").status, "PASS")
        self.assertEqual(ev("log", vr, text="early", after="respawn-a").status, "FAIL")

    def test_log_startup_phase_reads_startup_records(self):
        vr = V(startup_logs=[L("Settings: A=True", startup=True)], logs=[L("live only")])
        self.assertEqual(ev("log", vr, text="Settings: A=True", phase="startup").status, "PASS")
        self.assertEqual(ev("log", vr, text="live only", phase="startup").status, "FAIL")

    def test_none_of_sees_startup_records(self):
        vr = V(startup_logs=[L("REX flower: not applied: the hook is missing", startup=True)], logs=[L("fine")])
        row = ev("log", vr, none_of=["not applied", "already applied"])
        self.assertEqual(row.status, "FAIL")
        self.assertIn("not applied", " ".join(row.evidence))
        self.assertEqual(ev("log", V(startup_logs=[L("ok", startup=True)], logs=[L("fine")]),
                            none_of=["not applied", "already applied"]).status, "PASS")

    def test_source_check_counts_that_source_only(self):
        other = [L("a", source="BepInEx", startup=True), L("b", source="Unity Log", startup=True)]
        args = {"source": "AncientScepter Unofficial Patch", "phase": "startup", "max": 0}
        self.assertEqual(ev("log", V(startup_logs=other), **args).status, "PASS")
        mine = other + [L("hello", source="ancientscepter unofficial patch", startup=True)]
        self.assertEqual(ev("log", V(startup_logs=mine), **args).status, "FAIL")

    def test_contains_searches_stack(self):
        vr = V(logs=[L("MissingReferenceException: The object of type 'CharacterBody' has been destroyed",
                       level="error", stack="at Mod.Thing.%s (orig, self)" % HOOK)])
        self.assertEqual(ev("log", vr, contains=HOOK).status, "PASS")
        self.assertEqual(ev("log", vr, text=HOOK).status, "PASS")

    def test_missing_data_is_fail_not_skip(self):
        row = ev("log", V(logs=[L("x")]), text="x", after="no-such-mark")
        self.assertEqual(row.status, "FAIL")
        self.assertIn("no data: no marker named no-such-mark", row.evidence[0])
        row = ev("log", V(logs=[]), text="x", after="respawn-a", max=0)        # a marker, but no live records
        self.assertEqual((row.status, row.evidence), ("FAIL", ["no data: no live log records were read"]))
        row = ev("log", V(), source="Some Patch", phase="startup", max=0)      # nothing was read at all
        self.assertEqual(row.status, "FAIL")
        self.assertIn("no data", row.evidence[0])
        row = ev("series", V(), of="group-a.hp", expect="never")
        self.assertEqual(row.status, "FAIL")
        self.assertIn("no data: no samples of group-a.hp", row.evidence[0])

    def test_dropped_logs_are_no_data(self):
        vr = V(logs=[L("fine", t=101.0)], startup_logs=[L("boot", startup=True)], logs_dropped=4)
        want = "no data: 4 log records were dropped by the game"
        for args in (dict(text="boom", max=0), dict(none_of=["boom"]), dict(text="boom", after="respawn-a", max=0),
                     dict(text="boom", phase="startup", max=0), dict(text="boom", min=1), dict(text="fine", max=1)):
            row = ev("log", vr, **args)
            self.assertEqual((row.status, row.evidence[0]), ("FAIL", want), args)
        self.assertEqual(ev("log", vr, text="fine", min=1).status, "PASS")
        bad = ev("log", vr, text="fine", max=0)
        self.assertEqual(bad.status, "FAIL")
        self.assertNotIn("no data", bad.evidence[0])
        one = ev("log", V(logs=[L("fine")], logs_dropped=1), text="boom", max=0)
        self.assertEqual(one.evidence[0], "no data: 1 log record was dropped by the game")


class EventTests(unittest.TestCase):
    def test_kind_and_match(self):
        vr = V(events=[E("state.entered", state="EntityStates.X.Flower"), E("run.start")])
        self.assertEqual(ev("event", vr, kind="state.entered", match={"state": "Flower"}).status, "PASS")
        self.assertEqual(ev("event", vr, kind="state.entered", match={"state": "Other"}).status, "FAIL")
        self.assertEqual(ev("event", vr, kind="run.start", max=0).status, "FAIL")
        self.assertEqual(ev("event", vr, kind="run.end", max=0).status, "PASS")

    def test_after_and_within(self):
        vr = V(events=[E("character.death", t=99.0), E("character.death", t=103.0)])
        self.assertEqual(ev("event", vr, kind="character.death", after="respawn-a", min=1, max=1).status, "PASS")
        self.assertEqual(ev("event", vr, kind="character.death", after="respawn-a", within_s=2).status, "FAIL")
        self.assertEqual(ev("event", vr, kind="character.death", after="respawn-a", within_s=4).status, "PASS")
        self.assertIn("no data", ev("event", vr, kind="character.death", after="nope").evidence[0])

    def test_absent_event_stream_is_not_proof(self):
        check = {"kind": "event", "args": {"kind": "run.gameover", "max": 0}}
        observed = {"events": [{"kind": "stage.start", "t": 2.0}]}
        self.assertEqual(checks.evaluate(check, observed).status, "PASS")
        for vr in ({}, {"events": []}, {"events": [dict(E("game.ready"), boot=True)]},
                   {"events": [E("harness.focus_stolen", source="watch")]}):
            row = checks.evaluate(check, vr)
            self.assertEqual(row.status, "FAIL", vr)
            self.assertIn("no data", row.evidence[0])

    def test_dropped_events_are_no_data(self):
        want = "no data: 3 events were dropped by the game"
        empty = V(events=[], events_dropped=3)
        for args in (dict(kind="run.gameover", max=0), dict(kind="state.entered", min=1)):
            row = ev("event", empty, **args)
            self.assertEqual((row.status, row.evidence[0]), ("FAIL", want), args)
        one = ev("event", V(events=[], events_dropped=1), kind="run.gameover", max=0)
        self.assertEqual(one.evidence[0], "no data: 1 event was dropped by the game")
        seen = V(events=[E("run.gameover", t=103.0)], events_dropped=3)
        self.assertEqual(ev("event", seen, kind="run.gameover", min=1).status, "PASS")
        self.assertEqual(ev("event", seen, kind="run.gameover", min=1, max=2).evidence[0], want)
        bad = ev("event", seen, kind="run.gameover", max=0)
        self.assertEqual(bad.status, "FAIL")
        self.assertNotIn("no data", bad.evidence[0])
        # Without after:, within_s anchors on the earliest non-boot event, which a dropped event can shift.
        for args in (dict(kind="run.gameover", within_s=5, min=1), dict(kind="run.gameover", within_s=5, max=0)):
            row = ev("event", seen, **args)
            self.assertEqual((row.status, row.evidence[0]), ("FAIL", want), args)
        self.assertEqual(ev("event", seen, kind="run.gameover", after="respawn-a", within_s=5, min=1).status, "PASS")
        self.assertEqual(ev("event", seen, kind="run.gameover", after="respawn-a", within_s=5, max=1).evidence[0], want)
        bad = ev("event", seen, kind="run.gameover", after="respawn-a", within_s=5, max=0)
        self.assertEqual(bad.status, "FAIL")
        self.assertNotIn("no data", bad.evidence[0])


class SeriesTests(unittest.TestCase):
    def test_never(self):
        zero = V(samples=[S("group-a", {"Lem#1": [[100.0, 0], [101.0, 0]], "Lem#2": [[100.0, 0]]}, "buffs.bdEntangle")])
        self.assertEqual(ev("series", zero, of="group-a.buffs.bdEntangle", after="respawn-a", expect="never").status, "PASS")
        some = V(samples=[S("group-a", {"Lem#1": [[100.0, 0], [101.0, 1]]}, "buffs.bdEntangle")])
        row = ev("series", some, of="group-a.buffs.bdEntangle", after="respawn-a", expect="never")
        self.assertEqual(row.status, "FAIL")
        self.assertIn("Lem#1", " ".join(row.evidence))

    def test_present_on_all_needs_every_target(self):
        both = {"Lem#1": [[100.0, 0], [101.0, 1]], "Lem#2": [[100.0, 1]]}
        self.assertEqual(ev("series", V(samples=[S("g", both, "buffs.b")]), of="g.buffs.b", expect="present_on_all").status, "PASS")
        one = {"Lem#1": [[100.0, 0], [101.0, 1]], "Lem#2": [[100.0, 0], [101.0, 0]]}
        row = ev("series", V(samples=[S("g", one, "buffs.b")]), of="g.buffs.b", expect="present_on_all")
        self.assertEqual(row.status, "FAIL")
        self.assertIn("Lem#2", " ".join(row.evidence))
        self.assertNotIn("Lem#1", " ".join(row.evidence))

    def test_dropped_on_all(self):
        drop = {"Lem#1": [[100.0, 80], [101.0, 60]], "Lem#2": [[100.0, 80], [101.0, 79]]}
        self.assertEqual(ev("series", V(samples=[S("g", drop)]), of="g.hp", expect="dropped_on_all").status, "PASS")
        flat = {"Lem#1": [[100.0, 80], [101.0, 60]], "Lem#2": [[100.0, 80], [101.0, 79.9]]}
        self.assertEqual(ev("series", V(samples=[S("g", flat)]), of="g.hp", expect="dropped_on_all").status, "FAIL")

    def test_unchanged_uses_marker_baseline(self):
        pts = {"Lem#1": [[90.0, 100], [100.0, 80], [101.0, 80], [102.0, 84]]}       # the seed's blast lands before the mark
        vr = V(samples=[S("g", pts)])
        self.assertEqual(ev("series", vr, of="g.hp", after="respawn-a", expect="unchanged").status, "PASS")
        self.assertEqual(ev("series", vr, of="g.hp", expect="unchanged").status, "FAIL")

    def test_for_s_bounds_the_window(self):
        pts = {"Lem#1": [[100.0, 80], [101.0, 80], [109.0, 10]]}
        vr = V(samples=[S("g", pts)])
        self.assertEqual(ev("series", vr, of="g.hp", after="respawn-a", for_s=4, expect="unchanged").status, "PASS")
        self.assertEqual(ev("series", vr, of="g.hp", after="respawn-a", expect="unchanged").status, "FAIL")

    def test_trends(self):
        vr = V(samples=[S("g", {"a": [[1.0, 5], [2.0, 4], [3.0, 2]]})])
        self.assertEqual(ev("series", vr, of="g.hp", expect="decreasing").status, "PASS")
        self.assertEqual(ev("series", vr, of="g.hp", expect="increasing").status, "FAIL")
        self.assertEqual(ev("series", vr, of="g.hp", expect="constant").status, "FAIL")
        self.assertEqual(ev("series", vr, of="g.hp", expect="present").status, "PASS")
        self.assertEqual(ev("series", vr, of="g.hp", expect="absent").status, "FAIL")
        self.assertEqual(ev("series", V(samples=[S("g", {"a": [[1.0, 5], [2.0, 5]]})]), of="g.hp", expect="constant").status, "PASS")

    def test_unknown_expect_and_empty_group_fail(self):
        self.assertEqual(ev("series", V(samples=[S("g", {"a": [[1.0, 5]]})]), of="g.hp", expect="sideways").status, "FAIL")
        row = ev("series", V(samples=[S("g", {})]), of="g.hp", expect="never")
        self.assertEqual(row.status, "FAIL")
        self.assertIn("no data", row.evidence[0])

    def test_samples_of_one_target_join_across_steps(self):
        vr = V(samples=[S("g", {"a": [[1.0, 0]]}, "buffs.b"), S("g", {"a": [[2.0, 1]]}, "buffs.b")])
        self.assertEqual(ev("series", vr, of="g.buffs.b", expect="present_on_all").status, "PASS")


class StateAndScreenTests(unittest.TestCase):
    def test_state(self):
        vr = V(results={"snap": {"player": {"hp": 110.0, "items": ["Hoof"]}}})
        self.assertEqual(ev("state", vr, path="manifest.seed", op="eq", value=4242).status, "PASS")
        self.assertEqual(ev("state", vr, path="manifest.seed", op="ne", value=4242).status, "FAIL")
        self.assertEqual(ev("state", vr, path="results.snap.player.hp", op="ge", value=100).status, "PASS")
        self.assertEqual(ev("state", vr, path="results.snap.player.hp", op="lt", value=100).status, "FAIL")
        self.assertEqual(ev("state", vr, path="results.snap.player.items", op="contains", value="Hoof").status, "PASS")
        row = ev("state", vr, path="results.snap.enemy.hp", op="eq", value=1)
        self.assertEqual(row.status, "FAIL")
        self.assertIn("no data: nothing at results.snap.enemy.hp", row.evidence[0])
        self.assertEqual(ev("state", vr, path="manifest.seed", op="about", value=1).status, "FAIL")

    def test_screen_is_a_look_row(self):
        vr = V(frames=[{"name": "start-path", "path": "frames/101500-start-path.jpg", "gameTime": 41.3}])
        row = ev("screen", vr, frame="start-path")
        self.assertEqual(row.status, "LOOK")
        self.assertEqual(row.data["frame"], "frames/101500-start-path.jpg")
        self.assertEqual(row.evidence, ["frame frames/101500-start-path.jpg", "game time 41.3"])
        self.assertEqual(ev("screen", vr, frame="other").status, "FAIL")


class BlackPictureTests(unittest.TestCase):
    """A picture with nothing on it is no evidence, whichever build took it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rp-checks-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def screen(self, **frame):
        record = dict({"name": "after", "path": "frames/101500-after.jpg", "gameTime": 41.3}, **frame)
        return ev("screen", V(frames=[record]), frame="after")

    def flat(self, shade):
        """The path of a one-colour JPEG. Its record has no brightness, as an older build left it."""
        path = self.tmp / ("shade-%d.jpg" % shade)
        Image.new("RGB", (64, 36), (shade, shade, shade)).save(path)
        return str(path)

    def test_a_black_frame_is_no_data(self):
        row = self.screen(brightness=0.15, fade=0.982)
        self.assertEqual(row.status, "FAIL")
        self.assertEqual(row.evidence, ["no data: the picture is black: brightness 0.15 of 255, fade 0.982 left",
                                        "frame frames/101500-after.jpg"])
        look = self.screen(brightness=117.26, fade=0)
        self.assertEqual(look.status, "LOOK")
        self.assertEqual((row.name, row.expect), (look.name, look.expect), "one line for both variants in a report")

    def test_only_a_mean_under_3_is_black(self):
        for bright, status in ((0, "FAIL"), (2.99, "FAIL"), (3, "LOOK"), (3.01, "LOOK")):
            self.assertEqual(self.screen(brightness=bright, fade=0).status, status, bright)

    def test_a_fade_the_game_could_not_tell_is_left_out(self):
        row = self.screen(brightness=0.1, fade=None)
        self.assertEqual(row.evidence[0], "no data: the picture is black: brightness 0.1 of 255")

    def test_an_older_builds_frame_is_judged_by_its_file(self):
        row = self.screen(path=self.flat(0))
        self.assertEqual(row.status, "FAIL")
        self.assertEqual(row.evidence[0], "no data: the picture is black: brightness 0.0 of 255")
        self.assertEqual(self.screen(path=self.flat(90)).status, "LOOK")

    def test_an_older_builds_frame_without_its_file_is_looked_at(self):
        self.assertEqual(self.screen(path=str(self.tmp / "gone.jpg")).status, "LOOK")

    def test_a_file_that_is_no_picture_is_no_data(self):
        broken = self.tmp / "broken.jpg"
        broken.write_bytes(b"not a picture")
        row = self.screen(path=str(broken))
        self.assertEqual(row.status, "FAIL")
        self.assertRegex(row.evidence[0], r"^no data: can't read the picture .*broken\.jpg")

    def test_without_pillow_an_older_frame_is_looked_at_as_before(self):
        black = self.flat(0)
        with mock.patch.dict(sys.modules, {"PIL": None}):
            self.assertEqual(self.screen(path=black).status, "LOOK")
            self.assertEqual(self.screen(brightness=0.1).status, "FAIL", "a recorded brightness needs no Pillow")


class ScreenGradeTests(unittest.TestCase):
    """A screen check with something to compare grades itself. A picture it can't use is no data, never a pass."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rp-checks-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def shot(self, name, lines=0, left=0, **more):
        """A captured frame's record. The top lines of its 720 have another colour, from left to the edge."""
        image = Image.new("RGB", (1280, 720), (90, 110, 130))
        image.paste((220, 60, 60), (left, 0, 1280, lines))
        image.save(self.tmp / (name + ".png"))
        return dict({"name": name, "path": str(self.tmp / (name + ".png")), "gameTime": 41.3, "hud": False,
                     "brightness": 110.0, "fade": 0}, **more)

    def grade(self, *frames, **args):
        """The check's row, for a share of 8% when the test is about something else."""
        args.setdefault("max_changed" if "matches" in args else "min_changed", 0.08)
        return ev("screen", V(frames=list(frames)), frame="after", **args)

    def no_data(self, row, what):
        self.assertEqual(row.status, "FAIL", row)
        self.assertTrue(row.evidence[0].startswith("no data: " + what), row.evidence)

    def test_a_frame_that_changed_enough_passes(self):
        before, after = self.shot("before"), self.shot("after", lines=72)
        row = self.grade(before, after, differs_from="before")
        self.assertEqual((row.name, row.status, row.expect),
                         ("screen: after differs from before, at least 8%", "PASS", "at least 8% of the picture changed"))
        self.assertEqual(row.evidence, ["10.00% of the picture changed",
                                        "frame %s against %s" % (after["path"], before["path"])])
        self.assertEqual(json.loads(json.dumps(row.data)),
                         {"frame": after["path"], "against": before["path"], "changed": 0.1})
        for share, status in ((0.1, "PASS"), (0.101, "FAIL")):
            self.assertEqual(self.grade(before, after, differs_from="before", min_changed=share).status, status, share)

    def test_a_frame_that_stayed_the_same_fails(self):
        before, after = self.shot("before"), self.shot("after", lines=8)
        row = self.grade(before, after, differs_from="before")
        self.assertEqual((row.status, row.evidence[0]), ("FAIL", "1.11% of the picture changed"))
        row = self.grade(before, after, differs_from="before", min_changed=0.01)
        self.assertEqual((row.status, row.expect), ("PASS", "at least 1% of the picture changed"))

    def test_only_the_region_counts(self):
        before, after = self.shot("before"), self.shot("after", lines=72, left=640)
        right = self.grade(before, after, differs_from="before", region=[0.5, 0, 0.5, 0.1], min_changed=0.9)
        self.assertEqual((right.status, right.evidence[0]), ("PASS", "100.00% of the region changed"))
        self.assertEqual(right.expect, "at least 90% of the region changed")
        left = self.grade(before, after, differs_from="before", region=[0, 0, 0.5, 1])
        self.assertEqual((left.status, left.evidence[0]), ("FAIL", "0.00% of the region changed"))
        self.assertEqual((right.name, left.name), ("screen: after differs from before in [0.5, 0, 0.5, 0.1], at least 90%",
                                                   "screen: after differs from before in [0, 0, 0.5, 1], at least 8%"),
                         "a report shows one row per name")

    def test_a_reference_picture_is_matched(self):
        near = self.shot("reference", lines=36)["path"]
        row = self.grade(self.shot("after"), matches=near)
        self.assertEqual((row.name, row.status, row.expect),
                         ("screen: after matches %s, at most 8%%" % near, "PASS",
                          "the same view: at most 8% of the picture changed"))
        self.assertEqual(row.evidence, ["5.00% of the picture changed",
                                        "frame %s against %s" % (self.tmp / "after.png", near)])
        far = self.shot("reference", lines=72)["path"]
        self.assertEqual(self.grade(self.shot("after"), matches=far).status, "FAIL")
        self.assertEqual(self.grade(self.shot("after"), matches=far, max_changed=0.1).status, "PASS")

    def test_a_black_picture_is_never_a_change(self):
        black = dict(lines=0, brightness=0.15, fade=0.98)
        row = self.grade(self.shot("before"), self.shot("after", **black), differs_from="before")
        self.no_data(row, "the picture is black: brightness 0.15 of 255, fade 0.98 left")
        self.assertEqual(row.evidence[1], "frame %s" % (self.tmp / "after.png"))
        row = self.grade(self.shot("before", **black), self.shot("after"), differs_from="before")
        self.no_data(row, "the picture is black")
        self.assertEqual(row.evidence[1], "frame %s" % (self.tmp / "before.png"), "the one that is black")

    def test_a_black_reference_is_no_data(self):
        reference = self.tmp / "reference.png"
        Image.new("RGB", (1280, 720)).save(reference)
        row = self.grade(self.shot("after"), matches=str(reference))
        self.no_data(row, "the picture is black: brightness 0.0 of 255")
        self.assertEqual(row.evidence[1], "frame %s" % reference)

    def test_an_older_builds_black_frame_is_no_change_either(self):
        after = self.shot("after")
        Image.new("RGB", (1280, 720)).save(after["path"])
        del after["brightness"]
        self.no_data(self.grade(self.shot("before"), after, differs_from="before"), "the picture is black")

    def test_a_missing_picture_is_no_data(self):
        after, before = self.shot("after"), self.shot("before")
        self.no_data(self.grade(after, differs_from="before"), "no captured frame named before")
        self.no_data(self.grade(before, differs_from="before"), "no captured frame named after")
        gone = str(self.tmp / "gone.png")
        self.no_data(self.grade(dict(after, path=gone), before, differs_from="before"), "there is no picture at " + gone)
        self.no_data(self.grade(after, dict(before, path="before.png"), differs_from="before"),
                     "there is no picture at before.png")
        self.no_data(self.grade(after, matches=gone), "there is no picture at " + gone)
        broken = self.tmp / "broken.png"
        broken.write_bytes(b"not a picture")
        self.no_data(self.grade(after, matches=str(broken)), "can't read the picture " + str(broken))

    def test_without_pillow_a_comparison_is_no_data(self):
        after, before = self.shot("after", lines=72), self.shot("before")
        with mock.patch.dict(sys.modules, {"PIL": None}):
            self.no_data(self.grade(after, before, differs_from="before"), "Pillow isn't installed")
            self.no_data(self.grade(after, matches=before["path"]), "Pillow isn't installed")

    def test_a_picture_still_under_the_fade_is_no_data(self):
        # capture.save stops waiting after 4 s. What is left of the fade then darkens every pixel, which is no change
        # in the game. 0.02 is what it waits for.
        before, after = self.shot("before"), self.shot("after", lines=72)
        self.assertEqual(self.grade(before, dict(after, fade=0.02), differs_from="before").status, "PASS")
        row = self.grade(before, dict(after, fade=0.4), differs_from="before")
        self.no_data(row, "the game's fade still lies over the picture: 0.4 left")
        self.assertEqual(row.evidence[1], "frame " + after["path"])
        row = self.grade(dict(before, fade=0.4), after, differs_from="before")
        self.no_data(row, "the game's fade still lies over the picture")
        self.assertEqual(row.evidence[1], "frame " + before["path"])
        self.no_data(self.grade(dict(after, fade=0.4), matches=before["path"]), "the game's fade still lies over")
        self.assertEqual(ev("screen", V(frames=[dict(after, fade=0.4)]), frame="after").status, "LOOK",
                         "a person can judge a dim picture")

    def test_a_missing_thing_shows_in_its_region_only(self):
        """Over the whole picture a match says that the view is the same, and the row claims no more than that."""
        reference, after = self.shot("reference", lines=36, left=1152)["path"], self.shot("after")
        whole = self.grade(after, matches=reference)
        self.assertEqual((whole.status, whole.evidence[0], whole.expect),
                         ("PASS", "0.50% of the picture changed", "the same view: at most 8% of the picture changed"))
        around = self.grade(after, matches=reference, region=[0.9, 0, 0.1, 0.1])
        self.assertEqual((around.status, around.evidence[0], around.expect),
                         ("FAIL", "50.00% of the region changed", "at most 8% of the region changed"))

    def test_a_picture_that_says_nothing_about_the_fade_is_no_data(self):
        # A plugin from an older build answers no fade, and null is a game that couldn't tell. The same view half under
        # the fade differs all over, so nobody could say what changed it.
        before, dim = self.shot("before"), self.shot("after")
        Image.new("RGB", (1280, 720), (45, 55, 65)).save(dim["path"])
        del dim["fade"]
        for after in (dim, dict(dim, fade=None)):
            row = self.grade(before, after, differs_from="before")
            self.no_data(row, "the game didn't say how much of its fade lies over the picture")
            self.assertEqual(row.evidence[1], "frame " + dim["path"])
            row = self.grade(dict(after, name="before"), dict(before, name="after"), differs_from="before")
            self.no_data(row, "the game didn't say how much of its fade")
            self.assertEqual(row.evidence[1], "frame " + dim["path"], "the one that says nothing")
            self.no_data(self.grade(after, matches=dim["path"]), "the game didn't say how much of its fade")
            self.assertEqual(ev("screen", V(frames=[after]), frame="after").status, "LOOK", "a person can still judge it")

    def test_a_reference_of_another_size_is_no_data(self):
        """Scaling can hide the missing thing as well as show one that isn't there."""
        after = self.shot("after")
        with Image.open(after["path"]) as image:
            small = self.tmp / "small.png"
            image.resize((image.width // 2, image.height // 2)).save(small)
        self.no_data(self.grade(after, matches=str(small)), "the two pictures have different sizes")

    def test_two_sizes_of_one_picture_are_no_data(self):
        """Scaling changes fine detail, so a picture saved at another size differs from itself."""
        large, small = self.shot("before"), self.shot("after")
        fine = Image.new("RGB", (1280, 720), (90, 110, 130))
        for x in range(0, 1280, 2):
            fine.paste((190, 210, 230), (x, 0, x + 1, 720))
        fine.save(large["path"])
        fine.transform((960, 540), Image.Transform.EXTENT, (0, 0, 1280, 720), Image.Resampling.BILINEAR).save(small["path"])
        for one, other in ((large, small), (small, large)):
            row = self.grade(dict(one, name="before"), dict(other, name="after"), differs_from="before")
            self.no_data(row, "the two pictures have different sizes")
            self.assertEqual(row.evidence[1], "frame " + other["path"])

    def test_a_hud_on_one_picture_only_is_no_data(self):
        row = self.grade(self.shot("before"), self.shot("after", lines=72, hud=True), differs_from="before")
        self.no_data(row, "only one of the two pictures shows the HUD")


class BuiltInTests(unittest.TestCase):
    def test_saves_unchanged(self):
        self.assertEqual(ev("saves_unchanged", V()).status, "PASS")
        changed = V()
        changed["stop"]["diff"]["changed"] = ["UserProfiles/a.xml"]
        row = ev("saves_unchanged", changed)
        self.assertEqual(row.status, "FAIL")
        self.assertIn("UserProfiles/a.xml", " ".join(row.evidence))
        steam = V()
        steam["stop"]["diff"]["steam"] = ["remote/x"]
        self.assertEqual(ev("saves_unchanged", steam).status, "FAIL")
        reg = V()
        reg["stop"]["diff"]["registry"] = dict(
            REG, changed=[{"name": "Screenmanager Fullscreen mode", "type": "dword", "before": 1, "after": 3}])
        row = ev("saves_unchanged", reg)
        self.assertEqual(row.status, "FAIL")
        self.assertIn("registry changed: Screenmanager Fullscreen mode", row.evidence)
        dev = V()
        dev["stop"]["diff"]["registry"] = dict(REG, deviceId="changed")
        self.assertIn("registry: the device id changed", ev("saves_unchanged", dev).evidence)
        row = ev("saves_unchanged", V(stop=None))
        self.assertEqual(row.status, "FAIL")
        self.assertIn("no data", row.evidence[0])
        self.assertEqual(ev("saves_unchanged", V(stop={"diff": {"error": "can't read the baseline"}})).status, "FAIL")

    def test_a_registry_value_is_named_and_its_data_never_shown(self):
        """It can be a sign-in token, and this evidence is what a report shows."""
        reg = V()
        reg["stop"]["diff"]["registry"] = dict(
            REG, changed=[{"name": "one_h1", "type": "string", "before": "secret-1", "after": "secret-2"}],
            added=[{"name": "two_h2", "type": "string", "data": "secret-3"}],
            removed=[{"name": "three_h3", "type": "binary", "data": "secret-4"}, {"name": "four_h4", "type": "dword",
                                                                                 "data": 5}])
        row = ev("saves_unchanged", reg)
        self.assertEqual((row.status, row.evidence), ("FAIL", [
            "registry changed: one_h1", "registry added: two_h2", "registry removed: three_h3, four_h4"]))

    def test_a_game_without_a_registry_key_can_have_unchanged_saves(self):
        run = V()
        run["stop"]["diff"]["registry"] = {"notApplicable": True}
        row = ev("saves_unchanged", run)
        self.assertEqual((row.status, row.evidence[0]), ("PASS", "the save and Steam cloud checks found no change; the "
                                                         "game names no registry key, so none was compared"))
        run["stop"]["diff"]["changed"] = ["locallow/slot1"]
        self.assertEqual(ev("saves_unchanged", run).evidence, ["changed: locallow/slot1"])

    def test_a_game_still_closing_isnt_called_a_change(self):
        row = ev("saves_unchanged", V(stop={"closing": True, "diff": None}))
        self.assertEqual(row.status, "FAIL")
        self.assertIn("not known yet", row.evidence[0])
        self.assertIn("closing", row.evidence[0])

    def test_a_game_still_running_is_called_that(self):
        row = ev("saves_unchanged", V(stop={"runId": "r1", "running": True}))
        self.assertEqual((row.status, row.evidence), ("FAIL", ["not known yet: the game was still running"]))

    def test_guard_blocked_write_fails_saves_unchanged(self):
        bad = V(events=[E("harness.guard_blocked", what="OutputBadFileResults", files=["a.xml"])])
        row = ev("saves_unchanged", bad)
        self.assertEqual(row.status, "FAIL")
        self.assertIn("a.xml", " ".join(row.evidence))
        lobby = V(events=[E("harness.guard_blocked", what="SteamworksLobbyManager.CreateLobby", firstPlugin="com.x")])
        row = ev("saves_unchanged", lobby)
        self.assertEqual(row.status, "PASS")
        self.assertEqual([b["what"] for b in row.data["blocked"]], ["SteamworksLobbyManager.CreateLobby"])
        prefs = V(events=[E("harness.guard_blocked", what="PlayerPrefs.SetInt", key="egsToggle")])
        row = ev("saves_unchanged", prefs)
        self.assertEqual(row.status, "PASS")
        self.assertEqual(row.data["blocked"][0]["key"], "egsToggle")

    def test_single_player(self):
        self.assertEqual(ev("single_player", V()).status, "PASS")
        lobby = V(exit={"reason": "lobby", "code": 0})
        self.assertEqual(ev("single_player", lobby).status, "FAIL")
        row = ev("single_player", V(manifest=None))
        self.assertEqual(row.status, "FAIL")
        self.assertIn("no data", row.evidence[0])

    def test_copied_focus_failure_counts_once_per_observation(self):
        item = {"kind": "harness.focus_stolen", "t": "2026-12-15T13:00:01.002Z",
                "data": {"pid": 14, "hwnd": 1}}
        for events, recorded, count in (
                ([dict(item, source="watch")], [item], 1),
                ([dict(item, source="watch")], [item, item], 2),
                ([dict(item, source="watch")] * 2, [item], 2),
                ([dict(item, source="plugin")], [item], 2),
                ([dict(item, source="watch")], [dict(item, t="2026-12-15T13:00:01.003Z")], 2),
                ([dict(item, source="watch")], [dict(item, data={"pid": 14, "hwnd": 2})], 2),
                ([dict(item, source="watch", t=None)], [dict(item, t=None)], 2)):
            with self.subTest(events=events, recorded=recorded):
                vr = V(events=events)
                vr["stop"]["focus"] = recorded
                original = copy.deepcopy(vr)
                row = ev("pc_untouched", vr)
                self.assertEqual(row.status, "FAIL")
                self.assertEqual(row.data["count"], count)
                self.assertEqual(len(row.evidence), count)
                self.assertEqual(vr, original)

    def test_pc_untouched_fails_on_focus_stolen(self):
        self.assertEqual(ev("pc_untouched", V(events=[E("focus_user", source="watch")])).status, "PASS")
        row = ev("pc_untouched", V(events=[E("harness.focus_stolen", source="watch", hwnd=1)]))
        self.assertEqual(row.status, "FAIL")
        self.assertIn("focus_stolen", " ".join(row.evidence))
        self.assertEqual(ev("pc_untouched", V(events=[E("harness.cursor_clipped", source="watch")])).status, "FAIL")
        took = V()
        took["stop"]["focus"] = [{"kind": "harness.focus_stolen", "wall": "x"}]
        self.assertEqual(ev("pc_untouched", took).status, "FAIL")
        self.assertIn("no data", ev("pc_untouched", V(stop=None)).evidence[0])

    def test_pc_untouched_without_the_watchers_record_is_no_data(self):     # rule 7: an empty list proves nothing
        for logs in ({"watch": False}, {}, None):
            blind = V()
            blind["stop"]["logs"] = logs
            row = ev("pc_untouched", blind)
            self.assertEqual((row.status, row.evidence),
                             ("FAIL", ["no data: the watcher left no record of watching the game"]))
        blind["events"] = [E("harness.focus_stolen", source="watch", hwnd=1)]      # what was seen still counts
        self.assertIn("focus_stolen", ev("pc_untouched", blind).evidence[0])

    def test_a_missing_marker_keeps_the_rows_name_and_expectation(self):
        # The A/B table joins rows by name: a no-data row under another name splits one check into two rows.
        for kind, args in (("log", dict(text="found", after="go")), ("event", dict(kind="item.pickup", after="go")),
                           ("series", dict(of="enemies.hp", expect="never", after="go"))):
            with_mark = ev(kind, V(markers=[{"name": "go", "t": 1.0}]), **args)
            without = ev(kind, V(markers=[]), **args)
            self.assertEqual((without.name, without.expect), (with_mark.name, with_mark.expect), kind)
            self.assertEqual((without.status, without.evidence), ("FAIL", ["no data: no marker named go"]), kind)

    def test_pc_untouched_evidence_uses_12_hour_wall_times(self):
        took = V(events=[E("harness.cursor_clipped", t=12.5, source="watch")])
        took["stop"]["focus"] = [{"kind": "harness.focus_stolen", "wall": "2026-12-09T23:42:07-05:00"},
                                 {"kind": "harness.focus_stolen", "wall": "not a time"}]
        self.assertEqual(ev("pc_untouched", took).evidence,
                         ["harness.cursor_clipped at t=12.5", "harness.focus_stolen at 11:42:07 PM",
                          "harness.focus_stolen at an unknown time"])

    def test_no_new_errors(self):
        self.assertEqual(ev("no_new_errors", V(logs=[L("fine"), L("hm", level="warning")])).status, "PASS")
        vr = V(logs=[L("NullReferenceException", level="error", stack="at Mod.Hook ()", repeat=4)],
               startup_logs=[L("old startup error", level="error", startup=True)])
        row = ev("no_new_errors", vr)
        self.assertEqual(row.status, "FAIL")
        self.assertIn("x4", " ".join(row.evidence))
        self.assertEqual(ev("no_new_errors", vr, **{"except": ["Mod.Hook"]}).status, "PASS")

    def test_lines_of_the_games_start_count_but_show_nothing_of_the_run(self):
        boot = dict(L("patched"), boot=True)
        self.assertIn("no data", ev("no_new_errors", V(logs=[boot])).evidence[0])
        row = ev("no_new_errors", V(logs=[dict(L("no hook", level="error"), boot=True), L("fine")]))
        self.assertEqual(row.status, "FAIL")
        self.assertIn("while the game started", row.evidence[0])
        vr = V(logs=[boot], markers=[{"name": "go", "t": 0}])
        self.assertIn("no live log records", ev("log", vr, text="x", after="go", max=0).evidence[0])

    def test_no_new_errors_without_live_log_records_is_no_data(self):     # rule 7: missing data is a FAIL
        for vr in (V(logs=[]), V(logs=None), V(logs=[], startup_logs=[L("s", startup=True)])):
            row = ev("no_new_errors", vr)
            self.assertEqual((row.status, row.evidence), ("FAIL", ["no data: no live log records were read"]))

    def test_no_new_errors_with_dropped_logs_is_no_data(self):
        row = ev("no_new_errors", V(logs=[L("fine")], logs_dropped=2))
        self.assertEqual((row.status, row.evidence), ("FAIL", ["no data: 2 log records were dropped by the game"]))
        bad = ev("no_new_errors", V(logs=[L("boom", level="error")], logs_dropped=2))
        self.assertEqual(bad.status, "FAIL")
        self.assertIn("boom", bad.evidence[0])

    def test_plugin_loaded(self):
        self.assertEqual(ev("plugin_loaded", V(), guid="com.Some.Mod").status, "PASS")
        self.assertEqual(ev("plugin_loaded", V(), guid="com.some.mod", version="1.1.38").status, "PASS")
        self.assertEqual(ev("plugin_loaded", V(), guid="com.Some.Mod", version="1.1.39").status, "FAIL")
        self.assertEqual(ev("plugin_loaded", V(), guid="com.Not.Here").status, "FAIL")
        self.assertIn("no data", ev("plugin_loaded", V(manifest=None), guid="com.Some.Mod").evidence[0])

    def test_evaluate_covers_exactly_the_check_kinds(self):
        self.assertEqual(sorted(checks.EVALUATORS), sorted(scenario.CHECK_KINDS))
        with self.assertRaises(ValueError):
            checks.evaluate({"kind": "time", "args": {}}, V())


class CompareTests(unittest.TestCase):
    def test_same_but_run_id_is_comparable(self):
        b = dict(copy.deepcopy(MANIFEST), runId="r2")
        self.assertEqual(checks.compare(MANIFEST, b, set()), (True, []))

    def test_a_slow_start_doesnt_make_two_runs_different(self):
        a = dict(copy.deepcopy(MANIFEST), ready=True)
        b = dict(copy.deepcopy(MANIFEST), ready=False, notReady="the frames are still slow")
        self.assertEqual(checks.compare(a, b, set()), (True, []))

    def test_not_comparable_when_plugins_differ_beyond_toggle(self):
        b = copy.deepcopy(MANIFEST)
        b["plugins"] = ["com.rune580.riskofoptions@2.8.2"]
        b["profile"]["pluginsHash"] = "bb"
        self.assertEqual(checks.compare(MANIFEST, b, {"com.Some.Mod"}), (True, []))
        ok, diffs = checks.compare(MANIFEST, b, set())
        self.assertFalse(ok)
        self.assertIn("com.Some.Mod@1.1.38", " ".join(diffs))
        c = copy.deepcopy(b)
        c["plugins"].append("com.Extra.Thing@1.0.0")
        ok, diffs = checks.compare(MANIFEST, c, {"com.Some.Mod"})
        self.assertFalse(ok)
        self.assertEqual(len(diffs), 1)
        self.assertIn("com.Extra.Thing@1.0.0", diffs[0])

    def test_other_fields_must_match(self):
        b = dict(copy.deepcopy(MANIFEST), seed=7, stage="blackbeach")
        ok, diffs = checks.compare(MANIFEST, b, set())
        self.assertFalse(ok)
        self.assertEqual(len(diffs), 2)
        self.assertIn("seed: 4242 vs 7", diffs)
        ok, diffs = checks.compare(MANIFEST, None, set())
        self.assertFalse(ok)


SCENARIO = """
name: demo
profile: {name: demo, kind: minimal, source: Default}
variants:
  patch-off: {toggle: {patchers/P: off}}
  patch-on:  {toggle: {patchers/P: on}}
run: {survivor: CommandoBody, seed: 4242, stage: golemplains, level: L1}
steps:
  - tap: special
checks:
  all:
    - saves_unchanged: {}
  patch-off:
    - log: {level: error, contains: Hook, min: 1}
  patch-on:
    - log: {level: error, contains: Hook, max: 0}
    - screen: {frame: start-path}
"""


class GradeTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="rp-checks-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        (tmp / "demo.yaml").write_text(SCENARIO, encoding="utf-8")
        self.sc = scenario.Scenario.load(tmp / "demo.yaml")
        err = L("boom", level="error", stack="at Mod.Hook ()")
        self.off = V("patch-off", logs=[err], startup_logs=[L("s", startup=True)])
        self.on = V("patch-on", logs=[L("fine")], startup_logs=[L("s", startup=True)],
                    frames=[{"name": "start-path", "path": "f.jpg"}])

    def rs(self, *variants):
        return {"set_id": "s", "scenario": "demo", "variants": list(variants), "rows": {}, "comparable": None,
                "diffs": [], "held": None}

    def test_a_dirty_save_check_fails_even_without_that_check(self):
        f = Path(tempfile.mkdtemp(prefix="rp-checks-")) / "bare.yaml"
        self.addCleanup(lambda: __import__("shutil").rmtree(f.parent, ignore_errors=True))
        f.write_text(SCENARIO.replace("  all:" + chr(10) + "    - saves_unchanged: {}" + chr(10), ""), encoding="utf-8")
        sc = scenario.Scenario.load(f)
        rs = checks.grade(sc, self.rs(self.off, self.on))
        self.assertEqual([len(rs["rows"][n]) for n in ("patch-off", "patch-on")], [1, 2], "a clean check adds no row")
        self.on["stop"]["diff"]["changed"] = ["LocalLow/UserProfiles/x.xml"]
        del self.off["stop"]["diff"]
        rs = checks.grade(sc, self.rs(self.off, self.on))
        self.assertEqual(rs["verdicts"], {"patch-off": "FAIL", "patch-on": "FAIL"})
        for name in ("patch-off", "patch-on"):
            self.assertEqual(rs["rows"][name][-1]["name"], "saves unchanged")
        rows = checks.grade(self.sc, self.rs(self.off, self.on))["rows"]["patch-on"]
        self.assertEqual([r["kind"] for r in rows], ["saves_unchanged", "log", "screen"], "one row when it is asked for")

    def test_no_rows_is_not_a_pass(self):
        self.assertEqual(checks._verdict([]), "SKIP")

    def test_only_words_that_mean_fine_make_a_pass(self):
        for words, want in (("PASS", "PASS"), ("PASS LOOK", "PASS"), ("PASS DIM", "INCONCLUSIVE"), ("PASS SKIP", "INCONCLUSIVE"),
                            ("SKIP SKIP", "SKIP"), ("DIM FAIL", "FAIL"), ("DIM", "INCONCLUSIVE")):
            self.assertEqual(checks._verdict([{"status": w} for w in words.split()]), want, words)

    def test_log_evidence_keeps_the_whole_line(self):
        self.assertIn("the end", checks._log_line(L("y" * 400 + " the end")))

    def test_grade_fills_rows_and_verdicts(self):
        rs = checks.grade(self.sc, self.rs(self.off, self.on))
        self.assertEqual([r["status"] for r in rs["rows"]["patch-off"]], ["PASS", "PASS"])
        self.assertEqual([r["status"] for r in rs["rows"]["patch-on"]], ["PASS", "PASS", "LOOK"])
        self.assertEqual(rs["verdicts"], {"patch-off": "PASS", "patch-on": "PASS"})
        self.assertEqual((rs["comparable"], rs["diffs"]), (True, []))
        self.assertEqual(set(rs["rows"]["patch-on"][0]), {"name", "status", "expect", "evidence", "data", "kind"})

    def test_a_failing_row_fails_the_variant(self):
        self.on["logs"] = [L("boom", level="error", stack="at Mod.Hook ()")]
        rs = checks.grade(self.sc, self.rs(self.off, self.on))
        self.assertEqual(rs["verdicts"]["patch-on"], "FAIL")

    def test_variant_error_is_one_fail_row(self):
        self.off["error"] = "the launch failed: Steam isn't running"
        self.off["manifest"] = None
        rs = checks.grade(self.sc, self.rs(self.off, self.on))
        rows = rs["rows"]["patch-off"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "FAIL")
        self.assertIn("Steam isn't running", rows[0]["evidence"][0])
        self.assertEqual(rs["verdicts"]["patch-off"], "FAIL")
        self.assertIsNone(rs["comparable"], "one usable variant: nothing to compare")

    def test_a_run_that_broke_off_keeps_what_it_showed(self):
        """The mod did something wrong before the setup failed: that row stands beside the error. A check that only
        misses something says so, because what it looks for may have come later."""
        self.on["error"] = "phase throw step 3 (wait_for): no projectile"
        self.on["logs"], self.on["frames"] = [L("boom", level="error", stack="at Mod.Hook ()")], []
        self.sc.checks["patch-on"] += [{"kind": "log", "args": {"text": "never said"}}]
        self.assertEqual([r["status"] for r in checks.grade(self.sc, self.rs(self.on))["rows"]["patch-on"]],
                         ["FAIL", "PASS", "FAIL", "SKIP", "INCONCLUSIVE"])
        rows = checks.grade(self.sc, self.rs(self.on))["rows"]["patch-on"]
        self.assertEqual(rows[0]["name"], "the variant ran")
        self.assertEqual([r["evidence"][0] for r in rows[3:]], ["the run broke off first"] * 2)

    def test_a_run_that_broke_off_is_not_excused_its_save_check(self):
        self.on["error"], self.on["stop"] = "the game ended during the run", {"exit": None}
        rows = {r["name"]: r for r in checks.grade(self.sc, self.rs(self.on))["rows"]["patch-on"]}
        self.assertEqual(rows["saves unchanged"]["status"], "FAIL")

    def test_what_should_have_happened_may_lie_in_a_phase_left_out(self):
        """With --phase: too few of something isn't a finding yet, and too many of something is one."""
        self.on["samples"] = [{"result": {"series": {"group-a": {"Lemurian#4": {"hp": [[1.0, 80.0], [2.0, 80.0]]}}}}}]
        self.sc.phases["later"] = []
        self.sc.checks["patch-on"] = [{"kind": "series", "args": {"of": "group-a.hp", "expect": e}}
                                      for e in ("dropped_on_all", "unchanged", "never")]
        rs = checks.grade(self.sc, dict(self.rs(self.on), phases=["main"]))
        rows = rs["rows"]["patch-on"]
        self.assertEqual((rows[0]["name"], rows[0]["status"]), (checks.PARTIAL, "INCONCLUSIVE"))
        self.assertIn("left out later", rows[0]["evidence"][0])
        self.assertEqual([r["status"] for r in rows[2:]], ["INCONCLUSIVE", "PASS", "FAIL"])
        self.assertEqual(checks.grade(self.sc, self.rs(self.on))["rows"]["patch-on"][1]["status"], "FAIL",
                         "a whole run is held to it")

    def test_what_the_stop_answers_waits_for_it(self):
        self.on["pending"], self.on["stop"] = True, None
        rs = checks.grade(self.sc, self.rs(self.off, self.on))
        rows = {r["name"]: r for r in rs["rows"]["patch-on"]}
        self.assertEqual(rows["saves unchanged"]["status"], "INCONCLUSIVE")
        self.assertEqual(rs["verdicts"]["patch-on"], "INCONCLUSIVE", "never a pass before the save check")

    def test_an_ended_set_says_why_a_variant_did_not_run(self):
        rs = dict(self.rs(self.on), ended_early="the save check of run 1 isn't clean")
        row = checks.grade(self.sc, rs)["rows"]["patch-off"][0]
        self.assertIn("the save check of run 1", row["evidence"][0])

    def test_inconclusive_variant_rows(self):
        self.on["attempt"] = 2
        self.on["phases"]["main"] = {"status": "inconclusive", "why": "the last projectile landed 489.0 m from the nearest"}
        rs = checks.grade(self.sc, self.rs(self.off, self.on))
        rows = rs["rows"]["patch-on"]
        self.assertEqual(rows[0]["status"], "INCONCLUSIVE")
        self.assertEqual(rows[0]["name"], "INCONCLUSIVE main: the last projectile landed 489.0 m from the nearest")
        self.assertEqual(len(rows), 4, "its other checks are still graded")
        self.assertEqual(rs["verdicts"]["patch-on"], "INCONCLUSIVE")
        self.on["logs"] = [L("boom", level="error", stack="at Mod.Hook ()")]
        self.assertEqual(checks.grade(self.sc, self.rs(self.off, self.on))["verdicts"]["patch-on"], "FAIL")

    def test_a_variant_that_did_not_run_is_skipped(self):
        rs = checks.grade(self.sc, self.rs(self.on))
        self.assertEqual([r["status"] for r in rs["rows"]["patch-off"]], ["SKIP", "SKIP"])
        self.assertEqual(rs["verdicts"]["patch-off"], "SKIP")
        self.assertIsNone(rs["comparable"])

    def test_not_comparable_set(self):
        self.on["manifest"]["seed"] = 7
        rs = checks.grade(self.sc, self.rs(self.off, self.on))
        self.assertIs(rs["comparable"], False)
        self.assertIn("seed: 4242 vs 7", rs["diffs"][0])

    def test_variants_of_two_builds_are_not_comparable(self):
        def build(plugin, *loads):
            return {"runpilot": {"RunPilot.dll": plugin * 64},
                    "sideloads": [{"to": to, "md5": "0" * 32, "sha256": digit * 64} for to, digit in loads]}
        patch, looks = "patchers/P/P.dll", "plugins/L/L.dll"
        one = build("a", (patch, "b"), (looks, "c"))
        for other, diffs in (
                (build("a", (looks, "c"), (patch, "b")), []),
                (build("d", (patch, "b"), (looks, "c")), ["build: RunPilot.dll aaaaaaaa vs dddddddd"]),
                (build("a", (patch, "e")), ["build: patchers/P/P.dll bbbbbbbb vs eeeeeeee",
                                            "build: plugins/L/L.dll cccccccc vs none"]),
                (None, ["build: not on record for patch-on"])):
            self.off["build"], self.on["build"] = one, other
            rs = checks.grade(self.sc, self.rs(self.off, self.on))
            self.assertEqual((rs["comparable"], rs["diffs"]), (not diffs, diffs))
        self.off["build"] = None
        self.assertEqual(checks.grade(self.sc, self.rs(self.off, self.on))["diffs"],
                         ["build: not on record for patch-off and patch-on"])
        del self.off["build"], self.on["build"]                          # a set from before it was on record
        self.assertIs(checks.grade(self.sc, self.rs(self.off, self.on))["comparable"], True)

    def test_toggled_plugins_may_differ(self):
        self.off["manifest"]["plugins"] = ["com.rune580.riskofoptions@2.8.2"]
        self.off["toggled_plugins"] = ["com.Some.Mod"]
        self.on["toggled_plugins"] = ["com.Some.Mod"]
        rs = checks.grade(self.sc, self.rs(self.off, self.on))
        self.assertIs(rs["comparable"], True)


NULL = "NullReferenceException: Object reference not set to an instance of an object"
# A plugin's own Start that threw, with the hook another mod put around the method it called.
THREW = ("(wrapper dynamic-method) Some.Mod.Module.DMD<Some.Mod.Module::SetupAll_PluginStart>(System.Collections.Generic."
         "IEnumerable`1<Some.Mod.Module>,bool) (at IL_0058)\n"
         "Some.Mod.SomePlugin.Start () (at <08513dc8fc4f45a0982c5f851e90a3ed>:IL_0000)")
# The game's own error at every start. A library's hook further down the stack makes it "owned by a plugin".
VANILLA = ("RoR2.Glyphs.GetGlyphString (RoR2.UI.MPEventSystem eventSystem) (at <431094b8facb49b69c65516139090804>:IL_0292)\n"
           "RoR2.InputBindingDisplayController.OnEnable () (at <431094b8facb49b69c65516139090804>:IL_003A)\n"
           "UnityEngine.GameObject:SetActive(GameObject, Boolean)\n"
           "RoR2.UI.MainMenu.MainMenuController:DMD<RoR2.UI.MainMenu.MainMenuController::Start>(MainMenuController)\n"
           "MonoMod.Utils.DynamicMethodDefinition:Trampoline<RoR2.UI.MainMenu.MainMenuController::Start>?1509877246(MainMenuController)\n"
           "Some.Library.VanillaFixes.FixExtraGameModesMenu:FixIt(Action`1, MainMenuController)")
# A plugin whose hook type the game no longer has: its Awake never ran, so no frame and no owner is its own.
GONE = ("TypeLoadException: Could not load type of field 'Some.Mod.Hooks:_origRun' (4) due to: Could not resolve type "
        "with token 01000084 from typeref (expected class 'orig_Run' in assembly '')")
BY_LOADER = ("Stack trace:\nUnityEngine.GameObject:AddComponent(Type)\nBepInEx.Bootstrap.Chainloader:Start()\n"
             "RoR2.Console:.cctor()")
HELLO = {"plugins": [{"guid": "com.Some.Mod", "name": "Some Mod", "version": "1.1.38", "file": "plugins\\Me-SomeMod\\SomeMod.dll"},
                     {"guid": "com.Other.Mod", "name": "Other", "version": "2.0.0", "file": "plugins\\You-Other\\Other.dll"}]}
PATCH = {"from": "C:/Projects/x/bin/SomePatch.dll", "to": "patchers/Me-Some_Unofficial_Patch", "md5": "0" * 32}
PLUGIN = {"from": "C:/Projects/y/bin/SomeMod.dll", "to": "plugins/Me-SomeMod", "md5": "1" * 32}


def started(*logs, **kw):
    """A variant whose game said these lines, all before its first run began at t=180, and one line at t=200."""
    return V(**dict(dict(startup_logs=[L("Loading [Some Mod 1.1.38]", source="BepInEx", startup=True)], hello=HELLO,
                         events=[E("log.new_error", t=9.0), E("run.start", t=180.0)],
                         logs=list(logs) + [L("fine", t=200.0)]), **kw))


def threw(stack=THREW, **kw):
    return L(NULL, **dict(dict(t=72.7, level="error", plugin="com.Some.Mod", stack=stack), **kw))


def loading(mod="Some Mod 1.1.38", **kw):
    """BepInEx's line before it starts a plugin."""
    return L("Loading [%s]" % mod, **dict(dict(source="BepInEx", t=1.0), **kw))


class StartupTests(unittest.TestCase):
    """The two checks every scenario gets by itself: whether a mod broke while the game started, and whether a
    side-loaded one says it didn't apply. Nothing a run shows after that means much."""

    def test_a_mod_that_threw_while_starting_is_named(self):
        row = ev("startup_threw", started(threw()))
        self.assertEqual(row.status, "FAIL")
        for want in ("Some Mod 1.1.38 had an error in Some.Mod.SomePlugin.Start", NULL):
            self.assertIn(want, row.evidence[0])
        self.assertIn(" threw in ", ev("startup_threw", started(dict(threw(), exception=True))).evidence[0])
        row = ev("startup_threw", started(L("fine")))
        self.assertEqual((row.status, row.evidence), ("PASS", ["no such error in the 2 records of the start"]))

    def test_one_error_over_and_over_is_one_line(self):
        row = ev("startup_threw", started(*[dict(threw(repeat=2), sig="aa", t=70.0 + i) for i in range(9)]))
        self.assertEqual((len(row.evidence), row.data["count"]), (1, 18))
        row = ev("startup_threw", started(*[dict(threw(), sig="a%d" % i) for i in range(8)]))
        self.assertEqual((len(row.evidence), row.evidence[-1]), (7, "and 2 more"), "they have the same text, and aren't the same")

    def test_a_mod_without_a_name_is_named_by_its_guid(self):
        self.assertIn("com.Some.Mod", ev("startup_threw", started(threw(), hello=None)).evidence[0])

    def test_an_error_of_the_part_before_runpilot_counts_too(self):
        early = threw(startup=True, t=0)
        self.assertEqual(ev("startup_threw", started(startup_logs=[early])).status, "FAIL")

    def test_a_mod_that_could_not_start_at_all(self):
        """The record names nobody; the loader's line before it does."""
        gone = L(GONE, level="error", stack=BY_LOADER, t=1.0)
        in_library = dict(gone, plugin="com.Other.Mod", stack="Other.Need ()\nSome.Mod.SomePlugin:.ctor()\n" + BY_LOADER)
        for what, logs in (
                ("right after", [loading(), gone]),
                ("not the one before", [loading("Other 2.0.0"), loading(), gone]),
                ("with lines between", [loading(), L("Loading [The Axe 9.9.9]", source="Other"), gone]),
                ("a hooked loader", [loading(), dict(gone, stack="DMD<BepInEx.Bootstrap.Chainloader::Start>()")]),
                ("its constructor called a library", [loading(), in_library])):
            for when, vr in (("before RunPilot", started(startup_logs=[dict(r, startup=True, t=0) for r in logs])),
                             ("after it", started(*logs))):
                with self.subTest(what, when=when):
                    row = ev("startup_threw", vr)
                    self.assertEqual(row.status, "FAIL")
                    self.assertIn("Some Mod 1.1.38 couldn't start: ", row.evidence[0])
                    self.assertIn(GONE, row.evidence[0])
        unknown = started(gone, startup_logs=[L("x", startup=True)])
        self.assertIn("a mod couldn't start", ev("startup_threw", unknown).evidence[0])
        owned = started(dict(gone, plugin="com.Some.Mod"), startup_logs=[L("x", startup=True)])
        self.assertIn("Some Mod 1.1.38 couldn't start", ev("startup_threw", owned).evidence[0])
        games = started(loading(), dict(gone, stack="RoR2.Console:.cctor()"))
        self.assertEqual(ev("startup_threw", games).status, "PASS", "an error of the game's")
        for hello, name in ((HELLO, "com.some.mod"), (HELLO, "some mod"), (None, "some mod"), (None, "Some Mod 1.1.38")):
            row = ev("startup_threw", started(loading(), gone, hello=hello), expected=[name])
            self.assertEqual(row.status, "PASS", name)

    def test_what_the_loader_itself_could_not_start(self):
        """Its own errors are about nothing else: a plugin it couldn't load, or a patcher that threw."""
        def says(text, level):
            return ev("startup_threw", started(startup_logs=[L(text, level=level, source="BepInEx", startup=True)], hello=None))
        for who, text in (
                ("Some Mod 1.1.38", "Could not load [Some Mod 1.1.38] because it has missing dependencies: com.Gone.Lib"),
                ("Some Mod 1.1.38", "Could not load [Some Mod 1.1.38] because it is incompatible with: com.Other.Mod"),
                ("Some Mod 1.1.38", "Error loading [Some Mod 1.1.38] : Could not load file or assembly 'Gone'"),
                ("SomePatch.Patcher", "Failed to load patcher [SomePatch.Patcher]: An item with the same key is there"),
                ("SomePatch.Patcher", "Failed to run [SomePatch.Patcher] when patching [RoR2]. This assembly will not be patched."),
                ("a mod", "Failed to run Initializer of SomePatch.Patcher: System.Exception: x")):
            with self.subTest(text):
                row = says(text, "error")
                self.assertEqual(row.status, "FAIL")
                self.assertIn("%s couldn't start: [error] BepInEx: %s" % (who, text), row.evidence[0])
        for text in ("Skipping [Some Mod 1.1.38] because a newer version exists (Some Mod 1.2.0)",
                     "Plugin [Some Mod 1.1.38] targets a wrong version of BepInEx (5.4.23.2) and might not work"):
            self.assertEqual(says(text, "warning").status, "PASS", text)

    def test_a_mod_that_needs_one_the_lab_keeps_off_is_not_blamed(self):
        """The lab itself is why it didn't start, so the run says nothing about the mod. That is no pass either."""
        off = [{"package": "Owner-Saver", "guids": ["owner.saver"], "needed_by": ["me-somemod"]},
               {"package": "Owner-Net", "guids": ["owner.net"], "needed_by": []}]
        why = "Some Mod 1.1.38 needs Owner-Saver, which the lab keeps off, so this run didn't test it: "

        def left_out(needs):
            return L("Could not load [Some Mod 1.1.38] because it has missing dependencies: " + needs, level="error",
                     source="BepInEx", startup=True)

        def says(*logs, kept_off=off, **args):
            return ev("startup_threw", started(startup_logs=list(logs), kept_off=kept_off), **args)
        no_type = L("TypeLoadException: Failure has occurred while loading a type.", level="error", stack=BY_LOADER,
                    startup=True)
        for what, logs in (("the loader names it", [left_out("owner.saver")]),
                           ("in another case, with a version", [left_out("Owner.Saver (v1.2.0 or newer)")]),
                           ("one of its types is gone", [loading(), no_type])):
            with self.subTest(what):
                row = says(*logs)
                self.assertEqual((row.status, len(row.evidence)), ("INCONCLUSIVE", 1))
                self.assertTrue(row.evidence[0].startswith(why), row.evidence[0])
                self.assertIn(logs[-1]["text"], row.evidence[0], "the error itself stays in sight")
        both = says(left_out("owner.saver, owner.net"))
        self.assertIn("needs Owner-Net and Owner-Saver, which the lab keeps off", both.evidence[0])
        self.assertEqual(says(left_out("owner.saver"), expected=["Some Mod"]).status, "PASS", "it was counted on")

        gone = L(GONE, level="error", stack=BY_LOADER, startup=True)
        null = L(NULL, level="error", stack=BY_LOADER, startup=True)
        in_library = dict(no_type, stack="Other.Need ()" + chr(10) + BY_LOADER)
        in_awake = dict(no_type, plugin="com.Some.Mod", stack="Some.Mod.SomePlugin.Awake ()" + chr(10) + BY_LOADER)
        for what, logs, kept_off in (
                ("one it needs really is missing", [left_out("owner.saver, com.Gone.Lib")], off),
                ("the lab keeps nothing off", [left_out("owner.saver")], []),
                ("an old record, or an unreadable profile", [left_out("owner.saver")], None),
                ("the missing type has a name", [loading(), gone], off),
                ("no type is missing", [loading(), null], off),
                ("it doesn't need the one that is off", [loading("Other 2.0.0"), no_type], off),
                ("its own code was running by then", [loading(), in_library], off),
                ("it did start", [loading(), in_awake], off)):
            with self.subTest(what):
                row = says(*logs, kept_off=kept_off)
                self.assertEqual(row.status, "FAIL")
                self.assertNotIn("the lab keeps off", " ".join(row.evidence))
        row = says(left_out("owner.saver"), loading("Other 2.0.0"), gone)
        self.assertEqual((row.status, row.data["count"]), ("FAIL", 1), "another mod's own error still counts")
        self.assertIn("Other 2.0.0 couldn't start", row.evidence[0])
        self.assertTrue(row.evidence[1].startswith(why))
        row = ev("startup_threw", started(startup_logs=[left_out("owner.saver")], kept_off=off, logs_dropped=3))
        self.assertEqual(row.status, "FAIL", "what nobody read may hold another mod's error")

    def test_what_is_a_mods_own_start(self):
        for frame, its in (
                ("Some.Mod.SomePlugin.Awake () (at <08513dc8>:IL_0000)", True),
                ("  at Some.Mod.SomePlugin.OnEnable () [0x00000] in <08513dc8fc4f45a0982c5f851e90a3ed>:0 ", True),
                ("Some.Mod.SomePlugin:Start()", True),
                ("SomePlugin.Start () (at <08513dc8>:IL_0000)", True),
                ("(wrapper dynamic-method) Some.Mod.SomePlugin.DMD<Some.Mod.SomePlugin::Awake>(Some.Mod.SomePlugin) (at IL_0058)", True),
                ("MonoMod.Utils.DynamicMethodDefinition:Trampoline<Some.Mod.SomePlugin::Start>?1509877246(SomePlugin)", True),
                ("Some.Mod.SomePlugin+<Start>d__5.MoveNext () (at <08513dc8>:IL_0010)", True),
                ("RoR2BepInExPack.VanillaFixes.Fix.Start () (at <08513dc8>:IL_0010)", True),
                ("RoR2.InputBindingDisplayController.OnEnable () (at <431094b8>:IL_003A)", False),
                ("RoR2.UI.MainMenu.MainMenuController:DMD<RoR2.UI.MainMenu.MainMenuController::Start>(MainMenuController)", False),
                ("EntityStates.SpawnTeleporterState.Start () (at <431094b8>:IL_003A)", False),
                ("UnityEngine.UI.Graphic.OnEnable () (at <431094b8>:IL_003A)", False),
                ("TMPro.TextMeshProUGUI.OnEnable () (at <431094b8>:IL_003A)", False),
                ("Rewired.InputManager_Base.Awake () (at <431094b8>:IL_003A)", False),
                ("System.Diagnostics.Process.Start (System.Diagnostics.ProcessStartInfo info) (at <1b2c>:IL_0010)", False),
                ("System.Runtime.CompilerServices.AsyncVoidMethodBuilder:Start(<Check>d__3&)", False),
                ("Some.Mod.Module.SetupAll_PluginStart () (at <08513dc8>:IL_0000)", False),
                ("Some.Mod.Hooks.MainMenuController_Start (On.RoR2.UI.MainMenu.MainMenuController+orig_Start orig)", False),
                ("Some.Mod.SomePlugin.StartRound ()", False),
                ("Some.Mod.SomePlugin+<>c.<Awake>b__5_0 () (at <08513dc8>:IL_0010)", False),
                ("the item called Some.Start (an old one) is gone", False)):
            with self.subTest(frame=frame):
                row = ev("startup_threw", started(threw("Some.Mod.Item.Make ()\n" + frame)))
                self.assertEqual(row.status, "FAIL" if its else "PASS")

    def test_other_errors_are_not_a_mods_broken_start(self):
        for what, rec in (("the game's own", threw(VANILLA)), ("nobody's", threw(plugin=None)),
                          ("a warning", threw(level="warning")), ("in the run", threw(t=180.5))):
            with self.subTest(what):
                self.assertEqual(ev("startup_threw", started(rec)).status, "PASS")

    def test_a_later_run_in_the_same_game_has_the_same_broken_start(self):
        """It holds the lines of the start, marked boot. An error between the runs is none of the start's."""
        between = threw(t=390.0)
        later = started(events=[E("run.start", t=400.0)], logs=[dict(threw(), boot=True), between, L("fine", t=410.0)])
        row = ev("startup_threw", later)
        self.assertEqual((row.status, row.data["count"]), ("FAIL", 1))

    def test_a_game_that_never_began_a_run_is_all_start(self):
        self.assertEqual(ev("startup_threw", started(threw(t=300.0), events=[])).status, "FAIL")

    def test_a_start_nobody_read_is_no_data(self):     # rule 7
        for kind, args in (("startup_threw", {}), ("mod_applied", {"sideload": [PATCH]})):
            row = ev(kind, started(startup_logs=[]), **args)
            self.assertEqual(row.status, "FAIL", kind)
            self.assertIn("no data", row.evidence[0])
        row = ev("mod_applied", started(L("the axe: applied", source="SomePatch"), startup_logs=[]), sideload=[PATCH])
        self.assertIn("no data", row.evidence[0], "it was heard, and not what it said at the start")
        self.assertIn(NULL, ev("startup_threw", started(threw(), startup_logs=[])).evidence[0],
                      "an error that was read is worth more than a part that wasn't")

    def test_an_error_the_scenario_expects(self):
        for name in ("com.some.mod", "Some Mod"):
            row = ev("startup_threw", started(threw()), expected=[name])
            self.assertEqual(row.status, "PASS", name)
            self.assertIn("expected", row.evidence[0])
            self.assertIn(NULL, row.evidence[0])
        self.assertEqual(ev("startup_threw", started(threw()), expected=["Other"]).status, "FAIL")
        both = started(threw(), threw(plugin="com.Other.Mod"))
        row = ev("startup_threw", both, expected=["Some Mod"])
        self.assertEqual((row.status, len(row.evidence)), ("FAIL", 1))
        self.assertIn("Other 2.0.0", row.evidence[0])

    def test_an_expected_error_that_never_came(self):
        """The version that should be broken isn't, so a patch that stops the error has shown nothing."""
        row = ev("startup_threw", started(), expected=["Some Mod"])
        self.assertEqual(row.status, "INCONCLUSIVE")
        self.assertIn("Some Mod", row.evidence[0])
        row = ev("startup_threw", started(threw()), expected=["COM.some.mod", "Other"])
        self.assertEqual(row.status, "INCONCLUSIVE")
        self.assertIn("Other", row.evidence[0])
        self.assertNotIn("some.mod", row.evidence[0])
        self.assertIn(NULL, row.evidence[1], "the one that came is still shown")
        self.assertEqual(ev("startup_threw", started(threw()), expected=["Other"]).status, "FAIL", "an error is an error")
        self.assertIn("no data", ev("startup_threw", started(startup_logs=[]), expected=["Other"]).evidence[0])

    def test_a_side_loaded_mod_that_says_it_did_not_apply(self):
        skipped = "Item setup isolation: .SetupLate threw and was skipped; the next items still load"
        for what, load, rec in (
                ("by its file", PATCH, L(skipped, level="warning", source="SomePatch")),
                ("by its folder", PATCH, L(skipped, level="warning", source="Some Unofficial Patch")),
                ("by one without an author", dict(PATCH, to="patchers/Axes"), L(skipped, level="warning", source="Axes")),
                ("a plugin's own log", PLUGIN, L("The axe: NOT APPLIED, the hook is missing", source="Some Mod")),
                ("a plugin's error", PLUGIN, L("the axe: not applied", level="error", plugin="com.Some.Mod", stack="A.B ()")),
                ("during the run", PLUGIN, L("the axe: not applied", t=190.0, source="Some Mod"))):
            with self.subTest(what):
                row = ev("mod_applied", started(rec), sideload=[load])
                self.assertEqual(row.status, "FAIL")
                self.assertIn(rec["text"], row.evidence[0])
                # A patcher is done before RunPilot loads, so what it says is in the part read back from the log's file.
                row = ev("mod_applied", started(startup_logs=[dict(rec, startup=True, t=0)]), sideload=[load])
                self.assertEqual(row.status, "FAIL")
                self.assertIn(rec["text"], row.evidence[0])
        row = ev("mod_applied", started(L("Two things:", source="SomePatch", stack="one: applied\ntwo: not applied")),
                 sideload=[PATCH])
        self.assertIn("two: not applied", row.evidence[0])

    def test_a_side_loaded_mod_that_applied(self):
        quiet = [L("the axe: applied", source="SomePatch"), L("Something else: not applied", source="Other"),
                 L("a thing was skipped", source="BepInEx"), L("a picture was skipped", source="axe"), L("not applied", source="")]
        for load in (PATCH, PLUGIN):
            self.assertEqual(ev("mod_applied", started(*quiet), sideload=[load]).status, "PASS")
        row = ev("mod_applied", started(), sideload=[PLUGIN])
        self.assertEqual((row.status, "wrote no line" in row.evidence[0]), ("PASS", True), "the game's list has it")
        row = ev("mod_applied", started(L("the old axe was skipped", source="SomePatch")), sideload=[PATCH],
                 **{"except": ["the old axe"]})
        self.assertEqual(row.status, "PASS", "a line the scenario knows about")

    def test_a_side_loaded_mod_nobody_heard_is_no_data(self):     # rule 7
        """It didn't load, or it logs under a name that isn't its file's or its package's."""
        axes = L("the axe: not applied", source="Axes", startup=True)
        none = dict(HELLO, plugins=[])
        for what, vr, loads, dll in (
                ("a patcher that never spoke", started(), [PATCH], "SomePatch.dll"),
                ("one that logs under another name", started(startup_logs=[axes]), [PATCH], "SomePatch.dll"),
                ("a plugin the game doesn't list", started(hello=none), [PLUGIN], "SomeMod.dll"),
                ("a plugin, and no list", started(hello=None), [PLUGIN], "SomeMod.dll"),
                ("one of two", started(L("the axe: applied", source="Some Mod")), [PLUGIN, PATCH], "SomePatch.dll")):
            with self.subTest(what):
                row = ev("mod_applied", vr, sideload=loads)
                self.assertEqual(row.status, "FAIL")
                self.assertIn("no data", row.evidence[0])
                self.assertIn(dll, row.evidence[0])
        self.assertNotIn("SomeMod.dll", row.evidence[0], "that one was heard")
        row = ev("mod_applied", started(startup_logs=[axes]), sideload=[dict(PATCH, log="Axes")])
        self.assertIn("the axe: not applied", row.evidence[0], "the scenario can say which log is its own")
        helper = dict(PATCH, **{"from": "C:/Projects/x/bin/Helper.dll"})
        row = ev("mod_applied", started(L("the axe: applied", source="SomePatch")), sideload=[PATCH, helper])
        self.assertEqual(row.status, "PASS", "a package speaks for the DLLs it brings along")

    def test_a_later_run_still_hears_what_the_patch_said_at_the_start(self):
        said = L("the axe: not applied", source="SomePatch")
        self.assertIn("the axe: not applied", ev("mod_applied", started(dict(said, boot=True)), sideload=[PATCH]).evidence[0])

    def test_dropped_logs_fail_startup_and_mod_applied_as_no_data(self):
        want = "no data: 2 log records were dropped by the game"
        row = ev("startup_threw", started(logs_dropped=2))
        self.assertEqual((row.status, row.evidence), ("FAIL", [want]))
        bad = ev("startup_threw", started(threw(), logs_dropped=2))
        self.assertEqual(bad.status, "FAIL")
        self.assertIn(NULL, bad.evidence[0])
        row = ev("mod_applied", started(L("the axe: applied", source="SomePatch"), logs_dropped=2), sideload=[PATCH])
        self.assertEqual((row.status, row.evidence), ("FAIL", [want]))
        bad = ev("mod_applied", started(L("the axe: not applied", source="SomePatch"), logs_dropped=2), sideload=[PATCH])
        self.assertEqual(bad.status, "FAIL")
        self.assertIn("not applied", bad.evidence[0])


class LeadTests(unittest.TestCase):
    """Where those rows stand: first when they fail, and nowhere when there is nothing to say."""

    def load(self, text):
        folder = Path(tempfile.mkdtemp(prefix="rp-checks-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        (folder / "demo.yaml").write_text(text, encoding="utf-8")
        return scenario.Scenario.load(folder / "demo.yaml")

    def rows(self, *variants, text=SCENARIO):
        rs = {"set_id": "s", "scenario": "demo", "variants": list(variants), "rows": {}, "comparable": None, "diffs": [],
              "held": None}
        return checks.grade(self.load(text), rs)["rows"]

    SIDELOAD = SCENARIO.replace("source: Default}", "source: Default, sideload: [{from: x/SomePatch.dll, to: patchers/P, "
                                                    "md5: '%s'}]}" % ("0" * 32))

    def test_a_clean_start_adds_no_row(self):
        fine = L("the axe: applied", source="SomePatch", startup=True)
        for text, vr in ((SCENARIO, started(variant="patch-on")), (self.SIDELOAD, started(fine, variant="patch-on")),
                         (self.SIDELOAD.replace("SomePatch.dll", "axe.png"), started(variant="patch-on"))):
            rows = self.rows(vr, text=text)["patch-on"]
            self.assertEqual([r["kind"] for r in rows], ["saves_unchanged", "log", "screen"])

    def test_a_mod_that_is_switched_off_has_no_row(self):
        """Nothing of it could apply there. A PASS would say that it did, next to the variant where it didn't."""
        said = L("the axe: not applied", source="SomePatch", startup=True)
        asked = self.SIDELOAD.replace("    - saves_unchanged: {}\n", "    - saves_unchanged: {}\n    - mod_applied: {}\n")
        for text in (self.SIDELOAD, asked):
            rows = self.rows(started(variant="patch-off"), started(said, variant="patch-on"), text=text)
            its = {name: [r["status"] for r in mine if r["kind"] == "mod_applied"] for name, mine in rows.items()}
            self.assertEqual(its, {"patch-off": [], "patch-on": ["FAIL"]})
        row = self.rows(started(variant="patch-on"), text=self.SIDELOAD)["patch-on"][-1]
        self.assertEqual((row["kind"], row["status"]), ("mod_applied", "FAIL"), "on, and nobody heard it")
        self.assertIn("no data", row["evidence"][0])
        row = self.rows(started(variant="patch-off"), text=SCENARIO.replace("all:\n", "all:\n    - mod_applied: {}\n"))
        self.assertIn("no data", row["patch-off"][0]["evidence"][0], "it asks, and side-loads nothing at all")

    def test_a_broken_start_comes_first(self):
        for what, kw in (("in a whole run", {}), ("before the error it led to", {"error": "phase main step 1: no body"})):
            with self.subTest(what):
                rows = self.rows(started(threw(), variant="patch-on", **kw))["patch-on"]
                self.assertEqual((rows[0]["kind"], rows[0]["status"]), ("startup_threw", "FAIL"))
                self.assertGreater(len(rows), 3)
        said = L("the axe: not applied", source="SomePatch")
        rows = self.rows(started(said, variant="patch-on"), text=self.SIDELOAD)["patch-on"]
        self.assertEqual((rows[0]["kind"], rows[0]["status"]), ("mod_applied", "FAIL"))

    def test_a_run_that_never_began_still_says_why(self):
        """run.start failed, or the launch did: the manifest is missing either way."""
        vr = started(threw(), variant="patch-on", manifest=None, events=[], error="run.start failed: internal (500)")
        self.assertEqual([r["name"] for r in self.rows(vr)["patch-on"]][1:], ["the variant ran"])
        self.assertEqual(self.rows(vr)["patch-on"][0]["kind"], "startup_threw")
        vr = V("patch-on", manifest=None, error="the launch failed: Steam isn't running", run_id=None, stop=None, exit=None)
        self.assertEqual([r["name"] for r in self.rows(vr)["patch-on"]], ["the variant ran"], "there was no start to read")
        rows = self.rows(V("patch-on", manifest=None, error="the game ended during the run"))["patch-on"]
        self.assertEqual([r.get("kind") for r in rows], [None, "startup_threw"], "there was one, and nobody read it")
        self.assertIn("no data", rows[1]["evidence"][0])

    def test_a_run_that_never_began_keeps_what_the_scenario_says_about_the_start(self):
        """The error it expects, and the line it knows about, aren't why the game ended."""
        asked = self.SIDELOAD.replace("    - saves_unchanged: {}\n", "    - saves_unchanged: {}\n"
                                      "    - startup_threw: {expected: [Some Mod]}\n    - mod_applied: {except: [the old axe]}\n")
        said = L("the old axe was skipped", source="SomePatch", startup=True)
        broke = dict(variant="patch-on", manifest=None, events=[], error="run.start failed: the game ended")
        rows = self.rows(started(threw(), startup_logs=[said], **broke), text=asked)["patch-on"]
        self.assertEqual([(r.get("kind"), r["status"]) for r in rows],
                         [(None, "FAIL"), ("startup_threw", "PASS"), ("mod_applied", "PASS")])
        other = threw(plugin="com.Other.Mod")
        rows = self.rows(started(other, startup_logs=[said], **broke), text=asked)["patch-on"]
        self.assertEqual((rows[0]["kind"], rows[0]["status"]), ("startup_threw", "FAIL"), "one it doesn't expect still leads")
        failed = V("patch-on", manifest=None, error="the launch failed: Steam isn't running", run_id=None, stop=None, exit=None)
        self.assertEqual([r["name"] for r in self.rows(failed, text=asked)["patch-on"]], ["the variant ran"])

    def test_a_start_nobody_read_fails_a_run_that_broke_off_too(self):     # rule 7
        """What a check misses may lie in the part that wasn't played, and then it is skipped. The start was before that."""
        asked = SCENARIO.replace("    - saves_unchanged: {}\n", "    - saves_unchanged: {}\n    - startup_threw: {}\n")
        for text in (SCENARIO, asked):
            rows = self.rows(V("patch-on", error="phase main step 1: no body"), text=text)["patch-on"]
            row, = [r for r in rows if r.get("kind") == "startup_threw"]
            self.assertEqual(row["status"], "FAIL")
            self.assertIn("no data", row["evidence"][0])

    def test_a_scenario_that_asks_for_them_gets_one_row_each(self):
        text = self.SIDELOAD.replace("    - saves_unchanged: {}\n", "    - saves_unchanged: {}\n    - startup_threw: {}\n"
                                                                    "    - mod_applied: {except: [the old axe]}\n")
        known = L("the old axe was skipped", source="SomePatch")
        rows = self.rows(started(known, variant="patch-on"), text=text)["patch-on"]
        self.assertEqual([r["kind"] for r in rows], ["saves_unchanged", "startup_threw", "mod_applied", "log", "screen"])
        vr = started(L("the axe: not applied", source="SomePatch"), known, variant="patch-on")
        rows = self.rows(vr, text=text)["patch-on"]
        self.assertEqual([r["kind"] for r in rows], ["mod_applied", "saves_unchanged", "startup_threw", "log", "screen"])
        self.assertEqual(len(rows[0]["evidence"]), 1, rows[0])

    def start(self, text, off=(), on=()):
        """What startup_threw says of each variant when these errors came: its statuses, patch-off's and patch-on's."""
        rows = self.rows(started(*off, variant="patch-off"), started(*on, variant="patch-on"), text=text)
        return [[r["status"] for r in rows[v] if r["kind"] == "startup_threw"] for v in ("patch-off", "patch-on")]

    def test_an_expected_error_is_a_row_that_passes(self):
        """A scenario that shows a broken version says so; the reader still sees that it broke."""
        text = SCENARIO.replace("run: {", "expect_startup_errors: {patch-off: com.Some.Mod}\nrun: {")
        self.assertEqual(self.start(text, off=[threw()]), [["PASS"], ["PASS"]])
        self.assertEqual(self.start(text), [["INCONCLUSIVE"], ["PASS"]], "the broken version has to be broken")

    def test_the_patch_under_test_has_to_stop_the_error(self):
        text = SCENARIO.replace("run: {", "expect_startup_errors: {%s: com.Some.Mod}\nrun: {")
        self.assertEqual(self.start(text % "patch-off", off=[threw()], on=[threw()]), [["PASS"], ["FAIL"]])
        self.assertEqual(self.start(text % "all", off=[threw()], on=[threw()]), [["PASS"], ["PASS"]])

    def test_a_variants_own_check_says_what_it_expects(self):
        text = SCENARIO.replace("run: {", "expect_startup_errors: {all: com.Some.Mod}\nrun: {").replace(
            "    - screen: {frame: start-path}\n", "    - startup_threw: {expected: %s}\n")
        self.assertEqual(self.start(text % "[]", off=[threw()], on=[threw()]), [["PASS"], ["FAIL"]])
        self.assertEqual(self.start(text % "Other", off=[threw()], on=[threw()]), [["PASS"], ["FAIL"]])
        self.assertEqual(self.start(text % "Some Mod", off=[threw()], on=[threw()]), [["PASS"], ["PASS"]])

    def test_the_other_variant_shows_that_it_started_well(self):
        rows = self.rows(started(threw(), variant="patch-off"), started(variant="patch-on"))
        self.assertEqual([[r["status"] for r in rows[v] if r["kind"] == "startup_threw"] for v in ("patch-off", "patch-on")],
                         [["FAIL"], ["PASS"]], "next to the one that didn't: an empty cell would say it wasn't checked")


if __name__ == "__main__":
    unittest.main()
