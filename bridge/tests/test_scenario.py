"""The scenario runner (plan Task 24): loading and checking a scenario file, mapping steps to plugin calls,
markers, re-runs of an inconclusive variant, and what a failed launch, a dead game and a held run do to a set."""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runpilot import baseline, client, consolenames, jsonio, launcher, procs, profiles, ready, rounds, scenario, steps
from tests import fake_game, fake_host, fixtures

TOKEN = "t" * 43

BASE = """
name: demo
issue: Owner/Repo#3
profile: {name: demo, kind: minimal, source: Default, packages: [Some-Mod]}
variants:
  mod-off: {toggle: {plugins/Some-Mod: off}}
  mod-on:  {toggle: {plugins/Some-Mod: on}}
run: {survivor: CommandoBody, seed: 4242, stage: golemplains, pod: false, level: L1, god: master}
watch: {projectiles: [Flower], states: [EntityStates.X.Y.Z]}
"""

ONE_PHASE = BASE + """
steps:
  - teleport: {pos: [1, 2, 3], yaw: 0}
  - spawn: {as: group-a, master: LemurianMaster, count: 2, distance: 9}
  - look: {at: group-a.center}
  - tap: special
  - wait: {ticks: 15}
  - mark: respawn-a
  - respawn: {}
  - sample: {targets: group-a, fields: [hp], every_s: 0.25, for_s: 1}
  - capture: {name: start-path}
checks:
  all:
    - saves_unchanged: {}
  mod-on:
    - log: {text: hello}
"""


class FakeProc:
    def __init__(self):
        self.dead, self.mb = False, 2100

    def private_mb(self):
        return self.mb

    def wait(self, ms):
        return self.dead


class FakeKeeper:
    def __init__(self, lease_id):
        self.lease_id, self.owner, self.stopped = lease_id, "rp", None

    def stop(self, release=True):
        self.stopped = release


class FakeHandle:
    def __init__(self, run_id, run_dir, api, lease_id):
        self.run_id, self.run_dir, self.pid = run_id, run_dir, 4242
        self.proc, self.client, self.keeper, self.expect = FakeProc(), api, FakeKeeper(lease_id), None
        self.closed = False

    def close(self, release=True):
        self.closed = True


class ScenarioTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rp-scenario-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.P = fixtures.make_world(self.tmp)
        self.games, self.handles, self.launches, self.toggles, self.stops = [], [], [], [], []
        self.fail_launch = set()            # variants whose launch raises
        self.stop_answers = {}              # run id -> what stop returns
        self.late_state_s = 0               # state.entered comes this long after the tap answers
        self.setup_game = lambda game, variant: None
        self.projectile_at = [0.0, 0.0, 0.0]
        self.steam_changed = []             # what the Steam check between two runs of a game finds
        self.after_settle = self.CLEAN      # what the watcher's check finds some minutes after a crash (None: it never ran)
        self.died_of = "gone"               # the exit of a game that ended by itself
        patcher = mock.patch.object(baseline, "steam_check", lambda paths, run_dir: list(self.steam_changed))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(procs, "free_mb", lambda: 9000)      # whatever this PC has to spare right now
        patcher.start()
        self.addCleanup(patcher.stop)
        for target, fn in ((scenario.launcher, "launch"), (scenario.launcher, "stop"), (scenario.launcher, "collect")):
            patcher = mock.patch.object(target, fn, getattr(self, "fake_" + fn))
            patcher.start()
            self.addCleanup(patcher.stop)
        for fn in ("create", "verify", "toggle", "list"):
            patcher = mock.patch.object(scenario.profiles, fn, getattr(self, "fake_" + fn))
            patcher.start()
            self.addCleanup(patcher.stop)
        for fn in ("make", "tested"):                                    # test_ready has the real ones
            patcher = mock.patch.object(ready, fn, getattr(self, "fake_" + fn))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.existing = []
        self.toggle_state = {}
        patcher = mock.patch.object(steps, "SETTLE_STEADY_S", 0.05)      # the fake's frames are steady at once
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = fake_host.fake_time(self, rounds, scenario, steps)          # and the fake game's (fake_launch)

    def tearDown(self):
        self.assertEqual(self.clock.errors, [], "something that came due raised")

    # --- fakes ---

    def fake_list(self, paths):
        return [{"name": n, "toggles": dict(self.toggle_state)} for n in self.existing]

    def fake_create(self, paths, name, kind, source, packages, sideloads=(), replace=False, build_dir=None):
        self.existing.append(name)
        self.created = {"name": name, "kind": kind, "source": source, "packages": list(packages), "sideloads": list(sideloads)}
        return {}

    def fake_make(self, paths, sc, say=None, prepare=True):
        p = sc.profile
        if p["name"] not in self.existing:
            self.fake_create(paths, p["name"], p["kind"], p["source"], p["packages"], p["sideload"])
        return []

    def fake_tested(self, paths, sc, toggles):
        return {}

    def fake_verify(self, paths, name, build_dir=None):
        return True, []

    def fake_toggle(self, paths, name, rel, on):
        state = "on" if on else "off"
        key = next((k for k in self.toggle_state if k.casefold() == rel.casefold()), rel)
        if self.toggle_state.get(key, "on") == state:           # as the real one: nothing to rename
            raise profiles.ProfileError("no DLL to turn %s under %s" % (state, rel))
        self.toggle_state[key] = state
        self.toggles.append((name, rel, on))
        return {"rel": rel, "state": "on" if on else "off", "files": []}

    def fake_launch(self, paths, profile, label="", reason="", scenario=None, **kw):
        variant = reason.rsplit(" ", 1)[-1]
        self.launches.append({"profile": profile, "reason": reason, "scenario": scenario, "variant": variant})
        if variant in self.fail_launch:
            raise launcher.LaunchError("Steam isn't running")
        game = fake_game.FakeGame(TOKEN, clock=self.clock)
        self.addCleanup(game.stop)

        def mark(args):
            game.push_event("harness.mark", {"name": args["name"]})
            return {"seq": game._event_seq, "frame": 7, "t": 12.5}

        def spawn(args):
            return [{"name": "LemurianBody", "netId": i + 1, "position": [10.0 + i, 0.0, 0.0]} for i in range(args.get("count", 1))]

        def tap(args):
            game.push_event("projectile.spawned", {"prefab": "Flower", "position": self.projectile_at})
            entered = lambda: game.push_event("state.entered", {"state": "EntityStates.X.Y.Z"})
            if self.late_state_s:
                self.clock.after(self.late_state_s, entered)
            else:
                entered()
            return {"steps": []}

        game.on_call.update({
            "run.start": lambda a: {"seed": a.get("seed"), "runSeedRead": a.get("seed"), "unlocks": self.UNLOCKS,
                                    "applied": [], "ready": True, "notReady": None},
            "run.end": lambda a: {"left": "run", "stage": "title", "seconds": 2.5, "settingsRestored": [],
                                  "settingsStuck": [], "unlocks": self.UNLOCKS},
            "events.watch": lambda a: {}, "player.teleport": lambda a: {}, "spawn": spawn,
            "look.at": lambda a: {"errorDeg": 0.1}, "act": tap, "harness.mark": mark, "player.respawn": lambda a: {},
            "state.sample": lambda a: {"series": {}, "points": 0},
            "capture.save": lambda a: dict(fake_game.CAPTURE_SAVED),
            "skills.ready": lambda a: {"ready": True}, "items.give": lambda a: {}, "player.god": lambda a: {},
            "console.run": lambda a: {"lines": []}, "game.status": lambda a: {},
            "state.wait": lambda a: {"who": a.get("who", "player"), "met": True, "waitedS": 0}})
        self.setup_game(game, variant)
        if not game._logs:                   # a game that loaded has always logged something
            game.push_log({"text": "Loading [Some Mod 1.0.0]", "source": "BepInEx", "startup": True})
        api = client.Client(game.port, TOKEN)
        run_id = "20261209-10150%d-%s" % (len(self.handles), profile)
        run_dir = self.P.lab_root / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        handle = FakeHandle(run_id, run_dir, api, api.lease("acquire", "rp")["lease"]["id"])
        self.games.append(game)
        self.handles.append(handle)
        return handle

    CLEAN = {"changed": [], "added": [], "removed": [], "steam": [], "guard": [],
             "registry": {"added": [], "changed": [], "removed": [], "deviceId": "unchanged"}}

    UNLOCKS = 485                           # what the test profile holds, at run.start and at run.end

    def fake_stop(self, paths, handle, yes=False, say=None):
        self.stops.append(handle.run_id)
        answer = self.stop_answers.get(handle.run_id) or {}
        if answer.get("held"):                  # as the real one: this file is what holds it
            jsonio.write_atomic(handle.run_dir / "held.json", {"steamChanged": answer.get("steam_changed")})
        return answer or {
            "runId": handle.run_id, "exit": {"reason": "quit-requested", "code": 0}, "diff": dict(self.CLEAN),
            "registry": None, "steam": None, "focus": []}

    def fake_collect(self, paths, run_id, terminated=False, failure=None):
        self.collected = run_id
        stop = {"runId": run_id, "diff": dict(self.CLEAN)}
        if self.after_settle is not None:
            stop["diffAfterSettle"] = dict(self.after_settle)
        jsonio.write_atomic(self.P.lab_root / "runs" / run_id / "stop.json", stop)
        return {"runId": run_id, "exit": self.died_of, "diff": dict(self.CLEAN), "registry": None, "steam": None, "focus": []}

    # --- helpers ---

    def write(self, text, name="demo.yaml"):
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def load(self, text):
        return scenario.Scenario.load(self.write(text))

    def commands(self, game):
        return [c["body"]["command"] for c in game.calls if c["path"] == "/v1/call"]

    def bodies(self, game, command):
        return [c["body"]["args"] for c in game.calls if c["path"] == "/v1/call" and c["body"]["command"] == command]


