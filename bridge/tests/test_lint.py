"""What `rp scenario check` finds before a launch (issue 88): words the game or a check doesn't know, each with the
nearest right one, and names that nothing in the file makes. One test compares the tables with the plugin's source."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from runpilot import catalog, lint, scenario, steps

ROOT = Path(__file__).resolve().parents[2]
BASE = """
name: demo
profile: {name: demo, kind: minimal, source: Default}
run: %(run)s
watch: {projectiles: [Flower], states: [EntityStates.Commando.FirePistol2]}
steps:
  - spawn: {as: group-a, master: LemurianMaster, count: 2}
  - mark: start
  - sample: {targets: group-a, fields: [hp], every_s: 0.25, for_s: 1}
  - {call: {command: game.status}, id: look-up}
  - %(step)s
checks:
  all:
    - saves_unchanged: {}
    - %(check)s
"""
RUN = "{survivor: CommandoBody, seed: 1, stage: golemplains}"


class LintTestCase(unittest.TestCase):
    def load(self, step="tap: primary", check="single_player: {}", run=RUN):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.yaml"
            path.write_text(BASE % {"run": run, "step": step, "check": check}, encoding="utf-8")
            return scenario.Scenario.load(path)

    def refused(self, *words, **file):
        with self.assertRaises(scenario.ScenarioError) as e:
            self.load(**file)
        for word in words:
            self.assertIn(word, str(e.exception))


class Checks(LintTestCase):
    def test_an_op_that_does_not_exist(self):
        self.refused("checks.all 2 (state)", "equal", "did you mean eq?",
                     check="state: {path: manifest.seed, op: equal, value: 1}")
        self.refused("value", check="state: {path: manifest.seed, op: eq}")

    def test_a_key_no_check_has(self):
        self.refused("contain", "did you mean contains?", check="log: {contain: x}")
        self.refused("mach", "did you mean match?", check="event: {kind: chat, mach: {text: x}}")
        self.refused("exept", "did you mean except?", check="no_new_errors: {exept: [x]}")
        self.refused("guild", "did you mean guid?", check="plugin_loaded: {guild: a.b}")
        self.refused("after", "takes no arguments", check="saves_unchanged: {after: start}")

    def test_the_values_of_a_log_check(self):
        self.refused("level", "did you mean error?", check="log: {text: x, level: eror}")
        self.refused("phase", "startup", check="log: {text: x, phase: start-up}")
        self.refused("pattern", check="log: {pattern: '(x'}")
        self.refused("min", "max", check="log: {text: x, min: 3, max: 1}")
        self.refused("min", check="log: {text: x, min: one}")
        self.refused("after", "startup", check="log: {text: x, phase: startup, after: start}")

    def test_after_names_a_mark_that_a_step_makes(self):
        self.refused("after", "strat", "did you mean start?", check="log: {text: x, after: strat}")
        self.refused("after", "strat", check="event: {kind: chat, after: strat}")
        self.load(check="event: {kind: chat, after: start, within_s: 3, max: 0}")

    def test_a_state_path_that_nothing_fills(self):
        self.refused("manifst", "did you mean manifest?", check="state: {path: manifst.seed, op: eq, value: 1}")
        self.refused("look-upp", "did you mean look-up?", check="state: {path: results.look-upp.scene, op: eq, value: x}")
        self.refused("tap", check="state: {path: results.tap.ok, op: eq, value: true}")       # a tap keeps no result
        self.refused("mian", "did you mean main?", check="state: {path: phases.mian.status, op: eq, value: passed}")
        self.load(check="state: {path: results.look-up.scene, op: eq, value: x}")


class Events(LintTestCase):
    def test_an_event_that_does_not_exist(self):
        self.refused("character.deth", "did you mean character.death?", check="event: {kind: character.deth}")
        self.refused("did you mean player.respawned?", step="wait_for: {event: player.respawn, timeout_s: 3}")
        self.refused("did you mean teleporter.state?",
                     step="autopilot: {until: {event: teleporter.stat}, timeout_s: 60}")

    def test_a_field_the_event_does_not_have(self):
        self.refused("victm", "did you mean victim?", check="event: {kind: character.death, match: {victm: GolemBody}}")
        self.refused("did you mean state?", step="wait_for: {event: state.entered, stat: FirePistol2, timeout_s: 3}")
        self.refused("did you mean state?",
                     step="act: [{wait_for: {event: teleporter.state, match: {stat: charged}, timeout_s: 3}}]")

    def test_an_event_that_only_a_watched_name_raises(self):
        self.refused("FireFlower", "watch.projectiles",
                     check="event: {kind: projectile.spawned, match: {prefab: FireFlower}, max: 0}")
        self.refused("watch.states", step="wait_for: {event: state.entered, state: FireShotgun, timeout_s: 3}")
        self.load(step="wait_for: {event: state.entered, state: FirePistol2, timeout_s: 3}")
        self.load(step="call: {command: events.watch, args: {states: [FireShotgun]}}",
                  check="event: {kind: state.entered, match: {state: EntityStates.Commando.FireShotgun}}")


class Commands(LintTestCase):
    def test_a_command_that_does_not_exist(self):
        self.refused("did you mean enemies.kill_all?", step="call: {command: enemies.killall}")

    def test_a_command_s_arguments(self):
        self.refused("forse", "did you mean force?", step="call: {command: enemies.kill_all, args: {forse: true}}")
        self.refused("amount", step="call: {command: money.set}")
        self.refused("amount", "whole number", step="call: {command: money.set, args: {amount: lots}}")
        self.refused("combat", "quotes", step="call: {command: director.set, args: {combat: off}}")
        self.refused("did you mean after_boss?", step="call: {command: director.set, args: {charge: afterboss}}")
        self.refused("timeouts", step="call: {command: game.status, timeouts: 3}")
        self.load(step="call: {command: director.set, args: {combat: 'off'}, timeout_s: 3}")

    def test_the_run_s_own_arguments(self):
        self.refused("run", "sead", "did you mean seed?", run="{survivor: CommandoBody, sead: 1, stage: golemplains}")
        self.refused("run", "god", "buddha", run=RUN[:-1] + ", god: budha}")


class Steps(LintTestCase):
    def test_a_key_the_step_does_not_have(self):
        self.refused("phase main step 5 (teleport)", "did you mean yaw?", step="teleport: {pos: [1, 2, 3], yaww: 0}")
        self.refused("did you mean braindead?", step="spawn: {master: GolemMaster, brandead: true}")
        self.refused("did you mean wait_ready?", step="respawn: {waitready: false}")
        self.refused("did you mean hud?", step="capture: {name: a, hudd: true}")
        self.refused("did you mean count?", step="give: {item: Hoof, cont: 2}")

    def test_buttons_slots_modes_and_fields(self):
        self.refused("did you mean special?", step="tap: specail")
        self.refused("did you mean primary?", step="hold: {btn: primry, for_s: 1}")
        self.refused("did you mean master?", step="god: mastr")
        self.refused("did you mean utility?", step="wait_for: {skill_ready: utilty, timeout_s: 3}")
        self.refused("did you mean hpFrac?", step="sample: {targets: player, fields: [hpfrac], every_s: 1, for_s: 1}")
        self.load(step="tap: M1")                                        # the game knows other names for a button
        self.load(step="sample: {targets: player, fields: [buffs.bdOnFire], every_s: 1, for_s: 1}")

    def test_the_values_of_a_condition(self):
        self.refused("grounded", step="wait_for: {grounded: yep}")
        self.refused("did you mean secondary?", step="wait_for: {can_cast: secundary}")
        self.refused("near", step="wait_for: {near: {to: player}}")

    def test_the_steps_of_an_act(self):
        self.refused("did you mean move_to?", step="act: [{moveto: {target: teleporter}}]")
        self.refused("did you mean timeout_s?", step="act: [{interact: {target: teleporter}, timeout: 5}]")
        self.refused("did you mean target?", step="act: [{look: {targt: enemy}}]")
        self.refused("within_m", step="act: [{tap: jump, within_m: 2}]")
        self.load(step="act: [{release: all}, {key_item_cycle: 1}, {choose: {index: 0}}, {wait: {s: 1}}]")

    def test_a_group_that_no_step_before_it_spawns(self):
        self.refused("group-b", "did you mean group-a?", step="look: {at: group-b.center}")
        self.refused("group-b", step="sample: {targets: [player, group-b], fields: [hp], every_s: 1, for_s: 1}")
        self.refused("group-b", step="wait_for: {who: group-b, count: 0}")
        self.refused("group-b", step="assert_near: {of: last_projectile, targets: group-b, max_m: 3}")
        for fine in ("look: {at: group-a.center}", "look: {at: GolemBody}", "wait_for: {who: enemies, count: 0}",
                     "wait_for: {near: {to: pickup, m: 3}}", "wait_for: {who: golembody, count: 0}"):
            self.load(step=fine)


class Reviewed(LintTestCase):
    """What the review of the first version found."""

    def test_route_evidence_can_be_checked_by_scenario(self):
        self.load(check="event: {kind: autopilot.waypointRejected, match: {rise: 85, jumpLimit: 8}}")
        self.load(check="event: {kind: autopilot.ledge, match: {fallback: false, waypoint: [1, 2, 3]}}")
        self.load(check="event: {kind: autopilot.link, match: {phase: landed, interrupted: true, extra: true}}")
        self.load(check="event: {kind: autopilot.slide, match: {phase: landed, jumped: true}}")
        self.load(check="event: {kind: autopilot.shelfRoute, match: {rise: 1, distance: 60, finished: true}}")
        self.load(check="event: {kind: autopilot.novaImpact, match: {shelterCells: 2, beforeImpact: 1}}")
        self.load(check="event: {kind: autopilot.novaFooting, match: {action: Hold, distance: 25}}")
        self.load(check="event: {kind: autopilot.assault, match: {phase: dash}}")
        self.load(check="event: {kind: autopilot.fall, match: {jumpSource: link, expectedY: -140, fallId: 1}}")
        self.load(check="event: {kind: autopilot.landed, match: {displaced: false, fallId: 1}}")
        self.load(check="event: {kind: autopilot.where, match: {lastLanding: 1}}")
        self.load(check="event: {kind: autopilot.relocation, match: {mapZone: true, relocationId: 1}}")
        self.load(check="event: {kind: autopilot.flight, match: {ballistaAtS: 0, blinkAtS: 1, fallId: 1, displaced: false}}")
        self.load(check="event: {kind: autopilot.fall, match: {ballistaAtS: 0, blinkAtS: 1}}")
        self.load(check="event: {kind: autopilot.ballista, match: {decision: Drop}}")
        self.load(check="event: {kind: autopilot.shelfRoute, match: {climbing: true, gain: 2}}")
        self.load(check="event: {kind: autopilot.where, match: {lastRelocation: 1}}")

    def test_the_watcher_s_own_events_are_for_checks_only(self):
        self.assertEqual(set(catalog.WATCHER_EVENTS), set(scenario.WATCH_KINDS))
        self.load(check="event: {kind: harness.focus_stolen, max: 0}")
        self.load(check="event: {kind: harness.cursor_clipped, match: {ownership: ambiguous}, max: 0}")
        for kind in ("harness.focus_stolen", "harness.focus_returned"):
            self.load(check="event: {kind: %s, match: {elapsedMs: 4200}}" % kind)
        self.load(check="event: {kind: harness.cursor_released, match: {afterExit: true}, max: 0}")
        self.refused("harness.focus_stolen", step="wait_for: {event: harness.focus_stolen, timeout_s: 1}")

    def test_a_nested_state_type(self):
        self.load(step="call: {command: events.watch, args: {states: [Inner]}}",
                  check="event: {kind: state.entered, match: {state: Outer+Inner}}")
        self.refused("Inner", "did you mean Outer+Inner?", step="call: {command: events.watch, args: {states: [A.Outer+Inner]}}",
                     check="event: {kind: state.entered, match: {state: Inner}}")

    def test_a_watch_that_is_no_list(self):
        for wrong in ("5", "Flower", "[5]", "true"):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "demo.yaml"
                path.write_text((BASE % {"run": RUN, "step": "tap: jump", "check": "single_player: {}"}).replace(
                    "[Flower]", wrong), encoding="utf-8")
                with self.assertRaisesRegex(scenario.ScenarioError, "watch: projectiles is a list of texts"):
                    scenario.Scenario.load(path)

    def test_the_game_s_own_waits_need_a_state_s_full_name(self):
        for at in ("act: [{wait_for: {event: state.entered, match: {state: %s}, timeout_s: 3}}]",
                   "autopilot: {timeout_s: 60, until: {event: state.entered, match: {state: %s}}}"):
            self.refused("full name", step=at % "FirePistol2")
            self.load(step=at % "EntityStates.Commando.FirePistol2")

    def test_assert_near_knows_only_the_groups_of_spawn_steps(self):
        self.load(step="assert_near: {of: last_projectile, targets: group-a, max_m: 5}")
        for wrong in ("enemies", "LemurianBody"):
            self.refused(wrong, "spawn step", step="assert_near: {of: last_projectile, targets: %s, max_m: 5}" % wrong)

    def test_the_values_inside_an_act_step(self):
        for wrong in ("choose: {index: one}", "move: {x: '1'}", "wait: {s: '1'}", "key_item_cycle: next", "move_to: {}",
                      "interact: {}", "look: {}", "wait: {}", "choose: {}", "wait_for: {who: enemies}",
                      "wait_for: {alive: null}", "wait: {s: 1, ticks: 2}"):
            with self.subTest(wrong):
                self.refused("act step 1", step="act: [{%s}]" % wrong)
        self.refused("condition", step="call: {command: state.wait, args: {who: enemies}}")

    def test_the_values_of_until_and_loadout(self):
        self.refused("stage", "whole number", step="autopilot: {timeout_s: 60, until: {stage: two}}")
        self.refused("loadout", run=RUN[:-1] + ", loadout: {special: 2}}")

    def test_a_teleport_takes_a_group_and_not_its_center(self):
        self.load(step="teleport: {target: group-a}")
        self.load(step="teleport: {target: teleporter}")
        for step in ("teleport: {target: group-a.center}",
                     "call: {command: player.teleport, args: {target: group-a.center}}"):
            self.refused("give the group, group-a", step=step)
        self.refused("it takes teleporter or a spawn group", step="teleport: {target: player}")

    def test_a_look_takes_a_group_s_center_and_not_the_group(self):
        for step in ("look: {at: group-a}", "act: [{look: {target: group-a}}]",
                     "call: {command: look.at, args: {target: group-a}}"):
            self.refused("give group-a.center", step=step)

    def test_a_target_word_where_it_does_not_apply(self):
        for wrong in ("look: {at: enemies}", "look: {at: player}", "wait_for: {who: enemy, count: 0}",
                      "sample: {targets: enemy, fields: [hp], every_s: 1, for_s: 1}",
                      "sample: {targets: group-a.center, fields: [hp], every_s: 1, for_s: 1}"):
            with self.subTest(wrong):
                self.refused("target", step=wrong)
        for fine in ("look: {at: enemy}", "look: {at: golembodyinvincible}", "wait_for: {near: {to: enemies, m: 3}}",
                     "give: {item: Syringe, to: player}"):
            self.load(step=fine)


class CollectLint(unittest.TestCase):
    def load(self, extra=""):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.yaml"
            path.write_text(BASE % {"run": RUN, "step": "tap: primary", "check": "single_player: {}"} + extra,
                            encoding="utf-8")
            return scenario.Scenario.load(path)

    def test_valid_collect_patterns(self):
        self.assertEqual(self.load().collect, [])
        self.assertEqual(self.load("collect: []\n").collect, [])
        sc = self.load("collect:\n"
                       "  - BepInEx/WildbornSpike/trace-*.jsonl\n"
                       "  - BepInEx\\WildbornSpike\\**\\*.log\n"
                       "  - BepInEx/a..b.txt\n"
                       "  - BepInEx/WildbornSpike/trace-*.jsonl\n")
        self.assertEqual(sc.collect, [
            "BepInEx/WildbornSpike/trace-*.jsonl",
            "BepInEx/WildbornSpike/**/*.log",
            "BepInEx/a..b.txt",
        ])

    def test_invalid_collect_types_rejected(self):
        for bad in ("BepInEx/trace.log", "5", "false", "true", "{a: b}", "[5]", "[null]", "['']", "['   ']"):
            with self.subTest(bad=bad), self.assertRaisesRegex(scenario.ScenarioError, "collect:"):
                self.load("collect: %s\n" % bad)

    def test_collect_rejects_traversal_and_unsafe_paths(self):
        bad_patterns = (
            "../outside.log",
            "..\\outside.log",
            "BepInEx/../../outside.log",
            "BepInEx/..",
            "./BepInEx/trace.log",
            ".",
            "BepInEx//trace.log",
            "BepInEx/WildbornSpike/",
            "BepInEx\\WildbornSpike\\",
            "/etc/passwd",
            "\\BepInEx\\trace.log",
            "C:\\Windows\\win.ini",
            "C:foo.log",
            "\\\\server\\share\\file.log",
            "BepInEx/trace.log:stream",
            "BepInEx/bad<name>.log",
            "BepInEx/bad|name.log",
            'BepInEx/bad"name.log',
            "BepInEx/bad\x07name.log",
        )
        for pat in bad_patterns:
            with self.subTest(pat=pat), self.assertRaisesRegex(scenario.ScenarioError, "collect:"):
                self.load("collect: [%s]\n" % json.dumps(pat))
        with self.assertRaises(lint.Wrong):
            lint.collect(["BepInEx/bad\x00name.log"])


class NoFalseAlarm(unittest.TestCase):
    def test_every_scenario_of_the_repo_is_valid(self):
        files = sorted((ROOT / "scenarios").glob("*.yaml"))
        self.assertTrue(files)
        for path in files:
            with self.subTest(path.name):
                scenario.Scenario.load(path)


def _source(path):
    return path.read_text(encoding="utf-8-sig")


def _inside(text, at):
    """The text from at to the bracket that closes the one before it."""
    depth, i = 1, at
    while depth:
        depth += {"(": 1, "{": 1, ")": -1, "}": -1}.get(text[i], 0)
        i += 1
    return text[at:i - 1]


class LikeThePlugin(unittest.TestCase):
    """The tables are a copy, so that a check needs no game. This keeps the copy right."""

    def test_the_commands(self):
        found, spec = {}, r'new ArgSpec \{ Name = "(\w+)", Type = "([^"]+)"([^}]*)\}|\bA\("(\w+)", "([^"]+)"(, true)?'
        for path in sorted((ROOT / "plugin/RunPilot/Cmd").glob("*.cs")):
            text = _source(path)
            starts = list(re.finditer(r'(?:new CommandDescriptor\s*\{\s*Name = |\bAdd\()"([a-z_.]+)"', text))
            for m, after in zip(starts, starts[1:] + [None]):
                args = {}
                for a in re.finditer(spec, text[m.end():after.start() if after else len(text)]):
                    name, kind = a[1] or a[4], (a[2] or a[5]).replace("boolean", "bool")
                    args[name] = (kind, bool(a[6]) or "Required = true" in (a[3] or ""))
                found[m[1]] = args
        until = _source(ROOT / "plugin/RunPilot.Core/UntilSpec.cs")
        waits = dict.fromkeys(re.findall(r'"(\w+)"', re.search(r"Flags = \{(.*?)\}", until)[1]), ("bool", False))
        waits.update({a[1]: (a[2], False) for a in re.finditer(spec, until) if a[1]})
        found["state.wait"] = waits
        self.assertEqual(found, {name: {a: s[:2] for a, s in args.items()} for name, args in catalog.COMMANDS.items()})

    def test_the_events(self):
        found = {}
        for path in sorted((ROOT / "plugin/RunPilot").rglob("*.cs")):
            text = _source(path)
            for m in re.finditer(r"\bEvents\.Emit\(|(?<![\w.])Emit\(", text):
                body = re.sub(r"BeginObject\(\).*?EndObject\(\)", "", _inside(text, m.end()), flags=re.DOTALL)
                kind = re.match(r'\s*"([A-Za-z_.]+)"', body)
                if kind:
                    found.setdefault(kind[1], set()).update(re.findall(r'\bName\("(\w+)"\)', body))
        self.assertGreater(len(found), 40)
        for kind, fields in found.items():
            with self.subTest(kind):
                self.assertIn(kind, catalog.EVENTS)
                self.assertLessEqual(fields, set(catalog.EVENTS[kind]))
        self.assertLessEqual({"autopilot.crossing", "autopilot.evadeChance", "autopilot.shotOutcome"}, set(found))
        self.assertNotIn("autopilot.evade", {*found, *catalog.EVENTS}, "it means a jump was asked for, and none is")

    def test_the_lists(self):
        core = ROOT / "plugin/RunPilot.Core"

        def words(name, what):
            return tuple(re.findall(r'"(\w+)"', re.search(what + r" = \{(.*?)\}", _source(core / name), re.DOTALL)[1]))

        self.assertEqual(tuple(catalog.ACT_STEPS), words("ActSteps.cs", "Kinds"))
        self.assertEqual(catalog.SAMPLE_FIELDS, words("SampleSpec.cs", "PlainFields"))
        self.assertEqual(catalog.LEVELS, words("LogStore.cs", "Levels"))
        self.assertEqual(catalog.SLOTS, words("RunSpec.cs", "Slots"))
        self.assertEqual(catalog.GOD, words("RunSpec.cs", "GodModes"))
        self.assertEqual(catalog.TEAMS, words("SpawnSpec.cs", "Teams"))
        self.assertEqual(set(catalog.BUTTONS), set(re.findall(r'\["(\w+)"\] = Btn', _source(core / "Buttons.cs"))))


if __name__ == "__main__":
    unittest.main()
