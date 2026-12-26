"""Benchmark trials that start at the boss fight of a recorded round, without a game."""
from dataclasses import asdict, replace
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import yaml

from runpilot import benchmark as bench, benchmark_fights, benchmark_report as report, cli, jsonio, scenario
from tests.fake_host import make_lab
from tests.test_benchmark import event, example

ONE = bench.Case("HuntressBody", 37, "golemplains", 1, 1)
TWO = bench.Case("MercBody", 40, "blackbeach", 2, 1)


def looted(*found):
    return dict(changes=[dict(item=name, delta=n, count=1) for name, n in found])


def recorded(case, loss=False):
    """A whole round with its looting. The game's own Easy helper shows up together with the first pickup."""
    rs = example(case, loss)
    events = [event("session.start", None), event("stage.start", 0, scene=case.scene),
              event("input.owner", 1, owner="Autopilot"),
              event("autopilot.begin", 2, speed=case.speed, charge="full", loot="full", until={"stage": case.stages + 1}),
              event("inventory.changed", 40, **looted(("DrizzlePlayerHelper", 1), ("Hoof", 1))),
              event("player.levelup", 60, level=2),
              event("inventory.changed", 90, **looted(("Syringe", 1))),
              event("player.levelup", 120, level=3),
              event("inventory.changed", 150, **looted(("Hoof", 1))),
              event("teleporter.state", 197.434, state="charging")]
    scene = case.scene
    if case.stages == 2:
        scene = "goolake"
        events += [event("boss.defeated", 240), event("inventory.changed", 250, **looted(("Knurl", 1))),
                   event("teleporter.state", 288, state="charged"), event("stage.complete", 300, scene=case.scene),
                   event("stage.start", 300.504, scene=scene), event("player.levelup", 310, level=4),
                   event("inventory.changed", 400, **looted(("Medkit", 1))),
                   event("teleporter.state", 465.2, state="charging")]
    began = events[-1]["gt"]
    if loss:
        events += [event("character.death", began + 40, player=True), event("run.gameover", began + 42)]
    else:
        events += [event("boss.defeated", began + 50), event("teleporter.state", began + 90, state="charged"),
                   event("stage.complete", began + 95, scene=scene), event("stage.start", began + 95, scene="frozenwall")]
    rs["variants"][0]["events"] = events
    return rs


def fights_of(case, loss=False):
    """The recorded round's fights as the benchmark plans them."""
    events = recorded(case, loss)["variants"][0]["events"]
    return [bench.FightCase(case.survivor, case.seed, case.scene, stage, case.speed, fight)
            for stage, fight in benchmark_fights.read(events, "20261220-010101-bench-aa-0001")]


def fought(case, loss=False):
    """What a trial leaves that started at the fight: the way there, the set-up's answers, then the fight."""
    fight, scenes = case.fight, [case.scene, *case.fight.scenes]
    events = [event("stage.start", 0, scene=case.scene)]
    for before, scene in zip(scenes, scenes[1:]):
        clock = fight.arrived if scene == scenes[-1] else 5
        events += [event("stage.complete", clock, scene=before), event("stage.start", clock, scene=scene)]
    at = fight.at
    events += [event("inventory.changed", at - 3.1, **looted(("DrizzlePlayerHelper", 1), *fight.items)),
               event("interact", at - 2.9, object="Teleporter1", player=True),
               event("input.owner", at - 2.8, owner="Autopilot"),
               event("autopilot.begin", at - 2.8, speed=case.speed, charge="full", loot="full",
                     until={"stage": case.stages + 1}),
               event("teleporter.state", at + .1, state="charging")]
    if loss:
        events += [event("character.death", at + 40.1, player=True), event("run.gameover", at + 42)]
    else:
        events += [event("boss.defeated", at + 50.1), event("teleporter.state", at + 90.1, state="charged"),
                   event("stage.complete", at + 95.1, scene=scenes[-1]),
                   event("stage.start", at + 95.1, scene="frozenwall")]
    answers = {"level": {"level": fight.level}, "clock": {"seconds": at - 3, "stopwatch": "running"}}
    for i, (name, count) in enumerate(fight.items, 1):
        answers["item-%d" % i] = {"item": name, "effective": count, "permanent": count}
    if fight.equipment:
        answers["equipment"] = {"equipment": fight.equipment}
    rs = example(case, loss)
    rs["variants"][0].update(events=events, results=answers)
    return rs


