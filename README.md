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
3. `rp scenario check scenarios/<name>.yaml`, then `rp scenario run scenarios/<name>.yaml`: each variant is launched, driven and graded. `run` takes several files, `--times <n>` to repeat them, and `--variant` and `--phase` to play part of one (below).
4. `rp report <set id> --ring`: `report.md`, `report.html` and the drafts (`TESTING-round.md`, `issue-<n>.md`) in the lab's `results\<set id>\` folder, and the page on the Agentic OS ring.
5. By hand instead: `rp launch <profile> --reason "<why>"`, `rp call <command> --json-file <path>`, `rp do <steps.yaml>`, `rp job <id>`, `rp events`, `rp logs`, `rp status`, `rp stop`.

After every stop, read the save line. It must say `Your saves and settings didn't change`.

`runs\<run id>\calls.jsonl` in the lab says what was asked of a game: a line for each call with the time, who made it (`rp`, `mcp`, or the step of a scenario or of `rp do`), the command, the names of its arguments, how it ended and how long it took.

`rp selftest <profile>` proves the safety layers on this PC (about 15 minutes). `scenarios/ancientscepter-flower.yaml` is a worked A/B scenario.

`rp issues` says where the open issues that show only once in a while stand. Every finished round goes into a ledger in the lab (`issue-watch.jsonl`, which outlives the run folders), whatever the round was run for. Each watched issue gets one line: the rounds it showed in, the last of them, and its clean streak against its done-when. `rp scenario run` prints the same lines after a set with an autopilot round. It posts and closes nothing. The list of watched issues is `WATCHES` in `bridge/runpilot/issuewatch.py`; take an issue's line out when it closes.

### Looking into a game that plays

Commands that only read work on any live run, also while a scenario plays it or after a run was held: `rp call` with `state.get`, `state.sample`, `state.wait`, `game.status` or `capture.save`, and `rp events`, `rp logs`, `rp job` and `rp status`. `capture.save` puts its picture into the run's `frames` folder. A command that changes the game waits for its turn: `rp call` takes the session lease for it, and fails when a scenario or another program has that.

- `rp call <command> --no-wait` prints the job's id and leaves. `rp job <id>` says how the job goes, with its result once it is done. `--wait <seconds>` waits for the end, with exit code 1 if the job goes on after that, and `--cancel` ends it.
- `act` and `autopilot.start` go on only while their caller stays, so they don't take `--no-wait`. Run them in one shell and look from another.
- A game that nobody drives for 10 minutes ends by itself (`rp launch --orphan-minutes`, 0 for never). Reading doesn't count as driving.

### A list of steps in a live game

`rp do <file>` plays a list of steps in the live run. The steps are the ones of a scenario file, with the same names, checks and waits, and `rp do -` reads the list from stdin. Several calls take one program start that way:

```yaml
- teleport: {pos: [10, 5, -3]}
- tap: special
- wait_for: {event: kill, timeout_s: 10}
- call: {command: state.get, args: {sections: [player]}}
```

Each step prints one line: what it did, how long that took and what the game answered. A `call` step's answer is whole, or cut down to the `--fields` it has; any other is cut at 300 characters.

- The whole list is checked before the first step. A wrong step means nothing is played, with exit code 2.
- The first step that fails ends the list, with the reason and exit code 1.
- `rp do` has the session lease only while it plays and leaves the game open, so the next list goes on where this one stopped. What happened before the list doesn't count for its `wait_for` steps.

The MCP tool `do` plays the same list as a job.

### What rp prints

`rp` cleans what it prints, the JSON of `rp call`, errors, warnings and crashes included: the home folder reads `%USERPROFILE%`, and the user name, Steam name and ids, game profile names, e-mail addresses and run tokens are replaced or left out. `--raw` turns that off, for a person at the keyboard or a script that needs a full path; a run token stays out even then.

- `--tail <n>` prints only the newest records of `rp events` and `rp logs`, with the cursor line after them. With `rp call` and `rp job` it keeps the last entries of each list in the answer, and with any other command the last lines.
- `--fields <a,b.c>` prints only these fields of what `call`, `job`, `do`, `events` and `logs` answer, in the shape they have: `rp call state.get --fields player.hp,enemies.name`. A line before the answer names a field that isn't there. Records with none of the fields are counted, not printed.

