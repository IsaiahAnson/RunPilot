# RunPilot

RunPilot lets Claude launch, play, test and troubleshoot modded Risk of Rain 2 on its own. It builds a throwaway mod profile, starts the game offline in single player, sets up the exact conditions a mod issue describes, plays by direct control or an autopilot, watches state, logs and the screen, grades the result with evidence, and drafts the test round and issue update.

Status: v0.1 in progress. Private test tool by Mentalize; not a mod to install for play.

## Promises

- Your saves, Steam Cloud files, game config, run history, display settings and Thunderstore Mod Manager profiles are never written. The game's cloud storage is redirected to a lab folder, the remaining save paths are blocked, and everything is hashed before and after every run.
- Offline single player only. No lobbies, no network play.
- Input is injected inside the game. RunPilot never takes the mouse, keyboard or focus, and refuses to launch while Risk of Rain 2 is already running.
- Every check in a report carries its evidence. Missing data is a failure, never a pass.
- Nothing is posted anywhere. Test rounds and issue updates are drafts.

## Parts

- `plugin/RunPilot`: a BepInEx 5 plugin. It does nothing unless RunPilot launched the game on a lab profile. It serves a token-protected HTTP API on 127.0.0.1.
- `bridge/`: Python. Lab profiles, safety checks, launching, scenarios, checks, reports, a CLI (`rp.py`) and an MCP server (`rp_mcp.py`).
- `scenarios/`: YAML test scenarios.
- `docs/`: design, plan, protocol and research.

See `docs/superpowers/specs/2026-12-08-runpilot-design.md` for the design.
