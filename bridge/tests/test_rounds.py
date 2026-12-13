"""Which runs share a game, what makes the next one take a fresh launch, and what each run's set holds of a game
it shared (rounds.py)."""

import contextlib
import hashlib
import io
import json
import re
import unittest
from unittest import mock

from runpilot import checks, cli, client, jsonio, lab, launcher, rounds, scenario, steps
from tests import fake_game, test_scenario

ONE_PHASE, BASE = test_scenario.ONE_PHASE, test_scenario.BASE
SHORT = BASE + """
steps:
  - tap: special
checks:
  all:
    - saves_unchanged: {}
    - event: {kind: projectile.spawned, min: 1, max: 1}
"""
PHASES = BASE + """
phases:
  grab:
    - mark: grabbed
    - tap: special
  throw:
    - mark: thrown
    - tap: primary
checks:
  all:
    - log: {text: the axe flies, after: thrown}
    - log: {text: the axe is here}
"""
FIRST = "20261209-101500-demo"


class RoundsTestCase(test_scenario.ScenarioTestCase):
    def setUp(self):
        super().setUp()
        self.said = []

    def play(self, *jobs, **kw):
        sets, self.over = rounds.play(self.P, list(jobs), say=self.said.append, **kw)
        return sets

    def job(self, text=SHORT, variants=("mod-on",), phases=None):
        return rounds.Job(self.load(text), variants, phases)

    def written(self, rs):
        return jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json")

    def each_run(self, command, fn):
        """Runs fn(n, game, args) as the command of every game, n counting the runs of that game from 1."""
        def setup(game, variant):
            real, runs = game.on_call[command], [0]

            def call(args):
                runs[0] += 1
                return fn(runs[0], game, args) or real(args)
            game.on_call[command] = call
        self.setup_game = setup

    def dies(self, game):
        """The game's process ends. Nothing answers any more, but what it had written to its run folder stays."""
        handle = self.handles[self.games.index(game)]
        for name, records in (("logs.jsonl", game._logs), ("events.jsonl", game._events)):
            for rec in records:
                jsonio.append_jsonl(handle.run_dir / name, rec)
        handle.proc.dead = True
        game.stop()
        raise fake_game.GameError("unavailable", 503, "gone")

    def fresh_after(self, why):
        """Two runs that could share a game each got their own, and the reason was said."""
        self.assertEqual(len(self.launches), 2, self.said)
        self.assertTrue(any("fresh game" in s and why in s for s in self.said), self.said)


