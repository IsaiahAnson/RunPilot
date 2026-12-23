<p align="center">
  <img src="docs/assets/runpilot-icon.png" alt="RunPilot icon: a pilot helmet in front of a play button" width="160" height="160" />
</p>

<h1 align="center">RunPilot</h1>

<p align="center">
  <strong>Autonomous game and mod playtesting for AI coding agents: reproduce bugs, trace the cause, and verify fixes.</strong>
</p>

<p align="center">
  <img alt="Platform: Windows" src="https://img.shields.io/badge/Platform-Windows-0f766e?style=flat-square" />
  <img alt="Framework: BepInEx 5 and Python 3" src="https://img.shields.io/badge/Framework-BepInEx%205%20%2B%20Python%203-1e3a5f?style=flat-square" />
  <img alt="Runs: offline single player" src="https://img.shields.io/badge/Runs-Offline%20Single%20Player-10b981?style=flat-square" />
  <img alt="Agents: any MCP client" src="https://img.shields.io/badge/Agents-Any%20MCP%20Client-d97706?style=flat-square" />
  <br />
  <a href="https://github.com/IsaiahAnson/RunPilot/actions/workflows/tests.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/IsaiahAnson/RunPilot/tests.yml?branch=main&style=flat-square&label=Tests" /></a>
  <a href="https://github.com/IsaiahAnson/RunPilot/tags"><img alt="Version" src="https://img.shields.io/github/v/tag/IsaiahAnson/RunPilot?style=flat-square&label=Version&color=7c3aed" /></a>
  <a href="#supported-games"><img alt="Verified on Risk of Rain 2" src="https://img.shields.io/badge/Verified-Risk%20of%20Rain%202-0891b2?style=flat-square" /></a>
  <a href="#connect-an-agent"><img alt="17 MCP tools" src="https://img.shields.io/badge/MCP%20Tools-17-4f46e5?style=flat-square" /></a>
  <img alt="Your saves: never written" src="https://img.shields.io/badge/Your%20Saves-Never%20Written-15803d?style=flat-square" />
  <a href="LICENSE"><img alt="License: all rights reserved" src="https://img.shields.io/badge/License-All%20Rights%20Reserved-d97706?style=flat-square" /></a>
  <br />
  <img alt="Python" src="https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white" />
  <img alt="C# and .NET" src="https://img.shields.io/badge/C%23%20%2F%20.NET-512BD4?style=flat-square&logo=dotnet&logoColor=white" />
  <img alt="Unity" src="https://img.shields.io/badge/Unity-222222?style=flat-square&logo=unity&logoColor=white" />
  <img alt="Model Context Protocol" src="https://img.shields.io/badge/MCP-1f2937?style=flat-square&logo=modelcontextprotocol&logoColor=white" />
  <img alt="GitHub Actions" src="https://img.shields.io/badge/GitHub%20Actions-2671E5?style=flat-square&logo=githubactions&logoColor=white" />
</p>

<p align="center">
  <a href="#quick-start"><b>Quick start</b></a> &nbsp;·&nbsp;
  <a href="#connect-an-agent"><b>Connect an agent</b></a> &nbsp;·&nbsp;
  <a href="#supported-games"><b>Supported games</b></a> &nbsp;·&nbsp;
  <a href="#scenarios-to-try"><b>Scenarios</b></a> &nbsp;·&nbsp;
  <a href="#documentation"><b>Docs</b></a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/runpilot-banner.webp" />
    <img src="docs/assets/runpilot-banner.svg" alt="RunPilot. A game controller connects to a test results graph." width="100%" />
  </picture>
</p>

**RunPilot** lets AI coding agents playtest game mechanics and mods autonomously. Agents can reproduce bugs and use game events, logs, and screenshots to trace the cause. With access to the code, they can fix the issue and replay the same test to verify the change.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/loop-mobile.svg" />
    <img src="docs/assets/readme/loop.svg" alt="Reproduce with the same seed and steps. Trace with events, logs and screenshots. Fix: your agent edits the code. Verify by replaying the same test. Still broken? Go again with the new evidence." width="100%" />
  </picture>
