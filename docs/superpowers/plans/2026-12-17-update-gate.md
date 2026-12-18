# Update Gate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `rp gate run` plays the whole mod pack in the lab with and without the waiting updates, and says which updates are clear to install, which to hold and which it couldn't test.

**Architecture:** A lab profile can take named packages from a second mod-manager profile, so both sides are the same pack except for the updates. A pure module turns each played game into a ledger row and compares rows by log signature; a runner builds the profile, plays the launches and searches for the culprit; a page shows the result. Rows outlive the run folders and stand in for later launches.

**Tech Stack:** Python 3 stdlib and PyYAML in `bridge/`, unittest. No plugin change and no new dependency.

**Spec:** `docs/superpowers/specs/2026-12-17-update-gate-design.md`

## Global Constraints

The ten rules in `CLAUDE.md` bind. The ones this work leans on:

- "Saves, Steam Cloud files, game config, run history, display settings and mod-manager profiles are read-only. New file writes go under the lab folder or a run's folder." Both mod-manager profiles are only read, and every write goes through `config.assert_writable`.
- "Don't weaken, skip or add a way around a pre-flight check, the lab lock, a held run or the save check after a stop."
- "A check never passes or skips because its evidence is absent." A gate with data missing says `not tested`, never `clear`.
- "No user name, Steam id, persona, profile name, machine path or run token in code, tests, logs, reports, docs or commit text." `python -B -I tools/redact_check.py --staged` says `0 hits` before each commit. Text shown on the page goes through `redact.text`.
- "No new dependency without a reason in the PR." "A trap worth remembering gets a line in `docs/gotchas.md`."
- Python runs as `python -B -I`. Some bridge tests: `python -B -I tools/bridge_tests.py test_gate test_profiles`. Everything: `powershell -NoProfile -File tools/run_tests.ps1`, which ends `All suites passed`.
- Live steps start the game. They need the owner's yes, a free lab (`rp status`), and a save line that reads `Your saves and settings didn't change` after every stop. If it doesn't, stop and tell the owner.
- Nothing is pushed and no PR is opened without the owner's yes.

Values the spec fixes: 2 runs a side, a third "after" run when an error showed once, 180 game seconds of play, 10 seconds for a start-up search, louder at 10 times and 100 lines, at most 8 search launches, exit codes 0 clear, 1 hold, 3 held run, 4 not tested.

## Review Focus

What the spec implies and no other task test would catch, most likely first. Each has its test in the task named.

1. **The new version of an update may write outside the profile, so the lab turns it off on the "after" side only.** Expected: that update is `not tested`, it is taken out, and the others are still judged. (Task 5: `test_an_update_the_lab_turns_off_is_taken_out_and_the_rest_goes_on`)
2. **The main profile changes while the gate runs,** because a mod was installed meanwhile, or pre-flight refuses the launches for another reason. Expected: `not tested`. It must never read as "the pack doesn't start with these updates". (Task 5: `test_a_main_profile_that_changes_half_way_is_not_tested`, `test_two_refused_launches_are_not_a_pack_that_does_not_start`)
3. **The gate is stopped half way,** by Ctrl+C or a restart. Expected: the next call plays only what is missing. (Task 5: `test_a_second_call_goes_on_where_the_first_stopped`)
4. **The updates profile's name is misspelt or it doesn't exist.** Expected: a refusal that lists the profiles there are, before anything is built. (Task 5: `test_an_unknown_updates_profile_names_the_ones_there_are`)
5. **A library and forty mods that list it are updated at once.** Expected: they stay separate unless a mod needs the new library, or the search could never narrow anything. (Task 4: `test_an_update_that_lists_an_older_dependency_stays_apart`)

## Files

| File | Responsibility |
|---|---|
| `scenarios/pack-boot.yaml` (new) | The whole pack, started and played for three minutes: the proof of Task 1 |
| `bridge/runpilot/profiles.py`, `scenario.py`, `ready.py` | `take`: packages from a second mod-manager profile |
| `bridge/runpilot/rounds.py` | A failed launch keeps the stop record of a game that came up |
| `bridge/runpilot/gate.py` (new) | Pure: rows, ledger, comparison, verdict, what changed, the search. Launches nothing |
| `bridge/runpilot/gate_run.py` (new) | The scenario, the launches, the order of work |
| `bridge/runpilot/gate_report.py` (new) | The lines for the console and the page |
| `bridge/runpilot/cli.py` | `rp gate plan`, `run`, `last`, `game`, `ignore` |
| `bridge/tests/test_gate.py`, `test_gate_run.py`, `test_gate_report.py` (new) | Their tests |

---

### Task 1: Prove that the whole pack starts in the lab (live)

Everything else rests on this, so it comes first and can end the plan. It needs about 4 GB of free disk and three launches of the whole pack.

**Files:**
- Create: `scenarios/pack-boot.yaml`
- Modify: `docs/gotchas.md`, the spec's table

- [ ] **Step 1: Write the scenario**

```yaml
# Does the whole pack start in the lab, and how much do its errors differ between equal runs?
name: pack-boot
profile: {name: gate, kind: mirror, source: Default}
fresh: true
# The run starts in the bazaar on purpose: a pack can have a mod that sends every new run there (StartInBazaar), and
# run.start refuses a run that isn't on the stage it asked for. stage.set then goes to the same stage in every pack.
run: {survivor: CommandoBody, seed: 7, stage: bazaar, pod: false, difficulty: Easy, level: L0, god: master}
phases:
  play:
    - call: {command: stage.set, args: {scene: golemplains}}
    - wait: {seconds: 2}
    - mark: start
    - autopilot: {until: {seconds: 180}, loot: near, speed: 1, timeout_s: 600}
