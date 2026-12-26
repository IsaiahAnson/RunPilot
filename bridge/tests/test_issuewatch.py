"""The issue watcher: what one round's events say about the open issues that only show once in a while, the
ledger that outlives the lab's run folders, and the lines rp issues prints."""

import hashlib
import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runpilot import cli, config, issuewatch, jsonio, scenario, steps
from tests import test_scenario
from tests.fake_host import HostTestCase, world_env


def ev(kind, gt, **data):
    return {"kind": kind, "gt": gt, "data": data}


def two_stages(stage2=300.0, charge2=95.0, extra=()):
    """A clean round of the two-stage scenario: stage 1 for 200 s, stage 2 for stage2 s, each teleporter charged."""
    events = [ev("stage.start", 0.0, scene="golemplains"), ev("autopilot.goal", 1.0, goal="SaveUp"),
              ev("teleporter.state", 100.0, state="charging"), ev("teleporter.state", 190.0, state="charged"),
              ev("stage.start", 200.0, scene="ancientloft"),
              ev("teleporter.state", 350.0, state="charging"), ev("teleporter.state", 350.0 + charge2, state="charged"),
              ev("stage.start", 200.0 + stage2, scene="frozenwall")]
    return sorted(events + list(extra), key=lambda e: e["gt"])


def begin(gt=2.0, **over):
    asked = {"stage": 1, "until": {"stage": 3}, "loot": "full", "speed": 1, "charge": "full"}
    return ev("autopilot.begin", gt, **dict(asked, **over))


def scale(gt, value):
    return ev("time.scale", gt, value=value)


class LinesTests(unittest.TestCase):
    def test_only_a_line_feed_ends_a_record(self):
        """The game leaves U+0085 in a text as it is. Cut there, the record was gone and counted as dropped."""
        text = "a%sb" % chr(0x85)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "logs.jsonl"
            path.write_bytes(('{"seq": 1, "text": "%s"}\r\n{"seq": 2}\n{"seq": 3, "te' % text).encode("utf-8"))
            self.assertEqual(issuewatch._lines(path), [{"seq": 1, "text": text}, {"seq": 2}])


def row(run="r1", **over):
    return dict(issuewatch.facts(run, two_stages()), **over)


def paced(*seconds):
    """A row's pace: the five numbers of each stage, from stage 1 on."""
    return {str(i + 1): dict(zip(issuewatch.PACE, five)) for i, five in enumerate(seconds)}


