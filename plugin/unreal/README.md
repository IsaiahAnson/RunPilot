# RunPilot for Unreal Engine 5

A C++ plugin that lets RunPilot launch, drive and check an Unreal Engine 5 game you build from source. It is the
`unreal-native` connector (Tier 1); `docs/PROTOCOL.md` section 10.3 has the details.

## What it does

- **Nothing, unless RunPilot started the game.** Without `-RunPilotSession=<run>\session.json` on the command line
  the module loads and stays inert. In a Shipping build it compiles to nothing.
- **Checks before any game code runs.** The session must be fresh, well formed and for `unreal-native`; it must
  sit in its run folder in the lab; the game's user folder must be the run's `persist` folder (`-UserDir`); there
  must be no listen or server flag; and the HTTP listener must be set to loopback. Any failed check ends the
  process with code 3. Then it writes `guard.json` and removes the token from `session.json`.
- **Serves RunPilot's game API on 127.0.0.1**, with the token checked on every route: `hello`, `health`,
  `commands`, `events`, `logs`, `capture`, `call`, `lease`, `quit` and `jobs`.
- **Commands:** `game.status`, `state.get`, `actors.find`, `harness.mark`, `input.key`, `input.release`,
  `view.look`, `time.scale` and `capture.save`. Input is sent to the player controller inside the game; the real
  mouse and keyboard are never touched. Commands that change the game need the lease. A key tap
  (`{"key":"W","holdMs":1500}`) is a job that ends when the key is let go, and the lease ending cancels it.
  Pictures come from the engine's screenshot path after the next frame is drawn.
- **Ends the game** if the session turns into network play, if no lease is renewed for the orphan time, or on
  `rp stop`. `exit.json` says why.

## A lab build

```powershell
powershell -NoProfile -File tools/unreal_lab_build.ps1 -Project <game>.uproject -Out <empty folder>
```

The script links this folder into the project's `Plugins` folder as a junction, keeps the link out of the game's
git repo, and packages a Development build into `-Out`.

## Launching it

1. Add the game as `games/<id>/game.yaml` with `connector: unreal-native`, `launch.provider: direct`,
   `safety.save_mode: ue-userdir`, and `launch.exe` set to the game's own executable,
   `<Name>/Binaries/Win64/<Name>.exe`, not the launcher at the top of the package. `SAMPLE` in
   `bridge/tests/test_unreal.py` is a complete one.
2. Set `RUNPILOT_GAME_DIR` to the packaged `Windows` folder.
3. `rp lab init --game <id>`, then `rp profile create lab --kind minimal --game <id>`.
4. `rp launch lab --reason "<why>" --game <id> --allow-experimental`.

The lab folder's path must have no spaces: Unreal cuts its command-line values there.
