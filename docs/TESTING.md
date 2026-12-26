# Testing with RunPilot

Start with the [quick start](../README.md#quick-start) to build the plugin and create the `smoke` profile. Run commands in PowerShell from the repository root. Command fragments such as `status` are arguments to `python -B -I bridge/rp.py`.

## Choose a test

| Question | Start here |
| --- | --- |
| Does a mod load? | `check <package>` builds a minimal profile with dependencies, plays a short stage, and lists load errors and startup time against the baseline. |
| Can I reproduce a specific bug? | Copy [smoke.yaml](../scenarios/smoke.yaml). Pin the starting conditions and write a check for the symptom. |
| Did the patch fix it? | Follow the [Ancient Scepter example](../scenarios/ancientscepter-flower.yaml) to run the same steps with the patch off and on. |
| Will a mod update break my pack? | [Test the updates](#test-updates-before-you-install-them) on a copy of the pack. `gate run` says which to install and which to hold. |
| Does the issue recur during normal play? | Use [stage one](../scenarios/autopilot-stage1.yaml) or [stage two](../scenarios/autopilot-stage2.yaml). The autopilot fights, loots, and charges the teleporter. |
| Does the latest build meet #49? | Run `scenario run scenarios/autopilot-stage2.yaml --times 10` and read `issues`. The historical line counts completed charges across runs. The separate seed-7 line checks the latest ten saved attempts of the original scenario at 1× on one game and plugin build. Each needs a passing verdict, all three safety checks, no dropped events or logs, stage three reached and a stage-two charge under 120 seconds including time waiting for the boss. A death, a changed build or missing evidence breaks the streak. |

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

### Prove that a patch changes a symptom

Start with the bug report in the mod repository. Record its issue in `issue`, and related cases in
`regression`. Pin the dependencies, sideload and build hash. Use two named variants to turn the
patch off and on. Give both the same seed, loadout, stage and actions. The survivor can be a custom
body. Choose an assertion that measures what the mod promises, even if the player never clears a stage.

A `contrasts` entry measures the same thing on both sides and names the expected result for each.
This excerpt from [Ancient Scepter](../scenarios/ancientscepter-flower.yaml) checks a flower whose
owner disappears before the first pulse. The scenario records the same debuff on the same group
after the same mark.

```yaml
contrasts:
  late-start-root:
    series: {of: group-a.buffs.bdEntangle, after: respawn-a}
    outcomes:
      patch-off: {expect: never}
      patch-on: {expect: present_on_all}
```

| Mod behavior | Shared measurement | What can change in each outcome |
| --- | --- | --- |
| A delayed effect, a custom buff or an item's stat change | `series` with a target, field and window | `expect`, `min`, `max`, `first`, `last`, `change` |
| A skill enters a state or an item drops | `event` with a kind and optional match | `min`, `max` |
| A mod callback or sound fires | `calls` with the watched name and window | `min`, `max` |
| A step returns a value from a mod | `state` with a result path | `op`, `value` |
| A specific exception recurs | `log` with the same filters | `min`, `max` |

Keep triggers and selectors in the shared measurement. Both named variants must exist, use different
toggles and request different outcomes. RunPilot starts each in a fresh game and verifies the recorded
toggles. An observation must meet its own outcome and must not satisfy the opposite outcome. Missing
samples, incomplete recordings or an unexecuted side cannot prove a fix. A zero count after a mark
requires evidence that recording continued. Include an independent check that the action actually
occurred. For an intermittent failure, use `--times` and review every pair.

```powershell
python -B -I bridge/rp.py scenario check scenarios/ancientscepter-flower.yaml
python -B -I bridge/rp.py scenario run scenarios/ancientscepter-flower.yaml --fresh
```

Read the named rows in the report alongside the build hashes, comparison verdict and safety checks.
If both sides exhibit the bug, inspect the patch and make the change in the owning mod's source.
Rebuild it and deliberately update its pin. If neither side exhibits the bug, verify the setup,
the trigger and the upstream mod version before claiming a fix. Keep the failing result and the
new result together in the mod's issue. Repeat related scenarios after the fix. A mod's own watcher
can supply additional evidence for specialized behavior such as a mount or a custom animation.

Autopilot benchmarks score survival separately. Their same-process reset applies only to compatible
benchmark jobs. A paired mod scenario always isolates the variants, including startup behavior.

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

For a specific Wildborn regression, pass `--require-check N` once per required row from that build's
watcher. In the riding scenario, 150 checks the mounted leap, 152 checks the automatic timeout
and 153 checks the early dismount. Verify the row titles when switching watcher versions.

```powershell
python -B -I tools/wildborn_lab.py run ..\wildborn-worktrees\round-60 scenarios/wildborn-ride.yaml --require-check 150 --require-check 152 --require-check 153
python -B -I tools/wildborn_lab.py table wildborn-ride- --require-check 152
```

Every selected check must appear exactly once with `PASS` in **each trace**. `LOOK` requires human
review. A missing, duplicated or unobserved row fails the requested check. Other unrelated rows can
still lack data. A failing watcher, a failed row anywhere or an incomplete run still fails the test.
The runner saves the requested numbers with the result under `required-checks.json`. The table adds
its own requirements to the saved ones, so a later summary cannot silently drop an earlier requirement.
Without a selection, existing smoke tests keep their general coverage rules.

### Wildborn companion recovery

Run the round 61 build with its own watcher from the same checkout.

```powershell
python -B -I tools/wildborn_lab.py run ..\wildborn-worktrees\round-61 scenarios/wildborn-slide.yaml
python -B -I tools/wildborn_lab.py table wildborn-slide-
```

This test holds the player still and compares `wildborn_slideoff 0` with the default speed of 8.
Both use one pinned build. The slide setting is a live command in the isolated lab.
The first four watcher rows must pass, covering contact, rest, fighting and a landing on the player's side.
The runner reads the matching trace again when grading a saved run.

The control must stay on the player for over a second. With sliding enabled, require the beast to
step off within a second and rest on the ground within healing range until it reaches at least
half health. Test once without enemies and again with enemies nearby. A new health command cannot
complete a previous rest. A missed landing, forced placement, missing heal, watcher error or
unobserved control needs investigation. These automated results leave the owner's playtest open.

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

## Test updates before you install them

`gate` plays your whole mod pack in the lab without and with the updates that are waiting. It compares the errors, and when
something breaks it searches for the update that did it. It only reads your mod manager profiles and installs nothing.
It plays Risk of Rain 2's pack only, and refuses another game named with `--game` or `RUNPILOT_GAME`.

### Make the updates profile

Do this once in Thunderstore Mod Manager.

1. Select `Default`, then **Settings > Profile > Export as a file**.
2. In the profile list, choose **Import / Update > From file > Import new profile** and name it `Updates`.
3. Select `Updates` and press **Update all**. Leave `Default` as it is.

For the next round of updates, press **Update all** in `Updates` again. An export leaves out mods you added by hand. That's fine:
the gate takes only the updated packages from `Updates` and everything else from `Default`.

### Run the gate

```powershell
python -B -I bridge/rp.py gate plan
python -B -I bridge/rp.py gate run
```

`plan` lists the updates, the most launches the test can take and the disk space it needs. It starts no game. Other profile names
go in `--source` and `--updates`.

| Command | What it does |
| --- | --- |
| `gate run` | Plays the pack twice without the updates and twice with them, a third time with them if an error came only once, and searches for the cause of a break. |
| `gate game` | After a game update, plays the pack as it is and compares it with runs from the build before. It needs two of those on file. |
| `gate last` | Shows the last result again. |
| `gate ignore <signature> --why "<reason>"` | Stops counting an error you know is harmless. The report lists the signatures. |

Expect up to five launches, and up to eight more for a search. With about 170 mods, five launches took 37 minutes, and a test that
found a bad update took seven launches and 46 minutes. The game used 11 to 12 GB of memory. Leave both profiles alone while the
gate runs. Complete runs go on file, and a later gate with the same pack and builds reuses them. `--fresh` plays them again.

### Read the verdict

| Word | Meaning | Exit code |
| --- | --- | --- |
| `clear` | No new errors with this update in the runs listed next to it. | `0` |
| `hold` | The pack breaks with this update. The line names the error. | `1` |
| `not tested` | The gate can't say. The reason is next to it. | `4` |

The exit code is for the whole gate. A `0` can still list single updates as `not tested`, so read the list. A run held for your
decision returns `3`.

**`clear` means no new errors. It doesn't mean the pack plays the same.** The gate can't see:

- multiplayer, or how a mod looks
- a change in balance or behavior that logs nothing
- anything the autopilot doesn't reach as Commando in three minutes, such as late stages and most bosses
- packages the lab keeps off, such as ProperSave and mods that write outside the profile
- an old and a new package of the same mod that now [load side by side](gotchas.md)

The report opens from `gate\<gate-id>\index.html` in the lab folder. Every run adds a row to `update-gate.jsonl`.

## Benchmark the autopilot

The standard study uses **three survivors** on the same seed and opening scene.
Commando covers mid-range play, Huntress covers mobile ranged play and Mercenary covers melee.
From the repository root, run the trio on a random seed with one command.

```powershell
python -B -I bridge/rp.py benchmark
```

Use `--survivors` to replace the trio, or include `core` to add an optional fourth.
These examples preview the selection. Remove `--dry-run` to play.

```powershell
python -B -I bridge/rp.py benchmark --survivors Commando Mercenary --seed 905095 --dry-run
python -B -I bridge/rp.py benchmark --survivors core Bandit --seed 905095 --dry-run
python -B -I bridge/rp.py benchmark --survivors Loader "Void Fiend" --dry-run
```

Names are case-insensitive. Exact body IDs such as `MercBody` also work. Only survivors installed in the
benchmark's minimal lab profile can play. To exercise a modded survivor in another profile, run an
autopilot scenario in that profile. The same skill detection applies.

To change survivors between runs and repeat the same matrix in a single command, use

```powershell
python -B -I bridge/rp.py benchmark --seed 708035 --survivors Mercenary Huntress --repeat 2 --reuse-after-loss
```

Each case gets a new run, a separate result and a check of the survivor, seed and opening scene. Compatible
trials already share a process after a clear, up to four per game. By default a death starts a fresh game.
`--reuse-after-loss` also allows a confirmed ordinary player loss to return to the title for the next case.
The loss still counts. The bridge checks for a complete trace, a successful reset, a destroyed run,
restored settings and unchanged unlocks. Uncertain resets require a new launch. The lab protections and
final save checks still apply to every result. A held game stops the batch.

A later trial's raw result records `game.nth` and, after a verified loss reset, `game.afterLoss`.
The benchmark page counts launches and same-game starts, including starts after verified losses.
It reports median launch, return attempt and run start times in wall seconds. Each trial with a known slot
keeps its own measurements in `results.json` under `session`. Missing times stay empty.
Use the same option for both sides of a timing comparison. Repeat it on `--resume` or `--replay` if desired.

For a repeatable three-survivor regression check, use `--replay scenarios/autopilot-benchmark.json`.
It contains the nine cases behind issues #106 through #111. Saved plans retain their original selection.

### Continue a study

Use `python -B -I bridge/rp.py benchmark --list` to find a study or copy the ID printed at the pause.
Resume checks each archived result against the original plan,
keeps confirmed wins and losses, and retries gaps. Each invocation writes a new folder. Use the newest ID
next time and keep the original lab results. A limit counts only new trials. Omitting it runs the remainder.

```powershell
$study = Read-Host "Latest benchmark ID"
python -B -I bridge/rp.py benchmark --resume $study --limit 4 --dry-run
python -B -I bridge/rp.py benchmark --resume $study --limit 4
```

### Screen an autopilot change quickly

Run `rp benchmark --quick --dry-run` to preview four one-stage trials on three maps. Run
`rp benchmark --quick --limit 1` to try Mercenary first, or `rp benchmark --quick` for all four.
This uses the ordinary safety checks and normal loot and charge rules at 3x. The two Mercenary
cases exercise different routes. Huntress and Commando provide ranged comparisons. A given
enemy, drop or boss is never guaranteed. Compare only with the same plan at the same speed.
Replay any promising change at 1x before the release study. The short run cannot satisfy a release gate.

### Start at the boss fight

Most of a stage's time goes by before its teleporter starts, and most losses come after. To test a change to how the
pilot fights, start every trial at a boss fight that an earlier study reached.

```powershell
$study = Read-Host "ID of a benchmark with whole rounds"
python -B -I bridge/rp.py benchmark --fights $study --dry-run
python -B -I bridge/rp.py benchmark --fights $study --limit 4
```

Give several IDs to gather more fights. Every scored round adds one for each teleporter it started, won or lost,
as long as its events show what the player had. After a pickup that an older plugin recorded without a name it adds none.
A stage is skipped when the game may have renewed a used-up item on the way there and nothing recorded shows it.

A fight brings its own survivor, seed, map and stage. You can choose `--repeat` and `--speed`, which is the recorded one
by default.

A trial starts the same seed, goes to that stage, gives the pilot the recorded level, items, equipment and clock,
puts it at the teleporter and starts it. From there the pilot plays to the next stage under the usual rules. Its time
counts from the start of the charge.

A trial counts only when the game shows that it began as recorded: the same stages, level, items and equipment, and a
charge within 15 seconds of the recorded clock, with the player alive and no item lost before it. Otherwise it stays
incomplete, and the batch stops after the game it was played in.

A fight isn't the whole round. The enemies that were on the map when the recorded charge began aren't copied, nor are
the money, the progress to the next level or the health an Infusion had collected. The pilot starts at full health.
Nothing here tests looting or the way to the teleporter.

So a fight is a little harder than the round it came from. In 40 fights played next to their recorded rounds, the boss
was always the same, the charge began within half a second of the recorded clock, and 31 ended with the same result (13
won, against 16 of the recorded ones). But the pilot's health fell lower in the first 30 seconds in 28 of them and
stayed higher in 9.

Use it to find out quickly whether a change is worth more time, then confirm the change in whole rounds. To compare two
builds, replay the saved `plan.json` on the second one, so that both get the same start. A fight is never paired with a
whole round, and its win rate says nothing about theirs.

### Design a study

- `--seeds N` draws distinct random seeds. Repeat `--seed N` to specify them yourself. Defaults are one random
  seed and three survivors (Commando, Huntress and Mercenary).
- `--survivors all` explicitly requests the complete live catalog. The first Commando trial supplies the
  roster and counts toward the results. A preview can only show Commando before discovery.
- `--repeat N` repeats the entire new matrix in order using the same seeds. For example,
  `--seed 708035 --survivors HuntressBody MercBody --repeat 3` gives six trials. The plan limit is 1,000 trials.
- `--maps` takes starting scene names. By default the command rotates golemplains, blackbeach and snowyforest
  across seeds. Add `--cross` to test every seed on every listed map. The game picks subsequent stages.
- `--stages N` asks for one to five stage clears. The default is one. Each uses Easy, L0, no pod, full loot
  and a normal teleporter charge. `--speed` defaults to 1. Values 2 and 3 are for faster checks and can change timing.
- The normal offline scenario runner handles profile preparation, launch checks, input control and cleanup.
  The benchmark scores confirmed boss defeats, charges, stage changes and deaths. A 100% meter on its own
  does not prove a clear. The in-game 300-second no-progress guard also counts as a gameplay loss when its
  event, stage, exact scenario error, clean game exit and safety checks agree. The scenario remains failed.
  This keeps a stalled attempt in the denominator on resume. Generic timeouts and missing or mismatched
  records stay incomplete. A held game stops the benchmark.

### Read the results

Open `index.html` in the lab's `benchmarks/<id>/` folder. It updates after each batch of up to four trials.
Search by survivor, scene, seed or flag and filter by outcome. Scores exclude unfinished trials. The coverage
table includes every planned survivor and map. To rebuild a report from archived evidence without starting
a game, use `python -B -I bridge/rp.py benchmark --report $study`. This writes a new snapshot.

| File | What it contains |
| --- | --- |
| `plan.json` | Every requested trial in replay order, including repeats and pending cases |
| `results.json` | Trial outcomes, game and plugin builds, result IDs, timing and flags |
| `stages.csv` | One row per attempted stage in scored trials, with timings in game seconds |
| `losses.json`, `flagged.json` | Replay plans for losses and flagged trials, including flagged passes. Empty subsets are omitted. |
| `draft-*.md` | Local issue drafts for a flag seen in two or more scored trials. Nothing is posted. |

Zone samples are about ten game seconds apart. A flat charge spans consecutive samples with the same
rounded meter reading. The outside count uses recorded distances beyond one zone radius. A pickup during
a reward window is a timing observation. A confirmed match also needs a known chest item, a player pickup
with the same item name during the window and a matching reward event. Two identical items can still be
ambiguous. Inspect unmatched purchases for reachability before grading the 95% target.

For a live boss at full charge, `boss_searches` counts recorded walks toward the boss, the center or the
last sighting. A walk that a fight interrupts counts once. Logs from older builds count each resumption, so
don't compare this number across that change. `boss_reacquisitions` counts later visible readings, once per
group of searches without sight. `first_search_to_sight_s` starts with the first request. `full_to_boss_s`
starts with the first full meter sample and ends with boss defeat. A blank means no request or insufficient
observations. Regaining sight after a request does not establish which movement restored it. These fields
do not affect scoring.

### Investigate failures and check reliability

Each scored stage includes the last goal, final retreat duration, cover attempts, last visible boss health,
primary fire time against the boss and sampled player damage to the teleporter squad. These use different
signals. Issuing fire can miss, and reported damage may include overkill. Older traces show blanks for
unknown measurements. Follow-up suggestions link symptoms to issue numbers. A fall shortly before death
needs manual review before attributing the death to movement. A long charge alone cannot identify a route bug.

Run the fixed nine-case regression suite before the longer study. Inspect the final report even after
a nonzero exit. A scored player loss is a valid observation. Resolve incomplete runs before continuing.

```powershell
python -B -I bridge/rp.py benchmark --replay scenarios/autopilot-benchmark.json
python -B -I bridge/rp.py benchmark --seeds 10 --stages 2 --speed 1
```

The dashboard and `results.json` include milestone totals for a complete two-stage, single-build study
of the core trio on ten matched seeds at normal speed. Expect at least 27 first-stage clears and 24 full
passes. A missing or slow second charge breaks the current streak of ten charges under 120 seconds.
Review ledge deaths in the regression set separately. Keep the saved plan for comparisons.

### Compare two builds

For an independent comparison, replay the baseline plan on the new build. Set `$lab` to the lab directory
if you use a custom location. Replace `plan.json` with `losses.json` or `flagged.json` for a targeted retest.

```powershell
$lab = Join-Path $env:USERPROFILE RoR2TestLab
$before = Read-Host "Baseline benchmark ID"
$plan = Join-Path $lab "benchmarks\$before\plan.json"
python -B -I bridge/rp.py benchmark --replay $plan --limit 4
$after = Read-Host "Replay benchmark ID"
python -B -I bridge/rp.py benchmark --compare $before $after
```

Comparison runs offline. It rechecks archived evidence and matches survivor, seed, opening scene, stage goal,
speed and occurrence in plan order. Use full plans to preserve repeat numbers. A subset starts numbering
repeats from one again. Unmatched or incomplete cases are counted separately. The report rejects shared
results, mixed builds within a study and different game versions between studies.

### Check whether a boss warning was observed

Open a trial in a benchmark or comparison report to see Nova and Laser samples during charging.
Run `benchmark --report ID` to recheck a saved study offline. Each row shows the first observed sample
in a sequence, health fractions, a cover request active at that sample or started within five game
seconds, and survival through those five seconds. A request cannot prove the survivor reached cover.
Repeated heartbeats count once. Another window of the same kind requires an intervening change in
the observed warning and more than five seconds since the last window began.

Damage totals use summaries ending **more than one and at most four game seconds** after the sample,
up to death or the end of observation. The first second can include earlier hits. These are sampled
amounts from all incoming attacks and damage to the boss group. They cannot identify which attack
hit. Compare sample counts too. Missing summaries leave the value unknown, while a recorded zero
remains zero. A short observation without a death leaves five-second survival unknown.

### Check cover at a Nova impact

In a trial with a **Nova impacts** table, read each detonation separately. The table also includes
blasts the pilot never saw coming. For a tracked charge, zero searches means the pilot never looked
for a route. Several searches and zero routes means the cover search found no eligible destination.
A selected route can still leave the player exposed. Compare the line from the planning position
with the live lines to the player's centre and main hurt box. The game's blast list determines
contact. Damage is the sum of matching reports and stays unknown without a report. The last
column follows the same retreat goal until the next goal, death or stage end. Other threats or low
health can prolong a retreat. The duration alone cannot tell you why it continued.

To isolate recorded hits despite a blocked planning line, use
`--observe autopilot.novaImpact --where plannedBlocked=true --where hit=true` on a comparison.
Older traces have no impact events. A missing table or dash cannot establish protection.

### Compare warning windows

In `benchmark --compare BEFORE AFTER`, the first-stage table separates pairs where both sides saw
the warning from one-sided and unobserved cases. Only the first window of each kind enters that
table. Both survival outcomes must be known to count either side. Later stages can have different
maps. Inspect those windows individually. The comparison folder includes `nova.json` or `laser.json`
when either side saw that warning in stage one. Use the same subset with `benchmark --replay` on
both builds and compare the two new studies. Subsets renumber repeats and cannot guarantee a warning.
These observations leave stage scores, the comparison exit code and release targets unchanged.

### Did the candidate exercise a particular behavior?

Add `--observe` to an offline comparison to look for one autopilot event. For example, count
trials that started seeking cover during a Nova.

```powershell
python -B -I bridge/rp.py benchmark --compare $before $after --observe autopilot.cover --where seeking=true --where danger=Nova
```

Use one `--where FIELD=VALUE` per field. All fields must match on the same event. Comparison
uses exact text for strings and numbers, and `true` or `false` for booleans. The event can come
from an experimental build. Check spelling against that build. Counting starts at autopilot
begin and ends at death, game over, a stall or the last requested stage completion.

The dashboard and JSON include counts per matched trial. If either side has matches,
`observed.json` replays those cases. The plan keeps repeat order and renumbers occurrences.
No matching candidate event returns 1 even if the clear count improved. This could mean that
the action never occurred, the build lacked the event, or the selector missed it. A recorded
event is evidence of the action only. Check survival and damage separately.

The comparison writes `index.html`, `comparison.csv` and `comparison.json`. Clearing fewer stages is a
regression and produces a `regressions.json` replay plan. Timing changes use only pairs that both cleared
the first stage. A negative change means fewer game seconds. Repeat a study before drawing conclusions.

| Operation | Exit codes |
| --- | --- |
| Play or resume | 0 for all passes on one build, 1 for losses, incomplete or mixed builds, 3 for a held game, 4 for an intentional pause with work left |
| Compare | 0 for no matched regressions and any requested observation found on the candidate, 1 for regressions, missing observation or an invalid comparison |
| List, preview or rebuild a report | 0 when successful, independent of recorded gameplay outcomes |

### How the pilot chooses

[EquippedStyle.cs](../plugin/RunPilot/Auto/EquippedStyle.cs) reads the equipped skills on spawn and again
when a skill or body changes. [CombatStyle.cs](../plugin/RunPilot.Core/CombatStyle.cs) chooses a preferred
distance. The dashboard shows that choice and its source. A preferred band is a movement target, so it
doesn't measure maximum skill reach or guarantee the best build.

| Evidence | What the pilot does |
| --- | --- |
| Recognized primary attack | Closes directly for melee, keeps a shorter gap for close-range attacks, or keeps space for ranged attacks. Compatible survivor tuning still applies. |
| Short-range secondary or special | Waits for the target to come within reach. The primary still determines spacing. |
| Recognized alternate utility | Uses Blink for evasion or Focused Assault to close a gap while healthy. A ledge warning blocks both. |
| Unrecognized primary | Uses the known default when available. Otherwise it looks for a finite primary-use distance in the game's matching AI settings. |
| No reliable range information | Uses the survivor preset or a 12–25 m fallback. Unrecognized utility skills on new loadouts stay manual. |

Commando normally keeps 12–25 m, Huntress 16–28 m and Mercenary 1.5–4 m. Huntress keeps firing while
backing away or strafing and can sprint for cover during a nova. The pilot favors a visible teleporter
boss unless a nearby enemy or a retreat takes priority.

To check range selection without playing a whole stage, run these two 20-second scenarios together.
They use the same Bandit, melee secondary, opening scene and seed. Changing only the primary should
move the preferred band from 6–15 m to 20–36 m. The checks read the selected policy, so they don't
claim the player stayed in that band throughout combat.

```powershell
python -B -I bridge/rp.py scenario run scenarios/autopilot-bandit-close.yaml scenarios/autopilot-bandit-long.yaml
```

A heavy hit, low health or a recognized attack can start a retreat. The pilot tries to cross the Stone
Titan's beam and move away from the Wandering Vagrant's nova. A brief loss of sight no longer cancels an
escape. Movement checks the proposed direction for a drop before committing a step. Inside a charging
zone the pilot can wait in place. A recently bought chest gets a short pickup window when safe.
At an idle teleporter a full-loot pilot below level 3 with no visible gear, or one low on health,
can wait for preparation until 150 game seconds into the stage.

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

With a [connected agent](../README.md#connect-an-agent), use `check(file=...)` to validate a scenario, `scenario_run` to play it, and `check(set_id=...)` to read its verdict. `observe(image=true)` returns a screenshot. An image labeled unsaved is useful for inspection only.

### End a session safely

```powershell
python -B -I bridge/rp.py stop
```

The [plugin](../plugin/RunPilot) runs only in a lab game and accepts authenticated requests on loopback. The lab redirects cloud storage and checks real saves, settings, run history, and mod manager profiles before and after play. The game may briefly take focus at launch.

**Wait for `Your saves and settings didn't change`.** If a check fails or the game crashes, wait for the follow-up checks and investigate before launching again. A launch starts with a line about the run before it when one of that run's save checks found a change, failed or never ran. A held run requires a decision. Inspect the run and the reported changes before explicitly ending it with `stop <run> --yes`. See [troubleshooting](gotchas.md) for known issues.

## Read a failure report

Look at startup errors first. The automatic checks cover save integrity (`saves_unchanged`), plugin initialization (`startup_threw`), and evidence that a sideloaded mod applied (`mod_applied`). Missing evidence counts as failure. A mod that can't start because it needs a package the lab keeps off isn't blamed: the startup row names that package and reads **INCONCLUSIVE**, because the run didn't test the mod.

If the bug itself is a startup error, declare the affected variant and plugin with `expect_startup_errors: {patch-off: <plugin>}`. The error must appear in that variant and disappear with the patch enabled. If the original failure never appears, the comparison is inconclusive.

A complete set passes when every variant ran and each row says **PASS** or **LOOK**. Review **LOOK** frames yourself. A passing load check alone says nothing about gameplay.

Find these files under `%USERPROFILE%\RoR2TestLab\`.

| Location | Contents |
| --- | --- |
| `results\<set-id>\results.json` | Scenario text and SHA-256, build hashes, settings, and check results |
| `results\<set-id>\report.html` and `report.md` | Verdicts and supporting evidence after `report <set-id>` |
| `results\<set-id>\drafts\` | Local test round and linked issue drafts |
| `gate\<gate-id>\index.html` | Verdict for each mod update, with the errors behind it |
| `update-gate.jsonl` | One row for each run of a gate, reused by later ones |
| `runs\<run-id>\calls.jsonl` | Caller, command, argument names, duration, and outcome |
| `runs\<run-id>\frames\` | Screenshots requested during the run |

For intermittent regressions, `issues` shows occurrences and clean streaks across rounds. Use `boots` to compare startup timings across launches. The CLI returns `0` for success, `1` for failure or a result other than pass, `2` for invalid input, and `3` when a run is held, whether the command held it or a held run got in its way. `gate` adds `4` for a result that is `not tested`.

## Run the offline tests

```powershell
powershell -NoProfile -File tools/run_tests.ps1
```

The core, member, guard, and bridge suites finish with `All suites passed` on success. Add `-Files test_scenario,test_rounds` to run just those bridge files. On a PC without the game, `-NoGame` runs the core and bridge suites only, as GitHub does; the member and guard suites read the game's own DLLs, and so do the core checks of the built Unity host and R.E.P.O. adapter, which leave a `NOTE` there. The separate `selftest <profile>` command exercises the safeguards in a real lab session.

Before committing, run `python -B -I tools/redact_check.py --staged` and confirm `0 hits`.

### Managed save checks on Unity Mono

On Windows with the .NET SDK and R.E.P.O. installed, point `$game` to the installation and `$core` to its BepInEx core directory. Run the following from the repository root.

```powershell
python -B -I tools/test_unity_files.py "$game" "$core"
```

The test builds the guard, copies the runtime libraries into a temporary directory and runs the managed checks there in a child process. It creates its own synthetic save and lab folders. It accepts no save path and starts neither Steam nor the game.

Require exit zero and `probe: verified`. Each protected operation must raise an access denial and increment the guard counter. Reads and lab operations must succeed, and the original fixture must remain intact. Recheck after runtime changes. This covers the listed managed operations for the tested runtime only. A live launch, native code, path aliases such as junctions, and other games need separate evidence.

## What GitHub Actions can change

Local test reports and issue drafts stay on the PC. These workflows run separately on GitHub. The key column refers to `ANTHROPIC_API_KEY`.

| Workflow | When it runs | What it can write | Key |
|---|---|---|---|
| [Tests](../.github/workflows/tests.yml) | Pull request, push to main or manual | Windows bridge test results in the run log | No |
| [Review](../.github/workflows/claude-review.yml) | A non-draft pull request opens, reopens or becomes ready | Review comments on the pull request | Yes |
| [Mention](../.github/workflows/claude.yml) | A trusted mention in a new issue comment, review or review comment | Replies, issue or pull request updates and commits on eligible branches | Yes |
| [CI fix](../.github/workflows/claude-ci-fix.yml) | A named check workflow fails on an eligible same-repo pull request | A fix on the pull request branch and a comment, or an explanation | Yes |
| [Conflict fix](../.github/workflows/claude-conflict-fix.yml) | Default branch push or manual dispatch for one pull request | Discovery queues up to three fixes. A fix may merge the default branch into an eligible pull request branch and comment | Fix only |
| [Issue review](../.github/workflows/claude-issue-review.yml) | Issue opened, Monday at 14:00 UTC or manual | Comments on eligible issues with new activity | Yes |
| [Repo audit](../.github/workflows/claude-audit.yml) | Monday at 13:00 UTC or manual | An audit issue or a follow-up comment | Yes |

Review checks out a pinned revision in the runner's temporary directory. Its local marketplace, `runpilot-review`, contains only the upstream `code-review` plugin and its license. The official marketplace name is reserved for GitHub sources. To update it, inspect the upstream marketplace entry and the local `plugins/code-review` command at the proposed revision, update `REVISION` and verify the next review run. The action has its own independent pin.

[Game API](PROTOCOL.md) · [Bridge](../bridge) · [Scenarios](../scenarios) · [Workflows](../.github/workflows)