def nova(at):
    """The boss charges a Nova and lets it go 3 s later, with everything the pages have a table for."""
    return [event("autopilot.combat", at, danger="Nova", hp=1),
            event("autopilot.novaImpact", at + 3, tracked=True, searches=2, routes=1,
                  plans=[dict(metres=7, samples=44, arrivalS=.58, blockedS=.596)], probes=96, probeCells=57, passing=7,
                  shelterCells=5, shortCells=3, tenCells=3, withinWalk=3, beforeImpact=1, unknownSpeed=0)]


def warned(case):
    """A won fight with a Nova 20 s in."""
    rs = fought(case)
    rs["variants"][0]["events"][-4:-4] = nova(case.fight.at + 20.1)
    return rs


class ReadTests(unittest.TestCase):
    """Which start a recorded round gives."""

    def read(self, change=lambda events: events, case=ONE, loss=False):
        return benchmark_fights.read(change(recorded(case, loss)["variants"][0]["events"]), "round-1")

    def test_a_round_gives_the_level_items_and_clock_it_started_its_teleporter_with(self):
        (stage, fight), = self.read()
        self.assertEqual((1, 3, 197.43), (stage, fight.level, fight.at))
        self.assertEqual((("Hoof", 2), ("Syringe", 1)), fight.items)
        self.assertEqual((None, (), "round-1"), (fight.equipment, fight.scenes, fight.source))

    def test_a_later_stage_keeps_the_way_there_and_everything_found_so_far(self):
        (_, first), (stage, fight) = self.read(case=TWO)
        self.assertEqual((2, 4, 465.2), (stage, fight.level, fight.at))
        self.assertEqual((("goolake",), 300.5), (fight.scenes, fight.arrived))
        self.assertEqual((("Hoof", 2), ("Syringe", 1), ("Knurl", 1), ("Medkit", 1)), fight.items)
        self.assertEqual(3, first.level)

    def test_a_lost_fight_starts_where_a_won_one_does(self):
        self.assertEqual(self.read(), self.read(loss=True))

    def test_an_item_that_was_used_up_is_not_given_back(self):
        def used(events):
            return events[:-5] + [event("inventory.changed", 160, **looted(("Syringe", -1)))] + events[-5:]
        (_, fight), = self.read(used)
        self.assertEqual((("Hoof", 2),), fight.items)

    def test_equipment_is_the_last_one_the_player_took(self):
        def took(events):
            found = [event("item.pickup", 100 + i, item="EquipmentIndex." + name, player=player)
                     for i, (name, player) in enumerate((("Saw", True), ("Fruit", True), ("Meteor", False)))]
            return events[:-5] + found + events[-5:]
        (_, fight), = self.read(took)
        self.assertEqual("Fruit", fight.equipment)
        self.assertEqual((("Hoof", 2), ("Syringe", 1)), fight.items)

    def test_after_a_pickup_without_a_name_nobody_knows_what_the_player_had(self):
        """An older plugin left some names out. It could have been equipment, which no other event shows."""
        def unnamed(player, *before):
            def change(events):
                i = next(i for i, e in enumerate(events) if e["kind"] in before)
                return events[:i] + [event("item.pickup", events[i]["gt"], item=None, player=player)] + events[i:]
            return change
        self.assertEqual([], self.read(unnamed(True, "teleporter.state")))
        self.assertEqual(1, len(self.read(unnamed(False, "teleporter.state"))))         # an ally's
        self.assertEqual([1], [stage for stage, _ in self.read(unnamed(True, "stage.complete"), TWO)])

    def test_what_the_game_hands_out_itself_is_not_loot(self):
        def helped(events):
            return [event("inventory.changed", 1, **looted(("CaptainDefenseMatrix", 1)))] + events
        self.assertEqual(self.read(), self.read(helped))

    def test_an_item_the_game_may_change_between_stages_needs_a_record_on_the_new_one(self):
        """It turns used-up items back while the player has no body. The event for that comes with the next change."""
        def held(item, seen):
            def change(events):
                kept = [e for e in events if seen or e["kind"] != "inventory.changed" or e["gt"] < 400]
                return [event("inventory.changed", 1, **looted((item, 1)))] + kept
            return [stage for stage, _ in self.read(change, TWO)]
        for item in ("TeleportOnLowHealthConsumed", "PageDieCooldown", "VengefulSpiritRageMode", "CloverVoid"):
            self.assertEqual([1], held(item, False), item)
            self.assertEqual([1, 2], held(item, True), item)
        self.assertEqual([1, 2], held("HealingPotion", False))

    def test_a_used_up_item_that_came_back_in_time_raises_no_doubt(self):
        def back(events):
            lost, won = (event("inventory.changed", t, **looted(("PageDieCooldown", n))) for t, n in ((1, 1), (2, -1)))
            return [lost, won] + [e for e in events if e["kind"] != "inventory.changed" or e["gt"] < 400]
        self.assertEqual([1, 2], [stage for stage, _ in self.read(back, TWO)])

    def test_a_stage_in_doubt_gives_no_later_start_either(self):
        def twice(events):
            kept = [e for e in events if e["kind"] != "inventory.changed" or e["gt"] < 400]
            i = next(i for i, e in enumerate(kept) if e["gt"] == 465.2)
            again = [event("inventory.changed", 470, **looted(("Medkit", 1))), event("teleporter.state", 471, state="charging")]
            return [event("inventory.changed", 1, **looted(("CloverVoid", 1)))] + kept[:i+1] + again + kept[i+1:]
        self.assertEqual([1], [stage for stage, _ in self.read(twice, TWO)])

    def test_a_round_that_never_started_its_teleporter_has_no_fight(self):
        self.assertEqual([], self.read(lambda events: [e for e in events if e["kind"] != "teleporter.state"]))

    def test_a_charge_that_is_reported_twice_is_one_fight(self):
        fights = self.read(lambda events: events[:-4] + [event("teleporter.state", 199, state="charging")] + events[-4:])
        self.assertEqual([197.43], [fight.at for _, fight in fights])


class PlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.first, self.second = fights_of(TWO)

    def phases(self, case):
        path = self.root / "fight.yaml"
        path.write_text(yaml.safe_dump(case.spec("fight"), sort_keys=False), encoding="utf-8")
        return scenario.Scenario.load(path).phases

    def calls(self, case):
        return [(s["arg"]["command"], s["arg"]["args"]) for s in self.phases(case)["setup"]]

    def test_the_scenario_puts_the_player_at_the_recorded_fight(self):
        self.assertEqual([("level.set", {"level": 3}), ("items.give", {"item": "Hoof", "count": 2}),
                          ("items.give", {"item": "Syringe", "count": 1}), ("player.teleport", {"target": "teleporter"}),
                          ("stopwatch.set", {"seconds": 194.43})], self.calls(self.first))

    def test_a_later_stage_is_entered_at_its_recorded_time(self):
        calls = self.calls(self.second)
        self.assertEqual([("stopwatch.set", {"seconds": 300.5}), ("stage.set", {"scene": "goolake"}),
                          ("level.set", {"level": 4})], calls[:3])
        self.assertEqual(("stopwatch.set", {"seconds": 462.2}), calls[-1])

    def test_stages_in_between_are_passed_through_first(self):
        fight = replace(self.second.fight, scenes=("goolake", "frozenwall"))
        calls = self.calls(replace(self.second, stages=3, fight=fight))
        self.assertEqual([("stage.set", {"scene": "goolake"}), ("stopwatch.set", {"seconds": 300.5}),
                          ("stage.set", {"scene": "frozenwall"})], calls[:3])

    def test_equipment_is_given_too(self):
        case = replace(self.first, fight=replace(self.first.fight, equipment="Fruit"))
        self.assertIn(("equipment.give", {"equipment": "Fruit"}), self.calls(case))

    def test_every_answer_the_grading_reads_has_an_id_of_its_own(self):
        ids = [s["id"] for s in self.phases(self.second)["setup"]]
        self.assertEqual(len(ids), len(set(ids)), ids)

    def test_the_pilot_plays_the_fight_by_the_rules_of_a_whole_round(self):
        whole = self.phases(TWO)["play"]
        play = self.phases(self.second)["play"]
        self.assertEqual(["mark", "act", "autopilot"], [s["kind"] for s in play])
        self.assertEqual("teleporter", play[1]["arg"][0]["interact"]["target"])
        self.assertEqual(dict(whole[-1]["arg"], timeout_s=850), play[-1]["arg"])

    def test_a_plan_of_whole_rounds_stays_as_older_versions_read_it(self):
        self.assertEqual({"survivor", "seed", "scene", "stages", "speed"}, set(asdict(ONE)))

    def test_a_saved_fight_is_the_same_case_again(self):
        path = self.root / "plan.json"
        jsonio.write_atomic(path, [asdict(self.first), asdict(self.second)])
        back = bench.saved_plan(path)
        self.assertEqual([self.first, self.second], back)
        self.assertEqual(2, len({self.first, self.second, *back}))

    def test_a_fight_is_never_the_same_case_as_its_whole_round(self):
        self.assertNotEqual(ONE, fights_of(ONE)[0])


