"""Which runs share a game, what makes the next one take a fresh launch, and what each run's set holds of a game
it shared (rounds.py)."""

import contextlib
import hashlib
import io
import json
import re
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from runpilot import checks, cli, client, jsonio, lab, launcher, rounds, scenario, steps
from tests import fake_game, fixtures, test_scenario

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
        patcher = mock.patch.object(rounds.procs, "free_mb", return_value=9000)       # not what this PC has free now
        patcher.start()
        self.addCleanup(patcher.stop)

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
        one = ["events.watch", "run.start", "act", "harness.mark"]       # the mark closes the run's last window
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

    def test_a_game_that_grew_while_the_pc_is_low_on_memory_is_not_kept(self):
        with mock.patch.object(rounds.procs, "free_mb", return_value=rounds.FREE_MB - 1), \
                mock.patch.object(test_scenario.FakeProc, "private_mb", side_effect=[4400, 4400 + rounds.GROWN_MB, 4400]):
            self.play(self.job(), self.job())
        self.fresh_after("memory")

    def test_a_pc_that_is_low_on_memory_anyway_keeps_its_game(self):
        """A fresh game takes as much as the one it replaces, so the launch would buy nothing."""
        with mock.patch.object(rounds.procs, "free_mb", return_value=rounds.FREE_MB - 1):
            self.play(self.job(), self.job())
        self.assertEqual(len(self.launches), 1)

    def test_memory_that_cannot_be_read_stops_nothing(self):
        with mock.patch.object(rounds.procs, "free_mb", side_effect=rounds.procs.ProcError("no")):
            sets = self.play(self.job(), self.job())
        self.assertEqual([rs["variants"][0]["game"] for rs in sets], [{"nth": 1}, {"nth": 2}])
        self.assertEqual(len(self.launches), 1)

    def test_a_scenario_the_lab_cannot_be_made_ready_for_is_left_out(self):
        """The others still play: their profile has nothing to do with it."""
        def make(paths, sc, say=None, prepare=True):
            if sc.name == "broken":
                raise rounds.profiles.ProfileError("there is no Patch.dll at the place the file names")
            return ["built it"]
        broken = self.job(SHORT.replace("name: demo", "name: broken", 1))
        with mock.patch.object(rounds.ready, "make", make):
            sets = self.play(broken, self.job())
        self.assertEqual([(rs["scenario"], rs["prepared"]) for rs in sets], [("demo", ["built it"])])
        self.assertEqual((self.over, broken.rs), (None, None))
        self.assertIn("no Patch.dll", broken.refused)
        self.assertEqual(len(self.launches), 1)

    def test_each_variant_of_an_ab_gets_its_own_game(self):
        sets = self.play(self.job(variants=None), self.job(variants=None))
        self.assertEqual([l["variant"] for l in self.launches], ["mod-off", "mod-on"])
        self.assertEqual([[v["variant"] for v in rs["variants"]] for rs in sets], [["mod-off", "mod-on"]] * 2)
        self.assertEqual([[v["game"]["nth"] for v in rs["variants"]] for rs in sets], [[1, 1], [2, 2]])
        self.assertEqual([rs["comparable"] for rs in sets], [True, True])

    def test_an_unlock_of_the_mod_under_test_keeps_an_ab_comparable(self):
        """The game drops an earned unlock whose mod isn't loaded, so the two variants count differently."""
        def setup(game, variant):
            real = game.on_call["run.start"]
            game.on_call["run.start"] = lambda args: dict(real(args), unlocks=self.UNLOCKS - (variant == "mod-off"))
        self.setup_game = setup
        rs = self.play(self.job(variants=None))[0]
        self.assertEqual((rs["comparable"], rs["diffs"]), (True, []))

    def test_only_runs_that_need_the_same_game_share_one(self):
        other = SHORT.replace("name: demo\n", "name: other\n", 1)
        sets = self.play(self.job(), self.job(other.replace("level: L1", "level: L0")),
                         self.job(other.replace("kind: minimal", "kind: mirror")),
                         self.job(other, variants=("mod-off",)), self.job(other))
        runs = [rs["variants"][0]["run_id"] for rs in sets]
        self.assertEqual((runs[0], len(set(runs))), (runs[4], 4))

    def test_runs_share_a_game_only_when_it_starts_the_same_way(self):
        own, without, same = (self.job(SHORT + "start: %s\n" % start) for start in
                              ("game", "{without: [splash, assets]}", "{without: [assets, splash]}"))
        sets = self.play(self.job(), own, without, self.job(SHORT + "start: game\n"), same, self.job())
        runs = [rs["variants"][0]["run_id"] for rs in sets]
        self.assertEqual((runs[0], runs[1], runs[2], len(set(runs))), (runs[5], runs[3], runs[4], 3))
        self.assertEqual([l["scenario"]["start"] for l in self.launches], [None, "game", {"without": ["splash", "assets"]}])

    def test_a_set_says_when_its_game_started_another_way(self):
        [rs] = self.play(self.job())
        self.assertIsNone(rs["variants"][0]["start"])

        def setup(game, variant):
            game.hello["start"] = {"mode": "game", "on": [], "leftOut": ["splash"], "missing": []}
        self.setup_game = setup
        [rs] = self.play(self.job(SHORT + "start: game\n"))
        said = "The game's own start, with none of RunPilot's shortcuts"
        self.assertEqual(rs["variants"][0]["start"], said)
        self.assertEqual(self.written(rs)["variants"][0]["start"], said)

    def test_a_game_that_never_said_how_it_started_keeps_what_it_was_asked_for(self):
        """The launch may have failed because of that very start."""
        own, without = "The game's own start, with none of RunPilot's shortcuts", "The lab's start without splash, assets"

        def starts(*asked):
            return [self.written(self.play(self.job(SHORT + text))[0])["variants"][0]["start"] for text in asked]
        texts = "", "start: game\n", "start: {without: [assets, splash]}\n"
        self.fail_launch = {"mod-on"}
        self.assertEqual(starts(*texts), [None, own, without])
        self.fail_launch = set()
        self.setup_game = lambda game, variant: setattr(game, "hello", None)
        self.assertEqual(starts(*texts), [None, own, without])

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

    def console_after(self, allow, step, own=""):
        """The error of a run with this step, played in a game that also allows another scenario's commands."""
        def text(name, allow, step):
            return SHORT.replace("name: demo\n", "name: %s\n" % name, 1).replace(
                "watch:", "console_allow: [%s]\nfresh: false\nwatch:" % allow).replace(
                "  - tap: special\n", "  - tap: special\n  - %s\n" % step)
        self.launches.clear()
        sets = self.play(self.job(text("one", allow, "mark: one")), self.job(text("two", own, step)))
        self.assertEqual(len(self.launches), 1)
        return sets[1]["variants"][0]["error"]

    def test_a_command_of_another_scenario_is_found_however_it_is_sent(self):
        for step in ("console: 'echo hi; demo_god on'", "console: DEMO_GOD on", "console: '\"demo_god\" on'",
                     "console: '/* x; */ demo_god on'", "call: {command: console.run, args: {line: 'echo hi; Demo_God on'}}"):
            with self.subTest(step=step):
                self.assertIn("demo_god isn't in this scenario's console_allow", self.console_after("demo_god", step) or "")
        for step in ("console: \"echo 'x; demo_god'\"", "console: echo demo_god", "console: 'echo hi // ; demo_god'"):
            with self.subTest(step=step):
                self.assertIsNone(self.console_after("demo_god", step), "it only prints the name")

    def test_a_command_a_scenario_may_use_alone_is_not_refused(self):
        """Every game allows DebugToolkit's and the game's own harmless commands, and a name's capitals don't count."""
        for allow, step, own in (("kill_all", "console: kill_all", ""), ("God", "console: god", ""),
                                 ("run_print_seed", "console: run_print_seed", ""),
                                 ("demo_size", "console: demo_size 3", "Demo_Size")):
            with self.subTest(step=step):
                self.assertIsNone(self.console_after(allow, step, own))

    def test_a_scenario_that_sends_console_commands_gets_its_own_launches(self):
        """DebugToolkit keeps its toggles to itself: the same `no_enemies` in the next run would switch enemies back on."""
        for step in ("console: no_enemies", "call: {command: console.run, args: {line: god}}"):
            text = SHORT.replace("  - tap: special\n", "  - %s\n  - tap: special\n" % step, 1)
            self.assertTrue(self.load(text).fresh, step)
            self.assertFalse(self.load(text.replace("watch:", "fresh: false\nwatch:")).fresh, step)
        self.assertFalse(self.load(SHORT).fresh)

    def test_fresh_gives_every_run_its_own_launch(self):
        self.play(self.job(), self.job(), fresh=True)
        self.assertEqual(len(self.launches), 2)
        self.assertEqual([c for g in self.games for c in self.commands(g) if c == "run.end"], [])

    def test_a_scenario_can_ask_for_its_own_launch(self):
        text = SHORT.replace("watch:", "fresh: true\nwatch:")
        self.play(self.job(text), self.job(text), self.job())
        self.assertEqual(len(self.launches), 3)
        self.launches.clear()
        self.play(self.job(), self.job(text))
        self.assertEqual(len(self.launches), 2, "nor is it played in the game of a plain one before it")
        with self.assertRaises(scenario.ScenarioError):
            self.load(SHORT.replace("watch:", "fresh: maybe\nwatch:"))

    def test_the_plain_call_is_one_set(self):
        rs = scenario.run(self.P, self.load(SHORT), variants=["mod-on"])
        self.assertEqual(rs["verdicts"]["mod-on"], "PASS")
        self.assertEqual(len(self.launches), 1)

    def test_scenarios_pass_collect_and_record_their_own_collected_files(self):
        one = SHORT.replace("name: demo\n", "name: one\n", 1).replace(
            "watch:", "collect: [BepInEx/ModA/trace-*.jsonl]\nwatch:")
        two = SHORT.replace("name: demo\n", "name: two\n", 1).replace(
            "watch:", "collect: [BepInEx/ModB/trace-*.jsonl, BepInEx/ModB/missing-*.log]\nwatch:")
        three = SHORT.replace("name: demo\n", "name: three\n", 1)

        def fake_stop(paths, handle, yes=False, say=None):
            self.stops.append(handle.run_id)
            return {
                "runId": handle.run_id, "exit": {"reason": "quit-requested", "code": 0}, "diff": dict(self.CLEAN),
                "registry": None, "steam": None, "focus": [],
                "collectedFiles": [
                    {"source": "BepInEx/ModA/trace-1.jsonl", "file": "trace-1.jsonl"},
                    {"source": "BepInEx/ModB/trace-2.jsonl", "file": "trace-2.jsonl"},
                ],
                "collectMissing": ["BepInEx/ModB/missing-*.log"],
            }

        with mock.patch.object(scenario.launcher, "stop", fake_stop):
            sets = self.play(self.job(one), self.job(two), self.job(three))
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(self.launches[0]["scenario"]["collect"], [
            "BepInEx/ModA/trace-*.jsonl",
            "BepInEx/ModB/trace-*.jsonl",
            "BepInEx/ModB/missing-*.log",
        ])
        self.assertEqual(sets[0]["variants"][0]["collected_files"],
                         [{"source": "BepInEx/ModA/trace-1.jsonl", "file": "trace-1.jsonl"}])
        self.assertEqual(sets[0]["variants"][0]["collect_missing"], [])
        self.assertEqual(sets[1]["variants"][0]["collected_files"],
                         [{"source": "BepInEx/ModB/trace-2.jsonl", "file": "trace-2.jsonl"}])
        self.assertEqual(sets[1]["variants"][0]["collect_missing"], ["BepInEx/ModB/missing-*.log"])
        self.assertEqual(sets[2]["variants"][0]["collected_files"], [])
        self.assertEqual(sets[2]["variants"][0]["collect_missing"], [])


