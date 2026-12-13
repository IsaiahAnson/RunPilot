"""What the bridge does with the numbers the game keeps: closing a variant's last window, and the checks that read
windows."""

import unittest
from unittest import mock

from runpilot import scenario, steps
from tests import fake_game
from tests.test_scenario import BASE, ONE_PHASE, ScenarioTestCase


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
                    raise fake_game.GameError("precondition_failed", 409, "the game isn't single player", True)
                return real(args)
            game.on_call["harness.mark"] = mark
        self.setup_game = setup
        v = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])["variants"][0]
        self.assertIsNone(v["error"])
        self.assertEqual(v["phases"]["main"]["status"], "ok")
        self.assertEqual(self.closed(v), ["game.start"])

    def test_a_stuck_game_isnt_waited_for_a_second_time(self):
        def setup(game, variant):
            def stick(args):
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


if __name__ == "__main__":
    unittest.main()