class Lab(unittest.TestCase):
    old = "20261219-010101-0000aaaa"
    new = "20261220-010101-0000bbbb"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = make_lab(self.root, "smoke")
        self.base = self.paths.lab_root / "benchmarks"
        self.evidence = {}

    def save(self, ident, *items):
        """A benchmark in the lab. Its archived evidence is what report.load gives for each trial."""
        dest = self.base / ident
        dest.mkdir(parents=True)
        trials = []
        for i, (_, rs) in enumerate(items):
            key = "%s-%d" % (ident, i)
            rs["variants"][0]["build"]["runpilot"]["RunPilot.dll"] = ident[-8:]
            self.evidence[key] = dict(rs, set_id=key)
            trials.append({"status": "pass", "result": key})
        jsonio.write_atomic(dest / "plan.json", [asdict(c) for c, _ in items])
        jsonio.write_atomic(dest / "results.json", {"trials": trials, "requested": len(items)})

    def command(self, *args, play=None):
        out = io.StringIO()
        with mock.patch.object(bench.config, "load", return_value=self.paths), \
                mock.patch.object(bench.report, "load", side_effect=lambda paths, key: self.evidence[key]), \
                mock.patch.object(bench.rounds, "play", side_effect=play) as played:
            code = cli.main(["benchmark", *args], out=out, messages=out)
            if play is None:
                played.assert_not_called()
        return code, out.getvalue()

    def written(self, *known):
        """The one benchmark folder that isn't known yet."""
        dest, = (d for d in self.base.iterdir() if d.name not in known)
        return dest