class BenchmarkResetTests(RoundsTestCase):
    def bench(self, body="MercBody", opt=True):
        job = rounds.Job(self.load("""
name: bench-test
profile: {name: smoke, kind: minimal, source: Default, packages: []}
run: {survivor: %s, seed: 123, stage: snowyforest, pod: false, level: L0, difficulty: Easy}
phases:
  play:
    - autopilot: {until: {stage: 2}, speed: 1, loot: full, timeout_s: 850}
checks:
  all:
    - event: {kind: run.gameover, max: 0}
""" % body))
        job.reuse_after_loss = opt
        return job

    def simulate(self, ending="StandardLoss", death=True, teardown=True, title="title", unlocks=485):
        def setup(game, variant):
            def start(args):
                return dict(args, ready=True, god="off", applied=[{"ok": True}],
                            runSeedRead=args["seed"], unlocks=self.UNLOCKS)

            def pilot(args):
                game.push_event("autopilot.begin", args)
                if death:
                    game.push_event("character.death", {"player": True})
                if ending:
                    game.push_event("run.gameover", {"ending": ending, "win": False})
                return {"ended": "run over", "loot": "full", "speed": 1}

            def end(args):
                if teardown:
                    game.push_event("run.end", {})
                return dict(stage=title, settingsStuck=[], settingsRestored=[], unlocks=unlocks)

            game.on_call.update({"run.start": start, "autopilot.start": pilot, "run.end": end})
        self.setup_game = setup

    def test_confirmed_loss_restarts_and_switches_survivor(self):
        self.simulate()
        sets = self.play(self.bench(), self.bench("HuntressBody"), self.bench("HuntressBody"))
        self.assertEqual(len(self.launches), 1, self.said)
        self.assertEqual(self.commands(self.games[0]).count("run.end"), 2)
        self.assertEqual([s["verdicts"]["default"] for s in sets], ["FAIL"] * 3)
        variants = [s["variants"][0] for s in sets]
        self.assertEqual([v["manifest"]["survivor"] for v in variants], ["MercBody", "HuntressBody", "HuntressBody"])
        self.assertEqual([v["game"].get("afterLoss", False) for v in variants], [False, True, True])
        for v in variants:
            self.assertEqual(sum(e["kind"] == "run.gameover" for e in v["events"]), 1)
            self.assertFalse(any(e["kind"] == "run.end" for e in v["events"]))

    def test_both_jobs_must_allow_loss_reset(self):
        self.simulate()
        self.play(self.bench(), self.bench(opt=False), self.bench())
        self.assertEqual(len(self.launches), 3)

    def test_loss_reset_requires_both_death_and_standard_ending(self):
        for change in (dict(death=False), dict(ending=None), dict(ending="Other")):
            with self.subTest(change=change):
                self.launches.clear()
                self.simulate(**change)
                self.play(self.bench(), self.bench())
                self.fresh_after("died")

    def test_loss_reset_needs_title_destroy_and_unchanged_unlocks(self):
        for change in (dict(teardown=False), dict(title="run"), dict(unlocks=self.UNLOCKS+1)):
            with self.subTest(change=change):
                self.launches.clear()
                self.simulate(**change)
                self.play(self.bench(), self.bench())
                self.assertEqual(len(self.launches), 2, self.said)
                self.assertIn("run.end", self.commands(self.games[-2]))

    def test_missing_pair_cannot_masquerade_as_a_normal_clear(self):
        self.simulate(ending=None, death=False)
        self.play(self.bench(), self.bench())
        self.fresh_after("loss")

    def test_loss_reset_rejects_incomplete_traces_or_wrong_start(self):
        self.simulate()
        result = self.play(self.bench())[0]
        job = self.bench()
        sample = types.SimpleNamespace(job=job, v=result["variants"][0], step_failed=False, refused=None, done=True)
        self.assertTrue(rounds._standard_loss(sample))
        v = sample.v
        for update in ({"logs_dropped": 1}, {"events_dropped": 2}, {"results": {}}, {"error": "failed"},
                       {"manifest": dict(v["manifest"], survivor="AnotherBody")},
                       {"manifest": dict(v["manifest"], unlocks=None)},
                       {"manifest": dict(v["manifest"], runSeedRead=999)},
                       {"manifest": dict(v["manifest"], applied=[dict(ok=False)])},
                       {"events": list(reversed(v["events"]))},
                       {"events": v["events"] + [{"kind": "character.death", "data": {"player": True}}]}):
            with mock.patch.dict(v, update):
                self.assertFalse(rounds._standard_loss(sample), list(update))

    def test_loss_reset_keeps_game_limit(self):
        self.simulate()
        self.play(*(self.bench() for _ in range(rounds.RUNS_PER_GAME + 1)))
        self.assertEqual(len(self.launches), 2, self.said)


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

    def test_after_a_death_the_game_did_not_end_over(self):
        """A respawn step brings the body back, or the run was over first. An enemy's death is no reason."""
        for player, launches in ((True, 2), (False, 1)):
            with self.subTest(player=player):
                self.launches.clear()
                self.each_run("act", lambda n, game, args: game.push_event("character.death", {"player": player}))
                self.play(self.job(), self.job())
                self.assertEqual(len(self.launches), launches, self.said)

    def test_after_an_unlock(self):
        self.each_run("run.start", lambda n, game, args: {"seed": 1, "unlocks": 480, "ready": True})
        self.play(self.job(), self.job())                                    # the fake's run.end counts UNLOCKS
        self.fresh_after("unlocked")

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

    def test_the_way_back_gets_the_time_the_game_takes_for_it(self):
        """run.end itself waits up to 60 s for the title, longer than a plain call may take."""
        self.play(self.job(), self.job())
        (end,) = [c["body"] for c in self.games[0].calls if c["path"] == "/v1/call" and c["body"]["command"] == "run.end"]
        self.assertEqual(end["timeoutMs"], rounds.RUN_END_S * 1000)
        self.assertGreater(rounds.RUN_END_S, 60 + 10)

    def test_after_a_steam_check_that_fails(self):
        """What can't be checked counts as changed."""
        with mock.patch.object(rounds.baseline, "steam_check", side_effect=OSError("the cloud folder is locked")):
            self.play(self.job(), self.job())
        self.fresh_after("the cloud folder is locked")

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
        self.assertFalse(any("fresh game" in s for s in self.said), "nothing more is played, so none follows")


