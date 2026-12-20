<p align="center">
  <img src="docs/assets/runpilot-icon.png" alt="RunPilot Icon" width="160" height="160" />
</p>

<h1 align="center">RunPilot</h1>

<p align="center">
  <strong>Autonomous game and mod playtesting for AI coding agents: reproduce bugs, trace the cause, and verify fixes.</strong>
</p>

<p align="center">
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows-0f766e?style=flat-square" />
  <img alt="Framework" src="https://img.shields.io/badge/Framework-BepInEx%205%20%2B%20Python%203-1e3a5f?style=flat-square" />
  <img alt="Runs" src="https://img.shields.io/badge/Runs-Offline%20Single%20Player-10b981?style=flat-square" />
  <img alt="Agents" src="https://img.shields.io/badge/Agents-Any%20MCP%20Client-d97706?style=flat-square" />
</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/runpilot-banner.webp" />
    <img src="docs/assets/runpilot-banner.svg" alt="RunPilot. A game controller connects to a test results graph." width="100%" />
  </picture>
</p>

---

**RunPilot** lets AI coding agents playtest game mechanics and mods autonomously. Agents can reproduce bugs and use game events, logs, and screenshots to trace the cause. With access to the code, they can fix the issue and replay the same test to verify the change.

## Overview

- **Risk of Rain 2 on Windows:** Verified, with full autonomous playtesting.
- **Multi-Game Connectors (Experimental):** A Tier 2 R.E.P.O. adapter, a universal Unity Mono Tier 1 host, and a zero-injection Tier 0 `external-watch` connector that can scan any Windows game but won't launch one until its saves can be redirected.
- **Offline and Isolated:** Every run stays offline in single player and runs in an isolated lab folder.
- **Your PC Stays Yours:** Every run leaves your mouse and keyboard free.

---

## Quick Start

The [smoke test](scenarios/smoke.yaml) opens a chest, collects the item, and checks that the player’s inventory changed. It also saves a screenshot after pickup.

### 1. Prepare the Lab

- Start Steam and leave Risk of Rain 2 closed.
- Enable `bbepis-BepInExPack` in the `Default` Thunderstore Mod Manager profile.
- Install the .NET SDK and Python 3 with PyYAML and MCP. Add Pillow for image checks and tests.

Run these commands in PowerShell from the repository root. Skip `profile create` if the `smoke` profile already exists.

```powershell
powershell -NoProfile -File tools/build.ps1
python -B -I bridge/rp.py lab init
python -B -I bridge/rp.py profile create smoke --kind minimal `
    --source Default --packages bbepis-BepInExPack
python -B -I bridge/rp.py doctor smoke --members
```

### 2. Run the Test

Wait for `ready to launch`. Validate the scenario, then run it in a fresh game.

```powershell
python -B -I bridge/rp.py scenario check scenarios/smoke.yaml
python -B -I bridge/rp.py scenario run scenarios/smoke.yaml --fresh
```

### 3. Read the Results

After the game stops, confirm `Your saves and settings didn't change`. If anything changed, stop and [investigate](docs/gotchas.md) before running another test.

Enter the result set ID printed by the run when prompted.

```powershell
python -B -I bridge/rp.py report (Read-Host "Result set ID")
```

