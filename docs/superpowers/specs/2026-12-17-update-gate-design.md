# Update gate: design

2026-12-17. How RunPilot tests mod and game updates on a copy of the pack before they reach the profile that is played.

## Goal

One command takes the updates that are waiting, plays the pack with and without them in the lab, and says which to install
and which to hold. It gets better with use: every run goes on file, so a later gate needs fewer launches, knows more of the
pack's own noise, and can judge a game update against runs from before it.

Not a goal: downloading mods, installing anything into a mod-manager profile, multiplayer, or the look of a mod.

## What the numbers say

Measured on recorded sessions of a pack of about 170 to 180 mods, and on the lab's own sets:

| Fact | Number | What follows |
|---|---|---|
| Mod-list changes that brought new mod errors | 14 of 20 | Worth testing every time |
| New error signatures seen before a run began | 29 of 72 | A start alone finds less than half, so the gate also plays |
| Mods changed at once | median 2, up to 48 | Splitting is short on most days and needs a limit on the others |
| Start to title, whole pack | median 279 s, longest 334 s (6 starts) | Launches are the cost. Fewer launches matter more than anything else |
| Mirror of the whole pack | 1.9 GB, 1,993 files | One lab profile that is rebuilt, not one per side |
| The whole pack in the lab, first try | 3 of 3 starts reached the title after 324, 272 and 222 s; no log record dropped; saves unchanged | The whole pack starts in the lab |
| Its start-up errors in three equal starts | about 90 signatures, none of them new in run 2 or 3 | The pack is noisy and the noise is the same each time, so it can be compared |
| How much of the start-up log those runs had | 135 of 2,078 records, and no line for 93 of 164 mods: a logging mod puts the time in front of each line, and the reader didn't know that | The reader does now. The counts above are from the part that was read, so the next pack run has to count again. A start-up log without a line for each mod is missing data |
| Play in those starts | none: a mod in the pack sends every new run to the bazaar, and `run.start` refused that | The gate starts in the bazaar and goes on with `stage.set` |
| Three more starts with that change | 3 of 3 played 180 s; 6.5 to 7 minutes a launch in all; nothing dropped; saves unchanged | Two launches a week are about 14 minutes, a first gate about 28 |
| New error signatures in those three | one start-up error in one run only, none in play | Asking for two sightings is right |
| What the autopilot did in them | 42 to 57 kills, but 119 to 172 m walked and no chest or item; plain rounds on that stage walk 515 to 688 m and buy 3 or 4 in the same time | Play covers fighting only. The bot found no path most of the time, and that has to be solved before the gate says `clear` |
| Why (five seeds on a small profile, 75 s each) | It walked 348 to 400 m from each of the five starts, so the bot and the way through the bazaar are fine. The same seed starts the pack in a corner and the small profile elsewhere, so no seed is a fixed start. The scenario now teleports to the spot that other scenarios use |
| The whole pack with that start and the new log reader, one run | 821 m walked, 3 items, 58 kills; the first stage was cleared after 131 s and the rest played on the next one. 2,051 start-up records, a line for every mod, nothing dropped, saves unchanged, and the gate takes it as a whole run | Play covers more than fighting now. One run is no proof that each gets that far |
| What only showed with it | Sandswept's refused start, which the old reader had missed, and one new error in play, at an item pickup and at the next stage | An error can come only because a run got further. Two sightings against two runs that also got far is the guard; watch it in the first real gates |
| The first real gate: 8 updates and one package they brought | `clear` for 8, `not tested` for the one the lab keeps off, after 5 launches and 37 minutes. Each run walked 475 to 791 m and cleared one or two stages; nothing dropped, saves unchanged, the main profile the same file for file | The gate does what it was built for, in the time it was planned for. That it catches a break in the real game is still to be shown |
| Errors that came with the updates in one run only | two, both in the first start with them: another mod builds a cache anew when it sees a new version, and reads an optional part of the updated mod while it does | They come once after such an update and not again. The third run was rightly asked for |
| That error at an item pickup | in one of two runs without the updates and in three of three with them. The run that lacked it had picked up no item | The guard held by one run. Had both missed it, the gate would have said `hold` |
| What the gate didn't see | a package that moved to another author: its last version keeps the old DLL and brings the new one, so both load and patch the same method. By the code that fix counts twice; it wasn't seen in play. Nothing is logged as an error | `clear` means no new errors, not the same play. Two plugins of one name on one side should at least be named |
| A known break: a mod's real files from a bad version, under a newer number, among 7 updates known to be fine and one the lab keeps off | `hold` for that mod alone, narrowed down exactly, and `clear` for the 7, after 7 launches and 46 minutes. The 14 new errors were the same 14 that had gone with the mod's fixed version; saves unchanged every time | The gate catches a break that shows at the start and names the right mod. A break in play hasn't been tried live |
| What that search cost | 3 short launches of about 4 minutes. The last one asked about a pack that had whole runs on file, with no such error in them | A whole run on file could answer for a short one and save that launch |
| Memory of the game with the whole pack | 11 to 12 GB | Close what isn't needed before a gate |
| Same build, same scenario: new start-up signatures against the two runs before | 0 of 15 runs | A new start-up error is strong evidence |
| The same for errors in play | 2 of 15 runs | One sighting in play proves nothing; it has to come back |
| Packages the lab keeps off | 5 | An update to one of them can't be tested, and the gate has to say so |

