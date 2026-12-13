"""What the bridge does with the numbers the game keeps: closing a variant's last window, and the checks that read
windows."""

import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from runpilot import report, scenario, steps
from tests import fake_game
from tests.test_checks import E, S, V, ev
from tests.test_scenario import BASE, ONE_PHASE, ScenarioTestCase

MARKS = [{"name": "fight", "t": 100.0}, {"name": "later", "t": 110.0}, {"name": "end", "t": 120.0}]


def W(window, start, end, *rows, **more):
    """A damage.window event as the game sends it."""
    data = {"window": window, "fromT": start, "toT": end, "rows": list(rows), "truncated": False, "lost": 0, "god": []}
    return E("damage.window", t=end, **dict(data, **more))


def R(attacker="CommandoBody", victim="GolemBody", hits=1, each=10.0, **more):
    """A row of one: hits of `each` damage. The player is a Commando."""
    row = {"attacker": attacker, "byPlayer": attacker == "CommandoBody", "victim": victim,
           "onPlayer": victim == "CommandoBody", "skill": "Primary", "inflictor": attacker, "dot": None, "crit": False,
           "hits": hits, "dealt": hits * each, "raw": hits * each, "toHealth": hits * each, "min": each, "max": each,
           "proc": float(hits), "kills": 0}
    return dict(row, **more)


def closed(t):
    """The bridge's own mark at the end of a variant."""
    return E("harness.mark", t=t, name="variant-end")


def fought(*rows, **more):
    """A Commando's variant with one window, fight to end, that holds the rows."""
    return V(markers=[MARKS[0], MARKS[2]], events=[W("fight", 100.0, 120.0, *rows, **more), closed(120.0)])


def C(window, start, end, *methods, **more):
    """A calls.window event as the game sends it."""
    data = {"window": window, "fromT": start, "toT": end, "methods": list(methods), "failed": [], "sounds": None,
            "truncated": False}
    return E("calls.window", t=end, **dict(data, **more))


def tally(count, first=None, last=None, **more):
    """A count as the game writes it, here outside a run."""
    return dict(more, count=count, firstT=first, lastT=last, firstGt=None, lastGt=None)


def M(name, count, first=None, last=None, short=False):
    """A watched method in a window."""
    return tally(count, first, last, **{"as": name, "short": short})


def heard(name, count, first=None, last=None, ident=0):
    """A sound in a window."""
    return tally(count, first, last, name=name, id=ident)


def called(*methods, **more):
    """A variant with one calls window, fight to end."""
    return V(markers=[MARKS[0], MARKS[2]], events=[C("fight", 100.0, 120.0, *methods, **more), closed(120.0)])


def step(members, after=None, cut=False, **others):
    """A sample step that read beast: {member: {field: points}}, and other targets with it."""
    result = {"series": dict(others, beast=members), "points": 1}
    return {"targets": ["beast"], "afterT": after, "result": dict(result, truncated=True) if cut else result}


class ClosingMarkTests(ScenarioTestCase):
    """The game sends a window's numbers when a mark closes it, so the bridge marks the end of every variant."""

    def windows(self, game, variant):
        """A game that cuts a window at each mark, as the plugin does."""
        at = {"name": "game.start", "t": 0.0}

        def mark(args):
            t = at["t"] + 5
            game.push_event("harness.mark", {"name": args["name"]})
            seq = game._event_seq
            game.push_event("damage.window", {"window": at["name"], "fromT": at["t"], "toT": t, "rows": [],
                                              "truncated": False})
            at.update(name=args["name"], t=t)
            return {"seq": seq, "frame": 7, "t": t}
        game.on_call["harness.mark"] = mark

    def closed(self, v):
        return [e["data"]["window"] for e in v["events"] if e["kind"] == "damage.window"]

    def test_the_last_window_of_a_finished_variant_is_on_record(self):
        self.setup_game = self.windows
        v = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])["variants"][0]
        self.assertIsNone(v["error"])
        self.assertEqual(self.closed(v), ["game.start", "respawn-a"])
        self.assertEqual(self.commands(self.games[0])[-1], "harness.mark")
        self.assertEqual(self.bodies(self.games[0], "harness.mark"), [{"name": "respawn-a"}, {"name": "variant-end"}])
        self.assertEqual([m["name"] for m in v["markers"] if m.get("name")], ["respawn-a"],
                         "the closing mark isn't one of the scenario's")

    def test_a_failed_variant_keeps_its_last_window_too(self):
        self.setup_game = self.windows
        text = BASE + "steps:\n  - mark: fight\n  - tap: special\n  - wait_for: {event: nothing, timeout_s: 0.2}\n"
        v = scenario.run(self.P, self.load(text), variants=["mod-on"])["variants"][0]
        self.assertIn("no nothing event", v["error"])
        self.assertEqual(self.closed(v), ["game.start", "fight"])

    def test_a_closing_mark_that_fails_costs_only_its_window(self):
        def setup(game, variant):
            self.windows(game, variant)
            real = game.on_call["harness.mark"]

            def mark(args):
                if args["name"] == "variant-end":
                    game.push_event("buff.added", {"buff": "late"})          # after the last step
                    raise fake_game.GameError("precondition_failed", 409, "the game isn't single player", True)
                return real(args)
            game.on_call["harness.mark"] = mark
        self.setup_game = setup
        v = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])["variants"][0]
        self.assertIsNone(v["error"])
        self.assertEqual(v["phases"]["main"]["status"], "ok")
        self.assertEqual(self.closed(v), ["game.start"])
        self.assertEqual([e["data"] for e in v["events"] if e["kind"] == "buff.added"], [{"buff": "late"}],
                         "what happened since the last step is on record")

    def test_a_stuck_game_isnt_waited_for_a_second_time(self):
        def setup(game, variant):
            def stick(args):
                game.push_event("buff.added", {"buff": "late"})
                game.health["stalled"] = True
                raise fake_game.GameError("internal", 500, "the command threw")
            game.on_call["player.teleport"] = stick
        self.setup_game = setup
        with mock.patch.object(steps, "STALL_WAIT_S", 30):
            started = steps.time.monotonic()
            v = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])["variants"][0]
        self.assertIn("player.teleport failed", v["error"])
        self.assertLess(steps.time.monotonic() - started, 15)
        self.assertEqual(self.bodies(self.games[0], "harness.mark"), [])
        self.assertEqual([e["data"] for e in v["events"] if e["kind"] == "buff.added"], [{"buff": "late"}],
                         "a stuck game still tells what happened")

    def test_a_game_that_ended_gets_no_closing_mark(self):
        def setup(game, variant):
            def die(args):
                self.handles[0].proc.dead = True
                raise fake_game.GameError("internal", 500, "the command threw")
            game.on_call["player.teleport"] = die
        self.setup_game = setup
        v = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])["variants"][0]
        self.assertIn("the game ended", v["error"])
        self.assertEqual(self.bodies(self.games[0], "harness.mark"), [])