class SharedGameTests(RoundsTestCase):
    def test_the_same_scenario_three_times_is_one_game(self):
        sets = self.play(self.job(), self.job(), self.job())
        self.assertEqual(len(self.launches), 1)
        one = ["events.watch", "run.start", "act"]
        self.assertEqual(self.commands(self.games[0]), (one + ["run.end"]) * 2 + one)
        self.assertEqual(self.stops, [FIRST])
        self.assertEqual(len({rs["set_id"] for rs in sets}), 3)
        self.assertTrue(all(re.fullmatch(r"\d{8}-\d{6}-demo(-\d)?", rs["set_id"]) for rs in sets))
        self.assertEqual([rs["variants"][0]["game"]["nth"] for rs in sets], [1, 2, 3])
        self.assertEqual({rs["variants"][0]["run_id"] for rs in sets}, {FIRST})
        for rs in sets:
            self.assertEqual(rs["verdicts"], {"mod-off": "SKIP", "mod-on": "PASS"})
            self.assertEqual(self.written(rs)["verdicts"], rs["verdicts"])
        self.assertIsNone(self.over)

    def test_the_memory_at_each_run_is_kept(self):
        """Whether more runs than this fit in a game depends on it."""
        with mock.patch.object(rounds.procs, "free_mb", side_effect=[9000, 8800, 8800, 8600]):
            sets = self.play(self.job(), self.job())
        self.assertEqual([rs["variants"][0]["game"] for rs in sets],
                         [{"nth": 1, "privateMb": 2100, "freeMb": 9000}, {"nth": 2, "privateMb": 2100, "freeMb": 8800}])

    def test_a_pc_that_runs_out_of_memory_gets_a_fresh_game(self):
        with mock.patch.object(rounds.procs, "free_mb", return_value=rounds.FREE_MB - 1):
            self.play(self.job(), self.job())
        self.fresh_after("memory")

    def test_memory_that_cannot_be_read_stops_nothing(self):
        with mock.patch.object(rounds.procs, "free_mb", side_effect=rounds.procs.ProcError("no")):
            sets = self.play(self.job(), self.job())
        self.assertEqual([rs["variants"][0]["game"] for rs in sets], [{"nth": 1}, {"nth": 2}])
        self.assertEqual(len(self.launches), 1)

    def test_each_variant_of_an_ab_gets_its_own_game(self):
        sets = self.play(self.job(variants=None), self.job(variants=None))
        self.assertEqual([l["variant"] for l in self.launches], ["mod-off", "mod-on"])
        self.assertEqual([[v["variant"] for v in rs["variants"]] for rs in sets], [["mod-off", "mod-on"]] * 2)
        self.assertEqual([[v["game"]["nth"] for v in rs["variants"]] for rs in sets], [[1, 1], [2, 2]])
        self.assertEqual([rs["comparable"] for rs in sets], [True, True])

    def test_only_runs_that_need_the_same_game_share_one(self):
        other = SHORT.replace("name: demo\n", "name: other\n", 1)
        sets = self.play(self.job(), self.job(other.replace("level: L1", "level: L0")),
                         self.job(other.replace("kind: minimal", "kind: mirror")),
                         self.job(other, variants=("mod-off",)), self.job(other))
        runs = [rs["variants"][0]["run_id"] for rs in sets]
        self.assertEqual((runs[0], len(set(runs))), (runs[4], 4))

    def test_a_mods_own_console_commands_ask_for_a_launch(self):
        """They can leave something switched on that nothing here knows how to put back."""
        text = SHORT.replace("watch:", "console_allow: [demo_god]\nwatch:")
        self.play(self.job(text), self.job(text), self.job())
        self.assertEqual(len(self.launches), 3)

    def test_scenarios_that_say_so_share_a_game_whatever_commands_they_allow(self):
        def text(name, allow, line):
            return SHORT.replace("name: demo\n", "name: %s\n" % name, 1).replace(
                "watch:", "console_allow: [%s]\nfresh: false\nwatch:" % allow).replace(
                "  - tap: special\n", "  - tap: special\n  - console: %s\n" % line)
        sets = self.play(self.job(text("one", "demo_god", "demo_god on")), self.job(text("two", "demo_size", "demo_size 3")),
                         self.job(), self.job(text("three", "demo_speed", "demo_god off")))
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.launches[0]["scenario"]["consoleAllow"], ["demo_god", "demo_size", "demo_speed"])
        self.assertEqual([rs["variants"][0]["error"] for rs in sets[:3]], [None, None, None])
        self.assertIn("demo_god isn't in this scenario's console_allow", sets[3]["variants"][0]["error"],
                      "the game allows it for another scenario; alone, this one would fail")

    def test_fresh_gives_every_run_its_own_launch(self):
        self.play(self.job(), self.job(), fresh=True)
        self.assertEqual(len(self.launches), 2)
        self.assertEqual([c for g in self.games for c in self.commands(g) if c == "run.end"], [])

    def test_a_scenario_can_ask_for_its_own_launch(self):
        text = SHORT.replace("watch:", "fresh: true\nwatch:")
        self.play(self.job(text), self.job(text), self.job())
        self.assertEqual(len(self.launches), 3)
        with self.assertRaises(scenario.ScenarioError):
            self.load(SHORT.replace("watch:", "fresh: maybe\nwatch:"))

    def test_the_plain_call_is_one_set(self):
        rs = scenario.run(self.P, self.load(SHORT), variants=["mod-on"])
        self.assertEqual(rs["verdicts"]["mod-on"], "PASS")
        self.assertEqual(len(self.launches), 1)


