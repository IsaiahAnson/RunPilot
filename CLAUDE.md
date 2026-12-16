# RunPilot

RunPilot launches, plays and checks modded Risk of Rain 2 on a separate lab profile, offline and in single
player. It is a test tool by Mentalize, and this repo is public. `README.md` has the overview, `docs/PROTOCOL.md` the game API
and `docs/gotchas.md` the list of traps already found.

## Parts

- `plugin/`: C# (BepInEx 5). The plugin, its guard, the core library and their tests.
- `bridge/`: Python. Lab profiles, safety checks, launcher, scenarios, reports, the CLI (`rp.py`) and the MCP
  server (`rp_mcp.py`). Tests are in `bridge/tests`.
- `scenarios/`: YAML test scenarios.
- `tools/`: `build.ps1`, `run_tests.ps1`, `bridge_tests.py` (some bridge test files) and `redact_check.py`.

## Commands

- Python always runs as `python -B -I`. There is no venv. The only packages are PyYAML, mcp and Pillow (for checks that open a picture).
- Build: `powershell -NoProfile -File tools/build.ps1`
- Tests: `powershell -NoProfile -File tools/run_tests.ps1` (a little over a minute on a quiet PC, ends `All suites passed`)
- Before a commit: `python -B -I tools/redact_check.py --staged` must say `0 hits`.

## Rules for every change

These are the project's promises. A change that breaks one is a bug, however small it looks.

1. **Real saves and settings are never written.** Saves, Steam Cloud files, game config, run history, display
   settings and mod-manager profiles are read-only. New file writes go under the lab folder or a run's folder.
2. **Offline, single player.** No lobby, network play or crossplay flag.
3. **Launch refusals stay.** Don't weaken, skip or add a way around a pre-flight check, the lab lock, a held
   run or the save check after a stop. A held run ends only on `rp stop <run> --yes`.
4. **The plugin stays inert outside a lab run.** It acts only when RunPilot launched the game on a lab profile.
5. **The game API stays local and token-protected.** It listens on 127.0.0.1 only, and every route checks the
   token. The token is never logged, printed or put in a `repr`.
6. **Input is injected inside the game.** Nothing moves the real mouse or keyboard.
7. **Missing data is a FAIL.** A check never passes or skips because its evidence is absent. When a scenario
   fails in setup, fix the setup steps, not the checks.
8. **No personal values.** No user name, Steam id, persona, profile name, machine path or run token in code,
   tests, logs, reports, docs or commit text. Redact first, then truncate.
9. **Nothing is posted.** Reports, test rounds and issue comments are written as drafts.
10. **Model floor.** A Claude model call uses Opus 5.5 or higher.

## Working rules

- Never commit to `main`. One topic per branch and pull request.
- A change in behaviour comes with a test that fails without it.
- After a change to `plugin/RunPilot/GameMembers.cs`, the member check has to run again; say so in the PR.
- No new dependency without a reason in the PR.
- A trap worth remembering gets a line in `docs/gotchas.md`.

## Reviewing a pull request

- Check the change against the ten rules first, then look for bugs.
- Say which rule a finding breaks and name the file and line.
- Flag a behaviour change that has no test, and a check that was loosened to make a scenario pass.
- Skip style and naming, and problems that were there before the pull request.
- Errors the stock game logs on an empty profile are listed in `docs/gotchas.md`; they are not findings.