class LoadTests(ScenarioTestCase):
    def test_load_reads_the_parts(self):
        sc = self.load(ONE_PHASE)
        self.assertEqual((sc.name, sc.issue, sc.regression), ("demo", "Owner/Repo#3", []))
        self.assertEqual(list(sc.phases), ["main"])
        self.assertEqual(len(sc.phases["main"]), 9)
        self.assertEqual(sc.check_count, 2)
        self.assertEqual(sc.run["seed"], 4242)

    def test_start_says_which_shortcuts_to_go_without(self):
        self.assertIsNone(self.load(ONE_PHASE).start)
        self.assertEqual(self.load(ONE_PHASE + "start: game\n").start, "game")
        self.assertEqual(self.load(ONE_PHASE + "start: {without: [assets, splash]}\n").start, {"without": ["splash", "assets"]})

    def test_load_rejects_unknown_step(self):
        with self.assertRaises(scenario.ScenarioError) as cm:
            self.load(BASE + "steps:\n  - dance: {}\n")
        text = str(cm.exception)
        self.assertIn("dance", text)
        for kind in steps.STEP_KINDS:
            self.assertIn(kind, text)

    def test_load_rejects_unknown_check(self):
        with self.assertRaises(scenario.ScenarioError) as cm:
            self.load(BASE + "steps:\n  - tap: jump\nchecks:\n  all:\n    - time: {max_s: 3}\n")
        text = str(cm.exception)
        self.assertIn("time", text)
        for kind in scenario.CHECK_KINDS:
            self.assertIn(kind, text)

    def test_load_rejects_bad_names(self):
        for step in ("mark: groupA", 'mark: "../x"', "spawn: {as: groupA, master: LemurianMaster}",
                     'capture: {name: "../x"}', "sample: {targets: [player], fields: [hp], every_s: 1, for_s: 1, as: Bad Name}"):
            with self.assertRaises(scenario.ScenarioError, msg=step) as cm:
                self.load(BASE + "steps:\n  - tap: jump\n  - %s\n" % step)
            self.assertIn("step 2", str(cm.exception), step)
            self.assertIn(step.split(":")[0], str(cm.exception), step)
        with self.assertRaises(scenario.ScenarioError):
            self.load(BASE.replace("name: demo", "name: Demo Scenario", 1) + "steps:\n  - tap: jump\n")
        with self.assertRaises(scenario.ScenarioError):
            self.load(BASE.replace("mod-off:", "Mod_Off:") + "steps:\n  - tap: jump\n")

    def test_load_rejects_a_variant_name_too_long_for_a_run_label(self):
        # A variant's name becomes its run's label, and a label is at most 24 characters.
        steps = "steps:\n  - tap: jump\n"
        ok = "a" * 24
        sc = self.load(BASE.replace("mod-off:", ok + ":") + steps)
        self.assertIn(ok, sc.variants)
        self.assertIsNotNone(scenario.lab.LABEL_RE.fullmatch(ok))
        with self.assertRaises(scenario.ScenarioError) as cm:
            self.load(BASE.replace("mod-off:", "a" * 25 + ":") + steps)
        self.assertIn("1 to 24", str(cm.exception))

    def test_one_text_in_a_check_is_a_list_of_one(self):
        """Read as a list, a text is its letters, and "any of these letters" holds for every line there is."""
        for kind, key in (("mod_applied", "except"), ("no_new_errors", "except"), ("startup_threw", "expected"),
                          ("log", "contains_any"), ("log", "none_of")):
            def read(value):
                return self.load(BASE + "steps:\n  - tap: jump\nchecks:\n  all:\n    - saves_unchanged: {}\n"
                                 "    - %s: {%s: %s}\n" % (kind, key, value)).checks["all"][1]["args"][key]
            with self.subTest(kind=kind, key=key):
                self.assertEqual(read("the old axe"), ["the old axe"])
                self.assertEqual(read("[the old axe, the new one]"), ["the old axe", "the new one"])
                for bad in ("''", "3", "true", "{a: b}", "[3]", "['']"):
                    with self.assertRaises(scenario.ScenarioError, msg=bad) as cm:
                        read(bad)
                    self.assertIn("checks.all 2", str(cm.exception))
                    self.assertIn(key, str(cm.exception))

    def test_a_check_can_go_without_arguments(self):
        rows = self.load(BASE + "steps:\n  - tap: jump\nchecks:\n  all:\n    - saves_unchanged:\n    - mod_applied:\n").checks
        self.assertEqual([(c["kind"], c["args"]) for c in rows["all"]], [("saves_unchanged", {}), ("mod_applied", {})])

    def test_load_rejects_a_check_group_for_no_variant(self):
        with self.assertRaises(scenario.ScenarioError) as cm:
            self.load(BASE + "steps:\n  - tap: jump\nchecks:\n  mod-sideways:\n    - saves_unchanged: {}\n")
        self.assertIn("mod-sideways", str(cm.exception))

    def wait_for_error(self, arg):
        """What loading a scenario with this wait_for says, or None when it loads."""
        try:
            self.load(BASE + "steps:\n  - spawn: {as: group-a, master: GolemMaster}\n  - wait_for: %s\n" % arg)
        except scenario.ScenarioError as e:
            return str(e)
        return None

    def test_a_wait_for_names_one_thing_to_wait_for(self):
        for good in ("{event: state.entered, state: Z, timeout_s: 2}", "{skill_ready: special, timeout_s: 2}",
                     "{log: 'the line', source: Some Mod, level: error, timeout_s: 2}", "{ready: true}",
                     "{who: group-a, count: 0, timeout_s: 8}", "{who: group-a, near: {to: player, m: 12}, optional: true}",
                     "{still: true, grounded: true, for_s: 0.5, any: false}"):
            self.assertIsNone(self.wait_for_error(good), good)
        for bad, why in (("{timeout_s: 2}", "a condition"), ("{who: player}", "a condition"),
                         ("{event: a, skill_ready: special, timeout_s: 2}", "only one of"),
                         ("{event: a}", "timeout_s"), ("{log: x}", "timeout_s"), ("{log: 3, timeout_s: 2}", "log"),
                         ("{log: x, sorce: Some Mod, timeout_s: 2}", "sorce"), ("{redy: true}", "redy"),
                         ("{ready: true, timeout_s: 0}", "timeout_s"),
                         ("{skill_ready: special, still: true, timeout_s: 2}", "still")):
            self.assertIn(why, self.wait_for_error(bad) or "(it loaded)", bad)

    def test_the_conditions_are_the_games(self):
        """The game checks a condition's values; the bridge only has to know the names, so a typo is found at load."""
        source = (Path(__file__).resolve().parents[2] / "plugin" / "RunPilot.Core" / "UntilSpec.cs").read_text(
            encoding="utf-8")

        def names(pattern):
            found = re.search(pattern, source)
            self.assertIsNotNone(found, "UntilSpec.cs has no %s" % pattern)
            return re.findall(r'"(\w+)"', found.group(1))
        self.assertEqual(names(r"Flags = \{(.*?)\};") + names(r"Flags\.Concat\(new\[\] \{(.*?)\}\)"),
                         list(steps.UNTIL_CONDITIONS))
        self.assertEqual(names(r"Others = \{(.*?)\};"), list(steps.UNTIL_OTHERS))
        self.assertEqual(re.search(r"DefaultTimeoutS = (\d+);", source).group(1), str(steps.UNTIL_TIMEOUT_S))

    def test_an_autopilot_option_it_does_not_know_is_found_at_load(self):
        # goals and seed were dropped without a word, so a scenario could think it had asked for something.
        for bad, why in (("{goals: [Loot], timeout_s: 9}", "goals"), ("{seed: 7, timeout_s: 9}", "seed"),
                         ("{loot: some, timeout_s: 9}", "full, near, none"), ("{until: {stage: 2}}", "timeout_s"),
                         ("{until: {evnt: boss.defeated}, timeout_s: 9}", "evnt"), ("{until: 3, timeout_s: 9}", "until"),
                         ("{speed: 0.5, timeout_s: 9}", "1 to 3"), ("{speed: 4, timeout_s: 9}", "1 to 3"),
                         ("{speed: fast, timeout_s: 9}", "1 to 3"),
                         ("{until: {stage: 2, match: {state: finished}}, timeout_s: 9}", "match"),
                         ("{until: {event: teleporter.state, match: finished}, timeout_s: 9}", "match")):
            with self.assertRaises(scenario.ScenarioError, msg=bad) as cm:
                self.load(BASE + "steps:\n  - autopilot: %s\n" % bad)
            self.assertIn(why, str(cm.exception), bad)
        for good in ("loot: full", "loot: near", "loot: none", "speed: 1", "speed: 2.5", "speed: 3"):
            self.load(BASE + "steps:\n  - autopilot: {%s, timeout_s: 9}\n" % good)
        self.load(BASE + "steps:\n  - autopilot: {until: {event: teleporter.state, match: {state: finished}}, timeout_s: 9}\n")

    def test_the_autopilots_options_are_the_games(self):
        source = (Path(__file__).resolve().parents[2] / "plugin" / "RunPilot.Core" / "AutopilotRun.cs").read_text(
            encoding="utf-8")
        found = re.search(r"LootModes = \{(.*?)\};", source)
        self.assertIsNotNone(found, "AutopilotRun.cs has no LootModes")
        self.assertEqual(re.findall(r'"(\w+)"', found.group(1)), list(steps.AUTOPILOT_LOOT))
        speed = re.search(r'Num\("speed", min: (\d+), max: RoundSpeed\.Max\)', source)
        self.assertIsNotNone(speed, "AutopilotRun.cs doesn't read a speed")
        self.assertEqual((int(speed.group(1)), re.search(r"double Max = (\d+);", source).group(1)),
                         (steps.AUTOPILOT_SPEED[0], str(steps.AUTOPILOT_SPEED[1])))
        commands = (Path(__file__).resolve().parents[2] / "plugin" / "RunPilot" / "Cmd" / "AutopilotCommands.cs")
        taken = re.search(r'"autopilot\.start".*?Args = new\[\] \{(.*?)\},\s*\}', commands.read_text(encoding="utf-8"), re.S)
        self.assertIsNotNone(taken, "AutopilotCommands.cs has no args for autopilot.start")
        self.assertEqual(re.findall(r'A\("(\w+)"', taken.group(1)) + ["timeout_s"], list(steps.AUTOPILOT_KEYS))
        until = re.search(r"static UntilClock ParseUntil.*?\n        }", source, re.S)
        self.assertIsNotNone(until, "AutopilotRun.cs has no ParseUntil")
        self.assertEqual(set(re.findall(r'u\.\w+\("(\w+)"', until.group(0))), set(steps.AUTOPILOT_UNTIL))

    def test_the_autopilot_scenarios(self):
        folder = Path(__file__).resolve().parents[2] / "scenarios"
        on_file = {p.stem: scenario.Scenario.load(p) for p in sorted(folder.glob("autopilot-*.yaml"))}
        self.assertEqual({name: sc.name for name, sc in on_file.items()}, {name: name for name in on_file})

        def played(name):
            (steps_of,) = on_file[name].phases.values()
            return steps_of
        args = lambda name, kind: [s["arg"] for s in played(name) if s["kind"] == kind]
        calls = lambda name: [a["command"] for a in args(name, "call")]
        both = on_file["autopilot-stage2"]
        self.assertEqual([on_file[n].run for n in ("autopilot-stage2-direct", "autopilot-quick")], [both.run, both.run])
        # The new stage starts with what the player has then, so all of it comes before stage.set.
        order = [s["arg"]["command"] if s["kind"] == "call" else s["kind"] for s in played("autopilot-stage2-direct")]
        at = order.index("stage.set")
        self.assertEqual(order[at:at + 3], ["stage.set", "mark", "autopilot"])
        self.assertLessEqual({"level.set", "give", "money.set", "stopwatch.set"}, set(order[:at]))
        self.assertEqual([a["until"] for n in ("autopilot-stage2-direct", "autopilot-quick") for a in args(n, "autopilot")],
                         [{"stage": 3}, {"stage": 3}])
        self.assertEqual(args("autopilot-quick", "call"), [{"command": "director.set", "args": {"charge": "after_boss"}}])
        self.assertEqual([(a["loot"], a["speed"]) for a in args("autopilot-quick", "autopilot")], [("near", 2)])
        # The full round is the one the issue watch counts, so it takes no shortcut.
        self.assertEqual((calls("autopilot-stage2"), [set(a) for a in args("autopilot-stage2", "autopilot")]),
                         ([], [{"until", "timeout_s"}]))

    def test_a_scenario_keeps_its_file_to_the_byte(self):
        """Its sha256 has to be the file's own, whatever the file ends its lines with."""
        raw = ONE_PHASE.replace("\n", "\r\n").replace("name: demo\r\n", "name: demo   # Artificer\u2019s\r\n", 1).encode("utf-8")
        path = self.tmp / "crlf.yaml"
        path.write_bytes(raw)
        sc = scenario.Scenario.load(path)
        self.assertEqual((sc.name, sc.text.encode("utf-8")), ("demo", raw))
        path.write_bytes(b"name: \xff\xfe")
        with self.assertRaisesRegex(scenario.ScenarioError, "isn't UTF-8 text"):
            scenario.Scenario.load(path)

    def test_a_scenario_can_expect_a_broken_start(self):
        play = "steps:\n  - tap: jump\n"
        one = BASE.replace("  mod-on:  {toggle: {plugins/Some-Mod: on}}\n", "")

        def expects(value, base=BASE):
            return self.load(base + "expect_startup_errors: %s\n" % value + play).expect_startup_errors
        self.assertEqual(self.load(BASE + play).expect_startup_errors, {})
        for text, want in (("{mod-off: com.Some.Mod}", {"mod-off": ["com.Some.Mod"]}),
                           ("{all: [com.Some.Mod, Other]}", {"all": ["com.Some.Mod", "Other"]})):
            self.assertEqual(expects(text), want)
        for text, want in (("com.Some.Mod", ["com.Some.Mod"]), ("[com.Some.Mod, Other]", ["com.Some.Mod", "Other"])):
            self.assertEqual(expects(text, one), {"all": want}, "there is one variant, so nothing to tell apart")
        for bad in ("true", "3", "''", "[3]", "{mod-off: 3}", "{mod-off: ''}", "{mod-sideways: x}"):
            for base in (BASE, one):
                with self.subTest(bad=bad), self.assertRaises(scenario.ScenarioError) as cm:
                    expects(bad, base)
                self.assertIn("expect_startup_errors", str(cm.exception))

    def test_with_several_variants_it_says_which_one_breaks(self):
        """The error is what the variant without the patch has to show, and what the patch has to stop in the other."""
        for text in ("com.Some.Mod", "[com.Some.Mod]"):
            with self.assertRaises(scenario.ScenarioError) as cm:
                self.load(BASE + "expect_startup_errors: %s\nsteps:\n  - tap: jump\n" % text)
            self.assertIn("{mod-off: <plugin>}", str(cm.exception))

    def test_phases_keep_file_order_and_exclude_top_level_steps(self):
        sc = self.load(BASE + "phases:\n  zeta:\n    - tap: jump\n  alpha:\n    - tap: primary\n")
        self.assertEqual(list(sc.phases), ["zeta", "alpha"])
        with self.assertRaises(scenario.ScenarioError):
            self.load(BASE + "steps:\n  - tap: jump\nphases:\n  a:\n    - tap: jump\n")

    def test_sideload_from_expands_userprofile(self):
        text = BASE.replace("packages: [Some-Mod]}", "packages: [Some-Mod], sideload: [{from: '%USERPROFILE%/Projects/x/a.dll', "
                            "to: patchers/X, md5: 4574d223c03d97f1751321bdc1763d5e}]}")
        with mock.patch.dict("os.environ", {"USERPROFILE": str(self.tmp / "home")}):
            sc = self.load(text + "steps:\n  - tap: jump\n")
        self.assertEqual(Path(sc.profile["sideload"][0]["from"]), self.tmp / "home" / "Projects" / "x" / "a.dll")

    def test_the_side_loaded_mods_a_variant_has_on(self):
        def mods(toggle="plugins/Some-Mod: off", variant="mod-off", to="plugins/Me-Axe", log=""):
            loads = "[{from: x/Axe.DLL, to: '%s'%s}, {from: x/axe.png, to: plugins/Me-Axe}]" % (to, log)
            text = BASE.replace("packages: [Some-Mod]}", "packages: [Some-Mod], sideload: %s}" % loads)
            sc = self.load(text.replace("plugins/Some-Mod: off", toggle) + "steps:\n  - tap: jump\n")
            return [Path(load["from"]).name for load in sc.mods(variant)]
        for toggle in ("plugins/Me-Axe: off", "plugins/me-axe/: off", "'plugins\\Me-Axe': off",
                       "plugins/Me-Axe/axe.dll: off"):
            self.assertEqual(mods(toggle), [], toggle)
            self.assertEqual(mods(toggle, "mod-on"), ["Axe.DLL"], "a variant that doesn't name it has it on")
            self.assertEqual(mods(toggle, None), ["Axe.DLL"], "whatever the variant")
        for toggle in ("plugins/Me-Axe: on", "plugins/Me-Ax: off", "plugins/Me-Axe/other.dll: off", "patchers/Me-Axe: off"):
            self.assertEqual(mods(toggle), ["Axe.DLL"], toggle)
        self.assertEqual(mods("plugins/Me-Axe: off", to="plugins\\Me-Axe"), [])
        self.assertEqual((mods(log=", log: Axes"), mods(log=", log: false")), (["Axe.DLL"], []), "false: it writes no log")
        for bad in ("''", "3", "[Axes]", "true"):
            with self.assertRaisesRegex(scenario.ScenarioError, "profile.sideload 1.*log"):
                mods(log=", log: " + bad)

    def test_variants_expand_toggles(self):
        sc = self.load(ONE_PHASE)
        self.assertEqual(sc.variants, {"mod-off": {"toggle": {"plugins/Some-Mod": False}},
                                       "mod-on": {"toggle": {"plugins/Some-Mod": True}}})
        rs = scenario.run(self.P, sc)
        self.assertEqual(self.toggles, [("demo", "plugins/Some-Mod", False), ("demo", "plugins/Some-Mod", True)])
        self.assertEqual([v["variant"] for v in rs["variants"]], ["mod-off", "mod-on"])
        self.assertEqual(self.created["packages"], ["Some-Mod"])
        self.assertEqual([l["reason"] for l in self.launches], ["scenario demo variant mod-off", "scenario demo variant mod-on"])

    def test_a_toggle_already_in_its_state_is_left_alone(self):
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])      # a fresh profile has it on
        self.assertIsNone(rs["variants"][0]["error"])
        self.assertEqual(self.toggles, [])
        self.assertEqual(rs["variants"][0]["toggles"], {"plugins/Some-Mod": True})
        self.toggle_state["PLUGINS/some-mod"] = "off"                           # the marker keeps the folder's spelling
        scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])
        self.assertEqual(self.toggles, [("demo", "plugins/Some-Mod", True)])

    def test_a_toggle_no_variant_of_this_run_names_goes_back_on(self):
        text = ONE_PHASE.replace("  mod-on:  {toggle: {plugins/Some-Mod: on}}\n", "  mod-on:  {toggle: {}}\n")
        scenario.run(self.P, self.load(text))
        self.assertEqual(self.toggles, [("demo", "plugins/Some-Mod", False), ("demo", "plugins/Some-Mod", True)])

    def test_toggled_plugins_are_read_from_the_toggled_dlls(self):
        folder = self.P.lab_root / "profiles" / "demo" / "BepInEx" / "plugins" / "Some-Mod"
        folder.mkdir(parents=True)
        (folder / "A.dll").write_bytes(b"MZ")
        (folder / "B.dll.old").write_bytes(b"MZ")
        (folder / "notes.txt").write_bytes(b"x")
        seen = []
        def scan(path):
            seen.append(Path(path).name)
            return profiles.DllScan({"com.%s" % Path(path).name[0]: []}, False)
        with mock.patch.object(scenario.profiles, "scan_dll", scan):
            rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])
        self.assertEqual(sorted(seen), ["A.dll", "B.dll.old"])
        self.assertEqual(rs["variants"][0]["toggled_plugins"], ["com.A", "com.B"])

    def test_a_scenario_without_variants_runs_once(self):
        sc = self.load(ONE_PHASE.replace("variants:\n  mod-off: {toggle: {plugins/Some-Mod: off}}\n  mod-on:  {toggle: {plugins/Some-Mod: on}}\n", "")
                       .replace("  mod-on:\n    - log: {text: hello}\n", ""))
        rs = scenario.run(self.P, sc)
        self.assertEqual([v["variant"] for v in rs["variants"]], ["default"])
        self.assertEqual(self.toggles, [])