class SampleTests(ScenarioTestCase):
    def test_a_sample_is_kept_with_the_time_of_the_last_event_before_it(self):
        """A step that finds no body has no times of its own, and a check has to know on which side of a mark it was."""
        self.setup_game = lambda game, variant: game.on_call.update(
            {"player.respawn": lambda args: game.push_event("buff.added", {"buff": "x"})})
        v = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])["variants"][0]
        self.assertIsNone(v["error"])
        self.assertEqual(v["samples"][0]["afterT"], next(e["t"] for e in v["events"] if e["kind"] == "buff.added"))


class DamageTests(unittest.TestCase):
    """The damage check: the hits between two marks, from the windows the game sent."""

    def status(self, vr, **args):
        return ev("damage", vr, **args).status

    def no_data(self, row, *words):
        self.assertEqual(row.status, "FAIL", row)
        self.assertTrue(row.evidence[0].startswith("no data: "), row.evidence)
        for word in words:
            self.assertIn(word, row.evidence[0])

    def test_it_adds_up_the_windows_between_two_marks(self):
        vr = V(markers=MARKS, events=[
            W("game.start", 1.0, 90.0), W("run.start", 90.0, 100.0, R(hits=3)), W("fight", 100.0, 110.0, R(hits=4)),
            W("later", 110.0, 120.0, R(hits=5), R(skill="Special", hits=1)), W("end", 120.0, 130.0, R(hits=7)),
            closed(130.0), W("variant-end", 130.0, 140.0, R(hits=50))])
        for args, hits in (({"after": "fight", "before": "end"}, 10), ({"after": "fight", "before": "later"}, 4),
                           ({"after": "later"}, 13), ({"before": "fight"}, 3), ({}, 20)):
            row = ev("damage", vr, hits={"min": hits, "max": hits}, **args)
            self.assertEqual((row.status, row.data["hits"]), ("PASS", hits), args)
            self.assertEqual(self.status(vr, hits={"max": hits - 1}, **args), "FAIL", args)
        row = ev("damage", vr, after="fight", before="end", total={"min": 100, "max": 100}, proc={"min": 10, "max": 10})
        self.assertEqual(row.status, "PASS")
        self.assertIn("10 hits, 100 damage", row.evidence[0])

    def test_names(self):
        vr = fought(R(hits=2), R("EngiTurretBody", byPlayer=True, hits=3, inflictor="EngiTurretBody"),
                    R("GolemBody", "CommandoBody", hits=4, skill="Secondary", inflictor=None),
                    R(hits=5, inflictor="MageIceBombProjectile", skill="Special"),
                    R(None, "BeetleBody", hits=6, inflictor=None, skill="NoneSpecified"),
                    R(hits=7, skill="DOT", dot="Bleed"), R(hits=8, crit=True))
        for args, hits in (({}, 35), ({"attacker": "any", "victim": "any"}, 35), ({"attacker": "player"}, 25),
                           ({"attacker": "CommandoBody"}, 22), ({"attacker": "engi*"}, 3), ({"attacker": "none"}, 6),
                           ({"victim": "player"}, 4), ({"victim": "GolemBody"}, 25), ({"victim": "*b*body"}, 6),
                           ({"inflictor": "*IceBomb*"}, 5), ({"inflictor": "none"}, 10), ({"inflictor": "Ice"}, 0),
                           ({"dot": "bleed"}, 7), ({"dot": "none"}, 28), ({"dot": "*"}, 7), ({"dot": "any"}, 35),
                           ({"crit": True}, 8), ({"crit": False}, 27), ({"attacker": "player", "victim": "BeetleBody"}, 0)):
            self.assertEqual(ev("damage", vr, after="fight", before="end", hits={"min": 0}, **args).data["hits"], hits,
                             args)

    def test_the_words_among_the_names_are_the_same_in_capitals(self):
        vr = fought(R(hits=10), R("GolemBody", "CommandoBody", hits=2, inflictor=None), R(None, "BeetleBody", hits=1, dot="Bleed"))
        for args, hits in (({"attacker": "Player"}, 10), ({"victim": "PLAYER"}, 2), ({"attacker": "None"}, 1),
                           ({"victim": "Any"}, 13), ({"inflictor": "None"}, 3), ({"dot": "NONE"}, 12), ({"dot": "Any"}, 13)):
            row = ev("damage", vr, after="fight", hits={"max": 0}, **args)
            self.assertEqual((row.status, row.data.get("hits")), ("FAIL", hits), args)
            self.assertEqual(row.name, ev("damage", vr, after="fight", hits={"max": 0},
                                          **{k: v.lower() for k, v in args.items()}).name)
        hidden = fought(god=[{"body": "CommandoBody", "player": True}])
        self.no_data(ev("damage", hidden, after="fight", victim="Player", hits={"max": 0}), "god master hides hits")

    def test_skills(self):
        vr = fought(R(hits=1), R(hits=2, skill="Secondary"), R(hits=4, skill="Utility"), R(hits=8, skill="Special"),
                    R(hits=16, skill="Equipment"), R(hits=32, skill="DOT"), R(hits=64, skill="Hazard"),
                    R(hits=128, skill="NoneSpecified"), R(hits=256, skill="Primary, Equipment"),
                    R(hits=512, skill="SkillMask"))
        for skill, hits in (("primary", 769), ("secondary", 514), ("utility", 516), ("special", 520),
                            ("equipment", 272), ("dot", 32), ("hazard", 64), ("none", 128), ("any", 1023)):
            self.assertEqual(ev("damage", vr, after="fight", skill=skill).data["hits"], hits, skill)

    def test_numbers(self):
        vr = fought(R(hits=3, dealt=33.0, min=9.5, max=12.5, proc=1.5), R(hits=1, each=20.0, crit=True))
        for args, status in (({"each": {"min": 9.5, "max": 20}}, "PASS"), ({"each": {"min": 10}}, "FAIL"),
                             ({"each": {"max": 19}}, "FAIL"), ({"crit": False, "each": {"max": 13}}, "PASS"),
                             ({"total": {"min": 53, "max": 53}}, "PASS"), ({"total": {"min": 53.1}}, "FAIL"),
                             ({"total": {"max": 52}}, "FAIL"), ({"proc": {"min": 2.5, "max": 2.5}}, "PASS"),
                             ({"proc": {"max": 2}}, "FAIL"), ({"hits": {"max": 4}, "total": {"min": 60}}, "FAIL")):
            self.assertEqual(self.status(vr, after="fight", **args), status, args)

    def test_it_wants_at_least_one_hit_unless_it_says_otherwise(self):
        vr = fought(R("GolemBody", "CommandoBody", hits=2, each=40.0))
        row = ev("damage", vr, after="fight", attacker="player", total={"max": 500})
        self.assertEqual((row.status, row.expect), ("FAIL", "at least 1 hit; total at most 500"))
        self.assertEqual(row.evidence[0], "0 hits")
        self.assertIn("not counted: GolemBody on CommandoBody", row.evidence[1])     # a name written wrong shows here
        row = ev("damage", vr, after="fight", attacker="player", hits={"max": 0})
        self.assertEqual((row.status, row.expect), ("PASS", "no hits"))
        self.assertIn("not counted: GolemBody on CommandoBody", row.evidence[1])
        self.assertEqual(self.status(fought(), after="fight", hits={"max": 0}), "PASS", "an empty window is no hits")

    def test_a_missing_window_is_no_data(self):
        whole = [W("fight", 100.0, 110.0, R()), W("later", 110.0, 120.0, R())]
        args = dict(after="fight", before="end", hits={"min": 0})
        self.assertEqual(self.status(V(markers=MARKS, events=whole), **args), "PASS")
        for events in ([], whole[:1], whole[1:], [whole[0], W("later", 112.0, 120.0)],
                       [whole[0], W("later", 110.0, 119.0)], [whole[0], W("later", 110.0, 120.0, rows=None)],
                       [W("fight", "100", 110.0), whole[1]], [W("run.start", 90.0, 120.0, R())]):
            self.no_data(ev("damage", V(markers=MARKS, events=events), **args), "damage window")
        self.no_data(ev("damage", V(markers=MARKS, events=whole), hits={"min": 0}), "run's start")
        self.no_data(ev("damage", V(markers=MARKS[:2], events=whole), after="end"), "no marker named end")
        self.no_data(ev("damage", V(markers=MARKS, events=whole), after="later", before="fight"), "isn't after")
        # The closing mark failed: what came after the scenario's last mark, itself an event, isn't known.
        marked = whole + [E("harness.mark", t=m["t"], name=m["name"]) for m in MARKS]
        self.no_data(ev("damage", V(markers=MARKS, events=marked), after="fight"), "never closed")
        self.no_data(ev("damage", V(markers=MARKS, events=whole + [closed(130.0)]), after="fight"), "t=120")

    def test_god_master_hides_hits_on_the_player(self):
        hidden = "no data: god master hides hits; use god: buddha"
        vr = fought(R(hits=5), god=[{"body": "CommandoBody", "player": True}])
        for args in ({"victim": "player"}, {"victim": "player", "hits": {"max": 0}}, {"victim": "CommandoBody"}):
            row = ev("damage", vr, after="fight", **args)
            self.assertEqual((row.status, row.evidence[0]), ("FAIL", hidden), args)
        # The player can be among the victims a check leaves open, also of his own hits (Helfire Tincture).
        for args in ({"attacker": "GolemBody", "hits": {"max": 0}}, {"hits": {"max": 9}}, {"hits": {"min": 9}},
                     {"each": {"max": 10}}, {"attacker": "player", "hits": {"min": 5, "max": 5}},
                     {"attacker": "player", "victim": "any", "total": {"max": 50}}):
            row = ev("damage", vr, after="fight", **args)
            self.assertEqual((row.status, row.evidence[0]), ("FAIL", hidden + ", or name another victim"), args)
        for victim in ("player", "CommandoBody", "*Body"):
            row = ev("damage", vr, after="fight", attacker="player", victim=victim, each={"max": 10}, hits={"min": 0})
            self.assertEqual((row.status, row.evidence[0]), ("FAIL", hidden), victim)
        # What the player does to others isn't hidden, and hidden hits can't undo a minimum that is reached.
        for args in ({"attacker": "player", "victim": "GolemBody", "hits": {"min": 5, "max": 5}},
                     {"victim": "GolemBody", "hits": {"max": 5}}, {"attacker": "player"}, {"hits": {"min": 5}},
                     {"total": {"min": 50}}):
            self.assertEqual(self.status(vr, after="fight", **args), "PASS", args)
        row = ev("damage", vr, after="fight", hits={"max": 4})         # nor a maximum that is passed
        self.assertEqual(row.status, "FAIL")
        self.assertNotIn("no data", row.evidence[0])
        golem = fought(god=[{"body": "GolemBody", "player": False}])
        self.no_data(ev("damage", golem, after="fight", attacker="player", hits={"max": 0}), "GolemBody was in god mode")
        self.assertEqual(self.status(golem, after="fight", victim="player", hits={"max": 0}), "PASS")

    def test_hits_the_game_side_couldnt_tell_are_no_data(self):
        cut = fought(R(hits=5), {"other": True, "hits": 2, "dealt": 9}, truncated=True)
        self.no_data(ev("damage", cut, after="fight", hits={"max": 5}), "500 rows")
        self.assertEqual(self.status(cut, after="fight", hits={"min": 5}), "PASS")
        self.no_data(ev("damage", cut, after="fight", hits={"min": 6}), "500 rows")
        self.no_data(ev("damage", fought(R(), lost=3), after="fight", each={"max": 10}), "3 hits couldn't be read")
        spoiled = fought(R(hits=2, dealt=None, max=None), R(victim="BeetleBody"))
        self.no_data(ev("damage", spoiled, after="fight", total={"min": 1}), "infinite")
        self.no_data(ev("damage", spoiled, after="fight", each={"min": 1}), "infinite")
        self.assertEqual(self.status(spoiled, after="fight", hits={"min": 3}), "PASS")
        self.assertEqual(self.status(spoiled, after="fight", victim="BeetleBody", total={"min": 10}), "PASS")

    def test_health_lost_by_compares_with_the_samples(self):
        hp = {"GolemBody#7": [[100.5, 480], [104.0, 440], [119.0, 380]], "GolemBody#8": [[100.5, 480], [119.0, 480]]}
        args = dict(after="fight", before="end", victim="GolemBody", health_lost_by="beast")

        def row(*rows, samples=hp):
            return ev("damage", dict(fought(*rows), samples=[S("beast", samples)]), **args)
        self.assertEqual(row(R(hits=10)).status, "PASS")
        self.assertEqual(row(R(hits=10, dealt=130.0)).status, "PASS", "what a shield took isn't health")
        self.assertIn("100 of health", row(R(hits=10)).evidence[0])
        for took, status in ((90, "FAIL"), (98.9, "FAIL"), (99, "PASS"), (101, "PASS"), (101.1, "FAIL"), (110, "FAIL")):
            hit = row(R(each=took))
            self.assertEqual(hit.status, status, took)
            self.assertIn("beast lost 100 in the samples, these hits took %s" % took, hit.evidence[1])
        self.no_data(row(R(hits=10), samples={}), "no samples of beast.hp")
        self.no_data(row(R(hits=10), samples={"GolemBody#7": [[90.0, 480], [119.0, 380]]}), "two samples")
        self.no_data(row(R(hits=10, kills=1)), "kill")

    def test_hits_the_game_side_couldnt_tell_leave_the_health_open(self):
        samples = [S("beast", {"GolemBody#7": [[100.5, 480], [119.0, 380]]})]
        for more, why in (({"lost": 3}, "3 hits couldn't be read"), ({"god": [{"body": "GolemBody", "player": False}]}, "god"),
                          ({"rows": [R(each=100), {"other": True, "hits": 2}]}, "500 rows")):
            vr = dict(fought(R(each=100)), samples=samples)
            vr["events"][0]["data"].update(more)
            self.no_data(ev("damage", vr, after="fight", victim="GolemBody", health_lost_by="beast"), why)
            vr["events"][0]["data"]["rows"][0]["toHealth"] = 120          # more hits can't take that back
            row = ev("damage", vr, after="fight", victim="GolemBody", health_lost_by="beast")
            self.assertEqual((row.status, row.evidence[0][:7]), ("FAIL", "1 hit, "), why)

    def test_a_body_that_died_lost_more_than_its_samples_show(self):
        """Whichever hit killed it: the samples stop before it."""
        hp = [[100.5, 480], [104.0, 408]]
        special, kill = R(hits=6, each=12.0, skill="Special"), R(each=500.0, kills=1)

        def row(*steps, rows=(special,)):
            return ev("damage", dict(fought(*rows), samples=list(steps)), after="fight", before="end", skill="special",
                      health_lost_by="beast")
        alive = step({"GolemBody#7": {"hp": hp}})
        self.assertEqual(row(alive).status, "PASS")
        self.no_data(row(step({"GolemBody#7": {"hp": hp, "alive": [[104.5, False]]}})), "GolemBody#7 died or vanished at t=104.5")
        self.no_data(row(alive, step({}, after=105.0)), "GolemBody#7 was gone by the next sample")
        self.no_data(row(alive, rows=(special, kill)), "a GolemBody was killed")
        self.no_data(row(step({"GolemBody#7": {"hp": hp}}, cut=True)), "t=104.0")
        self.assertEqual(row(step({"GolemBody#7": {"hp": hp, "alive": [[120.5, False]]}})).status, "PASS", "after the mark")
        self.assertEqual(row(alive, step({}, after=120.0)).status, "PASS", "after the mark")
        self.assertEqual(row(alive, rows=(special, dict(kill, victim="BeetleBody"))).status, "PASS", "another body's kill")

    def test_a_missing_mark_keeps_the_rows_name_and_expectation(self):
        args = dict(after="fight", before="end", attacker="player", victim="GolemBody", skill="special", crit=True,
                    inflictor="*Javelin*", dot="Bleed", hits={"min": 1, "max": 3}, each={"min": 9.5}, proc={"max": 2})
        have, lack = ev("damage", fought(R()), **args), ev("damage", V(markers=[], events=[]), **args)
        self.assertEqual((lack.name, lack.expect), (have.name, have.expect))
        self.assertEqual(have.name, "damage: player on GolemBody, skill special, inflictor *Javelin*, dot Bleed, crits "
                                    "only, after fight, before end, 1 to 3 hits, each at least 9.5, proc at most 2")
        self.assertEqual(have.expect, "1 to 3 hits; each at least 9.5; proc at most 2")
        self.no_data(lack, "no marker named fight")
        row = ev("damage", fought(), attacker="none", victim="any", skill="any", dot="any", crit=False, hits={"max": 1})
        self.assertEqual((row.name, row.expect), ("damage: no body on anyone, no crits, in the whole run, at most 1 hit",
                                                  "at most 1 hit"))