checks:
  all:
    - saves_unchanged: {}
    - single_player: {}
    - pc_untouched: {}
```

- [ ] **Step 2: Check it.** Run: `python -B -I bridge/rp.py scenario check scenarios/pack-boot.yaml`. Expected: `valid: 1 variants, 1 phases, 3 checks`.
- [ ] **Step 3: LIVE, with the owner's yes.** Run in the background: `python -B -I bridge/rp.py scenario run scenarios/pack-boot.yaml --times 3`. The first start also builds MMHOOK and has 600 s to say hello; the next two have 240 s.
- [ ] **Step 4: Read the three `results.json` files** and note for each: seconds to the title and in all, `logs_dropped`, `game.privateMb` and `game.freeMb`, whether phase `play` is `ok`, the packages in the marker's `toggles`, and how many error signatures came at start and in play. Count the signatures of run 3 that neither run 1 nor run 2 had.
- [ ] **Step 5: Decide, and write the numbers into the spec's table**

| Seen | Then |
|---|---|
| 2 of 3 runs or more played to the end, `logs_dropped` 0, saves unchanged | Go on with Task 2 |
| `logs_dropped` above 0 | Set `PLAY_S` in Task 3 to the longest time that drops nothing, 60 at least. Below that, stop |
| Run 3 has more than 5 error signatures in play that runs 1 and 2 lack | Set `RUNS` in Task 3 to 3, and say in the spec what that costs |
| The title comes up and `run.start` or `stage.set` fails | Stop. Find the mod in the files, fix the setup steps (never the checks), and ask the owner before the next launches |
| `the game didn't say hello within 240 s` | Stop. A longer limit for large profiles is a change to `launcher.py` with its own test and the owner's yes |
| Fewer than 2 runs reach the title for any other reason | Stop. Report what stands in the way. Try no more than these 3 launches |

- [ ] **Step 6: Commit** the scenario, the spec's numbers and a gotcha line with the pack's start time: "Scenario: the whole pack in the lab"

**Result, 2026-12-17:** six launches. The first three met the bazaar mod; after the change in the setup steps the next three played to the end, dropped nothing and left the saves alone, with no new error in play. Go on with Task 2. Steps 7 and 8 come from what the autopilot did in them, and have to be done before Task 5.

- [ ] **Step 7: LIVE, one launch, with the owner's yes: why the autopilot stays in a corner.** `autopilot.where` said `reachable: false` in more than half of its rows, and nothing was bought. Play the same run and phase on the small `smoke` profile. If the bot is stuck there too, the cause is the place the run starts at after the bazaar, not the pack.
- [ ] **Step 8: Fix it in the setup steps** (another seed or stage), or in the autopilot with its own test and pull request when the pack is the cause. Done when a run of the pack walks 400 m or more and gets 2 items or more in 180 s. Until then no gate says `clear`.

**Result, 2026-12-17:** on a small profile the bot walked 348 to 400 m in 75 s from five different starts. The pack starts in a corner that the same seed doesn't give a small profile, so the setup now teleports to a fixed spot. Whether the pack walks 400 m from there is still to be seen.

### Task 2: A mirror can take packages from another profile

**Files:**
- Modify: `bridge/runpilot/profiles.py` (`create`, `_fill`, `_source_drift`), `bridge/runpilot/scenario.py` (`PROFILE_KEYS`, `_profile`), `bridge/runpilot/ready.py` (`_profile_job`, `_differences`, `_asked`), `bridge/tests/fixtures.py`
- Test: `bridge/tests/test_profiles.py`, `bridge/tests/test_ready.py`

**Interfaces:**
- Produces:
  - `profiles.create(..., check_only=False, take=None)`, with `take = {"from": str, "packages": [str]}`.
  - The marker's `"take": {"from": str, "packages": {name: version}}`, absent without one. `marker["packages"]` has the taken versions.
  - `profiles.own_folder(profile_dir, name) -> bool`: the package has a folder under `plugins`, `patchers`, `monomod` or `core`.
  - A scenario's `profile.take` with the same two keys. `_profile` returns the key only when the file has it, so no other scenario's run kind changes, and `ready` passes `take` to `create` only then.
  - `fixtures.set_version(profile_dir, name, version)`: rewrites one `mods.yml` entry.
  - `fixtures.make_updates_profile(paths, bumps, name="Updates") -> Path`: a copy of `Default` without its unlisted folders, where each package in `bumps` (`{name: version}`) has that version and one more `b"\0"` at the end of each DLL.

- [ ] **Step 1: Write the failing tests** in `test_profiles.py`:

```python
SCEPTER = "amogus_lovers-StandaloneAncientScepter"

class TakeTests(ProfilesTestCase):
    def setUp(self):
        super().setUp()
        self.next = fixtures.make_updates_profile(self.P, {SCEPTER: "1.1.39", "RiskofThunder-R2API_Core": "5.1.6"})

    def taken(self, *names, **kw):
        return self.mirror("gate", take={"from": "Updates", "packages": [*names]}, **kw)

    def test_only_the_named_package_comes_from_the_other_profile(self):
        marker = self.taken(SCEPTER)
        rel = Path("plugins", SCEPTER, "AncientScepter.dll")
        self.assertEqual((self.bx("gate") / rel).read_bytes(), (self.next / "BepInEx" / rel).read_bytes())
        self.assertEqual(marker["packages"][SCEPTER], "1.1.39")
        self.assertEqual(marker["packages"]["RiskofThunder-R2API_Core"], "5.1.5")
        self.assertEqual(marker["take"], {"from": "Updates", "packages": {SCEPTER: "1.1.39"}})
        self.assertIn("Mentalize-SomePatch", marker["unlisted"])
        self.assertEqual(self.verify("gate"), (True, []))

    def test_a_taken_package_is_held_against_the_profile_it_came_from(self):
        self.taken(SCEPTER)
        fixtures.set_version(self.src, SCEPTER, "1.1.40")          # the main profile's own copy isn't in there
        self.assertEqual(self.verify("gate"), (True, []))
        fixtures.set_version(self.next, SCEPTER, "1.1.41")
        self.assertEqual(self.verify("gate")[1], ["source profile changed: %s 1.1.39 %s 1.1.41" % (SCEPTER, profiles.ARROW)])

    def test_what_cannot_be_taken_is_refused_before_anything_is_made(self):
        for take, kind, why in (
                ({"from": "Updates", "packages": ["No-Such"]}, "mirror", "not in Updates: No-Such"),
                ({"from": "Updates", "packages": ["Fake-Disabled"]}, "mirror", "disabled in Updates: Fake-Disabled"),
                ({"from": "Updates", "packages": ["bbepis-BepInExPack"]}, "mirror", "no folder of its own"),
                ({"from": "default", "packages": [SCEPTER]}, "mirror", "another profile than the source"),
                ({"from": "Updates", "packages": [SCEPTER]}, "minimal", "only a mirror")):
            with self.subTest(why), self.assertRaisesRegex(profiles.ProfileError, why):
                self.create("gate", kind, [SCEPTER] if kind == "minimal" else (), take=take)
        self.assert_no_profiles()
```