class FreshGameTests(RoundsTestCase):
    def test_after_an_error(self):
        def act(n, game, args):
            if len(self.games) == 1:
                raise fake_game.GameError("internal", 500, "no body")
        self.each_run("act", act)
        sets = self.play(self.job(), self.job())
        self.fresh_after("error")
        self.assertEqual([bool(rs["variants"][0]["error"]) for rs in sets], [True, False])

    def test_after_a_death(self):
        self.each_run("act", lambda n, game, args: game.push_event("run.gameover", {}))
        self.play(self.job(), self.job())
        self.fresh_after("died")

    def test_after_an_unlock(self):
        self.each_run("run.start", lambda n, game, args: {"seed": 1, "unlocks": 480, "ready": True})
        self.play(self.job(), self.job())                                    # the fake's run.end counts 485
        self.fresh_after("unlocked")

    def test_after_a_setting_that_will_not_go_back(self):
        self.each_run("run.end", lambda n, game, args: {"stage": "title", "seconds": 2,
                                                        "settingsStuck": ["Some.cfg [A] leash"], "unlocks": 485})
        self.play(self.job(), self.job())
        self.fresh_after("Some.cfg [A] leash")

    def test_after_a_way_back_that_fails(self):
        def end(n, game, args):
            game.push_log({"text": "the way out broke", "level": "error"})
            raise fake_game.GameError("timeout", 408, "waited 60 s for the title screen")
        self.each_run("run.end", end)
        sets = self.play(self.job(), self.job())
        self.fresh_after("title screen")
        self.assertEqual([rs["variants"][0]["error"] for rs in sets], [None, None], "the run itself was played")
        self.assertEqual([r["text"] for r in sets[0]["variants"][0]["after"]["logs"]], ["the way out broke"])

    def test_a_game_that_dies_on_the_way_back_fails_the_run_it_played(self):
        def end(n, game, args):
            self.handles[0].proc.dead = True
            raise fake_game.GameError("unavailable", 503, "gone")
        self.each_run("run.end", end)
        sets = self.play(self.job(), self.job())
        self.assertIn("the game ended on the way back to the title", sets[0]["variants"][0]["error"])
        self.assertIsNone(sets[1]["variants"][0]["error"])
        self.assertEqual(len(self.launches), 2)

    def test_after_enough_runs(self):
        with mock.patch.object(rounds, "RUNS_PER_GAME", 2):
            sets = self.play(*[self.job() for _ in range(5)])
        self.assertEqual(len(self.launches), 3)
        self.assertEqual([rs["variants"][0]["game"]["nth"] for rs in sets], [1, 2, 1, 2, 1])

    def test_after_an_inconclusive_phase(self):
        self.projectile_at = [500.0, 0.0, 0.0]
        text = BASE + ("steps:\n  - spawn: {as: group-a, master: LemurianMaster, count: 2}\n  - tap: special\n"
                       "  - assert_near: {of: last_projectile, targets: group-a, max_m: 12}\n")
        sets = self.play(self.job(text))
        self.assertEqual(len(self.launches), 2)
        self.assertEqual([v["attempt"] for v in sets[0]["variants"]], [2])
        self.assertEqual(sets[0]["variants"][0]["run_id"], self.handles[1].run_id)

    def test_a_changed_cloud_copy_is_left_to_the_stop(self):
        self.steam_changed = ["UserProfiles/x.xml"]
        self.stop_answers[FIRST] = {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True}
        sets = self.play(self.job(), self.job())
        self.assertEqual(len(self.launches), 1)
        self.assertNotIn("run.end", self.commands(self.games[0]))
        self.assertEqual(len(sets), 1, "the second run was never played")
        self.assertEqual(sets[0]["held"]["run_id"], FIRST)
        self.assertIn("held", self.over)