class CallsTests(unittest.TestCase):
    """The calls check: how often a watched method ran, or a sound was asked for, between two marks."""

    def no_data(self, row, *words):
        self.assertEqual(row.status, "FAIL", row)
        self.assertTrue(row.evidence[0].startswith("no data: "), row.evidence)
        for word in words:
            self.assertIn(word, row.evidence[0])

    def test_it_adds_up_the_windows_between_two_marks(self):
        vr = V(markers=MARKS, events=[
            C("calls.watch", 1.0, 90.0, M("shot", 1, 2.0, 2.0)), C("run.start", 90.0, 100.0, M("shot", 3, 91.0, 99.0)),
            C("fight", 100.0, 110.0, M("other", 70), M("shot", 4, 101.0, 109.0)),
            C("later", 110.0, 120.0, M("shot", 5, 111.0, 119.0), M("other", 0)),
            C("end", 120.0, 130.0, M("shot", 7, 121.0, 129.0)), closed(130.0)])
        for args, count in (({"after": "fight", "before": "end"}, 9), ({"after": "fight", "before": "later"}, 4),
                            ({"after": "later"}, 12), ({"before": "fight"}, 3), ({}, 19)):
            row = ev("calls", vr, of="shot", min=count, max=count, **args)
            self.assertEqual((row.status, row.data["count"]), ("PASS", count), args)
            self.assertEqual(ev("calls", vr, of="shot", max=count - 1, **args).status, "FAIL", args)
            self.assertEqual(ev("calls", vr, of="shot", min=count + 1, **args).status, "FAIL", args)
        row = ev("calls", vr, of="shot", after="fight", before="end")
        self.assertEqual((row.name, row.expect), ("calls: shot, after fight, before end, at least 1 call", "at least 1 call"))
        self.assertEqual(row.evidence, ["shot: 9 calls, the first at t=101, the last at t=119"])

    def test_no_calls_pass_only_while_the_watch_was_in_place(self):
        none = dict(of="shot", after="fight", max=0)
        row = ev("calls", called(M("shot", 0)), **none)
        self.assertEqual((row.status, row.expect, row.evidence), ("PASS", "no calls", ["shot: 0 calls"]))
        self.assertEqual(ev("calls", called(M("shot", 2, 101.0, 102.0)), **none).status, "FAIL")
        self.assertEqual(ev("calls", called(M("shot", 0)), of="shot", after="fight").status, "FAIL", "it wants one call")
        failed = called(failed=[{"as": "shot", "why": "no type Some.Mod in the loaded assemblies"}])
        self.no_data(ev("calls", failed, **none), "the watch couldn't count shot", "no type Some.Mod")
        self.no_data(ev("calls", called(M("other", 0)), **none), "the watch didn't count shot")
        self.no_data(ev("calls", V(markers=MARKS, events=[closed(120.0)]), **none), "calls window")
        # Watched in the first window only: what happened in the other isn't known.
        half = V(markers=MARKS, events=[C("fight", 100.0, 110.0, M("shot", 0)), C("later", 110.0, 120.0), closed(120.0)])
        self.no_data(ev("calls", half, **none), "didn't count shot in the window later")
        for broken in (called(M("shot", None)), called(methods=None), called(failed=None)):
            self.no_data(ev("calls", broken, **none), "can't be read")
        self.no_data(ev("calls", called(M("shot", 0)), of="shot", after="nope", max=0), "no marker named nope")

    def test_a_short_method_may_have_run_unseen(self):
        """A caller compiled before the watch can hold its own copy, so the count is only a lower limit."""
        def row(count, **args):
            return ev("calls", called(M("small", count, short=True)), of="small", after="fight", **args)
        self.no_data(row(0, max=0), "so short")
        self.no_data(row(0), "so short")
        self.no_data(row(2, max=3), "so short")
        self.assertEqual(row(2).status, "PASS")
        bad = row(2, max=1)
        self.assertEqual(bad.status, "FAIL")
        self.assertNotIn("no data", bad.evidence[0])

    def test_sounds(self):
        # FNV-1, 32 bits, over the lowercase name: the id that the engine itself has for it.
        vr = called(sounds=[heard("Play_shot", 3, 101.0, 105.0, 11), heard("Play_shot_big", 1, 103.0, 103.0, 12),
                            heard("Stop_hum", 2, 104.0, 106.0, 13)])
        for of, count in (("sounds.Play_shot", 3), ("sounds.play_SHOT", 3), ("sounds.Play_*", 4), ("sounds.*", 6),
                          ("sounds.*hum*", 2), ("sounds.Play", 0)):
            self.assertEqual(ev("calls", vr, of=of, after="fight", min=0, max=9).data["count"], count, of)
        row = ev("calls", vr, of="sounds.Play_*", after="fight")
        self.assertEqual(row.evidence, ["sounds.Play_*: 4 calls, the first at t=101, the last at t=105",
                                        "Play_shot: 3 calls", "Play_shot_big: 1 call"])
        none = ev("calls", vr, of="sounds.Play_nothing", after="fight")
        self.assertEqual(none.status, "FAIL")
        self.assertIn("not counted: Play_shot: 3 calls", none.evidence)                # a name written wrong shows here
        self.no_data(ev("calls", called(M("shot", 1)), of="sounds.Play_shot", after="fight", max=0), "didn't count sounds")
        failed = called(failed=[{"as": "sounds", "why": "the sound engine's calls can't be counted"}])
        self.no_data(ev("calls", failed, of="sounds.*", after="fight", max=0), "couldn't count sounds")

    def test_a_sound_the_game_names_only_by_number(self):
        init = 1355168291                                                             # the engine's id of "Init"
        vr = called(sounds=[heard(None, 2, 101.0, 102.0, init), heard("Play_a", 1, 103.0, 103.0, 5)])
        for of in ("sounds.Init", "sounds.init"):
            self.assertEqual(ev("calls", vr, of=of, after="fight", min=2, max=2).status, "PASS", of)
        self.assertEqual(ev("calls", vr, of="sounds.Play_b", after="fight", max=0).status, "PASS", "a name has one number")
        # A pattern can't be held against a number, so such a sound may be one that it means.
        self.no_data(ev("calls", vr, of="sounds.Play_*", after="fight", max=1), "2 sounds came without a name")
        self.no_data(ev("calls", vr, of="sounds.Play_*", after="fight", min=2), "2 sounds came without a name")
        self.assertEqual(ev("calls", vr, of="sounds.Play_*", after="fight").status, "PASS")
        self.assertEqual(ev("calls", vr, of="sounds.Play_*", after="fight", max=0).status, "FAIL")
        self.assertEqual(ev("calls", vr, of="sounds.*", after="fight", min=3, max=3).status, "PASS", "all of them")

    def test_more_sounds_than_the_game_keeps_apart(self):
        vr = called(sounds=[heard("Play_a", 1, 101.0, 101.0, 5), tally(40, 102.0, 119.0, other=True)], truncated=True)
        self.no_data(ev("calls", vr, of="sounds.Play_b", after="fight", max=0), "300", "40 sounds")
        self.no_data(ev("calls", vr, of="sounds.Play_b", after="fight"), "40 sounds")
        self.assertEqual(ev("calls", vr, of="sounds.Play_a", after="fight").status, "PASS")
        self.assertEqual(ev("calls", vr, of="sounds.*", after="fight", min=41, max=41).status, "PASS")


