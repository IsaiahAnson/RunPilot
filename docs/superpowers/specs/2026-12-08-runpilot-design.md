# RunPilot design: Claude plays and tests modded Risk of Rain 2

Date: 2026-12-08, revised 2026-12-09 after the design review. Author: Claude for Mentalize. Status: design for v0.1.

Research behind every pick: `docs/research/` (8 topic reports plus a critic pass). The design review is in `docs/research/review/`: a builder check, then three checks run against today's files (every game member named here, the proof scenario against the game's own data, and a safety red team whose top four findings were re-checked by separate agents trying to refute them). Members were checked in RoR2.dll 1.5.1 (build 26929763), BepInEx 5.4.21, HarmonyX 2.9.0, Zio 0.7.3, Facepunch.Steamworks, Rewired_Core and Mono's System.dll. Section 18 lists the calls I made; section 19 holds the one open question.

## 1. Intent

Mentalize maintains 15 Risk of Rain 2 mod repos with 141 open issues. About 32 can be checked in single player and 46 more partly. Every in-game check today needs him at the keyboard, and results are typed into TESTING.md by hand. The offline harnesses (hundreds of PASS/FAIL checks per repo) can't run Unity or RoR2 code, and the only in-game automation, WildbornBot, only knows Wildborn.

RunPilot lets Claude do the in-game half on its own: build a throwaway mod profile, launch the game on it offline, set up the exact conditions an issue describes, play by direct control or an autopilot, watch state, logs and screen, grade the outcome with evidence, and draft the TESTING.md round and the issue update. It works for any RoR2 mod, not just one.

Success: a real open issue goes from "not tested in game" to a graded A/B round with evidence and a drafted update, with no keyboard time from him, and his saves, settings and mod profiles provably untouched.

## 2. What exists and where it falls short

