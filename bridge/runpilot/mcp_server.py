"""RunPilot's MCP server (design section 10): 16 coarse tools over stdio.

Every result is at most 2,000 characters of text, starts with a one-line state and ends with `next:` and the
tools that make sense now. Every string passes through redact.text, which also replaces a run's token. An error
reads `<kind>: <message>` with no stack. Long work runs as a job: the tool waits up to wait_s (90 s at most)
and then hands back the job's id for `status` to follow.

The server attaches to the live run once and holds its lease until the run stops or the server exits. A run
held for Mentalize's decision is attached without the lease: the tools only report it."""

import atexit
import base64
import collections
import dataclasses
import functools
import io
import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Optional, Union

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent

from . import (baseline, catalog, checks, cli, client, config, do, fsutil, games, lab, launcher, picture, procs,
               profiles, redact, report, rounds, scenario, steps)

MAX_CHARS = 2000
MAX_WAIT_S = 90
ACT_S = 600                      # an act list's own deadline in the game
AUTOPILOT_S = 1800               # an autopilot run's deadline unless options.timeout_s says otherwise
PROGRESS_LINES = 6               # how many of a long job's latest stage lines status shows
LIST_CHARS = 1400                # how much of a result an event or log listing may fill
NAMES = ("games", "status", "profile_create", "profile_toggle", "launch", "quit", "run_start", "setup", "act",
         "autopilot", "do", "observe", "events", "logs", "check", "scenario_run", "report")
NEXT_NONE = ("games", "launch", "profile_create", "profile_toggle", "scenario_run", "check", "report", "status")
NEXT_RUN = ("run_start", "setup", "act", "do", "observe", "events", "logs", "quit")
NEXT_HELD = ("status", "observe", "events", "logs")
# What `setup` may send: the run-setup commands of PROTOCOL section 4. Control, console and debug commands have
# their own tools or none.
SETUP = frozenset(("items.give", "items.remove", "equipment.give", "money.set", "level.set", "spawn",
                   "enemies.kill_all", "director.set", "player.god", "player.respawn", "player.teleport",
                   "stage.set", "time.scale", "stopwatch.set", "config.get", "config.set", "harness.mark", "events.watch",
                   "state.sample", "skills.ready"))
HELD_TEXT = "held for your decision"
OWNING_JOBS = ("launch", "scenario_run")       # jobs that start games themselves
KINDS = ((launcher.HeldRun, "held"), (launcher.LaunchError, "launch"), (profiles.ProfileError, "profile"),
         (lab.LabError, "lab"), (baseline.BaselineError, "baseline"), (config.ConfigError, "config"),
         (config.UnsafePathError, "config"),
         (scenario.ScenarioError, "scenario"), (steps.Died, "game_ended"), (steps.StepFailed, "step"),
         (steps.StepError, "step"), (steps.Inconclusive, "step"), (procs.ProcError, "process"),
         (FileNotFoundError, "invalid_request"), (ValueError, "invalid_request"))
_STAMP = re.compile(r"^\d{1,2}:\d\d:\d\d [AP]M ")


class _Flag(str):
    """A command word or flag this module wrote itself, as opposed to a value a caller sent."""


class ToolFail(Exception):
    def __init__(self, kind, message):
        super().__init__("%s: %s" % (kind, message))
        self.kind, self.message = kind, message


def setup_deadline(command, args):
    """How long the bridge waits for one setup command: the slow ones run past the usual call deadline."""
    args = args if isinstance(args, dict) else {}
    def number(key):
        value = args.get(key)
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else 0
    if command == "events.watch":
        return scenario.WATCH_S
    if command == "state.sample":
        return 3 * number("forS") + steps.CALL_S
    if command == "skills.ready":
        return number("wait_s") + steps.CALL_S
    if command in ("stage.set", "level.set"):
        return steps.STAGE_SET_S
    return steps.CALL_S


def wait_cap(seconds):
    return max(0, min(MAX_WAIT_S, seconds))


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def kind_of(e):
    if isinstance(e, ToolFail):
        return e.kind, e.message
    if isinstance(e, steps.StepFailed) and isinstance(e.__cause__, client.RunPilotError):
        e = e.__cause__                      # the step runner's wrapper around what the game answered
    if isinstance(e, client.RunPilotError):
        return e.kind, e.message or str(e)
    for cls, kind in KINDS:
        if isinstance(e, cls):
            return kind, str(e)
    return "internal", "%s: %s" % (type(e).__name__, e)


def with_late(late, e):
    """e as the tool answers it, with what the launch said about the last crash before it: it isn't said again."""
    if not late or not isinstance(e, Exception):
        return e
    kind, message = kind_of(e)
    return ToolFail(kind, ". ".join(late + [message]))


class Job:
    def __init__(self, job_id, kind):
        self.id, self.kind, self.started = job_id, kind, time.monotonic()
        self.result = self.error = self.thread = None
        self.said = collections.deque(maxlen=PROGRESS_LINES)

    def say(self, text):
        self.said.append("%d s: %s" % (time.monotonic() - self.started, text))