class WatchTests(ScenarioTestCase):
    """watch.calls goes to the game before the run starts, so that no caller is compiled without the counters."""
    STEPS = "steps:\n  - mark: fight\n"

    def played(self, watch):
        text = BASE.replace("watch: {projectiles: [Flower], states: [EntityStates.X.Y.Z]}", "watch: " + watch)
        self.setup_game = lambda game, variant: game.on_call.update({"calls.watch": lambda a: {"methods": [], "failed": []}})
        v = scenario.run(self.P, self.load(text + self.STEPS), variants=["mod-on"])["variants"][0]
        self.assertIsNone(v["error"])
        return self.games[-1]

    def test_methods_and_sounds(self):
        shot = {"as": "shot", "type": "Some.Mod+State", "method": "OnEnter"}
        hit = {"as": "hit", "type": "Some.Mod", "method": "Hit", "params": ["System.Int32"]}
        game = self.played("{calls: [{as: shot, type: Some.Mod+State, method: OnEnter}, sounds, "
                           "{as: hit, type: Some.Mod, method: Hit, params: [System.Int32]}]}")
        self.assertEqual(self.commands(game)[:3], ["calls.watch", "run.start", "harness.mark"])
        self.assertEqual(self.bodies(game, "calls.watch"), [{"methods": [shot, hit], "presets": ["sounds"]}])

    def test_the_other_watches_stay_as_they_were(self):
        game = self.played("{projectiles: [Flower], calls: [sounds]}")
        self.assertEqual(self.commands(game)[:3], ["events.watch", "calls.watch", "run.start"])
        self.assertEqual(self.bodies(game, "events.watch"), [{"projectiles": ["Flower"]}])
        self.assertEqual(self.bodies(game, "calls.watch"), [{"methods": [], "presets": ["sounds"]}])
        self.assertEqual(self.commands(self.played("{projectiles: [Flower]}"))[:2], ["events.watch", "run.start"])


