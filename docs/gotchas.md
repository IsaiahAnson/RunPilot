# RunPilot gotchas

The running list for the `ror2-runpilot` skill. Each entry gives the symptom, the cause and the fix or rule.

## Boot and timing (LIVE A, 2026-12-09)

- **Guard boot time.** From the game process start to `guard.json` with `finished: true`: 9.7 s on the first boot after a profile refresh, 6.1 s for a run without RunPilot.dll, and 1.6–2.0 s for the fail-dead runs that end before Steamworks. `launcher.GUARD_DEADLINE_S` is `max(10 s, 3 × the slowest boot)` = 30 s. The earlier 15 s left too little room over a cold 9.7 s boot.
- **LogOutput.log in the run folder is a copy.** Its creation time is the copy at exit (about 157 s after start on the boot run), not BepInEx's rewrite, so it can't time the boot. Time the boot from `guard.json` and the watcher's `guard_ok {seconds}` record instead.
- **The window never took focus.** hello's `window` block read `wasForeground: false, demoted: false` on the boot run, with no focus records in `watch.jsonl`.
- **Guard before the window: not measured.** hello reports `blockedRegistryWrites: 80`, but neither hello nor the watcher records when Unity made its window. So launches still add no `-monitor` flag. The game chose monitor 1 on its own (`window.monitor: 1`).

## Pre-flight

- **A full-screen Claude window blocked every launch.** Symptom: `rp doctor` said "you're in a full-screen game or a presentation" while only the Claude app was in front. Cause: `SHQueryUserNotificationState` returns 2 (QUNS_BUSY) for any full-screen window, the maximized Claude desktop app included. Fix: state 2 counts as busy unless the foreground app is `claude.exe`; states 3 (a Direct3D full-screen game) and 4 (presentation mode) always count.
- **A full-screen browser also blocks launches, by design.** Edge in full screen reads as state 2 with `msedge.exe` in front, so pre-flight refuses with the same message. That failed the self-test's exit paths, and item 5 read NOT PROVEN at 0 s idle. Leave full screen and let the PC sit idle, then rerun.
- **After a profile refresh or a new plugin build,** `rp doctor smoke` says "RunPilot build changed; run rp profile refresh smoke". After a game update it says "the member check hasn't run for build N; run rp doctor --members". Run what it names, then the doctor again.
- **Editing `plugin/RunPilot/GameMembers.cs` also invalidates the member check,** not only a game update: the doctor compares the member list's hash. After any change to that file, run `rp doctor smoke --members` before the next launch.

## Self-test

- **"Writes land in the run's cloud copy" can read NOT PROVEN.** That happens when the game saved nothing during the run. It needs a run where the game writes its profile, for example a stop after a finished run.
- **Item 5 (his PC) needs 200 s of idle input at launch.** At 0 s it reads NOT PROVEN, which doesn't count as a pass.
- **Without RunPilot.dll the game clips the cursor.** The unarmed fail-dead run raised `harness.cursor_clipped` twice, because nothing blocks the game's own cursor writes then. The watcher now frees that clip (`harness.cursor_released`).
- **A cursor clip outlives the game.** Symptom: item 5 failed "the cursor clip stayed the virtual screen", and each run's `watch.jsonl` showed `harness.cursor_clipped` a few milliseconds after `game_seen`, with the previous run's window rectangle. Cause: Windows keeps a clip after the process that set it ends, until the foreground window changes, so the mouse could sit stuck on one point. Two things fed it: Unity's `Application.isFocused` is true from startup for a window that never had the foreground, so the shim let the game lock the cursor from the background; and the watcher logged no clip while the owner was Human. Fix: the shim also needs the foreground window to be the game's, and the plugin (twice a second and at every exit) and the watcher (every tick and once after the game ends) free a clip that matches the game's window.
- **A `harness.cursor_clipped` record right after `game_seen` is a leftover,** not this run's doing: no game has a window 5 ms after it starts. Look at the run before it.
- **The game's new window takes the foreground at every boot, and only the game itself can hand it back at once.** Unity's window comes up in front about 5 s after the process starts, long before the plugin loads. The bridge's watcher asks for it back on its next 0.25 s tick, but that doesn't take effect while the game is loading: measured live, the game kept the foreground 5.4 s, until the plugin was up. The guard now runs a boot focus thread from the session claim (every 15 ms: if a window of this process is in front, `SetForegroundWindow` on the window he was in, else the next normal window below) until the plugin's window keeper takes over. Measured after: never seen in front by 0.1 s samples, and `LogOutput.log` says `boot focus given back,refused = 1,0`. The watcher still logs `harness.focus_stolen` and `harness.focus_returned {heldMs}` if it ever sees the game in front, and before hello it never counts that as his. Item 5 proves "given back within 1 s". `rp selftest <profile> --only his_pc` rechecks this in about 3 minutes.
