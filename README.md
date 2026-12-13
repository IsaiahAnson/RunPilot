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
3. `rp scenario check scenarios/<name>.yaml`, then `rp scenario run scenarios/<name>.yaml`: each variant is launched, driven and graded. Two variants take about 7 minutes. The run makes the lab ready first (below).
4. `rp report <set id> --ring`: `report.md`, `report.html` and the drafts (`TESTING-round.md`, `issue-<n>.md`) in the lab's `results\<set id>\` folder, and the page on the Agentic OS ring.
5. By hand instead: `rp launch <profile> --reason "<why>"`, `rp call <command> --json-file <path>`, `rp events`, `rp logs`, `rp status`, `rp stop`.

After every stop, read the save line. It must say `Your saves and settings didn't change`.

Before its first launch, `rp scenario run` makes the lab ready for the file:

- It builds the profile when there is none, and builds it again when its kind, source, packages or sideloads differ from what the file asks for. An empty `packages` list isn't compared: a minimal profile keeps the packages it has. When there is none yet, the list has to name them, or you make the profile yourself first (step 2 above). A rebuild copies the mods as the source profile has them now, so it also takes in what was updated there since, and names it.
- It turns on what is off in the profile, such as a patch that an earlier run left off, unless one of the file's variants toggles it. To play without a mod, toggle it in a variant. Mods that may write outside the profile stay off: a build names the ones it turns off, and a sideload that may is refused.
- It puts this checkout's RunPilot build in.
- It runs the member check when that isn't on record for this game build.

Each thing it does is one line on screen, one entry in the set's `prepared` and one line in `report.md`. It refuses while a run is live, and between two variants only their toggles change. With `--as-is` it changes nothing: when something differs it stops, says what, and names the command for it or what would stop that one. Use that for a series of rounds that must all test one build.

Each variant's `build` in `results.json` says which files ran: the hashes of RunPilot's own files and of every sideload, read from the profile's marker once the game was up. A sideload that was turned off has `on: false`: it is in the profile but didn't load. The md5 in the drafts comes from there, not from the scenario file, and is that of a sideload that was on in at least one variant. When the profile isn't what the file and the variant ask for by then, for instance because another run changed it while this one waited to launch, the variant fails and says what differs. Two variants with different builds are not comparable.

A variant's `settings` lists the settings of the sideloaded plugins whose saved value isn't the build's default, as that boot wrote them; the report and the drafts name them. A lab profile gets its config files from the source profile, so a scenario plays the settings saved there, not what a new player gets. `settings_unread` names the DLLs this can't cover: a patcher, which has no plugin GUID, and a plugin without a `<GUID>.cfg`, which has no settings or keeps them in a file with another name. `report.md` names those too, and a DLL that was off in every variant; it says that no setting differs only when they were read.

A sideload in a scenario file has `from` (the DLL), `to` (a folder under the profile's `BepInEx`) and `md5`, which pins the build. Leave `md5` out, or write `auto`, to test the file as it is when the run starts.

`rp selftest <profile>` proves the safety layers on this PC (about 15 minutes). `scenarios/ancientscepter-flower.yaml` is a worked A/B scenario.

`rp issues` says where the open issues that show only once in a while stand. Every finished round goes into a ledger in the lab (`issue-watch.jsonl`, which outlives the run folders), whatever the round was run for. Each watched issue gets one line: the rounds it showed in, the last of them, and its clean streak against its done-when. `rp scenario run` prints the same lines after a set with an autopilot round. It posts and closes nothing. The list of watched issues is `WATCHES` in `bridge/runpilot/issuewatch.py`; take an issue's line out when it closes.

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
