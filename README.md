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

Needs Windows, Steam with Risk of Rain 2, Thunderstore Mod Manager with a profile to build from, the .NET SDK and Python 3 with PyYAML and mcp. Checks that open a picture file need Pillow too, and so do the tests; nothing else does. There is no venv and nothing to download: Python always runs as `python -B -I`.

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

It runs the core, member and guard suites at the same time, then the bridge suite, and ends `All suites passed`. One of those three that still runs after 5 minutes is ended and fails, and what the others found is shown all the same. Only some bridge files: `-Files test_scenario,test_rounds`.

The bridge's test files run side by side, each in its own process, through `tools/bridge_tests.py`: half the processors at a time and at most 8 (`--jobs <n>` changes it), the slowest of the last runs first. A file whose tests need something there is only one of on the PC, or measure time, has a line `ALONE = "why"`; such files run one at a time, next to the others. Each file gets a line when it ends, with its tests and seconds, and its whole output only when it fails or Ctrl+C ends it. A file that can't be imported, runs no test, ends without a summary or takes longer than 10 minutes is a failure too.

Before a commit: `python -B -I tools/redact_check.py --staged` must say `0 hits`.

## Quick start (CLI)

With `rp` standing for `python -B -I bridge/rp.py`:

1. `rp doctor <profile>`: every pre-flight check, launching nothing. Carry on when it ends `ready to launch`.
2. `rp profile create <name> --kind minimal --source Default --packages <Package-Folder> --sideload "<dll>|<folder under BepInEx>|<md5>"`: a lab profile with one mod set.
3. `rp scenario check scenarios/<name>.yaml`, then `rp scenario run scenarios/<name>.yaml`: each variant is launched, driven and graded. `run` takes several files, `--times <n>` to repeat them, and `--variant` and `--phase` to play part of one (below). Before the first launch it makes the lab ready for the file (below).

   `check` needs no game. It refuses a word that the game or a check doesn't know (a command, an argument, an event or its field, an `op`, a button) and names the nearest right one. It also refuses a name that nothing in the file makes: an `after:` without its `mark`, a spawn group no earlier step spawns, a watched event without its `watch`. It can't know the names of items, bodies, scenes and skills, or whether a wait will be met; only the game does.
4. `rp report <set id> --ring`: `report.md`, `report.html` and the drafts (`TESTING-round.md`, `issue-<n>.md`) in the lab's `results\<set id>\` folder, and the page on the Agentic OS ring.
5. By hand instead: `rp launch <profile> --reason "<why>"`, `rp call <command> --json-file <path>`, `rp do <steps.yaml>`, `rp job <id>`, `rp events`, `rp logs`, `rp status`, `rp stop`. `rp call combat.read` shows who hit whom, with what and for how much since the last mark.
6. Quick check without a scenario: `rp check <folder or package name> [--source Default] [--deps ...] [--base smoke]` builds a minimal lab profile with the mod and its dependencies (from `mods.yml`, `manifest.json` and `[BepInDependency]`), launches the game, plays one short stage with the autopilot, and reports whether the mod loaded, any errors with its name on them, and the start-up time it adds over the baseline profile in `boots.jsonl`.

A quick check records the mod load result and errors naming the mod in the result set. The CLI, report, drafts and MCP read the same verdict. A clean stage alone doesn't prove the mod's features worked.

An event check that expects zero matches needs evidence that the game sent events during the run. Startup records and watcher notices alone can't establish that.

After every stop, read the save line. It must say `Your saves and settings didn't change`.

`runs\<run id>\calls.jsonl` in the lab says what was asked of a game: a line for each call with the time, who made it (`rp`, `mcp`, or the step of a scenario or of `rp do`), the command, the names of its arguments, how it ended and how long it took.

A `screen` check hands a captured frame to a person: its row says LOOK and names the file. A row shows one frame, so a name that more than one step captures is refused. LOOK doesn't stop a PASS, so `rp scenario run` (and the `check` tool) prints one line per variant with the frames that a person still has to judge. A black frame (a mean brightness under 3 of 255) shows nothing, so its row fails with `no data`, the brightness, and how much of the game's fade to black was left. With a second picture to compare, the check grades itself:

```yaml
- screen: {frame: after, differs_from: before, region: [0.4, 0.3, 0.2, 0.4], min_changed: 0.4}
- screen: {frame: after, matches: "%USERPROFILE%/RoR2TestLab/references/flower.jpg", region: [0.2, 0.6, 0.1, 0.2], max_changed: 0.08}
```

- `differs_from` names another captured frame and passes when at least `min_changed` of the pixels changed; `matches` names a reference picture and passes when at most `max_changed` did. A check has to name its own share, because a view also changes by itself: on the pictures on record in up to 3.4% of the whole picture, in up to 27% of the first region above, where the monsters move, and in about 1% of the second, where nothing moves. Another view changes 30% of the whole picture and more.
- To find the share, play the scenario once with the thing and once without it. Each row's evidence says how much changed, and a good share lies well between the two. `rp scenario check` refuses a check without a share, and a `min_changed` of 3.4% or less without a `region`.
- `region` is `[x, y, width, height]` in fractions of the picture. Name one around the thing you look for: over the whole picture a small thing is lost in what changes by itself. So `matches` without a region only says that the view is the same, with or without the thing, and its row says so too.
- The pictures are compared at 640x360, and a pixel has changed when its red, green or blue differs by more than 24. The row's evidence names the share and both files.
- Two pictures of different `size` are `no data`, a reference included, because scaling alone changes fine detail: one picture saved at `m` and at `s` differed in 2% of its pixels, and in 17% of one region.
- A picture that is missing, black, unreadable or still under the game's fade is `no data`, never a pass, and so is a comparison without Pillow. So is a captured frame that doesn't say how much of the fade was left, because a half-faded picture differs all over: a plugin from an older build took it, so run `tools/build.ps1` and `rp profile refresh <name>`.
- A reference is a captured frame that a person looked at and copied out of its run folder. Its path starts with `%USERPROFILE%` (in quotes) or is relative to the scenario file. It has to lie outside every git tree, because a picture of the game stays out of a repo. `rp scenario check` refuses one that doesn't, and says when the picture isn't there yet.

A scenario can request mod files with `collect: ['BepInEx/trace*.json']`. RunPilot snapshots matching files before launch, including background launches. It reuses a game only when that snapshot covers the requested patterns. When a shared game stops, each set lists the files and missing patterns for its own requests. Collection covers the whole game process. Use separate fresh launches when identical patterns need to distinguish individual runs.

Before its first launch, `rp scenario run` makes the lab ready for the file:

- It builds the profile when there is none, and builds it again when its kind, source, packages or sideloads differ from what the file asks for. An empty `packages` list isn't compared: a minimal profile keeps the packages it has. When there is none yet, the list has to name them, or you make the profile yourself first (step 2 above). A rebuild copies the mods as the source profile has them now, so it also takes in what was updated there since, and names it.
- It turns on what is off in the profile, such as a patch that an earlier run left off, unless one of the file's variants toggles it. To play without a mod, toggle it in a variant. Mods that may write outside the profile stay off: a build names the ones it turns off, and a sideload that may is refused.
- It puts this checkout's RunPilot build in.
- It runs the member check when that isn't on record for this game build.

Each thing it does is one line on screen, one entry in the set's `prepared` and one line in `report.md`. It refuses while a run is live, and between two variants only their toggles change. A file that the lab can't be made ready for isn't played; the others are. With `--as-is` it changes nothing: when something differs the file isn't played, and a line says what differs and names the command for it, or what would stop that one. Use that for a series of rounds that must all test one build.

Each variant's `build` in `results.json` says which files ran: the hashes of RunPilot's own files and of every sideload, read from the profile's marker once the game was up. A sideload that was turned off has `on: false`: it is in the profile but didn't load. The md5 in the drafts comes from there, not from the scenario file, and is that of a sideload that was on in at least one variant. When the profile isn't what the file and the variant ask for by then, for instance because another run changed it while this one waited to launch, the variant fails and says what differs. Two variants with different builds are not comparable.

A variant's `settings` lists the settings of the sideloaded plugins whose saved value isn't the build's default, as that boot wrote them; the report and the drafts name them. A lab profile gets its config files from the source profile, so a scenario plays the settings saved there, not what a new player gets. `settings_unread` names the DLLs this can't cover: a patcher, which has no plugin GUID, and a plugin without a `<GUID>.cfg`, which has no settings or keeps them in a file with another name. `report.md` names those too, and a DLL that was off in every variant; it says that no setting differs only when they were read.