</p>

## See a Real Run

The [smoke test](scenarios/smoke.yaml) walks to a chest, buys it, and picks up what drops. This is one run of it, with the screenshot and event times RunPilot recorded.

<p align="center">
  <picture>
    <source media="(max-width: 600px)" srcset="docs/assets/readme/real-run-mobile.svg" />
    <img src="docs/assets/readme/real-run.svg" alt="Smoke test, seed 7. A Commando stands at an opened chest after collecting Hiker's Boots. The event log shows the agent taking the controls at 3.9 seconds, a chest bought for $30 at 28.6, the inventory changing at 31.8, the item pickup at 32.0 and a screenshot at 33.5. Eight of eight checks passed, including saves unchanged, single player, and mouse and focus left alone." width="100%" />
  </picture>
</p>

<picture><img src="docs/assets/readme/route-1.svg" alt="" width="100%" /></picture>

## What You Get

<table>
  <tr>
    <td width="423" valign="top">
      <picture><img src="docs/assets/readme/icon-autopilot.svg" alt="" width="48" height="48" /></picture><br />
      <strong>An autopilot that plays</strong><br />
      It fights, loots, and charges the teleporter, so you can test a mod during normal play.
    </td>
    <td width="423" valign="top">
      <picture><img src="docs/assets/readme/icon-replay.svg" alt="" width="48" height="48" /></picture><br />
      <strong>The same start every time</strong><br />
      Pin the survivor, seed, stage, and difficulty, then replay the same steps.
    </td>
  </tr>
  <tr>
    <td width="423" valign="top">
      <picture><img src="docs/assets/readme/icon-compare.svg" alt="" width="48" height="48" /></picture><br />
      <strong>Patch off, patch on</strong><br />
      Run one scenario both ways and measure the same symptom on each side.
    </td>
    <td width="423" valign="top">
      <picture><img src="docs/assets/readme/icon-evidence.svg" alt="" width="48" height="48" /></picture><br />
      <strong>Evidence for every result</strong><br />
      Every check shows its events, logs, or screenshots. No evidence, no pass.
    </td>
  </tr>
  <tr>
    <td width="423" valign="top">
      <picture><img src="docs/assets/readme/icon-gate.svg" alt="" width="48" height="48" /></picture><br />
      <strong>A gate for mod updates</strong><br />
      Play your pack with the waiting updates and find the one that breaks it.
    </td>
    <td width="423" valign="top">
      <picture><img src="docs/assets/readme/icon-saves.svg" alt="" width="48" height="48" /></picture><br />
      <strong>Your saves stay yours</strong><br />
      Every run is offline, in its own lab profile, with your real saves checked before and after.
    </td>
  </tr>
</table>

<picture><img src="docs/assets/readme/route-2.svg" alt="" width="100%" /></picture>

## Quick Start