So nothing has to go through another program to hide or shorten it, which would lose rp's exit code: 0 done, 1 failed or not a pass, 2 wrong arguments, 3 a run is held for a decision.

### Several runs in one game

A launch takes the better part of a minute and the next run in the same game a few seconds. So `rp scenario run` plays runs that need the same profile, files and level in one game, one after another: the repeats of `--times`, and variants of several files that have the same toggles. `run.end` leaves the run for the title and puts back what it was given.

- The next run gets a fresh game after 4 runs in one, an error, an inconclusive phase, a death, an unlock, a plugin setting that won't go back, a change in Steam's cloud copy, or when the PC is low on memory.
- A scenario that checks something a mod does once per game says `fresh: true`. One with `console_allow` gets its own launches unless it says `fresh: false`, because a mod's own commands can leave something switched on that nothing puts back.
- `--fresh` gives every run its own game. The report says when a run wasn't the first in its game, and a run in a fresh game is the final proof.

`--phase <name>` plays that phase and the ones it stands on: a phase called `setup` always, and those its `needs` names, as in `throw: {needs: [grab], steps: [...]}`. A set with phases left out says so and is never a pass for the scenario.

### What every scenario checks by itself

Three checks need no line in the file. They add a row only when they have something to say.

- `saves_unchanged`: no save, setting or cloud file changed.
- `startup_threw`: before the first run BepInEx could start every mod and patcher, and none had an error in its own `Awake`, `Start` or `OnEnable`. The row names the mod and quotes the error.
- `mod_applied`: no log line of a mod the scenario side-loads says `not applied` or `was skipped`. The row quotes the line. `- mod_applied: {except: ["<text>"]}` under `checks` lets a line through that is fine. A mod nobody heard is `no data`, a FAIL: the game's plugin list doesn't have it, and no line is from a log with its file's or its package's name. If it logs under another name, its `sideload` entry says so with `log: <name>`, or with `log: false` when it writes nothing. A variant that has the mods switched off gets no such row, because nothing could apply there.

A failed `startup_threw` or `mod_applied` comes first in the report, in the drafts and in what `rp scenario run` prints: nothing after a broken start means much. That holds for a run that broke off too. When the game ended or hangs, the set takes its last records from the run's folder, and a start that left none is `no data`. A scenario that shows a broken version says which variant breaks and which plugin breaks it, by GUID or name: `expect_startup_errors: {patch-off: <plugin>}`, or a list of plugins. That variant's row passes and still shows the error; when the error doesn't come, the row is INCONCLUSIVE, because nothing was broken. In any other variant the same error fails, so a patch has to stop it. `all` stands for every variant, and with one variant `expect_startup_errors: <plugin>` is enough. A `startup_threw: {expected: [<plugin>]}` among a variant's own checks counts instead of it.

### What was played

`results.json` keeps the scenario file a set was played from under `scenario_file`: its name, the sha256 of the file and its text, with personal values masked. The report shows all three, so a set still says what it tested after the file has changed. `sha256sum <file>` tells whether a file is the one that was played. Sets from before this say `Scenario file: not on record`.

### What PASS means

A set is PASS only when every variant ran and every row says PASS or LOOK (a frame for a person to look at). Any other word, one from a newer check for example, makes it INCONCLUSIVE.

A scenario whose own checks are only `saves_unchanged`, `single_player`, `pc_untouched`, `no_new_errors` and `plugin_loaded` never looked at what the mod does. Its set can still be PASS, and the report, the drafts and the last line of `rp scenario run` then say `no behaviour check: this shows the mod loads, not that it works`.

## MCP server

`bridge/rp_mcp.py` serves 16 tools over stdio: `status`, `profile_create`, `profile_toggle`, `launch`, `quit`, `run_start`, `setup`, `act`, `autopilot`, `do`, `observe`, `events`, `logs`, `check`, `scenario_run` and `report`. Results are short, start with the run's state and end with the tools that make sense next.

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
