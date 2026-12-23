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

The bridge's watcher ends a game whose `guard.json` doesn't name its PID and show `finished: true` in time. The launcher owns that deadline: BepInEx must rewrite the lab profile's `BepInEx\LogOutput.log` within a base deadline of the process start (one launcher constant, tuned in LIVE A), and then `guard.json` must show `finished: true`. The base deadline is 30 s. It is 120 s while the log names the guard's patcher but doesn't show `Preloader finished` yet, because BepInEx is still patching then and no game code runs. While the log shows `Starting HookGenerator` without `Done.`, the wait extends up to 600 s. Once `Done.` shows, the guard gets the deadline that holds then (30 s, or 120 s while BepInEx is still patching) again, counted from the moment the watcher saw it: the guard still has to patch and finish after HookGenerator. A log that shows `Preloader finished` while `guard.json` isn't finished ends the game at once, whatever the time, because the game's own code runs from there on.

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

`lobby` means a lobby or a multiplayer session started, or its state couldn't be read; `LogOutput.log` says which.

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
| conflict | 409 | the session lease: someone else holds it, the call named a lapsed one, or none (`data.needsLease`, section 4) |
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
| GET | `/v1/capture?size=s|m|l&q=1..100&hud=0|1` | JPEG bytes, HUD hidden unless `hud=1`; headers `X-Frame`, `X-Game-Time`, `X-Capture-Path` (always `sync`; older builds also had `async`), `X-Brightness` (the picture's mean, 0 black to 255), `X-Fade` (how much of the game's fade to black lies over it: 0 is none, 1 and more is black; empty in the game's first seconds) and `X-Main-Ms`, how long the game's main thread worked on the picture. It shows the frame as it is and never waits for a fade |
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
            "window_mode": "Window", "resolution": "1280x720x60", "fps_max": "60", "vsync_count": "0" },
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
- loading has finished, and so have the game's last start-up steps, which run after it (asset references, the logbook); after 10 s without them it goes on. `harness.startup_unfinished` names what was missing: `steps` is false when they weren't done in time, or when one threw, because the game never runs the ones after it. The assets those steps asked for through `LegacyResourcesAPI` are in too, or the number still loading hasn't fallen for 2 s (a load with a bad key never ends), or they have had 10 s. At that limit the rest are still loading although `ready` is true, and no event says so. The seconds are counted in frames, at most 0.1 s for each, so on a slow PC they last longer. A load made straight through Addressables isn't counted, so a prefab that only such a load brings can still be missing for a moment. A start without `logbook` or `assets` doesn't wait for those. The game's own start (`start: "game"`) waits for both, because `ready` has to mean the same there; nothing watches the late steps then, so they count as done 120 frames after loading, when the game runs at least one a frame and has 42;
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
- The bridge logs its calls in `runs\<id>\calls.jsonl`, one line each once the call is over: `{wall, by, command, args, ms, ok: true}`, or `error: <kind>` for `ok`, or `job: <id>` for a job nobody waited for. `args` holds the names of the arguments and never a value, and what isn't spelled like a name is `?`. `by` is `rp`, `mcp`, or where a scenario was: `<scenario>/<variant>`, followed by `/<phase>/<step>` for a step's own calls. `rp do` is `do/<step>`. A call that was sent again under its `requestId` is one line with `tries`. A line that can't be written is dropped and fails nothing.
- A command that `mutates` needs the current `leaseId`, and so do `POST /v1/jobs/{id}/cancel` and `POST /v1/quit`. A missing or stale one gets 409 `conflict`. The lease belongs to the one bridge process that holds it (section 9).
- A call that names no lease and needs one is refused before its arguments are read and before a job exists, with `data: {needsLease: true}`. So a caller that doesn't know whether a command changes anything sends it without the lease first, and on that flag takes the lease and sends it again: `rp call` does, under one `requestId`. `endsWithLease: true` beside it says that the job goes on only while the lease lives (`act`, `autopilot.start`), so its caller has to stay.
- Every mutating command also needs `RoR2Application.isInSinglePlayer` once a lobby or run exists. Otherwise it gets 412 `precondition_failed`.
- Job states: `queued`, `running`, `done`, `failed`, `cancelled`, `timeout`. The last 256 finished jobs are kept.

v0.1 commands. Args marked ? are optional. `needs`: run = a run exists, body = the player has a body, title = the title screen is up.

Names: the `name` of `harness.mark` and `capture.save`, and the `as` of `spawn`, `state.sample` and the methods of `calls.watch`, must match `^[a-z0-9][a-z0-9-]{0,39}$`. Anything else gets 400 `invalid_request`.