class RefusedStepTests(RoundsTestCase):
    GIVE = BASE + "steps:\n  - give: {item: Syringe}\nchecks:\n  all:\n    - saves_unchanged: {}\n"

    def refuse(self, command, kind, status, msg, retryable=False, only_first=False):
        def call(n, game, args):
            if not only_first or len(self.launches) == 1:
                raise fake_game.GameError(kind, status, msg, retryable)
        self.each_run(command, call)

    def test_a_refused_step_is_not_tried_again(self):
        for kind, status, msg in (("invalid_request", 400, "item: 'Syringe' is unknown"),
                                  ("forbidden", 403, "console command blocked: x"),
                                  ("not_found", 404, "unknown command: items.give")):
            for fresh in (False, True):
                with self.subTest(kind=kind, fresh=fresh):
                    self.launches.clear()
                    self.said.clear()
                    self.refuse("items.give", kind, status, msg)
                    sets = self.play(self.job(self.GIVE), self.job(self.GIVE), self.job(self.GIVE), fresh=fresh)
                    self.assertEqual(len(self.launches), 1, self.said)
                    self.assertIsNone(self.over)
                    self.assertFalse(any("fresh game" in s for s in self.said), self.said)
                    errors = [rs["variants"][0]["error"] for rs in sets]
                    self.assertIn(msg, errors[0])
                    self.assertNotIn("not tried", errors[0])
                    self.assertEqual(["not tried" in e and msg in e for e in errors[1:]], [True, True])
                    self.assertEqual([rs["verdicts"]["mod-on"] for rs in sets], ["FAIL", "FAIL", "FAIL"])
                    self.assertEqual(self.written(sets[1])["verdicts"]["mod-on"], "FAIL")

    def test_a_refused_run_start_or_watch_is_not_tried_again(self):
        for command, msg in (("run.start", "survivor: 'Bogus' is unknown"),
                             ("events.watch", "prefab: 'Bogus' is unknown")):
            with self.subTest(command=command):
                self.launches.clear()
                self.refuse(command, "invalid_request", 400, msg)
                sets = self.play(self.job(), self.job())
                self.assertEqual(len(self.launches), 1)
                self.assertIn(msg, sets[0]["variants"][0]["error"])
                self.assertIn("not tried", sets[1]["variants"][0]["error"])
                self.assertIn(msg, sets[1]["variants"][0]["error"])
                self.assertEqual([rs["verdicts"]["mod-on"] for rs in sets], ["FAIL", "FAIL"])

    def test_a_borrowed_console_command_is_not_tried_again(self):
        one = SHORT.replace("name: demo\n", "name: one\n", 1).replace(
            "watch:", "console_allow: [demo_god]\nfresh: false\nwatch:")
        two = SHORT.replace("name: demo\n", "name: two\n", 1).replace(
            "watch:", "fresh: false\nwatch:").replace(
            "  - tap: special\n", "  - tap: special\n  - console: demo_god off\n")
        sets = self.play(self.job(one), self.job(two), self.job(two))
        self.assertEqual(len(self.launches), 1)
        self.assertIsNone(sets[0]["variants"][0]["error"])
        self.assertIn("demo_god isn't in this scenario's console_allow", sets[1]["variants"][0]["error"])
        self.assertIn("not tried", sets[2]["variants"][0]["error"])

    def test_a_refused_step_leaves_other_scenarios_and_variants(self):
        self.refuse("items.give", "invalid_request", 400, "unknown item")
        other = SHORT.replace("name: demo\n", "name: other\n", 1)
        sets = self.play(self.job(self.GIVE), self.job(self.GIVE), self.job(other))
        self.assertEqual(len(self.launches), 2)
        self.assertIn("not tried", sets[1]["variants"][0]["error"])
        self.assertIsNone(sets[2]["variants"][0]["error"])
        self.assertEqual(sets[2]["verdicts"]["mod-on"], "PASS")

        self.launches.clear()

        def setup(game, variant):
            if variant == "mod-off":
                game.on_call["items.give"] = lambda args: (_ for _ in ()).throw(
                    fake_game.GameError("invalid_request", 400, "mod item missing"))
        self.setup_game = setup
        sets = self.play(self.job(self.GIVE, variants=None), self.job(self.GIVE, variants=None))
        self.assertEqual(len(self.launches), 2)
        by_v = lambda rs: {v["variant"]: v for v in rs["variants"]}
        self.assertIn("mod item missing", by_v(sets[0])["mod-off"]["error"])
        self.assertIn("not tried", by_v(sets[1])["mod-off"]["error"])
        self.assertIsNone(by_v(sets[0])["mod-on"]["error"])
        self.assertIsNone(by_v(sets[1])["mod-on"]["error"])

    def test_a_refused_phase_leaves_a_run_that_does_not_play_it(self):
        text = PHASES.replace("  - tap: primary\n", "  - give: {item: Syringe}\n")
        self.refuse("items.give", "invalid_request", 400, "unknown item")
        sets = self.play(self.job(text, phases=["grab", "throw"]), self.job(text, phases=["grab"]))
        self.assertEqual(len(self.launches), 2)
        self.assertIn("unknown item", sets[0]["variants"][0]["error"])
        self.assertIsNone(sets[1]["variants"][0]["error"])

        self.launches.clear()
        text_grab = PHASES.replace("  - tap: special\n", "  - give: {item: Syringe}\n")
        sets = self.play(self.job(text_grab, phases=["grab"]), self.job(text_grab, phases=["grab", "throw"]))
        self.assertEqual(len(self.launches), 1)
        self.assertIn("not tried", sets[1]["variants"][0]["error"])

    def test_transient_errors_still_try_the_next_run(self):
        cases = (("precondition_failed", 412, "no player body", False),
                 ("timeout", 504, "deadline", False),
                 ("unavailable", 503, "quitting", True),
                 ("conflict", 409, "paused", False),
                 ("internal", 500, "threw", False),
                 ("invalid_request", 400, "try later", True))
        for kind, status, msg, retryable in cases:
            with self.subTest(kind=kind, retryable=retryable):
                self.launches.clear()
                self.refuse("items.give", kind, status, msg, retryable=retryable, only_first=True)
                sets = self.play(self.job(self.GIVE), self.job(self.GIVE))
                self.assertEqual(len(self.launches), 2)
                self.assertEqual([bool(rs["variants"][0]["error"]) for rs in sets], [True, False])

    def test_a_missing_job_while_polling_is_not_treated_as_a_wrong_request(self):
        def give(n, game, args):
            if len(self.games) == 1:
                return ("job", ["running"], {})
            return {}
        self.each_run("items.give", give)
        real_job = client.Client.job

        def job(api, job_id, wait_ms=20000):
            raise client.RunPilotError("not_found", 404, "no such job: %s" % job_id)
        with mock.patch.object(client.Client, "job", job):
            sets = self.play(self.job(self.GIVE), self.job(self.GIVE))
        self.assertEqual(len(self.launches), 2)
        self.assertEqual([bool(rs["variants"][0]["error"]) for rs in sets], [True, False])
        self.assertIsNotNone(real_job)

    def test_an_async_job_refused_as_invalid_request_is_not_tried_again(self):
        def give(n, game, args):
            return ("job", ["running"], {})
        self.each_run("items.give", give)

        def job(api, job_id, wait_ms=20000):
            raise client.RunPilotError("invalid_request", 400, "bad arg", False, {"jobId": job_id})
        with mock.patch.object(client.Client, "job", job):
            sets = self.play(self.job(self.GIVE), self.job(self.GIVE))
        self.assertEqual(len(self.launches), 1)
        self.assertIn("not tried", sets[1]["variants"][0]["error"])

    def test_a_refused_step_still_puts_settings_back(self):
        text = self.GIVE.replace(
            "  - give: {item: Syringe}\n",
            "  - call: {command: config.set, args: {guid: com.some.mod, section: A, key: k, value: '1'}}\n"
            "  - give: {item: Syringe}\n")
        self.refuse("items.give", "invalid_request", 400, "unknown item")
        sets = self.play(self.job(text), self.job(text))
        self.assertEqual(len(self.launches), 1)
        self.assertIn("run.end", self.commands(self.games[0]))
        self.assertIn("not tried", sets[1]["variants"][0]["error"])

    def test_a_refused_step_respects_a_held_stop(self):
        self.stop_answers[FIRST] = {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True}
        self.refuse("items.give", "invalid_request", 400, "unknown item")
        sets = self.play(self.job(self.GIVE), self.job(self.GIVE))
        self.assertEqual(len(self.launches), 1)
        self.assertEqual(len(sets), 1, "a held stop ends the batch before skipping repeats")
        self.assertIn("held", self.over)