def _saved_capture(run_dir, saved):
    """Only attach a plain JPEG inside this game's frames directory, with the saved frame's metadata."""
    frames = run_dir / "frames"
    raw = saved.get("path") if isinstance(saved, dict) else None
    if not isinstance(raw, str) or not raw:
        return None
    path = frames / Path(raw)
    try:
        if (path.parent != frames or path.suffix.lower() != ".jpg" or ":" in path.name
                or not fsutil.plain_dir(frames) or not fsutil.plain_file(path) or path.stat().st_nlink != 1):
            return None
        with path.open("rb") as stream:
            data = stream.read(report.MAX_FRAME_BYTES + 1)
    except (OSError, ValueError):
        return None
    if (len(data) > report.MAX_FRAME_BYTES or len(data) != saved.get("bytes", len(data))
            or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9")):
        return None
    return client.Capture(data, saved.get("frame"), saved.get("gameTime"), saved.get("capturePath"),
                          saved.get("brightness"), saved.get("fade"), saved.get("mainMs"))


class Server:
    """The state behind the tools: the attached run, its lease and the jobs."""

    def __init__(self, paths=None, game=None):
        self._paths = paths
        self._game = game
        self.handle = None
        self.held = False
        self.jobs = {}
        self._seq = 0
        self._lock = threading.RLock()
        self._ctx = None
        self._tokens = []

    @property
    def paths(self):
        if self._paths is None:
            self._paths = config.load(game=self._game) if self._game is not None else config.load()
        return self._paths

    def _paths_for(self, game=""):
        if not game or game == self.paths.game:
            return self.paths
        return config.load(game=game)

    # --- the run ---

    def run(self, lease=False):
        """The attached run, attaching to the live one when there is none. With lease, a held run is refused."""
        with self._lock:
            job = self.owner()
            if job is not None and job.thread is not threading.current_thread():
                raise ToolFail("busy", "job %s (%s) is running and owns the game; status with job=%s follows it"
                               % (job.id, job.kind, job.id))
            if self.handle is not None and self.handle.proc.wait(0):
                self.drop()
            if self.handle is not None and not self.held and launcher.is_held(self.handle.run_dir):
                self.drop(release=False)         # rp stop has held it since: attach again, without the lease
            if self.handle is None:
                try:
                    handle, held = launcher.attach(self.paths), False
                except launcher.LaunchError as e:
                    if HELD_TEXT not in str(e):
                        raise
                    handle, held = launcher.attach(self.paths, lease=False), True
                self.keep(handle, held)
            if lease and self.held:
                raise self.held_error()
            return self.handle

    def held_error(self):
        return ToolFail("held", "run %s is %s; rp stop %s --yes ends it, and that is Mentalize's call"
                        % (self.handle.run_id, HELD_TEXT, self.handle.run_id))

    def owner(self):
        """The running job that launches games itself, if there is one: nothing else may attach meanwhile."""
        return next((j for j in self.jobs.values() if j.kind in OWNING_JOBS and j.thread is not None
                     and j.thread.is_alive()), None)

    def keep(self, handle, held=False):
        with self._lock:
            self.handle, self.held = handle, held
            handle.client.who = "mcp"
            token = getattr(handle.client, "_token", None)
            if isinstance(token, str) and token and token not in self._tokens:
                self._tokens.append(token)

    def drop(self, release=True):
        with self._lock:
            handle, held, self.handle, self.held = self.handle, self.held, None, False
        release = release and not held       # a held run keeps its lease: the watcher renews it for the hold
        if handle is not None:
            try:
                handle.close(release=release)
            except (client.RunPilotError, OSError):
                pass                         # the game is gone, and its lease with it

    def close(self):
        """A clean exit gives the lease back, which ends the act and autopilot jobs started under it."""
        self.drop(release=True)

    def state_line(self):
        if self.handle is None:
            return "no run is live"
        if self.held:
            return "run %s is %s (rp stop %s --yes ends it)" % (self.handle.run_id, HELD_TEXT, self.handle.run_id)
        if self.handle.keeper is not None and not self.handle.keeper.live():
            return "run %s is attached, but its lease has lapsed; it is taken again once it is free" % self.handle.run_id
        return "run %s is attached, lease held" % self.handle.run_id

    def game(self, command, args=None, timeout_s=steps.CALL_S):
        """One mutating call through the step runner, which waits out a stalled game."""
        return steps.Runner(self.run(lease=True)).call(command, args or {}, timeout_s=timeout_s)

    # --- results ---

    def clean(self, text):
        if self._ctx is None:
            self._ctx = redact.Context.load(self.paths)
        ctx = dataclasses.replace(self._ctx, tokens=tuple(dict.fromkeys(self._ctx.tokens + tuple(self._tokens))))
        return redact.text(text, ctx)

    def reply(self, lines, nxt=None, image=None, not_over=None):
        """not_over is a run that isn't attached while its game may still be there: nothing else can start yet."""
        if nxt is None:
            nxt = ("status",) if not_over else NEXT_NONE if self.handle is None else NEXT_HELD if self.held else NEXT_RUN
        head = self.clean("run %s isn't over yet, and it isn't attached" % not_over if not_over else self.state_line())
        tail = "next: " + ", ".join(nxt)
        body = self.clean("\n".join(str(line) for line in lines))
        room = MAX_CHARS - len(head) - len(tail) - 2
        if len(body) > room:
            note = "\n... cut: %d more characters; ask for less at a time"
            keep = max(0, room - len(note) - 8)
            body = body[:keep] + note % (len(body) - keep)
        text = "\n".join(part for part in (head, body, tail) if part)
        content = [TextContent(type="text", text=text[:MAX_CHARS])]
        if image is not None:
            content.append(ImageContent(type="image", data=base64.b64encode(image).decode("ascii"),
                                        mimeType="image/jpeg"))
        return CallToolResult(content=content, isError=False)

    def error(self, e):
        kind, message = kind_of(e)
        text = self.clean("%s: %s" % (kind, " ".join(str(message).split())))
        return CallToolResult(content=[TextContent(type="text", text=text[:MAX_CHARS])], isError=True)

    def guard(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:               # a tool answers every failure as text; nothing reaches the transport
            try:
                return self.error(e)
            except Exception as again:
                return CallToolResult(content=[TextContent(type="text", text="internal: %s" % type(again).__name__)],
                                      isError=True)

    # --- jobs ---

    def start(self, kind, work, wait_s):
        """Runs work(job) on a thread of its own and waits up to wait_s for it. job.say(text) is for status."""
        with self._lock:
            running = next((j for j in self.jobs.values() if j.thread.is_alive()), None)
            if running is not None:
                raise ToolFail("busy", "job %s (%s) is still running; status with job=%s follows it"
                               % (running.id, running.kind, running.id))
            self._seq += 1
            job = Job("j%d" % self._seq, kind)

            def body():
                try:
                    job.result = work(job)
                except Exception as e:       # kept for the tool call that reads the job
                    job.error = e
            job.thread = threading.Thread(target=body, name="rp-mcp-%s" % job.id, daemon=True)
            self.jobs[job.id] = job
            job.thread.start()
        return self.follow(job, wait_s)

    def follow(self, job, wait_s):
        job.thread.join(wait_cap(wait_s))
        if job.thread.is_alive():
            return self.reply(["job %s (%s) is running, %d s so far" % (job.id, job.kind, time.monotonic() - job.started)]
                              + list(job.said)
                              + ["follow it with status: job=%s, wait_s up to %d" % (job.id, MAX_WAIT_S)], nxt=("status",))
        if job.error is not None:
            raise job.error
        return job.result

    def cli(self, argv, progress=None, game=""):
        """A CLI command's lines, without their time stamps. A `failed:` line becomes the tool's error. The lines a long
        command says on its way go to progress instead: a reply has room for the outcome only.
        Flags are _Flag values; any other argument is a caller's value, and one that starts with a dash is
        refused: argparse would read it as a flag, and -h prints help onto stdout, which is the MCP channel."""
        for arg in argv:
            if not isinstance(arg, _Flag) and str(arg).startswith("-"):
                raise ToolFail("invalid_request", "a value can't start with a dash: %s" % str(arg)[:40])
        target_game = game or self.paths.game
        full_argv = ([_Flag("--game"), target_game] if target_game and target_game != games.DEFAULT_GAME else []) + list(argv)
        out = io.StringIO()
        # argparse's own text goes to a stream of this call's. Swapping sys.stdout and sys.stderr for the call
        # would be shared by every thread: a background job's command and a direct one that overlap and end in
        # the other order would leave the process writing into a buffer nobody reads.
        try:
            code = cli.main([str(a) for a in full_argv], out=out, stdin=io.StringIO(), messages=io.StringIO(), progress=progress)
        except SystemExit:                       # argparse refused the arguments; its text stays off the channel
            raise ToolFail("invalid_request", "the arguments were refused")
        lines = [_STAMP.sub("", line) for line in out.getvalue().splitlines()]
        for line in lines:
            if line.startswith("failed: "):
                raise ToolFail("held" if code == 3 else "failed", line[len("failed: "):])
        if code == 2 and not lines:
            raise ToolFail("invalid_request", "the arguments were refused")
        return code, lines

    # --- the tools ---

    def list_games(self):
        lines = []
        for g in games.list_games(repo_root=self.paths.repo_root):
            lines.append("%s: %s [connector=%s, tier=%d, status=%s, launch=%s, save=%s]" % (
                g.id, g.name, g.connector, g.tier, g.status, g.launch.provider, g.safety.save_mode))
        return self.reply(lines or ["no games registered"])

    def status(self, job="", wait_s=0, game=""):
        if job:
            if job not in self.jobs:
                raise ToolFail("invalid_request", "no job %s; this server has %s" % (job, ", ".join(self.jobs) or "none"))
            return self.follow(self.jobs[job], wait_s)
        paths = self._paths_for(game)
        lines, not_over = [], None
        info = lab.lock_info(paths)
        lines.append("game %s: the lab is unlocked" % paths.game if info is None else
                     "game %s: the lab is locked by run %s (%s)"
                     % (paths.game, info.get("runId"), "watcher running" if info.get("alive") else "its holder is gone"))
        kept_id, kept_rec = launcher.find_kept(paths)
        if kept_rec is not None:
            state = kept_rec.get("state")
            if state == "title":
                runs = kept_rec.get("runs") or 0
                lines.append("run %s is kept at the title (%d run%s played); quit ends it"
                             % (kept_id, runs, "" if runs == 1 else "s"))
            elif state == "failed":
                lines.append("run %s was left open after a failed step; quit ends it" % kept_id)
            elif state == "starting":
                lines.append("run %s is starting in the background; quit ends it" % kept_id)
        if self.owner() is None:                 # a launch or scenario job owns its game: say so and don't touch it
            try:
                handle = self.run()
            except launcher.LaunchError as e:
                # The run that holds the lab, if there is one: an older run's clean save check says nothing about it.
                run_id = launcher.live_run(self.paths)
                if run_id is not None and launcher.orphaned_run(self.paths, run_id):
                    run_id = None
                ended = launcher.ended_report(self.paths, run_id)
                lines.append(ended[0] if ended is not None else str(e))
                not_over = run_id if ended is None else None
            else:
                try:
                    health = handle.client.health()
                    lines.append("game pid %d, frame %s, owner %s, %s%s" % (
                        handle.pid, health.get("frame"), health.get("owner"),
                        "ready" if health.get("ready") else "not ready", ", stalled" if health.get("stalled") else ""))
                except client.RunPilotError as e:
                    lines.append("the game didn't answer: %s" % e.kind)
        for j in self.jobs.values():
            if j.thread.is_alive():
                lines.append("job %s (%s) is running, %d s so far" % (j.id, j.kind, time.monotonic() - j.started))
        return self.reply(lines, not_over=not_over)

    def launch(self, profile, reason="", label="", wait_s=60, game="", allow_experimental=False):
        if not isinstance(reason, str) or not reason.strip():
            raise ToolFail("invalid_request", "launch needs a reason: one line on why this run is needed (it is logged)")
        target_paths = self._paths_for(game)
        # The attached or live run of the server's own game is checked first: switching to another game while one
        # is attached would leave quit and the save check working on the wrong game's folders. A launch of another
        # game that is refused, here or in its job, puts the server back on its own game.
        before = None

        def back():
            if before is not None:
                with self._lock:
                    self._paths, self._game, self._ctx = before
        for switch in (False, True):
            if switch:
                if not game or game == self.paths.game:
                    break
                with self._lock:
                    before = (self._paths, self._game, self._ctx)
                    self._paths, self._game, self._ctx = target_paths, game, None
            try:
                live = self.run()
            except launcher.LaunchError:
                live = None
            if live is not None:
                refused = self.held_error() if self.held else ToolFail("busy", "run %s is live; quit it first" % live.run_id)
                back()
                raise refused

        def work(job):
            late = []                          # what changed after the last crash: a failed launch has to say it too
            try:
                extra = {"allow_experimental": True} if allow_experimental else {}
                handle = launcher.launch(self.paths, profile, label=label, reason=reason.strip(),
                                         say=late.append, **extra)
            except BaseException as e:
                back()
                raise with_late(late, e)
            self.keep(handle)
            return self.reply(late + ["run %s is ready (game pid %d)" % (handle.run_id, handle.pid)])
        return self.start("launch", work, wait_s)

    def quit(self, wait_s=60):
        handle = self.run(lease=True)

        def work(job):
            result = launcher.stop(self.paths, handle, say=job.say)      # never yes: answering a hold is Mentalize's call
            if result.get("held"):
                with self._lock:
                    self.held = True
                why = ("the Steam check failed (%s), so the run is held as if Steam's cloud copy changed"
                       % result["steam_error"] if result.get("steam_error") else
                       "Steam's cloud copy changed during the run: %s" % ", ".join(result.get("steam_changed") or []))
                lines = [why, "the game is %s. STOP and tell Mentalize: only rp stop %s --yes, on his yes, ends it"
                         % ("paused" if result.get("paused") else "not paused", handle.run_id)]
                if result.get("unwatched"):
                    lines.append("its watcher is gone, so nothing keeps the hold: the game ends itself once its lease "
                                 "lapses, and Steam uploads then. Decide now")
                return self.reply(lines)
            lines = [launcher.exit_text(result),
                     launcher.failure_text(result.get("failure") or "run %s is collected" % handle.run_id, result,
                                           handle.run_id)]
            if result.get("running"):
                lines.append("STOP and tell Mentalize: the game couldn't be stopped")
            elif not result.get("closing") and not launcher.unchanged(result.get("diff")):
                lines.append("STOP and tell Mentalize: the save check did not come back clean")
            self.drop(release=False)                              # the stop has given the lease back
            return self.reply(lines, not_over=handle.run_id if result.get("running") or result.get("closing") else None)
        return self.start("quit", work, wait_s)

    def run_start(self, survivor="", seed=None, stage=None, options=None, wait_s=60):
        args = dict(options or {})
        cat = catalog.for_game(self.paths.game)
        if cat.session_command == "run.start":
            for name, value in (("survivor", survivor), ("seed", seed), ("stage", stage)):
                if value is not None:
                    args[name] = value
        else:
            if "mode" not in args:
                args["mode"] = "singleplayer"
            if seed is not None and "seed" not in args:
                args["seed"] = seed
            if stage is not None and "level" not in args:
                args["level"] = stage
        handle = self.run(lease=True)

        def work(job):
            runner = steps.Runner(handle)
            manifest = runner.call(cat.session_command, args, timeout_s=scenario.RUN_START_S)
            ready = manifest.get("ready") if isinstance(manifest, dict) else None
            if ready is not True:
                runner.settle()
            # In the first line, because a long mod list is cut and the manifest has it at its end.
            return self.reply(["the run started and the player can act" if ready is True else
                               "the run started, but the player can't act yet: %s"
                               % (manifest.get("notReady") or "the game gave no reason") if ready is False else
                               "the run started, but the game didn't say whether the player can act", compact(manifest)])
        return self.start("run_start", work, wait_s)

    def setup(self, command, args=None):
        allowed = catalog.for_game(self.paths.game).setup_commands
        if command not in allowed:
            raise ToolFail("invalid_request", "setup takes %s" % ", ".join(sorted(allowed)))
        return self.reply(["%s: %s" % (command, compact(self.game(command, args, setup_deadline(command, args))))])

    def act(self, steps_, wait_s=60):
        if not isinstance(steps_, list) or not steps_:
            raise ToolFail("invalid_request", "act takes a list of steps (PROTOCOL section 4.1)")
        self.run(lease=True)
        deadline = ACT_S + steps.act_seconds(steps_)        # waits, holds and walks are on top of the list's own
        return self.start("act", lambda job: self.reply(["act: %s" % compact(self.game("act", {"steps": steps_}, deadline))]),
                          wait_s)

    def autopilot(self, action="status", options=None, wait_s=60):
        if action not in ("start", "status", "stop"):
            raise ToolFail("invalid_request", "autopilot takes start, status or stop")
        if action == "status":
            return self.reply(["autopilot: %s" % compact(self.run().client.call("autopilot.status", {}))])
        handle = self.run(lease=True)
        if action == "stop":
            # Straight to the game: the start job is still running here and ends with the summary.
            result = handle.client.call("autopilot.stop", {}, lease_id=handle.keeper.lease_id)
            return self.reply(["autopilot stop: %s" % compact(result)], nxt=("status",))
        options = dict(options or {})
        if "timeout_s" in options and not (steps._num(options["timeout_s"]) and options["timeout_s"] > 0):
            raise ToolFail("invalid_request", "options.timeout_s must be a number of seconds over 0")
        deadline = options.pop("timeout_s", AUTOPILOT_S)
        return self.start("autopilot", lambda job: self.reply(
            ["autopilot: %s" % compact(self.game("autopilot.start", options, deadline))]), wait_s)

    def do(self, steps_, wait_s=60):
        plan = do.check(steps_)                              # a wrong step fails here, before any is played
        handle = self.run(lease=True)
        room = max(40, LIST_CHARS // len(plan) - 40)         # every step's answer gets its share of the reply

        def work(job):
            lines = []

            def told(n, step, seconds, answer):
                lines.append(do.line(n, step, seconds, answer, self.clean, room))
                job.say(lines[-1])
            try:
                do.play(handle, plan, told)
            except do.Stopped as e:
                before = "; played before it: " + "; ".join(lines) if lines else ""
                raise ToolFail(kind_of(e.__cause__)[0], "%s%s" % (e, before)) from e
            return self.reply(lines)
        return self.start("do", work, wait_s)

    def observe(self, sections=None, detail="brief", image=False):
        handle = self.run()
        args = {"detail": detail}
        if sections:
            args["sections"] = list(sections)
        lines, data = [], None
        if image:
            lease = handle.keeper.lease_id if handle.keeper is not None else None
            # The plugin's timestamp is only precise to a second. Keep consecutive observations distinct.
            name = "observe-" + secrets.token_hex(8)
            try:
                saved = handle.client.call("capture.save", {"name": name}, lease_id=lease)
                shot = _saved_capture(handle.run_dir, saved)
                if shot is not None:
                    lines.append("frame saved: %s" % saved["path"])
                else:
                    lines.append("the saved frame couldn't be verified")
            except client.RunPilotError as e:
                lines.append("the frame wasn't saved: %s" % e.kind)
                shot = None
            if shot is None:
                lines.append("showing an unsaved live capture")
                shot = handle.client.capture_frame()
            data = shot.data
            black = picture.black(shot.brightness, shot.fade)
            lines.append("image: frame %s, t=%s%s" % (shot.frame, shot.game_time, "; " + black if black else ""))
        lines.append(compact(handle.client.call("state.get", args)))
        return self.reply(lines, image=data)

    @staticmethod
    def _page(rows):
        """The (seq, line) rows that fit a listing: (lines shown, the last seq shown, how many were left out)."""
        shown, used, last = [], 0, None
        for seq, line in rows:
            if used + len(line) + 1 > LIST_CHARS:
                break
            shown.append(line)
            used += len(line) + 1
            last = seq
        return shown, last, len(rows) - len(shown)

    def _listing(self, rows, nxt, dropped, extra=()):
        # Rows are measured as they will be sent: redaction can make a line longer (a short name becomes
        # "<profile name>"), and a page measured before it could lose its cursor line to the cut in reply.
        rows = [(seq, self.clean(line)) for seq, line in rows]
        shown, last, left = self._page(rows)
        lines = shown + list(extra)
        if left:
            lines.append("showed %d of %d; ask again with after=%s" % (len(shown), len(rows), last if last is not None else nxt))
        else:
            lines.append("cursor: %s" % nxt)
        if dropped:
            lines.append("%d older ones were dropped by the game" % dropped)
        return self.reply(lines)

    def events(self, after=0, kinds=None, wait_s=0):
        got, nxt, dropped = self.run().client.events(after=after, wait_ms=int(wait_cap(wait_s) * 1000),
                                                     kinds=list(kinds) if kinds else None)
        rows = [(e.get("seq"), "%s %s %s" % (e.get("seq"), e.get("kind"), self.clean(compact(e.get("data") or {}))[:160]))
                for e in got]
        return self._listing(rows, nxt, dropped)

    def logs(self, after=0, min_level="", sig="", plugin=""):
        got, nxt, dropped, summary = self.run().client.logs(after=after, min=min_level or None, sig=sig or None,
                                                            plugin=plugin or None)
        rows = [(r.get("seq"), "%s [%s] %s: %s%s" % (r.get("seq"), r.get("level"), r.get("source"),
                                                     self.clean(" ".join(str(r.get("text") or "").split()))[:200],
                                                     " x%s" % r["repeat"] if (r.get("repeat") or 1) > 1 else ""))
                for r in got]
        return self._listing(rows, nxt, dropped, extra=["errors: %s" % self.clean(compact(summary))[:300]])

    def check(self, file="", set_id="", game=""):
        if file:
            sc = scenario.Scenario.load(file)
            extra = "" if sc.game == games.DEFAULT_GAME else " (%s)" % sc.game
            return self.reply(["valid: %d variants, %d phases, %d checks%s" % (
                len(sc.variant_names), len(sc.phases), sc.check_count, extra)] + sc.missing_pictures)
        if not set_id:
            raise ToolFail("invalid_request", "check takes a scenario file to validate or a result set to read")
        paths = self._paths_for(game)
        rs = report.load(paths, set_id)
        word, sentence = report.overall(rs)
        lines = ["%s: %s" % (word, sentence)]
        bad = [(name, r) for name, rows in (rs.get("rows") or {}).items() for r in rows if checks.stands_out(r)]
        for name, r in sorted(bad, key=lambda x: not checks.is_cause(x[1])):
            lines.append("%s %s %s: %s" % (name, r["status"], r.get("name"), "; ".join((r.get("evidence") or [])[:1])))
        for name, rows in (rs.get("rows") or {}).items():
            looks = checks.looks(rows)
            if looks:
                lines.append("%s %s" % (name, looks))
        return self.reply(lines)

    def scenario_run(self, file, variants=None, phases=None, times=1, fresh=False, keep=False, keep_on_fail=False,
                     prelaunch=False, wait_s=60, allow_experimental=False):
        if fresh and keep:
            raise ToolFail("invalid_request",
                           "fresh and keep can't be used together: fresh is for a final verdict, and a kept game never gives one")
        try:
            live = self.run()
        except launcher.LaunchError:
            live = None
        if live is not None:
            if self.held:
                raise self.held_error()
            kept = launcher.kept_info(self.paths, live.run_id)
            if kept is not None and kept.get("state") in ("title", "starting"):
                self.drop(release=True)          # let scenario_run reuse or stop and replace the warm game
            else:
                raise ToolFail("busy", "run %s is live; quit it first, because a scenario launches its own games" % live.run_id)
        files = [file] if isinstance(file, str) else list(file)
        for name in files:
            rounds.Job(scenario.Scenario.load(name), variants, phases)       # a broken file or a wrong name fails here
        argv = [_Flag("scenario"), _Flag("run")] + files
        if times != 1:
            argv += [_Flag("--times"), times]
        for flag, names in (("--variant", variants), ("--phase", phases)):
            for name in names or []:
                argv += [_Flag(flag), name]
        argv += [_Flag("--fresh")] * bool(fresh)
        argv += [_Flag("--keep")] * bool(keep)
        argv += [_Flag("--keep-on-fail")] * bool(keep_on_fail)
        argv += [_Flag("--prelaunch")] * bool(prelaunch)
        argv += [_Flag("--allow-experimental")] * bool(allow_experimental)

        def work(job):
            late = []                          # said on the way, but the reply has to have it

            def progress(line):
                if launcher.LAST_RUN in line:
                    late.append(line)
                job.say(line)
            try:
                code, lines = self.cli(argv, progress=progress)
            except Exception as e:
                raise with_late(late, e)
            lines = late + lines
            if code == 3:
                # first, because a long reply loses its end
                lines.insert(0, "STOP and tell Mentalize: a run is held, and only his rp stop --yes ends it")
            _, after_kept = launcher.find_kept(self.paths)
            nxt = ("observe", "do", "events", "logs", "quit", "scenario_run", "status") \
                if after_kept is not None else ("report", "check", "status")
            return self.reply(lines, nxt=nxt)
        return self.start("scenario_run", work, wait_s)

    def report(self, set_id, ring=False, title="", note="", keep=False, game=""):
        argv = [_Flag("report"), set_id] + [_Flag("--ring")] * bool(ring) + [_Flag("--keep")] * bool(keep)
        for flag, value in ((_Flag("--title"), title), (_Flag("--note"), note)):
            if value:
                argv += [flag, value]
        return self.reply(self.cli(argv, game=game)[1])

    def profile_create(self, name, source="Default", kind="minimal", packages=None, sideloads=None, replace=False,
                       wait_s=60, game=""):
        argv = [_Flag("profile"), _Flag("create"), name, _Flag("--kind"), kind, _Flag("--source"), source]
        if packages:
            argv += [_Flag("--packages")] + list(packages)
        if sideloads:
            argv += [_Flag("--sideloads")] + list(sideloads)
        argv += [_Flag("--replace")] * bool(replace)
        return self.start("profile_create", lambda job: self.reply(self.cli(argv, game=game)[1]), wait_s)

    def profile_toggle(self, name, file, on, game=""):
        return self.reply(self.cli([_Flag("profile"), _Flag("toggle"), name, _Flag("--file"), file,
                                    _Flag("--on" if on else "--off")], game=game)[1])


def build(server):
    """The FastMCP app over server. A tool's body runs on a worker thread, so a long wait doesn't stop the loop."""
    app = FastMCP("runpilot", instructions=(
        "RunPilot drives modded and unmodded games on isolated lab profiles, offline and single-player. Call games to "
        "see connected games, connectors and tiers. Launch only for a task Mentalize gave that needs an in-game check. "
        "After every "
        "quit, the save line must say nothing changed; if it doesn't, or a run is held, stop and report."))

    def tool(fn):
        @functools.wraps(fn)
        async def run(*args, **kwargs):
            return await anyio.to_thread.run_sync(functools.partial(server.guard, fn, *args, **kwargs))
        app.add_tool(run, name=fn.__name__, description=" ".join((fn.__doc__ or "").split()))
        return fn

    @tool
    def games() -> CallToolResult:
        """List registered games, their connectors, capability tiers, safety status, launch provider and save mode."""
        return server.list_games()

    @tool
    def status(job: str = "", wait_s: float = 0, game: str = "") -> CallToolResult:
        """Lab, game, run and lease state. With job, waits up to wait_s (90 at most) for that job and gives its result."""
        return server.status(job, wait_s, game=game)

    @tool
    def profile_create(name: str, source: str = "Default", kind: str = "minimal", packages: Optional[list[str]] = None,
                       sideloads: Optional[list[str]] = None, replace: bool = False, wait_s: float = 60,
                       game: str = "") -> CallToolResult:
        """Build a minimal or mirror lab profile from a mod-manager profile. packages are package folder names;
        each sideload is 'src|package folder under the profile's BepInEx|md5'."""
        return server.profile_create(name, source, kind, packages, sideloads, replace, wait_s, game=game)

    @tool
    def profile_toggle(name: str, file: str, on: bool, game: str = "") -> CallToolResult:
        """Turn a mod or patcher of a lab profile on or off; file is its folder or DLL under the profile."""
        return server.profile_toggle(name, file, on, game=game)

    @tool
    def launch(profile: str, reason: str = "", label: str = "", wait_s: float = 60, game: str = "",
               allow_experimental: bool = False) -> CallToolResult:
        """Launch a lab profile and attach. reason is required and logged. game selects a registered game id."""
        return server.launch(profile, reason, label, wait_s, game=game, allow_experimental=allow_experimental)

    @tool
    def quit(wait_s: float = 60) -> CallToolResult:
        """Stop the game, check the saves and report. A run that gets held stays for Mentalize to decide."""
        return server.quit(wait_s)

    @tool
    def run_start(survivor: str = "", seed: Optional[int] = None, stage: Optional[str] = None,
                  options: Optional[dict] = None, wait_s: float = 60) -> CallToolResult:
        """Start a single-player run/session. For RoR2 pass survivor/seed/stage; for other games (e.g. R.E.P.O.)
        survivor is optional and stage maps to level, with extra args in options."""
        return server.run_start(survivor, seed, stage, options, wait_s)

    @tool
    def setup(command: str, args: Optional[dict] = None) -> CallToolResult:
        """One setup command with its arguments: items.give, spawn, player.god, director.set, money.set, stage.set,
        stopwatch.set, time.scale, config.set, player.respawn, player.teleport and the like."""
        return server.setup(command, args)

    @tool
    def act(steps: list[dict], wait_s: float = 60) -> CallToolResult:
        """A list of direct-control steps: hold, tap, release, move, move_to, look, interact, choose, wait,
        wait_for, key_item_cycle."""
        return server.act(steps, wait_s)

    @tool
    def autopilot(action: str = "status", options: Optional[dict] = None, wait_s: float = 60) -> CallToolResult:
        """Autopilot start, status or stop. start is a job: follow it with status. options for start: until
        ({stage: N}, {seconds: N} or {event: kind, match: {field: value}}), loot (full, near or none: how much of
        the round goes into chests and items), speed (1 to 3, the game's time scale for the round) and timeout_s
        (real seconds). act and setup are busy while it runs."""
        return server.autopilot(action, options, wait_s)

    @tool
    def do(steps: list[dict], wait_s: float = 60) -> CallToolResult:
        """Play a list of scenario steps in the live run, one after another: teleport, spawn, look, tap, hold, move, act,
        wait, wait_for, assert_near, mark, respawn, sample, capture, console, give, god, autopilot and call, as in
        [{tap: special}, {wait_for: {event: kill, timeout_s: 10}}, {call: {command: state.get}}]. The whole list is
        checked first; a step that fails ends it. The game stays open. It is a job: follow it with status."""
        return server.do(steps, wait_s)

    @tool
    def observe(sections: Optional[list[str]] = None, detail: str = "brief", image: bool = False) -> CallToolResult:
        """State sections of the game. image=true returns the saved JPEG or a labelled unsaved live fallback."""
        return server.observe(sections, detail, image)

    @tool
    def events(after: int = 0, kinds: Optional[list[str]] = None, wait_s: float = 0) -> CallToolResult:
        """Events since a cursor, optionally only some kinds, waiting up to wait_s for one."""
        return server.events(after, kinds, wait_s)

    @tool
    def logs(after: int = 0, min: str = "", sig: str = "", plugin: str = "") -> CallToolResult:
        """Log records since a cursor, filtered by lowest level, signature or plugin, with the error table."""
        return server.logs(after, min, sig, plugin)

    @tool
    def check(file: str = "", set_id: str = "", game: str = "") -> CallToolResult:
        """Validate a scenario file, or read a result set's verdict, failing rows and frames a person has to judge."""
        return server.check(file, set_id, game=game)

    @tool
    def scenario_run(file: Union[str, list[str]], variants: Optional[list[str]] = None,
                     phases: Optional[list[str]] = None, times: int = 1, fresh: bool = False,
                     keep: bool = False, keep_on_fail: bool = False, prelaunch: bool = False,
                     wait_s: float = 60, allow_experimental: bool = False) -> CallToolResult:
        """Run one scenario file or several (all variants, or the ones named), each times over. Runs that need the same
        game share one; fresh=true gives each its own launch, which is the final proof. keep=true leaves the last game
        warm at the title for the next command (never gives the final verdict; quit ends it). keep_on_fail=true leaves
        a failed step's run open for inspection. prelaunch=true starts the next launch right after a clean stop while
        results are read. phases plays only those, for a quick look that is never a pass."""
        return server.scenario_run(file, variants, phases, times, fresh, keep, keep_on_fail, prelaunch, wait_s,
                                   allow_experimental=allow_experimental)

    @tool
    def report(set_id: str, ring: bool = False, title: str = "", note: str = "", keep: bool = False,
               game: str = "") -> CallToolResult:
        """Write a result set's report and its TESTING.md and issue-comment drafts; ring=true also puts the page
        on the Agentic OS ring. Drafts are never posted."""
        return server.report(set_id, ring, title, note, keep, game=game)

    return app


def main():
    cli.clean_stderr()                   # the client keeps what this writes there in a log of its own
    server = Server()
    atexit.register(server.close)
    try:
        build(server).run()
    finally:
        server.close()
    return 0