- [ ] **Step 2: Add to `test_ready.py`** `test_a_profile_with_other_taken_packages_is_rebuilt` (a mirror scenario whose `take` goes from one package to two: `self.did == ["create"]` and the marker names both), `test_the_same_take_is_left_alone` (`self.did == []`) and `test_take_needs_from_and_packages` (`take: {from: Updates}` is refused with a text that has `profile.take`).
- [ ] **Step 3: Run** `python -B -I tools/bridge_tests.py test_profiles test_ready`. Expected: FAIL on the new tests (`take` isn't a known argument, and `make_updates_profile` is missing).
- [ ] **Step 4: Implement.** Plan the main profile without the taken names, then call `_plan(other, other_mods, taken, mirror=False)` and keep only the copies whose `package_of(rel)` is a taken name: that drops the other profile's BepInEx files and settings. `mods.yml` gets the other profile's entries for them. In `_source_drift`, a taken package and its files are compared with the profile in `take.from`.
- [ ] **Step 5: Run** the whole suite. Expected: `All suites passed`.
- [ ] **Step 6: Commit:** "Profiles: a mirror can take packages from a second mod-manager profile"

### Task 3: A ledger row for each played game

**Files:**
- Create: `bridge/runpilot/gate.py`, `bridge/tests/test_gate.py`
- Modify: `bridge/runpilot/rounds.py` (`_no_game`), `bridge/tests/test_rounds.py`

**Interfaces:**
- Consumes: the marker of Task 2; a variant's record as `results.json` has it.
- Produces:
  - In a failed launch's variant record: `launch_stop`, the `LaunchError`'s stop record. The key is absent when no game came up.
  - In `gate.py`: `LEDGER = "update-gate.jsonl"`, `RUNS = 2`, `PLAY_S = 180`.
  - `pack_of(marker) -> str`: sha256 over the sorted `files` items and the `toggles`. `runpilot_of(marker) -> str`: sha256 over the sorted `runpilot` items.
  - `facts(vr, marker, build, play_s, side, set_id, at) -> dict`, a row: `run, set, at, side, pack, build, runpilot, play, reached, why, dropped, boot, inplay, loaded, broken, off, packages`. `build` is the game's build id, which the caller reads from `launcher.app_state`.
    - `reached` is `refused` (no manifest and no `launch_stop`, or steam init failed), `nothing` (no manifest, but a game came up and ended), `run` (phase `play` didn't end `ok`, or no start-up log was read) or `played`. `why` says which, in words.
    - `boot` and `inplay` are `{sig: {"n", "level", "source", "plugin", "text"}}` for levels error and fatal. `boot` holds `startup_logs` and `checks.boot_logs(vr)`. A signature in both counts as `boot`. `n` adds up `repeat`. `text` is the first line, cut at 200 characters. A record without `sig` gets `"raw:"` and its first line.
    - `broken` is the sorted package names of the plugins that `checks._broken_starts` gives as `couldn't start`. It names a plugin by GUID, or by the name and version the loader writes; `hello.plugins[]` has both, with the package in `file`. The game lists such a plugin like any other, so `loaded` is the sorted package names in `hello.plugins[].file` (`plugins\<package>\...`) without those in `broken`. `off` is the sorted package names in the marker's `toggles`.
  - `complete(row) -> bool`: `reached == "played"` and `dropped == 0`.
  - `key(row) -> tuple`: `(pack, build, runpilot, play)`.
  - `rows(paths) -> list[dict]` oldest first, one per run; `record(paths, row)`; `stand_ins(found, wanted_key, want=RUNS) -> list[dict]`: the newest complete rows with that key, `want` at most. The caller plays what is missing.

- [ ] **Step 1: Write the failing tests.** `variant(**over)` in the test file builds a played variant with one error at start (`sig` `aa`), one in play (`bb`, `repeat` 3) and two plugins.

```python
class FactsTests(unittest.TestCase):
    def facts(self, **over):
        return gate.facts(variant(**over), MARKER, "27247517", 180, "before", "set1", "2026-12-17T01:00:00-05:00")

    def test_a_played_game(self):
        row = self.facts()
        self.assertEqual((row["reached"], row["dropped"], row["build"], row["play"]), ("played", 0, "27247517", 180))
        self.assertEqual({s: r["n"] for s, r in row["boot"].items()}, {"aa": 1})
        self.assertEqual({s: r["n"] for s, r in row["inplay"].items()}, {"bb": 3})
        self.assertEqual(row["loaded"], ["Owner-ModA", "Owner-ModB"])
        self.assertTrue(gate.complete(row))

    def test_missing_data_is_never_complete(self):
        none = {"error": "the launch failed: x", "manifest": None, "hello": None, "logs": [], "startup_logs": []}
        for over, reached in ((none, "refused"), (dict(none, launch_stop={"exit": {"code": 1}}), "nothing"),
                              ({"phases": {"play": {"status": "error", "why": "the game ended"}}}, "run"),
                              ({"startup_logs": []}, "run"), ({"logs_dropped": 4}, "played")):
            row = self.facts(**over)
            self.assertEqual(row["reached"], reached)
            self.assertFalse(gate.complete(row), over)

    def test_the_pack_is_its_files_and_what_is_off(self):
        self.assertEqual(gate.pack_of(MARKER), gate.pack_of(dict(MARKER, created="later", runpilot={"dll": "other"})))
        self.assertNotEqual(gate.pack_of(MARKER), gate.pack_of(dict(MARKER, toggles={"plugins/Owner-ModA": "off"})))

class LedgerTests(unittest.TestCase):
    def test_stand_ins_are_complete_and_have_the_same_key(self):
        a, b, short = row("r1"), row("r2"), row("r3", reached="run")
        self.assertEqual(gate.stand_ins([a, b, short], gate.key(a)), [b, a])
        self.assertEqual(gate.stand_ins([a, b, row("r4")], gate.key(a)), [row("r4"), b])
        self.assertEqual(gate.stand_ins([a, dict(b, build="1")], gate.key(a)), [a])
```

Add `test_a_mod_that_could_not_start_is_broken_and_not_loaded` (a start-up error under the line `Loading [ModB 1.0.0]` puts `Owner-ModB` in `broken` and takes it out of `loaded`), `test_a_row_goes_on_file_once` (the same run recorded twice gives one row) and `test_a_torn_last_line_is_skipped`. In `test_rounds.py`: `test_a_failed_launch_keeps_the_stop_record_of_a_game_that_came_up`, and that the key is absent when the launch was refused.

- [ ] **Step 2: Run** `python -B -I tools/bridge_tests.py test_gate test_rounds`. Expected: FAIL.
- [ ] **Step 3: Implement**, reading and writing the ledger the way `issuewatch.rounds` and `issuewatch.record` do.
- [ ] **Step 4: Run** the whole suite. Expected: `All suites passed`. **Step 5: Commit:** "Gate: a ledger row for each played game"

### Task 4: What changed, what broke, and which update did it

**Files:**
- Modify: `bridge/runpilot/gate.py`
- Test: `bridge/tests/test_gate.py`

**Interfaces:**
- Consumes: Task 3's rows, `profiles.Mod`.
- Produces:
  - `Changes(updates, added, untakeable, notes)`: `updates {name: (old, new)}`, `added {name: new}`, `untakeable {name: why}`, `notes [str]`. `changes(mods, next_mods, has_folder) -> Changes`, where `has_folder(name) -> bool`. Versions compare as numbers. Packages in `profiles.EXCLUDED` are left out.
  - `groups(changes, mods, next_mods) -> list[tuple[str, ...]]` in `mods.yml` order. Two packages are joined only when one needs a version of the other that the main profile doesn't have.
  - `Comparison(new, louder, lost, no_start, once, gone, ignored)`: `new`, `louder`, `once` and `gone` are `{sig: record}`, with `where` (`boot` or `inplay`) and `runs` added to the record; `lost` and `ignored` are sorted lists; `no_start` is a bool. `compare(before, after, ignore=()) -> Comparison`. `broke(comparison) -> bool`.
  - `shown_in(comparison, row) -> bool`: the row has any of that comparison's breaks.
  - `judge(before, after, comparison, changes, off) -> dict` with `word`, `why`, `untested {name: why}`.
  - `Split(held, left, exact)`, `Spent(Exception)`, `split(groups, shows) -> Split`.
  - `IGNORE = "update-gate-ignore.txt"`, one `<sig>  <day>  <why>` a line; `ignored(paths) -> dict[str, str]`; `ignore(paths, sig, why, day)`.

- [ ] **Step 1: Write the failing tests for the comparison**

```python
class CompareTests(unittest.TestCase):
    def test_new_needs_two_after_runs_and_no_before_run(self):
        before = [row("b1"), row("b2", inplay={"dd": err()})]
        after = [row("a1", boot={"cc": err()}, inplay={"dd": err(), "ee": err()}), row("a2", boot={"cc": err()})]
        c = gate.compare(before, after)
        self.assertEqual(([*c.new], [*c.once], c.new["cc"]["where"], c.new["cc"]["runs"]), (["cc"], ["ee"], "boot", 2))
        self.assertTrue(gate.broke(c))

    def test_one_sighting_decides_nothing(self):
        self.assertFalse(gate.broke(gate.compare([row("b1"), row("b2")], [row("a1", inplay={"ee": err()}), row("a2")])))

    def test_an_error_that_loops_now_is_louder(self):
        before = [row("b1", inplay={"dd": err(9)}), row("b2", inplay={"dd": err(3)})]
        after = lambda *counts: [row("a%d" % i, inplay={"dd": err(n)}) for i, n in enumerate(counts)]
        self.assertEqual([*gate.compare(before, after(4000, 120)).louder], ["dd"])
        for counts in ((99, 99), (4000, 9)):                   # under a hundred lines, and loud in one run only
            self.assertFalse(gate.broke(gate.compare(before, after(*counts))), counts)

    def test_a_mod_that_stops_loading_without_a_word_is_lost(self):
        after = [row("a1", loaded=["Owner-ModA"]), row("a2", loaded=["Owner-ModA"])]
        self.assertEqual(gate.compare([row("b1"), row("b2")], after).lost, ["Owner-ModB"])

    def test_an_ignored_signature_is_counted_and_never_decides(self):
        c = gate.compare([row("b1"), row("b2")], [row("a", boot={"cc": err()})] * 2, ignore={"cc"})
        self.assertEqual((c.ignored, gate.broke(c)), (["cc"], False))
```

- [ ] **Step 2: Write the failing tests for the verdict.** Each row of this table is one `subTest` of `test_verdicts`, on `judge(...)["word"]`; `why` gives the reason in brackets:

| before | after | expected |
|---|---|---|
| 2 played | 2 played, no break | `clear` |
| 2 played | 2 played, one new error | `hold` |
| 2 played | 2 `nothing` | `hold` (the pack doesn't start with these updates) |
| 2 played | 2 `refused` | `not tested` (the launch was refused, with its text) |
| 2 played | 1 played, 1 `nothing` | `not tested` (only 1 of 2 runs) |
| 1 played, 1 `run` | 2 played | `not tested` (the pack without the updates) |
| 2 played | 2 played, one with `dropped` 4 | `not tested` (log records were dropped; a shorter `--play`) |
| 2 played on build 1 | 2 played on build 2 | `not tested` (the game was updated meanwhile) |
| 2 played | 2 played, RunPilot's build differs | `not tested` (RunPilot's build changed meanwhile) |
| 2 played | 2 played, every update in `off` | `not tested`, and `untested` names each with `the lab keeps it off` |
| 2 played | 2 played, no break, the only update in `broken` on both sides | `not tested`, and `untested` names it with `it doesn't start in the lab, with or without the update` |
| 2 played | 2 played, two updates, one of them in `broken` on both sides | `clear`, and `untested` names that one |

- [ ] **Step 3: Write the failing tests for what changed**

```python
class ChangesTests(unittest.TestCase):
    def test_newer_versions_are_updates_and_the_rest_is_named(self):
        main = [mod("O-A", "1.9.0"), mod("O-B", "2.0.0"), mod("O-C", "1.0.0"), mod("O-D", "1.0.0"), mod("b-BepInExPack", "5.4.0")]
        new = [mod("O-A", "1.10.0"), mod("O-B", "1.0.0"), mod("O-C", "1.1.0", enabled=False), mod("O-X", "1.0.0"),
               mod("b-BepInExPack", "5.5.0")]
        c = gate.changes(main, new, lambda name: name != "b-BepInExPack")
        self.assertEqual((c.updates, c.added, [*c.untakeable]), ({"O-A": ("1.9.0", "1.10.0")}, {}, ["b-BepInExPack"]))
        self.assertEqual(len(c.notes), 4)      # B is older, C is disabled, D is missing, X is extra

    def test_a_new_dependency_goes_with_the_update_that_needs_it(self):
        main = [mod("O-A", "1.0.0"), mod("O-B", "1.0.0")]
        new = [mod("O-A", "1.1.0", deps=["O-Lib-1.0.0"]), mod("O-B", "1.1.0"), mod("O-Lib", "1.0.0")]
        c = gate.changes(main, new, lambda name: True)
        self.assertEqual(c.added, {"O-Lib": "1.0.0"})
        self.assertEqual(gate.groups(c, main, new), [("O-A", "O-Lib"), ("O-B",)])

    def test_an_update_that_lists_an_older_dependency_stays_apart(self):
        main = [mod("O-Lib", "1.0.0"), mod("O-A", "1.0.0"), mod("O-B", "1.0.0")]
        new = [mod("O-Lib", "2.0.0"), mod("O-A", "1.1.0", deps=["O-Lib-1.0.0"]), mod("O-B", "1.1.0", deps=["O-Lib-2.0.0"])]
        c = gate.changes(main, new, lambda name: True)
        self.assertEqual(gate.groups(c, main, new), [("O-Lib", "O-B"), ("O-A",)])
```

- [ ] **Step 4: Write the failing tests for the search.** `world(*bad)` gives a `shows` that is true when a set holds every letter of any string in `bad`, keeps the sets it was asked for, and fails the test when one comes twice:
  - `split("AB")` with `world("A")` and with `world("B")`: that one in `held`, the other in `left`, `exact` true, 2 sets asked;
  - one culprit of sixteen, each in turn: always found, in at most 9 sets;
  - `world("A", "D")` of four: `held == [["A"], ["D"]]`, `left == ["B", "C"]`;
  - `world("AB")` of two: `held == [["A", "B"]]`, `left == []`;
  - `Spent` at the third set, `world("C")` of eight: `held == [["A", "B", "C", "D"]]`, `exact` false;
  - `Spent` when what is left is played, `world("A")` of two: `held == [["A"]]`, `left == ["B"]`, `exact` false.
- [ ] **Step 5: Run.** Expected: FAIL. **Step 6: Implement.** The search, which the tests don't settle alone (it was run against all the cases above):

```python
def split(groups, shows):
    """groups together show the break. shows(some) plays them and says whether they still do; it raises Spent when no
    launch is left, and then exact is False and nobody has played what is left."""
    told = {}

    def breaks(some):
        if tuple(some) not in told:
            told[tuple(some)] = shows(some)
        return told[tuple(some)]

    held, left, down = [], list(groups), []
    try:
        while left and (not held or breaks(left)):
            down = left
            while len(down) > 1:
                half, rest = down[:len(down) // 2], down[len(down) // 2:]
                if not breaks(half) and not breaks(rest):
                    break                                      # only together
                down = half if breaks(half) else rest
            held.append(down)
            left, down = [g for g in left if g not in down], []
    except Spent:
        return Split(held + ([down] if down else []), [g for g in left if g not in down], False)
    return Split(held, left, True)
```

- [ ] **Step 7: Run.** Expected: PASS. **Step 8: Commit:** "Gate: compare runs, judge them and search for the culprit"

### Task 5: `rp gate plan` and `rp gate run`

**Files:**
- Create: `bridge/runpilot/gate_run.py`, `bridge/tests/test_gate_run.py`
- Modify: `bridge/runpilot/cli.py`

**Interfaces:**
- Consumes: `ready.make`, `profiles.marker_of`, `profiles.own_folder`, `launcher.app_state`, `rounds.Job`, `rounds.play(paths, [job], fresh=True, say=say)`, and everything in `gate.py`.
- Produces:
  - `PROFILE = "gate"`, `DEFAULT_SOURCE = "Default"`, `DEFAULT_UPDATES = "Updates"`, `SPARE_GB = 5`, `SHORT_S = 10`, `MAX_SEARCH = 8`
  - `build_scenario(source, take, play_s) -> scenario.Scenario`: in memory, like `quickcheck.build_scenario`, with the phase and checks of `scenarios/pack-boot.yaml`. `take` is `None` or the dict of Task 2.
  - `plan(paths, source, updates, play_s=PLAY_S, fresh=False) -> dict`: `changes`, `groups`, `launches` (the most it needs without a search) and `gb`. Builds and launches nothing.
  - `run(paths, source, updates, play_s=PLAY_S, fresh=False, search=True, max_search=MAX_SEARCH, say=None) -> (result, exit_code)`. The result goes to `<lab>\gate\<id>\gate.json`, written again after every launch, with `id, at, source, updates_from, changes, before, after, before_from, comparison, word, why, untested, held, left, exact, launches, notes`. `held` is a list of lists of package names, `left` a list of package names.
  - `same_base(before_marker, after_marker, names) -> bool`: the two markers hold the same packages, files and toggles, apart from those of the packages in `names`.
  - CLI: `gate plan|run [--source S] [--updates U] [--play N] [--fresh] [--no-search] [--max-search N]`. `plan` exits 0.

The order of work, which the tests pin:

1. Read both `mods.yml`. Without an update: say so, exit 0, build nothing.
2. Refuse when the lab's disk has less than twice the source profile's size plus `SPARE_GB`, naming both numbers.
3. For each side: `ready.make`, read the marker, take `stand_ins` unless `fresh`, then play the runs that are missing, one at a time, and `record` each as soon as it is graded.
4. An updated package that is off on the "after" side and wasn't on the "before" side: take its group out, name it in `untested`, build again and go on.
5. `same_base` must hold for the two markers. If not: `not tested`, "the main profile changed while the gate ran".
6. `compare`. With anything in `once`, play a third "after" run and compare again.
7. With a break and "before" rows from an earlier day: build the "before" side, play one new run, compare again.
8. With a break, two groups or more and `search`: `split`, the groups that the errors name first. A set shows the break by `shown_in`. Breaks that are only at start are searched with `SHORT_S` of play; the others need `RUNS` runs before a set counts as clean.
9. What is left after a hold is then played in full, `RUNS` times, and is called clear only when `broke(compare(...))` is false. Without the launches for that it isn't called clear.
10. A held run, or `rounds.play` saying that nothing more may be played, ends the gate at once: exit code 3 for a held run, else `not tested`.

- [ ] **Step 1: Write the test base.** `GateTestCase` in `test_gate_run.py` patches what `test_quickcheck.EndToEndCLITests.setUp` patches (the real `profiles` and `ready`, the fake game), makes `Updates` with `fixtures.make_updates_profile(self.P, {SCEPTER: "1.1.39", R2API: "5.1.6"})`, and has `self.errors`: a function from the set of package names in the marker's `take` to the log records the fake game pushes after `run.start`. `autopilot.start` answers `{"ended": "done"}`. The scepter lists `R2API_Core-5.1.5`, which the main profile has, so the two are separate groups.
- [ ] **Step 2: Write the failing tests**

```python
def test_clean_updates_are_clear(self):
    code, _ = self.gate("run")
    self.assertEqual((code, self.result()["word"], len(self.launches)), (0, "clear", 4))

def test_next_week_the_update_is_the_before_side(self):
    self.gate("run")
    self.install_updates()                                    # Default now holds what Updates held
    self.bump({"Other-CoreLib": "1.1.0"})
    del self.launches[:]
    code, _ = self.gate("run")
    self.assertEqual((code, len(self.launches)), (0, 2))

def test_the_broken_one_of_two_is_held_and_the_other_is_clear(self):
    self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
    code, _ = self.gate("run")
    r = self.result()
    self.assertEqual((code, r["word"], r["held"], r["left"], r["exact"]), (1, "hold", [[SCEPTER]], [R2API], True))

def test_a_second_call_goes_on_where_the_first_stopped(self):
    self.stop_after(3)                                        # KeyboardInterrupt at the fourth launch
    with self.assertRaises(KeyboardInterrupt):
        self.gate("run")
    del self.launches[:]
    self.assertEqual((self.gate("run")[0], len(self.launches)), (0, 1))
```

  Each of these is one test, with its expectation:
  - `test_an_update_the_lab_turns_off_is_taken_out_and_the_rest_goes_on`: the scepter's new DLL is made with `persist=True` and loads before RunPilot. `untested` names it, the word is `clear`, and the last profile's `take` has only R2API.
  - `test_a_main_profile_that_changes_half_way_is_not_tested`: `Default` gets another package after the second launch. Exit code 4.
  - `test_two_refused_launches_are_not_a_pack_that_does_not_start`: both "after" launches raise `LaunchError` without a stop record. Exit code 4.
  - `test_two_dead_starts_hold_the_updates`: the same with a stop record. Exit code 1 and `comparison.no_start`.
  - `test_an_unknown_updates_profile_names_the_ones_there_are`: exit code 2, the text has `Default` and `Updates`, and no lab profile was made.
  - `test_an_error_seen_once_is_played_a_third_time`: 5 launches, `clear`, and the error is in `comparison.once`.
  - `test_old_before_rows_are_checked_once_before_a_mod_is_named`: "before" rows a week old, and an error that now comes on both sides. One new "before" run, and the word is `clear`.
  - `test_no_updates_builds_and_launches_nothing`: exit code 0, `self.launches == []`, no lab profile.
  - `test_too_little_disk_is_refused`: `shutil.disk_usage` patched. Exit code 2 and both numbers.
  - `test_a_held_run_ends_the_gate`: exit code 3 and the text has `rp stop <run> --yes`.
  - `test_plan_changes_nothing`: `fixtures.tree_state` of the lab is the same before and after.
  - `test_both_mod_manager_profiles_are_untouched`: `fixtures.tree_state` of `tmm_profiles` is the same before and after a run with a search.

- [ ] **Step 3: Run** `python -B -I tools/bridge_tests.py test_gate_run`. Expected: FAIL. **Step 4: Implement.**
- [ ] **Step 5: Run** the whole suite. Expected: `All suites passed`. **Step 6: Commit:** "Gate: play the pack with and without its updates"

### Task 6: The report

**Files:**
- Create: `bridge/runpilot/gate_report.py`, `bridge/tests/test_gate_report.py`
- Modify: `bridge/runpilot/cli.py` (`--ring` for `run`, and `gate last [--ring]`)

**Interfaces:**
- Consumes: the result of Task 5, `report.CSS`, `redact.text`, `ring.export(..., scenario="update-gate")`.
- Produces: `lines(result) -> list[str]`; `write(paths, result) -> Path`, which writes `index.html` beside `gate.json`.

The console text, whose words are fixed:

```text
hold: 1 of 3 updates breaks something
  hold        Owner-ModA 1.2.0 → 1.3.0   new at start, 2 of 2 runs: NullReferenceException: ...
  clear       Owner-ModB 2.0.1 → 2.0.2   no new errors in 2 starts and 6 minutes of play
  not tested  Owner-ModC 1.0.0 → 1.1.0   the lab keeps it off: it may write outside the profile
before: 2 runs from Dec 10, on file · after: 2 runs · search: 4 runs
1 error was seen in one run only · 3 known harmless errors ignored
```

- [ ] **Step 1: Write the failing tests:** `test_the_three_words_each_have_their_line` (the text above from a result made by hand), `test_clear_never_says_safe` (no `safe` in either output), `test_a_search_that_ran_out_says_so` (`exact` false gives `not narrowed further: one of these 4`), `test_what_is_left_without_a_run_is_not_called_clear`, `test_the_page_is_redacted` (an error text with the home path and the fixture's persona: neither is in the page), `test_the_page_escapes_log_text` (`<script>` in an error text), `test_ring_exports_the_page_with_its_sidecar`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** The page leads with the word, then one table of updates (name, versions, verdict, why), then the errors with their signatures, then the runs. Times are 12-hour. It reuses `report.CSS`, has no script, and works at 380 px. The owner's rule for web UI applies: load the modern-web-guidance skill before writing the HTML.
- [ ] **Step 4: Run** the whole suite, and look at the page in a browser in light and dark at 380 and 1280 px. **Step 5: Commit:** "Gate: a page that says what to install and what to hold"

### Task 7: Game updates, and errors to ignore

**Files:**
- Modify: `bridge/runpilot/gate_run.py`, `bridge/runpilot/gate_report.py`, `bridge/runpilot/cli.py`
- Test: `bridge/tests/test_gate_run.py`, `bridge/tests/test_gate_report.py`

**Interfaces:**
- Produces: `game(paths, source, play_s=PLAY_S, fresh=False, say=None) -> (result, exit_code)`, whose result has `game: {"old": str, "new": str}` and no `changes`; `named(record, packages) -> list[str]`: the packages that an error's `plugin`, `source` or text names. CLI: `gate game`, and `gate ignore <sig> --why TEXT`.

The rows from before may come from another RunPilot build, since a game update often needs one. The report then says so.

- [ ] **Step 1: Write the failing tests:**
  - `test_a_game_update_is_held_against_the_last_build`: two rows on file for build 1, the manifest says build 2, and the fake game logs a new error. Two launches, `hold`, `game == {"old": "1", "new": "2"}`, and the report names the mod.
  - `test_a_game_update_without_rows_from_before_is_not_tested`: exit code 4, no launch, and the text says that the next game update needs a gate run on this build.
  - `test_rows_of_another_pack_do_not_count`: rows from build 1 with another `pack`. Exit code 4.
  - `test_an_ignored_error_no_longer_holds_an_update`: `hold`, then `gate ignore`, then `gate run` gives `clear` with no launch, since the rows are on file.
  - `test_ignore_needs_a_reason_and_a_known_signature`: exit code 2 without a reason, and for a signature that no row on file has.
- [ ] **Step 2: Run.** Expected: FAIL. **Step 3: Implement.** **Step 4: Run** the whole suite. Expected: `All suites passed`. **Step 5: Commit:** "Gate: judge a game update, and ignore known noise"

### Task 8: Three live trials, then the docs

**Files:**
- Modify: `docs/TESTING.md` (a section "Test updates before you install them"), `README.md` (one table row), `docs/gotchas.md`, the spec's table

The owner makes the profiles in the mod manager: `Updates` (export the main profile, import it under that name, "Update all") and, for the second trial, `Trial good` and `Trial bad`. Each needs about 2 GB; the trial ones can be deleted afterwards.

- [ ] **Step 1: LIVE, no difference.** Play `scenarios/pack-boot.yaml --times 4` and compare runs 1 and 2 with runs 3 and 4 through `gate.facts` and `gate.compare`. Expected: `broke` is false. A break here is a false alarm: find its cause before the next trial.
- [ ] **Step 2: LIVE, a known break.** From the recorded sessions, pick a mod whose update brought a new error on this game build. `Trial good` has the version before it, `Trial bad` the one that broke. Run `rp gate run --source "Trial good" --updates "Trial bad"`. Expected: `hold`, naming that mod and the error from the recorded session.
- [ ] **Step 3: LIVE, the real updates.** `rp gate plan`, then `rp gate run --ring` in the background. Expected: a verdict for each update, both mod-manager profiles unchanged, and the saves line clean after every stop.
- [ ] **Step 4: Write down** the launches, minutes and verdict of each trial in the spec's table. If a gate took more than an hour, say so to the owner before anything else is built on it.
- [ ] **Step 5: Write the docs:** making the updates profile, the five commands, what each word means, what the gate can't see (multiplayer, looks, packages the lab keeps off), and where the ledger is.
- [ ] **Step 6: Run** the whole suite and `redact_check.py --staged`. Expected: `All suites passed` and `0 hits`. **Step 7: Commit:** "Docs: test updates before you install them"