class PeekTests(ScenarioTestCase):
    """A call step keeps what state.peek answers for the state check."""
    STEPS = ("steps:\n  - call: {command: state.peek, args: {of: player, path: 'EntityStateMachine[Weapon].state'}}\n"
             "    id: weapon\n")

    def test_a_state_check_grades_the_answer_and_no_value_is_no_data(self):
        idle = "EntityStates.Idle"
        for answer, status in (({"type": idle, "value": {"type": idle}}, "PASS"),
                               ({"why": "there is no component EntityStateMachine"}, "FAIL")):
            with self.subTest(status):
                self.setup_game = lambda game, variant: game.on_call.update({"state.peek": lambda a: dict(answer, t=5.0)})
                v = scenario.run(self.P, self.load(BASE + self.STEPS), variants=["mod-on"])["variants"][0]
                self.assertIsNone(v["error"])
                self.assertEqual(self.bodies(self.games[-1], "state.peek"),
                                 [{"of": "player", "path": "EntityStateMachine[Weapon].state"}])
                row = ev("state", v, path="results.weapon.type", op="eq", value=idle)
                self.assertEqual(row.status, status)
                self.assertIn(idle if status == "PASS" else "no data", row.evidence[0])


class OwnScenarioTests(unittest.TestCase):
    def test_every_scenario_of_the_repo_loads(self):
        files = sorted((Path(__file__).resolve().parents[2] / "scenarios").glob("*.yaml"))
        self.assertIn("sight-proof.yaml", [f.name for f in files])
        for f in files:
            with self.subTest(f.name):
                self.assertGreater(scenario.Scenario.load(f).check_count, 0)