A sideload in a scenario file has `from` (the DLL), `to` (a folder under the profile's `BepInEx`) and `md5`, which pins the build. Leave `md5` out, or write `auto`, to test the file as it is when the run starts.

`rp selftest <profile>` proves the safety layers on this PC (about 15 minutes). `scenarios/ancientscepter-flower.yaml` is a worked A/B scenario.

`rp issues` says where the open issues that show only once in a while stand. Every finished round goes into a ledger in the lab (`issue-watch.jsonl`, which outlives the run folders), whatever the round was run for. Each watched issue gets one line: the rounds it showed in, the last of them, and its clean streak against its done-when. `rp scenario run` prints the same lines after a set with an autopilot round. The last line is the pace: the game seconds each stage took until the teleporter was started, until its boss was dead and until the zone was charged, and those spent saving up and looting, as the median of the last ten rounds without a shortcut and for the last round. A round in which the game ran faster than 1x at any time counts for no issue. One that took less loot doesn't count for the two issues on loot, nor one whose charge ended with the boss for the one on the charge. It posts and closes nothing. The list of watched issues is `WATCHES` in `bridge/runpilot/issuewatch.py`; take an issue's line out when it closes.

`rp boots` says what each stage of a start takes: the last launch, the median of the launches on file, and how many launches that is (`--profile <name>`, `--last <n>`). Every launch leaves its line in the lab's `boots.jsonl` when its run is collected. `rp launch` ends with the short form, `ready in 41 s: 2 to the process, 14 to patch, 22 to load, 3 to the title`. It also says when a stage took much longer than that profile's median, when the log stood still for over 3 s before RunPilot was armed (with the line that came next), and when the PC was more than 85% busy.

The lab's start takes shortcuts a player's doesn't: no intro, no survivor loaded before something shows it, and so on (`docs/PROTOCOL.md`, section 1, lists them). `rp launch <profile> --reason "<why>" --start game` starts the game its own way, with none of them, and `--without splash,assets` leaves some out. A scenario says the same with `start: game` or `start: {without: [splash, assets]}`, for a problem that shows only in a normal start. The result set and its report then say so. `rp boots --start game`, `--without splash,assets` or `--start lab` shows the launches of one kind, which is how a shortcut is timed.

### Benchmark the autopilot

Use the same seed and opening scene for each survivor before comparing their results. From the repo root:

```powershell
python -B -I bridge/rp.py benchmark --seed 708035 --survivors CommandoBody HuntressBody MercBody --stages 2
python -B -I bridge/rp.py benchmark --replay scenarios/autopilot-benchmark.json
python -B -I bridge/rp.py benchmark --seeds 20 --survivors all --stages 2 --dry-run
```

The first command runs three trials. The replay uses the nine cases behind issues #106 through #111.
The last command previews a large study. Remove `--dry-run` to start it. With 20 survivors this is 400 trials
and can take days. A dry run shows the Commando cases for `all`. The first real Commando trial supplies
the game's visible survivor catalog, counts toward the results and expands the saved plan.

- `--seeds N` draws distinct random seeds. Repeat `--seed N` to specify them yourself. Defaults are one random
  seed and three survivors (Commando, Huntress and Mercenary).
- `--maps` takes starting scene names. By default the command rotates golemplains, blackbeach and snowyforest
  across seeds. Add `--cross` to test every seed on every listed map. The game picks subsequent stages.
- `--stages N` asks for one to five stage clears. The default is one. Each uses Easy, L0, no pod, full loot
  and a normal teleporter charge. `--speed` defaults to 1. Values 2 and 3 are for faster checks and can change timing.
- The normal offline scenario runner handles profile preparation, launch checks, input control and cleanup.
  The benchmark scores confirmed boss defeats, charges, stage changes and deaths. A 100% meter on its own
  does not prove a clear. A missing or mismatched record is incomplete. A held game stops the benchmark.
- Look under the lab's `benchmarks/<id>/` for `index.html`, `results.json`, `plan.json`, the generated scenarios
  and local Markdown issue drafts for patterns seen in two or more scored trials. Nothing is posted.
  The dashboard updates after each batch of up to four games. Exit 0 requires every trial to pass on a
  consistent build. Gameplay losses, incomplete results and mixed builds exit 1. A held run exits 3.
- Use `rp benchmark --replay <path-to-plan.json>` for a fresh run. To continue after a batch, use
  `rp benchmark --resume <id>`. This rechecks saved results, keeps losses, and starts a new folder for
  the combined report. Keep the original lab result sets available. The lab's normal hold rules apply.
  Use `--dry-run` with either option to preview the remaining work.

#### How the pilot chooses

Combat presets live in `plugin/RunPilot.Core/CombatStyle.cs`. They assume each survivor's usual loadout.
Commando keeps 12–25 m, Huntress favors 16–28 m, and Mercenary closes to 1.5–4 m.
Huntress keeps firing while backing away or strafing and can sprint for cover during a nova.
Unknown bodies fall back to Commando. Alternate skills and transformations can need different tuning.
The pilot favors a visible teleporter boss unless a nearby enemy or a retreat takes priority.

A heavy hit, low health or a recognized attack can start a retreat. The pilot tries to cross the Stone
Titan's beam and move away from the Wandering Vagrant's nova. A brief loss of sight no longer cancels an
escape. Movement checks the proposed direction for a drop before committing a step. Inside a charging
zone the pilot can wait in place. A recently bought chest gets a short pickup window when safe.
At an idle teleporter a full-loot pilot below level 3 with no visible gear, or one low on health,
can wait for preparation until 150 game seconds into the stage.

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
- `--fields <a,b.c>` prints only these fields of what `call`, `job`, `do`, `events` and `logs` answer, in the shape they have: `rp call state.get --fields player.hp,enemies.nearest.body`. A line before the answer names a field that isn't there. Records with none of the fields are counted, not printed.

So nothing has to go through another program to hide or shorten it, which would lose rp's exit code: 0 done, 1 failed or not a pass, 2 wrong arguments, 3 a run is held for a decision.

### Several runs in one game

A launch takes the better part of a minute and the next run in the same game a few seconds. So `rp scenario run` plays runs that need the same profile, files, level and start in one game, one after another: the repeats of `--times`, and variants of several files that have the same toggles. `run.end` leaves the run for the title and puts back what it was given.

- The next run gets a fresh game after 4 runs in one, an error, an inconclusive phase, a death, an unlock, or when the game has grown while the PC is low on memory.
- A change in Steam's cloud copy holds the run for your decision, and nothing more is played.
- A run that sets a plugin setting (`config.set`) goes back to the title before its game stops too, which takes 5 to 10 s and puts the setting back. A setting that won't go back, or may not have, ends the play with a line that names it: the mods keep their settings in the lab's profile, so the next launch would start with it.
- Nothing more is played after a save check that isn't clean, also when a failed launch made it, or after a game that ended itself because a lobby appeared. The lobby fails the run it came in; the runs before it keep their result.
- After a crash the watcher checks the saves once more, some minutes after Steam goes quiet. The play waits for that check, also after the last game, and it counts for every run of the crashed game.
- What the game and the mods wrote before its first `run.start` is in the result of every run of that game, marked `boot`, and is graded in each. So an error from the start fails the third run as it fails the first.
- A scenario that checks something a mod does once per game says `fresh: true`. One that sends or allows console commands (`console`, `console.run`, `console_allow`) gets its own launches unless it says `fresh: false`, because a command can leave something switched on that nothing puts back.
- `--fresh` gives every run its own game. The report says when a run wasn't the first in its game, and a run in a fresh game is the final proof.
- `--keep` leaves the last game warm at the title (`run.end`, after checking Steam's cloud copy) so the next `rp scenario run` with the same profile, build, toggles, level and start attaches without a launch. When the game eventually ends (`rp stop`, a later non-`--keep` or mismatching run, or the orphan exit), the same save check runs and updates every result set played in it. A kept game never gives the final verdict on a fix: its set grades INCONCLUSIVE (never PASS) even after a clean save check; run with `--fresh` for the final proof.
- `--keep-on-fail` leaves a failed step's run open for inspection (`rp call`, `rp do`, `rp events`, `rp logs`) instead of closing it. New launches are refused until `rp stop <run>` ends it and checks the saves.
- `--prelaunch` starts the next launch right after a clean stop and save check while the last result is graded and read, and `rp launch <profile> --reason "<why>" --no-wait` starts a game in the background and returns its run id at once; the next matching `rp scenario run` waits for it instead of starting from scratch.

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

`bridge/rp_mcp.py` serves 16 tools over stdio: `status`, `profile_create`, `profile_toggle`, `launch`, `quit`, `run_start`, `setup`, `act`, `autopilot`, `do`, `observe`, `events`, `logs`, `check`, `scenario_run` and `report`. Results are short, start with the run's state and end with the tools that make sense next.

With `image=true`, `observe` attaches the saved JPEG and reports its frame number and game time. If RunPilot can't save or verify the file, it labels the fallback image as an unsaved live capture. The state read follows the image.

Register it for this repo folder only. Run this from the repo folder in PowerShell, which writes both paths out in full (the MCP config doesn't expand `%...%`):

```powershell
claude mcp add -s local runpilot -- "$env:LOCALAPPDATA\Python\bin\python.exe" -B -I "$env:USERPROFILE\Projects\RunPilot\bridge\rp_mcp.py"
```

The `autopilot` tool starts a job that plays by itself: it fights what it can see, picks up items, buys chests it can pay for, starts the teleporter, stays in its zone, and leaves. It only walks, aims and presses buttons, like a player. `until` ends it at a stage number, after a number of game seconds, or on an event, which `match` can narrow down by the event's fields; `stop` ends it early. `loot` says how much of the round goes into chests and items: `full` (the default), `near` (only what lies close by or on the way) or `none`. `speed` (1 to 3) runs the game faster for the round and puts 1 back after it. A round that gets nowhere any more (paused by somebody, or nothing moving forward for minutes) ends early and says why. In a scenario it is the `autopilot` step: `scenarios/autopilot-stage2.yaml` plays two stages the way a player would, `autopilot-quick.yaml` plays them with every shortcut on, and `autopilot-stage2-direct.yaml` starts on stage 2 with what a round that played stage 1 has there.

See `docs/superpowers/specs/2026-12-08-runpilot-design.md` for the design. `docs/PROTOCOL.md` is the game API, and `docs/gotchas.md` is the running list of things that went wrong and their fixes.

## GitHub workflows

- `.github/workflows/tests.yml` (`Tests`): runs `tools/run_tests.ps1 -Only bridge` on `windows-latest` for every pull request, push to `main` and manual run; writes nothing and needs no game install or API key.
- `.github/workflows/claude-review.yml` (`Claude review`): posts one automatic review comment checking the diff against `CLAUDE.md` and for bugs when a non-draft pull request is opened, reopened or marked ready (drafts are skipped, and later pushes don't start another review).
- `.github/workflows/claude.yml` (`Claude on request`): answers `@claude` mentions in comments or reviews from someone with write access (on their own or Claude's issues and non-fork pull requests); comments and can push fixes to the pull request's own branch (or a new branch for an issue), never to `main`, and can't run builds or tests.
- `.github/workflows/claude-ci-fix.yml` (`Claude fixes failed checks`): runs when a `CI`, `Tests` or `Build` workflow fails on a non-fork pull request (at most one try per push by a person); comments on the pull request and pushes a fix to its branch when the pull request caused the failure and the fix is clear.
- `.github/workflows/claude-conflict-fix.yml` (`Claude fixes merge conflicts`): checks open non-draft pull requests after each push to `main` (up to 3 per push, no Claude run when none conflict) and runs by hand for one pull request number; merges `main` into a conflicting pull request's branch and comments when clear, or aborts and comments on a judgment call.
- `.github/workflows/claude-issue-review.yml` (`Claude issue review`): runs when someone with write access opens an issue, weekly on Mondays at 14:00 UTC for open issues with new activity and by hand (skips `roadmap` issues and the repo-audit issue); posts a review comment as `github-actions[bot]` and changes no code, labels or issues.
- `.github/workflows/claude-audit.yml` (`Claude repo audit`): runs weekly on Mondays at 13:00 UTC and by hand; reads `main` and opens or comments on the single repo-audit issue without changing code, branches or labels.

Each Claude workflow run is paid from the `ANTHROPIC_API_KEY` Actions secret. All of them except `claude-issue-review.yml` also need the Claude GitHub App installed on the repo.
