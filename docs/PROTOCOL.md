# RunPilot protocol v1

This is the contract between the bridge (Python) and the plugin (C#, inside the game). Both sides build against this file. The plugin answers `protocol: 1` in hello, and the bridge refuses any other number.

## 1. Launch handshake (files)

The bridge writes `runs\<id>\session.json` before launching the game. The game's command line carries only its path (`--runpilot <path>`), never the token. The run folder has an owner-only ACL.

```json
{
  "protocol": 1,
  "runId": "20261208-231502-ancientscepter-on",
  "created": "2026-12-08T23:15:02-05:00",
  "nonce": "<22 chars, base64url of 16 random bytes>",
  "token": "<43 chars, base64url of 32 random bytes>",
  "labRoot": "C:\\Users\\<you>\\RoR2TestLab",
  "bepinexRoot": "C:\\Users\\<you>\\RoR2TestLab\\profiles\\ancientscepter\\BepInEx",
  "runDir": "C:\\Users\\<you>\\RoR2TestLab\\runs\\20261208-231502-ancientscepter-on",
  "cloudDir": "C:\\Users\\<you>\\RoR2TestLab\\runs\\20261208-231502-ancientscepter-on\\cloud",
  "persistDir": "C:\\Users\\<you>\\RoR2TestLab\\runs\\20261208-231502-ancientscepter-on\\persist",
  "testProfileGuid": "<the lab test profile's GUID, from cloud-template\\template.json>",
  "port": 17630,
  "leaseTtlMs": 5000,
  "orphanExitMinutes": 10,
  "consoleAllow": [],
  "selftest": false,
  "start": null,
  "window": { "width": 1280, "height": 720 },
  "returnFocusHwnd": 657442,
  "expectPlugins": [ { "guid": "com.Mentalize.RunPilot", "version": "0.2.0" } ]
}
```

**The guard** (`RunPilot.Guard.dll`, a preloader patcher that only lab profiles carry) checks the session before any game code runs. If any check fails, it ends the process at once (`TerminateProcess`), and a lab profile never plays unguarded:
- its own file sits at `labRoot\profiles\<name>\BepInEx\patchers\RunPilot\RunPilot.Guard.dll`, next to `labRoot\profiles\<name>\runpilot.profile.json` (it never reads environment variables);
- the real command line carries `--runpilot <runDir>\session.json`, with `runDir` under `labRoot\runs\`;
- `protocol` is 1, `created` is less than 5 minutes old, `bepinexRoot` is its own BepInEx root, `nonce` is 22 and `token` 43 base64url characters;
- the session is unused: the guard creates `runs\<id>\guard.json` with create-new, so a second start with the same session dies.

```json
{ "pid": 1234, "processStart": "2026-12-08T23:15:09.410-05:00", "guard": "0.2.0", "runId": "...", "finished": true }
```

Initialize creates `guard.json` without `finished`. After the patched assemblies load, Finish checks that every loaded `RoR2` and `Facepunch.Steamworks` assembly carries the guard's marker type (`RunPilot.Injected.RunPilotGuardMarker`). Only then does it replace the file with the same fields plus `"finished": true` (it writes `guard.json.tmp`, then `File.Replace`). From Initialize on, an `AssemblyLoad` handler ends the process if either assembly loads without the marker: when a patcher throws, or a target loads too early, BepInEx boots the unpatched copy from disk.

The bridge's watcher ends a game whose `guard.json` doesn't name its PID and show `finished: true` in time. The launcher owns that deadline: BepInEx must rewrite the lab profile's `BepInEx\LogOutput.log` within a base deadline of the process start (one launcher constant, tuned in LIVE A), and then `guard.json` must show `finished: true`. While that log shows `Starting HookGenerator` without `Done.`, the wait extends up to 600 s. Once `Done.` shows, the guard gets the base deadline again, counted from the moment the watcher saw it: the guard still has to patch and finish after HookGenerator.

**The plugin** then reads the token and the limits, and rewrites `session.json` without the token. `consoleAllow` adds mod console commands a scenario may run beyond the built-in DebugToolkit list; `selftest` (lab self-test runs only) registers the `debug.*` commands. `testProfileGuid` is the GUID the profile pin forces for `user_profile_main`. The plugin signs in only that profile, from `cloudDir\UserProfiles\`. `returnFocusHwnd` is the window the bridge saw in the foreground just before it launched the game (0 or absent = none). When the plugin demotes the game window, it gives the foreground back to that window if it is still a valid, visible, uncloaked window. Otherwise it gives it to the next window in z-order that isn't cloaked, a tool or no-activate window, owned or empty, and failing that it leaves focus alone. It never minimizes the game window, which must keep rendering.

`start` says which of the lab's start-up shortcuts this start uses. Null, or no `start`, is the usual start: all of them. `"game"` is the game's own start, with none. `{"without": ["splash", "assets"]}` leaves those out. The bridge refuses a name there isn't before it starts anything; the plugin takes what it can't read as the usual start, and hello says what it did. The bridge compares the two, and ends a game that took no notice of its request: the profile then has a build from before the choice. The shortcuts, by name:
- `title`: RunPilot loads the title once, when the game has nothing left to start up, and ends an intro that is up by then through the game's own method. Without it the game goes to the title its own way.
- `intro`: the intro scene isn't loaded.
- `splash`: the splash stays up until the title is loaded, instead of leaving by its own clock.
- `late-steps`: the start-up steps after loading run five a frame, as the earlier ones do, not one.
- `logbook`: the title and `ready` wait until the logbook is built.
- `assets`: `ready` waits until the assets the last steps asked for are in.
- `survivors`: the game loads every survivor's look, with all its skins, before anything shows it: at the end of loading, on the title and in the lobby. With this it loads none of them, and `run.start` asks for its own survivor before it leaves the title.
- `loads`: while the game starts, each content pack asks for all its assets at once, not for two kinds at a time. The handler for failed loads, which each of those loads swaps and puts back, ends as it began. A mod's own pack that counts on the game's order can come up short here; `--without loads` tells.
- `scans`: RoR2BepInExPack goes through the members of every type twice, for attributes and for console variables. With this it asks each type only for what the type itself declares, not again for all it inherits, and finds the same in the same order. Two things come once now, not again for every type below: an attribute on an instance member (nothing in the game or the lab's mods has one), and the error about a console variable that isn't static. A version of the pack that asks in another way is left alone.

`intro` needs `title`, and `splash` needs both: a splash held with nobody to end it, or over an intro the game has loaded but not shown, would stop the start for good. A splash that isn't held leaves by its own clock, 6 s after it came up, and loads the intro itself. So leaving `title` out leaves all three out, and leaving out `intro` or `splash` leaves out both. With those two out and `title` on, the splash may leave for the intro, which RunPilot ends, but not for the title, where `intro_skip` would send it once the game has read the lab's settings: the title is still loaded once, by RunPilot.

What `survivors` leaves out still comes, only later: everything that shows a survivor loads what is missing and waits for it. That goes for the one the lobby shows until `run.start` has set its own, for one picked by hand or opened in the logbook, and for a mod's survivor or skin. The lobby's own call, which waits for the animators, waits for the run's survivor only. A body swapped in during a run is the same as a player's: 12 to 24 s into the first stage the game lets go of every survivor that isn't in use. Two things aren't waited for: the look a skin gives to projectiles, so the first shots of a body swapped in before that can have the plain one, and what a mod asks for while a scene still loads, which the game turns down when it isn't there yet. And a mod's survivor that can't be loaded shows its error only in a run that uses it; with `start: {without: [survivors]}` it shows on the title.

Once its server is listening, the plugin writes `runs\<id>\hello.json` (write to `.tmp`, then rename). It has the same shape as `GET /v1/hello` (section 3). Before the bridge sends the token for the first time, it checks that the owner of the `127.0.0.1:<port>` listener is the game PID in hello.

Every lab game ends through LabExit, which writes `runs\<id>\exit.json` (flushed to disk) before it terminates the process:
```json
{ "reason": "quit-requested|orphan|quit-intercepted|guard:<what>|arming:<what>|lobby|signin-not-lab", "code": 0, "frame": 8051, "utc": "2026-12-09T04:16:40.101Z" }
```

A guard kill made before the guard has claimed the run may not write into the run folder. Its record goes to `runpilot-guard-exit.json` in the lab profile, with the same fields. The bridge's collect step reads it when the run folder has no `exit.json` and the record is newer than the run and older than the profile's next run; `stop.json` then carries `exit.early: true`.

## 2. Transport

- HTTP/1.1 on `http://127.0.0.1:<port>/`. The port comes from `session.json`; if it's busy, the plugin uses the next free one of `port+1 .. port+20`. `hello.json` says which.
- Every request is checked in this order, and the first failure answers:
  1. The `Host` header must equal `127.0.0.1:<port>`; otherwise 400. Mono's listener refuses another Host itself, before the plugin sees the request, so this one answer is Mono's HTML 400 page: it has no error envelope and none of the headers below. `rp selftest` accepts it as it is.
  2. An `Origin` header, or any `Sec-Fetch-*` header, gets 403 `forbidden`. Browsers always send these, and the bridge never does.
  3. `Authorization: Bearer <token>` must match, compared in constant time; otherwise 401 `unauthorized`, with no detail.
  4. An unknown path gets 404 `not_found`; a wrong method gets 405 `method_not_allowed`. OPTIONS always gets 405.
  5. POST rules:
     - `Content-Type` must start with `application/json`; otherwise 415 `unsupported_media`.
     - `Content-Length` must be present and at most 1,048,576; otherwise 411 or 413 `too_large`.
     - The body must be UTF-8 JSON; otherwise 400 `invalid_request`.
  6. While the game is stalled (no frame for 3 s), `/v1/call` and `/v1/capture`, which need the main thread, get 503 `unavailable`. Every other endpoint still answers, so a hang can still be ended through `/v1/quit`. While the game is quitting, every endpoint except hello and health gets 503 `unavailable`.
  7. When the plugin's watchdog rebuilds a listener that stopped answering, Mono closes every request the old one held with an empty 200: the ones still queued, and the ones the router was already working on. The plugin's own answers are never empty, so the bridge reads an empty or non-JSON 200 as `unavailable`, retryable. A read is asked again. A call may already have run, so it is sent again only with the same `requestId` (section 4).
- Every response, errors included, carries `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`, with `Content-Type: application/json; charset=utf-8` (`image/jpeg` for captures). There are no CORS headers.

Envelope:
```json
{ "ok": true,  "result": { } , "job": { "id": "j17", "state": "done", "ms": 4 } }
{ "ok": false, "error": { "kind": "precondition_failed", "message": "no player body", "retryable": true, "data": { } }, "job": { } }
```
`job` appears only on command calls.

| kind | HTTP | meaning |
|---|---|---|
| invalid_request | 400 | malformed JSON, missing or ill-typed args |
| unauthorized | 401 | missing or wrong token |
| forbidden | 403 | browser headers, or a guard refused (for example a network command) |
| not_found | 404 | unknown path, job id or command |
| method_not_allowed | 405 | wrong method |
| conflict | 409 | the session lease is held by someone else |
| too_large | 411/413 | body missing a length, or over 1 MiB |
| precondition_failed | 412 | wrong game state for this command (no run, no body, not single player, run already started) |
| unsupported_media | 415 | POST that isn't JSON |
| busy | 429 | job queue full (32) |
| internal | 500 | the command threw; message has the exception type and first line |
| unavailable | 503 | the game is stalled (no frame for 3 s) or quitting |
| timeout | 504 | the job passed its deadline; it was stopped and its input released |
| cancelled | 200 | the job was cancelled; reported in `job.state` |

## 3. Endpoints

All require the token. `waitMs` is capped at 25,000.

| Method | Path | Answer |
|---|---|---|
| GET | `/v1/hello` | identity and readiness (below); served off the main thread |
| GET | `/v1/health` | `{frame, frameAgeMs, fps, scene, paused, timeScale, focused, queue, requestIds, stalled, ready, owner}`, where `owner` is the input owner (Human, Claude or Autopilot); off-thread |
| GET | `/v1/commands` | `[{name, summary, mutates, needs:[...], args:{name:{type, required, default, enum}}}]` |
| POST | `/v1/call` | run a command (section 4) |
| GET | `/v1/jobs/{id}?waitMs=` | the job's envelope, waiting up to `waitMs` for it to finish |
| POST | `/v1/jobs/{id}/cancel` | cancel; its `finally` runs on the main thread and releases input |
| GET | `/v1/events?after=&waitMs=&kinds=&limit=` | `{events:[...], next, dropped}` (section 5) |
| GET | `/v1/logs?after=&min=&sig=&plugin=&limit=` | `{logs:[...], next, dropped, summary}` (section 6) |
| POST | `/v1/lease` | `{op: acquire|renew|release, owner, leaseId}` returns `{lease:{id, owner, expiresInMs}}` |
| GET | `/v1/capture?size=s|m|l&q=1..100&hud=0|1` | JPEG bytes, HUD hidden unless `hud=1`; headers `X-Frame`, `X-Game-Time`, `X-Capture-Path` (async or sync) |
| POST | `/v1/quit` | `{leaseId}`; 202, then the watchdog thread runs LabExit within 250 ms (it works while the main thread hangs). The game never runs `Application.Quit` |

The hello result:
```json
{
  "protocol": 1, "runId": "...", "pid": 1234, "port": 17630,
  "plugin": { "guid": "com.Mentalize.RunPilot", "version": "0.2.0" },
  "game": { "version": "1.5.1", "unity": "2021.3.45f2", "buildId": "26929763" },
  "ready": false, "why": "<the first readiness condition not yet met; null once ready>",
  "stage": "boot|title|lobby|run|exiting",
  "lobbyManager": "steam|eos",
  "guard": { "version": "0.2.0", "registrySlots": 3, "blockedRegistryWrites": 0, "membersChecked": 61,
             "blocks": [ { "name": "SaveSystem.Save", "kind": "end-unless-armed-save" } ] },
  "armed": true,
  "layers": [ { "name": "cloud_redirect", "state": "ok|failed", "detail": "..." } ],
  "pins": { "user_profile_main": "<testguid>", "volume_master": "0", "audio_focused_only": "1",
            "window_mode": "Window", "resolution": "1280x720x60", "fps_max": "60" },
  "start": { "mode": "lab|game", "on": [ "title", "intro", "splash", "late-steps", "logbook", "assets", "survivors", "loads", "scans" ], "leftOut": [], "missing": [ { "name": "...", "why": "..." } ] },
  "window": { "cursorWritersPatched": 2, "wasForeground": false, "demoted": true, "monitor": 1 },
  "selftests": [ { "name": "input_shim", "ok": true, "detail": "PollInputToButtonBuffers 10/2, Update 4" } ],
  "plugins": [ { "guid": "...", "name": "...", "version": "...", "file": "plugins\\...\\x.dll" } ],
  "testProfile": { "name": "RunPilot Test", "fileSystem": "lab" }
}
```
- `guard.blocks` lists the guard's applied Cecil rows. Each `kind` is one of `skip`, `skip-false`, `end-always`, `end-if-write`, `end-unless-armed-load` and `end-unless-armed-save`, the wire names of the guard's `BlockKind` values `Skip`, `SkipFalse`, `KillAlways`, `KillIfWrite`, `KillUnlessArmedLoad` and `KillUnlessArmedSave`.
- `start` says which start-up shortcuts (section 1) are on, which were left out on request (with what needs them), and which are missing. None of them guards anything, so when a game update takes away a member one needs, that one is missing with the reason, the game does it its own slower way, and it starts anyway. The `pins` layer's `detail` says the same in words, and `rp doctor --members` names the same members.
- `lobbyManager` is the type of `PlatformSystems.lobbyManager`: `steam` for `SteamworksLobbyManager`, or `eos` for `EOSLobbyManager` (crossplay on). It is null until the game creates its lobby manager, which happens after the plugin's Awake.

`ready` turns true only when all of these hold:
- `armed` is true, so every layer is `ok` (a failed layer ends the game, so a live hello never shows one);
- loading has finished, and so have the game's last start-up steps, which run after it (asset references, the logbook); after 10 s without them it goes on and `harness.startup_unfinished` names what was missing. The assets those steps asked for are in too, or the number still loading hasn't fallen for 2 s (a load with a bad key never ends). A start without `logbook` or `assets` doesn't wait for those. The game's own start (`start: "game"`) waits for both, because `ready` has to mean the same there; nothing watches the late steps then, so they count as done 120 frames after loading, when the game runs at least one a frame and has 42;
- the first local user is signed in on the lab file system;
- the title screen is up with no dialog open.

While `ready` is false, `why` names the first condition not yet met; an open dialog is reported with its text. After a failed Steam init, `why` is `steam init failed`. The game can't become ready then, so the bridge's hello wait fails at once with that reason.

A failure at any point ends the game through LabExit; `exit.json` says why, and `hello.json` keeps the last state written.

## 4. Commands

`POST /v1/call`:
```json
{ "command": "state.get", "args": { "sections": ["player"], "detail": "brief" }, "timeoutMs": 30000, "waitMs": 20000, "leaseId": "L3", "requestId": "9f2c41d07ab35e68" }
```
- `timeoutMs` is 1 to 3600000 (one hour); more gets 400. The bridge cuts a longer deadline to that.
- `requestId` is optional: 1 to 64 letters, digits, `-` or `_`. A call whose `requestId` the game has seen (it keeps the newest 64) isn't run again: it gets the first call's job, as 200 or 202. The same id with another command gets 400. The bridge sends one with every call and repeats it when it sends a call again after a lost answer (section 2). `/v1/health` has `requestIds: true` on a game that does this; the bridge doesn't send a call again to a game without it.
- If the job finishes within `waitMs`, the answer is 200 with `result`. Otherwise it is 202 with `job: {id, state: "running", progress}`, and the caller follows up with `GET /v1/jobs/{id}`.
- A command that `mutates` needs the current `leaseId`, and so do `POST /v1/jobs/{id}/cancel` and `POST /v1/quit`. A missing or stale one gets 409 `conflict`. The lease belongs to the one bridge process that holds it (section 9).
- Every mutating command also needs `RoR2Application.isInSinglePlayer` once a lobby or run exists. Otherwise it gets 412 `precondition_failed`.
- Job states: `queued`, `running`, `done`, `failed`, `cancelled`, `timeout`. The last 256 finished jobs are kept.

v0.1 commands. Args marked ? are optional. `needs`: run = a run exists, body = the player has a body, title = the title screen is up.

Names: the `name` of `harness.mark` and `capture.save`, and the `as` of `spawn` and `state.sample`, must match `^[a-z0-9][a-z0-9-]{0,39}$`. Anything else gets 400 `invalid_request`.

| command | needs | args | result |
|---|---|---|---|
| `game.status` | | | scene, stage, run, body, paused, timeScale, input owner, autopilot, `lastProjectile` (the last watched projectile's position) |
| `console.run` | | `line` | `{lines:[...]}`, the console output it caused. The console filter applies to every source: a vanilla command or ConVar passes only if it is on the vanilla allow list (one on neither the allow nor the deny list is denied as unclassified), a mod command passes only if allow-listed (DebugToolkit's vetted set plus `consoleAllow`), and every `sv_*` ConVar is denied. Mod ConVars built from RoR2's ConVar classes count as vanilla, because the filter decides by the ConVar type's assembly. So they are denied as unclassified, and `consoleAllow` can't enable them; set mod values with `config.set` instead. A block answers 403 and emits `harness.console_blocked` |
| `events.watch` | | `projectiles?[prefab names], states?[state type names]` | what is watched; unknown names fail |
| `harness.mark` | | `name` | `{seq, frame, t}`; emits `harness.mark`, which log and series checks use as an `after:` window start |
| `run.start` | title | `survivor, seed, stage, pod?(default false), difficulty?(short name such as Easy), loadout?{slot:skill def name}, artifacts?[...], rules?{name:choice}, level?(L0/L1), god?(off/master/buddha)` | the manifest (section 7). Before it answers it waits, up to 20 s, until the player's body has spawned in (until then the game reads no input) and the frames are steady; the manifest's `ready` says whether both came. Every run starts from the profile's first loadout, so skills picked for one run aren't in the next |
| `run.end` | | | back to the title in the same game: `{left, stage, seconds, settingsRestored:[...], settingsStuck:[...], unlocks}`. It stops the autopilot and every other job, lets go of all input, leaves through the game's own `disconnect`, waits up to 60 s for the title, and puts back what a run was given: time scale 1, the director, god mode, spawn groups, `events.watch` and each plugin setting changed since `run.start` (named in `settingsRestored`; `settingsStuck` names those that changed again). After it, `run.start` works again in the same game. At the title it answers at once, so it is safe to ask twice. It can't see settings a mod keeps outside its BepInEx config, or toggles inside the mod |
| `state.get` | | `sections?[...], detail?(brief/full)` | the snapshot (section 8) |
| `state.sample` | run | `targets(player/enemies/allies/body names/group names), fields[hp, hpFrac, shield, barrier, pos, alive, velocity, buffs, buffs.<BuffDef name>], everyS(min 0.05), forS, as?` | `{series:{"<target>":{"<BodyName>#<netId>":{"<field>":[[t,v],...]}}}}`: one series per entity, with `t` on the event clock so samples line up with `harness.mark`; a member that dies keeps its series plus one `alive=false` point. Also written to trace.jsonl |
| `state.wait` | run | a condition: the keys of the act step `wait_for` without `event` (section 4.1) | waits until it's true: `{who, met, living, waitedS, frame, t}`. It fails with `timeout`, saying what was still missing; with `optional` it answers `met: false` and `notMet` instead. A condition that is already true answers at once |
| `input.set` | body | `move?{x,y}\|{world:[x,y,z]}, hold?[btn], release?[btn], tap?[btn], look?{...}, ttlMs?` | the input state |
| `input.release` | | | `{}` (all buttons up, move 0, look off, owner Human) |
| `look.at` | body | `target?(enemy/pickup/interactable/body name/"teleporter"/"<group>.center"), point?[x,y,z], yaw?, pitch?, track?(bool)` | the camera's yaw and pitch, the error to target, and `settled`. It answers once the aim is on the target (a moving target may be one frame's movement off), or with `settled: false` when the aim stops getting closer, 1.5 s at most. While `time.scale` is 0, it answers 412 `precondition_failed` "time is paused" |
| `act` | body | `steps:[...]` (section 4.1) | per-step results |
| `items.give` | run | `item, count?, to?(player)` | counts after (effective and permanent) |
| `items.remove` | run | `item, count?` | counts after |
| `equipment.give` | run | `equipment` | `{equipment}` |
| `money.set` | run | `amount` | `{money}` |
| `level.set` | run | `level` | `{level}` |
| `spawn` | run | `master, count?, at?[x,y,z] \| distance?+bearing? \| around?(last_projectile\|[x,y,z])+distance?, spread?, team?(default Monster), elite?, braindead?, god?, as?(group name)` | `[{name, netId, position}]`; positions snapped to the ground; `as` names the group for `state.sample` and `look.at` |
| `enemies.kill_all` | run | `force?` | `{killed, left}`, counted a frame later: a body in god mode stays (`left`) unless `force` is true |
| `director.set` | run | `combat?(on/off), interactables?(on/off)` | the director state |
| `player.god` | body | `mode(off/master/buddha)` | `{mode}` |
| `player.respawn` | run | `at?[x,y,z], yaw?, wait_ready?(default true)` | the new body's position and `ready`; event `player.respawned`. It answers once the new body has spawned in (about 1.5 s); with `wait_ready: false` it answers at once. Uses `CharacterMaster.Respawn` at the current (or given) position with a fixed yaw; the old body is destroyed |
| `player.teleport` | body | `to[x,y,z] \| target, yaw?` | position (`TeleportHelper.TeleportBody`) |
| `skills.ready` | body | `skill(primary..special), wait_s?` | `{ready, stock, cooldown, notReady?}`; waits until the skill has a stock and the body has spawned in, because the game drops a press before that |
| `stage.set` | run | `scene` | `{scene, ready, notReady?}`, once the new stage has started and the player's new body has spawned in; event `stage.start` |
| `time.scale` | run | `value(0..4; 0 pauses)` | `{timeScale}`. `run.end` sets it back to 1, and so does a lapsed lease unless the game is paused |
| `config.get` / `config.set` | | `file\|guid, section, key, value?` | `{value, appliesAt: "now"\|"restart"}`. `file` must resolve (realpath) to a `.cfg` file inside this lab profile's `BepInEx\config\`, and `guid` must be a loaded plugin; anything else gets 400 `invalid_request` |
| `capture.save` | | `name, size?, hud?(default false)` | `{path, frame, gameTime, hud}`; the file is `runDir\frames\<HHMMSS>-<name>.jpg`, and a path that doesn't resolve inside `runDir\frames\` gets 400 `invalid_request` |
| `autopilot.start` | body | `until?{stage\|seconds\|event}, goals?[...], seed?` | job; progress and result `{goal, stage, kills, items, purchases, stucks, goalChanges, seconds, money}`, the result also `ended` (`done`, `stopped`, or `run over` when the run ended under it). `until.stage` N ends when stage N has started. A second start is a `conflict`. `goals` and `seed` are accepted and not used yet |
| `autopilot.stop` | | | `{running, goal, since, summary, stopping}`; the start job then ends with its summary |
| `autopilot.status` | | | `{running, goal, since, summary}` |
| `debug.hang` | | `s(1..120)` | lab self-test only (`selftest` in the session): blocks the main thread for `s` seconds, to prove `/v1/quit` and the orphan exit work during a hang |
| `debug.app_quit` | | | lab self-test only: calls `Application.Quit()`, which the `wantsToQuit` handler turns into LabExit `quit-intercepted` |

### 4.1 `act` steps

One step is one object. A step that waits fails if its deadline passes, and every step releases what it holds when the job ends. `within_m` and `timeout_s` sit at step level and are valid only on `move_to` and `interact`. `within_m` defaults to 2 and `timeout_s` to 120, in real seconds; the bridge adds each walk step's time to the `act` call's deadline, so a long walk ends with its own stuck, path or timeout error. Both must be positive when given. An unknown kind or field fails with `invalid_request` and the step's index.

| step | meaning |
|---|---|
| `{"hold": "primary", "for_s": 1.5}` | hold a button for a time (omit `for_s` to keep holding) |
| `{"tap": "special"}` | one press the game sees, then release |
| `{"release": "primary"}` / `{"release": "all"}` | release a button, or all of them |
| `{"move": {"x": 0, "y": 1}, "for_s": 2}` | camera-relative move; x = right, y = forward |
| `{"move_to": {"point": [x,y,z]}, "within_m": 2, "timeout_s": 20}` / `{"move_to": {"target": "nearest_pickup"}}` | walk there by the node graph; targets as for `interact` |
| `{"look": {"target": "enemy"}}` / `{"look": {"target": "group-a.center"}}` / `{"look": {"yaw": 90, "pitch": 10}}` | aim; see `look.at` |
| `{"interact": {"target": "nearest_chest"}, "timeout_s": 10}` | walk up to it, check it's the interactable in focus, tap interact. Targets: `nearest_chest` (the nearest chest that costs money and that the player can afford), `nearest_pickup`, `teleporter`, or an interactable's object name. It fails with `timeout` when stuck or out of time, and with `precondition_failed` (listing what is within 50 m) when the target isn't there |
| `{"choose": {"index": 0}}` | pick from an open choice (command essence, void potential) |
| `{"wait": {"s": 1.0}}` / `{"wait": {"frames": 3}}` / `{"wait": {"ticks": 5}}` | wait |
| `{"wait_for": {"event": "projectile.spawned", "match": {"prefab": "TreebotFlower2"}, "timeout_s": 3}}` | wait for an event (only watched prefabs and states raise one; see `events.watch`) |
| `{"wait_for": {"riding": true, "for_s": 0.5}}` / `{"wait_for": {"who": "group-a", "count": 0, "timeout_s": 8}}` | wait until a condition is true (below) |
| `{"key_item_cycle": 1}` / `{"key_item_cycle": -1}` | move the key-item axis (action 47) to the next or previous key item for one frame; both of the game's axis reads in that frame see it |

**Conditions.** `wait_for` without `event` waits for the state of one or more bodies. All conditions given must be true at once.
- `who` is `player` (the default), `enemies`, `allies`, a spawn group or a body name. Every living body in it must meet the conditions, or one of them with `any: true`.
- `alive`, `ready` (spawned in, so the game reads its input), `riding` (in a vehicle seat), `grounded`, `still` (under 0.5 m/s) and `vulnerable` (no god mode, no spawn protection, not immune) take true or false.
- `count: N` is the number of living bodies; `count: 0` waits for a group to be gone.
- `can_cast: <slot>` is true when a press of that button would start the skill now. `buff` and `no_buff` take a BuffDef name. `hp_below` and `hp_above` take a share of full health from 0 to 1. `near: {to: <target or [x,y,z]>, m: 12}` is the distance from the body's centre.
- `for_s` is how long it must stay true without a break, in game time. A body that was just moved can stand still for one frame before it goes on, so give `still` a `for_s` of 0.5.
- `timeout_s` (default 30) is in real seconds. When it passes, the step fails and says what was still missing; with `optional: true` the list goes on.

Buttons (the 10 the game reads in `PollInputToButtonBuffers`): `primary, secondary, utility, special, jump, sprint, interact, equipment, ping, key_item`. `key_item` activates the key item. There is no `info` button.

## 5. Events

```json
{ "seq": 812, "t": 134.552, "wall": "2026-12-08T23:16:40.101-05:00", "frame": 8051, "gt": 41.3, "kind": "character.death", "data": { } }
```
`t` is realtime since game start, and `gt` is the run stopwatch (null outside a run). The ring holds 8,192 events. If events after `after` were overwritten, `dropped` counts them. Every event is also appended to `runs\<id>\events.jsonl`.

v0.1 kinds:
- **Run and stage**: `run.start`, `run.end`, `run.gameover`, `stage.start`, `stage.complete`, `scene.changed`, `pause.changed`.
- **Combat**: `character.death` (victim, killer, team, damage type), `damage.player` (one hit at least 20% of the player's health), `damage.summary` (every second while the player deals or takes damage).
- **Items and interactions**: `item.pickup`, `inventory.changed` (diff), `purchase`, `interact {object, id, player}`, `equipment.used`. `id` is the used object's instance id; the act `interact` step accepts only an `interact` event by the player on its own target. The autopilot's `kills` count the deaths of enemies (team Monster, Lunar or Void), not the player's, an ally's or a drone's.
- **Buffs**: `buff.added`, `buff.removed` (player only, by catalog name such as `bdEntangle`; other bodies' buffs come from `state.sample`).
- **Teleporter and boss**: `teleporter.state {state, charge}` (state: idle/charging/charged/finished), `boss.start`, `boss.defeated`.
- **Player**: `player.levelup`, `player.respawned`.
- **Watched only** (see `events.watch`; vanilla has no such events, so they come from postfixes on `ProjectileController.Start` and `EntityStateMachine.SetState`): `projectile.spawned {prefab, position, owner}` and `state.entered {machine, state, entity, position}`.
- **Chat**: `chat`.
- **Input and autopilot**: `input.owner {owner}` (Human/Claude/Autopilot), `autopilot.goal {goal}` (Wait, Retreat, Fight, Pickup, Loot, SaveUp, GoToTeleporter, StartTeleporter, HoldZone, Leave, Wander; SaveUp is waiting by a closed chest for the money to open it: only below level 3, and in the first 150 s of a stage), `autopilot.loot {target, name, dist, how, detour}` each time it sets out for another chest: `target` is the chest's id, `dist` the metres to it, `how` says how that was read (`careful` or `bold` for a path, `line` for a straight line, when no path leads there or the stage has no ground graph to measure on), and `detour` is how many metres longer the way to the teleporter is through that chest: 0 for a chest that lies on the way, null when it wasn't measured. `autopilot.fetch {target, name, dist, how, item}` each time it sets out for another dropped item, with the same meaning (`how` is `line` when no path to it was found and it walks straight at it; `item` is the game's internal name of the pickup, such as `ItemIndex.Mushroom`). It only sets out for a pickup the game gives on touch: not a lunar coin, an item whose tier asks first, a lunar equipment, or an equipment when every slot is taken. One of those within its reach gets `autopilot.skip {target, item, why: "needs the interact button"}`, once per pickup and stage, `autopilot.drop {target, why}` when it stops fetching an item that is still in sight (`why`: `too far`, `no path`, `needs the interact button`). `autopilot.stuck {goal, target, id?, why?}` when it gives up on a target for a while; with a `why` (`out of patience`: half a minute without getting closer; `out of time`: an item has had all the seconds one item gets) `target` is the name and `id` tells two things of one name apart. The walker's own give-ups carry the id in `target`, a `why` of `stuck`, `no path` or `there, not taken` (it stood at the target for 4 s and got nothing), and `pos` and `next`: where it stood and the point it was heading for. `stuck` and `no path` come after four windows of 1.5 s without a metre of level ground; a hop on the spot doesn't count as moving. A stuck window with a path in hand, either give-up, and `no closer in 30 s` each make the walker start over with a new path-finder agent: the game's path follower keeps its place on a new path that shares a stretch with the old one, which after a fall can be a stretch far overhead. For the teleporter it is `autopilot.stuck {goal, target: "teleporter", pos, next, why: "no closer in 30 s", dist, pathLeft, heightGap, navAgent, reachable}`: `pathLeft` is the walking distance left in metres, null when there is no path, and the teleporter is never given up on. `autopilot.fall {goal, from, pos, move, vel, jumped, dodged, dodgedInAir, sawEdge, airS, zone?}` once each time it drops 8 m below where it last stood: `from` is that place, `goal` and `move` what it was doing when it left the ground (`walk`, or the fight step: `toZone`, or `in`/`out`/`hold` with `+strafe`), `vel` its velocity then, `jumped` whether the fight mover had tapped jump in the half second before, `dodged` whether it used the utility skill in the 1.5 s before, `dodgedInAir` whether it used it after leaving the ground, `sawEdge` whether the fight mover's last plan had seen a ledge ahead (it then neither jumps nor dodges). `autopilot.where {pos, goal, hp, zone?, reachable?, bold?, pathLeft?}` every 10 s: where it stands, and while it walks whether the path finder has a path, whether it is on a bold (higher jump) plan, and how many metres of path are left. While the teleporter charges, `zone` is its distance to the middle of the zone over the zone's radius (over 1 is outside): it fights only inside 0.9, and once it is past that or outside it walks back until it is inside 0.5. When no way to the middle is found it fights where it stands.
- **Harness**: `harness.ready` (readiness turned true), `harness.startup_unfinished {steps, logbook, waitedS}` (the start went on before the game's last start-up steps were done; false names the one that was missing), `harness.mark`, `harness.guard_blocked {what, firstPlugin?, key?, files?}`, `harness.console_blocked`, `harness.stall` (the watchdog marked a stall), `harness.lease_expired`, `harness.cursor_released {rect}` (the plugin freed a cursor clip the game held while it may not hold one), `harness.exit` (written during LabExit's flush, with the reason).
  - `harness.guard_blocked` comes from the plugin layers' skips: a lobby or invite member, with the stack's first plugin, or `OutputBadFileResults`, with the bad files' names in `files`. Each skip of the three `PlayerPrefs` setters emits it too, as `{what, key, firstPlugin}`: `what` is `PlayerPrefs.SetInt`, `PlayerPrefs.SetFloat` or `PlayerPrefs.SetString`, `key` is the key it would have set, and `firstPlugin` is the stack's first plugin, as for a lobby skip. The guard's own Cecil stubs raise no events; they show only in hello's `guard` object.
  - Focus and cursor observations (`focus_stolen`, `cursor_clipped`, and the watcher's own `cursor_released {rect, afterExit}` and `cursor_clip_other {rect}` for a clip another app set) are the bridge watcher's. They go to `watch.jsonl`, not to this stream.
- **Start-up marks**: `boot.mark {name}`, for the moments of a start that no file of the run has. `loaded`: the game says loading is finished. `late-steps`: the start-up steps it runs after that are done. `logbook`: its logbook is built. `title-asked`: RunPilot asks for the title scene (not in the game's own start, which also has no `late-steps`: nothing watches them there). `title`: the title is up. `assets`: the assets the late steps asked for are in. Each comes once, on the first frame that sees it, and only if it happened: there is no `late-steps` when one of those steps threw, which ends the rest, and no `assets` when the wait for them was given up. Every `run.start` tells its own: `run` (it began), `host` (it sends the host command), `lobby` (the single-player lobby stands), `pregame` (everything is set, and the run is told to start), `stage` (the stage runs and the player's body stands) and `player` (the player can act; not told when the answer says `ready: false`). A mark that can't be read or written is left out; it never fails a start.
- **Logs**: `log.new_error` (the first time an error or exception signature appears), `log.error_loop` (20 or more of one signature in 5 s), `log.storm` (500 or more lines in 5 s).

### 5.1 The line each launch leaves

When a run is collected, the bridge adds one line to the lab's `boots.jsonl`, which outlives the run folders. `rp boots` reads it.

```json
{ "run": "20261213-020102-smoke", "profile": "smoke", "created": "2026-12-13T02:01:02.114-05:00", "build": "0.2.0+1a2b3c4d", "plugins": 3, "start": null, "missing": [],
  "at": { "process": 1.9, "claim": 4.3, "guard": 9.8, "hello": 16.2, "loaded": 38.1, "late-steps": 38.6, "logbook": 38.7, "title-asked": 38.7, "title": 39.9, "assets": 40.6, "ready": 41.2,
          "run": 60.0, "host": 60.2, "lobby": 63.6, "pregame": 64.9, "stage": 66.4, "player": 68.0 },
  "gap": { "s": 0.8, "next": "RunPilot: RunPilot: armed; listening on 127.0.0.1:17630" }, "cpu": 34 }
```
- `at` is in seconds since the Steam command (`created` in `run.json`). `process` is when Windows made the game's process. `claim` and `hello` are the creation times of `guard.json` and `hello.json`, and `guard` is the last change of `guard.json`: both files are created once and then replaced with `File.Replace`, which keeps the creation time. The others are the marks above and `harness.ready`; from `run` on they belong to the game's first `run.start` that got as far as the host command.
- `gap` is the longest silence between two log lines before `RunPilot: armed`. `next` is the line that ended it: the log's source, then the first line of the text, redacted and cut to 160 characters. It is null when nothing could redact it.
- `cpu` is how much of the PC's processor time was in use from the Steam command to ready, in percent; for a start that never got ready, to its end.
- `build` is the plugin's version and the first 8 characters of its DLL's SHA-256.
- `start` is what `session.json` asked for, and `missing` names the shortcuts this game build had no place for. Medians and warnings only compare launches of one profile with the same `start`.
- What the run's files don't tell is null, or missing from `at`: runs from before the marks, crashed ones, and ones that never got ready leave a line too.

## 6. Logs

```json
{ "seq": 3310, "t": 140.002, "frame": 8390, "level": "error", "source": "Unity Log", "plugin": "com.DestroyedClone.AncientScepter", "sig": "9f2c1a07", "text": "NullReferenceException: Object reference not set to an instance of an object", "stack": "AncientScepter.TreebotFlower2_2.On_TreebotFlower2RootPulse ...", "repeat": 1 }
```
- **A record is the whole entry**: its first line in `text` and its `Stack trace:` block in `stack` (BepInEx adds the block only for exceptions). A mod's method name often appears only in `stack`, so text matchers search `text` and `stack` together.
- **level**: `fatal|error|warning|message|info|debug`. Unity exceptions map to `error`, with `exception: true`.
- **plugin**: the GUID of the plugin whose assembly holds the first non-game, non-framework stack frame. It is null when there is none.
- **sig**: FNV-1a 32-bit (hex) over level, source, the first line with numbers, hex ids and GUIDs normalized, and the top 3 stack frames without offsets.
- **Limits**: `text` is capped at 2,000 characters and `stack` at 4,000.
- **Files**: every record is appended to `runs\<id>\logs.jsonl`. The startup lines logged before RunPilot loaded are read back from `LogOutput.log` and flagged `startup: true`.
- **summary**: `{bySig:[{sig, level, plugin, count, first, last, text}], counts:{level:n}}`.

## 7. Manifest (run.start result)

```json
{
  "runId": "...", "level": "L1", "seed": 4242, "runSeedRead": 4242,
  "game": { "version": "1.5.1", "buildId": "26929763", "unity": "2021.3.45f2" },
  "profile": { "name": "ancientscepter", "pluginsHash": "sha256 of sorted guid@version lines" },
  "plugins": [ "com.DestroyedClone.AncientScepter@1.1.38", "..." ],
  "survivor": "TreebotBody", "loadout": { "special": "TreebotBodyFireFlower2" },
  "stage": "golemplains", "difficulty": "Easy", "artifacts": [], "rules": { "...": "..." },
  "director": { "combat": "off", "interactables": "off" }, "god": "master",
  "applied": [ { "what": "seed", "want": 4242, "got": 4242, "ok": true } ]
}
```
Every `applied` row has to be `ok`, or `run.start` fails with `precondition_failed` and the rows. `ready` is true when the player's body had spawned in and the frames were steady before the answer; otherwise `notReady` says what was missing after 20 s. Neither counts when two manifests are compared. `unlocks` is how many unlocks the test profile held: a run that starts after another one unlocked something can find other items in its chests.

## 8. State snapshot

`state.get` returns `{meta, scene, run, player, teleporter, holdouts, enemies, allies, interactables, pickups, objectives, chat, perf, logs}`, or the requested sections (`enemies` is every living body on team Monster, Lunar or Void, here and in `state.sample`):
- **detail**: brief stays under 2 KB, full under 12 KB.
- **ids** are catalog names, such as `ItemIndex` names, `BodyCatalog` names and `BuffDef` names.
- **positions** are `[x,y,z]` rounded to 0.01. Distances and bearings are from the player (bearing 0 = camera forward, clockwise in degrees).
- **errors**: a section that throws becomes `{"error": "..."}` and the others still answer.

## 9. Leases

- **Session lease**: there is one, and one bridge process holds it at a time. The holder renews it every 2 s; its TTL is `leaseTtlMs`.
  - `rp launch` acquires it after hello. `rp call`, `rp stop` and the MCP server each attach to the live run and take the lease for their own lifetime. Attaching (`launcher.attach`) re-opens the game by handle after matching its image path, creation time and command-line run id, checks that the game's PID owns the listener on the port, and then acquires. `rp status`, `rp events` and `rp logs` only read, so they attach without the lease.
  - A lease ends when its holder exits. A holder that exits cleanly releases it; one that dies stops renewing, and its lease lapses after `leaseTtlMs`. A released or lapsed lease can be acquired again. While another holder's lease is live, acquire gets 409 `conflict`.
  - A job that drives input (`act`, `autopilot.start`) ends `cancelled` once the lease it was called under is released or lapses. Input set by `input.set` lasts until its `ttlMs` (default 3000 ms). If the lease lapses, the plugin also releases all input at once, sets a changed time scale back to 1 (a pause stays), stops the autopilot, sets the input owner to Human and emits `harness.lease_expired`.
  - **Held run**: when `rp stop` finds changed Steam files, it releases input, pauses the game (`time.scale 0`) and leaves it running for Mentalize's decision. It writes `held.json` (with the lease id) into the run folder and exits without releasing the lease. The bridge's watcher then renews that lease every 2 s, so the orphan exit doesn't end the paused game. Acquiring the lease gets 409 while the run is held; requests that need no lease still answer. Only `rp stop <run> --yes` ends a held run: it attaches without taking the lease and quits with the lease id from `held.json`. `--yes` answers a hold and nothing else: on a run that isn't held the Steam check still runs first, and a change holds the run (unpaused and with no lease id, since `--yes` takes no lease) until `--yes` is given again. Before it asks the game to quit, `rp stop` writes `stopping.json`, so the watcher can tell a game `rp stop` is ending from a crash. For a run that already ended by itself, `rp stop` and `rp status` print its save check from `stop.json`, and the result of the check made after Steam settled (`diffAfterSettle`); `rp launch` first says so when that later check found a change. Collecting a run removes its `held.json` once the game is gone (its record moves to `stop.json` as `heldWhenEnded`, without the lease id), so a hold whose watcher died doesn't block later launches; `rp stop` warns when it holds a run that no watcher is keeping.
- **Orphan exit**: if no authenticated request other than hello or health arrives for `orphanExitMinutes`, the watchdog thread ends the game through LabExit (reason `orphan`), even if the main thread hangs.
- **Read-only calls** (hello, health, `GET /v1/commands`, `GET /v1/jobs/{id}`, events, logs, capture, and every command whose `mutates` is false) don't need the lease. Mutating commands, job cancel and `/v1/quit` do (section 4).