class CommandTests(Lab):
    def test_fights_are_planned_from_the_recorded_rounds(self):
        never = recorded(replace(ONE, seed=38), True)
        never["variants"][0]["events"] = [e for e in never["variants"][0]["events"] if e["kind"] != "teleporter.state"]
        self.save(self.old, (ONE, recorded(ONE)), (replace(ONE, seed=38), never), (TWO, recorded(TWO, True)))
        code, output = self.command("--fights", self.old, "--dry-run")
        self.assertEqual(0, code, output)
        self.assertIn("recorded rounds 3, boss fights 3, rounds without a usable one 1\n", output)
        lines = [s for s in output.splitlines() if " on " in s]
        self.assertEqual(3, len(lines), output)
        self.assertIn("HuntressBody on golemplains seed 37, stage 1 boss fight at level 3 with 3 items, 1x", output)
        self.assertIn("MercBody on goolake seed 40, stage 2 boss fight at level 4 with 5 items, 1x", output)
        self.assertNotIn("seed 38", output)

    def test_speed_and_repeats_can_be_chosen(self):
        self.save(self.old, (ONE, recorded(ONE)))
        code, output = self.command("--fights", self.old, "--speed", "3", "--repeat", "2", "--dry-run")
        self.assertEqual((0, 2), (code, output.count("with 3 items, 3x")), output)

    def test_what_a_fight_brings_itself_cannot_be_asked_for(self):
        self.save(self.old, (ONE, recorded(ONE)))
        own, many = "a recorded fight brings its own survivor, seed, map and stage", "choose 1 to 1000 repeats"
        for args, why in ((["--seed", "1"], own), (["--seeds", "2"], own), (["--survivors", "core"], own),
                          (["--maps", "golemplains"], own), (["--stages", "1"], own), (["--cross"], own),
                          (["--repeat", "0"], many), (["--repeat", "1001"], many)):
            with self.subTest(args=args):
                code, output = self.command("--fights", self.old, *args, "--dry-run")
                self.assertNotEqual(0, code)
                self.assertIn(why, output)

    def test_more_fights_than_a_plan_holds_are_refused(self):
        self.save(self.old, (ONE, recorded(ONE)), (TWO, recorded(TWO)))
        self.assertEqual(0, self.command("--fights", self.old, "--repeat", "333", "--dry-run", "--limit", "1")[0])
        code, output = self.command("--fights", self.old, "--repeat", "334", "--dry-run", "--limit", "1")
        self.assertNotEqual(0, code)
        self.assertIn("at most 1000 trials", output)

    def test_several_benchmarks_give_each_fight_once(self):
        self.save(self.old, (ONE, recorded(ONE)))
        self.save(self.new, (TWO, recorded(TWO)))
        resumed = self.base / "20261221-010101-0000cccc"
        resumed.mkdir()
        for name in ("plan.json", "results.json"):        # a continued study holds the earlier results again
            jsonio.write_atomic(resumed / name, jsonio.read(self.base / self.old / name))
        code, output = self.command("--fights", self.old, self.new, resumed.name, "--dry-run")
        self.assertEqual(0, code, output)
        self.assertEqual(3, output.count("boss fight at level"), output)

    def test_rounds_without_a_fight_are_no_plan(self):
        rs = recorded(ONE, True)
        rs["variants"][0]["events"] = [e for e in rs["variants"][0]["events"] if e["kind"] != "teleporter.state"]
        self.save(self.old, (ONE, rs))
        code, output = self.command("--fights", self.old, "--dry-run")
        self.assertNotEqual(0, code)
        self.assertIn("none of these rounds gives a boss fight", output)

    def test_a_round_that_was_never_finished_is_left_out(self):
        self.save(self.old, (ONE, recorded(ONE)), (TWO, recorded(TWO)))
        saved = self.base / self.old / "results.json"
        batch = jsonio.read(saved)
        batch["trials"][1]["status"] = "incomplete"
        jsonio.write_atomic(saved, batch)
        self.evidence[self.old + "-1"]["variants"] = []         # the game never got to it
        code, output = self.command("--fights", self.old, "--dry-run")
        self.assertEqual(0, code, output)
        self.assertIn("recorded rounds 1, boss fights 1\n", output)

    def test_fights_cannot_be_taken_from_fights(self):
        case, = fights_of(ONE)
        self.save(self.old, (case, fought(case)))
        code, output = self.command("--fights", self.old, "--dry-run")
        self.assertNotEqual(0, code)
        self.assertIn("--replay", output)

    def test_a_saved_fight_is_checked_like_the_rest_of_a_plan(self):
        case, = fights_of(ONE)
        row = json.loads(json.dumps(asdict(case)))
        path = self.root / "plan.json"
        path.write_text(json.dumps([row]), encoding="utf-8")
        self.assertEqual(0, self.command("--replay", str(path), "--dry-run")[0])
        for bad in (dict(level=0), dict(level=True), dict(level="3"), dict(at=2), dict(at=float("nan")), dict(at="197"),
                    dict(items=[["Hoof", 0]]), dict(items=[["Hoof", 1.5]]), dict(items=[["a\nb", 1]]), dict(items=[["Hoof"]]),
                    dict(items="Hoof"), dict(items=[["Hoof", 1], ["Hoof", 1]]), dict(equipment="two words"),
                    dict(scenes=["goolake"]), dict(scenes="x"), dict(arrived=500), dict(arrived=-1),
                    dict(source="../x"), dict(source=None), dict(steps=[])):
            with self.subTest(bad=bad):
                path.write_text(json.dumps([dict(row, fight=dict(row["fight"], **bad))]), encoding="utf-8")
                self.assertNotEqual(0, self.command("--replay", str(path), "--dry-run")[0])
        for bad in (None, [], "x"):
            path.write_text(json.dumps([dict(row, fight=bad)]), encoding="utf-8")
            self.assertNotEqual(0, self.command("--replay", str(path), "--dry-run")[0], bad)
        later = asdict(fights_of(TWO)[1])
        for scene, fine in (("goolake", True), ("two words", False), (5, False), (None, False)):
            path.write_text(json.dumps([dict(later, fight=dict(later["fight"], scenes=[scene]))]), encoding="utf-8")
            self.assertEqual(fine, self.command("--replay", str(path), "--dry-run")[0] == 0, scene)

    def test_whole_rounds_and_fights_do_not_share_a_plan(self):
        path = self.root / "plan.json"
        jsonio.write_atomic(path, [asdict(ONE), asdict(fights_of(ONE)[0])])
        code, output = self.command("--replay", str(path), "--dry-run")
        self.assertNotEqual(0, code)
        self.assertIn("not both", output)

    def test_a_continued_study_still_takes_no_new_settings(self):
        self.save(self.old, (ONE, recorded(ONE)))
        self.assertEqual(0, self.command("--resume", self.old, "--dry-run")[0])
        self.assertNotEqual(0, self.command("--resume", self.old, "--speed", "3", "--dry-run")[0])

    def test_a_played_batch_can_be_paused_continued_and_its_losses_replayed(self):
        self.save(self.old, (ONE, recorded(ONE)), (TWO, recorded(TWO)))
        known = [self.old]

        def play(paths, jobs, say):
            plan = bench.saved_plan(self.written(*known) / "plan.json")
            for job in jobs:
                case = plan[int(job.sc.name[-4:]) - 1]
                self.assertEqual(["setup", "play"], list(job.sc.phases))
                job.rs = self.evidence[job.sc.name] = dict(fought(case, loss=case.stages == 2), set_id=job.sc.name)
            return [], None

        code, output = self.command("--fights", self.old, "--limit", "2", play=play)
        self.assertEqual(4, code, output)               # paused with one left
        first = self.written(*known)
        known.append(first.name)
        code, output = self.command("--resume", first.name, play=play)
        self.assertEqual(1, code, output)               # a loss counts
        self.assertIn("2 passed, 1 lost, 3 of 3 scored", output)
        self.assertIn("3/3 MercBody on goolake seed 40, stage 2 boss fight", output)       # not only the seed's first map
        dest = self.written(*known)
        lost, = bench.saved_plan(dest / "losses.json")
        self.assertEqual(fights_of(TWO)[1].fight.items, lost.fight.items)
        code, output = self.command("--replay", str(dest / "losses.json"), "--dry-run")
        self.assertEqual(0, code, output)
        self.assertIn("stage 2 boss fight", output)