class SeriesNumberTests(unittest.TestCase):
    """Numbers in the series check, next to the words it knows."""
    HP = {"GolemBody#7": [[99.0, 500], [100.5, 480], [105.0, 430.5], [119.0, 380.2], [121.0, 10]]}

    def row(self, samples=None, **args):
        return ev("series", V(markers=MARKS, samples=[S("beast", samples or self.HP)]), of="beast.hp",
                  **dict(dict(after="fight", before="end"), **args))

    def test_each_number(self):
        for args, status in ((dict(min=380.2, max=480), "PASS"), (dict(min=381), "FAIL"), (dict(max=479.9), "FAIL"),
                             (dict(first={"min": 480, "max": 480}), "PASS"), (dict(first={"max": 479}), "FAIL"),
                             (dict(last={"min": 380.2, "max": 380.2}), "PASS"), (dict(last={"min": 400}), "FAIL"),
                             (dict(change={"min": -99.8, "max": -99.8}), "PASS"), (dict(change={"max": -100}), "FAIL"),
                             (dict(change={"min": -50}), "FAIL"), (dict(min=0, change={"max": -90}), "PASS"),
                             (dict(min=400, change={"max": -90}), "FAIL")):
            self.assertEqual(self.row(**args).status, status, args)

    def test_every_member_has_to_fit(self):
        two = dict(self.HP, **{"GolemBody#8": [[100.5, 480], [119.0, 480]]})
        row = self.row(two, change={"max": -90})
        self.assertEqual((row.status, row.data["failed"]), ("FAIL", ["GolemBody#8"]))
        self.assertEqual(self.row(two, min=380).status, "PASS")

    def test_before_is_an_edge_like_after(self):
        self.assertEqual(self.row(min=300).status, "PASS")
        self.assertEqual(self.row(before="later", last={"min": 430.5, "max": 430.5}).status, "PASS")
        self.assertEqual(ev("series", V(markers=MARKS, samples=[S("beast", self.HP)]), of="beast.hp", before="fight",
                            min=500).status, "PASS")
        self.assertEqual(self.row(after="later", before="fight", min=0).evidence,
                         ["no data: no samples of beast.hp for GolemBody#7 in that window"])
        self.assertEqual(self.row(before="nope", min=0).evidence, ["no data: no marker named nope"])

    def test_the_evidence_shows_the_values(self):
        row = self.row(change={"max": -90})
        self.assertEqual(row.evidence, ["GolemBody#7: first 480, last 380.2, change -99.8, lowest 380.2, highest 480 "
                                        "over 3 samples"])
        row = self.row(min=400, max=450, last={"max": 300})
        self.assertEqual(row.evidence, ["GolemBody#7: first 480, last 380.2, change -99.8, lowest 380.2, highest 480 "
                                        "over 3 samples; outside: every sample, last"])
        self.assertEqual(row.name, "series: beast.hp after fight before end, every sample 400 to 450, last at most 300")
        self.assertEqual(row.expect, "every sample 400 to 450; last at most 300")

    def test_a_word_and_numbers_both_count(self):
        self.assertEqual(self.row(expect="decreasing", change={"min": -100}).status, "PASS")
        self.assertEqual(self.row(expect="decreasing", change={"max": -100}).status, "FAIL")
        self.assertEqual(self.row(expect="increasing", change={"min": -100}).status, "FAIL")
        row = self.row(expect="decreasing", change={"min": -100})
        self.assertEqual((row.name, row.expect), ("series: beast.hp decreasing after fight before end, change at least -100",
                                                  "every member ends below its baseline; change at least -100"))
        # A word alone reads as it always did.
        row = self.row(before=None, expect="decreasing")
        self.assertEqual((row.name, row.expect), ("series: beast.hp decreasing after fight",
                                                  "every member ends below its baseline"))
        self.assertEqual(row.evidence, ["GolemBody#7: baseline 480, min 10, max 480, last 10 over 4 samples"])


class EndTests(unittest.TestCase):
    """A series check asks about a body up to the end of its window. The samples may stop before that: the body died or
    vanished, or the game cut a sample that grew too long. What they can't show is no data."""
    LIVED = [[100.5, 480], [101.0, 480]]
    # What a body's end leaves open, and what it doesn't.
    OPEN = ({"min": 240}, {"last": {"min": 400}}, {"change": {"min": -144, "max": 0}}, {"expect": "unchanged"},
            {"expect": "constant"})
    SHOWN = ({"max": 480}, {"first": {"min": 480, "max": 480}}, {"expect": "present"}, {"expect": "present_on_all"})

    def row(self, *steps, **args):
        """A check from fight (t=100) to end (t=120) on these steps."""
        return ev("series", V(markers=MARKS, samples=list(steps)), **dict({"of": "beast.hp", "after": "fight", "before": "end"}, **args))

    def no_data(self, row, *words):
        self.assertEqual(row.status, "FAIL", row)
        for word in ("no data: ",) + words:
            self.assertIn(word, row.evidence[0])

    def test_a_body_that_died_has_no_last_sample(self):
        golem = step({"GolemBody#7": {"hp": self.LIVED, "alive": [[101.5, False]]}})
        for args in self.OPEN:
            self.no_data(self.row(golem, **args), "GolemBody#7 died or vanished at t=101.5")
        for args in self.SHOWN:
            self.assertEqual(self.row(golem, **args).status, "PASS", args)
        row = self.row(golem, min=481)                                          # what a sample breaks stays broken
        self.assertEqual(row.status, "FAIL")
        self.assertNotIn("no data", row.evidence[0])
        self.assertIn("died or vanished at t=101.5", row.evidence[0])
        late = step({"GolemBody#7": {"hp": self.LIVED, "alive": [[121.0, False]]}})
        for args in self.OPEN + self.SHOWN:
            self.assertEqual(self.row(late, **args).status, "PASS", args)
        self.assertEqual(self.row(golem, min=240, for_s=1).status, "PASS", "it lived through that second")
        self.assertEqual(self.row(late, min=240, for_s=60).status, "PASS", "before comes first")

    def test_a_body_that_is_gone_by_the_next_sample_step(self):
        """The README's own layout: samples before and after a hit that kills."""
        golem, other = step({"GolemBody#7": {"hp": self.LIVED}}), {"GolemBody#8": {"hp": [[105.0, 480], [106.0, 480]]}}
        for after in (step({}, after=104.0), step({}), step(other, after=104.0)):
            for args in self.OPEN:
                self.no_data(self.row(golem, after, **args), "GolemBody#7 was gone by the next sample")
            for args in self.SHOWN:
                self.assertEqual(self.row(golem, after, **args).status, "PASS", args)
        # A step after the window says nothing about it, and neither does one before the body was there.
        player = {"CommandoBody#1": {"hp": [[125.0, 110]]}}
        for after in (step({}, after=120.0), step({}, after=119.9995), step({}, after=104.0, player=player)):
            self.assertEqual(self.row(golem, after, min=240).status, "PASS", after)
        self.assertEqual(self.row(step({}, after=90.0), golem, min=240).status, "PASS")
        back = step({"GolemBody#7": {"hp": [[110.0, 480]]}})
        self.assertEqual(self.row(golem, step({}, after=104.0), back, min=240).status, "PASS", "it came back")
        # With no event between two steps the second still began after the first one's last point, here at t=101.
        gone = step({}, after=100.0)
        self.assertEqual(self.row(golem, gone, min=240, for_s=0.9).status, "PASS", "it lived past those 0.9 s")
        self.no_data(self.row(golem, gone, min=240, for_s=2), "gone by the next sample")

    def test_one_sample_shows_no_change(self):
        one = step({"GolemBody#7": {"hp": [[100.5, 480]]}})
        for args in ({"change": {"max": 0}}, {"expect": "unchanged"}, {"expect": "constant"}):
            self.no_data(self.row(one, **args), "GolemBody#7 has one sample")
        for args in ({"min": 240}, {"first": {"min": 480}}, {"last": {"min": 480}}, {"expect": "present"}):
            self.assertEqual(self.row(one, **args).status, "PASS", args)

    def test_a_sample_the_game_cut_shows_only_what_is_in_it(self):
        golem = {"GolemBody#7": {"hp": [[100.5, 480], [101.0, 300], [101.5, 290]]}}
        for args in ({"min": 240}, {"max": 480}, {"last": {"min": 200}}, {"change": {"max": -72}}, {"expect": "decreasing"}):
            self.no_data(self.row(step(golem, cut=True), **args), "t=101.5")
            self.assertEqual(self.row(step(golem), **args).status, "PASS", args)
        for args in ({"first": {"min": 480}}, {"expect": "present"}, {"expect": "dropped_on_all"}):
            self.assertEqual(self.row(step(golem, cut=True), **args).status, "PASS", args)
        none = {"GolemBody#7": {"hp": [[100.5, 0], [101.5, 0]]}}
        for want in ("never", "absent", "unchanged", "constant"):
            self.no_data(self.row(step(none, cut=True), expect=want), "t=101.5")
            self.assertEqual(self.row(step(none), expect=want).status, "PASS", want)
        early, long = {"GolemBody#7": {"hp": [[99.0, 480]]}}, {"GolemBody#7": {"hp": [[100.5, 480], [119.0, 480], [121.0, 480]]}}
        self.assertEqual(self.row(step(early, cut=True), step(long, cut=True), min=240).status, "PASS",
                         "both were cut outside the window")

    def test_a_death_can_be_asked_for_without_sampling_alive(self):
        """The game writes the end of a body whether the step asked for alive or not."""
        died = step({"GolemBody#7": {"hp": self.LIVED, "alive": [[101.5, False]]}})
        for args in ({"expect": "never"}, {"last": {"max": 0}}):
            self.assertEqual(self.row(died, of="beast.alive", **args).status, "PASS", args)
            self.no_data(self.row(step({"GolemBody#7": {"hp": self.LIVED}}), of="beast.alive", **args), "no samples of beast.alive")

    def test_a_body_that_grew_and_died(self):
        hp = [[100.5, 400], [101.0, 480]]
        self.assertEqual(self.row(step({"GolemBody#7": {"hp": hp}}), expect="increasing").status, "PASS")
        self.no_data(self.row(step({"GolemBody#7": {"hp": hp, "alive": [[101.5, False]]}}), expect="increasing"), "died")
        self.no_data(self.row(step({"GolemBody#7": {"hp": hp}}, cut=True), expect="increasing"), "t=101.0")

    def test_alive_is_a_number_that_a_death_ends(self):
        died = step({"GolemBody#7": {"alive": [[100.5, True], [101.0, True], [101.5, False]]}})
        lived, gone = step({"GolemBody#7": {"alive": [[100.5, True], [101.0, True]]}}), step({}, after=104.0)
        self.assertEqual(self.row(died, of="beast.alive", last={"max": 0}).status, "PASS")
        self.assertEqual(self.row(died, gone, of="beast.alive", last={"max": 0}).status, "PASS")
        self.assertEqual(self.row(lived, of="beast.alive", last={"min": 1}).status, "PASS")
        self.no_data(self.row(lived, gone, of="beast.alive", last={"min": 1}), "gone by the next sample")