class SafetyTests(RoundsTestCase):
    def test_a_held_game_holds_every_set_it_played(self):
        self.stop_answers[FIRST] = {"steam_changed": ["x"], "paused": True, "held": True}
        sets = self.play(self.job(), self.job(), self.job(variants=("mod-off",)))
        self.assertEqual([rs["held"]["variant"] for rs in sets], ["mod-on", "mod-on"])
        self.assertEqual([self.written(rs)["held"]["run_id"] for rs in sets], [FIRST, FIRST])
        self.assertEqual(len(self.launches), 1)

    def test_a_save_check_that_is_not_clean_ends_everything(self):
        dirty = {"runId": FIRST, "exit": {"reason": "quit-requested"}, "registry": None, "steam": None, "focus": []}
        for diff in (None, {"error": "can't read"}, {"changed": ["UserProfiles/x.xml"], "added": [], "removed": []}):
            with self.subTest(diff=diff):
                self.launches.clear()
                self.stop_answers["20261209-10150%d-demo" % len(self.handles)] = dict(dirty, diff=diff)
                rs = self.play(self.job(variants=None))[0]
                self.assertEqual([v["variant"] for v in rs["variants"]], ["mod-off"])
                self.assertEqual(len(self.launches), 1)
                self.assertIn("save check", self.over)
                self.assertIn("save check", rs["ended_early"])
                self.assertEqual(rs["verdicts"]["mod-off"], "FAIL")
                self.assertTrue(all("save check" in r["evidence"][0] for r in rs["rows"]["mod-on"]), rs["rows"])

    def test_a_game_that_is_still_closing_ends_everything(self):
        self.stop_answers[FIRST] = {"runId": FIRST, "closing": True, "diff": None, "exit": {"reason": "quit-requested"}}
        self.play(self.job(), self.job(variants=("mod-off",)))
        self.assertEqual(len(self.launches), 1)
        self.assertIn("still closing", self.over)

    def crash(self, games=1):
        """The first games die in their first run."""
        def act(n, game, args):
            if len(self.games) <= games:
                self.handles[len(self.games) - 1].proc.dead = True
        self.each_run("act", act)

    def locked(self, run_id, looks):
        """The lab reads locked by run_id this many times once a game was launched."""
        left = [looks]

        def lock_info(paths):
            if not self.launches or not left[0]:
                return None
            left[0] -= 1
            return {"runId": run_id, "alive": True}
        for target, name, value in ((lab, "lock_info", lock_info), (rounds, "SETTLE_POLL_S", 0.01)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return left

    def test_a_crash_waits_for_its_own_last_save_check(self):
        """A crash keeps the lab locked until the check some minutes after Steam settles."""
        self.crash()
        left = self.locked(FIRST, 3)
        sets = self.play(self.job(), self.job())
        self.assertEqual((left, len(self.launches)), ([0], 2))
        self.assertIn("the game ended", sets[0]["variants"][0]["error"])
        self.assertIsNone(sets[1]["variants"][0]["error"])
        self.assertEqual(sum("last save check" in s for s in self.said), 1, self.said)

    def test_that_wait_has_an_end(self):
        self.crash()
        self.locked(FIRST, 10 ** 6)
        with mock.patch.object(rounds, "SETTLE_WAIT_S", 0.05):
            self.play(self.job(), self.job())
        self.assertEqual(len(self.launches), 1)
        self.assertIn("last save check", self.over)

    def test_a_failed_launch_that_left_the_lab_locked_is_waited_for(self):
        self.fail_launch = {"mod-on"}
        left = self.locked(FIRST, 4)
        (self.P.lab_root / "runs" / FIRST).mkdir(parents=True)
        self.fake_collect(self.P, FIRST)                   # what that launch's watcher writes in the end
        self.play(self.job(), self.job())
        self.assertEqual(len(self.launches), 2)
        self.assertLess(left[0], 3, "it looked until the lab was free")
        self.assertIsNone(self.over)

    def test_another_runs_lock_is_not_waited_for(self):
        def launch(paths, profile, **kw):
            self.launches.append(profile)
            raise launcher.LaunchError("the lab is locked by run 20261209-090000-other")
        left = self.locked("20261209-090000-other", 100)
        with mock.patch.object(scenario.launcher, "launch", launch):
            sets = self.play(self.job(), self.job(), self.job())
        self.assertIn("locked by run", sets[0]["variants"][0]["error"])
        self.assertIn("not tried", sets[2]["variants"][0]["error"])
        self.assertGreater(left[0], 90)
        self.assertIsNone(self.over)

    def test_what_the_check_after_a_crash_found_ends_everything(self):
        for found in (None, {"error": "can't read"}, dict(self.CLEAN, changed=["UserProfiles/x.xml"])):
            with self.subTest(found=found):
                self.crash(games=100)
                self.launches.clear()
                self.after_settle = found
                self.play(self.job(), self.job())
                self.assertEqual(len(self.launches), 1)
                self.assertIn("last save check", self.over)

    def test_a_launch_that_fails_twice_is_not_tried_again(self):
        self.fail_launch = {"mod-on"}
        sets = self.play(*[self.job() for _ in range(4)])
        self.assertEqual(len(self.launches), 2)
        errors = [rs["variants"][0]["error"] for rs in sets]
        self.assertEqual(["the launch failed" in e for e in errors[:2]], [True, True])
        self.assertEqual(["not tried" in e and "Steam isn't running" in e for e in errors[2:]], [True, True])

    def test_a_bug_in_the_bridge_still_stops_the_game(self):
        with mock.patch.object(steps.Runner, "_tap", side_effect=KeyError("oops")), self.assertRaises(KeyError):
            self.play(self.job())
        self.assertEqual(self.stops, [FIRST])


class RecordTests(RoundsTestCase):
    def test_each_run_holds_its_own_records(self):
        def act(n, game, args):
            if n == 1:
                game.push_log({"text": "the axe broke", "level": "error"})
            game.push_event("demo.tap", {"run": n})
        self.each_run("act", act)
        real = self.setup_game

        def setup(game, variant):
            real(game, variant)
            game.push_log({"text": "boot line", "startup": True})
            end = game.on_call["run.end"]

            def run_end(args):
                game.push_log({"text": "the run broke", "level": "error"})
                return end(args)
            game.on_call["run.end"] = run_end
        self.setup_game = setup
        first, second = [rs["variants"][0] for rs in self.play(self.job(), self.job())]
        self.assertEqual([l["text"] for l in first["logs"]], ["the axe broke"])
        self.assertEqual(second["logs"], [])
        self.assertEqual([[e["data"]["run"] for e in v["events"] if e["kind"] == "demo.tap"] for v in (first, second)],
                         [[1], [2]])
        self.assertEqual([l["text"] for l in second["startup_logs"]], ["boot line"], "they share the boot")
        self.assertEqual([l["text"] for l in first["after"]["logs"]], ["the run broke"])
        self.assertNotIn("after", second)

    def broken_start(self, start=lambda n, game, args: game.push_event("run.start", {})):
        """Every game's log has a mod whose Start threw while the game loaded, then a run.start event per run."""
        self.each_run("run.start", start)
        real = self.setup_game

        def setup(game, variant):
            real(game, variant)
            game.push_log({"text": "boot line", "startup": True})
            game.push_log({"text": "NullReferenceException: no such item", "level": "error", "plugin": "com.Some.Mod",
                           "stack": "Some.Mod.SomePlugin.Start () (at <0a1b>:IL_0000)", "exception": True})
        self.setup_game = setup

    def test_a_later_run_has_the_start_it_shares(self):
        """The mod broke once, while the game loaded. Every run in that game stands on it."""
        self.broken_start()
        sets = self.play(self.job(), self.job())
        self.assertEqual(len(self.launches), 1)
        for rs in sets:
            row = self.written(rs)["rows"]["mod-on"][0]
            self.assertEqual((row["kind"], row["status"]), ("startup_threw", "FAIL"))
            self.assertIn("no such item", row["evidence"][0])
        self.assertNotIn("boot_logs", sets[0]["variants"][0], "its own lines hold them")
        self.assertEqual([r["text"] for r in sets[1]["variants"][0]["boot_logs"]], ["NullReferenceException: no such item"])
        self.assertEqual(sets[1]["variants"][0]["logs"], [])

    def names_the_mod(self, rs, error):
        """The set leads with the mod whose Start threw, whatever the run broke off with. Gives the variant."""
        row, v = self.written(rs)["rows"]["mod-on"][0], rs["variants"][0]
        self.assertIn(error, v["error"])
        self.assertEqual((row.get("kind"), row["status"]), ("startup_threw", "FAIL"), row)
        self.assertIn("no such item", row["evidence"][0])
        self.assertEqual([r["text"] for r in v["startup_logs"]], ["boot line"])
        return v

    def test_a_run_that_could_not_start_names_the_mod_that_broke(self):
        """Nothing was read before run.start, and then it failed."""
        def fails(n, game, args):
            raise fake_game.GameError("timeout", 504, "no stage within 60 s")
        self.broken_start(fails)
        self.names_the_mod(self.play(self.job())[0], "no stage within 60 s")

    def test_a_game_that_died_left_the_reason_in_its_run_folder(self):
        def start(n, game, args):
            game.push_log({"text": "the last words", "level": "error"})
            self.dies(game)
        self.broken_start(start)
        v = self.names_the_mod(self.play(self.job())[0], "the game ended")
        self.assertEqual([r["text"] for r in v["logs"]], ["NullReferenceException: no such item", "the last words"])

    def test_a_game_that_hangs_left_it_there_too(self):
        def start(n, game, args):
            with contextlib.suppress(fake_game.GameError):
                self.dies(game)
            self.handles[0].proc.dead = False
            raise fake_game.GameError("internal", 500, "no answer")
        self.broken_start(start)
        self.names_the_mod(self.play(self.job())[0], "no answer")

    def test_a_death_loses_no_record_and_repeats_none(self):
        def act(n, game, args):
            (self.handles[0].run_dir / "logs.jsonl").write_text('{"seq": 99, "text": "cut o\n[]\n', encoding="utf-8")
            game.push_event("demo.tap", {})
            game.push_log({"text": "the last words", "level": "error"})
            self.dies(game)
        self.each_run("act", act)
        v = self.play(self.job())[0]["variants"][0]
        self.assertIn("the game ended", v["error"])
        self.assertEqual([r["text"] for r in v["startup_logs"]], ["Loading [Some Mod 1.0.0]"])
        self.assertEqual([r["text"] for r in v["logs"]], ["the last words"])
        self.assertEqual([e["kind"] for e in v["events"]], ["demo.tap"])

    def test_a_death_on_the_way_back(self):
        def end(n, game, args):
            game.push_event("demo.way_back", {})
            game.push_log({"text": "the last words", "level": "error"})
            self.dies(game)
        self.each_run("run.end", end)
        v = self.play(self.job(), self.job())[0]["variants"][0]
        self.assertEqual([r["text"] for r in v["after"]["logs"]], ["the last words"])
        self.assertEqual([e["kind"] for e in v["after"]["events"]], ["demo.way_back"])
        self.assertEqual(v["logs"], [])

    def test_a_death_after_the_last_read(self):
        """The run was played and its set written; the game ends before anybody stops it."""
        real = rounds._Player._write

        def write(player, job):
            real(player, job)
            if not self.handles[0].proc.dead:
                self.games[0].push_log({"text": "the last words", "level": "error"})
                with contextlib.suppress(fake_game.GameError):
                    self.dies(self.games[0])
        with mock.patch.object(rounds._Player, "_write", write):
            v = self.play(self.job())[0]["variants"][0]
        self.assertEqual(v["error"], "the game ended during the run")
        self.assertEqual([r["text"] for r in v["logs"]], ["the last words"])

    def test_a_death_that_left_nothing_is_no_data(self):
        def start(n, game, args):
            game._logs, game._events = [], []
            self.dies(game)
        self.each_run("run.start", start)
        rows = self.play(self.job())[0]["rows"]["mod-on"]
        self.assertEqual([(r["name"], r["status"]) for r in rows],
                         [("the variant ran", "FAIL"), ("the mods started without errors", "FAIL")])
        self.assertIn("no data", rows[1]["evidence"][0])

    def test_a_wait_does_not_see_the_run_before(self):
        def act(n, game, args):
            if n == 1:
                game.push_event("demo.tap", {})
        self.each_run("act", act)
        text = BASE + "steps:\n  - wait_for: {event: demo.tap, timeout_s: 0.3}\n"
        rs = self.play(self.job(), self.job(text))[1]
        self.assertIn("no demo.tap event", rs["variants"][0]["error"] or "")

    def test_the_watchers_records_go_to_the_run_they_fell_in(self):
        walls = []
        self.each_run("run.start", lambda n, game, args: walls.append(rounds.now()) and None)

        def stop(paths, handle, yes=False, say=None):
            lines = [{"kind": "harness.focus_stolen", "wall": w.isoformat(timespec="milliseconds"), "data": {"n": i}}
                     for i, w in enumerate(walls)]
            (handle.run_dir / "watch.jsonl").write_text("\n".join(map(json.dumps, lines)), encoding="utf-8")
            return dict(self.fake_stop(paths, handle), focus=lines, logs={"watch": True})
        with mock.patch.object(scenario.launcher, "stop", stop):
            sets = self.play(self.job(), self.job())
        for i, rs in enumerate(sets):
            v = rs["variants"][0]
            self.assertEqual([e["data"]["n"] for e in v["events"] if e["kind"] == "harness.focus_stolen"], [i])
            self.assertEqual([f["data"]["n"] for f in v["stop"]["focus"]], [i])

    def test_a_set_is_on_disk_before_its_game_has_stopped(self):
        seen = []

        def start(n, game, args):
            for path in sorted((self.P.lab_root / "results").glob("*/results.json")):
                rs = jsonio.read(path)
                seen.append((rs["verdicts"]["mod-on"], {r["name"]: r["status"] for r in rs["rows"]["mod-on"]}))
        self.each_run("run.start", start)
        rs = self.play(self.job(), self.job())[0]
        self.assertEqual(seen, [("INCONCLUSIVE", {"saves unchanged": "INCONCLUSIVE", "event: projectile.spawned": "PASS"})])
        self.assertEqual(rs["verdicts"]["mod-on"], "PASS")

    def test_a_set_holds_the_scenario_it_played(self):
        """The file may change the minute after. Like everything that is read later, the text names nobody."""
        home = str(self.P.locallow.parents[3])
        path = self.write("# side-loaded from %s\\mod, for UserProfile Fake Player\n" % home + SHORT)
        sc, sha = scenario.Scenario.load(path), hashlib.sha256(path.read_bytes()).hexdigest()
        path.write_text("name: something else\n", encoding="utf-8")
        for self.fail_launch in (set(), {"mod-off", "mod-on"}):              # also when no game came up
            held = self.written(self.play(rounds.Job(sc))[0])["scenario_file"]
            self.assertEqual((held["name"], held["sha256"]), ("demo.yaml", sha))
            self.assertEqual(held["text"].replace("\r\n", "\n"),
                             "# side-loaded from %USERPROFILE%\\mod, for UserProfile <profile name>\n" + SHORT)

    def test_the_log_of_calls_is_told_which_step_asks(self):
        real, asked = client.Client.call, []

        def call(api, command, *args, **kw):
            asked.append((api.who, command))
            return real(api, command, *args, **kw)
        with mock.patch.object(client.Client, "call", call):
            self.play(self.job(PHASES), self.job())
        self.assertEqual(asked, [
            ("demo/mod-on", "events.watch"), ("demo/mod-on", "run.start"), ("demo/mod-on/grab/1", "harness.mark"),
            ("demo/mod-on/grab/2", "act"), ("demo/mod-on/throw/1", "harness.mark"), ("demo/mod-on/throw/2", "act"),
            ("demo/mod-on", "run.end"),
            ("demo/mod-on", "events.watch"), ("demo/mod-on", "run.start"), ("demo/mod-on/main/1", "act")])

    def test_where_the_time_went(self):
        first, second = [rs["variants"][0]["times"] for rs in self.play(self.job(), self.job())]
        self.assertEqual(set(first), {"launch", "start", "steps", "back"})
        self.assertEqual(set(second), {"start", "steps", "stop"})
        self.assertTrue(all(isinstance(s, float) and s >= 0 for t in (first, second) for s in t.values()))


class PhaseTests(RoundsTestCase):
    def test_only_the_named_phases_are_played(self):
        def act(n, game, args):
            game.push_log({"text": "the axe is here"})
        self.each_run("act", act)
        rs = self.play(self.job(PHASES, phases=["grab"]))[0]
        v = rs["variants"][0]
        self.assertEqual(self.bodies(self.games[0], "act"), [{"steps": [{"tap": "special"}]}])
        self.assertEqual({p: s["status"] for p, s in v["phases"].items()}, {"grab": "ok", "throw": "not_run"})
        self.assertEqual(rs["phases"], ["grab"])
        rows = {r["name"]: r for r in rs["rows"]["mod-on"]}
        self.assertEqual(rs["rows"]["mod-on"][0]["status"], "INCONCLUSIVE")
        self.assertIn("throw", " ".join(rs["rows"]["mod-on"][0]["evidence"]))
        self.assertEqual([r["status"] for n, r in rows.items() if "flies" in n], ["SKIP"])
        self.assertEqual(rs["verdicts"]["mod-on"], "INCONCLUSIVE")

    def test_a_named_phase_brings_what_it_needs(self):
        """A phase called setup always plays, and a phase can name others it stands on. Alone, it would test a game
        nobody set up and still print rows."""
        text = BASE + """
phases:
  setup:
    - mark: ready
  fight:
    - mark: fought
  walk:
    needs: [fight]
    steps:
      - mark: walked
  jump:
    - mark: jumped
"""
        job = self.job(text, phases=["walk"])
        self.assertEqual((job.phases, job.brought), (["setup", "fight", "walk"], ["setup", "fight"]))
        rs = self.play(job)[0]
        self.assertEqual([s["phase"] for s in rs["variants"][0]["steps"]], ["setup", "fight", "walk"])
        self.assertIn("left out jump", rs["rows"]["mod-on"][0]["evidence"][0])
        self.assertEqual(self.job(text, phases=["setup"]).brought, [])
        self.assertFalse(self.job(text, phases=["walk", "jump"]).partial)

    def test_a_phase_can_only_need_one_before_it(self):
        for needs in ("[later]", "[nothing]", "[main]", "later", "[]x"):
            with self.subTest(needs=needs), self.assertRaises(scenario.ScenarioError) as cm:
                self.load(BASE + "phases:\n  main:\n    needs: %s\n    steps:\n      - tap: jump\n  later:\n    - tap: jump\n"
                          % needs)
        with self.assertRaises(scenario.ScenarioError):
            self.load(BASE + "phases:\n  main:\n    need: []\n    steps:\n      - tap: jump\n")

    def test_all_phases_named_is_a_whole_run(self):
        rs = self.play(self.job(PHASES, phases=["throw", "grab"]))[0]
        self.assertIsNone(rs["phases"])
        self.assertEqual([m["phase"] for m in rs["variants"][0]["markers"] if "step" in m],
                         ["grab", "grab", "throw", "throw"], "file order")

    def test_an_unknown_phase_is_refused_before_any_launch(self):
        with self.assertRaises(scenario.ScenarioError) as cm:
            self.job(PHASES, phases=["trow"])
        self.assertIn("grab, throw", str(cm.exception))


class CliTests(RoundsTestCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_times(self):
        code, text = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on", "--times", "3")
        self.assertEqual(code, 0, text)
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(len(re.findall(r"result set \d{8}-\d{6}-demo", text)), 3)
        self.assertIn("3 result sets: 3 PASS", text)
        self.assertIn("run 3 in its game", text)

    def test_two_files(self):
        one, two = self.write(SHORT), self.write(SHORT.replace("name: demo\n", "name: other\n", 1), "other.yaml")
        code, text = self.run_cli("scenario", "run", str(one), str(two), "--variant", "mod-on")
        self.assertEqual(code, 0, text)
        self.assertEqual(len(self.launches), 1)
        code, text = self.run_cli("scenario", "check", str(one), str(two))
        self.assertEqual((code, text.count("valid: ")), (0, 2), text)

    def test_fresh(self):
        self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on", "--times", "2", "--fresh")
        self.assertEqual(len(self.launches), 2)

    def test_a_pass_that_never_looked_at_the_mod_says_so_at_the_end(self):
        said = "no behaviour check: this shows the mod loads, not that it works"
        _, text = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on")
        self.assertNotIn(said, text)
        bare = SHORT.replace("    - event: {kind: projectile.spawned, min: 1, max: 1}\n", "    - single_player: {}\n")
        code, text = self.run_cli("scenario", "run", str(self.write(bare)), "--variant", "mod-on")
        self.assertEqual(code, 0, text)
        self.assertIn(said, text.splitlines()[-1])

    def test_a_result_this_version_does_not_know_is_no_pass(self):
        odd = lambda args, vr: checks.Row("event: a new kind of check", "DIM", "", ["too dark to tell"])
        with mock.patch.dict(checks.EVALUATORS, {"event": odd}):
            code, text = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on", "--times", "2")
        self.assertEqual(code, 1, text)
        self.assertIn("2 result sets: 2 INCONCLUSIVE", text)
        self.assertIn("DIM event: a new kind of check: too dark to tell", text)

    def test_a_broken_start_is_the_first_thing_said(self):
        RecordTests.broken_start(self)
        code, text = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on")
        self.assertEqual(code, 1, text)
        said = text[text.index("result set"):].splitlines()
        self.assertRegex(said[1], r"mod-on: FAIL .*: com\.Some\.Mod .*NullReferenceException: no such item")
        self.assertEqual(text.count("no such item"), 1, "once is enough")

    def test_a_partial_run_says_so_and_exits_0(self):
        self.each_run("act", lambda n, game, args: game.push_log({"text": "the axe is here"}))
        code, text = self.run_cli("scenario", "run", str(self.write(PHASES)), "--variant", "mod-on", "--phase", "grab")
        self.assertIn("not a pass", text)
        self.assertEqual(code, 0, text)

    def test_what_a_phase_brought_is_said(self):
        text = PHASES.replace("  throw:\n    - mark: thrown\n    - tap: primary\n",
                              "  throw:\n    needs: [grab]\n    steps:\n      - mark: thrown\n  drop:\n    - mark: dropped\n")
        _, said = self.run_cli("scenario", "run", str(self.write(text)), "--variant", "mod-on", "--phase", "throw")
        self.assertIn("playing throw, and grab, which it stands on", said)

    def test_an_autopilot_round_in_a_shared_game_prints_the_watch(self):
        rows = [{"run": FIRST + "#02", "autopilot": True, "stages": 3}]
        with mock.patch.object(cli.issuewatch, "rounds", lambda paths: rows), \
                mock.patch.object(cli.issuewatch, "report", lambda rows: ["issue watch: the table"]):
            _, said = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on")
        self.assertIn("issue watch: the table", said)

    def test_what_was_not_played_is_said(self):
        self.stop_answers[FIRST] = {"runId": FIRST, "exit": None, "diff": None}
        code, text = self.run_cli("scenario", "run", str(self.write(SHORT)), "--times", "2")
        self.assertEqual(code, 1)
        self.assertIn("the rest wasn't played", text)

    def test_the_times_are_printed(self):
        _, text = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on")
        self.assertRegex(text, r"launch \d+ s, run start \d+ s, steps \d+ s, stop \d+ s")

    def test_times_has_to_be_a_count(self):
        for bad in ("0", "-1", "many"):
            with mock.patch("sys.stderr", io.StringIO()):
                code, _ = self.run_cli("scenario", "run", str(self.write(SHORT)), "--times", bad)
            self.assertEqual(code, 2, bad)
        self.assertEqual(self.launches, [])


if __name__ == "__main__":
    unittest.main()