class GradeTests(unittest.TestCase):
    def setUp(self):
        self.first, self.second = fights_of(TWO)

    def grade(self, case, rs):
        return report.measure(asdict(case), rs)

    def test_a_won_fight_passes_and_its_time_starts_with_the_charge(self):
        for case in (self.first, self.second):
            row = self.grade(case, fought(case))
            self.assertEqual("pass", row["status"])
            stage, = row["stages"]
            self.assertTrue(stage["cleared"])
            self.assertEqual((95.0, 90.0, 50.0), (stage["duration"], stage["charge"], stage["boss"]))
            self.assertEqual((None, None), (stage["to_charge"], stage["fight_before_charge"]))

    def test_a_lost_fight_is_a_loss(self):
        for case in (self.first, self.second):
            row = self.grade(case, fought(case, loss=True))
            self.assertEqual("loss", row["status"])
            self.assertEqual(40.0, row["stages"][0]["duration"])
            self.assertIn("death during charge", row["stages"][0]["flags"])

    def test_only_the_fights_own_stage_is_graded(self):
        row = self.grade(self.second, fought(self.second))
        self.assertEqual(["goolake"], [s["scene"] for s in row["stages"]])

    def test_a_saved_plan_grades_the_same(self):
        row = report.measure(json.loads(json.dumps(asdict(self.second))), fought(self.second))
        self.assertEqual("pass", row["status"])

    def test_a_start_that_cannot_be_confirmed_is_neither_a_win_nor_a_loss(self):
        case = replace(self.second, fight=replace(self.second.fight, equipment="Fruit"))

        def later(v):
            at = next(i for i, e in enumerate(v["events"]) if e["kind"] == "interact")
            for e in v["events"][at:]:
                e["gt"] += 60

        def drop(kind):
            return lambda v: v.update(events=[e for e in v["events"] if e["kind"] != kind
                                              or e["data"].get("state") == "charged"])

        def late_pilot(v):
            i = next(i for i, e in enumerate(v["events"]) if e["kind"] == "autopilot.begin")
            v["events"].insert(i + 1, v["events"].pop(i))

        def dead_first(v):
            i = next(i for i, e in enumerate(v["events"]) if e["data"].get("state") == "charging")
            v["events"].insert(i, event("character.death", v["events"][i]["gt"] - 1, player=True))

        def lost_first(v):
            i = next(i for i, e in enumerate(v["events"]) if e["data"].get("state") == "charging")
            v["events"].insert(i, event("inventory.changed", v["events"][i]["gt"] - 1, **looted(("Hoof", -1))))

        def next_stage(v):
            i = next(i for i, e in enumerate(v["events"]) if e["data"].get("state") == "charging")
            at = v["events"][i]["gt"]
            v["events"][i:i+1] = [event("autopilot.novaImpact", at + 1), event("stage.start", at + 2, scene="frozenwall"),
                                  event("teleporter.state", at + 3, state="charging")]

        def early_charge(v):
            i = next(i for i, e in enumerate(v["events"]) if e["data"].get("state") == "charging")
            v["events"][1:i+1] = v["events"][3:i+1] + v["events"][1:3]

        spoiled = {
            "a charge on the stage before": early_charge,
            "a charge on the stage after": next_stage,
            "a death before the charge": dead_first,
            "an item lost before the charge": lost_first,
            "no answers": lambda v: v.pop("results"),
            "answers that are no answers": lambda v: v.update(results="ok"),
            "another level": lambda v: v["results"]["level"].update(level=2),
            "no level": lambda v: v["results"].pop("level"),
            "fewer items": lambda v: v["results"]["item-1"].update(permanent=1),
            "another item": lambda v: v["results"]["item-2"].update(item="Bear"),
            "an item missing": lambda v: v["results"].pop("item-3"),
            "an empty answer": lambda v: v["results"].update({"item-1": None}),
            "other equipment": lambda v: v["results"]["equipment"].update(equipment="Saw"),
            "another clock": later,
            "no charge": drop("teleporter.state"),
            "the pilot came late": late_pilot,
            "another first map": lambda v: v["events"][0]["data"].update(scene="golemplains"),
            "another map": lambda v: next(e for e in v["events"] if e["data"].get("scene") == "goolake"
                                          and e["kind"] == "stage.start")["data"].update(scene="ancientloft"),
        }
        for loss in (False, True):
            self.assertNotEqual("incomplete", self.grade(case, fought(case, loss))["status"])
            for why, spoil in spoiled.items():
                with self.subTest(why=why, loss=loss):
                    rs = fought(case, loss)
                    spoil(rs["variants"][0])
                    self.assertEqual("incomplete", self.grade(case, rs)["status"])

    def test_an_enemy_that_dies_before_the_charge_changes_nothing(self):
        rs = fought(self.second)
        events = rs["variants"][0]["events"]
        i = next(i for i, e in enumerate(events) if e["data"].get("state") == "charging")
        events.insert(i, event("character.death", events[i]["gt"] - 1, player=False))
        self.assertEqual("pass", self.grade(self.second, rs)["status"])

    def test_warnings_and_blasts_count_from_the_charge_too(self):
        for case in (self.first, self.second):
            stage, = self.grade(case, warned(case))["stages"]
            self.assertEqual([20.0], [w["at_s"] for w in stage["warnings"]])
            self.assertEqual([23.0], [i["at_s"] for i in stage["nova_impacts"]])

    def test_a_fight_that_got_nowhere_is_a_loss_only_after_five_minutes_of_play(self):
        why = ("nothing moved forward for 300 game seconds: no chest, item, level, boss or charge, "
               "and no shorter way to the teleporter")
        for after, status in ((310, "loss"), (290, "incomplete")):      # the clock itself is past 300 in both
            rs = fought(self.second, loss=True)
            v = rs["variants"][0]
            begin = next(e["gt"] for e in v["events"] if e["kind"] == "autopilot.begin")
            v["events"] = v["events"][:-2] + [event("autopilot.hopeless", begin + after, stage=2, goal="HoldZone", why=why)]
            v["error"] = ("phase play step 3 (autopilot): autopilot.start failed: timeout (504): "
                          "the round got nowhere any more (HoldZone on stage 2): " + why)
            v["exit"] = {"reason": "quit-requested", "code": 0}
            self.assertEqual(status, self.grade(self.second, rs)["status"], after)

    def test_a_whole_round_is_never_taken_for_a_fight(self):
        case, = fights_of(ONE)
        self.assertEqual("incomplete", self.grade(case, recorded(ONE))["status"])


