<p align="center">
  <img src="docs/assets/runpilot-logo.jpg" alt="RunPilot logo: a pilot's helmet in front of a play button" width="320">
</p>

<h1 align="center">RunPilot</h1>

RunPilot lets Claude launch, play, test and troubleshoot modded Risk of Rain 2 on its own. It builds a throwaway mod profile, starts the game offline in single player, sets up the exact conditions a mod issue describes, plays by direct control or an autopilot, watches state, logs and the screen, grades the result with evidence, and drafts the test round and issue update.

Status: v0.1. The first end-to-end round on a real mod issue has run; the autopilot plays a stage alone (v0.2). Private test tool by Mentalize; not a mod to install for play.

## Promises

- Your saves, Steam Cloud files, game config, run history, display settings and Thunderstore Mod Manager profiles are never written. The game's cloud storage is redirected to a lab folder, the remaining save paths are blocked, and everything is hashed before and after every run.
- Offline single player only. No lobbies, no network play.
- Input is injected inside the game. RunPilot never takes the mouse or keyboard, the real mouse doesn't steer the lab game, and a launch is refused while Risk of Rain 2 is already running. The game's window comes to the front for a moment when it boots.
- Every check in a report carries its evidence. Missing data is a failure, never a pass.
- Nothing is posted anywhere. Test rounds and issue updates are drafts.

## Parts

- `plugin/RunPilot`: a BepInEx 5 plugin. It does nothing unless RunPilot launched the game on a lab profile. It serves a token-protected HTTP API on 127.0.0.1.
- `bridge/`: Python. Lab profiles, safety checks, launching, scenarios, checks, reports, a CLI (`rp.py`) and an MCP server (`rp_mcp.py`).
- `scenarios/`: YAML test scenarios.
- `docs/`: design, plan, protocol and research.

## Install

Needs Windows, Steam with Risk of Rain 2, Thunderstore Mod Manager with a profile to build from, the .NET SDK and Python 3 with PyYAML and mcp. There is no venv and nothing to download: Python always runs as `python -B -I`.

```powershell
cd "$env:USERPROFILE\Projects\RunPilot"
powershell -NoProfile -File tools/build.ps1
& "$env:LOCALAPPDATA\Python\bin\python.exe" -B -I bridge/rp.py lab init
```

`tools/build.ps1` builds the plugin, the guard and the self-test patcher into `plugin\out\`. `rp lab init` makes the lab folder at `%USERPROFILE%\RoR2TestLab` and the game's test profile. Nothing is installed into the game folder or a mod-manager profile.

## Test

```powershell
powershell -NoProfile -File tools/run_tests.ps1
```

It runs the core, member, guard and bridge suites (about 4 minutes) and ends `All suites passed`. One bridge file: `python -B -I -m unittest discover -s bridge/tests -t bridge -p "test_scenario.py"`. Before a commit: `python -B -I tools/redact_check.py --staged` must say `0 hits`.

## Quick start (CLI)

With `rp` standing for `python -B -I bridge/rp.py`:

1. `rp doctor <profile>`: every pre-flight check, launching nothing. Carry on when it ends `ready to launch`.
2. `rp profile create <name> --kind minimal --source Default --packages <Package-Folder> --sideload "<dll>|<folder under BepInEx>|<md5>"`: a lab profile with one mod set.
3. `rp scenario check scenarios/<name>.yaml`, then `rp scenario run scenarios/<name>.yaml`: each variant is launched, driven and graded. Two variants take about 7 minutes.
4. `rp report <set id> --ring`: `report.md`, `report.html` and the drafts (`TESTING-round.md`, `issue-<n>.md`) in the lab's `results\<set id>\` folder, and the page on the Agentic OS ring.
5. By hand instead: `rp launch <profile> --reason "<why>"`, `rp call <command> --json-file <path>`, `rp events`, `rp logs`, `rp status`, `rp stop`. `rp call combat.read` shows who hit whom, with what and for how much since the last mark.

After every stop, read the save line. It must say `Your saves and settings didn't change`.