| Piece | What it does | Where it falls short |
|---|---|---|
| WildbornBot (plugin, 38 KB) + `wildborn_bot.py` + `wildborn_mcp.py` (Wildborn worktrees) | Polls `in.txt` every 0.1 s and writes `out.json`. Verbs: cmd, start, wait, until, autoplay, ride, tap, hold, move, aim, shot, sound, revive. Harmony input on PlayerCharacterMasterController, 5 save blocks, screenshots, Wwise audio capture, stdlib MCP. | Wildborn-only verbs. It lives in worktrees two other chats are editing and runs on the shared ItemConcepts Test profile, signed in to his main game profile. One mailbox (no concurrency, no events, 0.1 s polling). Its input patch kills human input and double-pushes moves. The resolution is forced every 0.1 s. State has no inventory, run, teleporter or interactables. Logs are filtered to Wildborn lines. Reports leak the Windows user name (Wildborn #148), and watcher rows are mostly NO DATA (#150). |
| CompatShield and 9 patch repos' `tools/run_tests.ps1` (net472 x86 harnesses) | Offline PASS/FAIL/RESULT checks: Cecil reads, stand-ins, real IL patching. | Can't load Unity or RoR2 types ("Only a game launch confirms the plugin in the game"). |
| `install_on_close.ps1` in each patch repo | Waits for the game to close, copies the DLL, checks hashes. | Proof ends at a file hash. Nothing checks what the game loaded. |
| RoR2 Mod Watcher (`ror2watch`, `error_census.py`) | Tails and analyzes `LogOutput.log`. | Passive only: no control, no grading. |
| `make_clean_profile.py` | Builds a small TMM profile from a source profile with dependency closure. | Writes into TMM's own profiles folder, and nothing marks the result as a test profile. |
| WildbornSpike | Traces plus PASS/FAIL/NO DATA tables. | Wildborn-specific. |
| learnharness-pez | Not game-related. The GitHub repo is gone (404). Its failing CI was most likely stale 3-model pins after Fable 5.2; the fixes are on local branches only. | Follow-up, out of scope. |

Kept from them: WildbornBot's flag gate, block list, single-player start, Wwise capture idea and PID ownership; `set-config.py`'s outside-the-package process start; make_clean_profile's closure walk; the PASS/FAIL/RESULT line protocol; TESTING.md rounds; and the evidence ladder (Seen, Narrowed, Isolated, Confirmed).

## 3. Goals, non-goals, anti-goals

Goals (v0.1)
1. Build lab profiles (minimal from chosen packages, or a full mirror of a TMM profile) outside TMM and outside AppData, and toggle any mod or patcher in or out for A/B.
2. Launch RoR2 on a lab profile, offline single player, in a 1280x720 window that never takes his focus or mouse, kept behind his work on his second monitor, muted.
3. Start a run with survivor, skill loadout, seed, first stage, difficulty and artifacts, then verify each was applied.
4. Play by direct control (move, look/aim, jump, sprint, each skill, equipment, interact, choose) and by an autopilot that fights, loots, charges the teleporter and moves to the next stage.
5. Set up conditions: items, equipment, money, level, spawns at exact places, no natural spawns, god or buddha, respawn, teleport, stage change, time scale, config values.
6. Observe: state snapshots, typed events, all logs with exception signatures and the plugin that threw them, screenshots.
7. Assert and report: log, state, series and screen checks with evidence on every row; JSONL, Markdown and HTML reports; the HTML on the Agentic OS ring; TESTING.md round and issue comment drafts.
8. All of it from a CLI and an MCP server.

Non-goals: multiplayer of any kind; judging feel, art or balance; replacing the offline harnesses; hot reload of the mod under test (v0.2+); bit-exact replays.

Anti-goals (a failure even if it "works"):
- Any write to his saves, cloud files, Steam stats or achievements, the shared game config and run history, LocalLow, the Hopoo registry key, or his TMM profiles.
- A lab launch that keeps going when a guard is missing. It must die at once instead.
- Any lobby or network play.
- Taking his mouse, keyboard or focus.
- Green reports with no data behind them.
- A bot round recorded as `tested-in-game` without his say.

## 4. Constraints and facts

- His hard rules: draft, don't send; nothing public without his yes; check the noreply identity before every push; back up the save folder before every launch; separate test profile; offline single player only; Opus 5.5 Medium or higher for any model call; `cua-driver.exe` in computer-use requests; use repo-standard.
- Game 1.5.1, Steam build 26929763 (it auto-updated on 2026-12-08), Unity 2021.3.45f2, Mono .NET 4.x, D3D11, Rewired native input. Doorstop 4.0.0 is in the game root; every TMM launch is `steam.exe -applaunch 632360 --doorstop-enabled true --doorstop-target-assembly <profile>\BepInEx\core\BepInEx.Preloader.dll`.
- BepInEx 5.4.21, HarmonyX 2.9.0 (`0Harmony.dll`), Newtonsoft.Json 12.0.301 (via RoR2BepInExPack), Zio 0.7.3 and SimpleJSON in the game.
- How BepInEx boots here (decompiled preloader plus his logs). These facts shape the whole safety design:
  - The chainloader starts from `RoR2.Console`'s static constructor: BepInExPack writes that entry point into RoR2.dll at load. If any preloader patcher throws while patching RoR2.dll, BepInEx logs "This assembly will not be patched" and RoR2.dll loads clean from disk: no chainloader, no plugins, no RunPilot.
  - Missing dependencies, plugin load errors, and exceptions in a patcher's `Initialize` or `Finish` are only logged.
  - Patchers load with `Assembly.LoadFile`. `Initialize` runs for every patcher before any `Patch`; patched assemblies are loaded before `Finish`. The preloader's assembly resolver stays registered for the whole session and binds a reference by simple name to an assembly that is already loaded.
  - So nothing inside RunPilot.dll alone can guarantee a guarded boot.
- Doorstop in the game root is enabled with a relative target that doesn't exist there. A launch whose arguments get lost boots vanilla, signed in to his real profile. One of his heavy profiles reached `LoadUserProfiles` 175 s after the chainloader started and then granted achievements on his real profile, inside the old design's 240 s hello wait.
- Unity writes the 14 screen values of `HKCU\Software\Hopoo Games, LLC\Risk of Rain 2` (resolution, fullscreen mode, refresh rate, monitor, window position and their defaults) the moment the window is created, moved or resized. UnityPlayer.dll writes them with a direct `RegSetValueExA` call, not at quit. Claude's MSIX package holds a stale shadow of that key (a session count of 111 inside the package, 169 outside), so the key is read and compared only from a process started outside the package.
- Saves: Steam Cloud is on. Every TMM profile and vanilla share one save set: Steam `userdata\<steamid3>\632360\remote\` (UserProfiles XML, config.cfg, RiskUI, Aerolt) and `remotecache.vdf`; the game's `Config\config.cfg` (rewritten on every quit) and `RunReports\History` (30-entry cap, so every game over deletes the oldest); LocalLow `Hopoo Games, LLC\Risk of Rain 2` (`ProperSave`, `ModdedSaves`, `LobbyVotesSave`, `Player.log`); `UserGameStats_*_632360.bin`; and the Hopoo registry key (fullscreen 2560x1440 at 165 Hz, monitor 0).
- Claude desktop is an MSIX package. New top-level AppData folders and HKCU writes made from inside it are virtualized; the game, Steam and TMM never see them. Anything RunPilot writes for the game lives outside AppData, and anything that touches the game or the Hopoo key is started outside the package through WMI. If Steam isn't running, a `steam.exe` started from here would live inside the package and die with Claude's process tree, so RunPilot refuses to launch without a running Steam.
- Focus: Windows lets a background process take the foreground after 200 s without input (ForegroundLockTimeout 200000, the default). That is exactly when an autonomous launch happens. RoR2 locks or confines the cursor every frame from two places, `MPEventSystemManager.Update` and `RoR2Application.UpdateCursorState`; Unity applies it while the window has focus.
- Steam counts `UnityCrashHandler64.exe --attach <pid>` and `bepinex_gui.exe` as part of the game. It stays "In-Game", and blocks his next launch, until all of them exit.
- Only one RoR2 can run per Steam account. Two other chats run Wildborn rounds, so every launch checks first that no RoR2 is running, and checks again right before the start.

## 5. Approaches considered

| Approach | How | Verdict |
|---|---|---|
| **A. In-process plugin + local API + Python bridge (picked)** | A BepInEx plugin inside the game reads and drives everything on the main thread and serves HTTP/JSON on 127.0.0.1 with a per-run token. A guard preloader makes the lab profile fail dead. A Python bridge owns profiles, safety, launch, scenarios, reports and MCP. | Full state access, exact input, typed events, deterministic setup, no focus needed. It costs a plugin to maintain across game updates, which the guard's member check and the self-tests catch. |
| B. External only: OS input, screen capture, log tailing | SendInput or a virtual gamepad, OCR or vision on frames, LogOutput tail. | Needs the window focused (takes his PC), can't read state, imprecise aim, can't set up conditions. Rejected. |
| C. Extend WildbornBot | Add verbs to the existing bot. | Tied to Wildborn, edited by two other chats, file mailbox, signed in to his real profile. Rejected as a base; its proven pieces are reused. |
| D. Memory reading or Frida from outside | Read and patch the process externally. | Brittle across updates, no main-thread safety, harder than A for less. Rejected. |

Sub-choices inside A:
- **Boot safety**: a fail-dead guard preloader. `RunPilot.Guard.dll` sits in every lab profile's patchers folder. It checks the session before any game code runs, writes its blocks into RoR2.dll and Facepunch.Steamworks.dll with Cecil as they load, blocks Unity's registry writes, and ends the process on any doubt. Rejected: guards only inside RunPilot.dll, which a dependency error, a patcher exception or an argument Steam drops would silently skip, leaving a plain game signed in to his real profile (review RT-01).
- **Exit**: every exit is `TerminateProcess` through one routine, LabExit. Rejected: `Application.Quit`, which runs `SaveArchiveConVars`, a blocking save of every signed-in profile and every mod's quit handler, and which needs the main thread, so it can't end a hung game (RT-02).
- **Display settings**: block UnityPlayer.dll's own registry writes from the guard, check the key from outside the package, restore only on his yes. Rejected: `reg export` and `reg import` from the bridge, which read the package's stale shadow and would push stale values into his real key on every run (RT-03).
- **Save isolation**: redirect the game's cloud storage to the run's lab folder (Zio `SubFileSystem`). The guard makes any write to Steam storage, and any profile load or save before RunPilot is armed, end the process. Rejected as the only defense: Wildborn's approach of skipping saves while signed in to his real profile, where one missed save path writes to his cloud.
- **Transport**: Mono's managed `HttpListener` on the literal prefix `http://127.0.0.1:{port}/`, behind an `ITransport` seam with a raw `TcpListener` fallback bound to `IPAddress.Loopback`. It already runs inside RoR2 (RiskOfChaos), binds loopback only for an IP-literal prefix, and rejects bad Host headers. Rejected: WebSockets (`AcceptWebSocketAsync` throws `NotImplementedException`), named pipes (unproven in Unity Mono), files (polling).
- **Input**: one virtual input layer feeding the game's own input path (HarmonyX `MethodReplacer` at PlayerCharacterMasterController's Rewired call sites), not Wildborn's prefix that skips the method. Human input keeps working, and sprint toggles and AutoSprint behave.
- **Autopilot**: our own in-process behaviors (targeting, navigation through the game's node graph, interaction and teleporter state machines) writing only to the virtual input. Rejected for v0.1: handing the body to the game's AI (BaseAI and the survivor's `MonsterMaster` drivers), because modded survivors often have no AI master; it is kept as an optional v0.2 layer.
- **Launch**: Steam `-applaunch` with the Doorstop args, started through WMI `Win32_Process.Create`, exactly as TMM launches but pointed at a lab profile. Rejected: launching the exe directly (no Steam auth), and r2modman CLI (not installed; TMM has no CLI).
- **MCP**: the installed mcp 1.26.0 (FastMCP) over stdio with about 15 coarse tools. Rejected for now: the mcp 2.x upgrade, which needs a download and a venv for no v0.1 gain.

## 6. Architecture

```
Claude ── MCP stdio ──> bridge/rp_mcp.py ─┐
scripts ── CLI ───────> bridge/rp.py ─────┤   runpilot (Python, stdlib + PyYAML + mcp): lab · profiles ·
                                          │   baseline · launcher · watch · client · scenario · checks ·
                                          │   report · drafts · ring
                                          │        │ HTTP/1.1 + JSON on 127.0.0.1, bearer token, lease
                                          │        v
          started outside Claude's package through WMI Win32_Process.Create:
            steam.exe -applaunch 632360 --doorstop-* <lab profile> --runpilot <run>\session.json ...
            python regwatch.py (Hopoo key snapshot before launch, check after the game exits)
                                          v
Risk of Rain 2.exe
  Doorstop → BepInEx preloader (lab profile)
    RunPilot.Guard.dll (patcher, fail dead): session check · registry write block ·
        Cecil blocks in RoR2.dll and Facepunch.Steamworks.dll · member check · marker check in Finish
  → RoR2.Console static constructor → chainloader → RunPilot.dll (plugin)
    Arming: cloud redirect · pins · Harmony layers · LabExit · window and cursor · armed flag
    Pump → Server; watchdogs (orphan, lobby, stall)
    Modules: Run · Setup · Control (VirtualInput) · Autopilot · State · Events · Logs · Capture
```

Repo layout (private `IsaiahAnson/RunPilot`):
```
plugin/RunPilot/            BepInEx plugin (netstandard2.1, C# 9)
plugin/RunPilot.Guard/      preloader patcher (netstandard2.1, C# 9); compiles in Core's session and JSON files
plugin/RunPilot.Core/       pure logic, no Unity: HTTP checks, auth, jobs, event ring, log signatures, JSON, session rules
plugin/RunPilot.Core.Tests/ net6.0 console harness, PASS/FAIL/RESULT lines (also drives the guard's offline tests)
bridge/runpilot/            Python package; bridge/rp.py (CLI), bridge/rp_mcp.py (MCP), bridge/regwatch.py
bridge/tests/               unittest, with a fake /v1 server
scenarios/                  YAML scenarios (smoke, autopilot-stage1, ancientscepter-flower)
docs/                       design, plan, research, review, PROTOCOL.md, gotchas.md
tools/                      build.ps1, run_tests.ps1
```

The guard links Core's session and JSON source files instead of referencing RunPilot.Core.dll, so it loads with nothing but BepInEx core.

## 7. The lab

Root `%USERPROFILE%\RoR2TestLab`, outside AppData, so the game sees exactly what RunPilot writes. The bridge accepts `RUNPILOT_LAB` for tests; the guard and the plugin never read environment variables (Steam starts the game with its own environment) and find the lab from their own file path and the profile marker.
```
profiles\<name>\                         lab profiles; BepInEx root for the game
profiles\<name>\runpilot.profile.json     marker: kind (minimal|mirror), source, packages, sideloads with hashes,
                                          toggles, guard and plugin hashes, contaminated flag, outside writers
cloud-template\                           UserProfiles\<testguid>.xml + config.cfg, template.json (the GUID)
runs\<id>\                                owner-only ACL: session.json (token scrubbed once read), guard.json,
                                          hello.json, run.json, exit.json, cloud\, persist\, Player.log,
                                          LogOutput.log copy, events.jsonl, logs.jsonl, trace.jsonl, frames\,
                                          baseline\, registry.json, registry-check.json, watch.jsonl, stop.json
results\<set>\                            results.json, report.md, report.html and drafts\ for one scenario run
golden\registry.json                      the first clean snapshot of the Hopoo key; later runs never replace it
lock                                      one launch at a time (exclusive create: PID and time; stale once that PID is gone)
```

Lab profiles:
- **minimal**: named packages plus their dependency closure, copied byte for byte from a source TMM profile's folders (default source Default, read-only), plus the Doorstop files, `BepInEx\core`, `RunPilot.Guard.dll` in `BepInEx\patchers\RunPilot\`, `RunPilot.dll` in `BepInEx\plugins\RunPilot\` and any side-loaded DLLs. `RiskofThunder-BepInEx_GUI` is left out of the closure, so no GUI process can start. `MMHOOK_RoR2.dll` is never copied: HookGenPatcher rebuilds it on the first launch (slow; the boot timeout allows it), because RoR2.dll changed with the 2026-12-08 update. Minimal profiles are clean for L1 determinism.
- **mirror**: a full copy of a TMM profile, best-effort in v0.1 (section 19). Contaminated for L1+ if it carries StartInBazaar, StartBonusMod, LobbyVotesSave, ProperSave, AutoBuyShop or AutoSprint. Mods that write outside the profile (RiskOfWaitingReduxData in the game root, ProperSave and LobbyVotesSave in LocalLow) are listed in the marker and either redirected (section 9.4) or toggled off; network mods (thunderstoreinterface and the like) are toggled off.
- **Lab-only config**: `BepInEx.GUI.cfg` with the GUI disabled, `[Logging.Console] Enabled = false`, and BepInEx logging as in Default (`UnityLogListening`, `WriteUnityLog`, `LogLevels All`, `AppendLog false`). Pre-flight checks all of it.
- **Toggles**: `rp profile toggle <name> <relpath> on|off` renames every `*.dll` under the path to `*.dll.old` and back, the convention his patch rounds already use. BepInEx scans the patchers and plugins folders recursively for `*.dll`, so renaming a folder disables nothing. Toggle refuses the guard and RunPilot.dll and records the state in the marker.
- **Names and paths**: profile and scenario names match `^[a-z0-9][a-z0-9-]{0,31}$`. Every relpath is resolved (realpath) and must stay inside the profile, also for retention and deletes. Reparse points and files with more than one hard link are refused. Side-loads come only from his repos' build outputs, with the hash recorded in the marker.

Cloud template (the same shape as his Steam cloud folder, because `SaveSystem.LoadUserProfiles` reads only `/UserProfiles` from cloud storage: every `*.xml` as a profile and every `*.cfg` through `Console.LoadUserConfigFile`, then signs in):
- `UserProfiles\<testguid>.xml` is his main profile XML (the one his game `Config\config.cfg` names in `user_profile_main`), copied read-only, renamed "RunPilot Test" with a new GUID, so unlocks and loadouts are realistic. The file name without `.xml` must equal the GUID.
- `UserProfiles\config.cfg` is his cloud `UserProfiles\config.cfg` without `user_profile_main`, followed by `user_profile_main <testguid>`, `intro_skip 1`, `splash_skip 1`, `volume_master 0`, `audio_focused_only 1`, `fps_max 60`, `window_mode Window`, `resolution 1280x720x60`. The plugin pins the same values in code (section 9.4), because the cloud file is read late and his game `Config\config.cfg` runs first.
- Each run gets a fresh copy in `runs\<id>\cloud\` (with `UserProfiles` created, because `SubFileSystem` throws on a missing folder), so every run starts from the same profile and the copy afterwards shows exactly what the game tried to save.

Retention: keep the last 20 runs (configurable); keep frames only for runs with failures or reports; profiles are deleted only on request.

## 8. Bridge (Python)

Modules:
- `config` and `paths`: game folder, Steam, steamid3, TMM DataFolder, lab, game exe, appmanifest.
- `procs`: Toolhelp32 process list, WMI create from structured arguments (never string-built PowerShell), process handles (`OpenProcess` with `PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`), wait for exit, terminate by handle.
- `lab` and `profiles`: build, mirror, toggle, verify, list.
- `baseline`: backup, hash, verify; Steam per-file checks.
- `regwatch.py`: a standalone script the bridge starts through WMI (`python -B -I`, outside the package, using `winreg`). `snapshot` writes `registry.json`; `watch <pid>` waits for that PID to exit by any path and writes `registry-check.json`; `restore` sets exactly the changed values back and deletes added ones, only when he has said yes.
- `launcher`: the launch and stop flows.
- `watch`: the process, focus and Steam watchers that run from the start of a launch until the game and its children exit.
- `client`: HTTP with the token, long-poll, typed errors, the lease keeper.
- `scenario`, `checks`, `report`, `drafts`, `ring`, `redact`, `cli`, `mcp_server`.

Launch flow (`rp launch <profile>`), every step fail-closed with a typed error:
1. Pre-flight:
   - Steam is running.
   - `appmanifest_632360.acf` has StateFlags 4 and `buildid` equal to `TargetBuildID` (no update pending).
   - No `Risk of Rain 2.exe`, `bepinex_gui.exe` or RoR2 crash handler is running. A stale owned game from an earlier run (its `run.json` PID is alive, its command line carries that run id, and its heartbeat is stale) is terminated by handle after re-checking image path, creation time and run id; anything else running refuses the launch.
   - The lab lock is free.
   - The profile has the marker and lives under `<lab>\profiles\`; the guard and RunPilot hashes match the marker; the GUI and console logging are off; a minimal profile has no `bepinex_gui.exe`.
   - The game-root Doorstop files hash-match the profile's.
   - Steam LaunchOptions for 632360 are empty.
   - On a game build not seen before, `rp doctor --members` runs the member check (a net6 Cecil reader using BepInEx core's `Mono.Cecil.dll`) of every RoR2, Facepunch and Zio member the guard and plugin use, against `Managed\RoR2.dll`; any miss refuses the launch.
   - Optional: defer while `SHQueryUserNotificationState` says he is in a full-screen game, a presentation or busy.
2. Baseline (read-only), copied and SHA-256'd into `runs\<id>\baseline\`:
   - the full Steam `userdata\<steamid3>\632360\` folder (`remote\` and `remotecache.vdf`), his required pre-launch backup;
   - the game's `Config\`, `RunReports\History`, and the top levels of the game root and `Risk of Rain 2_Data`;
   - all of LocalLow `Hopoo Games, LLC\Risk of Rain 2`;
   - `UserGameStats_*_632360.bin` (mtime and hash);
   - the Hopoo key, through `regwatch.py snapshot` started via WMI: every value's name, type and bytes, plus the key's LastWriteTime. The first clean snapshot is also kept as `golden\registry.json`.
3. Run folder: owner-only ACL; a fresh cloud copy; `persist\`; `session.json` with run id, created time, nonce, a 43-character base64url token, the expected BepInEx root, cloud and persist paths, the test profile GUID, port hint and limits. The token never goes on the command line.
4. Right before the start, check again that no RoR2 is running (closes the race with WildbornBot or his own launch).
5. Start through WMI: `steam.exe -applaunch 632360 --doorstop-enabled true --doorstop-target-assembly <profile>\BepInEx\core\BepInEx.Preloader.dll --runpilot <run>\session.json -logFile <run>\Player.log -screen-fullscreen 0 -screen-width 1280 -screen-height 720 -silent-crashes`. Never `--enableCrossplay` or `--disableCrossplay` (they write the registry). `-monitor <n>` is added only once the selftest has shown that the registry block covers window creation (section 14). Then start `regwatch.py watch` through WMI as soon as the game PID is known; it survives Claude closing.
6. Watch, every 250 ms from the create until the game and its children exit:
   - Each new `Risk of Rain 2.exe` is opened by handle at once and classified by its `Win32_Process.CommandLine`:
     - it carries this run's `--runpilot`: it's ours; the handle is kept for the whole run and every kill goes through it;
     - its Doorstop target is under TMM's profiles folder: his own launch; the run aborts and his game is never touched;
     - anything else (no RunPilot arguments, for example Steam dropped them, so it boots vanilla on his real profile): terminate it through the handle.
   - Exactly one RoR2 process may exist, and it must carry this run id; otherwise stop ours and fail with "another launcher raced".
   - `runs\<id>\guard.json` must appear within 15 s of the process start (tuned from measured boots in LIVE A) and name this PID; otherwise terminate and fail with "the guard didn't run", saying whether the lab profile's `LogOutput.log` was rewritten (BepInEx started) or not.
   - Track the children: `UnityCrashHandler64.exe --attach <pid>` and `bepinex_gui.exe`.
   - Focus: if the foreground window belongs to the game or its children while the owner isn't Human, demote it (`ShowWindowAsync` minimize, then show without activating; the window may be "Not Responding" while plugins load) and log `harness.focus_stolen`. A cursor clip inside the game window is logged too. Either one fails the report's "didn't take your PC" row.
7. Wait for `hello.json` (240 s, or 600 s on a first boot that rebuilds MMHOOK): the PID matches, `armed` is true, and every guard block, pin and layer is applied. Before the first request carries the token, check that the owner of the `127.0.0.1:<port>` listener (GetExtendedTcpTable) is the game PID. Otherwise stop and fail.
8. Keep the system awake while the run is live (`SetThreadExecutionState`).

After a failed launch the lock stays held and the watcher keeps running until StateFlags is 4 again and no RoR2 has started for 5 minutes, so a start that Steam delays (for example behind an update) can't run unwatched.

Stop flow (`rp stop`):
1. Steam check while the game is still alive: compare `remotecache.vdf`'s per-file sha entries and the `remote\` files with the baseline taken after the game process appeared (after Steam's pre-launch sync); never hash or restore the vdf as a whole. On any change the game is left alive and paused (time scale 0, input released) and RunPilot asks him, because Steam uploads only after the game exits.
2. `POST /v1/quit` (202). The plugin's watchdog runs LabExit within 250 ms: flush the logs, write `exit.json`, `TerminateProcess`. Nothing the game would run at quit runs.
3. Wait up to 10 s on the owned handle, then terminate through it. End the tracked children (the crash handler attached to our PID, `bepinex_gui.exe`).
4. Copy the lab `LogOutput.log`, read `exit.json`. Crash folders newer than the launch stay in the run folder; `.dmp` files are never attached to anything.
5. Verify:
   - every other baseline path is re-hashed;
   - `registry-check.json` from `regwatch.py watch` (outside the package): any change is reported with a one-line restore command, which runs only on his yes and restores exactly the changed values from the golden snapshot;
   - Steam's `gameprocess_log.txt` shows "Remove 632360 from running list".
   - Nothing changed: the report ends with "Your saves and settings didn't change". Anything changed: the run fails with the list of changes, and RunPilot asks before restoring anything.
6. Release the lock.

The same verify runs on every failure path, not only in `rp stop`.

## 9. In-game parts (C#)

`RunPilot.Guard.dll` and `RunPilot.dll`, netstandard2.1, reference the game's Managed folder and BepInEx core (no publicized assemblies; private members through `AccessTools` with cached delegates, each resolved in a startup self-test). Plugin GUID `com.Mentalize.RunPilot`.

### 9.1 Guard (`RunPilot.Guard.dll`, preloader patcher, fail dead)

It lives only in lab profiles, in `BepInEx\patchers\RunPilot\`, and works without RunPilot.dll. A lab profile can't be played outside RunPilot: launched by TMM or without RunPilot's arguments, it ends itself at boot.

- `Initialize()` (runs before any RoR2 code, and before the window exists if Unity starts Mono first; section 14 proves it):
  1. Find the lab from its own path: `<lab>\profiles\<name>\BepInEx\patchers\RunPilot\RunPilot.Guard.dll`, with `<lab>\profiles\<name>\runpilot.profile.json` present.
  2. The real command line (`Environment.GetCommandLineArgs`) carries `--runpilot <lab>\runs\<id>\session.json`.
  3. `session.json` has protocol 1, was created less than 5 minutes ago, names this BepInEx root, and is unused: `runs\<id>\guard.json` is created with `FileMode.CreateNew`, holding the PID, process start time and guard version.
  4. Put the nonce and run folder in AppDomain data (`RunPilot.Nonce`, `RunPilot.RunDir`).
  5. Block registry writes: point UnityPlayer.dll's own import slots for `ADVAPI32!RegSetValueExA`, `ADVAPI32!RegDeleteValueA` and `SHLWAPI!SHDeleteKeyW` at a stub that returns success without writing. Slots are found by name in the PE import table, never by address; each blocked write is counted for hello. A missing slot, or a slot that doesn't point at the expected export, ends the process.
- `TargetDLLs`: `RoR2.dll`, `Facepunch.Steamworks.dll`.
- `Patch(RoR2.dll)`, with Cecil:
  - Add a marker type with a `Ping()` that calls back into the guard.
  - Skip outright (`ret` first, `false` for bool methods): `Console.SaveArchiveConVars`, `AchievementSystemSteam.AddAchievement`, `RunReport.Save`, `MorgueManager.OnClientGameOverGlobal`, `WeeklyRun.ClientSubmitLeaderboardScore`, `SteamworksRichPresenceManager.SetKeyValue`, `SteamworksInviteManager.SetKeyValue`.
  - End the process at entry: `SteamworksRemoteStorageFileSystem.OpenFileImpl` when the access includes Write (FileMode.Open with Write also reaches the file), and `DeleteFileImpl` always. Every other mutator there throws `NotImplementedException` or does nothing.
  - End the process at the entry of `SaveSystem.LoadUserProfiles` and `SaveSystem.Save(UserProfile, bool)` unless AppDomain `RunPilot.Armed` equals the nonce and the target file system (`RoR2Application.cloudStorage`, or the profile's `fileSystem` in Save) is the same object arming stored as AppDomain `RunPilot.LabFs` (`ReferenceEquals`); a null or any other file system ends the process. `Save` is the one path for every profile write (RequestSave, StaticUpdate, Shutdown and OnLogout all go through it).
  - Resolve every RoR2, Facepunch and Zio member the guard or RunPilot.dll uses; any miss ends the process.
  - Injected code calls public static methods of RunPilot.Guard, which the preloader's resolver binds to the loaded guard. The guard never throws out of `Patch`: BepInEx would swallow it and load RoR2.dll unpatched.
- `Patch(Facepunch.Steamworks.dll)`: end the process at the entry of `RemoteStorage.CreateFile`, `WriteString` and `WriteBytes`, `RemoteFile.Write*`, `Delete`, `Forget` and `Share`, and `Achievement.Reset`; skip `Achievement.Trigger` (returns false).
- `Finish()` (after the patched assemblies are loaded): if no loaded RoR2 assembly carries the marker (another patcher threw on RoR2.dll, so BepInEx dropped every RoR2 patch, the chainloader entry included), or `Ping()` through the marker doesn't reach the guard, end the process.
- Ending the process is LabExit (9.2). The guard has its own copy so it doesn't depend on the plugin.

### 9.2 LabExit (one exit for every path)

`LabExit.Now(reason, code)`: idempotent (Interlocked) and callable from any thread. It spends at most 2 s flushing RunPilot's JSONL writers, `exit.json {reason, code, frame, utc}` (written with `FileStream.Flush(true)`) and BepInEx's `DiskLogListener` writer (BepInEx otherwise flushes only every 2 s), then calls kernel32 `TerminateProcess(GetCurrentProcess(), code)`. The P/Invokes are prelinked (`Marshal.Prelink`) and the buffers preallocated in Awake, so the exit path neither compiles nor allocates during a hang.

Never `Application.Quit`, `Environment.Exit`, `Environment.FailFast` (it starts the crash handler) or the `quit` command.

Callers: every guard or arming failure, the sign-in check, `/v1/quit`, the orphan timer, the lobby watchdog, and `Application.wantsToQuit` (subscribed in Awake, returning false), which catches the window's close button and Alt+F4, the menu's Quit, the `quit` command, the Steam-failure dialog's quit button and any mod calling `Application.Quit`.

### 9.3 Arming (`RunPilot.dll` Awake)

The chainloader runs from `RoR2.Console`'s static constructor, so every plugin's Awake runs before Steamworks starts, before `exec config`, before the splash and before profiles load.

1. Not a lab profile (no marker beside its BepInEx root): log "RunPilot: inactive (not a lab profile)" and do nothing else. A lab profile without the guard's AppDomain data: LabExit.
2. Read `session.json` (token, limits), then rewrite it without the token. The bridge keeps its copy in memory and in `run.json` inside the owner-only run folder.
3. Prelink LabExit and subscribe `Application.wantsToQuit`.
4. Apply the layers in 9.4. Each one is checked; any failure is a LabExit with the reason in `exit.json`.
5. Window (section 9.4, Window) and `Application.runInBackground = true` (RoR2 never sets it).
6. Arm: set AppDomain `RunPilot.Armed` to the nonce only after steps 4 and 5 succeeded. Until then the guard ends the process at `LoadUserProfiles`.
7. After sign-in, the first local user's `userProfile.fileSystem` must be the lab file system; otherwise LabExit.
8. Start the server and write `hello.json`: PID, port, versions, guard results (blocks, registry slots, members checked, blocked writes so far), pins, layers, `cursorWritersPatched: 2`, `windowWasForeground`, `windowDemoted`, `armed`.

Awake's own body touches RoR2 members only through reflection inside try/catch, so a member that drifted in a game update means "never armed" (and the guard ends the boot), never an exception that skips the rest.

### 9.4 Layers applied at arming

- **Cloud redirect**: a postfix on the `SteamworksClientManager` constructor sets `RoR2Application.cloudStorage` (a static field of type `Zio.FileSystems.FileSystem`) to `new SubFileSystem(pfs, pfs.ConvertPathFromInternal(<run cloud>))`, catching everything (failure: LabExit). Not an `onLoaded` handler: a throwing handler there sets `steamworksFailed`, shows a Quit-only dialog and skips `LoadUserProfiles`. A `LoadUserProfiles` prefix asserts the lab file system too (the guard checks it as well).
- **Pins**: prefixes on `SetString` of `user_profile_main` (the test GUID; the private `LocalUserManager+UserProfileMainConVar`, which signs in whatever it last received with no fallback), `volume_master` (0), `audio_focused_only` (1), `window_mode` (Window), `resolution` (1280x720x60) and `fps_max` (60) replace any value. The cloud config's `splash_skip` and `intro_skip` are read too late, so a prefix on the private `SplashScreenController.Start` and `IntroCutsceneController.shouldSkip` skip them in code.
- **Second layer behind the guard**: Harmony skips of `PlayerPrefs.Save`, `Set*`, `DeleteKey` and `DeleteAll` (`PlayerPrefsIntConVar` saves while the game runs), and of the game's bad-file report writer `OutputBadFileResults` (the run fails with the reason instead).
- **Outside writers** (mirrors): detour `Application.persistentDataPath` to `runs\<id>\persist` where HarmonyX can patch that call; otherwise the marker's outside writers are toggled off. The widened LocalLow baseline catches any miss.
- **Lobbies and invites**: skip `SteamworksLobbyManager.OnLobbyJoinRequested`, `JoinLobby`, `CreateLobby` and the `pendingSteamworksLobbyId` setter; `SteamworksInviteManager.OnInvitedToGame` and `OnGameServerChangeRequested`; and the EOS lobby equivalents.
- **Console** (every source: one prefix on `Console.RunCmd(ConsoleInternalCommandArgs)` covers `SubmitCmd`, DebugToolkit's `InvokeCMD`, the clipboard lobby join and Steam invites):
  - vanilla ConCommands (declared in RoR2.dll) pass except a deny list: `host` with anything but `0`, `connect`, `steam_lobby_*`, `lobby_*`, `kick_steam`, `ban_steam`, `quit`, `user_profile_save`, `user_profile_copy`, `user_profile_delete`, `create_corrupted_profiles`, `userprofile_test_buffer_overflow`;
  - mod ConCommands pass only if allow-listed (DebugToolkit's set, plus extras a scenario declares);
  - ConVars pass except the server network ones (`sv_listen`, `sv_port`, `sv_ip`, `sv_maxplayers`, `sv_password`, `sv_hostname`, `sv_custom_tags`); pinned ones are re-pinned;
  - every block becomes a `harness.console_blocked` event.
- **Cursor**: `MethodReplacer` swaps the `Cursor.set_lockState` call in both `MPEventSystemManager.Update` and `RoR2Application.UpdateCursorState` for a shim that applies the game's mode only while the owner is Human and the window is focused, and `CursorLockMode.None` otherwise. Exactly one replacement in each, or LabExit. Awake runs before the game creates `MPEventSystemManager`, so the first lock never happens.
- **Window**: find the game's window by PID. If it is the foreground window, hand focus to the next visible window in z-order (allowed at that moment); otherwise minimize and show it without activating. Then `SetWindowPos(hwnd, HWND_BOTTOM, x, y, 0, 0, SWP_NOACTIVATE | SWP_NOSIZE)` into the second monitor's work area (found with `EnumDisplayMonitors`). Repeat from `OnApplicationFocus(true)` while the owner isn't Human, never every frame. Never `Screen.MoveMainWindowTo`.

### 9.5 Transport and API

- `HttpListener` on `http://127.0.0.1:{port}/` (default 17630, then the next 20 ports; the IP literal is asserted at startup). A self-probe runs after Start, and a watchdog rebuilds the listener if the accept loop dies.
- Every request:
  - `Host` must equal `127.0.0.1:{port}`;
  - any `Origin`, or a `Sec-Fetch-Site` other than `none`, gets 403;
  - the bearer token is compared in constant time (401 with no detail);
  - POST must be `application/json` (415);
  - bodies are limited to 1 MiB (413);
  - there are no CORS headers and OPTIONS gets 405.
- Every mutating call (`/v1/call`, job cancel, `/v1/quit`) also needs the current lease (409 without it). The lease is bound to the bridge that launched the game.
- Endpoints, all under `/v1`:

  | Method | Path | Purpose |
  |---|---|---|
  | GET | `/v1/hello` | identity, versions, guard and arming results, limits |
  | GET | `/v1/health` | frame, last frame age, scene, paused, timeScale, focus, queue, stall, input owner |
  | GET | `/v1/commands` | command descriptors |
  | POST | `/v1/call` | `{command, args, timeoutMs, waitMs}`: 200 with the result, or 202 with a job id |
  | GET | `/v1/jobs/{id}?waitMs=` | job result or status |
  | POST | `/v1/jobs/{id}/cancel` | cancel a job |
  | GET | `/v1/events?after=&waitMs=&kinds=` | events since a cursor (long-poll) |
  | GET | `/v1/logs?after=&min=&sig=` | log records |
  | POST | `/v1/lease` | acquire, renew or release the session lease |
  | GET | `/v1/capture?size=&q=&hud=` | `image/jpeg` |
  | POST | `/v1/quit` | 202; the watchdog runs LabExit within 250 ms |

- Errors: `{ok:false, error:{kind, message, retryable, data}}`, with the kinds and HTTP codes of PROTOCOL §2 (for example invalid_request 400, conflict 409, precondition_failed 412, busy 429, unavailable 503, timeout 504).

### 9.6 Pump, jobs, clocks, watchdogs

- Request threads never touch Unity or RoR2. They validate the request, enqueue a job (queue cap 32, then 429), and wait up to `min(waitMs, 25 s)`.
- The pump is the plugin's own MonoBehaviour on a hidden DontDestroyOnLoad object. Every entry point catches everything. When idle it does nothing and allocates nothing; otherwise it runs jobs for up to 2 ms per frame.
- Jobs are IEnumerator steps with realtime deadlines, so a pause can't hang one. Wait primitives: Frames, Ticks, RealSeconds, GameSeconds (capped in real time), Until(predicate, timeout).
- Completion is exactly-once via `Interlocked.CompareExchange`. A cancelled or timed-out job is disposed on the main thread so its `finally` releases input.
- A tick clock that doesn't depend on the player having a body counts FixedUpdates on `RoR2Application.onFixedUpdate`. The game invokes that event without try/catch, so a throwing handler would break the handlers after it: ours catches everything.
- A watchdog thread (every 250 ms) enforces deadlines, marks a stall after 3 s without a frame, and runs LabExit for `/v1/quit` and the orphan timer, whether or not the main thread is stalled. `/v1/hello` and `/v1/health` are served off-thread from an immutable snapshot swapped once per frame, so they still answer while the game hangs.
- Orphan policy:
  - no lease renewal for 5 s: release all input and stop the autopilot;
  - no bridge contact for 10 minutes: LabExit("orphan"), so Steam never stays "In-Game" and blocks his own launch.
- Lobby watchdog (main thread, every 1 s): in a lobby, or `NetworkClient.active` while not in single player once a run has started: LabExit.

### 9.7 VirtualInput (the only writer of player input)

- A HarmonyX `MethodReplacer` swaps `Rewired.Player.GetButton(int)` and `GetAxis(int)` for static shims (`bool GetButton(Rewired.Player, int)` and `float GetAxis(Rewired.Player, int)`):
  - in `PlayerCharacterMasterController.PollInputToButtonBuffers`, exactly 10 GetButton and 2 GetAxis call sites;
  - in `PlayerCharacterMasterController.Update`, exactly 4 GetAxis call sites (actions 0 and 1 move, 12 and 13 look).
  `MethodReplacer` returns no count, so RunPilot counts the matching call sites itself. If any count differs (another mod rewrote them), control is refused and the reason reported.
- The shim returns the human's real input while the owner is Human, and virtual state while the owner is Claude or Autopilot.
- Virtual state:
  - camera-relative move axes, or a world direction converted at read time;
  - the 10 buttons the game reads: skill 1 to 4 (actions 7, 8, 9, 10: primary, secondary, utility, special), interact (5), sprint (18), equipment (6), jump (4), ping (28) and activate key item (44), plus the key-item cycle axis (47). Each button has hold and tick-counted tap queues. A tap holds until the game has seen the press, then releases for at least one tick, as press-to-fire skills, jump and interact need. (REX's Tangling Growth aims while held and fires on release, so a tap fires along the current aim.)
- Look: a postfix on the private `CameraRigController.EarlyUpdate`, applied only for the controlled user when the owner isn't Human. It aims the camera ray through the target point (pivot-based, recoil-compensated, pitch-clamped) and re-corrects every frame against `GetCameraRay()`, which is one frame old at that point, so it converges over a few frames. Targets can be an entity, a group's center, a point, or yaw and pitch.
- UI gate: the game drops body input while `LocalUser.isUIFocused` is true. A postfix on that getter returns false only when the owner isn't Human, the game isn't focused and no pause screen is open.
- Dead-man: virtual input expires unless refreshed within its TTL.
- Freeze and step (timeScale 0 plus step(n) with a drift guard) is v0.2 (L2).

### 9.8 Run start (`run.start`)

1. Gate on the title screen being ready: `RoR2Application.loadFinished` and `IsMainMenuInitialized`, `MainMenuController.instance.currentMenuScreen == titleMenuScreen`, a signed-in first local user on the lab file system, and `SimpleDialogBox.instancesList` empty. A dialog is reported with its text, never clicked blindly.
2. `transition_command "gamemode ClassicRun; host 0;"` (the title menu's own single-player string).
3. Gate on `PreGameController.instance`, the local NetworkUser and `RoR2Application.isInSinglePlayer` (false at the title, true once `host 0` has started a server that doesn't listen).
4. Body: `NetworkUser.CallCmdSetBodyPreference(BodyCatalog.FindBodyIndex(name))`, read back from `bodyIndexPreference`. This path doesn't check unlocks.
5. Rules: `PreGameRuleVoteController.FindForUser(user).SetVote(ruleDef.globalIndex, choice.localIndex)` for every rule. Rules named in the scenario get those choices; every other rule gets its default. The game applies votes on the next frame, so the rule book is read back then. Never `pregame_set_rule_choice`, which reverts itself. Difficulty choices are named like `Difficulty.Easy`.
6. Seed: `PreGameController.instance.runSeed = S` after `PreGameController.Start`. Never `override_run_seed`, which only Start reads.
7. Stage: validate the scene with `SceneCatalog.FindSceneDef`, then set the Cheat ConVars `stage1_pod` and `run_scene_override` through `Console.FindConVar(...).SetString` (which bypasses the cheat gate). An invalid scene name would add a null scene choice.
8. Loadout: `UserProfile.loadout`'s `BodyLoadoutManager.SetSkillVariant(bodyIndex, slot, variant)`, then `UserProfile.SetLoadout` (safe: lab file system), read back.
9. `pregame_start_run`. Gate on `Run.onRunStartGlobal` and assert `Run.instance.seed == S`. Then gate on the stage starting and the player body (`CharacterBody.onBodyStartGlobal`, no vehicle).
10. Apply the determinism level, then return the manifest:
    - build, Unity version and profile;
    - plugin GUIDs and versions, with a hash;
    - the seeds;
    - scene, rules, stopwatch and level.

### 9.9 Setup commands

- **Items and money**:
  - `items.give` and `items.remove` use `Inventory.GiveItemPermanent` and `RemoveItemPermanent`; counts are read with `GetItemCountEffective` and `GetItemCountPermanent` (`GiveItem`, `RemoveItem` and `GetItemCount` are obsolete in this build).
  - `equipment.give` uses `Inventory.SetEquipmentIndex(EquipmentIndex, in EquipmentLocation)` with `inventory.activeEquipmentLocation`.
  - `money.set` and `level.set` use `CharacterMaster.money`/`GiveMoney` and `TeamManager.instance.SetTeamLevel`.
- **Spawns**: `spawn` summons a master through `MasterSummon` (`masterPrefab`, `position` snapped to the ground, `rotation`, `teamIndexOverride`, which is required when there's no summoner, `ignoreTeamMemberLimit`, `useAmbientLevel`, and the setup callbacks); `Perform()` returns the CharacterMaster. Positions are absolute, at a distance and bearing from the player, or around a named point such as the last projectile, with a spread. Elite means the elite's equipment plus the BoostHp item (DebugToolkit's recipe). Braindead means destroying the BaseAI components and clearing the private `CharacterMaster.aiComponents`. Never DebugToolkit's `spawn_ai` (its fuzzy name match gave DevotedLemurianMaster for "Lemurian", and it needs a live sender body). `enemies.kill_all` kills every enemy.
- **Director**: `director.off` turns combat and interactable spawns off before the stage populates (`CombatDirector.cvDirectorCombatDisable`, the SceneDirector populate events), with a spawn gate and a sweeper for anything unexpected (L1).
- **Player state**:
  - `player.god` sets the private `CharacterMaster.godMode` and calls the private `UpdateBodyGodMode` (through AccessTools); it survives respawn and blocks self-damage, not skill use. `player.buddha` keeps the player non-lethal through a `HealthComponent.TakeDamage` prefix adding `NonLethal` (there is no vanilla buddha), so on-hurt items still fire.
  - `player.respawn` calls `CharacterMaster.Respawn(footPosition, rotation)` at a given or the current position and a fixed yaw. It destroys the old body. Not DebugToolkit's `respawn`, which picks a random yaw and logs his Steam name.
  - `player.teleport` uses `TeleportHelper.TeleportBody` (DebugToolkit has no coordinate teleport).
  - `skills.ready` waits for, or restocks, a skill.
- **Stage and time**: `stage.set <scene>` through `Run.AdvanceStage(SceneDef)`; `time.scale` through the `timescale` ConVar (`FindConVar().SetString`).
- **Console**: `console <line>` sends a line through `Console.SubmitCmd` as the local NetworkUser, through the filter in 9.4; its output comes back from `Console.onLogReceived`. DebugToolkit is optional: RunPilot detects it and uses it only for extras.
- **Config**: `config.set` writes a BepInEx config entry through `ConfigFile`/`ConfigEntryBase.SetSerializedValue`, then reads it back. If a value is only read at startup, `config.set` says so, and the bridge sets it in the file before launch instead.

### 9.10 Autopilot (in-process, seeded, writes only VirtualInput)

- **Targeting**: `BullseyeSearch` over enemy teams (`TeamMask.GetEnemyTeams`), with line of sight and distinct entities, refreshed every 0.2 s. It aims at the main hurtbox.
- **Navigation**:
  - an agent from the ground node-graph navigation system (`BaseAI.nodeGraphNavigationSystem.RequestAgent`), with `currentPosition` and `goalPosition` set every tick;
  - a local navigator turns the next waypoint into move axes, and its jump check into jump taps;
  - stuck detection invalidates the path.
- **Goals**, in a priority loop:
  1. survive (retreat when health is low);
  2. fight visible enemies in range;
  3. pick up nearby pickups by touch;
  4. open affordable chests and shrines by walking into range, checking `InteractionDriver.currentInteractable` and availability, then tapping interact;
  5. go to the teleporter and start it;
  6. stay in the charging zone and fight;
  7. when it's charged and available, interact to leave.
- **Skills**: hold primary on a target; the other skills and equipment fire when ready, in range and (for press-to-fire skills) as taps.
- **Choices**: `PickupPickerController.SubmitChoice` for command or void choices, by a seeded policy.
- **Controls**: `autopilot.start {goals, until: {stage|seconds|event}, seed, policy}` returns a job id; `autopilot.status` and `autopilot.stop` report and stop it. Everything it does lands as events (goal changes, purchases, pickups, teleporter states).
- **Later layer** (v0.2): optional AI handover to the survivor's `MonsterMaster` drivers where one exists.

### 9.11 State, events, logs

- **State** (`state.get {sections, detail}`) is an on-demand snapshot built on the main thread. Each section is wrapped in try/catch, and the result is capped: brief at 2 KB, full at 12 KB. Sections:
  - meta, scene, run, player (vitals, stats, skills with cooldowns, equipment, buffs, items)
  - teleporter, holdouts
  - enemies (count plus the nearest 8 with distance and bearing), allies
  - interactables (nearest 12 within 60 m, with cost and whether affordable), pickups (nearest 10)
  - objectives, chat, perf, logs summary
  - Ids are catalog names (buffs like `bdEntangle`; a bare `Entangle` resolves to nothing); English names come from Language.
- **Watch**:
  - `state.sample {targets, fields, interval, duration}` returns a time series, such as the HP and `bdEntangle` buff of a spawned group;
  - `state.watch` adds a sampler that writes to `trace.jsonl`.
- **Events**: an 8,192-entry ring plus `events.jsonl`. Sources:
  - run start, run end and game over; stage start and complete; scene changes
  - deaths (`GlobalEventManager.onCharacterDeathServer`)
  - big hits on the player, plus a damage summary every second
  - pickups, inventory diffs, purchases, interactions, equipment use
  - player buffs on and off
  - teleporter states, boss start and death
  - level ups, pauses, chat
  - `projectile.spawned {prefab, position, owner}` (a postfix on `ProjectileController.Start`) and `state.entered {machine, state, entity}` (a postfix on `EntityStateMachine.SetState`). Vanilla has neither event. Both fire only for prefabs and state types a scenario asked to watch, compared by catalog index or Type with no allocation when nothing is watched.
  - harness events: stall, log storm, error loop, slow snapshot, `harness.console_blocked`, `harness.focus_stolen`
- **Logs**:
  - Sources: one BepInEx `ILogListener` (with AsyncLoggers' sync and no-filter flags set by reflection when that mod is present) and `Application.logMessageReceivedThreaded`. Both only enqueue.
  - A record is the whole entry: its first line plus its `Stack trace:` block (BepInEx adds the block only for exceptions). A mod's method name often appears only in the stack (for example `On_TreebotFlower2RootPulse` under a bare `NullReferenceException`), so matchers search the full text.
  - A worker thread computes a signature (FNV-1a over level, source, normalized first line and top 3 frames) and attributes each record to the plugin whose assembly is the first non-game frame.
  - It detects loops (20 or more in 5 s), keeps counts and rates, and writes `logs.jsonl`.
  - Startup lines logged before the plugin's Awake (preloader patchers print theirs in `Finish`) are read back from `LogOutput.log` at hello.

### 9.12 Capture

- **Default path**: at end of frame, `ScreenCapture.CaptureScreenshotIntoRenderTexture`, then `Graphics.Blit` to a pooled render texture at the requested size (it also flips if calibration says so), then `AsyncGPUReadback`. A worker thread runs `ImageConversion.EncodeArrayToJPG`.
- **Calibration**: a startup self-test compares this path with `CaptureScreenshotAsTexture` for orientation and color, and falls back to the synchronous path if they differ or async readback isn't supported.
- **Sizes**: s 960x540, m 1280x720 (default, native in the lab window), l 1920x1080. `hud=off` hides the HUD for one frame the way the PhotoMode mod does (`HUD.cvHudEnable`, `shouldHudDisplay`).
- **Fallback**: frames are saved by the bridge. If the plugin doesn't answer within 1.5 s, the bridge uses ffmpeg `gfxcapture` by window handle.
- Frames with the HUD on show his Steam name, so they stay in the run folder; frames for reports, the ring and drafts are taken with `hud=off`.
- **Clips** with Wwise audio capture are v0.2.

## 10. MCP tools and CLI

MCP server `runpilot` (stdio, FastMCP from the installed mcp 1.26.0, `python -B -I bridge\rp_mcp.py`), registered only for the RunPilot repo folder.

Rules for every tool:
- Results stay under 2 KB of text. Each starts with a one-line state and the valid next tools.
- Long work returns a job or run id plus a long-poll status of at most 90 s, with progress.
- Images come back only when asked (JPEG image content plus a path).

Tools:

| Tool | Purpose |
|---|---|
| `status` | lab, game, run and lease state |
| `profile_create` | build a minimal or mirror lab profile |
| `profile_toggle` | turn a mod or patcher in or out |
| `launch` | launch a lab profile, with a required `reason` that is logged |
| `quit` | stop the game, verify saves, report |
| `run_start` | survivor, loadout, seed, stage, difficulty, artifacts, level |
| `setup` | items, spawns, god, director, money, stage, time, config, respawn, teleport |
| `act` | a list of direct-control steps: hold, tap, move, look, aim_at, move_to, interact, choose, wait |
| `autopilot` | start, status or stop |
| `observe` | state sections plus an optional screenshot |
| `events` | events since a cursor, with kinds |
| `logs` | log records, filters, the error table |
| `check` | run assertions now or against a run's traces |
| `scenario_run` | run a scenario file (all variants), then report |
| `report` | build the report and ring entry, and draft TESTING.md and issue comments |

CLI: `rp <same verbs>` with the same arguments, plus `rp lab init`, `rp profile list`, `rp doctor` (all pre-flight checks without launching; `--members` adds the member check, and it compares the in-package and outside views of the Hopoo key and warns about the stale shadow without touching it), `rp selftest` (section 14) and `rp registry restore <run>` (only on his yes).

Launches: a session launches the game only for a task he gave it that needs an in-game check; a launch that another session asks for needs his yes first.

## 11. Scenarios, checks, determinism

A scenario is a YAML file. The proof scenario:
```yaml
name: ancientscepter-flower
issue: IsaiahAnson/AncientScepterUnofficialPatch#3
regression: [IsaiahAnson/AncientScepterUnofficialPatch#1]
profile:
  name: ancientscepter
  kind: minimal
  source: Default
  packages: [amogus_lovers-StandaloneAncientScepter, IHarbHD-DebugToolkit]
  sideload:
    - from: <patch repo>/bin/Release/netstandard2.1/AncientScepterUnofficialPatch.dll
      to: patchers/Mentalize-AncientScepter_Unofficial_Patch
      md5: 4574d223c03d97f1751321bdc1763d5e
variants:
  patch-off: {toggle: {patchers/Mentalize-AncientScepter_Unofficial_Patch: off}}
  patch-on:  {toggle: {patchers/Mentalize-AncientScepter_Unofficial_Patch: on}}
run: {survivor: TreebotBody, loadout: {special: TreebotBodyFireFlower2}, seed: 4242,
      stage: golemplains, pod: false, difficulty: Easy, level: L1, god: master}
watch: {projectiles: [TreebotFlower2],
        states: [EntityStates.Treebot.TreebotFlower.TreebotFlower2Projectile]}
phases:
  start-path:      # issue #3: the flower's main state starts after its owner's body is gone
    - teleport: {pos: [-5.8, -142.3, 95.4], yaw: 0}
    - spawn: {as: groupA, master: LemurianMaster, count: 5, distance: 9, spread: 2,
              braindead: true, team: Monster}
    - look: {at: groupA.center}
    - tap: special
    - wait_for: {event: projectile.spawned, prefab: TreebotFlower2, timeout_s: 3}
    - assert_near: {of: last_projectile, targets: groupA, max_m: 12}   # else INCONCLUSIVE
    - wait: {ticks: 15}          # 0.3 s of game time: inside the flower's 1.0 s SpawnState
    - mark: respawnA
    - respawn: {}
    - sample: {targets: groupA, fields: [hp, buffs.bdEntangle], every_s: 0.25, for_s: 4}
    - capture: {name: start-path}
    - wait: {seconds: 6}         # the flower lives about 9 s
  outlived-path:   # issue #1 regression: the flower keeps rooting after its owner's body is gone
    - wait_for: {skill_ready: special, timeout_s: 15}
    - look: {at: groupA.center}
    - tap: special
    - wait_for: {event: state.entered, state: TreebotFlower2Projectile, timeout_s: 3}
    - wait: {seconds: 1.0}
    - mark: respawnB
    - respawn: {}
    - spawn: {as: groupB, master: LemurianMaster, count: 3, around: last_projectile, distance: 5,
              spread: 1, braindead: true, team: Monster}
    - sample: {targets: groupB, fields: [hp, buffs.bdEntangle], every_s: 0.25, for_s: 4}
    - capture: {name: outlived-path}
checks:
  all:
    - saves_unchanged: {}
    - single_player: {}
    - pc_untouched: {}
  patch-off:
    - log: {source: "AncientScepter Unofficial Patch", phase: startup, max: 0}   # the patch logs nothing
    - log: {level: error, contains: On_TreebotFlower2RootPulse, after: respawnA, min: 1}
    - series: {of: groupA.buffs.bdEntangle, after: respawnA, expect: never}
    - series: {of: groupA.hp, after: respawnA, expect: unchanged}
    - series: {of: groupB.buffs.bdEntangle, expect: never}
  patch-on:
    - log: {text: "Settings: FlowerWorksWithoutOwner=True, FlowerStartsWithoutOwner=True", phase: startup}
    - log: {text: "Ancient Scepter found (1.1.38)", phase: startup}
    - log: {text: "REX flower: a root flower keeps rooting and damaging after its owner's body is gone", phase: startup}
    - log: {text: "REX flower: a root flower that starts after its owner's body is gone still starts, at the normal radius", phase: startup}
    - log: {none_of: ["not applied", "already applied", "hasn't been checked with",
                      "couldn't check a flower's owner", "couldn't look up a flower's owner"]}
    - log: {text: "REX flower: a flower started with no owner body (the owner is gone) and started at the normal radius (logged once)", after: respawnA}
    - log: {text: "REX flower: a flower outlived its owner's body and carries on with no owner (logged once)", after: respawnA}
    - series: {of: groupA.buffs.bdEntangle, after: respawnA, expect: present_on_all}
    - series: {of: groupA.hp, after: respawnA, expect: dropped_on_all}
    - series: {of: groupB.buffs.bdEntangle, expect: present_on_all}
    - series: {of: groupB.hp, expect: dropped_on_all}
    - log: {level: error, contains_any: [On_TreebotFlower2RootPulse, On_TreebotFlower2Enter,
            TreebotFlower2Projectile], max: 0}
```

Why the checks look like this (from the game's own code and data):
- The flower (`TreebotFlower2`, spawned where the seed `TreebotFlowerSeed` hits) runs SpawnState for 1.0 s, then `TreebotFlower2Projectile` for 8 s with 16 root pulses, one every 0.5 s, radius 15 m. A pulse roots and damages a body only on first contact (`rootedBodies`), and the root comes off only when the flower ends. So "HP keeps falling" and "Entangle present" can't tell the variants apart; the discriminators are a group that first meets the flower after the respawn, and an HP baseline taken at the respawn marker (the seed's 2 m blast lands earlier). One first-contact hit is about 2x REX damage against a level-1 Lemurian's 80 HP: one drop, no kill.
- Respawning inside the 1.0 s SpawnState makes the start hook (#3) run with the owner gone, on demand. Respawning 1.0 s into the main state, then spawning a fresh group, exercises the outlived path (#1).
- Without the patch, Ancient Scepter's hooks throw before calling the original, on every pulse, with the hook's name only in the stack trace; nothing is rooted. Error counts vary, so the check is "at least 1". The start path's own error shows only `EntityStateMachine.SetState` frames, so it isn't required by name.
- The "(logged once)" lines print once per game process, so each variant gets its own launch and both phases run in it, with those lines checked after the first respawn.
- `god: master` blocks the skill's 25% health cost but not the cast, and survives the respawn. No Scepter item is needed: the hooks run on every flower.
- If the flower lands farther than 12 m from any target (a missed seed flies straight for up to 600 m), the phase is INCONCLUSIVE, not FAIL.

Check kinds:
- `log`: text, regex, `contains` / `contains_any` / `none_of` over the full entry (first line plus stack), level, source, plugin, `phase: startup` or `after: <marker>`, min/max counts.
- `state` and `series`: values against bounds, trends, presence (`present_on_all`, `never`, `dropped_on_all`, `unchanged`).
- `event`: kind, fields, within.
- `screen`: a captured frame, plus an optional template or pixel probe; otherwise LOOK, with the frame attached for a reviewer.
- `time`: elapsed.
- Built-ins: `saves_unchanged`, `single_player`, `pc_untouched` (no `harness.focus_stolen`, no cursor clip), `no_new_errors`, `plugin_loaded {guid, version}`.

Grading rules:
- A row is PASS, FAIL, SKIP, LOOK or INCONCLUSIVE. Every row carries its evidence: matching lines, values, frame paths, game time.
- Missing data is a FAIL with the reason, never a silent NO DATA (Wildborn #150 lesson).
- INCONCLUSIVE means the setup didn't reach the condition under test (for example the flower landed out of range). The variant is re-run once with the same seed, then reported as inconclusive.
- If two variants' manifests differ in something other than the toggle, the comparison is "not comparable", never a pass.
- Steps run on game time (FixedUpdate ticks), not wall-clock time.

Determinism levels, recorded in every report:
- **L0**: a master seed feeds the run seed, the RoR2 RNG, Unity's Random and the autopilot. Survivor, rules and first scene are fixed.
- **L1** (default for mod tests): L0, plus:
  - the director off before populate, with a spawn gate and sweeper;
  - pinned stopwatch and difficulty;
  - fixed level and inventory;
  - master god or buddha;
  - a fixed player position (`teleport`) and spawns only at given positions.
- **L2** (v0.2): lockstep time and roll control.

## 12. Reports, drafts, ring

- Each run folder gets `report.md` and `report.html`.
- The HTML is one self-contained page (inline CSS, frames as data URIs, every string escaped, no network, 12-hour times). It holds:
  - the verdict;
  - an A/B table with each check's expectation, evidence and result;
  - a timeline of key events;
  - deduplicated log excerpts;
  - HUD-off frames;
  - the manifest (seed, build, mod-list hash, determinism level, evidence level);
  - a save-safety section ("Your saves and settings didn't change", or the list) and the "didn't take your PC" row.
- **Redaction**: every path under his home folder becomes `%USERPROFILE%`; the Windows user name, the Steam id, his Steam display name and his game profile names (logs print "UserProfile <name>", and DebugToolkit's commands print the Steam name) are dropped. `.dmp` files never leave the run folder.
- **Ring**: `rp report --ring` copies the page to the Agentic OS `artifacts\`, with a sidecar `{title, icon: "report", kind: "report", created, note, svg}`. Routine runs are stamped `runpilot-<scenario>-YYYYMMDD-HHMM.html` (weekly retention); the proof report is a milestone page without a stamp.
- **Drafts**:
  - `drafts\TESTING-round.md` in the patch repos' round format: date, build, game version, profile, DLL md5, what the log showed, what was seen;
  - `drafts\issue-<n>.md` per issue.
  - They say plainly that this was a RunPilot bot round on an isolated profile, and which evidence level it reached. They are never posted, and labels stay his call.

## 13. Safety summary

| Risk | Can't happen | Blocked | Detected |
|---|---|---|---|
| A lab boot that isn't guarded | the guard ends any lab boot without a fresh, unused session, a full member check and its marker in the loaded RoR2; a lab profile can't run outside RunPilot | the bridge terminates a RoR2 without `guard.json` in 15 s, or without this run's arguments | the watcher keeps the lock until Steam has settled |
| His saves and cloud | the guard ends the process on any Steam storage write or delete, and on any profile load or save before arming or off the lab file system; cloud redirect | Facepunch storage calls end the process; Harmony asserts the lab file system | `remote\` files and `remotecache.vdf` entries checked while the game is alive and after |
| Quit-time writers (config.cfg, profile saves, mods' quit handlers) | every exit is `TerminateProcess` through LabExit; `wantsToQuit` is intercepted | `SaveArchiveConVars` skipped | `Config\config.cfg` hash |
| Display settings (registry) | UnityPlayer's registry writes are blocked in the guard | PlayerPrefs writes skipped; the window moves only with `SetWindowPos` | outside-package snapshot and LastWriteTime; restore only on his yes |
| Achievements, stats, leaderboards, rich presence, run history | the guard skips them | Facepunch `Trigger` skipped, `Reset` ends the process | `UserGameStats` and `RunReports\History` hashes |
| Network play | `host 0` only | lobby and invite skips; console deny and allow lists | the 1 s lobby watchdog ends the process |
| His TMM profiles | lab profiles live outside TMM; the source is read-only; names and paths are contained | toggles refuse the guard and plugin | marker hashes |
| Taking his PC | the window is demoted and moved in Awake; the cursor shim; muted | the bridge watcher demotes a stolen focus | `harness.focus_stolen` and cursor clips fail the report row |
| Another program driving the game | loopback, Host check, Origin and Sec-Fetch 403, constant-time token, lease for every mutation | the listener's PID is checked before the token is sent; the token is scrubbed from `session.json` | |
| Orphaned or hung game | LabExit from the watchdog thread after 10 minutes without the bridge, hung or not | bridge stop: quit, 10 s, terminate by handle; children ended | Steam's process log shows the game removed |
| Misleading results | evidence on every row; FAIL on missing data; INCONCLUSIVE | "not comparable" on manifest drift | bot rounds labeled as bot rounds, with the evidence level |

App-safety checklist: sections 1-2 apply (a local API with a token). The token is server-generated per run, kept only in bridge memory and the owner-only run folder, scrubbed from `session.json` once read, and never logged; the API binds loopback only; every mutation needs the lease. Nothing public, no payments, no user data beyond his own game files.

## 14. Testing strategy

- **Offline, every change**:
  - `RunPilot.Core.Tests`: request checks, token compare, job state machine, event ring and cursor gaps, log signatures over multi-line entries, session rules, console filter decisions, cursor shim decision table, button and tap logic, aim math.
  - Guard, offline: the PE import parser finds the three registry imports in a copy of UnityPlayer.dll; the Cecil patch of a temp copy of RoR2.dll and Facepunch.Steamworks.dll adds the marker and the expected calls at every listed method (checked by reading the IL back); the session check refuses stale, foreign, used and malformed sessions.
  - Bridge `unittest` with a fake `/v1` server: client errors, long-poll and lease; launch flow on a fake process table (own, foreign, TMM, raced, silent guard, died mid-run); scenario runner; checks; report escaping and redaction; baseline and Steam per-file checks on temp folders; profile build, toggle and containment on a fake TMM tree; registry diff.
- **Live, in order**, the first time and after game updates. `rp selftest` covers 1 to 6:
  1. Boot and exit with no side effects: `guard.json` in time, hello armed, exit through LabExit, every baseline matches, and the Hopoo key's LastWriteTime is unchanged as seen from outside the package (this also proves whether the guard runs before Unity creates the window; only then may launches add `-monitor`).
  2. Fail dead: a lab profile launched without `--runpilot`, with a stale session, with the member check forced to fail, and with a test patcher that throws on RoR2.dll. Each dies before any "Facepunch.Steamworks" log line, with nothing written.
  3. Save isolation: only "RunPilot Test" loads, its saves land in the run's cloud copy, and no guard kill fires.
  4. Exit paths: `/v1/quit` during a lab-only `debug.hang` exits in under 1 s; a shortened orphan timer during a hang exits; `Application.Quit` through the lab console leaves `exit.json` "quit-intercepted" and unchanged config hashes.
  5. His PC: with at least 200 s of idle time at launch (recorded with `GetLastInputInfo`), the foreground never belongs to the game's process tree and `GetClipCursor` stays the full virtual screen, from launch through the title, run start and exit.
  6. API and liveness: loopback-only bind, 401/403/409/400 paths, the listener PID check, heartbeat while unfocused and occluded, a short soak with long-polls.
  7. Capture calibration: async path against the reference, the occluded window, HUD off.
  8. Deterministic setup: seed, scene, rules and body read back; the same seed again in a second lobby.
  9. Input: replacement counts, one tap equals one press, a human-owned session leaves real input alone, look converges on a target.
  10. Autopilot: clears stage 1 and enters the teleporter on Easy.
  11. Failure paths: a killed game, a dead bridge (orphan exit), a crash folder collected.

## 15. Proof plan

- **Issue**: AncientScepterUnofficialPatch #3, "a REX flower that starts after its owner's body is gone" (0.2.0's new change: label `not-tested-yet`, PR #9 on `flower-start`, not merged), with #1, "a REX flower stops rooting and damaging once its owner's body is gone", as the regression check.
- **Why this one**: 0.2.0's start change is the only code in the patch that has never run in game, and its bug was seen only once (TinkersSatchel's delayed flower copies after a respawn), with no known way to repeat it. The review found one: respawn inside the flower's 1.0 s SpawnState. Single player is representative (pulses run on the host only); the outcome is deterministic in under two minutes; it has a built-in A/B; and it exercises launch, profiles, toggles, run setup with survivor, loadout, seed and stage, teleport, spawns, aiming, a skill, a respawn, typed events, sampling, log checks and capture.
- **Not picked**:
  - #2: the round-1 tracker for 0.1.0; its "Done when" is met except for the TESTING.md entry;
  - #1 alone: he already tested it in game (round 2, 2026-12-06, 0.1.0), so it would only confirm his result;
  - the Thunderstore Shaman patch: its only open issue, #6, needs two PCs;
  - CompatShield (deprecated): its open single-player checks need the 173-mod Default pack and aren't deterministic.
- **Profile** `ancientscepter` (minimal from Default), 17 packages (the closure's 18 minus RiskofThunder-BepInEx_GUI): bbepis-BepInExPack 5.4.2122, pseudopulse-SeekersPatcher 1.4.4, RiskofThunder-FixPluginTypesSerialization 1.1.0, RiskofThunder-RoR2BepInExPack 1.50.1, score-MiscFixes 1.6.2, RiskofThunder-HookGenPatcher 1.2.9, the R2API modules Ancient Scepter needs (Core 5.3.0, ContentManagement 1.1.0, DamageType 1.1.7, Items 1.0.8, Language 1.1.0, Orb 1.0.1, Prefab 1.1.1, RecalculateStats 1.7.0, Networking 1.0.4), amogus_lovers-StandaloneAncientScepter 1.1.38 (with its `manifest.json` beside the DLL, or the startup line says "version unknown") and IHarbHD-DebugToolkit 3.24.2. Plus the side-loaded patch 0.2.0 (md5 `4574d223c03d97f1751321bdc1763d5e`, 25,088 bytes, from `bin\Release\netstandard2.1`, the same file installed in Default), RunPilot and the guard. CompatShield (which carries its own flower fix), GameGuards, Faithful, Multitudes and the rest of Default stay out.
- **Run**: the scenario in section 11: one launch per variant, both phases per launch.
- **Evidence level**: Isolated (a minimal profile). Whether rounds must also run on a copy of Default is section 19.
- **Then**, to prove play:
  - an autopilot run on Titanic Plains (Commando, Easy) that loots, charges the teleporter and reaches stage 2;
  - a direct-control smoke run (move, look, each skill, jump, sprint, interact with a chest, pick up the item).
- **Output**:
  - the proof report on the ring (a milestone page, no stamp), plus the autopilot and smoke reports;
  - a TESTING.md "Round (RunPilot)" draft and comment drafts for #3 and #1 in the patch repo's voice, never posted;
  - the labels stay `not-tested-yet` until he has seen it work.
- If the repro shows #3's bug also happens with 0.1.0 (his round-2 log hints at it: 3 `SetState` exceptions right after a respawn, then 229 RootPulse exceptions), the draft says so: #3's "not seen" note would be out of date.

## 16. v0.1 scope and later

- **v0.1 (this build)**:
  - everything in sections 7-15;
  - mirror profiles build, but rounds run on minimal profiles until he answers section 19;
  - the autopilot covers vanilla survivors on regular stages;
  - capture is frames only.
- **v0.2**:
  - lockstep freeze and step (L2), with a drift guard against ChampRush's timeScale writes;
  - AI handover;
  - clips with audio;
  - a flight recorder (30 s ring of frames on alerts);
  - hot reload of the mod under test (ScriptEngine or UnityHotReload as optional soft dependencies);
  - checks files shared from each mod repo (`tests/runpilot/*.yaml`);
  - mirror rounds on a copy of Default, if he wants them.
- **Later**: a multiplayer harness with two game instances on one PC is not possible (one RoR2 per Steam account). Multiplayer stays with him and his friends.

## 17. What's left to the builder

- Exact member names not listed here come from `docs/research/*.json` (`key_members`) and `docs/research/review/api-members.json`; each is re-verified with ilspycmd against the RoR2.dll of the day before use, and the guard's member check enforces it at every boot.
- Builder's choice: internal class layout, timeouts other than those stated, and the YAML step names (keep the ones above where possible).
- Each live-verification item in section 14 gets a Gotchas line in the skill as soon as it's settled.

## 18. Calls I made (for him to check)

1. **Proof issue**: Ancient Scepter patch #3 (the start path, the only patch code never run in game), with #1 as a regression check. The review showed #1 is already tested in game by him and #2 is only the round-1 tracker.
2. **Lab location**: `%USERPROFILE%\RoR2TestLab` for all lab state (a new top-level folder in his user folder).
3. **Test game profile**: "RunPilot Test" is a read-only copy of his main profile's XML with a new GUID, so unlocks and loadouts match his. His file itself is only read.
4. **Repo**: name RunPilot, private on GitHub, no license until he decides to share it.
5. **Launches**: they don't ask him each time when the task he gave needs an in-game check; a launch another session asks for needs his yes. The launch gate is "Steam is running, no RoR2 is running, no game update pending". The launch tool requires a reason, which goes in the run log.
6. **Registry**: nothing is restored automatically. The guard blocks Unity's registry writes; anything that still changes is reported with a one-line restore command that runs only on his yes.
7. **No downloads**: the bridge uses the installed Python packages (mcp 1.26.0, PyYAML) and no venv.
8. **Bot evidence**: drafts call it "a RunPilot bot round" with its evidence level. The `tested-in-game` label stays his call.
9. **MCP registration**: only for the RunPilot repo folder.
10. **Fail dead**: a lab profile can't be played outside RunPilot. Launched from TMM, or if Steam drops RunPilot's arguments, it ends itself at boot.
11. **Hard exits only**: every lab game ends with a terminate, never the game's own Quit, so its quit-time saving never runs. Steam still sees a normal exit.
12. **Window**: it opens at 1280x720 on his main monitor, then moves behind his work onto the second monitor within the first seconds of plugin startup. Once the selftest proves the registry block covers window creation, it opens on the second monitor directly.
13. **Rounds on small profiles**: v0.1 rounds run on minimal lab profiles ("Isolated" evidence); copies of Default are best-effort until he answers section 19.

## 19. Open question for Mentalize

How should a RunPilot bot round count?
- (a) As evidence only: the drafts say "RunPilot bot round, isolated profile", and labels stay as they are until he has seen it work. This is the default until he answers.
- (b) As its own label, for example `bot-tested`.
- (c) Only when it runs on a copy of his full Default pack, which means about 1.9 GB per copy, 2-4 minute boots, and his other REX-flower fixes (CompatShield, GameGuards) in the mix, which can hide or change the errors being graded.

Nothing waits on the answer.