SHOTS = BASE + """
steps:
  - capture: {name: before}
  - capture: {name: after}
checks:
  all:
    - screen: %s
"""


class ScreenArgsTests(ScenarioTestCase):
    """What a screen check may ask for is settled when the file loads, before any game starts."""

    def args(self, text):
        return self.load(SHOTS % text).checks["all"][0]["args"]

    def refused(self, text, shots=SHOTS):
        with self.assertRaises(scenario.ScenarioError, msg=text) as cm:
            self.load(shots % text)
        self.assertIn("checks.all 1: ", str(cm.exception))
        return str(cm.exception)

    def test_what_it_takes(self):
        self.assertEqual(self.args("{frame: after}"), {"frame": "after"})
        self.assertEqual(self.args("{frame: somebody-elses}"), {"frame": "somebody-elses"}, "a look row is as before")
        wanted = {"frame": "after", "differs_from": "before", "region": [0.25, 0, 0.5, 1], "min_changed": 0.1}
        self.assertEqual(self.args("{frame: after, differs_from: before, region: [0.25, 0, 0.5, 1], min_changed: 0.1}"),
                         wanted)
        self.assertEqual(self.args("{frame: after, matches: view.jpg, region: [0.7, 0.9, 0.3, 0.1], max_changed: 0}"),
                         {"frame": "after", "matches": str((self.tmp / "view.jpg").resolve()),
                          "region": [0.7, 0.9, 0.3, 0.1], "max_changed": 0})

    def test_what_it_refuses(self):
        for text, why in (
                ("{}", "frame"), ("{frame: 3}", "frame"),
                ("{frame: after, difers_from: before}", "doesn't know difers_from"),      # it would only be looked at
                ("{frame: after, differs_from: before, matches: view.jpg}", "only one of"),
                ("{frame: after, differs_from: later}", "no step captures a frame named later"),
                ("{frame: later, differs_from: before}", "no step captures a frame named later"),
                ("{frame: later, matches: view.jpg}", "no step captures a frame named later"),
                ("{frame: after, differs_from: after}", "itself"),
                ("{frame: after, differs_from: [before]}", "differs_from"),
                ("{frame: after, min_changed: 0.1}", "min_changed goes with differs_from"),
                ("{frame: after, matches: view.jpg, min_changed: 0.1}", "min_changed goes with differs_from"),
                ("{frame: after, differs_from: before, max_changed: 0.1}", "max_changed goes with matches"),
                ("{frame: after, region: [0, 0, 1, 1]}", "region goes with"),
                ("{frame: after, matches: 3, max_changed: 0.1}", "matches is")):
            self.assertIn(why, self.refused(text), text)

    def test_a_frame_has_one_capture(self):
        """A row shows one frame, so with two captures of a name the other one would go unseen."""
        shots = BASE + """
phases:
  one:
    - capture: {name: before}
    - capture: {name: after}
  two:
    - capture: {name: after}
    - capture: {name: alone}
checks:
  all:
    - screen: %s
"""
        for text in ("{frame: after}", "{frame: after, differs_from: before, min_changed: 0.1}",
                     "{frame: alone, differs_from: after, min_changed: 0.1}",
                     "{frame: after, matches: view.jpg, max_changed: 0.1}"):
            self.assertIn("more than one step captures a frame named after", self.refused(text, shots), text)
        for text in ("{frame: alone}", "{frame: alone, differs_from: before, min_changed: 0.1}"):
            self.assertEqual(list(self.load(shots % text).phases), ["one", "two"], text)

    def test_a_check_that_grades_names_its_share(self):
        """What changes by itself depends on the view and the region, so no default would be right."""
        for text, share in (("{frame: after, differs_from: before}", "min_changed"),
                            ("{frame: after, differs_from: before, region: [0.4, 0.3, 0.2, 0.4]}", "min_changed"),
                            ("{frame: after, matches: view.jpg}", "max_changed"),
                            ("{frame: after, matches: view.jpg, region: [0.4, 0.3, 0.2, 0.4]}", "max_changed")):
            self.assertIn("needs " + share, self.refused(text), text)

    def test_a_whole_picture_has_to_change_more_than_it_does_by_itself(self):
        for share in ("0.02", "0.034"):
            self.assertIn("changes by itself", self.refused("{frame: after, differs_from: before, min_changed: %s}" % share))
        self.assertEqual(self.args("{frame: after, differs_from: before, min_changed: 0.035}")["min_changed"], 0.035)
        self.assertEqual(self.args("{frame: after, differs_from: before, region: [0, 0, 0.1, 0.1], min_changed: 0.02}")
                         ["min_changed"], 0.02, "only its author knows how still a region is")

    def test_a_region_of_everything_is_the_whole_picture(self):
        for region in ("[0, 0, 1, 1]", "[0.0, 0, 1.0, 1]"):
            self.assertIn("changes by itself", self.refused(
                "{frame: after, differs_from: before, region: %s, min_changed: 0.02}" % region), region)
            args = self.args("{frame: after, matches: view.jpg, region: %s, max_changed: 0.08}" % region)
            self.assertNotIn("region", args, "its row says that it is the whole picture")

    def test_a_share_is_one_the_check_can_miss(self):
        for share in ("0", "-0.1", "1.1", "2%", "true", ".nan"):
            self.assertIn("min_changed is", self.refused("{frame: after, differs_from: before, min_changed: %s}" % share))
        for share in ("1", "-0.1", "8%", "false", ".nan"):
            self.assertIn("max_changed is", self.refused("{frame: after, matches: view.jpg, max_changed: %s}" % share))

    def test_a_region_lies_inside_the_picture(self):
        for region in ("[0, 0, 1]", "[0, 0, 1, 1, 1]", "0.5", "[0, 0, 0, 1]", "[0, 0, 1, -0.5]", "[-0.1, 0, 0.5, 0.5]",
                       "[0.6, 0, 0.5, 1]", "[0, 0.6, 1, 0.5]", "[100, 100, 200, 200]", "[0, 0, true, 1]",
                       "[0, 0, .nan, 1]", "[0, 0, 1, .nan]", "[a, b, c, d]"):
            self.assertIn("region is", self.refused("{frame: after, differs_from: before, min_changed: 0.1, region: %s}"
                                                    % region), region)

    def test_where_a_reference_picture_may_be(self):
        home = self.tmp / "home"
        with mock.patch.dict(os.environ, {"USERPROFILE": str(home)}):
            self.assertEqual(self.args('{frame: after, matches: "%USERPROFILE%/lab/view.jpg", max_changed: 0.1}')["matches"],
                             str((home / "lab" / "view.jpg").resolve()))
        self.assertEqual(self.args("{frame: after, matches: ../lab/view.jpg, max_changed: 0.1}")["matches"],
                         str((self.tmp.parent / "lab" / "view.jpg").resolve()))
        for full in ("C:/Users/you/view.jpg", "C:view.jpg", "/view.jpg", "//server/share/view.jpg"):
            self.assertIn("%USERPROFILE%", self.refused("{frame: after, matches: '%s', max_changed: 0.1}" % full), full)

    def test_the_readmes_comparisons_load_and_name_a_region(self):
        """They get copied, and over the whole picture a comparison passes with or without a small thing."""
        readme = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")
        examples = re.findall(r"^- screen: (\{.*\})$", readme, re.M)
        self.assertEqual([re.findall("differs_from|matches", text) for text in examples], [["differs_from"], ["matches"]])
        with mock.patch.dict(os.environ, {"USERPROFILE": str(self.tmp)}):
            for text in examples:
                self.assertIn("region", self.args(text), text)

    def test_a_reference_picture_stays_out_of_git(self):
        repo = self.tmp / "repo"
        (repo / "scenarios").mkdir(parents=True)
        for marker in ((repo / ".git").mkdir, lambda: (repo / ".git").write_text("gitdir: elsewhere", encoding="utf-8")):
            marker()                                        # a clone has a .git folder, a worktree a .git file
            path = self.write(SHOTS % "{frame: after, matches: references/view.jpg, max_changed: 0.1}",
                              "repo/scenarios/demo.yaml")
            with self.assertRaises(scenario.ScenarioError) as cm:
                scenario.Scenario.load(path)
            self.assertIn("references/view.jpg lies in the git tree of repo", str(cm.exception))
            self.assertIn("a picture of the game stays out of git", str(cm.exception))
            path = self.write(SHOTS % "{frame: after, matches: ../../lab/view.jpg, max_changed: 0.1}",
                              "repo/scenarios/demo.yaml")
            self.assertEqual(scenario.Scenario.load(path).checks["all"][0]["args"]["matches"],
                             str((self.tmp / "lab" / "view.jpg").resolve()))
            __import__("shutil").rmtree(repo / ".git") if (repo / ".git").is_dir() else (repo / ".git").unlink()

    def test_the_shipped_scenarios_load(self):
        folder = Path(scenario.__file__).resolve().parents[2] / "scenarios"
        for path in sorted(folder.glob("*.yaml")):
            scenario.Scenario.load(path)