class PageTests(Lab):
    def write(self, *trials):
        cases = [c for c, _ in trials]
        rows = [report.measure(asdict(c), dict(fought(c, loss), set_id="trial-%d" % i))
                for i, (c, loss) in enumerate(trials)]
        report.write(self.root, cases, rows, None, str)
        return (self.root / "index.html").read_text(encoding="utf-8")

    def test_the_page_says_that_only_the_fights_were_played(self):
        first, second = fights_of(TWO)
        page = self.write((first, False), (second, True))
        self.assertIn("1 of 2 scored fights were won", page)
        self.assertIn("starts at the teleporter", page)
        self.assertIn("stage 2 fight", page)
        self.assertIn("level 4", page)
        self.assertIn("goolake</td><td>1 / 1", page)
        for wrong in ("cleared stage one", "Stage 1 clears", "Full passes", "full loot"):
            self.assertNotIn(wrong, page)

    def test_what_the_player_had_is_cleaned_like_every_other_text(self):
        case, = fights_of(ONE)
        report.write(self.root, [case], [report.measure(asdict(case), fought(case, True))], None,
                     lambda text: text.replace("Hoof", "[masked]"))
        for name in ("results.json", "losses.json", "index.html"):
            text = (self.root / name).read_text(encoding="utf-8")
            self.assertIn("[masked]", text, name)
            self.assertNotIn("Hoof", text, name)

    def test_warning_times_are_headed_by_what_they_count_from(self):
        case, = fights_of(ONE)
        for trial, rs, yes, no in ((case, warned(case), "Fight s", "Stage s"),
                                   (ONE, example(ONE), "Stage s", "Fight s")):
            if trial is ONE:
                rs["variants"][0]["events"][-4:-4] = nova(66.5)
            report.write(self.root, [trial], [report.measure(asdict(trial), rs)], None, str)
            page = (self.root / "index.html").read_text(encoding="utf-8")
            self.assertEqual((3, 1), (page.count(">%s<" % yes), page.count(">Blast %s<" % yes.lower())))
            self.assertNotIn(">%s<" % no, page)
            self.assertNotIn(">Blast %s<" % no.lower(), page)

    def test_a_whole_rounds_page_is_as_before(self):
        rows = [report.measure(asdict(ONE), example(ONE))]
        report.write(self.root, [ONE], rows, None, str)
        page = (self.root / "index.html").read_text(encoding="utf-8")
        for text in ("1 of 1 scored trials cleared stage one", "Stage 1 clears", "Full passes", "By starting map"):
            self.assertIn(text, page)
        self.assertNotIn("starts at the teleporter", page)

    def test_a_draft_does_not_offer_a_whole_round_as_the_way_to_repeat_a_fight(self):
        _, case = fights_of(TWO)
        self.write((case, True), (replace(case, speed=2), True))
        draft = (self.root / "draft-death-during-charge.md").read_text(encoding="utf-8")
        self.assertNotIn("rp benchmark --seed", draft)
        self.assertIn("stage 2 (goolake)", draft)
        self.assertIn("boss fight", draft)

    def test_the_spreadsheet_names_the_fights_stage(self):
        _, case = fights_of(TWO)
        self.write((case, False))
        with (self.root / "stages.csv").open(encoding="utf-8-sig", newline="") as f:
            row, = csv.DictReader(f)
        self.assertEqual(("2", "goolake", ""), (row["stage"], row["scene"], row["to_charge"]))

    def test_fights_never_count_for_the_release_targets(self):
        cases = [replace(fights_of(replace(TWO, survivor=body, seed=seed))[1])
                 for seed in range(100, 110) for body in bench.DEFAULT_BODIES]
        rows = [report.measure(asdict(c), dict(fought(c), set_id="trial-%d" % i)) for i, c in enumerate(cases)]
        self.assertEqual({"pass"}, {r["status"] for r in rows})
        self.assertIsNone(report.scorecard(rows))