The two rows on repeat runs come from a profile with 4 plugins, and the largest profile the lab has started so far had 22.
Whether the whole pack starts there, and how much its errors vary between two equal runs, is the first thing to find out,
before any code.

## Where updates come from

A second mod-manager profile, the *updates profile*. The owner makes it once, as a copy of the main one, and presses "Update
all" in it. RunPilot only reads it. The mod manager keeps its own rules for installing, and RunPilot gets no code that
downloads anything.

The "after" side is **not** a mirror of the updates profile. It is the main profile with only the updated packages taken from
the other one. A profile made from an export holds no local package folders, so a plain mirror would lose every local patch and
blame the updates for it. It also makes the two sides differ in nothing but the updates, and the same mechanism serves the
search for a culprit: take fewer packages.

*Not chosen:* fetching packages from Thunderstore. It needs install rules for patchers, monomod folders and configs that the
mod manager already has. It can come later without changing anything here.

## What counts as an update

- A package in both profiles whose version is **newer** in the updates profile.
- A package only in the updates profile that a newer one needs (its new dependency).
- Everything else is named and left as it is in the main profile: a package that is missing, disabled or older in the updates
  profile, and one added there that nothing needs.
- A package without a folder of its own (BepInEx itself) can't be taken. It is listed as not tested.

## A run

One lab profile, `gate`, a mirror of the main profile with or without taken packages. One scenario for both sides: Commando,
seed 7, stage one, fixed start, god mode, then the autopilot for 180 game seconds. Time, not a cleared stage, ends it: the
autopilot clears stage one in fewer than half of its rounds, and both sides need the same time to fail in. Each run has a launch
of its own.

Each side is played twice. A third "after" run is played only when an error showed in one of the two.

## What is compared

The log signature that RunPilot already gives each line. It leaves out GUIDs, numbers, IL offsets and hook ids, so it holds
across launches and builds. An update breaks something when, against every "before" run:

1. **New:** an error signature is in at least two "after" runs and in no "before" run.
2. **Louder:** a known error comes at least 10 times as often as in any "before" run, and at least 100 times, in at least two
   "after" runs.
3. **Lost:** a package that loaded plugins in every "before" run loads none in at least two "after" runs.
4. **No start:** every "before" run was played to its end, and in every "after" run the game came up and ended before the title. A
   launch that pre-flight refused isn't a start, so it counts as missing data.

An error seen in one "after" run only is listed, and doesn't decide anything. So are errors that are gone.

## Verdict

