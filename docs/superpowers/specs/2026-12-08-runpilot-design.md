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
  - A throw outside the per-patcher try (from any patcher's `TargetDLLs`, or while BepInEx writes and loads a patched assembly) ends the preloader: it writes `preloader_<time>.log` into the game folder, and the game boots the disk RoR2.dll with no patches and no chainloader. A target assembly that something resolves before patching is "loaded too early" and runs unpatched.
  - BepInEx finds a patcher's `TargetDLLs` only as a public static property typed `IEnumerable<string>`. It skips a patcher of any other shape with no warning.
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
- **Boot safety**: a fail-dead guard preloader. `RunPilot.Guard.dll` sits in every lab profile's patchers folder. It checks the session before any game code runs, writes its blocks into RoR2.dll and Facepunch.Steamworks.dll with Cecil as they load, blocks UnityPlayer's PlayerPrefs registry writes, and ends the process on any doubt. Rejected: guards only inside RunPilot.dll, which a dependency error, a patcher exception or an argument Steam drops would silently skip, leaving a plain game signed in to his real profile (review RT-01).
- **Exit**: every exit is `TerminateProcess` through one routine, LabExit. Rejected: `Application.Quit`, which runs `SaveArchiveConVars`, a blocking save of every signed-in profile and every mod's quit handler, and which needs the main thread, so it can't end a hung game (RT-02).
- **Display settings**: block UnityPlayer.dll's own PlayerPrefs registry writes from the guard, check the key from outside the package, restore only on his yes. Rejected: `reg export` and `reg import` from the bridge, which read the package's stale shadow and would push stale values into his real key on every run (RT-03).
- **Save isolation**: redirect the game's cloud storage to the run's lab folder (Zio `SubFileSystem`). The guard makes any write to Steam storage, and any profile load or save before RunPilot is armed, end the process. Rejected as the only defense: Wildborn's approach of skipping saves while signed in to his real profile, where one missed save path writes to his cloud.
- **Transport**: Mono's managed `HttpListener` on the literal prefix `http://127.0.0.1:{port}/`, behind an `ITransport` seam with a raw `TcpListener` fallback bound to `IPAddress.Loopback`. It already runs inside RoR2 (RiskOfChaos), binds loopback only for an IP-literal prefix, and rejects bad Host headers. Rejected: WebSockets (`AcceptWebSocketAsync` throws `NotImplementedException`), named pipes (unproven in Unity Mono), files (polling).
- **Input**: one virtual input layer feeding the game's own input path (a counting HarmonyX transpiler that swaps PlayerCharacterMasterController's Rewired calls the way `MethodReplacer` does), not Wildborn's prefix that skips the method. Human input keeps working, and sprint toggles and AutoSprint behave.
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
            python rp.py watch --run-dir <run> (owns the run: deadlines, children, collect, verify)
            python regwatch.py (Hopoo key snapshot before launch, check after the game exits, restore on his yes)
                                          v
Risk of Rain 2.exe
  Doorstop → BepInEx preloader (lab profile)
    RunPilot.Guard.dll (patcher, fail dead): session check · registry write block ·
        Cecil blocks in RoR2.dll and Facepunch.Steamworks.dll · member check · marker check on load and in Finish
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
plugin/RunPilot.SelfTest/   a preloader patcher that throws on RoR2.dll, for the selftest's fail-dead case only
bridge/runpilot/            Python package; bridge/rp.py (CLI), bridge/rp_mcp.py (MCP), bridge/regwatch.py
bridge/tests/               unittest, with a fake /v1 server
scenarios/                  YAML scenarios (smoke, autopilot-stage1, ancientscepter-flower)
docs/                       design, plan, research, review, PROTOCOL.md, gotchas.md
tools/                      build.ps1, run_tests.ps1, redact_check.py
```

The guard links Core's session and JSON source files instead of referencing RunPilot.Core.dll, so it loads with nothing but BepInEx core.

## 7. The lab

Root `%USERPROFILE%\RoR2TestLab`, outside AppData, so the game sees exactly what RunPilot writes. The bridge accepts `RUNPILOT_LAB` for tests; the guard and the plugin never read environment variables (Steam starts the game with its own environment) and find the lab from their own file path and the profile marker.
```
profiles\<name>\                         lab profiles; BepInEx root for the game
profiles\<name>\runpilot.profile.json     marker: kind (minimal|mirror), source, packages, sideloads with hashes,
                                          toggles, guard and plugin hashes, contaminated flag, outside writers
                                          (from a DLL scan)
cloud-template\                           UserProfiles\<testguid>.xml + config.cfg, template.json (the GUID)
runs\<id>\                                owner-only ACL: session.json (token scrubbed once read), guard.json,
                                          hello.json, run.json (resolved paths, expect, PID and its creation time,
                                          port, token, doorstop_config.ini hash), exit.json, cloud\, persist\,
                                          Player.log, LogOutput.log copy, events.jsonl, logs.jsonl, trace.jsonl,
                                          frames\, baseline\, registry.json, registry-check.json,
                                          registry-restore.json, watch.jsonl, stop.json, held.json (while held),
                                          keep (from rp report, or from collect when verify found a change)
results\<set>\                            results.json, report.md, report.html and drafts\ for one scenario run
golden\registry.json                      the first clean snapshot of the Hopoo key, a reference only; later
                                          runs never replace it, and restores never use it
lock                                      one launch at a time (exclusive create: PID and time; held by rp watch
                                          for the whole run; stale once that PID is gone)