Open `report.html` in `%USERPROFILE%\RoR2TestLab\results\<set-id>\`. Then read each result:

- **PASS:** Covers only what the scenario checked. Missing evidence fails a check.
- **LOOK:** Flags a screenshot for review.

---

## Connect an Agent

RunPilot exposes its tools through a local [MCP server](bridge/rp_mcp.py). To connect Codex, Claude Code, or another agent that supports MCP over stdio, start in PowerShell at the repository root.

```powershell
$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$server = (Resolve-Path .\bridge\rp_mcp.py).Path
```

Run the command for your agent in the same shell.

| Agent | Registration command |
| --- | --- |
| Codex | `codex mcp add runpilot -- $python -B -I $server` |
| Claude Code | `claude mcp add -s local runpilot -- $python -B -I $server` |

For other clients, use the resolved Python executable as the command and pass `-B`, `-I`, and the full server path as separate arguments.

Try this prompt once the agent connects.

> Use RunPilot to run the smoke test in a fresh game. Show me the purchase, pickup, and inventory events in order, along with the screenshot. If a step fails, explain what happened and show me the evidence.

Reports and issue drafts stay local. RunPilot never publishes them.

---

## Multi-Game Support

Pass `--game <id>` to `bridge/rp.py` (default: `ror2`) or list registered games and onboard a new Windows title directly from its install folder:

```powershell
python -B -I bridge/rp.py games
python -B -I bridge/rp.py game scan "<path-to-game-install>"
python -B -I bridge/rp.py game init my-game --dir "<path-to-game-install>"
```

- **Tier 2 (Game Adapter):** For example **R.E.P.O.** (`games/repo/` + `RunPilot.Adapter.REPO`), verified offline with `persist-redirect` + native `LocalLow` write blocking, `photon-pun` + `facepunch-v2` Guard packs, and `scenarios/repo-smoke.yaml`:
  ```powershell
  python -B -I bridge/rp.py --game repo doctor repo-smoke --members --allow-experimental
  python -B -I bridge/rp.py scenario run scenarios/repo-smoke.yaml --allow-experimental
  ```
- **Tier 1 (Universal Unity Mono Host):** `RunPilot.Unity.Host` (`unity-bepinex5`) connects any BepInEx 5 Unity Mono game with zero game-specific DLLs (`scene.tree`, `ui.list`, `ui.click`, `config.get`/`set`, `input.key`/`axis`, `state.sample`, `events.watch`, `capture.save`).
- **Tier 0 (Engine-Agnostic `external-watch`):** Not launched yet. Nothing redirects a Tier 0 game's saves, so pre-flight refuses it. Once that exists, it connects Steam or standalone Windows executables (Unity IL2CPP, Unreal, Godot, native) with zero DLL injection, background `PrintWindow` capture, focus/cursor watching, and baseline/registry verification.

Non-RoR2 games store their isolated lab data under `%USERPROFILE%\RunPilotLab\<game-id>\` while Risk of Rain 2 retains `%USERPROFILE%\RoR2TestLab` for backwards compatibility.

### PEAK Profile Preparation

PEAK uses the Tier 1 Unity host. With a built RunPilot and the PEAK BepInEx pack in Thunderstore’s Default profile, you can prepare a separate lab and validate the boot scenario.

```powershell
python -B -I bridge/rp.py --game peak lab init
python -B -I bridge/rp.py --game peak profile create peak-boot --kind minimal --source Default --packages BepInEx-BepInExPack_PEAK
python -B -I bridge/rp.py --game peak profile verify peak-boot
python -B -I bridge/rp.py --game peak scenario check scenarios/peak-boot.yaml
```

With PEAK installed, `python -B -I bridge/rp.py --game peak doctor peak-boot --members --allow-experimental` checks the guard against the installed libraries. **Launch stays disabled** with `save_mode: none` until PEAK’s save locations and isolation are verified. A passing profile or scenario check alone cannot establish that.

---

## More Ways to Test

| Scenario | What it tests |
| --- | --- |
| [Stage one](scenarios/autopilot-stage1.yaml) | Can the autopilot resume after a respawn and reach the next stage? |
| [Autopilot benchmark](docs/TESTING.md#benchmark-the-autopilot) | Compare Commando, Huntress and Mercenary on one seed. Add another survivor by name and see the range the pilot chose. |
| [Combat](scenarios/sight-proof.yaml) | Does the damage from ten shots match the golem's lost health? |
| [Mod updates](docs/TESTING.md#test-updates-before-you-install-them) | Do the updates waiting for your mod pack break it, and which one does? |
| [Ancient Scepter](scenarios/ancientscepter-flower.yaml) | How does the flower behave with the patch off and on? Requires the mod and a local patch build. |

<details>
<summary><strong>Compare screenshots automatically</strong></summary>

Capture frames named `before` and `after`, then add either check to your scenario's `checks` list. The first requires at least 40% of the selected area to change. The second allows up to 8% to differ from a reviewed reference image.

```yaml
- screen: {frame: after, differs_from: before, region: [0.4, 0.3, 0.2, 0.4], min_changed: 0.4}
- screen: {frame: after, matches: "%USERPROFILE%/RoR2TestLab/references/flower.jpg", region: [0.2, 0.6, 0.1, 0.2], max_changed: 0.08}
```

Use the same capture size for both images. `region` gives the left edge, top edge, width, and height as fractions of the image. Keep reference images outside the repository.

</details>

---

## Documentation

- **[Testing Guide](docs/TESTING.md):** Write a scenario, inspect a live run, or verify a fix across builds.
- **[Game API](docs/PROTOCOL.md):** The commands and events agents use to control and observe the game.
- **[Troubleshooting](docs/gotchas.md):** Known traps and how to get past them.
