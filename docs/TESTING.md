# Testing with RunPilot

Start with the [quick start](../README.md#quick-start) to build the plugin and create the `smoke` profile. Run commands in PowerShell from the repository root. Command fragments such as `status` are arguments to `python -B -I bridge/rp.py`.

## Choose a test

| Question | Start here |
| --- | --- |
| Does a mod load? | `check <package>` builds a minimal profile with dependencies, plays a short stage, and lists load errors and startup time against the baseline. |
| Can I reproduce a specific bug? | Copy [smoke.yaml](../scenarios/smoke.yaml). Pin the starting conditions and write a check for the symptom. |
| Did the patch fix it? | Follow the [Ancient Scepter example](../scenarios/ancientscepter-flower.yaml) to run the same steps with the patch off and on. |
| Does the issue recur during normal play? | Use [stage one](../scenarios/autopilot-stage1.yaml) or [stage two](../scenarios/autopilot-stage2.yaml). The autopilot fights, loots, and charges the teleporter. |

A successful load tells you the mod started. To test a feature, assert the effect a player should see.

## Reproduce a bug

1. **Set the scene.** Choose a seed, survivor, stage, and difficulty under `run`. For a startup bug, use `start: game` to disable lab startup shortcuts.
2. **Isolate the action.** Put a `mark` before the interaction. Use `act` for player actions, `call` for game commands, and `capture` for screenshots. Give each capture a unique name.
3. **Check the outcome.** In the [chest test](../scenarios/smoke.yaml), the player has to buy the chest, collect the drop, and trigger an inventory change. Each step leaves a separate clue if the test fails.

```yaml
checks:
  all:
    - event: {kind: purchase, after: walk, min: 1}
    - event: {kind: item.pickup, after: walk, min: 1}
    - event: {kind: inventory.changed, after: walk, min: 1}
```

Validate before launching. You can pass several files to either command.

```powershell
python -B -I bridge/rp.py scenario check scenarios/smoke.yaml
python -B -I bridge/rp.py scenario run scenarios/smoke.yaml --fresh
```

Validation catches unknown commands, invalid arguments, missing marks, and references to unwatched events. Only the game can resolve content names and confirm that a wait condition occurs.

### Choose the right evidence

The [combat example](../scenarios/sight-proof.yaml) checks ten shots against a golem. It compares the recorded hits with health samples and counts the skill calls and sounds between two marks.

| Check | Use it for |
| --- | --- |
| `damage` | Filter hits by attacker, victim, or skill. Use `health_lost_by` to compare recorded damage with a group's health loss. |
| `series` | Check a sampled value over time, including its first and last values, range, or change. |
| `calls` | Count a method or sound listed in `watch.calls`. For overloaded methods, specify `params`. |
| `state` | Inspect the result of a command such as `state.peek` by its step ID and field path. |
| `screen` | Flag a frame for review or [compare a region](../README.md#more-ways-to-test) against another capture or a reference. |

Use `after` and `before` to bound a measurement. A zero count needs proof that recording was active. To measure damage to the player, use `god: buddha`. The game omits hits on invulnerable bodies.

For image comparisons, capture both frames at the same size after the fade clears. RunPilot compares at 640 × 360 and counts a pixel as changed when any color channel differs by more than 24. Pick a threshold between the results of known good and bad runs. A missing, black, unreadable, or faded frame fails the check.

## Test a specific build

RunPilot copies packages into the lab. The [build script](../tools/build.ps1) writes plugin files to `plugin\out\`. Check [Directory.Build.props](../Directory.Build.props) if the build cannot find the game or BepInEx assemblies.

- The scenario's `profile` selects the source, packages, and local DLLs. An empty `packages: []` keeps the packages of an existing minimal profile. Create that profile first or specify the packages.
- For a local DLL, set `sideload` entries with `from` (DLL path), `to` (folder under `BepInEx`), and `md5` (pinned build). Omit `md5` or use `auto` to pick up a rebuilt DLL on the next run.
- Before launching, RunPilot prepares the profile, enables packages unless a variant controls them, installs the current lab build, and checks game members as needed. The report lists each change. Use `--as-is` to stop on a mismatch.
- To collect files written by a mod, set `collect: ['BepInEx/trace*.json']`. The file snapshot spans the whole game process. Use fresh launches to separate traces from individual runs.

`tools/wildborn_lab.py run <wildborn worktree> scenarios/wildborn-<part>.yaml` plays a Wildborn scenario and grades the mod's own trace with that worktree's watcher. `tools/wildborn_lab.py table` lists every check that any of those runs failed or flagged. The scenarios fail if the artwork mod isn't on the bodies, so a run never counts with stand-in models.

Both commands fail on missing, unreadable or ungraded evidence and failed checks. The watcher lists checks for every scenario. A report can include `NO DATA` for unrelated checks, but must include a real observation. A failed watcher or an interrupted launch leaves an `incomplete` marker under the configured lab. The runner restores an existing lab config only after verified shutdown. If the lab is still locked or a save check is inconclusive, the batch stops without touching the running game.

### Iterate and verify

Pass these options to `scenario run`.

| Option | When to use it |
| --- | --- |
| `--variant <name>` | Focus on one configuration. |
| `--phase <name>` | Run a phase with `setup` and its declared `needs`. Omitting phases leaves the overall result inconclusive. |
| `--times <n>` | Repeat the test with a separate result set each time. |
| `--keep-on-fail` | Inspect a failed step in the live game, then use `stop <run>`. |
| `--keep` | Keep a compatible game open at the title screen. The set stays inconclusive even after a clean stop. |
| `--prelaunch` | Start the next game after a clean stop while grading the previous run. |
| `--fresh` | Give every run its own process. Use this for final verification. |

Compatible runs can share a game. Startup logs then apply to every run in that process. Set `fresh: true` in the scenario when a mod does something only once per process.

For a fix, reproduce the failure on the original build, rebuild the patch, then rerun the complete scenario with `--fresh`. Compare the recorded build hashes, settings, and failed check across runs.

## Inspect a live run

For a manual session, launch the lab and read its state.

```powershell
python -B -I bridge/rp.py launch smoke --reason "Inspect chest interaction"
python -B -I bridge/rp.py status
python -B -I bridge/rp.py call state.get
python -B -I bridge/rp.py events --tail 20
python -B -I bridge/rp.py logs --tail 20
```

You can inspect a running scenario from a second shell. Only one caller can control the game at a time.

- `call capture.save` saves a frame. `call combat.read` summarizes hits since the last mark.
- `call <command> --no-wait` returns a job ID for `job <id>`. Keep the caller connected for `act` and `autopilot.start`.
- `do <steps.yaml>` validates a list of scenario steps, stops at the first failure, and leaves the game open. Use `do -` for standard input.
- `--fields player.hp` limits output from `call state.get`. Keep the default redaction when sharing output. `--raw` can reveal identifying details.

With [Claude Code](../README.md#claude-code), use `check(file=...)` to validate a scenario, `scenario_run` to play it, and `check(set_id=...)` to read its verdict. `observe(image=true)` returns a screenshot. An image labeled unsaved is useful for inspection only.

### End a session safely

```powershell
python -B -I bridge/rp.py stop
```

The [plugin](../plugin/RunPilot) runs only in a lab game and accepts authenticated requests on loopback. The lab redirects cloud storage and checks real saves, settings, run history, and mod manager profiles before and after play. The game may briefly take focus at launch.

**Wait for `Your saves and settings didn't change`.** If a check fails or the game crashes, wait for the follow-up checks and investigate before launching again. A held run requires a decision. Inspect the run and the reported changes before explicitly ending it with `stop <run> --yes`. See [troubleshooting](gotchas.md) for known issues.

## Read a failure report

Look at startup errors first. The automatic checks cover save integrity (`saves_unchanged`), plugin initialization (`startup_threw`), and evidence that a sideloaded mod applied (`mod_applied`). Missing evidence counts as failure.

If the bug itself is a startup error, declare the affected variant and plugin with `expect_startup_errors: {patch-off: <plugin>}`. The error must appear in that variant and disappear with the patch enabled. If the original failure never appears, the comparison is inconclusive.

A complete set passes when every variant ran and each row says **PASS** or **LOOK**. Review **LOOK** frames yourself. A passing load check alone says nothing about gameplay.

Find these files under `%USERPROFILE%\RoR2TestLab\`.

| Location | Contents |
| --- | --- |
| `results\<set-id>\results.json` | Scenario text and SHA-256, build hashes, settings, and check results |
| `results\<set-id>\report.html` and `report.md` | Verdicts and supporting evidence after `report <set-id>` |
| `results\<set-id>\drafts\` | Local test round and linked issue drafts |
| `runs\<run-id>\calls.jsonl` | Caller, command, argument names, duration, and outcome |
| `runs\<run-id>\frames\` | Screenshots requested during the run |

For intermittent regressions, `issues` shows occurrences and clean streaks across rounds. Use `boots` to compare startup timings across launches. The CLI returns `0` for success, `1` for failure or a result other than pass, `2` for invalid input, and `3` for a held run.

## Run the offline tests

```powershell
powershell -NoProfile -File tools/run_tests.ps1
```

The core, member, guard, and bridge suites finish with `All suites passed` on success. Add `-Files test_scenario,test_rounds` to run just those bridge files. The separate `selftest <profile>` command exercises the safeguards in a real lab session.

Before committing, run `python -B -I tools/redact_check.py --staged` and confirm `0 hits`.

[Game API](PROTOCOL.md) · [Bridge](../bridge) · [Scenarios](../scenarios) · [Workflows](../.github/workflows)