class StepTests(ScenarioTestCase):
    def test_steps_map_to_calls(self):
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])
        game = self.games[0]
        self.assertEqual(self.commands(game),
                         ["events.watch", "run.start", "player.teleport", "spawn", "look.at", "act", "act", "harness.mark",
                          "player.respawn", "state.sample", "capture.save", "harness.mark"])   # the closing mark
        self.assertEqual(self.bodies(game, "player.teleport"), [{"to": [1, 2, 3], "yaw": 0}])
        self.assertEqual(self.bodies(game, "look.at"), [{"target": "group-a.center"}])
        self.assertEqual(self.bodies(game, "act"), [{"steps": [{"tap": "special"}]}, {"steps": [{"wait": {"ticks": 15}}]}])
        self.assertEqual(self.bodies(game, "events.watch"), [{"projectiles": ["Flower"], "states": ["EntityStates.X.Y.Z"]}])
        self.assertEqual(self.bodies(game, "capture.save"), [{"name": "start-path"}])
        v = rs["variants"][0]
        self.assertIsNone(v["error"])
        self.assertEqual(v["phases"], {"main": {"status": "ok", "why": None}})
        self.assertEqual(v["frames"][0]["name"], "start-path")
        self.assertEqual(v["manifest"]["runSeedRead"], 4242)
        self.assertEqual(self.stops, [self.handles[0].run_id])

    def test_a_walk_step_gets_its_own_timeout(self):
        """move_to and interact carry timeout_s at step level, in real seconds: the act call must outlast it."""
        text = BASE + """
steps:
  - act: [{interact: {target: nearest_chest}, timeout_s: 120}, {wait: {s: 3}}]
"""
        scenario.run(self.P, self.load(text), variants=["mod-on"])
        body = next(c["body"] for c in self.games[0].calls
                    if c["path"] == "/v1/call" and c.get("body") and c["body"]["command"] == "act")
        self.assertEqual(body["timeoutMs"], (120 + 3 * 3 + 30) * 1000)

    def test_an_act_call_allows_for_a_walk_with_no_timeout(self):
        runner = steps.Runner.__new__(steps.Runner)
        seen = []
        runner.call = lambda command, args=None, timeout_s=steps.CALL_S: seen.append(timeout_s) or {}
        runner._act([{"move_to": {"target": "teleporter"}}, {"interact": {"target": "teleporter"}, "timeout_s": 30},
                     {"wait": {"s": 2}}])
        self.assertEqual(seen, [3 * 2 + steps.WALK_TIMEOUT_S + 30 + steps.CALL_S])

    def test_an_act_call_allows_for_a_condition(self):
        """A condition's limit is real seconds in the game, so it counts once, and has a default."""
        runner = steps.Runner.__new__(steps.Runner)
        seen = []
        runner.call = lambda command, args=None, timeout_s=steps.CALL_S: seen.append(timeout_s) or {}
        runner._act([{"tap": "interact"}, {"wait_for": {"riding": True}}, {"wait_for": {"still": True, "timeout_s": 4}},
                     {"wait_for": {"event": "jump", "timeout_s": 5}}])
        self.assertEqual(seen, [steps.UNTIL_TIMEOUT_S + 4 + 3 * 5 + steps.CALL_S])

    def state_waits(self, text, answer=None):
        if answer is not None:
            self.setup_game = lambda game, variant: game.on_call.update({"state.wait": answer})
        rs = scenario.run(self.P, self.load(BASE + text), variants=["mod-on"])
        return rs["variants"][0], [c["body"] for c in self.games[0].calls if c["path"] == "/v1/call" and c.get("body")
                                   and c["body"]["command"] == "state.wait"]

    def test_a_condition_is_waited_for_in_the_game(self):
        v, sent = self.state_waits("steps:\n  - spawn: {as: group-a, master: GolemMaster}\n"
                                   "  - wait_for: {who: group-a, count: 0, timeout_s: 8}\n"
                                   "  - wait_for: {riding: true, for_s: 0.5}\n")
        self.assertIsNone(v["error"])
        self.assertEqual([s["args"] for s in sent], [{"who": "group-a", "count": 0, "timeout_s": 8},
                                                     {"riding": True, "for_s": 0.5}])
        self.assertEqual([s["timeoutMs"] for s in sent], [(8 + steps.CALL_S) * 1000,
                                                          (steps.UNTIL_TIMEOUT_S + steps.CALL_S) * 1000])

    def test_a_condition_that_never_comes_fails_the_step(self):
        def never(args):
            raise fake_game.GameError("timeout", 408, "waited 1 s for player riding: in no vehicle")
        v, _ = self.state_waits("steps:\n  - wait_for: {riding: true, timeout_s: 1}\n  - tap: jump\n", never)
        self.assertEqual(v["phases"]["main"]["status"], "error")
        self.assertIn("phase main step 1", v["error"])
        self.assertIn("in no vehicle", v["error"])
        self.assertEqual(self.bodies(self.games[0], "act"), [])

    def test_an_optional_wait_that_was_never_met_says_so(self):
        """The step goes on either way, so only its record can tell a reader that the setup was never reached."""
        answer = {"who": "player", "met": False, "notMet": "riding: in no vehicle", "waitedS": 1}
        v, _ = self.state_waits("steps:\n  - {wait_for: {riding: true, timeout_s: 1, optional: true}, id: seat}\n"
                                "  - wait_for: {still: true}\n",
                                lambda args: answer if "riding" in args else {"met": True, "waitedS": 0})
        self.assertIsNone(v["error"])
        self.assertEqual(v["results"]["seat"], answer)
        self.assertEqual([s.get("notMet") for s in v["steps"]], ["riding: in no vehicle", None])

    def test_the_answer_of_an_act_step_is_kept_under_its_id(self):
        v, _ = self.state_waits("steps:\n  - {act: [{tap: jump}], id: hop}\n")
        self.assertEqual(v["results"], {"hop": {"steps": []}})

    def log_wait(self, steps_text, lines):
        """Plays the steps against a game that writes each (seconds after the tap, record) line."""
        def setup(game, variant):
            game.push_log({"text": "an old line about the axe"})
            real = game.on_call["act"]

            def tap(args):
                for after_s, rec in lines:
                    if after_s:
                        self.clock.after(after_s, lambda rec=rec: game.push_log(rec))
                    else:
                        game.push_log(rec)
                return real(args)
            game.on_call["act"] = tap
        self.setup_game = setup
        return scenario.run(self.P, self.load(BASE + steps_text), variants=["mod-on"])["variants"][0]

    def test_wait_for_a_log_line(self):
        text = ("steps:\n  - mark: before\n  - tap: special\n"
                "  - wait_for: {log: 'the axe', source: Some Mod, timeout_s: 5}\n  - mark: after\n")
        v = self.log_wait(text, [(0, {"text": "the axe hits", "source": "Another Mod"}),
                                 (0.4, {"text": "now the axe hits", "source": "Some Mod"})])
        self.assertIsNone(v["error"])
        self.assertEqual([l["text"] for l in v["logs"]],
                         ["an old line about the axe", "the axe hits", "now the axe hits"])
        marks = {m["name"]: m for m in v["markers"] if m.get("name")}
        self.assertEqual((marks["before"]["logCursor"], marks["after"]["logCursor"]), (1, 3))

    def test_a_log_wait_sees_a_line_the_step_before_caused(self):
        v = self.log_wait("steps:\n  - tap: special\n  - wait_for: {log: 'the axe', level: warning, timeout_s: 3}\n",
                          [(0, {"text": "the axe hits", "level": "warning"})])
        self.assertIsNone(v["error"])

    def test_a_log_wait_times_out_as_an_error(self):
        v = self.log_wait("steps:\n  - mark: before\n  - tap: special\n  - wait_for: {log: 'the axe', timeout_s: 0.3}\n", [])
        self.assertIn("no log line with 'the axe' within 0.3 s", v["error"] or "")

    def test_a_log_wait_wants_the_level_it_names(self):
        v = self.log_wait("steps:\n  - tap: special\n  - wait_for: {log: 'the axe', level: error, timeout_s: 0.3}\n",
                          [(0, {"text": "the axe hits", "level": "info"})])
        self.assertIn("no log line with 'the axe' and level error", v["error"] or "")

    def test_a_log_wait_reads_the_stack_too(self):
        v = self.log_wait("steps:\n  - tap: special\n  - wait_for: {log: Axe.Throw, timeout_s: 2}\n",
                          [(0, {"text": "NullReferenceException", "stack": "at Axe.Throw ()", "level": "error"})])
        self.assertIsNone(v["error"])

    def test_two_log_waits_need_two_lines(self):
        v = self.log_wait("steps:\n  - tap: special\n  - wait_for: {log: 'the axe', timeout_s: 2}\n"
                          "  - wait_for: {log: 'the axe', timeout_s: 0.4}\n", [(0, {"text": "the axe hits"})])
        self.assertIn("step 3", v["error"] or "")

    def test_a_log_wait_starts_right_behind_the_line_that_met_the_last_one(self):
        """Both lines are there before the first wait begins, so the second one must not be skipped."""
        v = self.log_wait("steps:\n  - tap: special\n  - wait_for: {log: 'charge 1', timeout_s: 2}\n"
                          "  - wait_for: {log: 'charge 2', timeout_s: 0.4}\n",
                          [(0, {"text": "charge 1"}), (0, {"text": "charge 2"})])
        self.assertIsNone(v["error"])

    def test_a_log_wait_counts_a_line_that_came_again_at_once(self):
        """The game keeps the same line within a second in one record and counts its repeats there."""
        v = self.log_wait("steps:\n  - tap: special\n  - wait_for: {log: 'the axe', timeout_s: 2}\n"
                          "  - tap: special\n  - wait_for: {log: 'the axe', timeout_s: 0.4}\n",
                          [(0, {"text": "the axe hits"})])
        self.assertIsNone(v["error"])
        self.assertEqual(sum(l["repeat"] for l in v["logs"] if l["text"] == "the axe hits"), 2)

    def test_one_record_of_two_lines_meets_two_log_waits(self):
        wait = "  - wait_for: {log: 'the axe', timeout_s: 0.4}\n"
        v = self.log_wait("steps:\n  - tap: special\n" + 3 * wait, 2 * [(0, {"text": "the axe hits"})])
        self.assertIn("step 4", v["error"] or "")

    def test_a_first_log_wait_begins_at_the_runs_start(self):
        """A line from the boot never meets it: the same run later in the same game would fail."""
        text = "steps:\n  - wait_for: {log: '%s', timeout_s: 0.4}\n"
        self.assertIn("step 1", self.log_wait(text % "the axe", [])["error"] or "")

        def setup(game, variant):
            real = game.on_call["run.start"]
            game.on_call["run.start"] = lambda a: game.push_log({"text": "hooks applied"}) or real(a)
        self.setup_game = setup
        v = scenario.run(self.P, self.load(BASE + text % "hooks applied"), variants=["mod-on"])["variants"][0]
        self.assertIsNone(v["error"])

    def test_a_respawn_can_skip_the_wait_for_its_body(self):
        scenario.run(self.P, self.load(BASE + "steps:\n  - respawn: {wait_ready: false, yaw: 90}\n  - respawn: {}\n"),
                     variants=["mod-on"])
        self.assertEqual(self.bodies(self.games[0], "player.respawn"), [{"wait_ready": False, "yaw": 90}, {}])

    def test_an_autopilot_step_keeps_its_summary(self):
        text = BASE + """
steps:
  - autopilot: {until: {stage: 2}, timeout_s: 900}
"""
        game_calls = {}
        def start(a):
            game_calls["args"] = a
            return {"ended": "done", "stage": 2, "kills": 9}
        self.setup_game = lambda game, variant: game.on_call.update({"autopilot.start": start})
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        v = rs["variants"][0]
        self.assertIsNone(v["error"])
        self.assertEqual(game_calls["args"], {"until": {"stage": 2}})
        self.assertEqual(list(v["results"].values()), [{"ended": "done", "stage": 2, "kills": 9}])
        body = next(c["body"] for c in self.games[0].calls
                    if c["path"] == "/v1/call" and c.get("body") and c["body"]["command"] == "autopilot.start")
        self.assertEqual(body["timeoutMs"], 900000)

    def test_an_autopilot_step_passes_its_options_on(self):
        scenario.run(self.P, self.load(BASE + "steps:\n  - autopilot: {until: {stage: 3}, loot: near, timeout_s: 900}\n"),
                     variants=["mod-on"])
        self.assertEqual(self.bodies(self.games[0], "autopilot.start"), [{"until": {"stage": 3}, "loot": "near"}])

    def test_other_steps_map(self):
        text = BASE + """
steps:
  - hold: {btn: primary, for_s: 1.5}
  - move: {x: 0, y: 1, for_s: 2}
  - act: [{tap: jump}, {wait: {s: 0.5}}]
  - wait: {seconds: 6}
  - give: {item: Hoof, count: 3}
  - god: buddha
  - console: "kill_all"
  - call: {command: game.status, args: {}}
  - wait_for: {skill_ready: special, timeout_s: 15}
  - look: {at: [1, 2, 3]}
"""
        scenario.run(self.P, self.load(text), variants=["mod-on"])
        game = self.games[0]
        self.assertEqual(self.bodies(game, "act"), [
            {"steps": [{"hold": "primary", "for_s": 1.5}]}, {"steps": [{"move": {"x": 0, "y": 1}, "for_s": 2}]},
            {"steps": [{"tap": "jump"}, {"wait": {"s": 0.5}}]}, {"steps": [{"wait": {"s": 6}}]}])
        self.assertEqual(self.bodies(game, "items.give"), [{"item": "Hoof", "count": 3}])
        self.assertEqual(self.bodies(game, "player.god"), [{"mode": "buddha"}])
        self.assertEqual(self.bodies(game, "console.run"), [{"line": "kill_all"}])
        self.assertEqual(self.bodies(game, "skills.ready"), [{"skill": "special", "wait_s": 15}])
        self.assertEqual(self.bodies(game, "look.at"), [{"point": [1, 2, 3]}])

    def test_call_results_are_kept_by_step_id(self):
        text = BASE + "steps:\n  - {call: {command: game.status}, id: snap}\n"
        self.setup_game = lambda game, variant: game.on_call.update({"game.status": lambda a: {"scene": "golemplains"}})
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        self.assertEqual(rs["variants"][0]["results"], {"snap": {"scene": "golemplains"}})

    def test_sample_wraps_scalar_targets(self):
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])
        self.assertEqual(self.bodies(self.games[0], "state.sample"),
                         [{"targets": ["group-a"], "fields": ["hp"], "everyS": 0.25, "forS": 1}])
        self.assertEqual(rs["variants"][0]["samples"][0]["targets"], ["group-a"])

    def test_wait_for_matches_short_state_name(self):
        text = BASE + "steps:\n  - tap: special\n  - wait_for: {event: state.entered, state: Z, timeout_s: 2}\n"
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        self.assertEqual(rs["variants"][0]["phases"]["main"]["status"], "ok", rs["variants"][0])

    def test_two_wait_fors_need_two_events(self):
        self.late_state_s = 0.4
        text = BASE + ("steps:\n  - tap: special\n  - wait_for: {event: state.entered, state: Z, timeout_s: 3}\n"
                       "  - wait_for: {event: state.entered, state: Z, timeout_s: 0.5}\n")
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        v = rs["variants"][0]
        self.assertNotEqual(v["phases"]["main"]["status"], "ok", v)
        self.assertIn("no state.entered event", v["error"])

    def test_wait_for_times_out_as_an_error(self):
        text = BASE + "steps:\n  - tap: special\n  - wait_for: {event: state.entered, state: Z, machine: Other, timeout_s: 0.3}\n"
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        v = rs["variants"][0]
        self.assertEqual(v["phases"]["main"]["status"], "error")
        self.assertIn("state.entered", v["phases"]["main"]["why"])
        self.assertIn("step 2", v["error"])
        self.assertEqual(self.stops, [self.handles[0].run_id], "a failed step still stops its run")

    def test_assert_near_in_range_passes(self):
        self.projectile_at = [12.0, 0.0, 0.0]
        text = BASE + ("steps:\n  - spawn: {as: group-a, master: LemurianMaster, count: 2}\n  - tap: special\n"
                       "  - assert_near: {of: last_projectile, targets: group-a, max_m: 5}\n")
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        self.assertEqual(rs["variants"][0]["phases"]["main"]["status"], "ok", rs["variants"][0])
        self.assertEqual(len(self.launches), 1)

    def test_assert_near_out_of_range_reruns_once_then_inconclusive(self):
        self.projectile_at = [500.0, 0.0, 0.0]
        text = BASE + ("phases:\n  first:\n    - spawn: {as: group-a, master: LemurianMaster, count: 2}\n    - tap: special\n"
                       "    - assert_near: {of: last_projectile, targets: group-a, max_m: 12}\n    - mark: after-it\n"
                       "  second:\n    - tap: jump\n")
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        self.assertEqual(len(self.launches), 2, "one re-run from a fresh launch")
        self.assertEqual(self.stops, [h.run_id for h in self.handles])
        v = rs["variants"]
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0]["attempt"], 2)
        self.assertEqual(v[0]["phases"]["first"]["status"], "inconclusive")
        self.assertIn("489", v[0]["phases"]["first"]["why"])       # the nearest target's distance is the evidence
        self.assertEqual(self.bodies(self.games[0], "harness.mark"), [{"name": "variant-end"}],
                         "the phase ends at the failed assert")
        self.assertEqual(len(self.bodies(self.games[0], "act")), 1, "attempt 1 stops at the inconclusive phase")
        self.assertEqual(len(self.bodies(self.games[1], "act")), 2, "attempt 2 plays the later phases for evidence")
        self.assertEqual(v[0]["phases"]["second"]["status"], "ok")
        self.assertEqual(self.bodies(self.games[0], "run.start")[0]["seed"], self.bodies(self.games[1], "run.start")[0]["seed"])

    def test_refused_step_is_not_rerun(self):
        text = BASE + "steps:\n  - give: {item: Syringe}\n"
        for kind, status, msg in (("invalid_request", 400, "item: 'Syringe' is unknown"),
                                  ("forbidden", 403, "console command blocked: x"),
                                  ("not_found", 404, "unknown command: items.give")):
            with self.subTest(kind=kind):
                self.launches.clear()
                self.setup_game = lambda game, variant, k=kind, s=status, m=msg: game.on_call.update(
                    {"items.give": lambda args: (_ for _ in ()).throw(fake_game.GameError(k, s, m))})
                rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
                self.assertEqual(len(self.launches), 1)
                v = rs["variants"][0]
                self.assertEqual(v["attempt"], 1)
                self.assertEqual(v["phases"]["main"]["status"], "error")
                self.assertIn(msg, v["error"])

    def test_markers_record_cursors(self):
        def setup(game, variant):
            game.push_log({"text": "boot line", "startup": True})
            game.push_log({"text": "live line"})
        self.setup_game = setup
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])
        v = rs["variants"][0]
        named = [m for m in v["markers"] if m.get("name") == "respawn-a"]
        self.assertEqual(len(named), 1)
        self.assertEqual((named[0]["t"], named[0]["logCursor"]), (12.5, 2))
        self.assertEqual(named[0]["eventCursor"], named[0]["seq"])
        stepped = [m for m in v["markers"] if "step" in m]
        self.assertEqual([m["id"] for m in stepped], ["teleport", "spawn", "look", "tap", "wait", "mark", "respawn", "sample", "capture"])
        self.assertTrue(all(m["phase"] == "main" and "eventCursor" in m and "logCursor" in m and "t" in m for m in stepped))
        self.assertLess(stepped[3]["eventCursor"], stepped[5]["eventCursor"])     # the tap raised events
        self.assertEqual([l["text"] for l in v["startup_logs"]], ["boot line"])
        self.assertEqual([l["text"] for l in v["logs"]], ["live line"])

    def test_a_step_id_names_its_marker(self):
        text = BASE + "steps:\n  - {tap: special, id: cast-one}\n"
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        self.assertEqual([m["id"] for m in rs["variants"][0]["markers"] if "step" in m], ["cast-one"])