```

Lab profiles:
- **minimal**: named packages plus their dependency closure, copied byte for byte from a source TMM profile's folders (default source Default, read-only), plus the Doorstop files, `BepInEx\core`, `RunPilot.Guard.dll` in `BepInEx\patchers\RunPilot\`, `RunPilot.dll` in `BepInEx\plugins\RunPilot\` and any side-loaded DLLs. `RiskofThunder-BepInEx_GUI` is left out of the closure, so no GUI process can start. `MMHOOK_RoR2.dll` is never copied: HookGenPatcher rebuilds it on the first launch (slow; the boot timeout allows it), because RoR2.dll changed with the 2026-12-08 update. Minimal profiles are clean for L1 determinism. Outside writers are toggled off as in a mirror, and a minimal profile that names one of those as a package is refused.
- **mirror**: a full copy of a TMM profile, best-effort in v0.1 (section 19). Contaminated for L1+ if it carries StartInBazaar, StartBonusMod, LobbyVotesSave, ProperSave, AutoBuyShop or AutoSprint. Mods that write outside the profile are listed in the marker's `outsideWriters`: every closure package whose DLLs reference `Application.get_persistentDataPath` (found by scanning each package's DLLs, so ProperSave, LobbyVotesSave and any other LocalLow writer show up), plus the known game-root writers such as RiskOfWaitingRedux. BepInEx runs plugin Awakes in GUID order, then by dependencies, so a writer that loads before `com.Mentalize.RunPilot` would start before the redirect exists: a mirror toggles each of those off. Game-root writers are toggled off too; the remaining `persistentDataPath` writers are redirected (section 9.4). Network mods (thunderstoreinterface and the like) are toggled off.
- **Lab-only config**: `BepInEx.GUI.cfg` with the GUI disabled, `[Logging.Console] Enabled = false`, and BepInEx logging as in Default (`UnityLogListening`, `WriteUnityLog`, `LogLevels All`, `AppendLog false`). Pre-flight checks all of it.
- **Toggles**: `rp profile toggle <name> <relpath> on|off` renames every `*.dll` under the path to `*.dll.old` and back, the convention his patch rounds already use. BepInEx scans the patchers and plugins folders recursively for `*.dll`, so renaming a folder disables nothing. Toggle refuses the guard and RunPilot.dll and records the state in the marker.
- **Names and paths**: profile and scenario names match `^[a-z0-9][a-z0-9-]{0,31}$`. Every relpath is resolved (realpath) and must stay inside the profile, also for retention and deletes. Reparse points and files with more than one hard link are refused. Side-loads come only from his repos' build outputs, with the hash recorded in the marker.

Cloud template (the same shape as his Steam cloud folder, because `SaveSystem.LoadUserProfiles` reads only `/UserProfiles` from cloud storage: every `*.xml` as a profile and every `*.cfg` through `Console.LoadUserConfigFile`, then signs in):
- `UserProfiles\<testguid>.xml` is his main profile XML (the one his game `Config\config.cfg` names in `user_profile_main`), copied read-only, renamed "RunPilot Test" with a new GUID, so unlocks and loadouts are realistic. The file name without `.xml` must equal the GUID.
- `UserProfiles\config.cfg` is his cloud `UserProfiles\config.cfg` without `user_profile_main`, followed by `user_profile_main <testguid>`, `intro_skip 1`, `splash_skip 1`, `volume_master 0`, `audio_focused_only 1`, `fps_max 60`, `window_mode Window`, `resolution 1280x720x60`. The plugin pins the same values in code (section 9.4), because the cloud file is read late and his game `Config\config.cfg` runs first.
- Each run gets a fresh copy in `runs\<id>\cloud\` (with `UserProfiles` created, because `SubFileSystem` throws on a missing folder), so every run starts from the same profile and the copy afterwards shows exactly what the game tried to save.

Retention runs at the end of every new run: keep the last 20 runs (configurable) and every run with a `keep` file (`rp report` writes one into each run it uses, and collect into each run whose verify found a change); delete the frames of runs older than 7 days, except in runs with a `keep` file; profiles are deleted only on request.

## 8. Bridge (Python)

Modules:
- `config` and `paths`: game folder, Steam, steamid3, TMM DataFolder, lab, game exe, appmanifest.
- `procs`: Toolhelp32 process list, WMI create from structured arguments (never string-built PowerShell), process handles (`OpenProcess` with `PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION`), wait for exit, terminate by handle.
- `lab` and `profiles`: build, mirror, toggle, verify, list.
- `baseline`: backup, hash, verify; Steam per-file checks.
- `regwatch.py`: a standalone script the bridge starts through WMI in every mode (`python -B -I`, outside the package, using `winreg`). `snapshot` writes `registry.json` before launch. `watch <pid>` waits for that PID to exit by any path, snapshots again and writes `registry-check.json`: the diff against the pre-launch `registry.json`, including whether the key's LastWriteTime changed (its own first snapshot is only extra evidence). It also records whether the value `DeviceId` under `HKCU\Software\Unity Technologies` appeared or changed, the one UnityPlayer registry write the guard doesn't block. `restore` sets exactly the changed values back and deletes added ones, only when he has said yes; `rp registry restore` starts it through WMI and waits on its handle, so it writes his real key, never the package's shadow.
- `launcher`: the launch, attach and stop flows. `attach` re-opens a live run for `rp call`, `rp stop`, `rp status` and the MCP server: it reads `run.json` (or picks the newest live run), re-opens the game by handle after matching its image path, creation time and command-line run id, and checks that the API listener belongs to that PID. `rp call`, `rp stop` and the MCP server then take the lease for their own lifetime; `rp status` only reads and takes no lease.
- `watch`: `rp watch --run-dir <run>`, the process, focus and Steam watcher. The launcher starts it through WMI right after the game and hands it the lab lock. It runs until the game and its children exit, then collects, verifies and releases the lock; while a run is held for his decision, it keeps that run's lease renewed.
- `client`: HTTP with the token, long-poll, typed errors, the lease keeper.
- `scenario`, `checks`, `report`, `drafts`, `ring`, `redact`, `cli`, `mcp_server`.

Launch flow (`rp launch <profile>`), every step fail-closed with a typed error:
1. Pre-flight:
   - Steam is running.
   - `appmanifest_632360.acf` has StateFlags 4 and `buildid` equal to `TargetBuildID` (no update pending).
   - No `Risk of Rain 2.exe`, `bepinex_gui.exe` or RoR2 crash handler is running (a stale owned game is the one exception, below), and no run is held for his decision (a run folder holding `held.json`, stop step 1).
   - The stale-game rule: a leftover owned game from an earlier run is ended through its handle only when all three hold: its image path, creation time and command-line run id match that run's `run.json`; the lab lock's holder process is gone (PID and creation time); and its `/v1/health` gives no answer within 2 s. Otherwise pre-flight refuses with "run <id> is live": an orphaned but healthy game ends itself through the orphan exit, or with `rp stop <id>`. Anything else running refuses the launch. `rp doctor` reports such a game and never ends anything.
   - The lab lock is free.
   - The profile has the marker and lives under `<lab>\profiles\`; the guard and RunPilot hashes match the marker; the GUI and console logging are off; a minimal profile has no `bepinex_gui.exe`.
   - The game root's `winhttp.dll` and `.doorstop_version` hash-match the profile's; the hash of `doorstop_config.ini` is recorded in `run.json`.
   - Steam LaunchOptions for 632360 are empty.
   - On a game build not seen before, `rp doctor --members` runs the member check (a net6 Cecil reader using BepInEx core's `Mono.Cecil.dll`) of every RoR2, Facepunch and Zio member the guard and plugin use, against `Managed\RoR2.dll`; any miss refuses the launch.
   - Optional: defer while `SHQueryUserNotificationState` says he is in a full-screen game, a presentation or busy.
2. Run folder and lock: `runs\<id>\` with the owner-only ACL, a fresh cloud copy and `persist\`; then the lab lock is taken for that run id.
3. Baseline (read-only), copied and SHA-256'd into `runs\<id>\baseline\`:
   - the full Steam `userdata\<steamid3>\632360\` folder (`remote\` and `remotecache.vdf`), his required pre-launch backup;
   - the game's `Config\`, `RunReports\History`, and the top levels of the game root and `Risk of Rain 2_Data`;
   - all of LocalLow `Hopoo Games, LLC\Risk of Rain 2`;
   - `UserGameStats_*_632360.bin` (mtime and hash);
   - the Hopoo key, through `regwatch.py snapshot` started via WMI: every value's name, type and bytes, plus the key's LastWriteTime. The first clean snapshot is also kept as `golden\registry.json`.
   - Right after that snapshot: if its `egsToggle_h*` value is 1, the launch is refused with "crossplay (EOS) is on". With crossplay on, the game uses the EOS lobby manager and signs in to Epic Online Services.
4. Session: record `returnFocusHwnd`, the window in front just before launch. Then write `session.json` with run id, created time, nonce, a 43-character base64url token, the expected BepInEx root, cloud and persist paths, the test profile GUID, `returnFocusHwnd`, port hint and limits. `run.json` records every resolved path: the lab, the game folder, the Steam folder, the Steam id3 and the artifacts folder. The token never goes on the command line.
5. Right before the start, check again that no RoR2 is running (closes the race with WildbornBot or his own launch).
6. Start through WMI: `steam.exe -applaunch 632360 --doorstop-enabled true --doorstop-target-assembly <profile>\BepInEx\core\BepInEx.Preloader.dll --runpilot <run>\session.json -logFile <run>\Player.log -screen-fullscreen 0 -screen-width 1280 -screen-height 720 -silent-crashes`. Never `--enableCrossplay` or `--disableCrossplay` (they write the registry). `-monitor <n>` is added only once the selftest has shown that the registry block covers window creation (section 14). Then, at once, start `rp watch --run-dir <run>` through WMI and hand it the lock. It reads every path from `run.json` and resolves nothing from the environment (WMI children don't inherit it), and it survives Claude closing. From here `rp launch` only waits for the watcher's `attached` record and for hello, so a tool call that times out still leaves the game watched.
7. Watch (`rp watch`), every 250 ms from the create until the game and its children exit:
   - Each new `Risk of Rain 2.exe` is opened by handle at once and classified by its `Win32_Process.CommandLine`:
     - it carries this run's `--runpilot`: it's ours (the first one is the game PID); the handle is kept for the whole run and every kill goes through it;
     - its Doorstop target is under TMM's profiles folder: his own launch; the run aborts and his game is never touched;
     - anything else (no RunPilot arguments, for example Steam dropped them, so it boots vanilla on his real profile): terminate it through the handle.
   - Exactly one RoR2 process may exist, and it must carry this run id; otherwise stop ours and fail with "another launcher raced".
   - The guard deadline: the lab profile's `BepInEx\LogOutput.log` must be rewritten (BepInEx started) within 15 s of the process start. Then `runs\<id>\guard.json` must name this PID and show `finished: true`. While that log shows `Starting HookGenerator` without `Done.`, the wait extends up to 600 s. Once `Done.` shows, the guard gets the base deadline again, counted from the moment the watcher saw it: the guard still has to patch and finish after HookGenerator. The 15 s base is one launcher constant that LIVE A tunes from measured boots. Otherwise terminate and fail with "the guard didn't run", saying whether BepInEx started from the lab profile or didn't start at all.
   - Track the children: `UnityCrashHandler64.exe --attach <pid>` and `bepinex_gui.exe`, each opened by handle when first seen. Once the game's handle signals, the watcher waits up to 10 s for them, then ends each one still running, as in stop step 3, also when no `rp stop` runs.
   - Focus: if the foreground window belongs to the game or its children and he didn't put it there, whoever owns input (Human is the plugin's default owner, so the owner can't switch this off), demote it (`ShowWindowAsync` minimize, then show without activating at once; the window may be "Not Responding" while plugins load, and a background process usually can't hand the foreground to another window, so this is its one lever; the plugin's own demote never minimizes, section 9.4) and write `harness.focus_stolen` to `watch.jsonl`. A switch within 1 s of his own input (`GetLastInputInfo`) is his: it is logged `focus_user` and left alone. He plays the lab game when he put its window in front that way and the owner is Human (the watcher reads `owner` from `/v1/health` at most once a second, after the listener-PID check; until hello it counts as not Human). A cursor clip is written as `harness.cursor_clipped`. A clip that matches the game's window (the same rule as the plugin's, section 9.4) is freed with `ClipCursor(NULL)` and written as `harness.cursor_released {rect, afterExit}`, unless he plays the lab game. Once the game has ended the watcher checks once more and frees a clip it left behind, whoever owned input; this covers a game that was killed, hung, or ran without RunPilot.dll. These are the watcher's records, not plugin events. Either one fails the report's "didn't take your PC" row.
8. Wait for `hello.json` (240 s, or 600 s on a first boot that rebuilds MMHOOK): the PID matches, `armed` is true, `protocol` is 1, and every guard block, pin and layer is applied. If readiness reports `why: "steam init failed"`, the wait fails at once with that reason. Before the first request carries the token, check that the owner of the `127.0.0.1:<port>` listener (GetExtendedTcpTable) is the game PID. Otherwise stop and fail.
9. Keep the system awake while the run is live (`SetThreadExecutionState`, from `rp watch`).

After a failed launch the game is terminated through its handle, and the launcher waits on that handle, collects the run folder and runs verify; the launch error carries `baseline.describe` of any change. The lock stays held and the watcher keeps running until StateFlags is 4 again and no RoR2 has started for 5 minutes, so a start that Steam delays (for example behind an update) can't run unwatched. The watcher runs verify again before it releases the lock. The same hold follows any exit after hello that isn't a clean one (`quit-requested`, `orphan`, `quit-intercepted`, or a game `rp stop` is ending): a safety exit, a crash or an outside kill. The hold lets the PC sleep, and it is capped at 30 minutes: if Steam hasn't gone quiet by then, verify runs anyway, `stop.json` gets `settleTimedOut`, the run is kept, and the report says that check proves less.

Stop flow (`rp stop`, which attaches to the run first):
1. Steam check while the game is still alive: compare `remotecache.vdf`'s per-file sha entries and the `remote\` files with the baseline taken after the game process appeared (after Steam's pre-launch sync); never hash or restore the vdf as a whole. On any change the game is left alive and paused (input released, then time scale 0; if either can't be applied, the report says the game is not paused) and the run is held for his decision, because Steam uploads only after the game exits. `rp stop` writes `held.json` (with the lease id) into the run folder and exits without releasing the lease. While a run is held, the watcher keeps that lease renewed so the orphan exit doesn't end the paused game, no new launch starts, and only `rp stop <run> --yes` on his word ends it: it attaches without taking the lease and quits with the lease id from `held.json`. `--yes` answers a hold and nothing else: on a run that isn't held the Steam check still runs first, and a change holds the run (unpaused and with no lease id, since `--yes` takes no lease) until `--yes` is given again. Before it asks the game to quit, `rp stop` writes `stopping.json`, so the watcher can tell a game `rp stop` is ending from a crash. For a run that already ended by itself, `rp stop` and `rp status` print its save check from `stop.json`, and the result of the check made after Steam settled (`diffAfterSettle`); `rp launch` first says so when that later check found a change. Collecting a run removes its `held.json` once the game is gone (its record moves to `stop.json` as `heldWhenEnded`, without the lease id), so a hold whose watcher died doesn't block later launches; `rp stop` warns when it holds a run that no watcher is keeping.
2. `POST /v1/quit` (202). The plugin's watchdog runs LabExit within 250 ms: flush the logs, write `exit.json`, `TerminateProcess`. Nothing the game would run at quit runs.
3. Wait up to 10 s on the owned handle, then terminate through it. Once the game's handle signals, wait up to 10 s for the tracked children (the crash handler attached to our PID, `bepinex_gui.exe`), then terminate each one through the handle opened when it was first seen, after re-checking its image path and its `--attach <pid>` or parent PID.
4. Copy the lab `LogOutput.log`, read `exit.json`. Crash folders newer than the launch stay in the run folder and are listed in the collect; `.dmp` files are never attached to anything.
5. Verify:
   - every other baseline path is re-hashed;
   - a new `preloader_*.log` in the game root is a guard failure: BepInEx's preloader crashed and the game booted the disk RoR2.dll with no blocks;
   - `registry-check.json` from `regwatch.py watch` (outside the package): any change is reported with a one-line restore command, `rp registry restore <run> --yes`, which runs only on his yes, starts `regwatch.py restore` through WMI and restores exactly the values the run changed, from that run's own pre-launch `registry.json` (never `golden\registry.json`: his own play rewrites the screen values, so an old golden would undo his later changes);
   - Steam's `gameprocess_log.txt` shows "Remove 632360 from running list".
   - Nothing changed: the report ends with "Your saves and settings didn't change". Anything changed: the run fails with the list of changes, and RunPilot asks before restoring anything.
6. Release the lock.

The same collect and verify run on every failure path, not only in `rp stop`: a failed launch, a game that dies mid-run, and a watcher that finds the game gone.

## 9. In-game parts (C#)

`RunPilot.Guard.dll` and `RunPilot.dll`, netstandard2.1, reference the game's Managed folder and BepInEx core (no publicized assemblies; private members through `AccessTools` with cached delegates, each resolved in a startup self-test). Plugin GUID `com.Mentalize.RunPilot`.

### 9.1 Guard (`RunPilot.Guard.dll`, preloader patcher, fail dead)

It lives only in lab profiles, in `BepInEx\patchers\RunPilot\`, and works without RunPilot.dll. A lab profile can't be played outside RunPilot: launched by TMM or without RunPilot's arguments, it ends itself at boot.

- `Initialize()` (runs before any RoR2 code, and before the window exists if Unity starts Mono first; section 14 proves it):
  1. Find the lab from its own path: `<lab>\profiles\<name>\BepInEx\patchers\RunPilot\RunPilot.Guard.dll`, with `<lab>\profiles\<name>\runpilot.profile.json` present.
  2. The real command line (`Environment.GetCommandLineArgs`) carries `--runpilot <lab>\runs\<id>\session.json`.
  3. `session.json` has protocol 1, was created less than 5 minutes ago, names this BepInEx root, and is unused: `runs\<id>\guard.json` is created with `FileMode.CreateNew`, holding the PID, process start time and guard version.
  4. Put the nonce and run folder in AppDomain data (`RunPilot.Nonce`, `RunPilot.RunDir`).
  5. Block UnityPlayer's PlayerPrefs registry writes: point UnityPlayer.dll's own import slots for `ADVAPI32!RegSetValueExA`, `ADVAPI32!RegDeleteValueA` and `SHLWAPI!SHDeleteKeyW` at a stub that returns success without writing. Each slot is found by name in the import table of UnityPlayer.dll parsed from disk, at the loaded module's path, never by address. Before patching, `base + SlotRva` must hold `GetProcAddress(<dll>, <name>)`. All three are normal imports (UnityPlayer has no delay-load imports). Each blocked write is counted for hello. A missing slot, a delay-load slot, or a slot that doesn't point at the expected export, ends the process. `RegCreateKeyW` and `RegCreateKeyExW` stay live because their callers use the returned key. `RegSetValueExW` stays live because its one caller writes Unity's `DeviceId` under `HKCU\Software\Unity Technologies`, which the registry watcher reports (section 8).
  6. Subscribe `AppDomain.CurrentDomain.AssemblyLoad`: any assembly named `RoR2` or `Facepunch.Steamworks` that loads without the marker type `RunPilot.Injected.RunPilotGuardMarker` ends the process with "<name> loaded without the guard's patches". This catches a target that BepInEx loaded unpatched (a patcher threw, or the target was "loaded too early").
- `TargetDLLs`: a public static property typed `IEnumerable<string>` that returns `RoR2.dll` and `Facepunch.Steamworks.dll` (section 4: any other shape is skipped silently). A guard test checks the property's type in the built DLL with Cecil.
- `Patch(RoR2.dll)`, with Cecil:
  - Add the marker type `RunPilot.Injected.RunPilotGuardMarker` with a `Ping()` that calls back into the guard.
  - Skip outright (`ret` first, `false` for bool methods): `Console.SaveArchiveConVars`, `AchievementSystemSteam.AddAchievement`, `RunReport.Save`, `MorgueManager.OnClientGameOverGlobal`, `WeeklyRun.ClientSubmitLeaderboardScore`, `SteamworksRichPresenceManager.SetKeyValue`, `SteamworksInviteManager.SetKeyValue`.
  - End the process at entry: `SteamworksRemoteStorageFileSystem.OpenFileImpl` when the access includes Write (FileMode.Open with Write also reaches the file), and `DeleteFileImpl` always. Every other mutator there throws `NotImplementedException` or does nothing.
  - End the process at the entry of `SaveSystem.LoadUserProfiles` and `SaveSystem.Save(UserProfile, bool)` unless AppDomain `RunPilot.Armed` equals the nonce and the target file system (`RoR2Application.cloudStorage`, or the profile's `fileSystem` in Save) is the same object arming stored as AppDomain `RunPilot.LabFs` (`ReferenceEquals`); a null or any other file system ends the process. `Save` is the one path for every profile write (RequestSave, StaticUpdate, Shutdown and OnLogout all go through it).
  - Resolve every RoR2, Facepunch and Zio member the guard or RunPilot.dll uses; any miss ends the process.
  - Injected code calls public static methods of RunPilot.Guard, which the preloader's resolver binds to the loaded guard. The guard never throws out of `Patch`: BepInEx would swallow it and load RoR2.dll unpatched.
- `Patch(Facepunch.Steamworks.dll)`, with Cecil. It adds the same marker type. Each row names its parameter types, and a row that doesn't resolve ends the process.
  - Public API, end the process at entry: `RemoteStorage.CreateFile`, `WriteString` and `WriteBytes`; `RemoteFile.OpenWrite()`, `Write*`, `Delete`, `Forget` and `Share`; `Achievement.Reset()`, `Achievements.Reset(string)` and `Stats.ResetAll(bool)`; both `Leaderboard.AddScore` overloads and `Leaderboard.AttachRemoteFile`.
  - Public API, skip (returns false): `Achievement.Trigger`, `Stats.StoreStats()`, both `Stats.Set` overloads and `Stats.Add`.
  - Choke points in the internal `SteamNative` wrappers, so a mod can't go around the public API. `SteamNative.SteamRemoteStorage`: `FileWrite`, `FileWriteAsync`, `FileWriteStreamOpen`, `FileWriteStreamWriteChunk`, `FileWriteStreamClose`, `FileDelete`, `FileForget`, `FileShare`, `SetSyncPlatforms`, `SetCloudEnabledForApp` and every publish or UGC writer end the process. `SteamNative.SteamUserStats`: `ResetAllStats`, `ClearAchievement`, `UploadLeaderboardScore` and `AttachLeaderboardUGC` end the process; `SetAchievement`, `StoreStats`, every `SetStat` overload, `UpdateAvgRateStat` and `IndicateAchievementProgress` are skipped (return false). The Workshop (`SteamNative.SteamUGC`), screenshot (`SteamNative.SteamScreenshots`) and game-server stats (`SteamNative.SteamGameServerStats`) writers end the process too; RoR2 calls none of them.
  - A skip that returns false goes only on methods that return bool.
- `Finish()` (after the patched assemblies are loaded): every loaded assembly named `RoR2` or `Facepunch.Steamworks` must carry the marker (if another patcher threw on RoR2.dll, BepInEx dropped every RoR2 patch, the chainloader entry included), and `Ping()` through the marker must reach the guard; otherwise end the process. Then Finish rewrites `guard.json` with `finished: true` (atomic replace). The bridge's guard deadline waits for that field (section 8).
- Ending the process is LabExit (9.2). The guard has its own copy so it doesn't depend on the plugin: it writes one line to the log source that Initialize created with `Logger.CreateLogSource("RunPilot.Guard")` (a bare `new ManualLogSource` reaches no listener), flushes BepInEx's `DiskLogListener` writers, then calls `TerminateProcess`.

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
8. Start the server and write `hello.json`: protocol, PID, port, versions, readiness (`ready` and `why`), `lobbyManager` (`steam`, or `eos` when crossplay is on; null until the game creates its lobby manager, after Awake), guard results (blocks with their kind, one of `skip`, `skip-false`, `end-always`, `end-if-write`, `end-unless-armed-load` and `end-unless-armed-save`; registry slots; members checked; blocked writes so far), pins, layers, `window {cursorWritersPatched, wasForeground, demoted, monitor}` and `armed`.

Awake's own body touches RoR2 members only through reflection inside try/catch, so a member that drifted in a game update means "never armed" (and the guard ends the boot), never an exception that skips the rest.

### 9.4 Layers applied at arming

- **Cloud redirect**: a postfix on the `SteamworksClientManager` constructor sets `RoR2Application.cloudStorage` (a static field of type `Zio.FileSystems.FileSystem`) to `new SubFileSystem(pfs, pfs.ConvertPathFromInternal(<run cloud>))`, catching everything (failure: LabExit). The postfix runs on all 6 of the constructor's returns, so the lab file system is in place even when Steam init failed; readiness then reports `why: "steam init failed"`, and the bridge's hello wait fails at once with that reason. Not an `onLoaded` handler: a throwing handler there sets `steamworksFailed`, shows a Quit-only dialog and skips `LoadUserProfiles`. A `LoadUserProfiles` prefix asserts the lab file system too (the guard checks it as well).
- **Pins**: prefixes on `SetString` of `user_profile_main` (the test GUID; the private `LocalUserManager+UserProfileMainConVar`, which signs in whatever it last received with no fallback), `volume_master` (0), `audio_focused_only` (1; the private nested `AudioManager+AudioFocusedOnlyConVar`, resolved by name), `window_mode` (Window), `resolution` (1280x720x60) and `fps_max` (60) replace any value. The cloud config's `splash_skip` and `intro_skip` are read too late, so arming skips both in code: it sets the public static property `IntroCutsceneController.shouldSkip` to true, and a prefix on the private `SplashScreenController.Start` calls `__instance.Finish()` and skips the original.
- **Second layer behind the guard**: Harmony skips of the three managed `PlayerPrefs` setters, `SetInt`, `SetFloat` and `SetString` (`PlayerPrefsIntConVar` saves while the game runs). Each skip emits `harness.guard_blocked {what, key, firstPlugin}`, with `what` `PlayerPrefs.SetInt`, `PlayerPrefs.SetFloat` or `PlayerPrefs.SetString`, so a blocked settings write shows in the report. Getters are never skipped: `PlayerPrefsIntConVar` reads through `GetInt`. `Save`, `DeleteKey` and `DeleteAll` are externs with no IL body, so they get no managed skip; the guard's registry slots (9.1) cover their writes. The game's bad-file report writer `SaveSystem.OutputBadFileResults` is skipped too: the skip emits `harness.guard_blocked {what: "OutputBadFileResults", files}` with the bad files' names, and the run fails `saves_unchanged` with that reason.
- **Outside writers**: a prefix on `Application.get_persistentDataPath` returns `runs\<id>\persist` and skips the original. Never a postfix: HarmonyX patches this icall through a NativeDetour, whose call-original trampoline isn't thread-safe. After patching, arming checks that `Application.persistentDataPath` returns that folder. If the layer isn't applied while the marker's `outsideWriters` lists a package that is still on, the layer is `failed`, never `ok`. It is also `failed` when the GUID of a still-on entry is already in `Chainloader.PluginInfos` at arming: that plugin loaded before RunPilot and may have cached the real path. Writers that load before RunPilot are toggled off in every lab profile (section 7). The widened LocalLow baseline catches any miss.
- **Lobbies and invites**: skip each of these, with its parameter types named in the row:
  - `SteamworksLobbyManager`: `JoinLobby(PlatformID)`, `JoinLobby(ConCommandArgs)`, `CreateLobby()`, `OnLobbyJoinRequested(ulong)` and `set_pendingSteamworksLobbyId(PlatformID)`;
  - `EOSLobbyManager`: `CreateLobby()`, `JoinLobby(PlatformID)`, `JoinLobby(LobbyDetails)`, `JoinLobby(ConCommandArgs)`, `OnJoinLobbyAccepted`, `OnLobbyInviteAccepted` and `OnSteamLobbyJoinRequested(ulong)`;
  - the internal static `SteamworksInviteManager` (resolved by name): `OnInvitedToGame` and `OnGameServerChangeRequested`.
  - Each skip emits `harness.guard_blocked {what, firstPlugin}`.
- **Console** (every source: one prefix on `Console.RunCmd(ConsoleInternalCommandArgs)`, where `RoR2.ConsoleInternalCommandArgs` is a top-level struct, covers `SubmitCmd`, DebugToolkit's `InvokeCMD`, each sub-command of a DebugToolkit macro, the clipboard lobby join and Steam invites):
  - vanilla ConCommands and ConVars (declared in RoR2.dll) are classified explicitly in two lists, `ConsoleRules.VanillaAllow` and `ConsoleRules.VanillaDeny`; a vanilla name in neither list is blocked as "unclassified". The build lists every `[ConCommand]` and ConVar name in RoR2.dll with Cecil, and a members test fails on any name in neither list, so a game update can't add an unreviewed command;
  - the deny list holds `host` with anything but `0`, `connect*`, `steam_lobby_*`, `lobby_*`, `steam_quickplay_*`, `kick_steam`, `ban_steam`, `quit`, `user_profile_save`, `user_profile_copy`, `user_profile_delete`, `create_corrupted_profiles`, `userprofile_test_buffer_overflow`, every `sv_*` (the ConVar `sv_net_log_object_ids` included), `dump_content_indices`, `steam_remote_storage_*`, `csv_export_*`, `language_dump_*`, and every command that writes files or changes the user profile, unlocks, achievements or stats;
  - mod ConCommands pass only if allow-listed: DebugToolkit 3.24.2's 120 names minus 12 that kick, ban, or change the profile, binds, permissions or config (`kick`, `ban`, `give_lunar`, `loadout_set_skin_variant`, `prevent_profile_writing`, `dt_bind`, `dt_bind_delete`, `dt_bind_reload`, `perm_enable`, `perm_mod`, `perm_reload`, `reload_all_config`), which leaves 108, plus extras a scenario declares;
  - a mod ConVar built from one of RoR2's ConVar classes counts as vanilla, because the filter decides by the ConVar type's assembly: it is blocked as "unclassified", and a scenario's extras (`consoleAllow`) can't enable it, so mod values are set with `config.set` (9.9) instead;
  - pinned ConVars are re-pinned;
  - every block becomes a `harness.console_blocked` event.
- **Cursor**: a transpiler that counts its own replacements swaps the `Cursor.set_lockState` call in both `MPEventSystemManager.Update` and `RoR2Application.UpdateCursorState` for a shim that applies the game's mode only while he plays the lab game (the owner is Human and he put the window in front himself), and `CursorLockMode.None` otherwise. Exactly one replacement in each, or LabExit. Awake runs before the game creates `MPEventSystemManager`, so the first lock never happens.
  - During the boot the guard keeps the foreground away: Core's `BootFocus`, run on a guard thread every 15 ms from the session claim until the plugin's window keeper takes over (120 s at most), hands the foreground to the session's `returnFocusHwnd` or the next normal window below. It only calls `SetForegroundWindow` on someone else's window. The bridge's watcher can't do this in time: its request doesn't take effect while the game is loading (5.4 s measured).
  - "He put the window in front himself" comes from `FocusTracker` (Core), fed every frame with whether the foreground window belongs to the game's process and how long ago his last input was: a switch within 1 s of his input is his; any other, and a foreground the game already holds at the first look (the boot), is stolen. `Application.isFocused` can't answer this: LIVE A showed it is true from startup for a window that never had the foreground, so Unity locked the cursor from the background.
  - Windows keeps a cursor clip after the process that set it ends, so a leftover clip leaves the mouse stuck on one point until the foreground window changes. Twice a second, while the game may not hold the cursor, and at every LabExit, the plugin frees a clip that is the game's own: the window's client area, or a single point in or on the edge of it, at any of the last 4 places the window has been (`CursorRules.ClipIsGames`). It emits `harness.cursor_released {rect}`. Another program's clip is never touched.
- **Window**: find the game's window by PID (class `UnityWndClass`), retried every 0.5 s from the pump for up to 30 s until it exists. Demote: if it is the foreground window, give the foreground (allowed at that moment) back to `returnFocusHwnd`, the window the bridge saw in front just before launch (section 8), if that is still a valid, visible, uncloaked window. Otherwise give it to the next window in z-order that isn't cloaked, a tool or no-activate window, owned or empty. Otherwise log `focus_not_returned` and leave focus alone. Never minimize the game window: it must keep rendering. Then `SetWindowPos(hwnd, HWND_BOTTOM, x, y, 0, 0, SWP_NOACTIVATE | SWP_NOSIZE)` into the second monitor's work area (found with `EnumDisplayMonitors`). Repeat whenever the tracker finds a stolen foreground, whoever owns input, and every 0.5 s for up to 5 s while that give-back hasn't taken; the look is every frame, the window calls are not. Never `Screen.MoveMainWindowTo`. hello reports `window {cursorWritersPatched, wasForeground, demoted, monitor}`.

### 9.5 Transport and API

- `HttpListener` on `http://127.0.0.1:{port}/` (default 17630, then the next 20 ports; the IP literal is asserted at startup). A self-probe runs after Start, and a watchdog rebuilds the listener if the accept loop dies.
- Every request:
  - `Host` must equal `127.0.0.1:{port}`;
  - any `Origin` header, or any `Sec-Fetch-*` header, gets 403;
  - the bearer token is compared in constant time (401 with no detail);
  - POST must be `application/json` (415);
  - bodies are limited to 1 MiB (413), and a body that isn't UTF-8 JSON gets 400 `invalid_request`;
  - there are no CORS headers and OPTIONS gets 405;
  - while the game is stalled, `/v1/call` and `/v1/capture`, which need the main thread, get 503 `unavailable`; every other endpoint still answers, so a hang can still be ended through `/v1/quit`. While the game is quitting, every endpoint except hello and health gets 503.