class NameTests(unittest.TestCase):
    """A report shows one row per name, so two checks that ask for different things have two names."""
    ASKED = {"damage": ({}, {"after": "fight"}, {"before": "end"}, {"attacker": "player"}, {"attacker": "none"},
                        {"victim": "player"}, {"skill": "special"}, {"inflictor": "none"}, {"dot": "none"}, {"crit": True},
                        {"crit": False}, {"hits": {"min": 2}}, {"hits": {"max": 2}}, {"hits": {"min": 2, "max": 2}},
                        {"hits": {"max": 0}}, {"each": {"min": 3}}, {"each": {"max": 3}}, {"total": {"min": 3}},
                        {"total": {"min": 4}}, {"proc": {"min": 3}}, {"health_lost_by": "beast"}, {"health_lost_by": "wisps"}),
             "calls": ({}, {"after": "fight"}, {"before": "end"}, {"min": 2}, {"max": 2}, {"min": 2, "max": 2}, {"max": 0}),
             "series": ({"expect": "never"}, {"expect": "present"}, {"min": 3}, {"max": 3}, {"min": 4}, {"min": 3, "max": 4},
                        {"first": {"min": 3}}, {"last": {"min": 3}}, {"change": {"min": 3}}, {"change": {"max": -3}},
                        {"expect": "never", "min": 3}, {"min": 3, "after": "fight"}, {"min": 3, "before": "end"},
                        {"min": 3, "for_s": 2}, {"min": 3, "for_s": 4}, {"expect": "never", "for_s": 2})}

    def test_every_argument_shows_in_the_name(self):
        vr = V(markers=MARKS)
        for kind, asked in self.ASKED.items():
            of = {} if kind == "damage" else {"of": "beast.hp"}
            names = [ev(kind, vr, **dict(of, **args)).name for args in asked]
            same = sorted({n for n in names if names.count(n) > 1})
            self.assertEqual(same, [], kind)

    def test_a_failing_check_isnt_hidden_by_one_that_passes(self):
        vr = fought(R(hits=12))
        rs = {"rows": {"mod-on": [asdict(ev("damage", vr, after="fight", hits={"min": 10})),
                                  asdict(ev("damage", vr, after="fight", total={"min": 500}))]}}
        shown = [report._row(rs, "mod-on", name)["status"] for name in report._row_names(rs, ["mod-on"])]
        self.assertEqual(shown, ["PASS", "FAIL"])