class SetTests(ScenarioTestCase):
    def test_failed_launch_is_error_and_next_variant_runs(self):
        self.fail_launch = {"mod-off"}
        rs = scenario.run(self.P, self.load(ONE_PHASE))
        off, on = rs["variants"]
        self.assertIn("Steam isn't running", off["error"])
        self.assertIsNone(off["run_id"])
        self.assertIsNone(on["error"])
        self.assertEqual(on["phases"]["main"]["status"], "ok")

    def test_process_death_mid_phase(self):
        def tap(args):                       # no event: the wait_for keeps polling, and the game ends meanwhile
            self.clock.after(0.4, lambda: setattr(self.handles[0].proc, "dead", True))
            return {"steps": []}

        def setup(game, variant):
            if variant == "mod-off":
                game.on_call["act"] = tap
        self.setup_game = setup
        text = BASE + "steps:\n  - tap: special\n  - wait_for: {event: projectile.spawned, timeout_s: 60}\n"
        started = self.clock.monotonic()
        rs = scenario.run(self.P, self.load(text))
        self.assertLess(self.clock.monotonic() - started, 5)
        off, on = rs["variants"]
        self.assertIn("the game ended", off["error"])
        self.assertEqual(off["exit"], "gone")
        self.assertEqual(self.collected, self.handles[0].run_id)
        self.assertNotIn(self.handles[0].run_id, self.stops)
        self.assertEqual(on["phases"]["main"]["status"], "ok", on)

    def test_steam_change_holds_the_set(self):
        self.stop_answers["20261209-101500-demo"] = {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True}
        rs = scenario.run(self.P, self.load(ONE_PHASE))
        self.assertEqual(len(self.launches), 1, "no further launch")
        self.assertFalse(self.games[0].quit_requested)
        self.assertEqual(rs["held"], {"variant": "mod-off", "run_id": "20261209-101500-demo",
                                      "steam_changed": ["UserProfiles/x.xml"], "paused": True})
        self.assertFalse(self.handles[0].closed, "the held run keeps its handle: the watcher renews its lease")
        written = jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json")
        self.assertEqual(written["held"]["run_id"], "20261209-101500-demo")
        self.assertEqual([v["variant"] for v in written["variants"]], ["mod-off"])

    def test_results_file_and_set_id(self):
        rs = scenario.run(self.P, self.load(ONE_PHASE))
        self.assertRegex(rs["set_id"], r"^\d{8}-\d{6}-demo$")
        self.assertIsNone(rs["held"])
        self.assertEqual(rs["scenario"], "demo")
        written = jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json")
        self.assertEqual(written["set_id"], rs["set_id"])
        self.assertNotIn(TOKEN, json.dumps(written))

    def test_the_set_is_graded_before_it_is_written(self):
        rs = scenario.run(self.P, self.load(ONE_PHASE))
        written = jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json")
        self.assertEqual([r["name"] for r in written["rows"]["mod-off"]], ["saves unchanged"])
        self.assertEqual(len(written["rows"]["mod-on"]), 2)
        self.assertEqual(set(written["verdicts"]), {"mod-off", "mod-on"})
        self.assertIs(written["comparable"], True)

    def test_unknown_variant_is_refused_before_any_launch(self):
        with self.assertRaises(scenario.ScenarioError):
            scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-sideways"])
        self.assertEqual(self.launches, [])

    def test_watch_focus_events_merged(self):
        def setup(game, variant):
            game.push_event("run.start", {})
            run_dir = self.P.lab_root / "runs" / ("20261209-10150%d-demo" % len(self.handles))
            run_dir.mkdir(parents=True, exist_ok=True)
            with open(run_dir / "watch.jsonl", "w", encoding="utf-8") as f:
                f.write(json.dumps({"kind": "harness.focus_stolen", "wall": "2026-12-09T10:14:59.000-05:00", "data": {"hwnd": 1}}) + "\n")
                f.write(json.dumps({"kind": "tick", "wall": "2026-12-09T10:15:00.500-05:00"}) + "\n")
                f.write(json.dumps({"kind": "harness.cursor_clipped", "wall": "2026-12-09T10:15:01.000-05:00", "data": {}}) + "\n")
                f.write("not json\n")
        self.setup_game = setup
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-on"])
        kinds = [e["kind"] for e in rs["variants"][0]["events"]]
        self.assertEqual(kinds[0], "harness.focus_stolen")          # earlier wall time than the game's events
        self.assertEqual(kinds[-1], "harness.cursor_clipped")
        self.assertIn("run.start", kinds)
        self.assertNotIn("tick", kinds)

    def test_the_names_every_game_allows_are_the_games(self):
        source = (Path(__file__).resolve().parents[2] / "plugin" / "RunPilot.Core" / "ConsoleRules.cs").read_text(
            encoding="utf-8")
        for name, mine in (("VanillaAllow", consolenames.VANILLA), ("DebugToolkitAllow", consolenames.DEBUG_TOOLKIT)):
            found = re.search(name + r" =(.*?)\n        \}", source, re.S)
            self.assertIsNotNone(found, "ConsoleRules.cs has no %s" % name)
            self.assertEqual({n.casefold() for n in re.findall(r'"([^"]+)"', found.group(1))}, set(mine))
            self.assertGreater(len(mine), 100)

    def test_launch_gets_console_allow(self):
        text = ONE_PHASE.replace("watch:", "console_allow: [kill_all]\nwatch:")
        scenario.run(self.P, self.load(text), variants=["mod-on"])
        self.assertEqual(self.launches[0]["scenario"], {"consoleAllow": ["kill_all"], "l1": True, "start": None})