`rp selftest <profile>` proves the safety layers on this PC (about 15 minutes). `scenarios/ancientscepter-flower.yaml` is a worked A/B scenario.

`rp issues` says where the open issues that show only once in a while stand. Every finished round goes into a ledger in the lab (`issue-watch.jsonl`, which outlives the run folders), whatever the round was run for. Each watched issue gets one line: the rounds it showed in, the last of them, and its clean streak against its done-when. `rp scenario run` prints the same lines after a set with an autopilot round. It posts and closes nothing. The list of watched issues is `WATCHES` in `bridge/runpilot/issuewatch.py`; take an issue's line out when it closes.

## See what a mod did

A log line says that a mod's hook ran, not what it did. The game side also counts every hit: who dealt it, to whom, with what and for how much. On request it counts the calls of a method and the sounds too. Each `mark` step closes a window of those counts, and a check adds up the windows between two marks:

```yaml
watch:
  calls:
    - {as: barrage, type: EntityStates.Commando.CommandoWeapon.FireBarrage, method: OnEnter}
    - sounds
steps:
  - mark: fight
  - sample: {targets: [beast], fields: [hp], every_s: 0.1, for_s: 0.5}
  - tap: special
  - wait: {seconds: 3}
  - sample: {targets: [beast], fields: [hp], every_s: 0.1, for_s: 0.5}
  - mark: end
checks:
  mod-on:
    - damage: {after: fight, before: end, attacker: player, victim: GolemBody, skill: special, hits: {min: 6, max: 6}, each: {min: 12, max: 24}}
    - series: {of: beast.hp, after: fight, before: end, change: {min: -144, max: -72}}
    - calls: {of: barrage, after: fight, before: end, min: 1, max: 1}
    - calls: {of: 'sounds.Play_commando_*', after: fight, before: end}
```

`damage` grades the hits that fit all of these, each of them optional:

- `after`, `before`: two marks. Without them the check runs from the run's start to the variant's end.
- `attacker`, `victim`: `player`, a body name such as `GolemBody`, or `none`. `attacker: player` includes what the player owns, such as turrets and drones. A spawn group, `enemies` and `allies` aren't taken: the game side counts hits by body name.
- `skill`: the game's own tag: `primary`, `secondary`, `utility`, `special`, `equipment`, `dot`, `hazard`, or `none`, which most item damage has.
- `inflictor`: the object that dealt the hit, such as a projectile's prefab. `dot`: the dot's name. Both take `none`.
- `crit`: `true` or `false`.

In a name `*` stands for anything, and upper and lower case are the same, in `player` and `none` too. What it expects:

- `hits`: how many, as `{min, max}`. At least one unless it says otherwise; `hits: {max: 0}` is none.
- `each`: the damage of every single hit. `total`: all of it. `proc`: the sum of the proc coefficients. Damage is after crits, items and armour.
- `health_lost_by: <target>`: these hits took the health that the samples of that target lose between the marks (within 1, or 1%). When one of those bodies dies, the samples don't show all it lost: `no data`.

`series` grades a number that a `sample` step read, here the health of the spawn group `beast`, for every body in it. It takes a word (`never`, `present`, `present_on_all`, `dropped_on_all`, `unchanged`, `constant`, `decreasing`, `increasing`, `absent`), numbers, or both: `min` and `max` hold for every sample, and `first`, `last` and `change` (the last less the first) take `{min, max}`. `before` is an edge like `after`.

The samples of a body stop when it dies. What its end can still break (`min`, `last`, `change`, `unchanged`, `constant`, `increasing`) is then a FAIL, `no data`, not a PASS on the last sample before the kill. So is a change over a single sample. A body that dies while a step samples it gets one last sample of `alive`, 0, even when the step doesn't list that field, so `of: beast.alive, last: {max: 0}` checks that it died then.

