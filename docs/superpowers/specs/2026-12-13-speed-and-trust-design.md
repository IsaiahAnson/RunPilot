# Speed and trust: design

2026-12-13. What was slow in RunPilot, what was built against it, what was left out and why. The commands and answers are in
[PROTOCOL.md](../../PROTOCOL.md), the traps in [gotchas.md](../../gotchas.md).

## Goal

More tries per hour with the same proof at the end. A try is: change the mod, build, start the game, play the part that
matters, read the result. Two things decide how many fit: the seconds in which nothing happens, and the launches that are
wasted because a result was wrong, unclear or for the wrong build.

Not a goal: faster fights. A test plays the game at its own speed; only an autopilot round that looks for a place or a stage
may run faster, and it says so.

## Where the time went

Measured on the recorded runs, before any change:

| Part | Seconds | Why |
|---|---|---|
| Title screen up, nothing possible | 92 | In the lab the splash ended long before the game had loaded. Behind the title that came then, with nobody signed in, the game loaded its content, the intro cutscene and the title once more |
| Looking for a type by name | 51 + 20 + 20 | With a generated MMHOOK file, a search through every loaded type. Three of them at every start |
| The same launch again for the next run | 120 to 240 | Every variant and every repeat had a game of its own |
| Fixed waits in a run | 2 to 4 at each step | `run.start`, `teleport` and `respawn` answered about 1.5 s before the game reads a button |
| A game that closes slowly | up to 177 | The stop gave up after 60 s and called the saves changed |
| Starting three PowerShells | 4 to 8 | One for each process that Steam or Windows has to start |
| The test suite | 279 | One file after another, mostly waiting |

And launches that bought nothing: scenarios that could only fail, a run on the build before last, sets that passed although
nothing looked at the mod, black pictures kept as evidence.

## What was built

**One title, when the game is ready** (`plugin/RunPilot/Boot/Shortcuts.cs`). The splash stays up, the intro is never loaded, and the
title comes once, after the game's last start-up steps and the logbook. The rest of the start is shorter too: the content packs ask for
all their assets at once, only the run's own survivor is loaded ahead, and two searches of a library that every mod brings look at less.
Each shortcut has a name. One that a game update breaks is left out and named, and the game does it its own way; a scenario that tests a
start can ask for the game's own (`start: game`).
*Not chosen:* ending the intro early. It saved the same time, but a run could begin before 42 late start-up steps had filled
fields that mods read, and the null reference would have looked like the mod's fault.

**Several runs in one game** (`bridge/runpilot/rounds.py`, `run.end`). Runs that need the same files, settings and level share a game. `run.end`
leaves the run the way the pause menu does and puts back the speed, the director, god mode, spawn groups, watches and every
plugin setting. Whatever leaves doubt gets a fresh launch: an error, a death, an unlock, a setting that doesn't go back, a
change in Steam's copy of the saves, a game that has grown while memory is short, four runs.
*Not chosen:* the console's `run_end`, which shows the end-of-run screen and writes statistics. And no shared game as the last
word on a fix: the report says when a run wasn't the first in its game.

**Waits that end when it's true** (`state.wait`, `wait_for`). Commands answer once the body reads its input, and a scenario waits for a state
(spawned in, at rest, can be hurt, can cast, near something) or for a line in the log. A wait that runs out says what was missing.

**The lab gets itself ready** (`bridge/runpilot/ready.py`). Before the first launch: newest RunPilot files, member check, the mod's build. Each result holds the
hashes of the files that ran.

**More to see** (`damage`, `calls`, `series` and `screen` checks, `state.peek`). Who hit whom, how often and with what; how often a method ran or a sound was
played; one field of the game or a mod; what changed in a region of a picture.

**Results that mean what they say.** One error has one signature. A set says when nothing in it looked at the mod. A black picture is
no evidence. The report leads with a mod that broke while the game started.

**A game to ask and to steer** (`rp do`, `rp job`, `rp call`). A list of steps plays in a live game and leaves it open, so a question costs
seconds and not a launch. Commands that only read need no lease, so a person can look while a scenario plays.

**Autopilot rounds that end** (`autopilot.start`). A round that gets nowhere ends and says why. A scenario says how much loot it wants, and may run a round up to
three times as fast; such a round never counts for an issue that shows up only now and then.

**A line for every start** (`rp boots`), with its stages, so that a slow mod or a game update is seen.

**Tests that run side by side** (`tools/bridge_tests.py`). The waits of the fake game are no longer real time.

## Rules that came out of it

- A check without data fails. A wait that can't be read is not met.
- What RunPilot changes for a run, `run.end` puts back; what it can't put back costs the game its next run.
- Nothing is played after a save check that isn't clean.
- A test that fakes the game must answer as the game does. Three faults of this work were invisible because a fake was kinder than the
  game: a wait that refused its own conditions, log lines that the game merges, a type found twice through a forwarding assembly.
  Each came out in the first live run, so every new command is played once in the game before it counts.
- A shortcut has a name, a reason and a way to turn it off.

## Left out, on purpose

- **Swapping a mod's DLL in a running game.** Hooks stay on the old code, and a half-old game gives results nobody can trust.
- **A shared game for the last proof.**
- **Skipping the save check** between runs or at the end.
- **Multiplayer, public lobbies, a real play profile:** not touched.

## Next

#88 finds a scenario's mistakes before the launch. #89 keeps a game open between commands and starts the next one while a result is
read. #90 is a first check in the game for a mod that has no scenario. #71 brings home the files that a mod writes.

## Proof

All on 2026-12-13 with the build of this change, offline on lab profiles. After every game the save check found no change.

| What | Result set | Result |
|---|---|---|
| First press after a start, a teleport and a respawn, at normal and double speed | `20261213-091730-start-proof` | 13 of 13 rows |
| Start in the drop pod, as the second run of the same game | `20261213-091744-pod-proof` | 8 of 8 |
| Damage, calls, series, `state.peek` and pictures | `20261213-091826-sight-proof` | 25 of 25 |
| The autopilot leaves the drop pod by itself (it didn't before its fix) | `20261213-091917-autopilot-pod` | 6 of 6 |
| The worked A/B of a mod, patch off and on | `20261213-092012-ancientscepter-flower` | 8 of 8 and 15 of 15, comparable |
| The same file three times in one game | `20261213-085740`, `-085755`, `-085810` | 13 of 13 each |
| The autopilot clears two stages in a fast round | `20261213-090011-autopilot-quick` | 8 of 8 |
| Two rounds of two stages at normal speed in one game | `20261213-063225`, `-064137` | 7 of 7 each, no death |

| Time, with nothing else running on the PC | Before | Now |
|---|---|---|
| Start of the smallest profile, until a run can begin | about 133 s | 27 to 60 s |
| Start of a profile with 22 plugins | not measured | 56 s |
| `run.start` until a press counts | about 4 s, then a guessed wait of 2 to 4 s | 4 to 5 s, no wait |
| The worked A/B, from the command to the verdict | about 7 min | 2 min |
| The next run of the same scenario | a whole start | 15 s |
| The autopilot's two stages, with the start | 10 to 25 min | under 4 min at double speed |
| The test suites | 279 s | 69 s |

Core 1834, members 449, guard 52 and 1219 bridge tests pass.