class CliTests(ScenarioTestCase):
    def run_cli(self, *argv):
        import io
        from runpilot import cli
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_scenario_check_counts(self):
        code, text = self.run_cli("scenario", "check", str(self.write(ONE_PHASE)))
        self.assertEqual(code, 0, text)
        self.assertIn("valid: 2 variants, 1 phases, 2 checks", text)

    def test_scenario_check_says_what_is_wrong(self):
        code, text = self.run_cli("scenario", "check", str(self.write(BASE + "steps:\n  - dance: {}\n")))
        self.assertEqual(code, 1)
        self.assertIn("dance", text)

    def test_scenario_check_reads_the_screen_checks(self):
        code, text = self.run_cli("scenario", "check", str(self.write(SHOTS % "{frame: after, region: [0, 0, 1, 1]}")))
        self.assertEqual(code, 1, text)
        self.assertIn("checks.all 1: region goes with differs_from or matches", text)

    def test_scenario_check_names_a_reference_picture_that_isnt_there(self):
        path = self.write(SHOTS % "{frame: after, matches: view.jpg, max_changed: 0.1}")
        code, text = self.run_cli("scenario", "check", str(path))
        self.assertEqual(code, 0, "the run may be the one that makes the picture: " + text)
        self.assertRegex(text, r"there is no reference picture at .*view\.jpg yet")
        (self.tmp / "view.jpg").write_bytes(b"x")
        code, text = self.run_cli("scenario", "check", str(path))
        self.assertNotIn("reference picture", text)

    def test_scenario_check_refuses_a_shortcut_there_isnt(self):
        for start in ("{without: [nitro]}", "fast", "{without: splash}"):
            code, text = self.run_cli("scenario", "check", str(self.write(ONE_PHASE + "start: %s\n" % start)))
            self.assertEqual(code, 1, text)
            self.assertIn("late-steps", text, "it names the ones there are")

    def test_scenario_run_prints_the_set_and_the_hold(self):
        self.stop_answers["20261209-101500-demo"] = {"steam_changed": ["a"], "paused": True, "held": True}
        code, text = self.run_cli("scenario", "run", str(self.write(ONE_PHASE)))
        self.assertEqual(code, 3, text)
        self.assertRegex(text, r"result set \d{8}-\d{6}-demo")
        self.assertIn("run 20261209-101500-demo is held for your decision; rp stop 20261209-101500-demo --yes ends it", text)

    def test_scenario_run_prints_each_save_check(self):
        code, text = self.run_cli("scenario", "run", str(self.write(ONE_PHASE)))
        for name in ("mod-off", "mod-on"):
            self.assertIn("%s saves: " % name, text)
        self.assertEqual(text.count("saves: Your saves and settings didn't change"), 2, text)

    def test_scenario_run_one_variant(self):
        code, text = self.run_cli("scenario", "run", str(self.write(ONE_PHASE)), "--variant", "mod-off")
        self.assertEqual(code, 0, text)
        self.assertEqual([l["variant"] for l in self.launches], ["mod-off"])

    def test_scenario_run_prints_verdicts_and_exits_1_on_a_fail(self):
        code, text = self.run_cli("scenario", "run", str(self.write(ONE_PHASE)))
        self.assertEqual(code, 1, text)                       # mod-on wants a log line the fake never prints
        self.assertIn("mod-off: PASS", text)
        self.assertIn("mod-on: FAIL", text)
        self.assertIn("comparable: yes", text)

    def test_scenario_run_names_the_frames_a_person_has_to_judge(self):
        self.setup_game = lambda game, variant: game.on_call.update(
            {"capture.save": lambda a: {"path": "C:\\lab\\%s-%s.jpg" % (variant, a["name"]), "brightness": 110.0, "fade": 0}})
        text = (SHOTS % "{frame: before}").replace("  all:", "  all:\n    - saves_unchanged: {}\n  mod-on:") \
            + "    - screen: {frame: after}\n"
        code, out = self.run_cli("scenario", "run", str(self.write(text)))
        self.assertEqual(code, 0, out)
        lines = [line.split("M ", 1)[1] for line in out.splitlines()]          # without the clock
        at = lines.index("mod-on: PASS (1 of 3 rows pass)")
        self.assertEqual(lines[at + 1], "  LOOK, a person has to judge: screen: before: frame C:\\lab\\mod-on-before.jpg; "
                                        "screen: after: frame C:\\lab\\mod-on-after.jpg")
        self.assertEqual(out.count("LOOK"), 1, "mod-off has no frame to look at")

    def test_scenario_run_fails_on_a_black_frame(self):
        """What the game says about a picture reaches the check: nobody can judge a black one."""
        black = {"before": {}, "after": {"brightness": 0.15, "fade": 0.98}}
        self.setup_game = lambda game, variant: game.on_call.update(
            {"capture.save": lambda a: dict(fake_game.CAPTURE_SAVED, **black[a["name"]])})
        code, out = self.run_cli("scenario", "run", str(self.write(SHOTS % "{frame: after}")))
        self.assertEqual(code, 1, out)
        self.assertEqual(out.count("FAIL screen: after: no data: the picture is black: brightness 0.15 of 255, fade 0.98 left"),
                         2, out)
        self.assertNotIn("LOOK", out)

    def test_scenario_run_grades_a_change_by_itself(self):
        """Something new shows up in mod-on's second picture only."""
        from PIL import Image

        def save(variant):
            def answer(a):
                path = self.tmp / ("%s-%s.png" % (variant, a["name"]))
                new = (variant, a["name"]) == ("mod-on", "after")
                Image.new("RGB", (64, 36), (200, 110, 130) if new else (90, 110, 130)).save(path)
                return dict(fake_game.CAPTURE_SAVED, path=str(path))
            return answer

        self.setup_game = lambda game, variant: game.on_call.update({"capture.save": save(variant)})
        text = SHOTS % "{frame: after, differs_from: before, min_changed: 0.5}"
        code, out = self.run_cli("scenario", "run", str(self.write(text)))
        self.assertEqual(code, 1, out)
        self.assertIn("mod-on: PASS", out)
        self.assertIn("mod-off: FAIL", out)
        self.assertEqual(out.count("FAIL screen: "), 1, out)
        self.assertIn("FAIL screen: after differs from before, at least 50%: 0.00% of the picture changed", out)