class ArgTests(ScenarioTestCase):
    """rp scenario check reads every argument, so a typo is found before a game is launched."""
    STEPS = """
steps:
  - spawn: {as: beast, master: GolemMaster}
  - call: {command: spawn, args: {as: called, master: GolemMaster}}
  - mark: fight
  - sample: {targets: [beast, player], fields: [hp, pos], every_s: 0.5, for_s: 1}
  - sample: {targets: enemies, fields: [pos], every_s: 0.5, for_s: 1}
  - mark: end
checks:
  all:
    - %s: %s
"""

    def wrong(self, args, kind="damage"):
        """What loading a scenario with this check says, or None when it loads."""
        try:
            self.load(BASE + self.STEPS % (kind, args))
        except scenario.ScenarioError as e:
            return str(e)
        return None

    WATCH = "watch: {calls: [{as: shot, type: Some.Mod, method: Hit}, sounds]}"

    def calls(self, args, watch=WATCH):
        """The same for a calls check in a scenario with this watch."""
        try:
            self.load(BASE.replace("watch: {projectiles: [Flower], states: [EntityStates.X.Y.Z]}", watch)
                      + self.STEPS % ("calls", args))
        except scenario.ScenarioError as e:
            return str(e)
        return None

    def test_good_calls_load(self):
        for args in ("{of: shot}", "{of: shot, after: fight, before: end, min: 0, max: 3}", "{of: sounds.Play_x, max: 0}",
                     "{of: 'sounds.*', min: 1}"):
            self.assertIsNone(self.calls(args), args)
        self.assertIsNone(self.calls("{of: shot}", "watch: {states: [X], calls: [{as: shot, type: A/B, method: .ctor, "
                                                   "params: [System.Int32]}]}"))

    def test_bad_calls_say_why(self):
        for args, why in (("{}", "of"), ("{of: shoot}", "shot, sounds.<name>"), ("{of: sounds}", "shot, sounds.<name>"),
                          ("{of: sounds.}", "sounds.<name>"), ("{of: 3}", "of"), ("{of: shot, more: 1}", "doesn't know more"),
                          ("{of: shot, after: nope}", "no step marks nope"), ("{of: shot, min: 1.5}", "whole"),
                          ("{of: shot, max: -1}", "whole"), ("{of: shot, min: 3, max: 2}", "more than max"),
                          ("{of: shot, max: {max: 1}}", "numbers")):
            said = self.calls(args) or "(it loaded)"
            self.assertIn("checks.all 1 (calls): ", said, args)
            self.assertIn(why, said, args)
        self.assertIn("watch.calls", self.calls("{of: shot}", "watch: {states: [X]}"))
        self.assertIn("shot", self.calls("{of: sounds.Play_x}", "watch: {calls: [{as: shot, type: A, method: B}]}"))

    def test_a_watch_from_a_step_counts_too(self):
        text = BASE + self.STEPS % ("calls", "{of: shot}")
        step = "  - call: {command: calls.watch, args: {methods: [{as: shot, type: Some.Mod, method: Hit}]}}\n  - mark: fight"
        self.load(text.replace("  - mark: fight", step))

    def test_bad_watches_say_why(self):
        for calls, why in (("{as: shot}", "list"), ("[]", "list"), ("[3]", "sounds"), ("[voices]", "sounds"),
                           ("[sounds, sounds]", "twice"), ("[{as: shot, type: A}]", "method"),
                           ("[{as: shot, method: B}]", "type"), ("[{type: A, method: B}]", "as"),
                           ("[{as: Shot, type: A, method: B}]", "lowercase"), ("[{as: sounds, type: A, method: B}]", "sounds"),
                           ("[{as: shot, type: A, method: B, args: []}]", "doesn't know args"),
                           ("[{as: shot, type: 'A, B', method: B}]", "type"), ("[{as: shot, type: A, method: ''}]", "method"),
                           ("[{as: shot, type: A, method: B, params: int}]", "params"),
                           ("[{as: shot, type: A, method: B, params: [1]}]", "params"),
                           ("[{as: shot, type: A, method: B}, {as: shot, type: A, method: C}]", "twice"),
                           ("[%s]" % ", ".join("{as: a%d, type: A, method: B}" % i for i in range(17)), "16")):
            said = self.calls("{of: shot}", "watch: {calls: %s}" % calls) or "(it loaded)"
            self.assertIn("watch.calls", said, calls)
            self.assertIn(why, said, calls)

    def test_good_series_load(self):
        for args in ("{of: beast.hp, expect: never}", "{of: player.hp, min: 0, max: 3.5}",
                     "{of: beast.alive, expect: never}", "{of: enemies.alive, last: {max: 0}}",
                     "{of: beast.hp, after: fight, before: end, for_s: 2, first: {min: 1}, last: {max: 5}, "
                     "change: {min: -3, max: -1}}"):
            self.assertIsNone(self.wrong(args, "series"), args)

    def test_bad_series_say_why(self):
        for args, why in (("{of: beast.hp}", "expect"), ("{expect: never}", "of"), ("{of: beast, min: 1}", "of"),
                          ("{of: beast.shield, min: 1}", "beast.hp"), ("{of: enemies.hp, min: 1}", "beast.hp"),
                          ("{of: wisps.alive, expect: never}", "beast.hp"), ("{of: alive, expect: never}", "beast.hp"),
                          ("{of: beast.pos, min: 1}", "beast.hp, player.hp"),      # a place isn't a number
                          ("{of: beast.hp, expect: sideways}", "never, present_on_all"),
                          ("{of: beast.hp, expect: never, befor: end}", "doesn't know befor"),
                          ("{of: beast.hp, min: 1, after: nope}", "no step marks nope"),
                          ("{of: beast.hp, min: {min: 1}}", "min"), ("{of: beast.hp, min: 3, max: 2}", "more than max"),
                          ("{of: beast.hp, change: -3}", "change"), ("{of: beast.hp, last: {min: 2, max: 1}}", "last"),
                          ("{of: beast.hp, min: 1, for_s: 0}", "for_s")):
            said = self.wrong(args, "series") or "(it loaded)"
            self.assertIn("checks.all 1 (series): ", said, args)
            self.assertIn(why, said, args)

    def test_the_name_of_the_closing_mark_is_taken(self):
        """A scenario's own mark of that name would pass for the variant's end when the closing one fails."""
        for kind, args in (("damage", "{after: fight}"), ("series", "{of: beast.hp, expect: never}")):
            text = (BASE + self.STEPS % (kind, args)).replace("  - mark: end\n", "  - mark: variant-end\n")
            with self.assertRaisesRegex(scenario.ScenarioError, "a step marks variant-end"):
                self.load(text)

    def test_good_damage_loads(self):
        for args in ("{}", "{after: fight, before: end}", "{before: end, hits: {max: 0}}",
                     "{after: fight, attacker: player, victim: GolemBody, skill: special, inflictor: '*Javelin*', "
                     "dot: none, crit: true, hits: {min: 1, max: 3}, each: {min: 9.5}, total: {max: 100}, proc: {min: 0}}",
                     "{attacker: any, victim: '*Body', skill: any, dot: Bleed, crit: false, health_lost_by: beast}",
                     "{attacker: Player, victim: None, inflictor: Any}"):
            self.assertIsNone(self.wrong(args), args)

    def test_bad_damage_says_why(self):
        for args, why in (("{atacker: player}", "doesn't know atacker"), ("{after: figth}", "no step marks figth"),
                          ("{before: 3}", "before"), ("{after: end, before: fight}", "comes before"),
                          ("{after: fight, before: fight}", "comes before"), ("{attacker: 3}", "attacker"),
                          ("{victim: ''}", "victim"), ("{victim: beast}", "body name"),
                          ("{attacker: beast}", "body name"), ("{victim: Beast}", "body name"),
                          ("{victim: enemies}", "body name"), ("{attacker: Allies, hits: {max: 0}}", "body name"),
                          ("{victim: called, hits: {max: 0}}", "spawn group"),
                          ("{skill: r}", "primary, secondary"), ("{skill: Primary}", "primary, secondary"),
                          ("{inflictor: [a]}", "inflictor"), ("{dot: 2}", "dot"), ("{crit: 'yes'}", "crit"),
                          ("{hits: 3}", "hits"), ("{hits: {}}", "hits"), ("{hits: {min: 1.5}}", "whole"),
                          ("{hits: {min: -1}}", "hits"), ("{hits: {least: 1}}", "hits"),
                          ("{each: {min: 3, max: 2}}", "each"), ("{total: {min: '3'}}", "total"),
                          ("{proc: {min: true}}", "proc"), ("{total: {min: .nan}}", "total"),
                          ("{health_lost_by: enemies}", "hp"), ("{health_lost_by: wisps}", "hp")):
            said = self.wrong(args) or "(it loaded)"
            self.assertIn("checks.all 1 (damage): ", said, args)
            self.assertIn(why, said, args)


if __name__ == "__main__":
    unittest.main()
