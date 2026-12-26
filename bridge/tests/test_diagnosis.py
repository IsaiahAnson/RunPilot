"""Regrade saved evidence without treating a suspected cause as proven."""
from dataclasses import asdict
import tempfile
import unittest
from pathlib import Path

from runpilot import benchmark, benchmark_report as report
from tests.test_benchmark import event, example


class DiagnosisTests(unittest.TestCase):
    case = benchmark.Case("HuntressBody", 37, "golemplains", 1, 1)

    def row(self, *extra, loss=True):
        raw = example(self.case, loss)
        events = raw["variants"][0]["events"]
        events.extend(extra)
        events.sort(key=lambda e: e["gt"])
        return report.measure(asdict(self.case), raw)

    def burst(self, n=7, gap=.5):
        return [event("autopilot.goal", 15+i*gap, goal=("Fight", "Loot")[i % 2],
                      pos=[i, 0, 0], visible=not i % 2, aimChanges=i+1, pathResets=1, walkStops=i//2)
                for i in range(n)]

    def test_diagnosis_keeps_the_cutoff_inclusive_and_stage_local(self):
        trace = [event("stage.start", 0, scene="golemplains"),
                 event("autopilot.goal", 2, goal="Fight"),
                 event("autopilot.goal", 3, goal="Retreat"),
                 event("autopilot.cover", 3, seeking=True),
                 event("character.death", 3, player=True),
                 event("autopilot.cover", 4, seeking=True),
                 event("autopilot.goal", 4, goal="Wait")]
        stage = report.stage(trace, False)
        self.assertEqual((stage["last_goal"], stage["cover_attempts"]), ("Retreat", 1))
        fresh = report.stage([trace[0]], False)
        self.assertIsNone(fresh["last_goal"])
        self.assertEqual(fresh["cover_attempts"], 0)

    def test_switch_burst_measures_movement_and_actual_resets(self):
        s = self.row(*self.burst())["stages"][0]
        self.assertIn(123, s["issues"])
        b, = s["switch_bursts"]
        self.assertEqual(b["goals"], ["Fight", "Loot"])
        self.assertEqual((b["start"], b["end"], b["movement_m"], b["net_m"]), (15, 18, 6, 6))
        self.assertEqual((b["visibility_changes"], b["aim_changes"], b["path_resets"], b["walk_stops"]),
                         (6, 6, 0, 3))

    def test_overlapping_windows_count_once_and_record_backtracking(self):
        samples = self.burst(10, .25)
        samples[-1]["data"]["pos"] = [1, 0, 0]
        b, = self.row(*samples)["stages"][0]["switch_bursts"]
        self.assertEqual((b["samples"], b["net_m"], b["movement_m"]), (10, 1, 15))

    def test_legacy_burst_keeps_unknowns(self):
        samples = self.burst()
        samples[2]["data"] = {"goal": "Fight"}
        b, = self.row(*samples)["stages"][0]["switch_bursts"]
        for field in ("visibility_changes", "movement_m", "aim_changes", "path_resets", "walk_stops"):
            self.assertIsNone(b[field])

    def test_counter_reset_does_not_produce_negative_switch_count(self):
        samples = self.burst()
        samples[4]["data"]["aimChanges"] = 0
        samples[3]["data"]["pos"] = [0, float("nan"), 1]
        b, = self.row(*samples)["stages"][0]["switch_bursts"]
        self.assertIsNone(b["aim_changes"])
        self.assertIsNone(b["movement_m"])

    def test_separate_switch_pairs_and_ignore_late_events(self):
        slow = self.burst(7, .51)
        self.assertFalse(self.row(*slow)["stages"][0]["switch_bursts"])
        later = self.burst()
        for e in later:
            e["gt"] += 60
        self.assertFalse(self.row(*later)["stages"][0]["switch_bursts"])
        other = self.burst()
        for e in other:
            e["gt"] += 6
            if e["data"]["goal"] == "Loot":
                e["data"]["goal"] = "HoldZone"
        self.assertEqual(len(self.row(*self.burst(), *other)["stages"][0]["switch_bursts"]), 2)

    def test_samples_distinguish_commands_damage_and_hp(self):
        s = self.row(event("autopilot.bossFire", 50, held=False),
                     event("autopilot.bossFire", 51, held=True),
                     event("autopilot.bossFire", 53.5, held=False),
                     event("damage.summary", 48, bossDealt=500),
                     event("damage.summary", 52, bossDealt=100.25),
                     event("damage.summary", 57, bossDealt=6.25),
                     event("autopilot.combat", 65, bossVisible=True, bossTarget=True, bossHp=.13),
                     event("autopilot.combat", 72, bossVisible=True, bossTarget=True, bossHp=0),
                     event("damage.summary", 71, bossDealt=999))["stages"][0]
        self.assertEqual(2.5, s["boss_fire_s"])
        self.assertEqual(106.5, s["boss_damage"])
        self.assertEqual(.13, s["last_boss_hp"])
        self.assertEqual(2, s["final_retreat_s"])
        self.assertEqual("Retreat", s["last_goal"])
        self.assertIn(110, s["issues"])
        self.assertNotIn(111, s["issues"])  # no targeting signal from a death alone

    def test_missing_evidence_stays_unknown(self):
        s = self.row()["stages"][0]
        for key in ("boss_fire_s", "last_boss_hp", "boss_damage"):
            self.assertIsNone(s[key])
        self.assertIsNone(self.row(event("damage.summary", 55, bossDealt=float("nan")))["stages"][0]["boss_damage"])
        s = self.row(event("autopilot.bossFire", 50, held=False), event("damage.summary", 55, bossDealt=0))["stages"][0]
        self.assertEqual((0, 0), (s["boss_fire_s"], s["boss_damage"]))

    def test_specific_signals_and_ambiguous_falls(self):
        s = self.row(event("autopilot.fall", 68.5, sawEdge=True), event("autopilot.cover", 69, seeking=True),
                     event("autopilot.goal", 69, goal="Wait"))["stages"][0]
        self.assertIsNone(s["final_retreat_s"])
        self.assertIn(106, s["issues"])
        self.assertNotIn(110, s["issues"])
        self.assertTrue(s["fall_near_death"])
        self.assertEqual(1, s["cover_attempts"])
        self.assertNotIn(106, self.row(event("autopilot.fall", 20, sawEdge=False))["stages"][0]["issues"])

    def test_charge_stage_and_flapping(self):
        for second, expected in [(False, 108), (True, 49)]:
            events = [event("stage.start", 0, scene="snowyforest"), event("teleporter.state", 10, state="charging"),
                      event("teleporter.state", 130, state="charged")]
            s = report.stage(events, True, stage_number=2 if second else 1)
            self.assertIn(expected, s["issues"])
            self.assertNotIn(49 if not second else 108, s["issues"])
        for pair, expected in [(("HoldZone", "Retreat"), True), (("Loot", "Pickup"), False)]:
            s = self.row(*(event("autopilot.goal", 51+i*.25, goal=pair[i % 2]) for i in range(8)), loss=False)["stages"][0]
            self.assertEqual(expected, 110 in s["issues"])

    def test_waiting_for_a_late_boss_is_not_evidence_of_a_zone_detour(self):
        events = [event("stage.start", 0, scene="blackbeach"), event("teleporter.state", 10, state="charging"),
                  event("autopilot.where", 104, zone=.65, charge=1),
                  event("boss.defeated", 157), event("teleporter.state", 157, state="charged")]
        s = report.stage(events, True)
        self.assertNotIn(108, s["issues"])
        self.assertIn("boss", s["follow_up"])
        self.assertIn(49, report.stage(events, True, stage_number=2)["issues"])

    def test_full_zone_searches_and_sightings_have_separate_clocks(self):
        events = [event("stage.start", 350, scene="foggyswamp"),
                  event("teleporter.state", 424.34, state="charging"),
                  event("autopilot.where", 521.02, charge=1),
                  event("autopilot.search", 573.99, point="Center"),
                  event("autopilot.search", 574.99, point="None"),
                  event("autopilot.combat", 580, bossVisible=False),
                  event("autopilot.combat", 583.87, bossVisible=True),
                  event("autopilot.combat", 585.9, bossVisible=True),
                  event("autopilot.search", 604.6, point="LastSight"),
                  event("autopilot.search", 613.96, point="Center"),
                  event("autopilot.combat", 624.59, bossVisible=True),
                  event("boss.defeated", 773.21), event("teleporter.state", 773.26, state="charged")]
        s = report.stage(events, True, stage_number=2)
        self.assertEqual((3, 2), (s["boss_searches"], s["boss_reacquisitions"]))
        self.assertEqual(9.88, s["first_search_to_sight_s"])
        self.assertEqual(252.19, s["full_to_boss_s"])

    def test_walk_to_the_boss_counts_as_a_search(self):
        # Issue 120: the walk along the route to an unseen boss is a search like the other two points.
        events = [event("stage.start", 0, scene="foggyswamp"),
                  event("teleporter.state", 5, state="charging"),
                  event("autopilot.where", 60, charge=1),
                  event("autopilot.search", 65, point="Boss"),
                  event("autopilot.combat", 70, bossVisible=True),
                  event("autopilot.search", 70.5, point="None"),
                  event("boss.defeated", 90), event("teleporter.state", 90.1, state="charged")]
        s = report.stage(events, True)
        self.assertEqual((1, 1), (s["boss_searches"], s["boss_reacquisitions"]))
        self.assertEqual(5, s["first_search_to_sight_s"])

    def test_search_cutoffs_and_missing_sight(self):
        events = [event("stage.start", 0, scene="golemplains"),
                  event("autopilot.search", 1, point="Center"),
                  event("teleporter.state", 5, state="charging"),
                  event("autopilot.where", 10, charge=.99),
                  event("autopilot.combat", 11, bossVisible=True),
                  event("autopilot.search", 12, point="None")]
        self.assertIsNone(report.stage(events, False)["boss_searches"])
        for stop in (event("boss.defeated", 15), event("character.death", 15, player=True),
                     event("teleporter.state", 15, state="charged")):
            s = report.stage(events + [event("autopilot.search", 13, point="Center"),
                                       event("autopilot.combat", 14), stop,
                                       event("autopilot.combat", 16, bossVisible=True),
                                       event("autopilot.search", 17, point="Center")], False)
            self.assertEqual(1, s["boss_searches"])
            self.assertIsNone(s["boss_reacquisitions"])
            self.assertIsNone(s["first_search_to_sight_s"])
            self.assertIsNone(s["full_to_boss_s"])

    def test_paid_chest_needs_matching_player_pickup(self):
        pay = event("purchase", 25, player=True, object="Chest1", reward="A")
        reward = event("autopilot.reward", 27, why="pickup", seconds=2, expected="A")
        for player, item, hits in ((False, "A", 0), (True, "B", 0), (True, "A", 1)):
            s = self.row(pay, event("item.pickup", 26, player=player, item=item), reward)["stages"][0]
            self.assertEqual((1, hits), (s["paid_chests"], s["matched_rewards"]))
        self.assertEqual(0, self.row(pay, reward)["stages"][0]["matched_rewards"])
        self.assertIn(109, self.row(pay)["stages"][0]["issues"])

    def test_output_regrades_and_escapes_diagnosis(self):
        r = self.row(event("autopilot.fall", 68.5, sawEdge=True),
                     event("autopilot.goal", 69, goal="<script>bad</script>"))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            report.write(p, [self.case], [r], None, lambda x: x)
            html = (p / "index.html").read_text(encoding="utf-8")
            self.assertIn("Review the fall", html)
            self.assertIn("#106", html)
            self.assertNotIn("<script>bad", html)
            self.assertIn("boss_damage", (p / "stages.csv").read_text(encoding="utf-8"))
            self.assertIn("first_search_to_sight_s", (p / "stages.csv").read_text(encoding="utf-8"))
            r["status"] = "incomplete"
            report.write(p, [self.case], [r], "incomplete", lambda x: x)
            self.assertNotIn("Review the fall", (p / "index.html").read_text(encoding="utf-8"))

    def stall(self):
        raw = example(self.case, loss=True)
        v = raw["variants"][0]
        why = ("nothing moved forward for 300 game seconds: no chest, item, level, boss or charge, "
               "and no shorter way to the teleporter")
        v["events"] = v["events"][:7] + [
            event("autopilot.goal", 100, goal="HoldZone"),
            event("autopilot.where", 140, charge=1, zone=.9),
            event("autopilot.hopeless", 440, stage=1, goal="HoldZone", why=why)]
        v["error"] = ("phase play step 3 (autopilot): autopilot.start failed: timeout (504): "
                      "the round got nowhere any more (HoldZone on stage 1): " + why)
        v["exit"] = {"reason": "quit-requested", "code": 0}
        return raw

    def test_stalled_attempt_is_a_loss_without_a_player_death(self):
        r = report.measure(asdict(self.case), self.stall())
        self.assertEqual("loss", r["status"])
        s = r["stages"][0]
        self.assertFalse(s["died"])
        self.assertEqual(440, s["duration"])
        self.assertIn("no progress timeout", s["flags"])
        self.assertIn(120, s["issues"])
        self.assertIsNone(s["charge"])

    def test_stall_in_a_fight_at_a_full_meter_keeps_its_issue(self):
        # At a full meter the pilot fights outside the zone too, so the last goal can be Fight (issue 120).
        # That is the issue only while the boss is out of sight, and the last 10 s of rows have to say so.
        def issues(*rows, goal="Fight"):
            raw = self.stall()
            raw["variants"][0]["events"][-1:-1] = [event("autopilot.goal", 400, goal=goal), *rows]
            s = report.measure(asdict(self.case), raw)["stages"][0]
            self.assertIn("no progress timeout", s["flags"])
            return s["issues"]
        def rows(first, last, **data):
            return [event("autopilot.combat", t, **data) for t in range(first, last+1, 2)]
        unseen, seen = rows(428, 438, bossVisible=False), rows(402, 426, bossVisible=True)
        self.assertIn(120, issues(*unseen))
        self.assertIn(120, issues(*seen, *unseen))
        self.assertNotIn(120, issues(*seen))
        self.assertNotIn(120, issues(*unseen, event("autopilot.combat", 439, bossVisible=True)))
        # A boss in sight all the time and out of it in the last row is one it couldn't beat. So are 8 s.
        self.assertNotIn(120, issues(*seen, event("autopilot.combat", 427, bossVisible=False)))
        self.assertNotIn(120, issues(*seen, *unseen[1:]))
        # Out of sight before, and back in between: the 10 s start over.
        self.assertNotIn(120, issues(*rows(402, 414, bossVisible=False), *rows(416, 432, bossVisible=True),
                                     *rows(434, 438, bossVisible=False)))
        # The sample's own last row, at 66 s, is from before the meter was full. It says nothing about the stall.
        self.assertNotIn(120, issues())
        self.assertNotIn(120, issues(*rows(428, 438)))
        self.assertNotIn(120, issues(*rows(428, 438, bossVisible=None)))
        self.assertNotIn(120, issues(*unseen[:3], event("autopilot.combat", 433), *unseen[3:]))
        self.assertNotIn(120, issues(*rows(428, 438, bossVisible=0)))
        # In the zone the tag needs no such rows, as before.
        self.assertIn(120, issues(goal="HoldZone"))
        self.assertIn(120, issues(*seen, goal="HoldZone"))

    def test_rows_before_the_full_meter_say_nothing_about_a_stall(self):
        raw = self.stall()
        raw["variants"][0]["events"][-1:-1] = [event("autopilot.combat", 142, bossVisible=False),
                                               event("autopilot.goal", 400, goal="Fight")]
        events = raw["variants"][0]["events"]
        full = next(i for i, e in enumerate(events) if e["kind"] == "autopilot.where" and e["data"].get("charge") == 1)
        events[full:full] = [event("autopilot.combat", t, bossVisible=False) for t in (120, 130)]
        self.assertNotIn(120, report.measure(asdict(self.case), raw)["stages"][0]["issues"])

    def test_no_progress_never_rescues_incomplete_or_contradictory_evidence(self):
        for key, value in (("error", "timeout"), ("pending", True), ("events_dropped", 1),
                           ("exit", {"reason": "crash", "code": 1}), ("error", None)):
            raw = self.stall()
            raw["variants"][0][key] = value
            self.assertEqual("incomplete", report.measure(asdict(self.case), raw)["status"], key)
        for invalid in ("missing", "safety", "stage", "time", "pass", "death", "held", "different reason"):
            raw = self.stall()
            events = raw["variants"][0]["events"]
            if invalid == "missing":
                events.pop()
            elif invalid == "safety":
                raw["rows"]["default"].pop()
            elif invalid == "stage":
                events[-1]["data"]["stage"] = 2
            elif invalid == "time":
                events[-1]["gt"] = 150
            elif invalid == "pass":
                raw["verdicts"]["default"] = "PASS"
            elif invalid == "death":
                events.append(event("character.death", 441, player=True))
            elif invalid == "held":
                raw["held"] = {"run_id": "held"}
            else:
                events[-1]["data"]["why"] = "clock paused"
            self.assertEqual("incomplete", report.measure(asdict(self.case), raw)["status"], invalid)

    def study(self):
        rows = []
        for seed in range(1, 11):
            for body in benchmark.DEFAULT_BODIES:
                rows.append(dict(status="pass", result=str(len(rows)), game="1", plugin="2", core="3",
                                 survivor=body, seed=seed, scene="snowyforest", stages_requested=2, speed=1,
                                 stages=[dict(cleared=True, paid_chests=1, matched_rewards=1),
                                         dict(cleared=True, charge=95, paid_chests=0, matched_rewards=0)]))
        return rows

    def test_grade_only_comparable_complete_reliability_study(self):
        for key, bad in (("seed", 2), ("result", "2"), ("scene", "blackbeach"), ("speed", 3),
                         ("stages_requested", 1), ("plugin", "4"), ("status", "incomplete")):
            rows = self.study()
            rows[0][key] = bad
            self.assertIsNone(report.scorecard(rows), key)
        self.assertIsNone(report.scorecard(self.study()[:-1]))

    def test_require_ten_consecutive_sub_120_charges(self):
        rows = self.study()
        self.assertEqual(30, report.scorecard(rows)["charge_streak"])
        rows[-3]["stages"][1]["charge"] = 120
        rows[-2].update(status="loss", stages=[dict(cleared=False, paid_chests=0, matched_rewards=0)])
        result = report.scorecard(rows)
        self.assertEqual((29, 29, 1), (result["first"], result["both"], result["charge_streak"]))
        self.assertEqual((29, 29), (result["matched"], result["paid"]))
        rows[-1]["stages"][1]["charge"] = None
        self.assertEqual(0, report.scorecard(rows)["charge_streak"])