if __name__ == "__main__":
    unittest.main()


class StallTests(ScenarioTestCase):
    """A stage load freezes the game for a few seconds: calls get 503 until frames come back."""

    def stall_for(self, seconds):
        def setup(game, variant):
            game.health["stalled"] = True
            self.clock.after(seconds, lambda: game.health.update(stalled=False))
        self.setup_game = setup

    def test_a_short_stall_is_waited_out(self):
        self.stall_for(1.2)
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        v = rs["variants"][0]
        self.assertIsNone(v["error"])
        self.assertEqual(v["phases"]["main"]["status"], "ok")
        ran = [c["body"]["command"] for c in self.games[0].calls if c["path"] == "/v1/call" and c.get("body")]
        self.assertEqual(ran.count("player.teleport"), 1)

    def test_an_empty_answer_during_a_listener_rebuild_is_asked_again(self):
        def setup(game, variant):
            real = game.on_call.get("player.teleport")

            def teleport(args):
                game.empty_200 = 2                       # the next two calls meet the rebuilding listener
                return real(args) if real else {}
            game.on_call["player.teleport"] = teleport
        self.setup_game = setup
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        v = rs["variants"][0]
        self.assertIsNone(v["error"])
        self.assertEqual(v["phases"]["main"]["status"], "ok")
        calls = [c for c in self.games[0].calls if c["path"] == "/v1/call"]
        self.assertEqual(len([c for c in calls if c.get("empty")]), 2)
        ran = [c["body"]["command"] for c in calls if c.get("body")]
        self.assertEqual(ran.count("spawn"), 1)

    def rebuild_runner(self, game):
        """A step runner on a fake game, with the lease held."""
        api = client.Client(game.port, game.token)
        keeper = client.LeaseKeeper(api, "test")
        keeper.start()
        self.addCleanup(keeper.stop)

        class Proc:
            def wait(self, ms):
                return False

        class Handle:
            proc, client = Proc(), api
        Handle.keeper = keeper
        return steps.Runner(Handle())

    def fake_with(self, command, fn):
        game = fake_game.FakeGame("tok-rebuild", clock=self.clock)
        self.addCleanup(game.stop)
        game.on_call[command] = fn
        return game

    def test_a_command_that_ran_before_the_empty_answer_isnt_run_again(self):
        # The listener closed under a call the game was already running: the answer is lost, the command is not.
        ran = []
        game = self.fake_with("item.give", lambda args: ran.append(args) or {"given": 1})
        game.empty_200_after = 1
        self.assertEqual(self.rebuild_runner(game).call("item.give", {"item": "Hoof"}), {"given": 1})
        self.assertEqual(len(ran), 1)
        sent = [c["body"]["requestId"] for c in game.calls if c["path"] == "/v1/call"]
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0], sent[1])

    def test_a_game_without_request_ids_isnt_asked_again(self):
        # An older plugin would run a repeated command twice, so the lost answer fails the step instead.
        ran = []
        game = self.fake_with("item.give", lambda args: ran.append(args) or {"given": 1})
        game.dedupe = False
        del game.health["requestIds"]
        game.empty_200_after = 1
        with self.assertRaises(steps.StepFailed) as cm:
            self.rebuild_runner(game).call("item.give", {"item": "Hoof"})
        self.assertIn("isn't sent again", str(cm.exception))
        self.assertEqual(cm.exception.__cause__.kind, "unavailable")
        self.assertEqual(len(ran), 1)
        self.assertEqual(len([c for c in game.calls if c["path"] == "/v1/call"]), 1)

    def test_an_empty_answer_while_following_a_job_asks_about_the_job_again(self):
        ran = []
        game = self.fake_with("act", lambda args: ran.append(args) or ("job", ["running", "done"], {"steps": 1}))
        runner = self.rebuild_runner(game)
        game.empty_200, game.empty_200_route = 2, "/v1/jobs"
        self.assertEqual(runner.call("act", {"steps": []}), {"steps": 1})
        self.assertEqual(len(ran), 1)
        self.assertEqual(len([c for c in game.calls if c["path"] == "/v1/call"]), 1)
        self.assertEqual(len([c for c in game.calls if c["path"].startswith("/v1/jobs") and c.get("empty")]), 2)

    def test_an_act_list_of_many_walks_keeps_to_the_games_longest_deadline(self):
        game = self.fake_with("act", lambda args: {"steps": len(args["steps"])})
        walks = [{"move_to": {"target": "teleporter"}}] * 31             # 31 x 120 s is more than an hour
        self.rebuild_runner(game)._act(walks)
        sent = [c["body"]["timeoutMs"] for c in game.calls if c["path"] == "/v1/call"]
        self.assertEqual(sent, [fake_game.MAX_TIMEOUT_MS])

    def test_a_stall_that_stays_fails_the_step(self):
        self.stall_for(3600)
        with mock.patch.object(steps, "STALL_WAIT_S", 1.0):
            rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        self.assertIn("stalled", rs["variants"][0]["error"])
        self.assertIn("still no frame after 1 s", rs["variants"][0]["error"])