`calls` grades how often something in `watch: {calls: [...]}` ran: `of` is a method's `as`, or `sounds.<name>` for a sound the game asked for (`*` stands for anything). It takes the same two edges, and `min` and `max`; at least one call unless it says otherwise. A method is named by its type's full name, its own name, and `params`, the types of its parameters, when it has several overloads. It can be the game's or a mod's. One that can't be counted fails its checks with the reason, and no calls pass only while the counter was in place. `docs/PROTOCOL.md` section 4.2 says what a count can't see.

To look at one field of the game or of a mod, public or private, call `state.peek` and grade what it found with a `state` check:

```yaml
steps:
  - call: {command: state.peek, args: {of: player, path: 'EntityStateMachine[Weapon].state'}}
    id: weapon
checks:
  mod-on:
    - state: {path: results.weapon.type, op: eq, value: EntityStates.Commando.CommandoWeapon.FireBarrage}
```

`of` is `player`, `enemies`, a spawn group, a body name, or the full name of a type for its static fields. The path goes through components, fields and the items of a list. Nothing of the game's or a mod's code runs for it, so a property that computes its value can't be read. The answer says why when there is no value, and a check on it is then a FAIL. `docs/PROTOCOL.md` section 4.3 has the details.

A window that isn't on record is a FAIL, `no data`. So is a check on hits the game doesn't report: it raises none for a body in god mode, so use `god: buddha` to see hits on the player. A check without a `victim` also asks about the player, even with `attacker: player`, because he can hit himself: under `god: master` name the victim you mean. `rp scenario check` reads every argument. `docs/PROTOCOL.md` section 5 has the windows as the game sends them.

`scenarios/sight-proof.yaml` checks all of this on the unmodded game: ten shots at a Golem, whose numbers are known.

## MCP server

`bridge/rp_mcp.py` serves 15 tools over stdio: `status`, `profile_create`, `profile_toggle`, `launch`, `quit`, `run_start`, `setup`, `act`, `autopilot`, `observe`, `events`, `logs`, `check`, `scenario_run` and `report`. Results are short, start with the run's state and end with the tools that make sense next.

Register it for this repo folder only. Run this from the repo folder in PowerShell, which writes both paths out in full (the MCP config doesn't expand `%...%`):

```powershell
claude mcp add -s local runpilot -- "$env:LOCALAPPDATA\Python\bin\python.exe" -B -I "$env:USERPROFILE\Projects\RunPilot\bridge\rp_mcp.py"
```

The `autopilot` tool starts a job that plays by itself: it fights what it can see, picks up items, buys chests it can pay for, starts the teleporter, stays in its zone, and leaves. It only walks, aims and presses buttons, like a player. `until` ends it at a stage number, after a number of game seconds, or on an event; `stop` ends it early. In a scenario it is the `autopilot` step (`scenarios/autopilot-stage1.yaml`).

See `docs/superpowers/specs/2026-12-08-runpilot-design.md` for the design. `docs/PROTOCOL.md` is the game API, and `docs/gotchas.md` is the running list of things that went wrong and their fixes.

## Pull request review

Each pull request gets one automatic review from Claude when it is opened, reopened or marked ready (`.github/workflows/claude-review.yml`). Drafts are skipped, and later pushes to the same pull request don't start another review. A pull request that changes the workflow file itself is skipped too.

The review checks the change against the rules in `CLAUDE.md`, then looks for bugs.

For another look, or a fix, write a comment on the pull request or issue that mentions `@claude`, for example `@claude review this again` or `@claude fix this` (`.github/workflows/claude.yml`). Each mention is one paid run. A fix is pushed to the pull request's own branch, never to `main`. Claude answers only on issues and pull requests opened by someone with access to the repo, and it can't run builds or tests.

Both need the Claude GitHub App on the repo and an Actions secret named `ANTHROPIC_API_KEY`.