| Word | When | Exit code |
|---|---|---|
| `clear` | Both sides were played to the end and nothing above was found | 0 |
| `hold` | Something above was found. Names the packages to hold, and says the rest is clear only when it was played without them | 1 |
| `not tested` | Data is missing on either side, or no update could be tested | 4 |

A run held for the owner's decision keeps exit code 3.

Missing data is never `clear`: a launch that failed, a run that ended early or was over before its time, dropped log records, a
start-up log without a line for each mod, a run whose save check wasn't clean, a package the lab keeps off, one that the new
version would force off, one that has the lab turn another mod off or leave one on that is off without it, or one that can't start in the lab on either side because it
needs a package the lab keeps off, or that the game doesn't load in every run with the update. `clear` is worded as what was seen: no new errors in so
many starts and minutes of play.

## Which update did it

Only with two or more updated packages. An update stays with another one when it needs a version that the main profile doesn't have. The gate plays smaller sets of the updates
until the break is down to one group, takes that group out, and plays the rest. If the rest is clean it is clear to install; if not,
the search goes on. The rest is held to the same rules as the whole set: an update that is off, can't start or isn't loaded without
the ones on hold is `not tested`, however clean those runs are. An error that came once there is listed like one of the whole set.
A set that breaks only together is held together. The names in an error's stack decide which half goes first; only a run decides
the answer.

A smaller set counts only when the lab has the same mods on as in the runs it is held against: the updates as with all of them,
the other mods as without any. Another set isn't played. Updates that can't be played apart are looked at as one, and stay on hold
together as not narrowed further. A break that is known already holds the rest as soon as one of its runs shows it,
and an error that came once with all updates and once in the rest is a break too. Smaller sets without an error that comes only now
and then prove nothing, so the group stays on hold as not narrowed further.

A start-up break needs one short run for each set. A break in play needs two runs before a set counts as clean. The search stops
after 8 launches and then names the group it was down to, as not narrowed further.

## What is kept

`<lab>\update-gate.jsonl`, one row for each game played: the pack (a hash of every copied file that isn't a setting, and of what
is off), the game build, RunPilot's build, the seconds asked for, how far it got, and its error signatures with count, source and
first line. The run folders go after 20 runs; the rows stay.

Complete rows with the same pack, game build, RunPilot build, seconds and steps stand in for a run of either side, unless a run
of that pack came up and didn't finish since: then the side is played again, and the report says so. Once the owner
installs a cleared update, this week's "after" is next week's "before", so the usual gate is two launches, not four. A gate that was
stopped half way goes on where it left off. Settings aren't part of the pack's hash, because an update adds keys to its own
config file. The report gives the date of rows it took from the file, `--fresh` plays them again, and a break found against "before"
rows from an earlier day is checked against one new "before" run before anything is named.

A gate can take most of an hour. When the main profile, the game build or RunPilot's build changes meanwhile, the two sides differ
by more than the updates, and the answer is `not tested`. A break that was found before that stays a `hold`, and nothing is
called clear.

`<lab>\update-gate-ignore.txt` holds signatures that the owner called harmless, with a date and a reason. They never decide a
verdict and are counted in the report.

## Game updates

The old game build can't be started again. `rp gate game` plays the main pack on the new build and compares it with the newest
rows of the same pack on an earlier build. Without such rows the answer is `not tested`. There is no search, since no mod
changed: the report names the mods that each new error names.

## Safety

Nothing new is written outside the lab, except the report page that goes to the ring when asked. Both mod-manager profiles are
only read. Pre-flight, the save check and the single-player rules are the ones every launch has. The gate never installs, removes
or posts anything, and calls no model.

## After this

Each is a plan of its own, and none is needed for the gate to be useful:

- **Retire checks.** Play each patch's scenario with the patch off on the new builds, to see when a mod's author has fixed the bug.
  Most patches have no scenario yet, so the work is mostly writing those.
- **A weekly run** from the existing drift check. It starts the game without anybody asking, so the owner decides.
- **Fetching updates** without the updates profile.
- **Name a plugin that loads twice.** Two plugins of one name with the updates and one without them is a package that moved to
  another author. The page should say so next to the verdict.