class BusyTests(ScenarioTestCase):
    """A launch refused only because Windows is in presentation mode waits for the PC to be free."""

    def refuse(self, times):
        real, left = self.fake_launch, [times]

        def launch(paths, profile, **kw):
            if left[0] > 0:
                left[0] -= 1
                raise launcher.LaunchError("can't launch: %s" % launcher.BUSY_PROBLEM)
            return real(paths, profile, **kw)
        patcher = mock.patch.object(scenario.launcher, "launch", launch)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_launch_waits_for_a_free_pc(self):
        self.refuse(3)
        start = self.clock.monotonic()
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        self.assertIsNone(rs["variants"][0]["error"])
        self.assertEqual(len(self.launches), 1)
        self.assertGreaterEqual(self.clock.monotonic() - start, 3 * scenario.BUSY_POLL_S)

    def test_a_stale_game_that_was_ended_is_not_waited_past(self):
        """The refusal names its save check too, and the next one wouldn't."""
        def launch(paths, profile, **kw):
            self.launches.append(profile)
            raise launcher.LaunchError("%s; run 1's game was stale" % launcher.BUSY_PROBLEM, stop={"diff": None})
        with mock.patch.object(scenario.launcher, "launch", launch), mock.patch.object(scenario, "BUSY_POLL_S", 0.01), \
                mock.patch.object(scenario, "BUSY_WAIT_S", 0.1):
            rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        self.assertEqual(len(self.launches), 1)
        self.assertIn("was stale", rs["variants"][0]["error"])

    def test_a_held_run_is_not_waited_past(self):
        """The screen may come free, and the launch would be refused all the same."""
        held, start = launcher.HeldRun("%s; run x is held" % launcher.BUSY_PROBLEM), self.clock.monotonic()
        with mock.patch.object(scenario.launcher, "launch", side_effect=held):
            rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        self.assertIn("run x is held", rs["variants"][0]["error"])
        self.assertEqual(self.clock.monotonic(), start)

    def test_launch_gives_up_after_the_wait(self):
        self.refuse(10 ** 6)
        start = self.clock.monotonic()
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        self.assertIn("presentation mode", rs["variants"][0]["error"])
        self.assertIn("waited", rs["variants"][0]["error"])
        self.assertEqual(self.launches, [])
        self.assertAlmostEqual(self.clock.monotonic() - start, scenario.BUSY_WAIT_S, delta=scenario.BUSY_POLL_S)

    def test_other_launch_failures_do_not_wait(self):
        self.fail_launch = {"mod-off"}
        start = self.clock.monotonic()
        rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        self.assertIn("Steam isn't running", rs["variants"][0]["error"])
        self.assertEqual(self.clock.monotonic(), start)


class SettleTests(ScenarioTestCase):
    """After run.start the stage load draws a frame every few seconds for a while. run.start answers ready once the
    player can act and the frames are steady; a game that doesn't say so is watched from here."""

    def slow_frames_for(self, seconds, ready=None):
        def setup(game, variant):
            game.health["frameAgeMs"] = 4000
            game.on_call["player.teleport"] = lambda a: self.stepped.append(self.clock.monotonic()) or {}
            said = {} if ready is None else {"ready": ready}
            game.on_call["run.start"] = lambda a: dict({"seed": a.get("seed")}, **said)
            self.clock.after(seconds, lambda: game.health.update(frameAgeMs=16))
        self.setup_game = setup

    def setUp(self):
        super().setUp()
        self.stepped = []

    def test_steps_start_after_frames_are_steady(self):
        for ready in (None, False):
            with self.subTest(ready=ready):
                self.stepped.clear()
                self.slow_frames_for(1.0, ready)
                start = self.clock.monotonic()
                with mock.patch.object(steps, "SETTLE_STEADY_S", 0.5):
                    rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
                self.assertIsNone(rs["variants"][0]["error"])
                self.assertGreaterEqual(self.stepped[0] - start, 1.4, "a step came before 0.5 s of steady frames")

    def test_a_run_that_starts_ready_is_played_at_once(self):
        self.slow_frames_for(3600, ready=True)
        with mock.patch.object(steps, "SETTLE_S", 0.6):
            rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        self.assertIsNone(rs["variants"][0]["error"])
        self.assertEqual(len(self.stepped), 1)

    def test_a_stage_that_never_settles_fails(self):
        self.slow_frames_for(3600)
        with mock.patch.object(steps, "SETTLE_S", 0.6):
            rs = scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        self.assertIn("didn't reach steady frames", rs["variants"][0]["error"])
        self.assertEqual(self.stepped, [])


class WatchDeadlineTests(ScenarioTestCase):
    def test_events_watch_gets_a_30_s_deadline(self):
        """events.watch lists state types only where they can be (about 1 s live); it once took about 27 s."""
        scenario.run(self.P, self.load(ONE_PHASE), variants=["mod-off"])
        body = next(c["body"] for c in self.games[0].calls
                    if c["path"] == "/v1/call" and c.get("body") and c["body"]["command"] == "events.watch")
        self.assertEqual(body["timeoutMs"], 30000)


class DroppedRecordsTests(ScenarioTestCase):
    """Lost events or log records from the plugin rings are tracked and fail checks as no data (Rule 7)."""

    def test_runner_pull_accumulates_dropped_events_and_logs(self):
        event_pages = [
            ([{"seq": 5 + i, "t": 1.0, "kind": "k", "data": {}} for i in range(500)], 504, 4),
            ([{"seq": 505, "t": 2.0, "kind": "k", "data": {}}], 505, 0),
            ([{"seq": 510, "t": 3.0, "kind": "k", "data": {}}], 510, 4),
        ]
        log_pages = [
            ([{"seq": 3, "t": 1.0, "level": "info", "source": "s", "text": "a", "repeat": 1}], 3, 2, {}),
            ([{"seq": 8, "t": 2.0, "level": "info", "source": "s", "text": "b", "repeat": 1}], 8, 5, {}),
        ]

        class FakeApi:
            def events(self, after=0, limit=500):
                return event_pages.pop(0)

            def logs(self, after=0, limit=500):
                return log_pages.pop(0)

        handle = FakeHandle("r1", self.tmp, FakeApi(), "L1")
        runner = steps.Runner(handle)
        runner.pull()
        self.assertEqual((runner.events_dropped, runner.logs_dropped), (4, 2))
        runner.pull()
        self.assertEqual((runner.events_dropped, runner.logs_dropped), (8, 7))

    def test_overwritten_events_fail_max_zero_as_no_data(self):
        text = BASE + """
steps:
  - tap: special
checks:
  all:
    - event: {kind: run.gameover, max: 0}
"""
        def setup(game, variant):
            game.event_ring = 2
            real = game.on_call["act"]

            def act(args):
                game.push_event("run.gameover", {})
                for i in range(4):
                    game.push_event("damage.summary", {"n": i})
                return real(args)
            game.on_call["act"] = act
        self.setup_game = setup
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        v = rs["variants"][0]
        self.assertGreater(v["events_dropped"], 0)
        row = next(r for r in rs["rows"]["mod-on"] if r["kind"] == "event")
        self.assertEqual(row["status"], "FAIL")
        self.assertRegex(row["evidence"][0], r"^no data: \d+ events? (?:was|were) dropped by the game$")
        self.assertEqual(rs["verdicts"]["mod-on"], "FAIL")

    def test_overwritten_logs_fail_log_and_no_new_errors_as_no_data(self):
        text = BASE + """
steps:
  - tap: special
checks:
  all:
    - log: {level: error, max: 0}
    - no_new_errors: {}
"""
        def setup(game, variant):
            game.log_ring = 2
            game.push_log({"text": "Loading [Some Mod 1.0.0]", "source": "BepInEx", "startup": True})
            real = game.on_call["act"]

            def act(args):
                game.push_log({"text": "boom", "level": "error"})
                for i in range(4):
                    game.push_log({"text": "noise %d" % i, "level": "info"})
                return real(args)
            game.on_call["act"] = act
        self.setup_game = setup
        rs = scenario.run(self.P, self.load(text), variants=["mod-on"])
        v = rs["variants"][0]
        self.assertGreater(v["logs_dropped"], 0)
        for kind in ("log", "no_new_errors"):
            row = next(r for r in rs["rows"]["mod-on"] if r["kind"] == kind)
            self.assertEqual(row["status"], "FAIL", kind)
            self.assertRegex(row["evidence"][0], r"^no data: \d+ log records? (?:was|were) dropped by the game$", kind)
        self.assertEqual(rs["verdicts"]["mod-on"], "FAIL")