class CompareTests(Lab):
    def test_the_same_fights_are_paired(self):
        first, second = fights_of(TWO)
        self.save(self.old, (first, fought(first)), (second, fought(second, True)))
        self.save(self.new, (second, fought(second)), (first, fought(first)))
        for e in self.evidence[self.new + "-1"]["variants"][0]["events"][-4:]:
            e["gt"] += 7                                 # the boss took longer
        code, output = self.command("--compare", self.old, self.new)
        self.assertEqual(0, code, output)
        self.assertIn("2 matched, 1 improved, 0 regressed, 1 unchanged", output)
        dest = self.written(self.old, self.new)
        a, b = jsonio.read(dest / "comparison.json")["pairs"]
        self.assertEqual(("unchanged", "improved"), (a["change"], b["change"]))
        self.assertEqual({"duration": 7.0, "charge": 7.0, "boss": 7.0}, a["first_clear_deltas"])
        with (dest / "comparison.csv").open(encoding="utf-8-sig", newline="") as f:
            one, two = csv.DictReader(f)
        self.assertEqual(("blackbeach", "1", "7.0"), (one["scene"], one["fight_stage"], one["fight_delta_s"]))
        self.assertEqual(("goolake", "2", ""), (two["scene"], two["fight_stage"], two["fight_delta_s"]))
        self.assertFalse({"stages", "first_stage_delta_s", "to_charge_delta_s"} & set(one))
        page = (dest / "index.html").read_text(encoding="utf-8")
        self.assertIn("Fights won", page)
        self.assertIn("goolake · seed 40 · 1x · stage 2 fight", page)
        for wrong in ("First-stage", "stage one", "Full passes"):
            self.assertNotIn(wrong, page)

    def test_a_fight_is_not_compared_with_a_whole_round(self):
        case, = fights_of(ONE)
        self.save(self.old, (ONE, recorded(ONE)))
        self.save(self.new, (case, fought(case)))
        code, output = self.command("--compare", self.old, self.new)
        self.assertNotEqual(0, code)
        self.assertIn("no matching", output)

    def test_an_observed_action_counts_up_to_the_end_of_the_fight(self):
        _, case = fights_of(TWO)
        for ident, inside in ((self.old, 0), (self.new, 1)):
            rs = fought(case)
            events = rs["variants"][0]["events"]
            events.insert(-4, event("autopilot.cover", case.fight.at + 20, seeking=True)) if inside else None
            events.append(event("autopilot.cover", case.fight.at + 97, seeking=True))        # already on the next stage
            self.save(ident, (case, rs))
        code, output = self.command("--compare", self.old, self.new, "--observe", "autopilot.cover")
        self.assertEqual(0, code, output)
        self.assertIn("Matching events in 0 before and 1 after out of 1 matched trials", output)


if __name__ == "__main__":
    unittest.main()