- Every response, errors included, carries `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Every mutating call (a `/v1/call` whose command `mutates`, job cancel, `/v1/quit`) also needs the current lease (409 without it); read-only calls don't (PROTOCOL §9). One bridge process holds the lease at a time. A holder that exits cleanly releases it; one that dies stops renewing, and the lease lapses. `rp launch` takes it after hello. `rp call`, `rp stop` and the MCP server each attach to the live run (section 8) and take the lease for their own lifetime; `rp status` only reads, so it attaches without it. While a run is held for his decision, the watcher keeps the lease renewed.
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
  | GET | `/v1/capture?size=&q=&hud=` | `image/jpeg`, with headers `X-Frame`, `X-Game-Time` and `X-Capture-Path` |
  | POST | `/v1/quit` | 202; the watchdog runs LabExit within 250 ms |

- Errors: `{ok:false, error:{kind, message, retryable, data}}`, with the kinds and HTTP codes of PROTOCOL §2 (for example invalid_request 400, conflict 409, precondition_failed 412, busy 429, unavailable 503, timeout 504).

### 9.6 Pump, jobs, clocks, watchdogs

- Request threads never touch Unity or RoR2. They validate the request, enqueue a job (queue cap 32, then 429), and wait up to `min(waitMs, 25 s)`.
- The pump is the plugin's own MonoBehaviour on a hidden DontDestroyOnLoad object. Every entry point catches everything. When idle it does nothing and allocates nothing; otherwise it runs jobs for up to 2 ms per frame.
- Jobs are IEnumerator steps with realtime deadlines, so a pause can't hang one. Wait primitives: Frames, Ticks, RealSeconds, GameSeconds (capped in real time), Until(predicate, timeout).
- Completion is exactly-once via `Interlocked.CompareExchange`. A cancelled or timed-out job is disposed on the main thread so its `finally` releases input.
- A tick clock that doesn't depend on the player having a body counts FixedUpdates on `RoR2Application.onFixedUpdate`. The game invokes that event without try/catch, so a throwing handler would break the handlers after it: ours catches everything.
- A watchdog thread (every 250 ms) enforces deadlines, marks a stall after 3 s without a frame (emitting `harness.stall`), and runs LabExit for `/v1/quit` and the orphan timer, whether or not the main thread is stalled. `/v1/hello` and `/v1/health` are served off-thread from an immutable snapshot swapped once per frame, so they still answer while the game hangs.
- Orphan policy:
  - the lease is released or lapses: a job that drives input (`act`, `autopilot.start`) keeps the lease id it was called under and ends `cancelled` on the first tick that lease is no longer valid; input set by `input.set` lasts until its TTL (by default 3 s after the last input command). A lapse (no renewal within the 5 s TTL, for example because the holder died) also releases all input at once, stops the autopilot, sets the input owner to Human and emits `harness.lease_expired`. The lapse handler is unit-tested on a fake clock;
  - no bridge contact for 10 minutes: LabExit("orphan"), so Steam never stays "In-Game" and blocks his own launch. A run held for his decision stays alive, because the watcher keeps its lease renewed.
- Lobby watchdog (main thread, every 1 s): it reads `PlatformSystems.lobbyManager.isInLobby`, the base `RoR2.LobbyManager` member, so it covers the Steam and the EOS lobby manager alike (hello reports which one runs as `lobbyManager`). In a lobby, or `NetworkClient.active` while not in single player once a run has started: LabExit. The decision is the pure `LobbyRules.ShouldExit(inLobby, runStarted, clientActive, singlePlayer)`, which Core tests cover offline.

### 9.7 VirtualInput (the only writer of player input)

- A HarmonyX transpiler swaps `Rewired.Player.GetButton(int)` and `GetAxis(int)` for static shims (`bool GetButton(Rewired.Player, int)` and `float GetAxis(Rewired.Player, int)`), replacing the opcode and the operand the way `MethodReplacer` does (callvirt becomes call):
  - in `PlayerCharacterMasterController.PollInputToButtonBuffers`, exactly 10 GetButton and 2 GetAxis call sites (both axis reads are action 47, the key-item cycle);
  - in `PlayerCharacterMasterController.Update`, exactly 4 GetAxis call sites (actions 0 and 1 move; 12 and 13 are UI axes, which the game adds to the raw move vector).
  `MethodReplacer` returns no count, so RunPilot's transpiler counts each replacement itself. If any count differs (another mod rewrote them), control is refused and the reason reported.
- The shim returns the human's real input while the owner is Human, and virtual state while the owner is Claude or Autopilot.
- Virtual state:
  - camera-relative move axes, or a world direction converted at read time;
  - the 10 buttons the game reads: skill 1 to 4 (actions 7, 8, 9, 10: primary, secondary, utility, special), interact (5), sprint (18), equipment (6), jump (4), ping (28) and activate key item (44), plus the key-item cycle axis (47). The cycle value is latched per frame: the first read in a frame takes the pending value, every read in that frame sees it, and later frames read 0. Each button has hold and tick-counted tap queues. A tap holds until the game has seen the press, then releases for at least one tick, as press-to-fire skills, jump and interact need. (REX's Tangling Growth aims while held and fires on release, so a tap fires along the current aim.)
- Look: a postfix on the private `CameraRigController.EarlyUpdate`, applied only for the controlled user when the owner isn't Human. It aims the camera ray through the target point (pivot-based, from `targetParams.cameraPivotTransform`, or `targetParams.transform` when there is no pivot; recoil-compensated, pitch-clamped) and re-corrects every frame against `GetCameraRay()`, which is one frame old at that point, so it converges over a few frames. Targets can be an entity, a group's center, a point, or yaw and pitch. `look.at` answers `precondition_failed` "time is paused" while `time.scale` is 0 (the camera rig skips frames with no delta time).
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
8. Loadout: edit a copy, as the game's own `loadout_set_skill_variant` does: `var copy = new Loadout(); userProfile.CopyLoadout(copy); copy.bodyLoadoutManager.SetSkillVariant(bodyIndex, slot, variant); userProfile.SetLoadout(copy)` (safe: lab file system). `SetLoadout` with an equal loadout fires nothing, so editing the profile's loadout in place would leave the network loadout stale. Read it back from `networkUser.networkLoadout`, or from `master.loadout` after spawn, never from the profile.
9. `pregame_start_run`. Gate on `Run.onRunStartGlobal` and assert `Run.instance.seed == S`. Then gate on the stage starting and the player body (`CharacterBody.onBodyStartGlobal`, no vehicle).
10. Apply the determinism level, then return the manifest:
    - build, Unity version and profile;
    - plugin GUIDs and versions, with a hash;
    - the seeds;
    - scene, rules and level.

### 9.9 Setup commands

- **Items and money**:
  - `items.give` and `items.remove` use `Inventory.GiveItemPermanent` and `RemoveItemPermanent`; counts are read with `GetItemCountEffective` and `GetItemCountPermanent` (`GiveItem`, `RemoveItem` and `GetItemCount` are obsolete in this build).
  - `equipment.give` uses `Inventory.SetEquipmentIndex(EquipmentIndex, in EquipmentLocation)` with `inventory.activeEquipmentLocation`.
  - `money.set` sets `CharacterMaster.money` directly (never the obsolete one-argument `GiveMoney`); `level.set` uses `TeamManager.instance.SetTeamLevel`.
- **Spawns**: `spawn` summons a master through `MasterSummon` (`masterPrefab`, `position` snapped to the ground, `rotation`, `teamIndexOverride`, which is required when there's no summoner, `ignoreTeamMemberLimit`, `useAmbientLevel`, and the setup callbacks); `Perform()` returns the CharacterMaster. Positions are absolute, at a distance and bearing from the player, or around a named point such as the last projectile, with a spread. Elite means the elite's equipment plus the BoostHp item (DebugToolkit's recipe). Braindead means destroying the BaseAI components and setting the private `CharacterMaster.aiComponents` to `Array.Empty<BaseAI>()`, never null (the master loops over it with no null check). Never DebugToolkit's `spawn_ai` (its fuzzy name match gave DevotedLemurianMaster for "Lemurian", and it needs a live sender body). `enemies.kill_all` kills every enemy.
- **Director**: `director.set {combat: off, interactables: off}` turns combat and interactable spawns off before the stage populates, with a spawn gate and a sweeper for anything unexpected (L1). Combat goes off through `director_combat_disable` (`CombatDirector.cvDirectorCombatDisable`), which already zeroes the scene's monster credit; a `SceneDirector.onPrePopulateSceneServer` handler sets only `interactableCredit = 0`.
- **Player state**:
  - `player.god {mode}` takes `off`, `master` or `buddha`. `master` sets the private `CharacterMaster.godMode` and calls the private `UpdateBodyGodMode` (through AccessTools); it survives respawn and blocks self-damage, not skill use. `buddha` keeps the player non-lethal through a `HealthComponent.TakeDamage` prefix adding `NonLethal` (there is no vanilla buddha), so on-hurt items still fire.
  - `player.respawn` calls `CharacterMaster.Respawn(footPosition, rotation)` at a given or the current position and a fixed yaw. It destroys the old body. Not DebugToolkit's `respawn`, which picks a random yaw and logs his Steam name.
  - `player.teleport` uses `TeleportHelper.TeleportBody(body, position, forceOutOfVehicle: true)` (the two-argument overload is obsolete; DebugToolkit has no coordinate teleport).
  - `skills.ready` waits until a skill has a stock; it never restocks.
- **Stage and time**: `stage.set <scene>` through `Run.AdvanceStage(SceneDef)`; `time.scale` through the `timescale` ConVar (`FindConVar().SetString`).
- **Console**: `console.run {line}` sends a line through `Console.SubmitCmd` as the local NetworkUser, through the filter in 9.4; its output comes back from `Console.onLogReceived`. DebugToolkit is optional: RunPilot detects it and uses it only for extras.
- **Config**: `config.get` and `config.set` take a `file` or a `guid`. The `file` must resolve (realpath, through reparse points) to a `.cfg` file inside this lab profile's `BepInEx\config\`, and a `guid` must be a loaded plugin; anything else gets 400. `config.set` writes the entry through `ConfigFile`/`ConfigEntryBase.SetSerializedValue`, then reads it back. A value read only at startup returns `appliesAt: "restart"`; setting such values in the file before launch is v0.2.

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
- **Choices**: `PickupPickerController.SubmitChoice` for command or void choices, with a pick drawn from the autopilot's seed.
- **Controls**: `autopilot.start {goals, until: {stage|seconds|event}, seed}` returns a job id; `autopilot.status` and `autopilot.stop` report and stop it. Everything it does lands as events (goal changes, purchases, pickups, teleporter states).
- **Later layer** (v0.2): optional AI handover to the survivor's `MonsterMaster` drivers where one exists.

### 9.11 State, events, logs

- **State** (`state.get {sections, detail}`) is an on-demand snapshot built on the main thread. Each section is wrapped in try/catch, and the result is capped: brief at 2 KB, full at 12 KB. Sections:
  - meta, scene, run, player (vitals, stats, skills with cooldowns, equipment, buffs, items)
  - teleporter, holdouts
  - enemies (count plus the nearest 8 with distance and bearing), allies
  - interactables (nearest 12 within 60 m, with cost and whether affordable), pickups (nearest 10)
  - objectives, chat, perf, logs summary
  - Ids are catalog names (buffs like `bdEntangle`; a bare `Entangle` resolves to nothing); English names come from Language.
- **Samples**: `state.sample {targets, fields, everyS, forS, as?}` returns a time series, such as the HP and `bdEntangle` buff of a spawned group, and appends it to `trace.jsonl` (under the name `as`, when given). A standing sampler (`state.watch`) is v0.2.
- **Events**: an 8,192-entry ring plus `events.jsonl`. Sources:
  - run start, run end and game over; stage start and complete; scene changes
  - deaths (`GlobalEventManager.onCharacterDeathServer`)
  - big hits on the player, plus a damage summary every second
  - pickups, inventory diffs, purchases (`PurchaseInteraction.onPurchaseGlobalServer`; both of its arguments are pooled, so their fields are copied at once), interactions, equipment use
  - player buffs on and off
  - teleporter states, boss start and death
  - level ups, pauses, chat
  - `projectile.spawned {prefab, position, owner}` (a postfix on `ProjectileController.Start`) and `state.entered {machine, state, entity, position}` (a postfix on `EntityStateMachine.SetState`). Vanilla has neither event. Both fire only for prefabs and state types a scenario asked to watch, compared by catalog index or Type with no allocation when nothing is watched.
  - harness events: `harness.ready` (readiness turned true), `harness.mark`, `harness.stall`, `harness.lease_expired`, `harness.exit`, `harness.console_blocked`, and `harness.guard_blocked {what, firstPlugin?, key?, files?}` from the plugin layers' skips (9.4). The guard's own Cecil stubs can't emit events; they show only as hello's counters. Log storms and error loops arrive as `log.storm` and `log.error_loop` events from the log worker (below). Focus and cursor observations are the bridge watcher's `watch.jsonl` records (section 8), not events.
- **Logs**:
  - Sources: one BepInEx `ILogListener` (with AsyncLoggers' sync and no-filter flags set by reflection when that mod is present) and `Application.logMessageReceivedThreaded`. Both only enqueue.
  - A record is the whole entry: its first line plus its `Stack trace:` block (BepInEx adds the block only for exceptions). A mod's method name often appears only in the stack (for example `On_TreebotFlower2RootPulse` under a bare `NullReferenceException`), so matchers search the full text.
  - A worker thread computes a signature (FNV-1a over level, source, normalized first line and top 3 frames) and attributes each record to the plugin whose assembly is the first non-game frame.
  - It detects loops (20 or more in 5 s), keeps counts and rates, and writes `logs.jsonl`.
  - Startup lines logged before the plugin's Awake (preloader patchers print theirs in `Finish`) are read back from `LogOutput.log` at hello.

### 9.12 Capture

- **Default path**: at end of frame, `ScreenCapture.CaptureScreenshotIntoRenderTexture`, then `Graphics.Blit` to a pooled render texture at the requested size (it also flips if calibration says so), then `AsyncGPUReadback`. A worker thread runs `ImageConversion.EncodeArrayToJPG`.
- **Calibration**: a startup self-test compares this path with `CaptureScreenshotAsTexture` for orientation and color, and falls back to the synchronous path if they differ or async readback isn't supported.
- **Sizes**: s 960x540, m 1280x720 (default, native in the lab window), l 1920x1080.
- **HUD**: hidden by default, for one frame, the way the PhotoMode mod does it; `hud=1` shows it. The HUD applies a change one frame late, so the capture hides it through `HUD.shouldHudDisplay` at least one frame before the end-of-frame capture and restores it after.
- **Names**: a capture `name`, mark names, and the `as` of `spawn` and `state.sample` must match `^[a-z0-9][a-z0-9-]{0,39}$` (so `group-a`, never `groupA`); anything else gets 400. A capture's final path must resolve inside `runs\<id>\frames\`.
- **Headers**: a capture answers with `X-Frame`, `X-Game-Time` and `X-Capture-Path`.
- **Timeout**: if the plugin doesn't answer within 1.5 s, the capture fails as `unavailable`; there is no fallback in v0.1. A bridge-side ffmpeg capture by window handle is v0.2.
- Frames with the HUD on show his Steam name, so they stay in the run folder; frames for reports, the ring and drafts are taken with the HUD hidden (the default).
- **Clips** with Wwise audio capture are v0.2.

## 10. MCP tools and CLI

MCP server `runpilot` (stdio, FastMCP from the installed mcp 1.26.0, `python -B -I bridge/rp_mcp.py`), registered only for the RunPilot repo folder. It attaches to a live run (section 8) and holds the lease while it runs.

Rules for every tool:
- Results stay under 2 KB of text. Each starts with a one-line state and the valid next tools.
- No result, error text included, ever contains the run's token.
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
| `act` | a list of direct-control steps: hold, tap, release, move, move_to, look, interact, choose, wait, wait_for and key_item_cycle |
| `autopilot` | start, status or stop |
| `observe` | state sections plus an optional screenshot |
| `events` | events since a cursor, with kinds |
| `logs` | log records, filters, the error table |
| `check` | run assertions now or against a run's traces |
| `scenario_run` | run a scenario file (all variants), then report |
| `report` | build the report and ring entry, and draft TESTING.md and issue comments |

CLI: `rp <same verbs>` with the same arguments, plus `rp lab init`, `rp profile list`, `rp doctor` (all pre-flight checks without launching; `--members` adds the member check, and it compares the in-package and outside views of the Hopoo key and warns about the stale shadow without touching it), `rp selftest` (section 14), `rp call <cmd> --json-file <path>` (`-` reads stdin), `rp watch --run-dir <run>` (started through WMI by `rp launch`, never by hand) and `rp registry restore <run> --yes` (only on his yes; it starts `regwatch.py restore` through WMI). `rp call`, `rp stop` and `rp status` attach to the live run first (section 8).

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
    - spawn: {as: group-a, master: LemurianMaster, count: 5, distance: 9, spread: 2,
              braindead: true, team: Monster}
    - wait_for: {skill_ready: special, timeout_s: 15}
    - wait: {seconds: 2}        # the body has just been teleported
    - look: {at: group-a.center}
    - tap: special
    - wait_for: {event: projectile.spawned, prefab: TreebotFlower2, timeout_s: 8}
    - assert_near: {of: last_projectile, targets: group-a, max_m: 12}   # else INCONCLUSIVE
    - wait: {ticks: 15}          # 0.25 s of game time at the 60 Hz fixed step: inside the flower's 1.0 s SpawnState
    - mark: respawn-a
    - respawn: {}
    - sample: {targets: [group-a], fields: [hp, buffs.bdEntangle], every_s: 0.25, for_s: 4}
    - capture: {name: start-path}
    - wait: {seconds: 6}         # the flower lives about 9 s
  outlived-path:   # issue #1 regression: the flower keeps rooting after its owner's body is gone
    - wait_for: {skill_ready: special, timeout_s: 15}
    - look: {at: group-a.center}
    - tap: special
    - wait_for: {event: state.entered, state: TreebotFlower2Projectile, timeout_s: 3}
    - wait: {seconds: 1.0}
    - mark: respawn-b
    - respawn: {}
    - spawn: {as: group-b, master: LemurianMaster, count: 3, around: last_projectile, distance: 5,
              spread: 1, braindead: true, team: Monster}
    - sample: {targets: [group-b], fields: [hp, buffs.bdEntangle], every_s: 0.25, for_s: 4}
    - capture: {name: outlived-path}
checks:
  all:
    - saves_unchanged: {}
    - single_player: {}
    - pc_untouched: {}
  patch-off:
    - log: {source: "AncientScepter Unofficial Patch", phase: startup, max: 0}   # the patch logs nothing
    - log: {level: error, contains: On_TreebotFlower2RootPulse, after: respawn-a, min: 1}
    - series: {of: group-a.buffs.bdEntangle, after: respawn-a, expect: never}
    - series: {of: group-a.hp, after: respawn-a, expect: unchanged}
    - series: {of: group-b.buffs.bdEntangle, expect: never}
  patch-on:
    - log: {text: "Settings: FlowerWorksWithoutOwner=True, FlowerStartsWithoutOwner=True", phase: startup}
    - log: {text: "Ancient Scepter found (1.1.38)", phase: startup}
    - log: {text: "REX flower: a root flower keeps rooting and damaging after its owner's body is gone", phase: startup}
    - log: {text: "REX flower: a root flower that starts after its owner's body is gone still starts, at the normal radius", phase: startup}
    - log: {none_of: ["not applied", "already applied", "hasn't been checked with",
                      "couldn't check a flower's owner", "couldn't look up a flower's owner"]}
    - log: {text: "REX flower: a flower started with no owner body (the owner is gone) and started at the normal radius (logged once)", after: respawn-a}
    - log: {text: "REX flower: a flower outlived its owner's body and carries on with no owner (logged once)", after: respawn-a}
    - series: {of: group-a.buffs.bdEntangle, after: respawn-a, expect: present_on_all}
    - series: {of: group-a.hp, after: respawn-a, expect: dropped_on_all}
    - series: {of: group-b.buffs.bdEntangle, expect: present_on_all}
    - series: {of: group-b.hp, expect: dropped_on_all}
    - log: {level: error, contains_any: [On_TreebotFlower2RootPulse, On_TreebotFlower2Enter,
            TreebotFlower2Projectile], max: 0}
```