class SettingTests(RoundsTestCase):
    """BepInEx writes a changed setting to the lab's profile at once, so it has to be back before the next launch."""
    SETS = SHORT.replace("  - tap: special\n", "  - call: {command: config.set, args: {guid: com.some.mod, section: A, "
                         "key: leash, value: '99'}}\n  - tap: special\n", 1)

    def setUp(self):
        super().setUp()
        self.leash, self.read = 10, []                         # what the lab's profile holds, and what each run began with

        def setup(game, variant):
            start, end = game.on_call["run.start"], game.on_call["run.end"]
            memory = {}

            def run_start(args):
                memory["leash"] = self.leash
                self.read.append(self.leash)
                return start(args)

            def run_end(args):
                self.leash = memory["leash"]
                return end(args)
            game.on_call.update({"run.start": run_start, "run.end": run_end, "config.set": self.set_leash})
        self.setup_game = setup

    def set_leash(self, args):
        self.leash = args["value"]
        return {"value": args["value"], "appliesAt": "now"}

    def test_the_next_game_starts_with_the_setting_as_it_was(self):
        for fresh in (False, True):
            with self.subTest(fresh=fresh):
                self.read.clear()
                sets = self.play(*[self.job(self.SETS) for _ in range(5)], fresh=fresh)
                self.assertEqual((self.read, self.leash), ([10] * 5, 10))
                self.assertEqual({rs["verdicts"]["mod-on"] for rs in sets}, {"PASS"})
                self.assertIsNone(self.over)

    def test_a_run_that_failed_puts_it_back_too(self):
        real = self.setup_game

        def setup(game, variant):
            real(game, variant)

            def act(args):
                raise fake_game.GameError("internal", 500, "no body")
            game.on_call["act"] = act
        self.setup_game = setup
        self.play(self.job(self.SETS), self.job(self.SETS))
        self.assertEqual((self.read, self.leash), ([10, 10], 10))

    def test_a_run_that_set_nothing_is_not_sent_back_first(self):
        """It costs several seconds a game."""
        self.play(self.job())
        self.assertNotIn("run.end", self.commands(self.games[0]))

    def test_a_setting_that_will_not_go_back_ends_everything(self):
        stuck = {"stage": "title", "seconds": 2, "settingsStuck": ["Some.cfg [A] leash"], "unlocks": self.UNLOCKS}
        for text in (SHORT, self.SETS):
            for fresh in (False, True):
                if fresh and text is SHORT:
                    continue                                       # nothing is known to have changed
                with self.subTest(sets=text is self.SETS, fresh=fresh):
                    self.launches.clear()
                    self.setup_game = lambda game, variant: game.on_call.update(
                        {"run.end": lambda args: stuck, "config.set": self.set_leash})
                    self.play(self.job(text), self.job(text), fresh=fresh)
                    self.assertEqual(len(self.launches), 1)
                    self.assertIn("Some.cfg [A] leash", self.over)

    def test_a_way_back_that_fails_after_a_setting_was_changed_ends_everything(self):
        def end(args):
            raise fake_game.GameError("timeout", 408, "waited 60 s for the title screen")
        for fresh in (False, True):
            with self.subTest(fresh=fresh):
                self.launches.clear()
                self.setup_game = lambda game, variant: game.on_call.update({"run.end": end, "config.set": self.set_leash})
                sets = self.play(self.job(self.SETS), self.job(self.SETS), fresh=fresh)
                self.assertEqual(len(self.launches), 1)
                self.assertIn("com.some.mod [A] leash", self.over)
                self.assertIn("title screen", self.over)
                self.assertEqual(sets[0]["verdicts"]["mod-on"], "PASS", "the run itself was played")

    def test_a_crash_after_a_setting_was_changed_ends_everything(self):
        def act(args):
            self.handles[-1].proc.dead = True
        self.setup_game = lambda game, variant: game.on_call.update({"act": act, "config.set": self.set_leash})
        self.play(self.job(self.SETS), self.job(self.SETS))
        self.assertEqual(len(self.launches), 1)
        self.assertIn("com.some.mod [A] leash", self.over)

    def test_ctrl_c_says_which_setting_is_left(self):
        with mock.patch.object(steps.Runner, "_tap", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.play(self.job(self.SETS))
        self.assertTrue(any("com.some.mod [A] leash" in s for s in self.said), self.said)

    def test_a_changed_cloud_copy_goes_first(self):
        """The stop holds that game, and nothing is done in it before."""
        self.steam_changed = ["UserProfiles/x.xml"]
        self.stop_answers[FIRST] = {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True}
        self.play(self.job(self.SETS))
        self.assertNotIn("run.end", self.commands(self.games[0]))
        self.assertIn("held for your decision", self.over)
        self.assertIn("com.some.mod [A] leash", self.over)


class LostRecordTests(unittest.TestCase):
    def test_a_gap_in_the_files_of_a_game_that_is_gone_counts_as_dropped(self):
        """Each record has the next number, so one that never reached the file (a failed write) leaves a gap. The checks
        that need every record fail on a dropped one; read from the file, a gap passed for a whole record."""
        def gone():
            raise steps.Died("the game ended")
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            for name, seqs in (("events", (2, 3, 4, 7)), ("logs", (1, 2, 3))):
                for seq in seqs:
                    jsonio.append_jsonl(run_dir / (name + ".jsonl"), {"seq": seq, "kind": "x"})
            runner = types.SimpleNamespace(alive=gone, handle=types.SimpleNamespace(run_dir=run_dir), events=[], logs=[],
                                           event_cursor=2, log_cursor=1, events_dropped=1, logs_dropped=0)
            rounds._catch_up(runner)
        self.assertEqual([e["seq"] for e in runner.events], [3, 4, 7])
        self.assertEqual((runner.events_dropped, runner.event_cursor), (3, 7), "5 and 6 are missing")
        self.assertEqual((runner.logs_dropped, runner.log_cursor), (0, 3), "nothing is missing here")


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

    def test_what_a_launch_says_about_the_last_crash_is_said(self):
        """Only rp launch said that a save had changed after a crash: a scenario, a gate or a benchmark never did."""
        real = self.fake_launch

        def launch(paths, profile, **kw):
            kw["say"]("after run X ended and Steam settled: Changed: remote/a")
            return real(paths, profile, **kw)
        with mock.patch.object(scenario.launcher, "launch", launch):
            self.play(self.job())
        self.assertEqual(sum("Steam settled" in s for s in self.said), 1, self.said)

    def test_a_game_that_is_still_closing_ends_everything(self):
        self.stop_answers[FIRST] = {"runId": FIRST, "closing": True, "diff": None, "exit": {"reason": "quit-requested"}}
        self.play(self.job(), self.job(variants=("mod-off",)))
        self.assertEqual(len(self.launches), 1)
        self.assertIn("still closing", self.over)

    def test_a_game_that_could_not_be_stopped_ends_everything(self):
        """It holds the lab. A save check that isn't clean is another thing, and would send a person to the saves."""
        self.stop_answers[FIRST] = {"runId": FIRST, "running": True}
        rs = self.play(self.job(), self.job(variants=("mod-off",)))[0]
        self.assertEqual((len(self.launches), rs["verdicts"]["mod-on"]), (1, "FAIL"))
        self.assertEqual(self.over, "run %s's game is still running: it didn't quit and couldn't be stopped" % FIRST)

    def test_every_set_is_made_ready_before_one_of_its_runs_is_played(self):
        """Also when its first run shares the game of another set. Later on, its variants could test two builds."""
        made, both = [], ("mod-off", "mod-on")
        with mock.patch.object(rounds.ready, "make", lambda *args: made.append(len(self.launches)) or []):
            self.play(self.job(variants=both), self.job(variants=both))
        self.assertEqual((made, len(self.launches)), ([0, 0], 2))

    def test_a_set_that_cannot_be_made_ready_shares_no_game(self):
        for nth in (0, 1):
            with self.subTest(nth=nth):
                jobs = [self.job(), self.job()]
                started = len(self.launches)

                def make(paths, sc, *rest):
                    if sc is jobs[nth].sc:
                        raise rounds.profiles.ProfileError("another build is asked for")
                    return []
                with mock.patch.object(rounds.ready, "make", make):
                    sets = self.play(*jobs)
                self.assertEqual([job.refused for job in jobs], ["another build is asked for", None][::1 - 2 * nth])
                self.assertEqual((len(sets), len(self.launches) - started), (1, 1))
                self.assertEqual(self.commands(self.games[-1]).count("run.start"), 1)

    def crash(self, games=1):
        """The first games die in their first run."""
        def act(n, game, args):
            if len(self.games) <= games:
                self.handles[len(self.games) - 1].proc.dead = True
        self.each_run("act", act)

    def crash_in_run(self, nth):
        """Every game dies in its nth run."""
        def act(n, game, args):
            if n == nth:
                self.handles[self.games.index(game)].proc.dead = True
        self.each_run("act", act)

    def saves(self, rs):
        """The set's saves row, as it is on disk."""
        return next(r for r in self.written(rs)["rows"]["mod-on"] if r["name"] == "saves unchanged")

    def test_a_change_after_a_crash_fails_the_runs_before_it_too(self):
        self.crash_in_run(2)
        self.after_settle = dict(self.CLEAN, changed=["UserProfiles/x.xml"])
        for jobs in (3, 2):                                    # with and without a run that still waits
            with self.subTest(jobs=jobs):
                self.launches.clear()
                sets = self.play(*[self.job() for _ in range(jobs)])
                self.assertEqual((len(self.launches), len(sets)), (1, 2))
                for rs in sets:
                    self.assertEqual(self.written(rs)["verdicts"]["mod-on"], "FAIL")
                    self.assertEqual(self.saves(rs)["status"], "FAIL")
                    self.assertIn("UserProfiles/x.xml", " ".join(self.saves(rs)["evidence"]))
                    self.assertIn("UserProfiles/x.xml", rounds.baseline.describe(rs["variants"][0]["stop"]["diff"]))
                self.assertIn("last save check", self.over)

    def test_a_check_after_a_crash_that_never_came_passes_nothing(self):
        self.crash_in_run(2)
        self.after_settle = None
        sets = self.play(self.job(), self.job())
        self.assertEqual([self.saves(rs)["status"] for rs in sets], ["FAIL", "FAIL"])
        self.assertIn("never came", " ".join(self.saves(sets[0])["evidence"]))

    def test_a_clean_check_after_a_crash_keeps_the_runs_before_it(self):
        self.crash_in_run(2)
        seen, real = [], rounds._Player._settle

        def settle(player, *args):
            seen.append(self.saves(player.jobs[0].rs)["status"])
            return real(player, *args)
        with mock.patch.object(rounds._Player, "_settle", settle):
            sets = self.play(self.job(), self.job())
        self.assertEqual(seen, ["FAIL"], "until that check is in, nothing says the saves are fine")
        self.assertEqual([rs["verdicts"]["mod-on"] for rs in sets], ["PASS", "FAIL"])
        self.assertIsNone(self.over)

    def test_a_game_that_was_closed_owes_no_other_check(self):
        """The watcher checks again only after a crash. He can close the window, and the rest still plays."""
        for reason in rounds.watch.CLEAN_EXITS:
            with self.subTest(reason=reason):
                self.crash_in_run(2)
                self.launches.clear()
                self.died_of, self.after_settle = {"reason": reason, "code": 0}, None
                sets = self.play(self.job(), self.job(), self.job())
                self.assertEqual([rs["verdicts"]["mod-on"] for rs in sets], ["PASS", "FAIL", "PASS"])
                self.assertEqual((len(self.launches), self.over), (2, None))

    def test_a_lobby_fails_the_run_it_came_in_and_ends_everything(self):
        self.crash_in_run(3)
        self.died_of = {"reason": "lobby", "code": 0}
        text = SHORT.replace("    - saves_unchanged: {}\n", "    - saves_unchanged: {}\n    - single_player: {}\n")
        sets = self.play(*[self.job(text) for _ in range(4)])
        self.assertEqual([rs["verdicts"]["mod-on"] for rs in sets], ["PASS", "PASS", "FAIL"])
        self.assertIn("a lobby appeared or couldn't be ruled out", str(sets[2]["rows"]["mod-on"]).replace("\\'", "'"))
        self.assertEqual(len(self.launches), 1)
        self.assertIn("lobby", self.over)

    def test_a_failed_launch_with_a_save_check_that_is_not_clean_ends_everything(self):
        dirty = dict(self.CLEAN, changed=["Prefs.xml"])
        for stop in ({"diff": dirty}, {"diff": dict(self.CLEAN), "diffAfterSettle": dirty}, {"diff": None}):
            with self.subTest(stop=stop):
                self.launches.clear()

                def launch(paths, profile, **kw):
                    self.launches.append(profile)
                    raise launcher.LaunchError("the watcher didn't start", stop=dict(stop, runId=FIRST))
                with mock.patch.object(scenario.launcher, "launch", launch):
                    sets = self.play(self.job(), self.job())
                self.assertEqual((len(self.launches), len(sets)), (1, 1))
                self.assertIn("save check of run %s isn't clean" % FIRST, self.over)

    def test_a_failed_launch_keeps_the_stop_record_of_a_game_that_came_up(self):
        """The record alone doesn't say so: a launch that Steam never answered leaves one too, and no process."""
        stop = {"runId": FIRST, "diff": dict(self.CLEAN), "exit": "gone", "failure": "the game exited during the start"}
        run_json = self.P.lab_root / "runs" / FIRST / "run.json"
        for record, error, kept in ((None, launcher.LaunchError("Steam isn't running"), None),
                                    ({"runId": FIRST, "pid": None}, launcher.LaunchError("it didn't start", stop=stop), None),
                                    ({"runId": FIRST, "pid": 4711}, launcher.LaunchError("it exited", stop=stop), stop)):
            with self.subTest(str(error)), mock.patch.object(scenario.launcher, "launch", side_effect=error):
                if record is not None:
                    fixtures.put(run_json, json.dumps(record).encode("utf-8"))
                v = self.play(self.job())[0]["variants"][0]
                self.assertEqual((v.get("launch_stop"), "launch_stop" in v), (kept, kept is not None))

    def test_a_failed_launch_does_not_wait_for_another_sessions_run(self):
        """The profile is checked before the lock, so nothing in the error says whose run has the lab."""
        patcher = mock.patch.object(lab, "lock_info", lambda paths: {"runId": "20261209-090000-other", "alive": True})
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(scenario, "_ensure_profile", side_effect=rounds.profiles.ProfileError("couldn't rename A.dll")), \
                mock.patch.object(rounds, "SETTLE_WAIT_S", 0.05):
            sets = self.play(self.job(), self.job())
        self.assertEqual(["couldn't rename" in rs["variants"][0]["error"] for rs in sets], [True, True])
        self.assertIsNone(self.over)

    def interrupt_in_run(self, nth):
        def tap(runner, *args):
            if runner.handle.proc is self.handles[0].proc and self.commands(self.games[0]).count("run.start") == nth:
                raise KeyboardInterrupt()
            return real(runner, *args)
        real = steps.Runner._tap
        return mock.patch.object(steps.Runner, "_tap", tap)

    def test_ctrl_c_keeps_the_runs_that_were_over(self):
        sets = [self.job(), self.job(), self.job(), self.job()]
        with self.interrupt_in_run(3), self.assertRaises(KeyboardInterrupt):
            self.play(*sets)
        self.assertEqual(self.stops, [FIRST])
        self.assertIsNone(sets[3].rs)
        on_disk = [self.written(job.rs) for job in sets[:3]]
        self.assertEqual([rs["verdicts"]["mod-on"] for rs in on_disk], ["PASS", "PASS", "FAIL"])
        self.assertIn("interrupted", on_disk[2]["variants"][0]["error"])

    def test_ctrl_c_still_says_what_that_stop_found(self):
        for answer, want in (({"steam_changed": ["x"], "paused": True, "held": True}, "held for your decision"),
                             ({"runId": FIRST, "exit": None, "diff": dict(self.CLEAN, changed=["a.xml"])}, "isn't clean")):
            with self.subTest(want=want):
                self.handles.clear(), self.games.clear(), self.said.clear()
                self.stop_answers[FIRST] = answer
                job = self.job()
                with self.interrupt_in_run(1), self.assertRaises(KeyboardInterrupt):
                    self.play(job)
                self.assertTrue(any(want in s for s in self.said), self.said)
                self.assertEqual(bool(self.written(job.rs)["held"]), "held" in answer)

    def test_a_play_that_breaks_off_before_its_first_run_says_what_the_stop_found(self):
        """No result set has a place for it."""
        for answer, want in (({"steam_changed": ["x"], "paused": True, "held": True}, launcher.held_text(FIRST)),
                             ({"runId": FIRST, "exit": None, "diff": dict(self.CLEAN, changed=["a.xml"])}, "a.xml")):
            with self.subTest(want=want):
                self.handles.clear(), self.games.clear(), self.said.clear()
                self.stop_answers[FIRST] = answer
                with mock.patch.object(rounds._Player, "_begin", side_effect=KeyboardInterrupt), \
                        self.assertRaises(KeyboardInterrupt):
                    self.play(self.job())
                self.assertTrue(any(want in line for line in self.said), self.said)

    def test_ctrl_c_after_a_crash_waits_for_nothing(self):
        def tap(runner, *args):
            self.handles[0].proc.dead = True
            raise KeyboardInterrupt()
        job = self.job()
        with mock.patch.object(steps.Runner, "_tap", tap), self.assertRaises(KeyboardInterrupt), \
                mock.patch.object(rounds._Player, "_settle", side_effect=AssertionError("it waited")):
            self.play(job)
        self.assertEqual(self.saves(job.rs)["status"], "FAIL")
        self.assertTrue(any("still to come" in s for s in self.said), self.said)

    def locked(self, run_id, looks):
        """The lab reads locked by run_id this many times once a game was launched."""
        left = [looks]

        def lock_info(paths):
            if not self.launches or not left[0]:
                return None
            left[0] -= 1
            return {"runId": run_id, "alive": True}
        patcher = mock.patch.object(lab, "lock_info", lock_info)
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
        start = self.clock.monotonic()
        self.play(self.job(), self.job())
        self.assertEqual(len(self.launches), 1)
        self.assertIn("last save check", self.over)
        self.assertAlmostEqual(self.clock.monotonic() - start, rounds.SETTLE_WAIT_S, delta=5)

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

    def test_an_own_launch_that_was_held_or_taken_ends_the_play_at_once(self):
        """Its watcher keeps the lab until he decides, so there is no last save check to wait for (#247)."""
        self.P.lab_root.mkdir(parents=True, exist_ok=True)
        for kind in (launcher.HeldRun, launcher.InUse):
            with self.subTest(kind=kind.__name__):
                lock, launches, t0 = lab.Lock(self.P, FIRST), [], self.clock.monotonic()

                def launch(*a, **kw):
                    launches.append(kw)
                    if len(launches) == 1:
                        lock.acquire()
                    raise kind(launcher.held_text(FIRST))
                with mock.patch.object(scenario.launcher, "launch", launch):
                    [rs] = self.play(self.job(variants=None))
                lock.release()
                self.assertEqual((len(launches), self.over), (1, launcher.held_text(FIRST)))
                self.assertLess(self.clock.monotonic() - t0, 30)
                self.assertIn("the launch failed: " + launcher.held_text(FIRST), rs["variants"][0]["error"])

    def test_failed_launches_count_only_in_a_row(self):
        bad = {1, 3}

        def launch(paths, profile, **kw):
            if len(self.launches) + 1 in bad:
                self.launches.append({"profile": profile})
                raise launcher.LaunchError("Steam isn't running")
            return self.fake_launch(paths, profile, **kw)
        with mock.patch.object(scenario.launcher, "launch", launch):
            sets = self.play(*[self.job() for _ in range(5)], fresh=True)
        self.assertEqual([bool(rs["variants"][0]["error"]) for rs in sets], [True, False, True, False, False])

    def test_failed_launches_of_one_kind_leave_the_others(self):
        self.fail_launch = {"mod-on"}
        sets = self.play(self.job(), self.job(), self.job(), self.job(variants=("mod-off",)))
        self.assertIn("not tried", sets[2]["variants"][0]["error"])
        self.assertIsNone(sets[3]["variants"][0]["error"])

    def test_a_game_that_died_after_the_last_step_fails_its_run(self):
        """Nothing reads from the game after that, so only the stop can see it."""
        real = rounds.sight.finish

        def finish(runner, failed=False):
            real(runner, failed)
            self.handles[0].proc.dead = True
        with mock.patch.object(rounds.sight, "finish", finish):
            rs = self.play(self.job())[0]
        self.assertIn("the game ended during the run", rs["variants"][0]["error"])
        self.assertEqual(rs["verdicts"]["mod-on"], "FAIL")
        self.assertEqual(self.stops, [], "a dead game isn't asked to stop")

    def test_a_bug_in_the_bridge_still_stops_the_game(self):
        with mock.patch.object(steps.Runner, "_tap", side_effect=KeyError("oops")), self.assertRaises(KeyError):
            self.play(self.job())
        self.assertEqual(self.stops, [FIRST])


class RecordTests(RoundsTestCase):
    def test_each_run_holds_its_own_records(self):
        def act(n, game, args):
            if n == 1:
                game.push_log({"text": "the axe broke", "level": "error"})
            game.push_event("chat", {"run": n})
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
        self.assertEqual([[e["data"]["run"] for e in v["events"] if e["kind"] == "chat"] for v in (first, second)],
                         [[1], [2]])
        self.assertEqual([l["text"] for l in second["startup_logs"]], ["boot line"], "they share the boot")
        self.assertEqual([l["text"] for l in first["after"]["logs"]], ["the run broke"])
        self.assertNotIn("after", second)

    def boot(self, *logs, **events):
        """Every game writes these while it loads, after RunPilot's own start."""
        def setup(game, variant):
            for rec in logs:
                game.push_log(rec)
            for kind, data in events.items():
                game.push_event(kind.replace("__", "."), data)
        self.setup_game = setup

    def test_what_the_game_wrote_at_its_start_is_graded_in_every_run(self):
        self.boot({"text": "hook not applied", "level": "error"}, {"text": "patching", "startup": True},
                  harness__startup_unfinished={"steps": False})
        text = BASE + ("steps:\n  - tap: special\nchecks:\n  all:\n    - no_new_errors: {}\n"
                       "    - log: {none_of: [hook not applied]}\n    - event: {kind: harness.startup_unfinished, max: 0}\n"
                       "    - log: {text: patching, phase: startup}\n")

        def act(n, game, args):
            game.push_log({"text": "the axe flies"})
        before = self.setup_game
        self.each_run("act", act)
        tap = self.setup_game
        self.setup_game = lambda game, variant: (before(game, variant), tap(game, variant))
        sets = self.play(self.job(text), self.job(text), self.job(text))
        self.assertEqual(len(self.launches), 1)
        for rs in sets:
            self.assertEqual([r["status"] for r in rs["rows"]["mod-on"]], ["FAIL", "FAIL", "FAIL", "PASS"])
            for row, line in ((0, 0), (1, 0), (2, 1)):
                self.assertIn("while the game started", rs["rows"]["mod-on"][row]["evidence"][line])
            v = rs["variants"][0]
            self.assertEqual([(l["text"], l.get("boot")) for l in v["logs"]],
                             [("hook not applied", True), ("the axe flies", None)])
            self.assertEqual([e["kind"] for e in v["events"] if e.get("boot")], ["harness.startup_unfinished"])

    def test_bad_profile_files_fail_every_run_of_the_game(self):
        """The game says it once, while it loads."""
        self.boot(harness__guard_blocked={"what": "OutputBadFileResults", "files": ["a.xml"]})
        sets = self.play(self.job(), self.job())
        self.assertEqual(len(self.launches), 1)
        for rs in sets:
            row = next(r for r in rs["rows"]["mod-on"] if r["name"] == "saves unchanged")
            self.assertEqual(row["status"], "FAIL")
            self.assertIn("a.xml", " ".join(row["evidence"]))

    def test_the_start_of_the_game_is_not_the_start_of_a_later_run(self):
        self.boot(harness__ready={})
        text = BASE + "steps:\n  - tap: special\nchecks:\n  all:\n    - event: {kind: projectile.spawned, within_s: 0.2}\n"

        def start(n, game, args):
            time.sleep(0.3)
        boot = self.setup_game
        self.each_run("run.start", start)
        slow = self.setup_game
        self.setup_game = lambda game, variant: (boot(game, variant), slow(game, variant))
        sets = self.play(self.job(text), self.job(text))
        self.assertEqual([rs["verdicts"]["mod-on"] for rs in sets], ["PASS", "PASS"])

    def test_dropped_counts_follow_the_run_and_its_boot(self):
        def setup_boot_drop(game, variant):
            game.event_ring = 2
            game.log_ring = 2
            for i in range(4):
                game.push_event("boot.noise", {"i": i})
                game.push_log({"text": "boot %d" % i, "startup": True})
            game.event_ring = 8192
            game.log_ring = 8192
        self.setup_game = setup_boot_drop
        first, second = [rs["variants"][0] for rs in self.play(self.job(), self.job())]
        self.assertEqual(len(self.launches), 1)
        self.assertEqual((first["events_dropped"], second["events_dropped"]), (2, 2))
        self.assertEqual((first["logs_dropped"], second["logs_dropped"]), (2, 2))

        self.launches.clear()
        def act(n, game, args):
            if n == 1:
                game.event_ring = 2
                for i in range(5):
                    game.push_event("noise", {"i": i})
                game.event_ring = 8192
        self.each_run("act", act)
        first, second = [rs["variants"][0] for rs in self.play(self.job(), self.job())]
        self.assertEqual(len(self.launches), 1)
        self.assertGreater(first["events_dropped"], 0)
        self.assertEqual(second["events_dropped"], 0)

    def losing_end(self, then=lambda game: None):
        """run.end of the first run: the game logs three lines and keeps only the last one."""
        def end(n, game, args):
            if n == 1:
                game.log_ring = game.event_ring = 1
                for i in range(3):
                    game.push_log({"text": "late %d" % i})
                    game.push_event("late", {"i": i})
                game.log_ring = game.event_ring = 8192
                then(game)
        self.each_run("run.end", end)

    def test_what_is_lost_on_the_way_back_counts_for_the_run_it_belongs_to(self):
        """The game tells a loss with the next line it can store, so one from the end of a run shows only then."""
        self.losing_end()
        first, second = [rs["variants"][0] for rs in self.play(self.job(), self.job())]
        self.assertEqual(len(self.launches), 1)
        self.assertGreater(first["logs_dropped"], 0)
        self.assertGreater(first["events_dropped"], 0)
        self.assertEqual((second["logs_dropped"], second["events_dropped"]), (0, 0))

    def test_what_is_lost_when_the_game_ends_on_the_way_back_counts_too(self):
        self.losing_end(then=self.dies)
        first = self.play(self.job(), self.job())[0]["variants"][0]
        self.assertGreater(first["logs_dropped"], 0)
        self.assertGreater(first["events_dropped"], 0)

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
            self.assertEqual([(r["text"], r.get("boot")) for r in rs["variants"][0]["logs"]],
                             [("NullReferenceException: no such item", True)])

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
            game.push_event("chat", {})
            game.push_log({"text": "the last words", "level": "error"})
            self.dies(game)
        self.each_run("act", act)
        v = self.play(self.job())[0]["variants"][0]
        self.assertIn("the game ended", v["error"])
        self.assertEqual([r["text"] for r in v["startup_logs"]], ["Loading [Some Mod 1.0.0]"])
        self.assertEqual([r["text"] for r in v["logs"]], ["the last words"])
        self.assertEqual([e["kind"] for e in v["events"]], ["chat"])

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
        """The game ended before anyone had read its start, and its run folder has nothing either."""
        def watch(args):
            game = self.games[0]
            game._logs, game._events = [], []
            self.dies(game)
        self.setup_game = lambda game, variant: game.on_call.update({"events.watch": watch})
        rows = self.play(self.job(BASE + "watch: {states: [Some.State]}\nsteps:\n  - tap: special\n"))[0]["rows"]["mod-on"]
        self.assertEqual([(r["name"], r["status"]) for r in rows],
                         [("the variant ran", "FAIL"), ("the mods started without errors", "FAIL")])
        self.assertIn("no data", rows[1]["evidence"][0])

    def test_a_wait_does_not_see_the_run_before(self):
        def act(n, game, args):
            if n == 1:
                game.push_event("chat", {})
        self.each_run("act", act)
        text = BASE + "steps:\n  - wait_for: {event: chat, timeout_s: 0.3}\n"
        rs = self.play(self.job(), self.job(text))[1]
        self.assertIn("no chat event", rs["variants"][0]["error"] or "")

    def test_a_failed_run_keeps_the_lines_of_the_step_that_failed(self):
        """They say why it failed."""
        def act(n, game, args):
            game.push_log({"text": "NullReferenceException in the axe", "level": "error"})
            raise fake_game.GameError("internal", 500, "no body")
        self.each_run("act", act)
        v = self.play(self.job())[0]["variants"][0]
        self.assertIn("no body", v["error"])
        self.assertIn("NullReferenceException in the axe", [l["text"] for l in v["logs"]])

    def test_the_watchers_records_go_to_the_run_they_fell_in(self):
        log = lambda: self.handles[0].run_dir / "watch.jsonl"

        def act(n, game, args):
            watcher = types.SimpleNamespace(clock=time, log_path=log())
            rounds.watch.Watcher.log(watcher, "harness.focus_stolen", {"n": n - 1})
        self.each_run("act", act)

        def stop(paths, handle, yes=False, say=None):
            lines = [json.loads(line) for line in log().read_text(encoding="utf-8").splitlines()]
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
            ("demo/mod-on", "harness.mark"), ("demo/mod-on", "run.end"),
            ("demo/mod-on", "events.watch"), ("demo/mod-on", "run.start"), ("demo/mod-on/main/1", "act"),
            ("demo/mod-on", "harness.mark")])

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
        deep = text.replace("  jump:\n    - mark: jumped\n", "  jump:\n    needs: [walk]\n    steps:\n      - mark: jumped\n"
                            "  rest:\n    - mark: rested\n")
        self.assertEqual(self.job(deep, phases=["jump"]).phases, ["setup", "fight", "walk", "jump"],
                         "and what those need in turn")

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

    def test_a_partial_run_that_checked_nothing_exits_1(self):
        text = PHASES.replace("    - log: {text: the axe is here}\n", "")          # what is left looks after `thrown`
        code, said = self.run_cli("scenario", "run", str(self.write(text)), "--variant", "mod-on", "--phase", "grab")
        self.assertIn("nothing was checked for mod-on", said)
        self.assertEqual(code, 1, said)

    def test_sets_that_are_not_comparable_are_counted_as_failed(self):
        def setup(game, variant):
            real = game.on_call["run.start"]
            game.on_call["run.start"] = lambda args: dict(real(args), survivor=variant)
        self.setup_game = setup
        code, said = self.run_cli("scenario", "run", str(self.write(SHORT)), "--times", "2")
        self.assertIn("comparable: no", said)
        self.assertIn("2 result sets: 2 FAIL", said)
        self.assertEqual(code, 1)

    def test_nothing_is_called_unplayed_when_all_was_played(self):
        self.stop_answers[FIRST] = {"runId": FIRST, "exit": None, "diff": None}
        code, said = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on")
        self.assertEqual(code, 1)
        self.assertIn("isn't clean", said)
        self.assertNotIn("the rest", said)

    def test_what_was_not_collected_is_said_with_the_saves(self):
        self.stop_answers[FIRST] = {"runId": FIRST, "exit": {"reason": "quit-requested"}, "diff": dict(self.CLEAN),
                                    "notCollected": [{"what": "LogOutput.log", "error": "Permission denied"}]}
        code, said = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on")
        self.assertIn("mod-on: Not collected: LogOutput.log (Permission denied)", said)

    def test_a_game_that_could_not_be_stopped_is_said(self):
        self.stop_answers[FIRST] = {"runId": FIRST, "running": True}
        code, said = self.run_cli("scenario", "run", str(self.write(SHORT)), "--variant", "mod-on")
        self.assertEqual(code, 1)
        self.assertIn("mod-on saves: %s" % launcher.STILL_RUNNING, said)
        self.assertNotIn("isn't clean", said)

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

    def test_times_stops_on_refused_step(self):
        self.each_run("items.give", lambda n, game, args: (_ for _ in ()).throw(
            fake_game.GameError("invalid_request", 400, "item: 'Syringe' is unknown")))
        code, text = self.run_cli("scenario", "run", str(self.write(RefusedStepTests.GIVE)),
                                  "--variant", "mod-on", "--times", "3")
        self.assertEqual(code, 1, text)
        self.assertEqual(len(self.launches), 1)
        self.assertIn("3 result sets: 3 FAIL", text)
        self.assertIn("not tried", text)

    def test_times_has_to_be_a_count(self):
        for bad in ("0", "-1", "many"):
            with mock.patch("sys.stderr", io.StringIO()):
                code, _ = self.run_cli("scenario", "run", str(self.write(SHORT)), "--times", bad)
            self.assertEqual(code, 2, bad)
        self.assertEqual(self.launches, [])


if __name__ == "__main__":
    unittest.main()