class FactsTests(unittest.TestCase):
    def test_a_clean_round(self):
        f = issuewatch.facts("r1", two_stages())
        self.assertEqual((f["run"], f["autopilot"], f["stages"]), ("r1", True, 3))
        self.assertEqual((f["stage2S"], f["charge2S"]), (300.0, 95.0))
        self.assertEqual((f["chestGiveUps"], f["pickupGiveUps"], f["pickupSwitches"], f["pickupSkips"]), (0, 0, 0, 0))

    def test_a_round_that_ends_on_stage_one_has_no_stage_two_numbers(self):
        f = issuewatch.facts("r1", [ev("stage.start", 0.0), ev("autopilot.goal", 1.0, goal="Loot")])
        self.assertEqual((f["stages"], f["stage2S"], f["charge2S"]), (1, None, None))

    def test_a_round_without_the_autopilot(self):
        self.assertFalse(issuewatch.facts("r1", [ev("stage.start", 0.0), ev("run.start", None, seed="7")])["autopilot"])

    def test_stage_two_charge_is_read_from_stage_two_only(self):
        f = issuewatch.facts("r1", two_stages(charge2=147.0))
        self.assertEqual(f["charge2S"], 147.0)

    def test_a_charge_that_never_ends_has_no_number(self):
        events = [e for e in two_stages() if not (e["kind"] == "teleporter.state" and e["gt"] > 400)]
        self.assertIsNone(issuewatch.facts("r1", events)["charge2S"])

    def test_chest_give_ups_count_the_worst_chest(self):
        stuck = [ev("autopilot.stuck", 210.0 + i, goal="Loot", target="Chest1", id="Chest1#-5", why="out of patience")
                 for i in range(3)]
        stuck.append(ev("autopilot.stuck", 220.0, goal="Loot", target="Chest1", id="Chest1#-9", why="out of patience"))
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=stuck))["chestGiveUps"], 3)

    def test_pickup_give_ups_leave_out_no_path(self):
        stuck = [ev("autopilot.stuck", 50.0, goal="Pickup", target="GenericPickup#-1"),                 # an old build: no why
                 ev("autopilot.stuck", 60.0, goal="Pickup", target="GenericPickup#-2", why="there, not taken"),
                 ev("autopilot.stuck", 70.0, goal="Pickup", target="GenericPickup#-3", why="no path"),
                 ev("autopilot.stuck", 80.0, goal="GoToTeleporter", target="teleporter", why="no closer in 30 s")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=stuck))["pickupGiveUps"], 2)

    def test_pickup_switches_count_per_item(self):
        # To the teleporter, off for item a, back, off for a again, back: four changes for a. Item b: two.
        seq = [("GoToTeleporter", None), ("Pickup", "a"), ("GoToTeleporter", None), ("Pickup", None),
               ("GoToTeleporter", None), ("Pickup", "b"), ("Fight", None), ("Pickup", None), ("GoToTeleporter", None)]
        extra, t = [], 20.0
        for goal, item in seq:
            extra.append(ev("autopilot.goal", t, goal=goal))
            if item:
                extra.append(ev("autopilot.fetch", t + 0.01, target=item, name="GenericPickup"))
            t += 2
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSwitches"], 4)

    def test_a_pickup_on_the_way_is_two_changes(self):
        extra = [ev("autopilot.goal", 20.0, goal="GoToTeleporter"), ev("autopilot.goal", 22.0, goal="Pickup"),
                 ev("autopilot.fetch", 22.0, target="a"), ev("autopilot.goal", 23.0, goal="GoToTeleporter")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSwitches"], 2)

    def test_a_pickup_goal_without_a_known_item_counts_for_no_item(self):
        extra = []
        for i, goal in enumerate(["GoToTeleporter", "Pickup", "GoToTeleporter", "Pickup", "GoToTeleporter"]):
            extra.append(ev("autopilot.goal", 20.0 + i, goal=goal))
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSwitches"], 0)

    def test_a_change_of_item_within_one_pickup_goal_splits_it(self):
        extra = [ev("autopilot.goal", 20.0, goal="GoToTeleporter"), ev("autopilot.goal", 21.0, goal="Pickup"),
                 ev("autopilot.fetch", 21.0, target="a"), ev("autopilot.fetch", 22.0, target="b"),
                 ev("autopilot.goal", 23.0, goal="GoToTeleporter")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSwitches"], 1)

    def test_a_pickup_left_and_dropped_is_one_pickup(self):
        extra = [ev("autopilot.skip", 30.0, target="GenericPickup#-4", item="x", why="needs the interact button"),
                 ev("autopilot.drop", 30.5, target="GenericPickup#-4", why="needs the interact button")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSkips"], 1)

    def test_odd_values_in_events_do_not_raise(self):
        extra = [ev("autopilot.stuck", 30.0, goal="Loot", target=["a"], id=["b"]),
                 ev("autopilot.goal", 31.0, goal="Pickup"), ev("autopilot.fetch", 31.0, target=["c"]),
                 ev("autopilot.skip", 32.0, target={"d": 1}), begin(loot=["near"], speed="2", charge=3),
                 ev("teleporter.state", 33.0, state=["idle"]), ev("autopilot.goal", 34.0, goal={"e": 2}),
                 ev("time.scale", 35.0, value="4")]
        f = issuewatch.facts("r1", two_stages(extra=extra))
        self.assertEqual((f["chestGiveUps"], f["pickupSkips"]), (1, 1))
        self.assertEqual((f["loot"], f["speed"], f["charge"]), (None, None, None))

    def test_pickups_left_for_the_interact_button_are_counted(self):
        extra = [ev("autopilot.skip", 30.0, target="GenericPickup#-4", item="MiscPickupIndex.LunarCoin1",
                    why="needs the interact button"),
                 ev("autopilot.drop", 40.0, target="GenericPickup#-5", why="needs the interact button"),
                 ev("autopilot.drop", 50.0, target="GenericPickup#-6", why="too far")]
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["pickupSkips"], 2)

    def test_a_round_says_how_it_was_played(self):
        f = issuewatch.facts("r1", two_stages(extra=[begin(loot="near", speed=2, charge="after_boss")]))
        self.assertEqual((f["loot"], f["speed"], f["charge"], f["from"]), ("near", 2, "after_boss", 1))
        f = issuewatch.facts("r1", two_stages(extra=[begin()]))
        self.assertEqual((f["loot"], f["speed"], f["charge"], f["from"]), ("full", 1, "full", 1))

    def test_the_begin_event_is_the_games(self):
        plugin = Path(__file__).resolve().parents[2] / "plugin"
        emitted = re.search(r'Emit\("autopilot\.begin", w =>(.*?)\}\);', (plugin / "RunPilot" / "Auto" / "Autopilot.cs").read_text(
            encoding="utf-8"), re.S)
        self.assertIsNotNone(emitted, "Autopilot.cs doesn't emit autopilot.begin")
        self.assertIn("options.Write(w)", emitted.group(1))
        written = re.search(r"public void Write\(JsonWriter w\)(.*?)\n        \}", (plugin / "RunPilot.Core" / "AutopilotRun.cs").read_text(
            encoding="utf-8"), re.S)
        names = re.findall(r'w\.Name\("(\w+)"\)', emitted.group(1) + written.group(1))
        self.assertEqual(sorted(names), sorted(begin()["data"]))
        self.assertEqual(sorted(issuewatch.LOOT), sorted(steps.AUTOPILOT_LOOT))

    def test_a_round_from_before_the_begin_event_says_nothing_of_it(self):
        f = issuewatch.facts("r1", two_stages())
        self.assertEqual((f["loot"], f["speed"], f["charge"], f["from"]), (None, None, None, 1))

    def test_two_starts_in_one_run_give_the_shortcuts_of_both(self):
        second = begin(gt=210.0, stage=2, charge="after_boss")
        f = issuewatch.facts("r1", two_stages(extra=[begin(loot="near", speed=3), second]))
        self.assertEqual((f["loot"], f["speed"], f["charge"], f["from"]), ("near", 3, "after_boss", 1))

    def test_the_speed_is_the_fastest_the_game_ran_in_the_run(self):
        handed_back = ev("input.owner", 420.0, owner="Claude")
        for when, extra, speed in (("never", [begin()], 1),
                                   ("while the autopilot played", [begin(), scale(50.0, 2.5), scale(60.0, 1)], 2.5),
                                   ("before it began", [scale(1.0, 3), scale(1.5, 1), begin()], 3),
                                   ("after it handed back", [begin(), handed_back, scale(430.0, 4)], 4)):
            with self.subTest(when=when):
                self.assertEqual(issuewatch.facts("r1", two_stages(extra=extra))["speed"], speed)
        alone = [ev("stage.start", 0.0), scale(5.0, 4), scale(9.0, 1)]
        self.assertEqual(issuewatch.facts("r1", alone)["speed"], 4)

    def test_a_pause_is_no_speed(self):
        paused = [ev("pause.changed", 1.5, paused=True), begin(speed=0), ev("pause.changed", 4.0, paused=False)]
        self.assertIsNone(issuewatch.facts("r1", two_stages(extra=paused))["speed"])
        self.assertIsNone(issuewatch.facts("r1", [ev("stage.start", 0.0), scale(5.0, 0)])["speed"])
        # The autopilot began in a pause, and the pause screen then brought back the speed from before it.
        self.assertEqual(issuewatch.facts("r1", two_stages(extra=[scale(1.0, 3)] + paused))["speed"], 3)

    def test_a_filled_zone_is_a_charge_that_ended_with_the_boss(self):
        # director.set can come after the autopilot's start, which then said full.
        f = issuewatch.facts("r1", two_stages(extra=[begin(), ev("teleporter.filled", 370.0, charge=0.2)]))
        self.assertEqual(f["charge"], "after_boss")

    def test_the_pace_of_each_stage(self):
        goals = ((11.0, "Loot"), (31.0, "Pickup"), (36.0, "Fight"), (60.0, "SaveUp"), (80.0, "GoToTeleporter"),
                 (220.0, "Loot"))
        extra = [ev("autopilot.goal", gt, goal=g) for gt, g in goals]
        # The first dies before a teleporter is started (a shrine's), the third after the teleporter's own.
        extra += [ev("boss.defeated", gt, name="x") for gt in (20.0, 120.0, 130.0, 380.0)]
        pace = issuewatch.facts("r1", two_stages(extra=extra))["pace"]
        self.assertEqual(pace, paced((100.0, 20.0, 70.0, 30.0, 25.0), (150.0, 30.0, 65.0, 0, 280.0)))

    def test_a_clock_that_stands_still_has_no_pace(self):
        # Level L1 pins the run's clock, so every span on it would be 0.
        events = [dict(e, gt=3.0) for e in two_stages(extra=[begin()])]
        self.assertEqual(issuewatch.facts("r1", events)["pace"], {})

    def test_what_did_not_happen_on_a_stage_has_no_number(self):
        f = issuewatch.facts("r1", [ev("stage.start", 0.0), ev("autopilot.goal", 1.0, goal="Loot"),
                                    ev("teleporter.state", 90.0, state="charging"), ev("run.end", None)])
        self.assertEqual(f["pace"], paced((90.0, None, None, 0, 89.0)))

    def test_the_time_after_a_handover_belongs_to_no_goal(self):
        events = [ev("stage.start", 0.0), ev("autopilot.goal", 10.0, goal="Loot"), ev("input.owner", 30.0, owner="Claude"),
                  ev("run.end", 100.0)]
        self.assertEqual(issuewatch.facts("r1", events)["pace"], paced((None, None, None, 0, 20.0)))

    def test_a_start_on_stage_two_played_only_that_one(self):
        events = [e for e in two_stages(extra=[begin(gt=201.0, stage=2)]) if e["kind"] != "autopilot.goal"]
        f = issuewatch.facts("r1", events)
        self.assertEqual((f["from"], sorted(f["pace"])), (2, ["2"]))

    def test_a_round_that_began_at_the_boss_fight_says_so(self):
        """The teleporter was used before the pilot began, so nobody looted or walked to it on this stage."""
        press = ev("interact", 194.0, object="Teleporter1", id=-7, player=True)
        fight = [ev("autopilot.goal", 194.3, goal="HoldZone"), ev("teleporter.state", 197.0, state="charging"),
                 ev("boss.defeated", 240.0), ev("teleporter.state", 290.0, state="charged"), ev("stage.start", 300.0)]
        f = issuewatch.facts("r1", [ev("stage.start", 0.0), press, begin(gt=194.2)] + fight)
        self.assertTrue(f["fight"])
        self.assertEqual(f["pace"], paced((None, 43.0, 50.0, 0, 0)))
        whole = issuewatch.facts("r1", [ev("stage.start", 0.0), begin(gt=2.0), press] + fight)
        self.assertFalse(whole["fight"])
        self.assertEqual(whole["pace"], paced((197.0, 43.0, 50.0, 0, 0)))

    def test_a_teleporter_used_on_an_earlier_stage_is_no_boss_fight_start(self):
        press = ev("interact", 90.0, object="Teleporter1", player=True)
        events = two_stages(extra=[press, begin(gt=201.0, stage=2)])
        self.assertFalse(issuewatch.facts("r1", events)["fight"])
        nobody = [e for e in events if e["kind"] != "autopilot.goal"]          # the pilot never played stage 1
        self.assertFalse(issuewatch.facts("r1", nobody)["fight"])

    def test_another_thing_used_before_the_pilot_began_is_no_boss_fight_start(self):
        chest = ev("interact", 1.0, object="Chest1(Clone)", player=True)
        self.assertFalse(issuewatch.facts("r1", [ev("stage.start", 0.0), chest, begin(), ev("stage.start", 90.0)])["fight"])

    def test_listener_rebuilds_come_from_the_log(self):
        logs = [{"level": "warning", "text": "RunPilot: the listener failed two self-probes; rebuilding it"},
                {"level": "info", "text": "something else"}]
        self.assertEqual(issuewatch.facts("r1", two_stages(), logs)["listenerRebuilds"], 1)
        self.assertEqual(issuewatch.facts("r1", two_stages())["listenerRebuilds"], 0)


class ReportTests(unittest.TestCase):
    def line(self, rows, issue):
        return next(l for l in issuewatch.report(rows) if l.startswith("#%d " % issue))

    def test_no_rounds(self):
        self.assertEqual(issuewatch.report([]), ["issue watch: no round on file yet"])

    def test_the_first_line_counts_the_rounds(self):
        lines = issuewatch.report([row("20261211-152119-smoke-default"), row("20261211-153640-smoke-default")])
        self.assertEqual(lines[0], "issue watch: 2 rounds on file, 20261211-152119-smoke-default to "
                                   "20261211-153640-smoke-default")

    def test_completed_charges_cannot_certify_the_attempt_streak(self):
        rows = [row("r%02d" % i) for i in range(12)]
        self.assertEqual(self.line(rows, 49), "#49 stage 2 charge of 120 s or more: in 0 of 12 rounds; "
                                              "12 clean in a row among completed charges only")

    def test_a_shown_round_ends_the_streak(self):
        rows = [row("r%02d" % i) for i in range(12)]
        rows[8] = row("r08", charge2S=147.0)
        self.assertEqual(self.line(rows, 49), "#49 stage 2 charge of 120 s or more: in 1 of 12 rounds, last r08; "
                                              "3 clean in a row among completed charges only")

    def test_rounds_that_say_nothing_are_left_out(self):
        rows = [row("r1"), row("r2", stages=1, stage2S=None, charge2S=None), row("r3", autopilot=False)]
        self.assertIn("in 0 of 1 rounds", self.line(rows, 49))

    def test_issue_46_is_a_chest_given_up_on_twice_and_not_a_long_stage(self):
        # A long stage 2 is fine when it finds more to buy (decided 2026-12-12).
        rows = [row("r1", stage2S=600.0), row("r2", chestGiveUps=2), row("r3", chestGiveUps=1), row("r4")]
        self.assertIn("in 1 of 4 rounds, last r2; 2 clean in a row", self.line(rows, 46))
        self.assertNotIn("400", self.line(rows, 46))

    def test_issue_48_is_a_give_up_or_too_many_changes_and_says_the_skips(self):
        rows = [row("r1", pickupGiveUps=1), row("r2", pickupSwitches=4), row("r3", pickupSwitches=2, pickupSkips=1),
                row("r4", pickupSkips=2)]
        line = self.line(rows, 48)
        self.assertIn("in 2 of 4 rounds, last r2; 2 clean in a row, 10 asked", line)
        self.assertTrue(line.endswith("; left for the interact button 3 times in 2 rounds"), line)

    def test_issue_25_counts_every_round(self):
        rows = [row("r1", autopilot=False, stages=1), row("r2", listenerRebuilds=1), row("r3")]
        self.assertIn("in 1 of 3 rounds, last r2; 1 clean in a row", self.line(rows, 25))

    def test_an_old_row_without_a_newer_field_still_reads(self):
        old = row("r1")
        for key in ("pickupSkips", "listenerRebuilds", "loot", "speed", "charge", "from", "pace"):
            del old[key]
        lines = issuewatch.report([old])
        self.assertEqual(len(lines), 2 + len(issuewatch.WATCHES))
        for watch in issuewatch.WATCHES:
            self.assertIn("in 0 of 1 rounds; 1 clean in a row", self.line([old], watch.issue))
        self.assertEqual(lines[-1], "pace: no round on file says it yet")

    def test_a_fast_round_counts_for_no_issue(self):
        fast = dict(speed=2, charge2S=150.0, chestGiveUps=3, pickupGiveUps=2, listenerRebuilds=1)
        rows = [row("r1", speed=1), row("r2", **fast), row("r3", speed=None)]
        for watch in issuewatch.WATCHES:
            self.assertIn("in 0 of 2 rounds; 2 clean in a row", self.line(rows, watch.issue))
        self.assertEqual(issuewatch.report(rows)[0], "issue watch: 3 rounds on file, r1 to r3; 1 ran faster than 1x and "
                                                     "counts for no issue")

    def test_a_round_counts_for_no_issue_whoever_played_it_fast(self):
        rebuilt = [{"text": "RunPilot: the listener failed two self-probes; rebuilding it"}]
        handed_back = ev("input.owner", 420.0, owner="Claude")
        rounds = (("nobody", [ev("stage.start", 0.0), scale(5.0, 4)]),
                  ("after the autopilot", two_stages(extra=[begin(), handed_back, scale(430.0, 4)])),
                  ("from before a pause", two_stages(extra=[scale(1.0, 3), ev("pause.changed", 1.5, paused=True), begin(speed=0)])))
        for who, events in rounds:
            rows = [issuewatch.facts("r1", events, rebuilt), row("r2")]
            with self.subTest(who=who):
                for watch in issuewatch.WATCHES:
                    self.assertIn("in 0 of 1 rounds; 1 clean in a row", self.line(rows, watch.issue))
                self.assertIn("; 1 ran faster than 1x and counts for no issue", issuewatch.report(rows)[0])

    def test_a_charge_that_ended_with_the_boss_says_nothing_of_issue_49(self):
        rows = [row("r1"), row("r2", charge="after_boss", charge2S=35.0), row("r3", charge="full")]
        self.assertIn("in 0 of 2 rounds", self.line(rows, 49))
        self.assertIn("in 0 of 3 rounds", self.line(rows, 46))

    def test_a_round_that_takes_less_loot_says_nothing_of_the_loot_issues(self):
        rows = [row("r1", loot="near"), row("r2", loot="none"), row("r3", loot="full")]
        for issue, counted in ((46, 1), (48, 1), (49, 3)):
            self.assertIn("in 0 of %d rounds" % counted, self.line(rows, issue))

    def test_a_round_that_began_on_stage_two_is_no_two_stage_round(self):
        rows = [row("r1"), row("r2", **{"from": 2})]
        self.assertIn("in 0 of 1 rounds", self.line(rows, 48))
        self.assertIn("in 0 of 2 rounds", self.line(rows, 49))

    def test_a_round_that_began_at_the_boss_fight_says_nothing_of_the_loot_issues(self):
        rows = [row("r1"), row("r2", fight=True)]
        for issue, counted in ((46, 1), (48, 1), (49, 2)):
            self.assertIn("in 0 of %d rounds" % counted, self.line(rows, issue))

    def test_the_pace_line_is_the_last_ten_plain_rounds_and_the_last_round(self):
        old = [row("r%02d" % i, pace=paced((999, 99, 99, 99, 99), (999, 99, 99, 99, 99))) for i in range(5)]
        ten = [row("s%02d" % i, pace=paced((175.4 + i, 18, 72, 60, 34), (266, 35, 60, 0, 118))) for i in range(10)]
        quick = row("t1", loot="near", speed=2, charge="after_boss",
                    pace=paced((90.6, 17, 0.4, 0, 12), (120, 30, None, 0, 20)))
        self.assertEqual(issuewatch.report(old + ten + [quick])[-1],
                         "pace in game seconds (to the teleporter/boss/after it/saving up/looting): "
                         "median of the last 10 plain rounds stage 1 180/18/72/60/34, stage 2 266/35/60/0/118; "
                         "last round t1 (loot near, speed 2, charge after_boss) "
                         "stage 1 91/17/0/0/12, stage 2 120/30/-/0/20")

    def test_a_round_with_any_shortcut_is_no_plain_round(self):
        plain = row("r1", pace=paced((100, 10, 70, 0, 50), (200, 20, 60, 0, 90)))
        for how in ({"loot": "near"}, {"speed": 2}, {"charge": "after_boss"}, {"from": 2}, {"fight": True}):
            with self.subTest(how=how):
                quick = row("r2", pace=paced((900, 90, 90, 90, 90), (900, 90, 90, 90, 90)), **how)
                self.assertIn(": median of the last 1 plain round stage 1 100/10/70/0/50, stage 2 200/20/60/0/90; last round r2 (",
                              issuewatch.report([plain, quick])[-1])

    def test_the_pace_line_without_a_plain_round(self):
        direct = row("r1", loot="full", speed=1, charge="full", **{"from": 2})
        direct["pace"] = {"2": paced((200, 30, 60, 0, 90))["1"]}
        self.assertEqual(issuewatch.report([row("r0", pace={}), direct])[-1],
                         "pace in game seconds (to the teleporter/boss/after it/saving up/looting): no plain round yet; "
                         "last round r1 (from stage 2) stage 2 200/30/60/0/90")

    def test_a_round_that_ended_early_is_no_plain_round(self):
        rows = [row("r1", pace=paced((100, 10, 70, 0, 50), (200, 20, 60, 0, 90))),
                row("r2", stages=2, pace=paced((900, 90, 90, 90, 90)))]
        self.assertTrue(issuewatch.report(rows)[-1].endswith(
            ": median of the last 1 plain round stage 1 100/10/70/0/50, stage 2 200/20/60/0/90; "
            "last round r2 stage 1 900/90/90/90/90"))


class LedgerTests(HostTestCase):
    def paths(self):
        with mock.patch.dict(os.environ, world_env(self.root)):
            return config.load()

    def make_run(self, paths, run_id, events, logs=(), stopped=True):
        folder = paths.lab_root / "runs" / run_id
        folder.mkdir(parents=True)
        if stopped:
            jsonio.write_atomic(folder / "stop.json", {"runId": run_id})
        for e in events:
            jsonio.append_jsonl(folder / "events.jsonl", e)
        for l in logs:
            jsonio.append_jsonl(folder / "logs.jsonl", l)
        return folder

    def test_a_game_is_on_file_whole_or_not_at_all(self):
        """A game counts as recorded once its first row is there, so rows missing after that would never come."""
        paths, run_id, real, calls = self.paths(), "20261213-010000-smoke", jsonio.append_jsonl, []
        self.make_run(paths, run_id, [{"kind": "run.start", "t": t, "data": {}} for t in (10, 20, 30)])

        def append(*args):
            calls.append(args)
            if len(calls) == 2:
                raise OSError("the ledger is in use")
            return real(*args)
        with mock.patch.object(issuewatch.jsonio, "append_jsonl", append):
            try:
                issuewatch.record(paths, run_id)
            except OSError:
                pass
        issuewatch.backfill(paths)
        self.assertEqual([r["run"] for r in issuewatch.rounds(paths)], [run_id, run_id + "#02", run_id + "#03"])

    def test_record_writes_one_row_per_run(self):
        paths = self.paths()
        self.make_run(paths, "20261211-152119-smoke-default", two_stages(charge2=130.0))
        first = issuewatch.record(paths, "20261211-152119-smoke-default")
        self.assertEqual(first["charge2S"], 130.0)
        self.assertIsNone(issuewatch.record(paths, "20261211-152119-smoke-default"))      # already on file
        self.assertEqual([r["run"] for r in issuewatch.rounds(paths)], ["20261211-152119-smoke-default"])

    def test_record_of_a_run_without_events_writes_nothing(self):
        paths = self.paths()
        (paths.lab_root / "runs" / "20261211-000000-smoke-default").mkdir(parents=True)
        self.assertIsNone(issuewatch.record(paths, "20261211-000000-smoke-default"))
        self.assertEqual(issuewatch.rounds(paths), [])

    def test_a_run_that_is_still_live_is_not_recorded(self):
        paths = self.paths()
        folder = self.make_run(paths, "20261211-152119-smoke-default", two_stages()[:3], stopped=False)
        self.assertIsNone(issuewatch.record(paths, "20261211-152119-smoke-default"))
        self.assertEqual(issuewatch.backfill(paths), 0)
        jsonio.write_atomic(folder / "stop.json", {"runId": "20261211-152119-smoke-default"})
        self.assertEqual(issuewatch.backfill(paths), 1)

    def test_a_cut_last_line_is_skipped(self):
        paths = self.paths()
        folder = self.make_run(paths, "20261211-152119-smoke-default", two_stages())
        with open(folder / "events.jsonl", "ab") as f:
            f.write(b'{"kind":"autopilot.stuck","gt":5')
        self.assertEqual(issuewatch.record(paths, "20261211-152119-smoke-default")["stages"], 3)

    def test_every_run_of_a_shared_game_is_a_round_of_its_own(self):
        """Its stages, its clock and its log lines, not the game's: the run clock begins again with each run."""
        paths = self.paths()
        events, t = [{"kind": "harness.ready", "t": 1.0}], 10.0
        for charge in (90.0, 130.0, 90.0):
            events.append({"kind": "run.start", "gt": None})
            events += [dict(e) for e in two_stages(charge2=charge)] + [{"kind": "run.end", "gt": 999.0}]
        for e in events[1:]:
            t += 1.0
            e["t"] = t
        starts = [e["t"] for e in events if e["kind"] == "run.start"]
        logs = [{"text": "the listener died; rebuilding it", "t": at + 0.5} for at in starts[1:]] + [{"text": "no clock"}]
        self.make_run(paths, "20261213-010000-smoke", events, logs=logs)
        first = issuewatch.record(paths, "20261213-010000-smoke")
        rows = issuewatch.rounds(paths)
        self.assertEqual(first, rows[0])
        self.assertEqual([r["run"] for r in rows],
                         ["20261213-010000-smoke", "20261213-010000-smoke#02", "20261213-010000-smoke#03"])
        self.assertEqual([r["stages"] for r in rows], [3, 3, 3])
        self.assertEqual([r["charge2S"] for r in rows], [90.0, 130.0, 90.0])
        self.assertEqual([r["listenerRebuilds"] for r in rows], [0, 1, 1])
        self.assertEqual(issuewatch.backfill(paths), 0, "the game is on file")

    def test_backfill_takes_the_runs_not_on_file_and_keeps_the_order(self):
        paths = self.paths()
        self.make_run(paths, "20261211-153640-smoke-default", two_stages())
        self.make_run(paths, "20261211-152119-smoke-default", two_stages())
        issuewatch.record(paths, "20261211-153640-smoke-default")
        self.assertEqual(issuewatch.backfill(paths), 1)
        self.assertEqual([r["run"] for r in issuewatch.rounds(paths)],
                         ["20261211-152119-smoke-default", "20261211-153640-smoke-default"])
        self.assertEqual(issuewatch.backfill(paths), 0)

    def test_the_ledger_outlives_the_run_folder(self):
        import shutil
        paths = self.paths()
        folder = self.make_run(paths, "20261211-152119-smoke-default", two_stages())
        issuewatch.backfill(paths)
        shutil.rmtree(folder)
        self.assertEqual(issuewatch.backfill(paths), 0)
        self.assertEqual(len(issuewatch.rounds(paths)), 1)

    def test_rp_issues_prints_the_table(self):
        paths = self.paths()
        self.make_run(paths, "20261211-152119-smoke-default", two_stages())
        out = io.StringIO()
        with mock.patch.dict(os.environ, world_env(self.root)):
            code = cli.main(["issues"], out=out)
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 0)
        self.assertTrue(lines[0].endswith("issue watch: 1 round on file, 20261211-152119-smoke-default"), lines)
        self.assertEqual(len(lines), 2 + len(issuewatch.WATCHES))


class ChargeSeriesTests(HostTestCase):
    def setUp(self):
        super().setUp()
        self.paths = config.load(world_env(self.root))
        source = config.REPO_ROOT / "scenarios" / "autopilot-stage2.yaml"
        self.sha = hashlib.sha256(source.read_bytes()).hexdigest()

    def attempt(self, n, seconds=90, **over):
        name = "20261219-1800%02d-autopilot-stage2" % n
        start = dict(ev("run.start", 0), t=n * 500)
        events = [start] + two_stages(charge2=seconds, extra=[begin()])
        manifest = dict(seed=7, runSeedRead=7, level="L0", difficulty="Easy", god="off",
                        survivor="CommandoBody", stage="golemplains", game={"buildId": "123"})
        dlls = {k: "a" * 64 for k in ("RunPilot.dll", "RunPilot.Core.dll", "RunPilot.Guard.dll")}
        variant = dict(run_id="same-game", variant="default", manifest=manifest, events=events,
                       build={"runpilot": dlls}, logs_dropped=0, events_dropped=0)
        checks = [dict(kind=k, status="PASS") for k in ["single_player", "pc_untouched", "saves_unchanged"]]
        return dict(set_id=name, scenario="autopilot-stage2", scenario_file={"sha256": self.sha},
                    variants=[variant], rows={"default": checks}, verdicts={"default": "PASS"}) | over

    def save(self, result):
        path = self.paths.lab_root / "results" / result["set_id"] / "results.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_atomic(path, result)
        return path

    def check(self, count):
        line = issuewatch.charge_series(self.paths)
        self.assertIn("%d/10" % count, line)
        self.assertEqual("met" in line, count == 10)

    def test_ten_full_rounds_even_in_a_shared_game(self):
        for n in range(10):
            self.save(self.attempt(n, seconds=119.98))
        self.check(10)
        self.save(self.attempt(4, seconds=120))
        self.check(5)

    def test_death_or_missing_result_breaks_the_series(self):
        for n in range(10):
            self.save(self.attempt(n))
        path = self.save(self.attempt(8, verdicts={"default": "FAIL"}))
        self.check(1)
        path.write_text("{", encoding="utf-8")
        self.check(1)
        path.unlink()
        self.check(1)

    def test_incomplete_evidence_cannot_count_as_success(self):
        self.save(self.attempt(1))
        for change in ("speed", "safety", "seed", "dropped", "stage", "duplicate", "scenario", "build", "pending"):
            with self.subTest(change=change):
                rs = self.attempt(2)
                v = rs["variants"][0]
                if change == "speed":
                    v["events"].append(scale(451, 2))
                elif change == "safety":
                    rs["rows"]["default"].pop()
                elif change == "seed":
                    v["manifest"]["runSeedRead"] = 1
                elif change == "dropped":
                    v["events_dropped"] = 1
                elif change == "stage":
                    v["events"].pop()
                elif change == "duplicate":
                    v["events"][0]["t"] = 500
                elif change == "scenario":
                    rs["scenario_file"]["sha256"] = "e" * 64
                elif change == "build":
                    v["build"]["runpilot"]["RunPilot.Core.dll"] = "b" * 64
                else:
                    rs["verdicts"]["default"] = "INCONCLUSIVE"
                self.save(rs)
                self.check(1 if change in ("duplicate", "build") else 0)

    def test_rp_issues_reports_series_even_without_the_old_ledger(self):
        self.save(self.attempt(1))
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", return_value=self.paths):
            self.assertEqual(cli.main(["issues"], out=out), 0)
        self.assertIn("1/10", out.getvalue())


class RunnerTests(test_scenario.ScenarioTestCase):
    """Every scenario run feeds the ledger, whatever it was run for."""

    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_a_scenario_run_records_each_run(self):
        with mock.patch.object(issuewatch, "record", return_value=None) as record:
            rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE))
        self.assertEqual([c.args[1] for c in record.call_args_list], [v["run_id"] for v in rs["variants"]])
        self.assertNotIn("watch_error", rs)

    def test_a_ledger_that_cannot_be_written_does_not_lose_the_set(self):
        with mock.patch.object(issuewatch, "record", side_effect=OSError("disk full")):
            rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE))
        self.assertEqual(rs["watch_error"], "the issue watch couldn't record this set: disk full")
        self.assertEqual(jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json")["watch_error"],
                         rs["watch_error"])

    def test_a_refused_ledger_path_does_not_lose_the_set(self):
        with mock.patch.object(issuewatch, "record", side_effect=config.UnsafePathError("refusing to write there")):
            rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE))
        self.assertIn("refusing to write there", rs["watch_error"])
        self.assertIsNotNone(jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json"))

    def test_the_set_is_on_disk_before_the_ledger_is_touched(self):
        seen = []

        def record(paths, run_id):
            seen.append(sorted(p.name for p in (self.P.lab_root / "results").glob("*/results.json")))
            raise TypeError("unhashable")
        with mock.patch.object(issuewatch, "record", record):
            rs = scenario.run(self.P, self.load(test_scenario.ONE_PHASE), variants=["mod-off"])
        self.assertEqual(seen, [["results.json"]])
        self.assertIn("unhashable", rs["watch_error"])

    def test_a_real_round_goes_from_the_run_folder_to_the_printed_table(self):
        real_stop = scenario.launcher.stop

        def stop(paths, handle, *a, **kw):
            result = real_stop(paths, handle, *a, **kw)
            folder = self.P.lab_root / "runs" / handle.run_id
            folder.mkdir(parents=True, exist_ok=True)
            for e in two_stages(charge2=130.0):
                jsonio.append_jsonl(folder / "events.jsonl", e)
            jsonio.write_atomic(folder / "stop.json", {"runId": handle.run_id})
            return result
        with mock.patch.object(scenario.launcher, "stop", stop):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("#49 stage 2 charge of 120 s or more: in 1 of 1 rounds, last 20261209-101500-demo", text)

    def test_a_ledger_that_cannot_be_read_does_not_fail_a_set(self):
        with mock.patch.object(issuewatch, "record", return_value=None), \
                mock.patch.object(issuewatch, "rounds", side_effect=PermissionError("in use")):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertEqual(code, 0, text)
        self.assertIn("the issue watch couldn't read its ledger: in use", text)

    def test_rp_issues_says_when_the_ledger_cannot_be_read(self):
        with mock.patch.object(issuewatch, "backfill", side_effect=PermissionError("in use")):
            code, text = self.run_cli("issues")
        self.assertEqual(code, 1)
        self.assertIn("the issue watch couldn't read its ledger: in use", text)

    def test_rp_scenario_run_prints_the_table_after_an_autopilot_round(self):
        rows = lambda paths: [row("20261209-101500-demo")]
        with mock.patch.object(issuewatch, "rounds", rows), mock.patch.object(issuewatch, "record", return_value=None):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("issue watch: 1 round on file, 20261209-101500-demo", text)
        self.assertIn("#49 stage 2 charge of 120 s or more: in 0 of 1 rounds", text)

    def test_rp_scenario_run_without_an_autopilot_round_prints_no_table(self):
        rows = lambda paths: [row("20261209-101500-demo", autopilot=False), row("20261208-000000-other")]
        with mock.patch.object(issuewatch, "rounds", rows), mock.patch.object(issuewatch, "record", return_value=None):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertNotIn("issue watch", text)

    def test_rp_scenario_run_says_when_the_ledger_could_not_be_written(self):
        with mock.patch.object(issuewatch, "record", side_effect=OSError("disk full")):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("the issue watch couldn't record this set: disk full", text)


if __name__ == "__main__":
    unittest.main()