Why the checks look like this (from the game's own code and data):
- The flower (`TreebotFlower2`, spawned where the seed `TreebotFlowerSeed` hits) runs SpawnState for 1.0 s, then `TreebotFlower2Projectile` for 8 s with 16 root pulses, one every 0.5 s, radius 15 m. A pulse roots and damages a body only on first contact (`rootedBodies`), and the root comes off only when the flower ends. So "HP keeps falling" and "Entangle present" can't tell the variants apart; the discriminators are a group that first meets the flower after the respawn, and an HP baseline taken at the respawn marker (the seed's 2 m blast lands earlier). One first-contact hit is about 2x REX damage against a level-1 Lemurian's 80 HP: one drop, no kill.
- Respawning inside the 1.0 s SpawnState makes the start hook (#3) run with the owner gone, on demand. Respawning 1.0 s into the main state, then spawning a fresh group, exercises the outlived path (#1).
- Without the patch, Ancient Scepter's hooks throw before calling the original, on every pulse, with the hook's name only in the stack trace; nothing is rooted. Error counts vary, so the check is "at least 1". The start path's own error shows only `EntityStateMachine.SetState` frames, so it isn't required by name.
- The "(logged once)" lines print once per game process, so each variant gets its own launch and both phases run in it, with those lines checked after the first respawn.
- The `none_of` row has neither `phase` nor `after`, so it reads the startup records too: the patch logs "not applied", "already applied" and "hasn't been checked with" at startup, in the same call that logs "Ancient Scepter found". A row that read only live records would pass even when the patch failed to apply.
- `god: master` blocks the skill's 25% health cost but not the cast, and survives the respawn. No Scepter item is needed: the hooks run on every flower.
- If the flower lands farther than 12 m from any target (a missed seed flies straight for up to 600 m), the phase is INCONCLUSIVE, not FAIL.

Check kinds:
- `log`: text, regex, `contains` / `contains_any` / `none_of` over the full entry (first line plus stack), level, source, plugin, `phase: startup` or `after: <marker>`, min/max counts. `phase: startup` reads only the startup records (read back from `LogOutput.log` at hello); `after: <marker>` reads only live records from that marker's `t` on; a check with neither reads startup and live records alike, so `none_of` also sees the startup lines.
- `state` and `series`: values against bounds, trends, presence (`present_on_all`, `never`, `dropped_on_all`, `unchanged`).
- `event`: kind, fields, within.
- `screen`: a captured frame, graded LOOK with the frame attached for a reviewer.
- Built-ins: `saves_unchanged` (it also fails on a `harness.guard_blocked` for `OutputBadFileResults`, since the lab's profile files were bad; the other blocks, such as lobby, invite and `PlayerPrefs` setter skips, are listed in the report: a blocked write changes nothing on disk), `single_player`, `pc_untouched` (no `harness.focus_stolen` or `harness.cursor_clipped` record in `watch.jsonl`; `focus_user` doesn't count), `no_new_errors`, `plugin_loaded {guid, version}`.

Grading rules:
- A row is PASS, FAIL, SKIP, LOOK or INCONCLUSIVE. Every row carries its evidence: matching lines, values, frame paths, game time.
- Missing data is a FAIL with the reason, never a silent NO DATA (Wildborn #150 lesson).
- INCONCLUSIVE means the setup didn't reach the condition under test (for example the flower landed out of range). The variant is re-run once with the same seed, then reported as inconclusive.
- If two variants' manifests differ in something other than the toggle, the comparison is "not comparable", never a pass.
- If a stop finds Steam changes (section 8, stop step 1), the scenario stops there: it runs no further variants, writes the result set as "held for his decision", and leaves the game paused for him.
- Steps run on game time (FixedUpdate ticks), not wall-clock time.

Determinism levels, recorded in every report:
- **L0**: a master seed feeds the run seed, the RoR2 RNG and the autopilot. Survivor, rules and first scene are fixed.
- **L1** (default for mod tests): L0, plus:
  - the director off before populate (`director_combat_disable`, which also zeroes the monster credit, and an interactable credit of 0), with a spawn gate and sweeper;
  - pinned stopwatch and difficulty;
  - fixed level and inventory;
  - master god or buddha;
  - a fixed player position (`teleport`) and spawns only at given positions.
- **L2** (v0.2): lockstep time and roll control.

## 12. Reports, drafts, ring

- Each result-set folder (`results\<set>\`) gets `report.md` and `report.html`. `rp report` writes a `keep` file into each run it uses, so retention (section 7) keeps those runs and their frames.
- The HTML is one self-contained page (inline CSS, frames as data URIs, every string escaped, no network, 12-hour times). It holds:
  - the verdict;
  - an A/B table with each check's expectation, evidence and result;
  - a timeline of key events;
  - deduplicated log excerpts;
  - frames taken with the HUD hidden;
  - the manifest (seed, build, mod-list hash, determinism level, evidence level);
  - a save-safety section ("Your saves and settings didn't change", or the list) and the "didn't take your PC" row.
- **Redaction**: every path under his home folder becomes `%USERPROFILE%`; the Windows user name, the Steam id, his Steam display name and his game profile names (logs print "UserProfile <name>", and DebugToolkit's commands print the Steam name) are dropped. The user name is replaced case-insensitively, but only as a whole word or path component (`\b<name>\b`, which also catches the `C--Users-<name>-` slug), so the GitHub login and issue URLs survive. Each run's token, loaded from its `run.json`, becomes `<token>`. `.dmp` files never leave the run folder. `tools/redact_check.py` looks for the same items, run tokens included, in the staged and branch diffs before each commit, and in every commit of the branch (`--log origin/main..HEAD`) and the PR body before each push. Persona and profile names match only as whole words; names shorter than 4 characters, names that are whole words of the game's own English text, and a persona equal to the author in the plugin GUID `com.<author>.RunPilot` (public by construction), are left out. The repo check also skips the names in the lab's `redact-allow.txt` (never committed): names this private repo cites on purpose, such as his own project the design cites as prior art. Reports and drafts never use that list.
- **Ring**: `rp report --ring` copies the page to the Agentic OS `artifacts\`, with a sidecar `{title, icon: "report", kind: "report", created, note, svg}`. Routine runs are stamped `runpilot-<scenario>-YYYYMMDD-HHMM.html`; the proof report is a milestone page without a stamp.
- **Drafts**:
  - `drafts\TESTING-round.md` in the patch repos' round format: date, build, game version, profile, DLL md5, what the log showed, what was seen;
  - `drafts\issue-<n>.md` per issue.
  - They say plainly that this was a RunPilot bot round on an isolated profile, and which evidence level it reached. They are never posted, and labels stay his call.
  - They never name the mod's item, which is Mentalize's rule for public text: they refer to the issue number, the survivor and the skill.

## 13. Safety summary

| Risk | Can't happen | Blocked | Detected |
|---|---|---|---|
| A lab boot that isn't guarded | the guard ends any lab boot without a fresh, unused session, a full member check and its marker in every loaded RoR2 and Facepunch.Steamworks (checked as each loads and in Finish); a lab profile can't run outside RunPilot | the bridge terminates a RoR2 that has no finished `guard.json` by the guard deadline (section 8), or that lacks this run's arguments | the watcher keeps the lock until Steam has settled; a new `preloader_*.log` in the game root is a guard failure |
| His saves and cloud | the guard ends the process on any Steam storage write or delete, and on any profile load or save before arming or off the lab file system; cloud redirect | Facepunch storage calls and their `SteamNative` choke points end the process; Harmony asserts the lab file system | `remote\` files and `remotecache.vdf` entries checked while the game is alive and after |
| Quit-time writers (config.cfg, profile saves, mods' quit handlers) | every exit is `TerminateProcess` through LabExit; `wantsToQuit` is intercepted | `SaveArchiveConVars` skipped | `Config\config.cfg` hash |
| Display settings (registry) | UnityPlayer's PlayerPrefs registry writes (its RegSetValueExA, RegDeleteValueA and SHDeleteKeyW slots) are blocked | the three PlayerPrefs setters skipped; the window moves only with `SetWindowPos`; no launch while crossplay (EOS) is on | EOS, Discord and managed registry writes are caught by the registry watcher only when they land in the Hopoo key, the one key it snapshots besides Unity's DeviceId; EOS stays off because launch refuses while `egsToggle` is 1; outside-package snapshot and LastWriteTime; restore only on his yes |
| Achievements, stats, leaderboards, rich presence, run history | the guard skips them | Facepunch `Trigger`, `Stats.Set`, `Add` and `StoreStats` skipped; `Reset`, `ResetAll` and leaderboard writes end the process, as do their `SteamNative` choke points | `UserGameStats` and `RunReports\History` hashes |
| Network play | `host 0` only; no launch while crossplay (EOS) is on | Steam and EOS lobby and invite skips; console deny list, explicit vanilla classification and the mod allow list | the 1 s lobby watchdog, on the base `isInLobby` for either lobby manager, ends the process |
| His TMM profiles | lab profiles live outside TMM; the source is read-only; names and paths are contained | toggles refuse the guard and plugin | marker hashes |
| Taking his PC | the window is demoted and moved from arming on, with focus given back to the window he had in front and never minimized; the cursor shim; muted | the bridge watcher demotes a stolen focus (a brief minimize, its one lever, section 8) | `harness.focus_stolen` and `harness.cursor_clipped` records in `watch.jsonl` fail the report row; the plugin and the watcher each free a clip that is the game's own |
| Another program driving the game | loopback, Host check, any `Origin` or `Sec-Fetch-*` header gets 403, constant-time token, lease for every mutation | the listener's PID is checked before the token is sent; the token is scrubbed from `session.json` | |
| Orphaned or hung game | LabExit from the watchdog thread after 10 minutes without the bridge, hung or not; a run held for his decision stays alive because the watcher keeps its lease renewed | bridge stop: quit, 10 s, terminate by handle; children ended | Steam's process log shows the game removed |
| Misleading results | evidence on every row; FAIL on missing data; INCONCLUSIVE | "not comparable" on manifest drift | bot rounds labeled as bot rounds, with the evidence level |

App-safety checklist: sections 1-2 apply (a local API with a token). The token is server-generated per run, kept only in bridge memory and the owner-only run folder, scrubbed from `session.json` once read, and never logged; the API binds loopback only; every mutation needs the lease. Nothing public, no payments, no user data beyond his own game files.

## 14. Testing strategy

- **Offline, every change**:
  - `RunPilot.Core.Tests`: request checks, token compare, job state machine, event ring and cursor gaps, log signatures over multi-line entries, session rules, console filter decisions (one row per denied name), cursor shim decision table, button and tap logic, the latched key-item axis, aim math, the lease-lapse handler on a fake clock, and `LobbyRules.ShouldExit`. A members test fails on any vanilla console name that is in neither classification list.
  - Guard, offline: the PE import parser finds the three registry imports in a copy of UnityPlayer.dll, all normal imports (`Delay == false`), and finds the same slots in a mapped layout; the Cecil patch of a temp copy of RoR2.dll and Facepunch.Steamworks.dll adds the marker and the expected calls at every listed method (checked by reading the IL back); the built RunPilot.Guard.dll's `TargetDLLs` is a public static `IEnumerable<string>` property (read with Cecil); the session check refuses stale, foreign, used and malformed sessions, and a second claim of one session fails; the armed-check reasons (unarmed, wrong nonce, other or null file system) and the AssemblyLoad marker decision are pure functions with their own rows.
  - Bridge `unittest` with a fake `/v1` server: client errors, long-poll and lease; attach (it re-checks the PID and takes the lease); launch flow on a fake process table (own, foreign, TMM, raced, silent guard, died mid-run, and a failed launch that still collects and verifies); the stale-game rule (a live run left alone, a stale owned game ended); children ended after the game exits; a reused PID refused at terminate; the crash folder listed in the collect; scenario runner; checks; report escaping and redaction; baseline and Steam per-file checks on temp folders; profile build, toggle and containment on a fake TMM tree; registry diff, and `regwatch.py restore` through WMI on a test key, `HKCU\Software\RunPilotTest`, never the Hopoo key.
- **Live, in order**, the first time and after game updates. `rp selftest` covers 1 to 6:
  1. Boot and exit with no side effects: `-silent-crashes` is in the game's own command line, `guard.json` is finished by the guard deadline, hello is armed, `volume_master` and `audio_focused_only` read back through `console.run` match hello's pins, exit goes through LabExit, every baseline matches, and the Hopoo key matches the pre-launch snapshot, LastWriteTime included, as seen from outside the package (this also proves whether the guard runs before Unity creates the window; only then may launches add `-monitor`).
  2. Fail dead: a lab profile launched without `--runpilot` (only that argument dropped), with a stale session, with the member check forced to fail, and with a test patcher (`RunPilot.SelfTest`) that throws on RoR2.dll. Each dies before any "Facepunch.Steamworks" log line, with nothing written. One more case renames `RunPilot.dll` away: the game must end with `exit.json` reason `guard:LoadUserProfiles: not armed`, with the baseline unchanged.
  3. Save isolation: only "RunPilot Test" loads, its saves land in the run's cloud copy, and no guard kill fires.
  4. Exit paths: `/v1/quit` during a lab-only `debug.hang` exits in under 1 s; a shortened orphan timer during a hang exits; `Application.Quit` through the lab console leaves `exit.json` "quit-intercepted" and unchanged config hashes.
  5. His PC: with at least 200 s of idle time at launch (recorded with `GetLastInputInfo`), the foreground never belongs to the game's process tree or to a RunPilot child (the watcher, regwatch) and `GetClipCursor` stays the full virtual screen, from launch through the title, run start and exit. With less idle time the row is "not proven", never PASS.
  6. API and liveness: the game PID's only listener is `127.0.0.1` (no `0.0.0.0` or `::`); the 401/403/409/400 paths, including 400 for a body that isn't JSON; both standard headers on every response; 503 for a `/v1/call` during a lab-only `debug.hang` while health still answers; the listener PID check; heartbeat while unfocused, and frames still advancing while the window is covered; a short soak with long-polls.
  7. Capture calibration: async path against the reference, the occluded window, the HUD hidden by default and shown with `hud=1`.
  8. Deterministic setup: seed, scene, rules and body read back; the same seed again in a second lobby; every setup command called once and read back, with `stage.set` last.
  9. Input: replacement counts, one tap equals one press, a human-owned session leaves real input alone, look converges on a target; virtual input drops after its TTL, a job cancelled during a hold releases the button, and a lapsed lease hands control back to the human.
  10. Autopilot: clears stage 1 and enters the teleporter on Easy.
  11. Failure paths (LIVE A): the game terminated by handle mid-run, after which the watcher collects, verify runs and the exit is "gone"; and a session with `orphanExitMinutes: 0.5` and no lease holder, which must end with `exit.json` reason `orphan` within 60 s. Collecting a crash folder is covered offline.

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
  - mirror rounds on a copy of Default, if he wants them;
  - `state.watch`, a standing sampler that writes to `trace.jsonl`;
  - a slow-snapshot event;
  - a bridge-side ffmpeg `gfxcapture` fallback by window handle;
  - weekly retention for the ring's stamped pages;
  - a `time` check;
  - a template or pixel probe for `screen` checks;
  - seeding Unity's Random;
  - an autopilot `policy` argument;
  - setting restart-only config values in the file before launch.
- **Later**: a multiplayer harness with two game instances on one PC is not possible (one RoR2 per Steam account). Multiplayer stays with him and his friends.

## 17. What's left to the builder

- Exact member names not listed here come from `docs/research/*.json` (`key_members`) and `docs/research/review/api_members_*.json`; each is re-verified with ilspycmd against the RoR2.dll of the day before use, and the guard's member check enforces it at every boot.
- Builder's choice: internal class layout, timeouts other than those stated, and the YAML step names (keep the ones above where possible).
- Each live-verification item in section 14 gets a Gotchas line in the skill as soon as it's settled.

## 18. Calls I made (for him to check)

1. **Proof issue**: Ancient Scepter patch #3 (the start path, the only patch code never run in game), with #1 as a regression check. The review showed #1 is already tested in game by him and #2 is only the round-1 tracker.
2. **Lab location**: `%USERPROFILE%\RoR2TestLab` for all lab state (a new top-level folder in his user folder).
3. **Test game profile**: "RunPilot Test" is a read-only copy of his main profile's XML with a new GUID, so unlocks and loadouts match his. His file itself is only read.
4. **Repo**: name RunPilot, private on GitHub, no license until he decides to share it.
5. **Launches**: they don't ask him each time when the task he gave needs an in-game check; a launch another session asks for needs his yes. The launch gate is "Steam is running, no RoR2 is running, no game update pending". The launch tool requires a reason, which goes in the run log.
6. **Registry**: nothing is restored automatically. UnityPlayer's PlayerPrefs registry writes (its RegSetValueExA, RegDeleteValueA and SHDeleteKeyW slots) are blocked. EOS, Discord and managed registry writes are caught by the registry watcher only when they land in the Hopoo key, the one key it snapshots besides Unity's DeviceId. EOS stays off because launches refuse while crossplay is on (`egsToggle` is 1). Anything that still changes is reported with a one-line restore command that runs only on his yes.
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
