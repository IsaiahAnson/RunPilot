"""rp do: a list of scenario steps played in the live run, on the fake host with the fake game's API."""

import io
import json
import os
import unittest
from unittest import mock

from runpilot import cli, jsonio, launcher
from tests.fake_game import GameError
from tests.fake_host import HostTestCase, world_env

LOOK = {"call": {"command": "state.get"}}


class DoTests(HostTestCase):
    def setUp(self):
        super().setUp()
        self._patch(launcher, "LEASE_WAIT_S", 0)
        self.handle = self.launch()
        self.handle.close()                              # rp launch gives its lease back
        self.ran = []
        for name in ("state.get", "game.status", "act", "spawn"):
            self.api.on_call[name] = lambda args, name=name: self.ran.append((name, args)) or {"did": name}
        self.before = len(self.api.calls)

    def rp(self, *argv, stdin=""):
        out = io.StringIO()
        with mock.patch.dict(os.environ, world_env(self.root)):
            code = cli.main(list(argv), out=out, stdin=io.StringIO(stdin), messages=io.StringIO())
        return code, [line.split(" ", 2)[2] for line in out.getvalue().splitlines()]

    def do(self, steps, *more):
        return self.rp("do", "-", *more, stdin=steps if isinstance(steps, str) else json.dumps(steps))

    def asked(self):
        """What reached the game since the launch, reads of events and logs apart."""
        return [c["path"] for c in self.api.calls[self.before:] if c["path"] in ("/v1/call", "/v1/lease", "/v1/quit")]

    def test_each_step_is_one_line(self):
        code, lines = self.do([{"call": {"command": "state.get", "args": {"sections": ["player"]}}}, {"tap": "special"},
                               {"wait": {"ticks": 5}}])
        self.assertEqual(code, 0, lines)
        self.assertRegex(lines[0], r'^1 call state\.get \{"sections": \["player"\]\}: \d+\.\d\d s, \{"did": "state\.get"\}$')
        self.assertRegex(lines[1], r'^2 tap special: \d+\.\d\d s, \{"did": "act"\}$')
        self.assertRegex(lines[2], r'^3 wait \{"ticks": 5\}: \d+\.\d\d s, \{"did": "act"\}$')
        self.assertRegex(lines[3], r"^3 steps played in \d+\.\d s$")
        self.assertEqual(self.ran, [("state.get", {"sections": ["player"]}), ("act", {"steps": [{"tap": "special"}]}),
                                    ("act", {"steps": [{"wait": {"ticks": 5}}]})])

    def test_the_lease_goes_back_and_the_game_stays_open(self):
        self.assertEqual(self.do([LOOK])[0], 0)
        self.assertIsNone(self.api._live_lease())
        self.assertNotIn("/v1/quit", self.asked())
        self.assertFalse(self.handle.proc.wait(0))
        self.assertEqual(self.do([LOOK, LOOK])[0], 0, "and takes the next list")

    def test_the_whole_list_is_checked_before_the_first_step(self):
        code, lines = self.do([{"tap": "special"}, {"tpa": "jump"}, {"wait": {"seconds": 1, "ticks": 2}}])
        self.assertEqual((code, len(lines)), (2, 1), lines)
        self.assertRegex(lines[0], r"^failed: step 2: unknown step 'tpa'.*; step 3 \(wait\): it needs exactly one of")
        self.assertEqual(self.asked(), [], "no step and no lease")

    def test_it_stops_at_the_first_step_that_fails(self):
        def refuse(args):
            raise GameError("not_in_run", 409, "no run is going")
        self.api.on_call["spawn"] = refuse
        code, lines = self.do([{"tap": "jump"}, {"spawn": {"master": "LemurianMaster"}}, {"tap": "special"}])
        self.assertEqual(code, 1)
        self.assertEqual(len(lines), 2, lines)
        self.assertRegex(lines[1], r"^failed: step 2 of 3 \(spawn\): spawn failed: not_in_run \(409\): no run is going$")
        self.assertEqual([name for name, _ in self.ran], ["act"])
        self.assertIsNone(self.api._live_lease())

    def test_a_game_that_ends_is_a_failure_with_its_reason(self):
        def crash(args):
            self.fake.table[self.game_pid()].alive = False
            raise GameError("unavailable", 503, "gone")
        self.api.on_call["spawn"] = crash
        code, lines = self.do([{"tap": "jump"}, {"spawn": {"master": "LemurianMaster"}}, {"tap": "special"}])
        self.assertEqual((code, lines[1:]), (1, ["failed: step 2 of 3 (spawn): the game ended"]), lines)
        self.assertEqual([name for name, _ in self.ran], ["act"])

    def test_a_setup_that_misses_is_a_failure_too(self):
        code, lines = self.do([{"assert_near": {"of": "last_projectile", "targets": "group-a", "max_m": 2}}])
        self.assertEqual(code, 1)
        self.assertRegex(lines[-1], r"^failed: step 1 of 1 \(assert_near\): no projectile was seen")

    def test_a_step_that_reads_the_games_answer_gets_it(self):
        self.api.on_call["skills.ready"] = lambda args: {"ready": False, "notReady": "cooldown"}
        code, lines = self.do([{"wait_for": {"skill_ready": "special", "timeout_s": 1}}, {"tap": "special"}])
        self.assertEqual((code, self.ran), (1, []), lines)
        self.assertIn("skill special wasn't ready within 1 s: cooldown", lines[-1])

    def test_only_what_happens_from_now_on_counts(self):
        self.api.push_event("kill", {"victim": "LemurianBody"})
        self.api.push_log({"text": "the boss is here"})
        code, lines = self.do([{"wait_for": {"event": "kill", "timeout_s": 0.2}}])
        self.assertEqual((code, lines[-1]), (1, "failed: step 1 of 1 (wait_for): no kill event within 0.2 s"))
        self.assertEqual(self.do([{"wait_for": {"log": "the boss is here", "timeout_s": 0.2}}])[0], 1)
        self.api.on_call["act"] = lambda args: self.api.push_event("kill", {"victim": "LemurianBody"}) or {}
        code, lines = self.do([{"tap": "special"}, {"wait_for": {"event": "kill", "timeout_s": 5}}])
        self.assertEqual(code, 0, lines)
        self.assertRegex(lines[1], r'^2 wait_for \{"event": "kill", "timeout_s": 5\}: \d+\.\d\d s$')

    def test_a_game_somebody_else_drives_is_left_alone(self):
        self.handle.take_lease()
        code, lines = self.do([LOOK])
        self.assertEqual(code, 1)
        self.assertRegex(lines[-1], r"^failed: couldn't take run %s's lease" % self.handle.run_id)
        self.assertEqual(self.ran, [])

    def test_what_is_not_a_list_is_refused_with_what_to_do(self):
        for text, want in (("name: x\nsteps: [{tap: jump}]\n", "that is a scenario; rp scenario run plays it"),
                           ("name: x\nphases: {main: [{tap: jump}]}\n", "that is a scenario; rp scenario run plays it"),
                           ("tap: jump\n", "rp do takes a list of steps, like - tap: jump"),
                           ("", "rp do takes a list of steps"), ("[]", "the list has no steps"),
                           ("- {tap: [", "the list isn't valid YAML")):
            code, lines = self.do(text)
            self.assertEqual((code, len(lines)), (2, 1), lines)
            self.assertIn("failed: " + want, lines[0])
        code, lines = self.rp("do", str(self.root / "none.yaml"))
        self.assertEqual(code, 2)
        self.assertRegex(lines[0], r"^failed: the list can't be read: ")
        self.assertEqual(self.asked(), [])

    def test_a_value_the_game_cant_be_sent_is_found_before_the_first_step(self):
        code, lines = self.do("- tap: jump\n- call: {command: state.get, args: {day: 2026-12-13}}\n")
        self.assertEqual((code, self.asked()), (2, []), lines)
        self.assertRegex(lines[0], r"^failed: step 2: the game can't be sent this: .*date")
        code, lines = self.do("- call: {command: state.get, args: {far: .inf}}\n")
        self.assertEqual((code, self.asked()), (2, []), lines)
        self.assertRegex(lines[0], r"^failed: step 1: the game can't be sent this: ")

    def test_a_file_of_steps(self):
        path = self.root / "look.yaml"
        path.write_text("- call: {command: state.get}\n- tap: jump   # off the ledge\n", encoding="utf-8")
        code, lines = self.rp("do", str(path), "--tail", "1")
        self.assertEqual(code, 0, lines)
        self.assertEqual([name for name, _ in self.ran], ["state.get", "act"])
        self.assertRegex(lines[0], r"^2 steps played in ")

    def test_a_calls_answer_is_whole_and_any_other_is_cut(self):
        long = {"text": "x" * 1000}
        self.api.on_call["state.get"] = self.api.on_call["act"] = lambda args: long
        _, lines = self.do([LOOK, {"tap": "jump"}])
        self.assertTrue(lines[0].endswith(" s, " + json.dumps(long)), lines[0][:80])
        self.assertRegex(lines[1], r'^2 tap jump: \d+\.\d\d s, \{"text": "x+\.\.\. \(1012 characters\)$')
        self.assertLess(len(lines[1]), 400)

    def test_fields_of_the_answers(self):
        self.api.on_call["state.get"] = lambda args: {"player": {"hp": 110, "shield": 0}, "enemies": []}
        code, lines = self.do([LOOK, {"call": {"command": "game.status"}}], "--fields", "player.hp")
        self.assertEqual(code, 0)
        self.assertTrue(lines[0].endswith(' s, {"player": {"hp": 110}}'), lines)
        self.assertTrue(lines[1].endswith(' s, {"did": "game.status"}'), "an answer with none of them is shown whole")

    def test_an_answer_is_masked_before_it_is_cut(self):
        home = world_env(self.root)["USERPROFILE"]
        self.api.on_call["act"] = lambda args: {"pad": "x" * 250, "at": home + "\\a\\b", "more": "y" * 300}
        _, lines = self.do([{"tap": "jump"}])
        self.assertIn("%USERPROFILE%", lines[0])
        self.assertNotIn(home.replace("\\", "\\\\")[:12], lines[0])

    def test_the_log_of_calls_says_which_step_asked(self):
        self.do([LOOK, {"tap": "jump"}])
        calls = [json.loads(line) for line in (self.handle.run_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(c["by"], c["command"]) for c in calls][-2:], [("do/1", "state.get"), ("do/2", "act")])

    def test_a_held_run_is_left_alone(self):
        jsonio.write_atomic(self.handle.run_dir / "held.json", {"runId": self.handle.run_id})
        code, lines = self.do([LOOK])
        self.assertEqual(code, 1)
        self.assertIn("is held for your decision", lines[-1])
        self.assertEqual(self.ran, [])


if __name__ == "__main__":
    unittest.main()