| command | needs | args | result |
|---|---|---|---|
| `game.status` | | | scene, stage, run, body, paused, timeScale, input owner, autopilot, `lastProjectile` (the last watched projectile's position) |
| `console.run` | | `line` | `{lines:[...]}`, the console output it caused. The console filter applies to every source: a vanilla command or ConVar passes only if it is on the vanilla allow list (one on neither the allow nor the deny list is denied as unclassified), a mod command passes only if allow-listed (DebugToolkit's vetted set plus `consoleAllow`), and every `sv_*` ConVar is denied. Mod ConVars built from RoR2's ConVar classes count as vanilla, because the filter decides by the ConVar type's assembly. So they are denied as unclassified, and `consoleAllow` can't enable them; set mod values with `config.set` instead. A block answers 403 and emits `harness.console_blocked` |
| `events.watch` | | `projectiles?[prefab names], states?[state type names]` | what is watched; unknown names fail |
| `harness.mark` | | `name` | `{seq, frame, t}`; emits `harness.mark`, which checks use as an `after:` or `before:` edge, then closes the open damage window and the open calls window, and opens the next ones under this name (section 5) |
| `combat.read` | | | `{open, closed:[...], dropped}`: the open damage window so far and the closed ones still in memory, oldest first (the newest 32, at most 256 KB of them); `dropped` counts the older ones, which are only in the event stream. Each is a window as `damage.window` writes it (section 5) |
| `calls.watch` | | `methods?[{as, type, method, params?}], presets?[sounds]` | counts the calls of up to 16 methods of the game or a mod, and the sounds the game asks for (section 4.2): `{methods:[{as, short, type, method, params}], sounds, failed:[{as, why}]}`. Each call replaces the whole set, and an empty list clears it |
| `calls.read` | | | `{open, closed:[...], dropped, on, off}`: the open calls window so far (null while nothing is counted) and the closed ones still in memory, as `combat.read` gives the damage ones. `on` says whether anything is counted, and `off` why not |
| `run.start` | title | `survivor, seed, stage, pod?(default false), difficulty?(short name such as Easy), loadout?{slot:skill def name}, artifacts?[...], rules?{name:choice}, level?(L0/L1), god?(off/master/buddha)` | the manifest (section 7). Before it answers it waits, up to 20 s, until the player's body has spawned in (until then the game reads no input; with `pod: true`, until the pod has landed, and the player stays in it until `interact` is pressed) and the frames are steady; the manifest's `ready` says whether both came. Every run starts from the profile's first loadout, so skills picked for one run aren't in the next |
| `run.end` | | | back to the title in the same game: `{left, stage, seconds, settingsRestored:[...], settingsStuck:[...], unlocks}`. It stops the autopilot and every other job, lets go of all input, leaves through the game's own `disconnect`, waits up to 60 s for the title, and puts back what a run was given: time scale 1, the director, god mode, spawn groups, `events.watch`, `calls.watch` and each setting of BepInEx or a plugin changed since `run.start` (named in `settingsRestored`; `settingsStuck` names those that changed again). Errors seen before it count as new again (`log.new_error`). After it, `run.start` works again in the same game. At the title it answers at once, so it is safe to ask twice. It can't see settings a mod keeps outside its BepInEx config, or toggles inside the mod |
| `state.get` | | `sections?[...], detail?(brief/full)` | the snapshot (section 8) |
| `state.sample` | run | `targets(player/enemies/allies/body names/group names), fields[hp, hpFrac, shield, barrier, pos, alive, velocity, buffs, buffs.<BuffDef name>], everyS(min 0.05), forS, as?` | `{series:{"<target>":{"<BodyName>#<netId>":{"<field>":[[t,v],...]}}}}`: one series per entity, with `t` on the event clock so samples line up with `harness.mark`; a member that dies or vanishes keeps its series plus one `alive=false` point. With more than 50,000 points the answer has `truncated: true` and only the first of them. All of them are written to trace.jsonl |
| `state.wait` | run | a condition: the keys of the act step `wait_for` without `event` (section 4.1) | waits until it's true: `{who, met, living, waitedS, frame, t}`. It fails with `timeout`, saying what was still missing; with `optional` it answers `met: false` and `notMet` instead. A condition that is already true answers at once |
| `state.peek` | | `of, path` | one field, public or private, read without running any code of the game or of a mod (section 4.3): `{t, entity?, type, value, fields?, count?, gone?, truncated?}`, or `why` and no `value`. For several bodies it is `{t, rows:[...], count}` |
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
| `director.set` | run | `combat?(on/off), interactables?(on/off), charge?(full/after_boss)` | the director state `{combat, interactables, charge, gate, stopwatch, gated, swept}`. `charge` says what ends a teleporter's charge: `full` is the game's own (the whole time in the zone, and the boss dead); with `after_boss` the zone is filled the moment the teleporter's own boss group is defeated, through the game's public method, as Prismatic Trials does it; event `teleporter.filled`. Another boss (a shrine's, a stage event's) fills nothing. With combat off the teleporter's boss group is empty and counts as defeated one second after the start, so the charge then ends there. Every run starts with `full` |
| `player.god` | body | `mode(off/master/buddha)` | `{mode}` |
| `player.respawn` | run | `at?[x,y,z], yaw?, wait_ready?(default true)` | the new body's position and `ready`; event `player.respawned`. It answers once the new body has spawned in (about 1.5 s); with `wait_ready: false` it answers at once. Uses `CharacterMaster.Respawn` at the current (or given) position with a fixed yaw; the old body is destroyed |
| `player.teleport` | body | `to[x,y,z] \| target, yaw?` | position (`TeleportHelper.TeleportBody`) |
| `skills.ready` | body | `skill(primary..special), wait_s?` | `{ready, stock, cooldown, notReady?}`; waits until the skill has a stock and the body has spawned in, because the game drops a press before that |
| `stage.set` | run | `scene` | `{scene, ready, notReady?}`, once the new stage has started and the player's new body has spawned in; event `stage.start`. It waits up to 120 s for the stage, 60 s for the body and 20 s until that can act, so give the call 230 s, as the bridge does when a step names no `timeout_s` |
| `time.scale` | run | `value(0..4; 0 pauses)` | `{timeScale}`. Emits `time.scale {value}`. `run.end` sets it back to 1, and so does a lapsed lease unless the game is paused |
| `stopwatch.set` | run | `seconds(0..86400)` | `{seconds, stopwatch(running/pinned/paused)}`: the run's clock, set through the game's own `Run.SetRunStopwatch`. The difficulty follows it from the next tick. A clock that level L1 pins stays pinned, at the new value. To start a test on a later stage with the difficulty a real round has there, set it (and level, items and money) before `stage.set`, because a stage starts with what the run has then |
| `config.get` / `config.set` | | `file\|guid, section, key, value?` | `{value, appliesAt: "now"\|"restart"}`. `file` must resolve (realpath) to a `.cfg` file inside this lab profile's `BepInEx\config\`, and `guid` must be a loaded plugin; anything else gets 400 `invalid_request` |
| `capture.save` | | `name, size?, hud?(default false)` | `{path, frame, gameTime, hud, capturePath, brightness, fade, waitedS, mainMs, bytes}`. It waits until at most 0.02 of the game's fade to black is left, 4 s of real time at most, because the screen is black for about 2 s after a scene change: `waitedS` is how long it waited and `fade` what was left (null in the game's first seconds). The other values are as in `/v1/capture`'s headers; the bridge calls a picture with a `brightness` under 3 black, and no evidence. It compares a picture only when its `fade` is a number of 0.02 at most, so an answer without one (null, or an older build's) is `no data`. The file is `runDir\frames\<HHMMSS>-<name>.jpg`, and a path that doesn't resolve inside `runDir\frames\` gets 400 `invalid_request` |
| `autopilot.start` | body | `until?{stage\|seconds\|event, match?}, loot?(full/near/none, default full), speed?(1..3)` | job; progress and result `{goal, stage, loot, speed, kills, items, purchases, stucks, goalChanges, seconds, money}`, the result also `ended` (`done`, `stopped`, or `run over` when the run ended under it) and `stages`: `[{stage, seconds, goals{goal: seconds}}]`, the game seconds it spent on each stage and on each goal there, the longest goal first. `until.stage` N ends when stage N has started. `until.match` goes with `event` and compares the event's fields as in `wait_for`: `{event: teleporter.state, match: {state: finished}}` ends when the stage is won, `{event: boss.defeated, match: {name: ...}}` at that boss. A second start is a `conflict`. A round that starts in the drop pod (`run.start` with `pod`) opens it first. `loot` says how much of the round goes into chests and dropped items. `near`: an item within 30 m, and a chest within 30 m of path or at most 100 m out of the way to the teleporter; no free first two minutes and no saving up. `none`: it walks past every chest and item (what it touches on the way it still gets). Less loot makes the boss harder, so pair it with `level.set` or `items.give`. With any of them no chest is walked to once the teleporter is started. `goals` and `seed`, which were taken and never used, are refused. Without a `speed` the round plays at the time scale the game has. A `speed`, 1 included, sets it for the length of the round, the way `time.scale` does, and puts 1 back when the round is over, however it ends. It does that wherever the game still has the round's speed: on its clock, and in its pause control, which keeps the scale from before the last pause and would bring it back when that pause ends or the run is left. Any other scale stays: a paused or held game stays paused (and goes on at 1 when its pause screen closes), and so does a scale set meanwhile. A paused game refuses a start with a `speed` (`conflict`). The result's `speed` is the time scale the round began at. `until.seconds` counts game seconds, so it passes faster at a higher speed; the job's deadline is real time. A round that gets nowhere any more ends early as a `timeout` error that says why, with the result so far in `data`: the game was paused for 60 real seconds by something other than `time.scale` 0; nothing moved forward for 300 game seconds (a chest, an item, a level, the teleporter, its boss or its charge, or a way to the teleporter shorter than ever on the stage; a kill alone doesn't count); or the teleporter wasn't started after 900 game seconds on a stage. With `until.seconds` only the pause ends it early |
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
- `alive`, `ready` (spawned in, so the game reads its input; in a drop pod, landed, so `interact` opens it), `riding` (in a vehicle seat), `grounded`, `still` (under 0.5 m/s) and `vulnerable` (no god mode, no spawn protection, not immune) take true or false.
- `count: N` is the number of living bodies; `count: 0` waits for a group to be gone.
- `can_cast: <slot>` is true when a press of that button would start the skill now. That takes a state of the body that reads the button, so it is false in a roll, a seat or a stun. `buff` and `no_buff` take a BuffDef name. `hp_below` and `hp_above` take a share of full health from 0 to 1. `near: {to: <target>, m: 12}` is the distance from the body's centre. `to` takes what `who` takes (the nearest living one of them), `teleporter`, `pickup`, `interactable`, `enemy`, `<group>.center` or `[x, y, z]`. A target that isn't there yet, or is gone, is looked up again each frame.
- `for_s` is how long it must stay true without a break, in game time. A body that was just moved can stand still for one frame before it goes on, so give `still` a `for_s` of 0.5.
- `timeout_s` (default 30) is in real seconds. When it passes, the step fails and says what was still missing; with `optional: true` the list goes on.

Buttons (the 10 the game reads in `PollInputToButtonBuffers`): `primary, secondary, utility, special, jump, sprint, interact, equipment, ping, key_item`. `key_item` activates the key item. There is no `info` button.

### 4.2 `calls.watch`

```json
{ "methods": [ { "as": "barrage", "type": "EntityStates.Commando.CommandoWeapon.FireBarrage", "method": "OnEnter" } ], "presets": [ "sounds" ] }
```
Each method gets a Harmony prefix that does nothing but count, under an id of its own. The counts go out as `calls.window` events (section 5). The watch ends with an empty list, at the run's end, and when a lease lapses; a lease that is released leaves it on.

- **Names**: `type` is the type's full name, with a `+` before a nested type (`Outer+Inner`). `method` is one that this type declares itself: an inherited one is counted on the type that declares it, for every type that shares it. A property is counted by its accessor (`get_Name`) and a constructor as `.ctor`. `params` are the full names of the parameters' types (`System.Int32`, `RoR2.DamageInfo`, `System.Int32&` for `ref` and `out`, `Outer/Inner`). Only a method with several overloads needs it, and the error then lists them.
- **What can't be counted** is in `failed` with the reason, while the other methods are watched: a method that isn't there, and one that is generic, abstract or extern, has no code, or is a static constructor. A method of a generic type is refused with its types filled in too, because the runtime can share its code between several of them. Arguments of the wrong shape get 400 and change nothing.
- **Off limits** are RunPilot and its guard, Harmony, MonoMod, BepInEx, .NET and Unity, and every type that has to do with saves, the user profile, the platform account (Steam, Epic) or signing in to a server. So no safety layer can be patched from here. A type that derives from one of those is off limits too.
- **What a count means**: how often the method's own code was entered.
  - `short: true` marks a method with less than 20 bytes of code, or one marked for inlining. The runtime may have copied it into a caller that was compiled before the watch (a virtual method into an override that calls its `base`), and such a call can't be seen. So set the watch at the title, before the run, and pick a longer method where there is one. The `calls` check takes such a count as a lower limit.
  - A MonoMod hook (`On.`) that answers without calling the original hides that call. A Harmony prefix that skips the original doesn't.
  - To patch a method the runtime compiles it, and that can run its type's static constructor earlier than the game would.
  - Harmony can't undo a patch completely: once the counter is off, the method runs a copy of its own code. Don't compare frame times with those of a game that had a watch.
- **`sounds`** counts the calls of every `AkSoundEngine.PostEvent` overload, where all the game's sounds go through. It says which sounds the game asked for, not which ones could be heard.

### 4.3 `state.peek`

```json
{ "of": "player", "path": "EntityStateMachine[Body].state" }
```
It looks at one thing in the game as it is now. The answer to this one has the body's state as its `type`, such as `EntityStates.GenericCharacterMain`, and the state's own numbers under `fields`.

- **`of`** is where the path starts: `player`, or several bodies by the names `state.sample` takes (`enemies`, `allies`, a spawn group, a body name), or a type by its full name, with a `+` before a nested type.
- **`path`** is names joined by dots, with at most 8 steps; a `[key]` is a step too.
  - On a body the first name is one of its components, by its type or a type it derives from. Where there are several, `[Body]` takes the one that carries that name (the `customName` of an `EntityStateMachine` or an `AISkillDriver`, the `skillName` of a `GenericSkill`, the `groupName` of a `HitBoxGroup`) and `[0]` the first one.
  - Any other name is a field of the value so far, its type's own or one of a type it derives from. On a type the first name is a static field.
  - `[2]` takes an item of an array or a `List`, counted from 0.
  - A game object or a Transform goes on with one of its components: `ModelLocator._modelTransform.CharacterModel.baseRendererInfos[0]`.
- **The answer**: `type` is the value's own type. `value` is a number, a flag, a text, an enum by its name, `[x, y, z]` for a vector or a color, or the first 20 items of a list, with the length in `count` (a list of bytes is told by its length alone, and `[0]` takes one of them). For any other object it is `{type, object}`: `object` is the name of an engine object, and the first 40 fields are in `fields`, also by the names of automatic properties. `gone: true` is an object that was destroyed.
- **Several bodies** answer in `rows`, one `{entity, type, value, ...}` for each, at most 20, with their number in `count`. `entity` is written as in `state.sample`.
- **No value**: then `why` has the reason, and there is no `value`: a null on the way, a name that nothing has (with the closest ones), several components and no key, or one of the next two points. An `of` that names nothing, or a path that isn't one, gets 400.
- **No code runs**: no property, method or static constructor of the game or of a mod. An automatic property (`{ get; set; }`) is read from the field behind it, and any other is `computed, not read`. A type whose static constructor hasn't run yet keeps its static fields to itself, because reading one would run it.
- **Off limits** is what `calls.watch` refuses (section 4.2), at every step of the path. Such a value is answered by its type alone, and a vector and the name of an engine object are the only things told of Unity's types.
- A number of 17 digits (an account's id), the run's token and the home folder are masked. In a row of bytes an id can't be told from anything else, so there is no `value` for one. A text holds 200 characters. `truncated` says that something was left out. An answer holds 12 KB, and `trimmed` counts what a list lost for that, as in `state.get`.

## 5. Events

```json
{ "seq": 812, "t": 134.552, "wall": "2026-12-08T23:16:40.101-05:00", "frame": 8051, "gt": 41.3, "kind": "character.death", "data": { } }
```
`t` is realtime since game start, and `gt` is the run stopwatch (null outside a run). The ring holds 8,192 events. If events after `after` were overwritten, `dropped` counts them. Every event is also appended to `runs\<id>\events.jsonl`; one that couldn't be written leaves a gap in `seq` there.

v0.1 kinds:
- **Run and stage**: `run.start`, `run.end`, `run.gameover`, `stage.start`, `stage.complete`, `scene.changed`, `pause.changed`, `time.scale {value}` (RunPilot set the time scale: the `time.scale` command, or an autopilot round with a `speed`).
- **Combat**: `character.death` (victim, killer, team, damage type), `damage.player` (one hit at least 20% of the player's health), `damage.summary` (every second while the player deals or takes damage).
- **Damage windows**: `damage.window {window, fromT, toT, rows, truncated, lost, god}`, every hit between two edges, added up. An edge is a `harness.mark`, or a run's start or end. It closes the open window, which goes out as one event, and opens the next one, named after the mark (`run.start` and `run.end` for a run's own edges, `game.start` for the first window). `fromT` and `toT` are on the event clock and windows follow each other without a gap: a mark's window starts at the `t` the mark answered. A window without hits is sent too, with `rows: []`. A crash loses only the open one, and `combat.read` shows that one while it is open. The bridge marks `variant-end` before it stops the game, so the last window of a finished variant is on record.
  - A row is `{attacker, byPlayer, victim, onPlayer, skill, inflictor, dot, crit, hits, dealt, raw, toHealth, min, max, proc, kills}`: one for each combination of the first eight, in the order their first hits came. `attacker` and `victim` are body names; `attacker` is null when no body dealt it, as with fall damage. `byPlayer`: the player dealt it, or something the player owns (a turret, a drone). `onPlayer`: the player took it. `skill` is the game's own tag: `Primary`, `Secondary`, `Utility`, `Special`, `Equipment`, `DOT`, `Hazard`, or `NoneSpecified`, which most item damage has. `inflictor` is the object that dealt it: a projectile's prefab, and for most other hits the attacker's own body, or null. `dot` is the dot's name, or null.
  - `raw` is what the attack asked for. `dealt` is what came of it after crits, item and buff bonuses and armour, so the two differ by more than the armour. `toHealth` is what the hit itself took from the health bar: it leaves out shield and barrier, on a killing hit it counts the overkill, and when a hit executes its victim (a frozen one, or an elite under the Guillotine's line) it leaves out the health that the game takes away after the hit. `min` and `max` are the smallest and the largest single hit (`dealt`), and `proc` is the sum of the proc coefficients. A number is null when a hit of infinite damage spoiled it. `kills` counts the hits that took the last of the health; a body in the game's Buddha mode, which stays at 1, isn't killed.
  - A window holds 500 rows. Hits that would need another one add up in a last row, `{other: true, hits, ...}`, and `truncated` is true. `lost` counts the hits RunPilot couldn't read (0 unless something is wrong; the log has the first one).
  - `god` lists the bodies that were in god mode at some time in the window, as `{body, player}`. The game raises no report for a hit on such a body, so there no row means nothing. To see hits on the player, use `buddha`.
- **Calls windows**: `calls.window {window, fromT, toT, methods, failed, sounds, truncated}`, while `calls.watch` counts something (section 4.2). They are cut at the same edges as the damage windows and have the same names. The first one is named `calls.watch` and starts when the counters are on. A new set, an empty one or a lapsed lease closes the open window, and the run's end closes the last one.
  - `methods`: every watched method as `{as, short, count, firstT, lastT, firstGt, lastGt}`, also with a count of 0. The times of the first and the last call are on the event clock (`T`) and the run's stopwatch (`Gt`), and null when there was none.
  - `failed`: the `{as, why}` of what isn't counted, so that a missing count is never taken for 0.
  - `sounds`: null without the preset, else every sound as `{name, id, count, firstT, lastT, firstGt, lastGt}`, in the order they first came. `id` is the sound engine's number for the name. `name` is null when the game asked by number and has no name for it. A window holds 300 different sounds; the others add up in a last row, `{other: true, count, ...}`, and `truncated` is true.
- **Items and interactions**: `item.pickup`, `inventory.changed` (diff), `purchase`, `interact {object, id, player}`, `equipment.used`. `id` is the used object's instance id; the act `interact` step accepts only an `interact` event by the player on its own target. The autopilot's `kills` count the deaths of enemies (team Monster, Lunar or Void), not the player's, an ally's or a drone's.
- **Buffs**: `buff.added`, `buff.removed` (player only, by catalog name such as `bdEntangle`; other bodies' buffs come from `state.sample`).
- **Teleporter and boss**: `teleporter.state {state, charge}` (state: idle/charging/charged/finished), `boss.start`, `boss.defeated` (any boss group, not only the teleporter's), `teleporter.filled {charge}` when `director.set charge: after_boss` filled the zone: `charge` (0 to 1) is how far it had got by itself.
- **Player**: `player.levelup`, `player.respawned`.
- **Watched only** (see `events.watch`; vanilla has no such events, so they come from postfixes on `ProjectileController.Start` and `EntityStateMachine.SetState`): `projectile.spawned {prefab, position, owner}` and `state.entered {machine, state, entity, position}`.
- **Chat**: `chat`.
- **Autopilot decisions**. `autopilot.roster {bodies}` lists the visible survivor body names when the pilot starts. `autopilot.goal` adds `why` on retreat (health, burst, Nova or Laser) and `hp`, `level` and `noGear` on Prepare and StartTeleporter. Prepare waits near an idle teleporter until ready or the preparation budget runs out. WaitForDrop gives a paid chest up to 4 s to open when safe. A nearby item gets priority for up to 14 s from payment. `autopilot.reward {why, seconds}` records the next player pickup, deadline, next purchase, teleporter activation or stage change. When available, `purchase.reward` and `autopilot.reward.expected` name the chest item. Only a matching pickup ends a known reward window. Timing alone cannot identify an unknown reward. The next goal after retreat carries `retreatSeconds`, `exitHp` and `retreatEnd` when observed. `autopilot.cover` records when the pilot starts or stops seeking cover and the visible danger at that moment.
- **Equipped skills**. `autopilot.style {style, band, near, far, source, secondary, special, utility}` records the movement policy on first sensing a body and when its equipped skills change. `near` and `far` are preferred distances in metres. `band` is Melee, Close, Ranged or Long. `source` is primary, survivor, game distance or fallback. Secondary and special may be Unknown. Utility is Evade, Engage, Defend or Manual.
- **Finding an unseen boss**. `autopilot.search {point}` records changes between None, LastSight and Center. Only when the meter is full and the boss squad is still alive, the pilot waits five seconds without visibility and can walk for up to eight seconds toward the spot where it last saw the boss from inside the zone. It alternates with the center. Enemy contact, recovery and returning to the zone take priority.
- **Nova warning**. A Vagrant in the normal visible enemy search can trigger a warning during ChargeMegaNova even when outside the teleporter squad. This does not mark it as a boss. FireMegaNova is already too late to react.
- **Nova shelter survey**. For tracked charges, `autopilot.novaImpact` also reports `probes` and `probeCells` for 16 directions on each of the 4, 7 and 10 m rings. This observation leaves steering untouched. `passing` counts endpoints that pass floor, distance, both sight lines, approach and ledge checks. `shelterCells` counts distinct passing positions after ground projection. Cells are 1 m cubes using floor coordinates, counted separately for each blast. `shortCells` (4 or 7 m) and `tenCells` can overlap. `withinWalk` counts shelter cells with at least one approach estimated within 1.2 s. `beforeImpact` also requires an estimated arrival by the recorded detonation. Estimates divide horizontal distance by speed at the probe. `unknownSpeed` counts passing probes excluded from timing because speed was unavailable. An estimate cannot show whether the pilot actually reached shelter or escaped damage.
- **Nova cover plans**. On a tracked blast, `autopilot.novaImpact.plans` lists selected routes in order. Each has a horizontal ring radius (`metres`), a count of movement observations (`samples`), and seconds from selection until the player centre first comes within 1.5 m of the target (`arrivalS`) or terrain first blocks the line from the saved threat point to the player centre (`blockedS`). The two times are independent. Sampling stops when the mover drops the route or the 1.2 s plan expires. A null time means the condition was never observed. Neither observation proves protection at impact.
- **Fire during a visible Nova**. On a tracked detonation with a visible warning, `autopilot.novaImpact` includes `primaryRequested` (the pilot held primary while aiming at this charging Vagrant), `outgoingReports` (positive damage reports from the player to this Vagrant) and `outgoingDamage` (sum rounded to two decimals). The interval runs from first sight of the charge up to the start of detonation. Reports can include earlier shots and other damage sources. Missing fields mean unknown. An interrupted charge produces no detonation row. Use combat samples and damage summaries separately for those warnings.
- **Vagrant detonation**. During autopilot, `autopilot.novaImpact` samples the living local player just before detonation and emits after the blast, including lethal hits. `radius` and `distance` are metres from the live blast origin, with distance measured to the player centre. `coreBlocked` tests terrain to that centre. `surfaceBlocked` tests the main hurt box surface when measurable. `plannedBlocked` uses the threat position at the last selected route and the player's centre at impact. These lines are diagnostics. Only `hit` reports the player's presence on the game's hit list. It is null unless exactly one matching list arrived (`blasts`). `reports` counts Special damage reports from this attacker and inflictor to this player during detonation. `damage` sums those reported amounts, including overkill, and stays null without reports. When `tracked` is true the observer saw the charge start. `leadS` is game seconds from the pilot's first sighting of that charge, or null if unseen. `searches` counts route searches for that charge, `routes` counts selections. Both are null for an untracked charge. No diagnostic changes the pilot's actions.
- **Melee attack requests**. `autopilot.melee {tap, metres, retreat, boss}` reports each secondary or special button tap for a melee style, the sampled distance to the selected target and whether it was a retreat or a boss target. A request alone cannot confirm a hit.
- **Autopilot targeting**. `autopilot.combat {target, bossVisible, bossTarget, bossHp?, danger, hp, style}` samples a charge when the selection or boss visibility changes and at least every two game seconds while sensing. `target` is a body name or empty. `bossVisible` means the pilot sees a member of the teleporter squad in range. `bossHp` is that member's combined health fraction. `bossTarget` records selection, which can differ from actual aim or damage during a dodge. `danger` reports None, Nova during visible charging, or Laser during visible charging and firing. The Vagrant detonates on entry to its firing state. `autopilot.bossFire {held}` records the initial state during charging and changes to the primary fire command while aiming at the boss. The `bossDealt` field in `damage.summary` counts reported damage by the player to members of the teleporter squad in the sample window. Damage can include overkill. A missing field means the measurement is unavailable.
- **Input and autopilot**: `input.owner {owner}` (Human/Claude/Autopilot), `autopilot.begin {stage, until?, loot, speed, charge}` when a round starts: the stage it starts on, what it was asked for, the time scale it begins at and what ends a teleporter's charge (`director.set`), `autopilot.goal {goal}` (Wait, Retreat, Fight, Pickup, Loot, SaveUp, GoToTeleporter, StartTeleporter, HoldZone, Leave, Wander, Prepare, WaitForDrop; SaveUp is waiting by a closed chest for the money to open it: only below level 3, and in the first 150 s of a stage), `autopilot.loot {target, name, dist, how, detour}` each time it sets out for another chest: `target` is the chest's id, `dist` the metres to it, `how` says how that was read (`careful` or `bold` for a path, `line` for a straight line, when no path leads there or the stage has no ground graph to measure on), and `detour` is how many metres longer the way to the teleporter is through that chest: 0 for a chest that lies on the way, null when it wasn't measured. While a teleporter waits it sets out for the chest with the smallest `dist` plus `detour`, and one more than 250 m out of the way only when no other counts and fewer than three were bought on the stage; a chest within 30 m of path (45 m for the one it is already walking to) is taken whatever the detour. `autopilot.fetch {target, name, dist, how, item}` each time it sets out for another dropped item, with the same meaning (`how` is `line` when no path to it was found and it walks straight at it; `item` is the game's internal name of the pickup, such as `ItemIndex.Mushroom`). It only sets out for a pickup the game gives on touch: not a lunar coin, an item whose tier asks first, a lunar equipment, or an equipment when every slot is taken. One of those within its reach gets `autopilot.skip {target, item, why: "needs the interact button"}`, once per pickup and stage, `autopilot.drop {target, why}` when it stops fetching an item that is still in sight (`why`: `too far`, `no path`, `needs the interact button`). `autopilot.stuck {goal, target, id?, why?}` when it gives up on a target for a while; with a `why` (`out of patience`: half a minute without getting closer; `out of time`: an item has had all the seconds one item gets) `target` is the name and `id` tells two things of one name apart. The walker's own give-ups carry the id in `target`, a `why` of `stuck`, `no path` or `there, not taken` (it stood at the target for 4 s and got nothing), and `pos` and `next`: where it stood and the point it was heading for. `stuck` and `no path` come after four windows of 1.5 s without a metre of level ground; a hop on the spot doesn't count as moving. A stuck window with a path in hand, either give-up, and `no closer in 30 s` each make the walker start over with a new path-finder agent: the game's path follower keeps its place on a new path that shares a stretch with the old one, which after a fall can be a stretch far overhead. For the teleporter it is `autopilot.stuck {goal, target: "teleporter", pos, next, why: "no closer in 30 s", dist, pathLeft, heightGap, navAgent, reachable}`: `pathLeft` is the walking distance left in metres, null when there is no path, and the teleporter is never given up on.

While the teleporter is idle, `autopilot.where` reports `money`, `affordable` (available chest offers after exclusions) and `measured` (offers with a path from here, including rejected trips). Before filtering, the shortest measured approach adds `nearestChest`, `nearestPath`, `nearestDetour` (null if unavailable) and `nearestCareful`. A survey pick adds `chest`, `chestDist` and `carefulTrip`. The last flag requires careful paths from here to the chest, from the chest to the teleporter and directly to the teleporter. `autopilot.loot` includes the same counts and flag when setting out. Survey readings can age during combat. Confirm payment and delivery separately with `purchase` and `autopilot.reward`.

With full loot and fewer than three purchases, the survey also accepts a careful trip up to 120 m with a detour up to 150 m if estimated arrival at 7 m/s precedes 240 s. Under distant fire the pilot may continue these trips or a careful route within the usual 100 m detour and arrival budget. Recovery, warnings, nearby threats and paid rewards retain priority. `autopilot.lootFire {held}` records changes in ranged primary input on the walk. It does not establish damage.

When a body is present, `autopilot.goal` includes the foot position (`pos`), whether any enemy is visible (`visible`) and cumulative counters measured before acting on that decision. `aimChanges` counts changes of aim target, `walkStops` counts pauses of an active walk and `pathResets` counts explicit path invalidations or returns of an active navigation agent. A pause can keep the route. The benchmark merges overlapping windows of seven goal transitions between the same two goals within three seconds. Sampled travel and straight-line displacement can differ, and neither proves progress toward a destination. Older recordings show unknown values for missing counters.

`autopilot.ledge {goal, move, pos, vel, requested, intent, redirected, correction, sawEdge, fallback?, plannedDrop?, waypoint?}` samples a grounded correction at most twice per game second. The sample count is not a count of falls prevented. `requested` is the navigator output before the ground check, `intent` the horizontal input sent. `correction` is Turn, Brake or Stop when redirected, otherwise Clear on an uncorrected fall. `sawEdge` includes long-range fight warnings which can suppress a dodge without changing the walk. Walking records a missing usable waypoint or route as `fallback` and an intentional descent as `plannedDrop`.

On a grounded walk toward an idle teleporter, the pilot checks both the commanded direction and current momentum. A routed correction includes the next `waypoint` and has `fallback: false`. Along the route the pilot checks up to the waypoint, allowing its planned descent plus up to one body jump of extra depth (at most 6 m extra and 36 m total). A turn or sideways slide has no planned descent. Jump links, deliberate drops and charging-zone returns keep their usual rules.

`autopilot.fall` records the same movement fields for the last grounded command when the body drops 8 m below its last footing (`from`). The move is `walk`, `toZone` or a radial fight direction (`in`, `out` or `hold`) with optional `+strafe`. Velocity is from the first airborne frame. Position, time airborne (`airS`) and optional zone fraction (`zone`) are measured at the drop threshold. `jumped` and `dodged` indicate a fight or walking jump within 0.5 s or a fight utility within 1.5 s before departure. `dodgedInAir` indicates a later fight utility. A drop alone does not establish damage or cause.

At the first airborne frame the pilot checks up to 16 recent player damage reports from the preceding 0.25 game seconds, including small hits. It selects the largest positive vertical force, using the latest report for ties or if none points up. A later airborne hit cannot replace this observation. `takeoffHitAgeS` gives the interval from that report to departure, or null if there was no matching report. Older recordings omit this field. The same report supplies `takeoffAttacker` (body name when known), `takeoffDamage` and the three components of `takeoffForce`. This is the reported damage force. The actual velocity change can include other effects.

`autopilot.ballista {decision, pos, aim, target, probe?}` records a decision when Huntress would tap Ballista. `Moving` defers an airborne start or a pending jump or utility. `Turning` means the horizontal aim or target direction is missing or they differ by more than about 15 degrees. `Drop` means a ground test behind the aim or target failed. `probe` gives the failed sample at foot height. The pilot checks 9, 10.5 and 12 m behind each heading plus 1.5 m to either side of the 10.5 m point. Each sample needs a world surface within 4 m above and 6 m below the feet with an upward normal component of at least 0.65. `Clear` permits the tap. A later `state.entered` confirms a cast when watched. Target changes, collisions and in-air forces can still change the landing.

`autopilot.flight` records Huntress's first contact after an observed airborne Ballista or Blink (including Mini Blink). `from`, `peak` and `pos` are the last grounded, highest airborne and landing foot positions. `airS` and `displaced` use the same measurements as `autopilot.landed`. A `fallId` links a drop during this flight. There is no contact report if the command, body or stage ends first.

Optional `ballistaAtS` and `blinkAtS` are seconds from the first airborne sample to the first observation of each active skill. Zero means active at departure. A later skill can appear after a jump or drop. `autopilot.fall` includes the offsets already observed at the threshold. `ballistaFrom` and `ballistaLast` bracket airborne samples in the launch or aiming state, with `aim` from the first sample when available. These observations establish timing. They cannot prove which force moved the player.

For a routed walk, `waypoint` is the usable next position at the last grounded command. The most recent jump tap is `jumpSource` (`link`, `recovery`, `fight`, `both` for a tie, or `none`). A link tap saves its own usable waypoint as `linkEnd`, even if the agent advances before departure. The game exposes the next position and desired jump velocity. It gives no guarantee of landing at that point. `expectedY` estimates the landing height from the tap target, a verified lower road or the walk waypoint. Missing targets stay absent. The straight-line fallback goal is never a waypoint.

`autopilot.link {phase, pos, target, predictedS, elapsedS, extra, interrupted}` follows a mapped jump toward an idle teleporter. Positions are in metres and times are in game seconds. `takeoff` records a jump tap and its predicted flight time. `extra` in the payload means an air jump was planned. The `extra` phase records the actual second tap near the apex. `combat` marks a request to fight during the link. The pilot can finish steering before switching targets for up to the predicted flight time plus 0.35 s, capped at 2 s. Retreats, known incoming attacks and charging-zone returns take priority.

At first ground contact `landed` means the feet are within 5 m horizontally and at most 2 m below the target. `miss` means either limit was exceeded. After a miss, air-jump plan or interruption, the pilot requests a fresh route from contact. `released` ends tracking early, for example on a timeout or priority change. These events cover predicted jumps, including ordinary descents. An unmodelled utility boost can still produce `autopilot.fall` and `autopilot.landed` without a link prediction.

`autopilot.slide {phase, pos, target, jumped}` records an attempt to stop a slide on the approach to an idle teleporter. `start` gives the foot position and the near shelf 4 m uphill. `jumped` means a jump was requested. Without a spare jump the walker can request Mini Blink (`blink`) after checking the ground out to 16 m and confirming the movement direction. A request does not prove the skill fired. `landed` and `miss` compare grounded contact after the dash to the probed direction and height. `released` ends an attempt early or after 1.4 s. A change away from walking can also discard the attempt. Check subsequent path progress separately.

`autopilot.waypointRejected {pos, waypoint, rise, jumpLimit, slope}` records a request for a new navigation agent when the next fixed-goal waypoint is higher than a ramp plus the current jump can reach. Positions, rise and jump limit use metres. The slope limit uses degrees. The walker keeps checking local ground until a plausible node appears. Repeated reports for the same goal are limited to one per 1.5 game seconds. Downhill links and verified descents keep their usual rules.

`autopilot.shelfRoute {pos, heading, rise, distance, finished, climbing, gain}` samples a local detour below an idle teleporter route. After 1.5 s without a route, a walker more than two jump heights below its goal can try a supported climb. After two failed replans for a high waypoint, it can also move along the contour. Each candidate needs four metres of continuous slope, ground and obstacle checks before the usual ledge guard runs. A distant high node needs supporting ground midway up the climb before it can take over.

`rise` is the predicted change in ground height over four metres. `climbing` marks a predicted gain of at least 0.75 m. `gain` and `distance` measure actual vertical change and horizontal displacement since this detour began. A handoff after 16 m can follow a downturn, dead end, reversal, brake or stop. It reports a zero heading and `finished=true`. While the route remains unusable, the walker guards against a steep downhill turn after handoff and can retry twice for a supported climb or after losing 16 m. A retry keeps the downturn check even near the starting point. A later usable route takes precedence. Check later positions, relocations, path length and charging to determine whether the pilot recovered.

Within one autopilot command, pair `autopilot.fall` and `autopilot.landed` by `fallId`. The latter reports the first subsequent ground contact (`pos`, total `airS`, current `goal` and optional `waypoint`). `displaced` flags a position change over 15 m in one sample during the flight, including contact. This could be a relocation. A stage or body change cancels an outstanding contact. Later `autopilot.where` samples include `lastLanding` to follow the route after contact. Check subsequent route length, goal changes and charging before concluding that the pilot recovered. A missing contact leaves the outcome unknown.

`autopilot.relocation {relocationId, from, pos, metres, dt, wasGrounded, grounded, mapZone, goal, fallId?}` compares consecutive foot positions even before first ground contact and outside a tracked fall. `mapZone=true` means the game reported a MapZone teleport of this player between samples. Otherwise the positions moved more than 15 m in less than 0.5 game seconds and the cause is unknown. Fast skills can do this. `dt` is the interval in game seconds. A fall ID links to an active fall or its contact. Later `autopilot.where` samples carry `lastRelocation` until a stage or body change. IDs are local to one pilot command. Check the later route separately.

`autopilot.novaFooting {action, pos, origin, distance, requested, intent, correction}` samples a grounded adjustment during a visible Nova charge when the pilot has no cover route. Distance is horizontal metres to the threat. Left and Right sidestep relative to the outward push. Inward steps toward the threat only from beyond close range. Hold stops the retreat. The ground guard can still brake a slide. Check the subsequent impact and landing events to assess the result.

`autopilot.airDash {target, distance, height, alignment}` records an upward Mercenary utility request for a visible flyer. Distances are metres and alignment is the dot product between aim and direction to the target. Check a later `character.death` for the victim, killer and game-reported damage source. Time and body type alone cannot identify an individual in a group.

`autopilot.assaultCheck {decision, pos, aim, probe?}` records the ground check before a Mercenary Focused Assault tap. The pilot checks the current and intended horizontal headings out to 44 m, including 1.5 m side margins. Turning defers a large aim change. Gap means missing or steep support. Rise and Drop indicate a height change greater than 6 m from the start or previous sample. The optional probe is the first failed sample at the original foot height. Clear alone cannot confirm a dash or a landing.

`autopilot.assault {phase, pos, aim, move}` records Mercenary Focused Assault. Compare the input bank's aim with the move sent at `tap` and the aim at `dash` after preparation. The move is the original command for both samples. A tap alone does not prove activation. The pilot suspends target tracking during preparation because a late turn can reverse the dash.

`autopilot.crossing {crossing, projectile, lead}` records that an enemy projectile the survivor could see is predicted to come within 1.5 m on the level in `lead` seconds (0.14 to 0.5). `lead` is the time to the closest horizontal approach, not to the impact, which can come sooner. The pilot only measures here. It doesn't move, aim, jump or fire differently because of it. `crossing` numbers the prediction within one autopilot run. One pass is one crossing: the same object gets a new number only after the watch saw it fly away more than 2 m off and turn back, or when the game starts the same object again. A turn that nothing looked at (terrain in between, or a pause in the fight) gets none, so the pass after it has no crossing, chance or outcome. From a body's first fight on, the watch follows each enemy projectile from its start for up to 4 s and within 60 m. It goes by the projectile's own team, so the shooter can be dead. It looks only during a fight and while no terrain is in between, but neither a pause nor a moment out of sight ends the following. At most 32 are followed at once and at most 64 crossings are open, so a crowd can fire more than it records.

The prediction is a straight line through two looks at most 0.35 s apart, with no term for gravity. A falling shot can be missed or wrongly predicted. A hit that was never predicted leaves no crossing. The usual reasons:

- The shot was first seen less than about 0.3 s before. A prediction needs a second look, looks come 0.15 s or more apart, and 0.14 s must be left.
- It closed in at under 6 m/s, or its line passed more than 1.5 m wide, above or below the body (a blast still reaches).
- It started more than 60 m away, was older than 4 s, or came while 32 others were followed.
- Terrain was in between, or there was no fight at that moment.

So these events alone can't say what share of all hits could have been avoided. A round without any crossing doesn't prove that nothing was fired either. First check that the `watch_sets` self-test is ok and that the round's log has no warning from `autopilot.crossing`: one warning is written per process, however often a look fails.

`autopilot.evadeChance {crossing, lead, retreat}` records that a jump would have been possible for that crossing: on the ground, no ledge near, no jump, dodge or cover search going on, no windup to run from, and at least 1.5 s after the last jump. No jump was asked for. It comes once per crossing at most, at the first plan that allows it. When several shots are due at that plan, each gets its own. Chances with the same `frame` are one jump (their `t` differs a little). `lead` is the time left at that moment, and `retreat` says whether the pilot was retreating.

`autopilot.shotOutcome {crossing, outcome, health?, chance, watched}` comes once for every crossing. It matches the object and the player for 0.5 s past the predicted time. `Hit` is the first report that took health, with the amount in `health`. `Contact` means its reports took none, for example because shield or barrier took it all. `Passed` means no report came and it was last seen moving away more than 2 m off after the predicted time, or it had flown off and turned back for another pass. Everything else is `Unknown`:

- It vanished: it hit something else, burst or ran out.
- Nothing looked at the end of the window: terrain was in between, it was over 60 m off or older than 4 s, or the fight had paused.
- It was last seen still coming or within 2 m, for example because the survivor ran along with it. A hit after the window counts for no crossing.
- The game started the same object again, or 64 crossings were open and it was the oldest.
- The body, stage or run ended first.

A splash from another object can't be matched, so it leaves `Unknown` or `Passed`. `chance` says whether an `autopilot.evadeChance` came for this crossing. It doesn't say that a jump would have helped. `watched` is true when the last look at the shot was at most 0.35 s old at its first report (`Contact`), at the report that took health (`Hit`), or else at the predicted time. A hit is reported whether or not the watch looks, a miss is not, so compare outcomes only among crossings with `watched: true`. Even there `Passed` counts too few misses: a shot that misses and bursts in the ground behind the survivor is `Unknown`. `Hit` / (`Hit` + `Passed`) is therefore too high. Give a range over all watched crossings instead, from `Hit` / all to (`Hit` + `Unknown`) / all.

`autopilot.hopBlocked {pos, intent}` records a stuck jump withheld on a fixed fallback walk. The walk needed no immediate correction but there was no movement direction or the longer jump probe found a drop. Planned navigation jumps use their own path.

`autopilot.hopeless {goal, stage, why}` when a round that gets nowhere any more is ended. `autopilot.where {pos, goal, hp, zone?, charge?, reachable?, bold?, pathLeft?}` every 10 s: where it stands, and while it walks whether the path finder has a path, whether it is on a bold (higher jump) plan, and how many metres of path are left. While the teleporter charges, `charge` is how far it is (0 to 1) and `zone` is its distance to the middle of the zone over the zone's radius (over 1 is outside): outside it follows the route back. Inside it can evade nearby threats without asking for a route to the center.
- **Harness**: `harness.ready` (readiness turned true), `harness.startup_unfinished {steps, logbook, gaveUp}` (the start went on although the game's last start-up steps or its logbook weren't done; false names the one. `gaveUp` is true when their 10 s were over, and false when a step threw, which ends the rest at once), `harness.mark`, `harness.guard_blocked {what, firstPlugin?, key?, files?}`, `harness.console_blocked`, `harness.stall` (the watchdog marked a stall), `harness.lease_expired`, `harness.cursor_released {rect}` (the plugin freed a cursor clip the game held while it may not hold one), `harness.exit` (written during LabExit's flush, with the reason).
  - `harness.guard_blocked` comes from the plugin layers' skips: a lobby or invite member, with the stack's first plugin, or `OutputBadFileResults`, with the bad files' names in `files`. Each skip of the three `PlayerPrefs` setters emits it too, as `{what, key, firstPlugin}`: `what` is `PlayerPrefs.SetInt`, `PlayerPrefs.SetFloat` or `PlayerPrefs.SetString`, `key` is the key it would have set, and `firstPlugin` is the stack's first plugin, as for a lobby skip. The guard's own Cecil stubs raise no events; they show only in hello's `guard` object.
  - The bridge watcher records `focus_stolen`, `cursor_clipped {rect, ownership}`, `cursor_released {rect, afterExit}` and `cursor_clip_other {rect}` in `watch.jsonl`. A match fails the desktop check even when ownership is ambiguous. `matching` means the watcher saw a new matching clip without a competing foreground match. `ambiguous` means leave the clip alone. Older runs omit ownership. An unmatched clip alone is informational.
- **Start-up marks**: `boot.mark {name}`, for the moments of a start that no file of the run has. `loaded`: the game says loading is finished. `late-steps`: the start-up steps it runs after that are done. `logbook`: its logbook is built. `title-asked`: RunPilot asks for the title scene (not in the game's own start, which also has no `late-steps`: nothing watches them there). `title`: the title is up. `assets`: the assets the late steps asked for are in. Each comes once, on the first frame that sees it, and only if it happened: there is no `late-steps` when one of those steps threw, which ends the rest, and no `assets` when the wait for them was given up. Every `run.start` tells its own: `run` (it began), `host` (it sends the host command), `lobby` (the single-player lobby stands), `pregame` (everything is set, and the run is told to start), `stage` (the stage runs and the player's body stands) and `player` (the player can act; not told when the answer says `ready: false`). A mark that can't be read or written is left out; it never fails a start.
- **Logs**: `log.new_error` (the first time an error or exception signature appears since the game started or the last `run.end`), `log.error_loop` (20 or more of one signature in 5 s), `log.storm` (500 or more lines in 5 s).

For a pickup, `autopilot.stuck` with `why: "pickup route refresh"` marks the first retry. A second stall emits `"pickup route stalled twice"` and the pilot leaves that item. Follow the same object by matching `id` to `autopilot.fetch.target`. The two events include the distance in metres (`dist`), remaining path length (`pathLeft`, null for a straight line), route type (`how`), progress threshold (`progressM`) and seconds since the last qualifying gain on that measure (`lastProgressAgoS`, null when none was observed). A fight pauses the stall clock. The elapsed time since a gain still includes that fight.

On Golem Plains, `autopilot.landing {from, landing, pathLeft}` records a proposed descent on the way to the idle teleporter. The positions are the current foot position and the centre of the lower ground checked ahead. `pathLeft` is the route length in metres from that point to the teleporter. Combat may interrupt the approach. Check later `autopilot.where` and player `interact` events for the actual outcome. The pilot still reports `autopilot.fall` during a long descent.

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
- **sig**: FNV-1a 32-bit (hex) over level, source, the first line with numbers, hex ids and GUIDs normalized, and the top 3 stack frames without offsets. A line of `stack` that isn't a frame (the second line of a message such as `Parameter name: ...`, `Rethrow as ...`, a listing) is normalized like the first line and takes no frame's place; only the first 3 such lines count. So an error that writes new numbers into its message every frame is one signature. A record without such lines keeps the signature older plugins gave it, so runs still compare.
- **Limits**: `text` is capped at 2,000 characters and `stack` at 4,000.
- **repeat**: how many times the line came within 1 s of the record's `t`, with no other line between. Only a line with the same text joins a record; one that differs in a number shares the `sig` but is a record of its own. A reader that waits for a line has to ask for the newest record again (`after` = its `seq` - 1), because a repeat adds no record.
- **Lost lines**: a line that RunPilot couldn't take in (over 50,000 waiting, or one that couldn't be read) keeps its `seq`, which stays empty. `dropped` counts it like an overwritten record, and a `RunPilot` warning after the gap says how many were lost.
- **Files**: every record is appended to `runs\<id>\logs.jsonl`. The startup lines logged before RunPilot loaded are read back from `LogOutput.log` and flagged `startup: true`. A time that a logging mod puts in front of a line (`[06:39:31.53] [Info   :   BepInEx] ...`) is left out.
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
  "director": { "combat": "off", "interactables": "off", "charge": "full" }, "god": "master",
  "applied": [ { "what": "seed", "want": 4242, "got": 4242, "ok": true } ]
}
```
Every `applied` row has to be `ok`, or `run.start` fails with `precondition_failed` and the rows. `ready` is true when the player's body had spawned in and the frames were steady before the answer; otherwise `notReady` says what was missing after 20 s. Neither counts when two manifests are compared. `unlocks` is how many unlocks the test profile held: a run that starts after another one unlocked something can find other items in its chests. The manifest is how the run started, and nothing is added later: `director.set` needs the run, so `director.charge` always reads `full` here. What a round was played with is in `state.get`, in `autopilot.begin` and `teleporter.filled`, and in the round's row of the issue watch.

## 8. State snapshot

`state.get` returns `{meta, scene, run, director, player, teleporter, holdouts, enemies, allies, interactables, pickups, objectives, chat, perf, logs}`, or the requested sections (`enemies` is every living body on team Monster, Lunar or Void, here and in `state.sample`):
- **detail**: brief stays under 2 KB, full under 12 KB.
- **ids** are catalog names, such as `ItemIndex` names, `BodyCatalog` names and `BuffDef` names.
- **positions** are `[x,y,z]` rounded to 0.01. Distances and bearings are from the player (bearing 0 = camera forward, clockwise in degrees).
- **errors**: a section that throws becomes `{"error": "..."}` and the others still answer.

## 9. Leases

- **Session lease**: there is one, and one bridge process holds it at a time. The holder renews it every 2 s; its TTL is `leaseTtlMs`.
  - `rp launch` acquires it after hello. `rp stop`, `rp job --cancel` and the MCP server each attach to the live run and take the lease for their own lifetime. Attaching (`launcher.attach`) re-opens the game by handle after matching its image path, creation time and command-line run id, checks that the game's PID owns the listener on the port, and then acquires. `rp status`, `rp events`, `rp logs` and `rp job` only read, so they attach without the lease. So does `rp call`, which takes it only for a command that turns out to need it (section 4). All of them work while a scenario plays.
  - A lease ends when its holder exits. A holder that exits cleanly releases it; one that dies stops renewing, and its lease lapses after `leaseTtlMs`. A released or lapsed lease can be acquired again. While another holder's lease is live, acquire gets 409 `conflict`.
  - A lease can also lapse while its holder lives: a busy PC or a restart of the game's listener kept the renewals away for longer than the TTL. No renewal brings it back, so the holder acquires a new one once nobody has it (unless the run was held meanwhile) and drives on under the new id. A call under the old id gets 409, so a scenario or a list that was playing fails there. The MCP server's first line says `lease held` only while that is so.
  - A job that drives input (`act`, `autopilot.start`) ends `cancelled` once the lease it was called under is released or lapses. Input set by `input.set` lasts until its `ttlMs` (default 3000 ms). If the lease lapses, the plugin also releases all input at once, sets a changed time scale back to 1 (a pause stays), stops the autopilot, sets the input owner to Human and emits `harness.lease_expired`.
  - **Held run**: when `rp stop` finds changed Steam files, it releases input, pauses the game (`time.scale 0`) and leaves it running for Mentalize's decision. It writes `held.json` (with the lease id) into the run folder and exits without releasing the lease. The bridge's watcher then renews that lease every 2 s, so the orphan exit doesn't end the paused game. A lease that lapsed all the same (the game's listener was restarting for longer than the TTL) can't be renewed: the watcher takes a new one and writes its id into `held.json`. Acquiring the lease gets 409 while the run is held; requests that need no lease still answer. Only `rp stop <run> --yes` ends a held run: it attaches without taking the lease and quits with the lease id from `held.json`. When the game's API gives no answer, it ends the game through its process instead, and a game it can't end stays held. `--yes` answers a hold and nothing else: on a run that isn't held the Steam check still runs first, and a change holds the run (unpaused, since `--yes` takes no lease; the watcher takes one for the hold) until `--yes` is given again. Before it asks the game to quit, `rp stop` writes `stopping.json`, so the watcher can tell a game `rp stop` is ending from a crash. It returns once the watcher has let go of the lab, so a launch can follow at once; after a failure the watcher keeps the lab until Steam has settled, and `rp stop` doesn't wait for that. For a run that already ended by itself, `rp stop` and `rp status` print its save check from `stop.json`, and the result of the check made after Steam settled (`diffAfterSettle`); a launch first names a save check of the run before it that found a change, failed or never ran. A command that ends because a run is held, its own or another one that keeps it from starting a game, has exit code 3. Collecting a run removes its `held.json` once the game is gone (its record moves to `stop.json` as `heldWhenEnded`, without the lease id), so a hold whose watcher died doesn't block later launches; `rp stop` warns when it holds a run that no watcher is keeping.
- **Orphan exit**: when nobody has had the session lease for `orphanExitMinutes` (0: never), the watchdog thread ends the game through LabExit (reason `orphan`), even if the main thread hangs. The time runs from the end of the last lease, or from the start-up when there was none. Whatever changes the game needs the lease, so everyone who drives it holds this off. Requests alone don't: a reader that asks for ever would keep a game alive that nobody uses.
- **Read-only calls** (hello, health, `GET /v1/commands`, `GET /v1/jobs/{id}`, events, logs, capture, and every command whose `mutates` is false) don't need the lease. Mutating commands, job cancel and `/v1/quit` do (section 4).

## 10. Multi-game extension (Protocol v1.1)

Protocol v1.1 is an additive, backwards-compatible extension for connecting games beyond Risk of Rain 2. All v1.0 routes, auth rules, lease semantics, and RoR2 commands remain unchanged.

### 10.1 Game manifests (`games/<id>/`)

Each registered game lives under `games/<id>/`:

- **`game.yaml`**: declares `id`, `name`, `status` (`verified` or `experimental`), `connector` (`unity-bepinex5`, `unity-bepinex6-il2cpp`, `unreal-ue4ss`, `unreal-native`, `external-watch`), `launch.provider` (`steam-doorstop`, `steam-ue4ss`, `steam-direct`, `direct`), `mod_manager`, `safety.save_mode` (`cloud-redirect`, `persist-redirect`, `ue-userdir`, `write-jail`, `none`), `safety.registry_key`, `safety.locallow_rel`, and `session_command` (e.g. `run.start` or `session.start`). Games marked `experimental` require `--allow-experimental`.
- **`guard-manifest.json`** (for `unity-bepinex5` / Doorstop games): drives `RunPilot.Guard` declaratively with `steamPacks` (`facepunch-v1`, `facepunch-v2`, `steamworks-net:<dll>`), `networkPacks` (`photon-pun`, `unity-ngo`, `mirror`), explicit `blocks`, `members`, `registryBlock`, `localLowRel` and `targetDlls`. The guard refuses a key it doesn't know, at the top level and in each block and member. `registryBlock`, `localLowRel` (null when the game has no LocalLow folder), `steamPacks` and `networkPacks` (`[]` for none) must be stated, and each block states its `params`; a manifest that leaves one out fails the guard rather than turn a protection off.
- Both `networkPacks` block client starts. Mirror ends the run if the host or server would start a transport listener. Its non-listening local branch remains available. Unity Netcode refuses standalone servers. A host requires the built-in Unity Transport in direct mode and its default loopback address, `127.0.0.1` or `::1`. The transport cannot deliver peer connections or data, even over loopback. The in-process player needs neither. Unknown transports, unrecognized method layouts and relay settings fail closed. These packs guard the documented framework paths. They do not provide an operating system firewall.
- **`schema.yaml`**: optional per-game command and event catalog merged with universal Tier 1 commands.

### 10.2 Additive `session.json` and `/v1/hello` fields

- `session.json` adds optional `game` (game ID), `connector` and `adapter` (the adapter DLL's file name, or null).
- `/v1/hello` adds `protocolMinor` (`1`), `connector` (`{id, tier, version}`), `adapter` (`{id, version}` or `null`), `capabilities` (string list), `safety` (`{saveMode, persistRedirected, telemetryDisabled, ...}`), and `guard.localLowSlots` / `guard.blockedLocalLowWrites`.

### 10.3 Connector tiers

- **Tier 2 (`unity-bepinex5` + game adapter)**: `RunPilot.Unity.Host` loads only the adapter DLL that `session.json` names in `adapter`, from its own folder. That DLL must declare `[assembly: RunPilotAdapter]` for the game; a missing file, a load failure or no adapter for the game ends the run instead of going on without one. The adapter registers game-specific state, events, hooks, input, and commands (for example `RunPilot.Adapter.REPO`).
- **Tier 1 (`unreal-native`)**: a C++ plugin compiled into a lab build of an Unreal Engine 5 game (`plugin/unreal/RunPilot`), for a game whose source is at hand. The launcher starts the game's own executable (provider `direct`) with `-RunPilotSession=<run>\session.json` and `-UserDir=<run>\persist`, so every `Saved` write lands in the run. The plugin does nothing without `-RunPilotSession`. With it, before any game code, it checks the session (protocol, age, nonce and token shape, connector, run folder, user folder, no listen or server flag, a loopback-only listener), writes `guard.json` and removes the token from `session.json`; any failed check ends the process with code 3. It serves the routes of section 3 on 127.0.0.1 through Unreal's HTTP server and answers `game.status`, `state.get`, `actors.find`, `harness.mark`, `input.key`, `input.release`, `view.look`, `time.scale` and `capture.save`. Input goes through the player controller's `InputKey`, so nothing touches the real mouse or keyboard. `input.key` with `action: tap` (the default) holds the key for `holdMs` (10 to 10,000; 120 by default) as a running job that ends with the key's release, and ends `cancelled` with the lease it was called under. Pictures (`GET /v1/capture`, `capture.save`) come from the engine's screenshot path after the next draw (`X-Capture-Path: screenshot`), or `unavailable` when no frame comes within 3 s. Crash reports are collected from `<run>\persist\Saved\Crashes`. `exit.json` gives `game-exit` when the game ends itself, an ordinary end. Unreal cuts a `-Name=value` argument at a space, so pre-flight refuses a lab folder whose path has one.
- **Tier 1 (`unity-bepinex5` universal host)**: works on any Unity Mono game with zero game-specific DLL references, exposing `game.status`, `state.get`, `state.sample`, `events.watch`, `capture.save`, `harness.mark`, `config.get` (optional `section`/`key` for config discovery; `plugin` alias), `config.set`, `scene.tree`, `ui.list`, `ui.click`, `input.key`, `input.axis`, `input.release`, `time.scale`, `debug.hang`, and `debug.app_quit`.
- **Tier 0 (`external-watch`)**: not launched yet. Nothing redirects a Tier 0 game's saves, so pre-flight refuses it rather than start it on its real saves; `rp game scan` and `rp game init` still work. When saves can be redirected, it is an out-of-process Windows connector with zero DLL injection, supporting Steam (`steam-direct`) and standalone (`direct`) games across engines (Unity IL2CPP, Unreal, Godot, native). Provides process/focus/cursor watching, baseline and registry diffing, background `PrintWindow` capture (`capture.save` with `capturePath: "printwindow"`), `game.status`, `state.get`, `harness.mark`, and graceful `WM_CLOSE` exit.