RunPilot is all rights reserved. Get [permission](#license) before you install or run it.

### 1. Prepare the Lab

You need Windows, Risk of Rain 2 on Steam, Thunderstore Mod Manager, the .NET SDK, and Python 3 with PyYAML and MCP. Add Pillow for image checks and tests.

- Start Steam and leave Risk of Rain 2 closed.
- Enable `bbepis-BepInExPack` in the `Default` Thunderstore Mod Manager profile.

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

> [!IMPORTANT]
> After the game stops, look for `Your saves and settings didn't change`. If anything changed, stop and [investigate](docs/gotchas.md) before you run another test.

### 3. Read the Results

Enter the result set ID printed by the run when prompted.

```powershell
python -B -I bridge/rp.py report (Read-Host "Result set ID")
```

Open `report.html` in `%USERPROFILE%\RoR2TestLab\results\<set-id>\`. Then read each result:

| Result | What it means |
| --- | --- |
| **PASS** | The checks in the scenario held. It says nothing about anything they didn't cover. |
| **FAIL** | A check didn't hold, or its evidence is missing. |
| **LOOK** | A screenshot needs your eyes. |

<picture><img src="docs/assets/readme/route-3.svg" alt="" width="100%" /></picture>

## Connect an Agent

RunPilot exposes its tools through a local [MCP server](bridge/rp_mcp.py), so any agent that supports MCP over stdio can use it. Start in PowerShell at the repository root.

```powershell
$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$server = (Resolve-Path .\bridge\rp_mcp.py).Path
```

Then run the command for your agent in the same window.

**Claude Code**

```powershell
claude mcp add -s local runpilot -- $python -B -I $server
```

**Codex**

```powershell
codex mcp add runpilot -- $python -B -I $server
```

For other clients, use the resolved Python executable as the command and pass `-B`, `-I`, and the full server path as separate arguments.

> [!TIP]
> **Try this first:** Use RunPilot to run the smoke test in a fresh game. Show me the purchase, pickup, and inventory events in order, along with the screenshot. If a step fails, explain what happened and show me the evidence.

<details>
<summary><strong>All 17 tools</strong></summary>

| To do this | Your agent calls |
| --- | --- |
| Set up a lab | `games` `profile_create` `profile_toggle` |
| Start and stop a game | `launch` `run_start` `status` `quit` |
| Play | `act` `autopilot` `do` `setup` |
| See what happened | `observe` `events` `logs` |
| Test and report | `check` `scenario_run` `report` |

</details>

Reports and issue drafts stay local. RunPilot never publishes them.

<picture><img src="docs/assets/readme/route-4.svg" alt="" width="100%" /></picture>

## Supported Games

<table>
  <tr><th>Game</th><th>Status</th><th>What works today</th></tr>
  <tr>
    <td><strong>Risk of Rain 2</strong></td>
    <td width="112"><picture><img alt="Verified" src="https://img.shields.io/badge/Verified-15803d?style=flat-square" /></picture></td>
    <td>Everything on this page, including the autopilot and the update gate</td>
  </tr>
  <tr>
    <td><strong>R.E.P.O.</strong></td>
    <td width="112"><picture><img alt="Experimental" src="https://img.shields.io/badge/Experimental-b45309?style=flat-square" /></picture></td>
    <td>Offline runs through its own adapter</td>
  </tr>
  <tr>
    <td><strong>Unity Mono games</strong></td>
    <td width="112"><picture><img alt="Experimental" src="https://img.shields.io/badge/Experimental-b45309?style=flat-square" /></picture></td>
    <td>A universal BepInEx 5 host for scenes, menus, input, config, and screenshots</td>
  </tr>
  <tr>
    <td><strong>Unreal Engine 5 games</strong></td>
    <td width="112"><picture><img alt="Experimental" src="https://img.shields.io/badge/Experimental-b45309?style=flat-square" /></picture></td>
    <td>A <a href="plugin/unreal">C++ plugin</a> for games you build from source</td>
  </tr>
  <tr>
    <td><strong>PEAK</strong></td>
    <td width="112"><picture><img alt="Launch Off" src="https://img.shields.io/badge/Launch%20Off-475569?style=flat-square" /></picture></td>
    <td>Lab profile and scenario checks, until its save isolation is verified</td>
  </tr>
  <tr>
    <td><strong>Other Windows games</strong></td>
    <td width="112"><picture><img alt="Scan Only" src="https://img.shields.io/badge/Scan%20Only-475569?style=flat-square" /></picture></td>
    <td>Scan and register. Launching waits until their saves can be redirected</td>
  </tr>
</table>

Risk of Rain 2 is the default. Pass `--game <id>` for another one, or point RunPilot at a new game's install folder.

```powershell
python -B -I bridge/rp.py games
python -B -I bridge/rp.py game scan "<path-to-game-install>"
python -B -I bridge/rp.py game init my-game --dir "<path-to-game-install>"
```

<details>
<summary><strong>Run the R.E.P.O. smoke test</strong></summary>

The adapter redirects the game's saves into the run and blocks writes to its real save folder.

```powershell
python -B -I bridge/rp.py --game repo doctor repo-smoke --members --allow-experimental
python -B -I bridge/rp.py scenario run scenarios/repo-smoke.yaml --allow-experimental
```

</details>

<details>
<summary><strong>Prepare a PEAK profile</strong></summary>

With a built RunPilot and the PEAK BepInEx pack in Thunderstore's `Default` profile, you can prepare a separate lab and validate the boot scenario.

```powershell
python -B -I bridge/rp.py --game peak lab init
python -B -I bridge/rp.py --game peak profile create peak-boot --kind minimal --source Default --packages BepInEx-BepInExPack_PEAK
python -B -I bridge/rp.py --game peak profile verify peak-boot
python -B -I bridge/rp.py --game peak scenario check scenarios/peak-boot.yaml
```

With PEAK installed, `python -B -I bridge/rp.py --game peak doctor peak-boot --members --allow-experimental` checks the guard against the installed libraries. **Launch stays disabled** with `save_mode: none` until PEAK's save locations and isolation are verified. A passing profile or scenario check alone cannot establish that.

</details>

<details>
<summary><strong>How connector tiers work, and where lab files go</strong></summary>

| Tier | Connector | What it reaches |
| --- | --- | --- |
| 3 | `RunPilot` plugin | Risk of Rain 2 in full |
| 2 | `unity-bepinex5` with a game adapter | Game-specific state, events, input, and commands, as in `RunPilot.Adapter.REPO` |
| 1 | `unity-bepinex5` host or `unreal-native` | Generic control with no game-specific code |
| 0 | `external-watch` | Any Windows game, with nothing injected. Pre-flight refuses to launch it for now |

Risk of Rain 2 keeps its lab in `%USERPROFILE%\RoR2TestLab`. Every other game uses `%USERPROFILE%\RunPilotLab\<game-id>\`. The [protocol](docs/PROTOCOL.md#103-connector-tiers) has the details.

</details>

<picture><img src="docs/assets/readme/route-5.svg" alt="" width="100%" /></picture>

## Scenarios to Try

| Scenario | What it tests |
| --- | --- |
| [Stage one](scenarios/autopilot-stage1.yaml) | Can the autopilot resume after a respawn and reach the next stage? |
| [Benchmark](docs/TESTING.md#benchmark-the-autopilot) | How do Commando, Huntress, and Mercenary compare on one seed? Add another survivor by name. |
| [Boss fights](docs/TESTING.md#start-at-the-boss-fight) | Does a change to how the pilot fights win more of the boss fights that earlier rounds reached? |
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

## Documentation

| Guide | Use it to |
| --- | --- |
| **[Testing Guide](docs/TESTING.md)** | Write a scenario, inspect a live run, or verify a fix across builds. |
| **[Game API](docs/PROTOCOL.md)** | Look up the commands and events agents use to control and observe the game. |
| **[Troubleshooting](docs/gotchas.md)** | Get past the traps already found. |

## License

Copyright (c) 2026 Isaiah Anson. All rights reserved. See **[LICENSE](LICENSE)** for the full terms.

- **Allowed:** Viewing this repository on GitHub.
- **Not allowed without written permission:** Installing, running, copying, changing, sharing, or selling RunPilot or any part of its code, including inside another project, mod pack, or service. The RunPilot name, logo, artwork, and their likeness are covered too.

To ask for permission, contact Isaiah Anson through GitHub ([@IsaiahAnson](https://github.com/IsaiahAnson)).

<picture><img src="docs/assets/readme/route-6.svg" alt="" width="100%" /></picture>
