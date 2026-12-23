"""Plays scenarios: which runs share a game, and the games one after another.

A launch takes the better part of a minute and the next run in the same game a few seconds, so runs that need the same
profile, files, level and start share a game, through run.end. Whatever leaves doubt gets a fresh launch: an
error, an unlock or a death without a verified benchmark reset. Nothing is played after a save check that isn't
clean, nor after a run whose plugin settings may not be back: the mods keep them in the lab's profile, so the next launch would start with them. Each set is graded
and written after every run, and again when its game has stopped and the save check is in. A game that crashed gets a
second save check minutes later, and that one counts for every run it played."""

import contextlib
import dataclasses
import hashlib
import json
import math
import os
import time
from datetime import datetime
from pathlib import Path

from . import (baseline, boots, checks, client, config, consolenames, issuewatch, jsonio, lab, launcher, procs, profiles,
               ready, redact, scenario, sight, steps, watch)

RUNS_PER_GAME = 4             # more than this in one game hasn't been tried
FREE_MB = 3000                # below this a game that has grown isn't kept for another run: the PC needs that memory back
GROWN_MB = 1000               # that much more than at its first run; a fresh game takes the rest again anyway
FAILED_LAUNCHES = 2           # after this many in a row for the same game, the rest of its runs aren't tried
RUN_END_S = 120               # run.end itself gives the title 60 s
SETTLE_WAIT_S = launcher.QUIET_S + 120       # a crashed run's last save check comes about QUIET_S after it
SETTLE_POLL_S = 2
CLOUD_CHANGED = "Steam's cloud copy changed"
TO_COME = "the last one, after Steam settles, hasn't come yet"
LAUNCH_ERRORS = (launcher.LaunchError, profiles.ProfileError, lab.LabError, baseline.BaselineError,
                 client.RunPilotError, procs.ProcError, config.ConfigError, config.UnsafePathError)
READ_ONLY_COMMANDS = frozenset((
    "game.status", "state.get", "state.peek", "state.sample", "state.wait",
    "skills.ready", "combat.read", "capture.save", "autopilot.status", "events.watch",
))


def now():
    return datetime.now().astimezone()


def _named(wanted, known, what):
    unknown = [n for n in wanted or () if n not in known]
    if unknown:
        raise scenario.ScenarioError("no %s named %s; the scenario has %s" % (what, ", ".join(unknown), ", ".join(known)))
    return list(dict.fromkeys(wanted)) if wanted else list(known)


class Job:
    """One result set to play: a scenario, and the variants and phases of it to play (all, unless some are named).
    Named phases bring those they stand on: one called setup always, and the ones their needs name."""

    def __init__(self, sc, variants=None, phases=None, extra_rows=None, *, reuse_after_loss=False):
        self.reuse_after_loss = reuse_after_loss  # internal to benchmark, never loaded from scenario text
        self.extra_rows = extra_rows      # checks specific to this job, included before any verdict is written
        self.sc, self.rs = sc, None
        self.prepared = None              # what making the lab ready for it did, once that was asked
        self.refused = None               # why it couldn't be, and so why this job isn't played
        self.variants = _named(variants, sc.variant_names, "variant")
        named = _named(phases, list(sc.phases), "phase")
        wanted = set(named) | ({"setup"} & set(sc.phases))
        for p in reversed(list(sc.phases)):            # a phase needs only phases before it, so one pass finds them all
            if p in wanted:
                wanted |= set(sc.needs.get(p, ()))
        self.phases = [p for p in sc.phases if p in wanted]
        self.brought = [p for p in self.phases if p not in named]
        self.partial = len(self.phases) < len(sc.phases)


class _Run:
    """One run to play: a variant of a job. v is its result once it began."""

    def __init__(self, job, variant, attempt=1):
        self.job, self.variant, self.attempt, self.v = job, variant, attempt, None
        self.done = False                 # it was played to its end, or to its error
        self.runner = None                # what plays it
        self.back = False                 # run.end was sent for it
        self.refused = None               # (phase or None, error) when the game refused a request as wrong
        self.after_loss = False
        self.step_failed = False          # a step failed during this run (for --keep-on-fail)
        sc = job.sc
        self.kind = json.dumps([sc.profile, sc.run.get("level") == "L1", sorted(scenario.toggles(sc, variant).items()),
                                sc.start], sort_keys=True)

    def __str__(self):
        return "%s %s" % (self.job.sc.name, self.variant)


class _SavedCursor:
    """Event and log cursors carried over from a kept game's previous command."""

    def __init__(self, cursors):
        cursors = cursors if isinstance(cursors, dict) else {}
        self.event_cursor = int(cursors.get("event") or 0)
        self.log_cursor = int(cursors.get("log") or 0)
        at = cursors.get("logAt")
        self.log_at = (int(at[0]), int(at[1])) if isinstance(at, (list, tuple)) and len(at) == 2 else (0, 0)


class _Game:
    """A launched game and the runs played in it."""

    def __init__(self, handle, allowed, toggles, toggled_plugins, launch_s, reused=False,
                 prior_runs=0, kept_sets=(), first_private_mb=None, startup_logs=(), first_run=None, collect=()):
        self.collect = list(collect)      # what was snapshotted before this process started
        self.handle, self.allowed, self.launch_s = handle, allowed, launch_s
        self.toggles, self.toggled_plugins = toggles, toggled_plugins
        self.reused = reused
        self.prior_runs = prior_runs
        self.kept_sets = list(kept_sets)
        self.first_private_mb = first_private_mb
        self.startup_logs = list(startup_logs)
        self.first_run = first_run
        self.kept_open = None             # "failed" or "title" when left open instead of stopping
        self.played, self.starts, self.runner, self.died = [], [], None, False
        self.boot = None                  # (logs, events, logs_dropped, events_dropped) before first run.start: every run's
        self.tested = {}                  # what ready.tested found: build, saved settings, and error if it's another game
        try:
            self.hello = handle.client._get("/v1/hello")["result"]
        except client.RunPilotError:
            self.hello = None


def play(paths, jobs, fresh=False, say=None, prepare=True, keep=False, keep_on_fail=False, prelaunch=False,
         allow_experimental=False):
    """Plays the jobs, each into its own result set (lab/results/<setId>/results.json), in as few games as they allow;
    fresh gives every run its own. say gets a line at each stage. Before a job's first game the lab is made ready for
    it (ready.make, which takes prepare); a job that it can't be made ready for isn't played, and its refused says why.
    With keep, the last game stays warm at the title for the next command (never gives the final verdict). With
    keep_on_fail, a failed step leaves its run open for inspection until rp stop. With prelaunch, a new launch starts
    right after a clean stop while the last result is graded and read.
    Returns the sets that began, in order, and why nothing more may be played (None when nothing is wrong). That can
    come from the very last game as well, with everything played."""
    return _Player(paths, jobs, fresh, say or (lambda text: None), prepare,
                   keep=keep, keep_on_fail=keep_on_fail, prelaunch=prelaunch,
                   allow_experimental=allow_experimental).play()


def settle(paths, run_id, say=None):
    """Waits until a run whose launch failed lets go of the lab, as play does before its next game. Returns why nothing
    more may be played, or None: its last save check counts."""
    info = lab.lock_info(paths)
    if not (isinstance(info, dict) and info.get("alive") and info.get("runId") == run_id):
        return None
    player = _Player(paths, [], True, say or (lambda text: None), True)
    player._settle(run_id, True)
    return player.over


class _Player:
    def __init__(self, paths, jobs, fresh, say, prepare, keep=False, keep_on_fail=False, prelaunch=False,
                 allow_experimental=False):
        self.paths, self.jobs, self.fresh, self.say, self.prepare = paths, list(jobs), fresh, say, prepare
        self.keep = bool(keep) and not bool(fresh)
        self.keep_on_fail = bool(keep_on_fail)
        self.prelaunch = bool(prelaunch)
        self.allow_experimental = bool(allow_experimental)
        self.todo = [_Run(job, name) for job in self.jobs for name in job.variants]
        self.over = None                  # why nothing more is played
        self.failed = {}                  # a run's kind -> its launches that failed in a row
        self.unsettled = None             # (run id, owed) of a run that may still have the lab, as _settle takes it
        self.prelaunched = None           # run id of a background launch started while results are read
        self._next_started = None         # pre-started next game in self.todo while previous game was graded
        self.ctx = redact.Context.load(paths)

    def play(self):
        try:
            while self.todo and self.over is None:
                self._game()
        finally:
            for job in self.jobs:
                if job.rs is not None and any(r.job is job for r in self.todo):
                    job.rs["ended_early"] = self.over
                    self._write(job)
        return [job.rs for job in self.jobs if job.rs is not None], self.over

    # --- one game ---

    def _game(self):
        unsettled, self.unsettled = self.unsettled, None
        if unsettled is not None:
            self._settle(*unsettled)
        if self.over is not None:
            return
        if self._next_started is not None:
            game, first = self._finish_prestarted()
            if game is not None:
                self._play_game(game, first)
            return
        kept_id, kept = launcher.find_kept(self.paths)
        if kept is not None and kept.get("state") in ("title", "starting"):
            first = next((r for r in self.todo if self._kept_mismatch(kept_id, kept, r) is None), self.todo[0])
            why = self._kept_mismatch(kept_id, kept, first)
            if why is None:
                game = self._attach_kept(kept_id, kept, first)
                if game is not None:
                    self._play_game(game, first)
                    return
                if self.over is not None or first not in self.todo:
                    return
            elif not self._stop_kept(kept_id, kept, why):
                return
        first = self.todo[0]
        for job in dict.fromkeys(r.job for r in list(self.todo) if self._shares(first, r)):
            self._ready(job)
        if first.job.refused:
            return
        allowed, collect, others = self._requirements(first)
        self.say("starting a game for %s%s" % (first, " and up to %d more runs" % min(others, RUNS_PER_GAME - 1)
                                               if others else ""))
        started, before = time.monotonic(), lab.lock_info(self.paths)
        try:
            toggles = scenario._ensure_profile(self.paths, first.job.sc, first.variant)
            toggled = scenario._toggled_plugins(self.paths, first.job.sc.profile["name"], toggles)
            extra = {"allow_experimental": True} if self.allow_experimental else {}
            handle = scenario._launch_when_free(self.paths, first.job.sc, first.variant, allowed, collect,
                                                 say=self.say, **extra)
        except LAUNCH_ERRORS as e:
            self._no_game(first, e, before)
            return
        self.failed.pop(first.kind, None)
        game = _Game(handle, allowed, toggles, toggled, time.monotonic() - started, first_run=first, collect=collect)
        game.tested = ready.tested(self.paths, first.job.sc, toggles)
        self.say("at the title after %d s" % game.launch_s)
        self._play_game(game, first)

    def _play_game(self, game, first):
        try:
            self._runs(game, first)
            if game.kept_open == "failed":
                self._leave_open(game, "failed", game.played[-1].v["error"])
                return
            if self._try_keep_title(game):
                return
            self._put_back(game)
        except BaseException as e:         # a bug here, or Ctrl+C: the game still has to go, and its saves be checked
            self._cut_short(game, e)
            raise
        self._stop(game)
        if self.over is None and game.played and game.played[-1].refused:
            self._skip_refused(game.played[-1])

    def _try_keep_title(self, game):
        """Keeps the game warm at the title for the next command when asked and safe. Returns True if kept."""
        if not (self.keep and not self.todo and self.over is None and game.played):
            return False
        last = game.played[-1]
        if game.died or game.handle.proc.wait(0):
            return False
        if last.job.sc.fresh:
            self.say("not keeping run %s: the scenario asks for a fresh launch" % game.handle.run_id)
            return False
        why = self._doubt(game, last)
        if why is None and not last.back:
            why = self._back(game, last)
        if why is not None:
            if self.over is None and why != CLOUD_CHANGED:
                self.say("not keeping run %s: %s" % (game.handle.run_id, why))
            return False
        self._leave_open(game, "title", "kept at the title")
        return True

    def _leave_open(self, game, state, reason):
        """Writes kept.json, marks this game's runs as kept, releases the lease, and leaves the game running."""
        handle = game.handle
        for run in game.played:
            if run.v is not None:
                run.v["game"] = dict(run.v.get("game") or {}, kept=True)
        self._write_all(game)
        first = game.first_run or game.played[0]
        sc = first.job.sc
        all_sets = list(game.kept_sets) + [
            {"set_id": run.job.rs["set_id"], "variant": run.variant, "start": start_ts,
             "asked_saves": _asked_saves(run.job.sc, run.variant), "collect": run.job.sc.collect}
            for run, start_ts in zip(game.played, game.starts) if run.job.rs is not None
        ]
        record = {
            "state": state,
            "runId": handle.run_id,
            "profile": sc.profile["name"],
            "l1": sc.run.get("level") == "L1",
            "toggles": dict(game.toggles),
            "toggled_plugins": list(game.toggled_plugins),
            "start": sc.start,
            "consoleAllow": list(game.allowed), "collect": game.collect,
            "profileSpecSha": _profile_sha(sc.profile),
            "tested": game.tested,
            "hello": game.hello,
            "runs": game.prior_runs + len(game.played),
            "firstPrivateMb": game.first_private_mb,
            "sets": all_sets,
            "callsCount": _calls_count(handle.run_dir),
            "since": now().isoformat(timespec="seconds"),
            "reason": str(reason or state),
        }
        if state == "title":
            runner = game.runner
            if runner is not None:
                record["cursors"] = {"event": runner.event_cursor, "log": runner.log_cursor,
                                     "logAt": list(runner.log_at)}
            startup = list(game.startup_logs) if game.reused else (
                list(game.played[0].v.get("startup_logs") or []) if game.played and game.played[0].v else [])
            if game.boot is not None:
                logs, events, logs_lost, events_lost = game.boot
                record["boot"] = {"logs": logs, "events": events, "logs_dropped": logs_lost,
                                  "events_dropped": events_lost, "startup_logs": startup}
            else:
                record["boot"] = {"logs": [], "events": [], "logs_dropped": 0, "events_dropped": 0,
                                  "startup_logs": startup}
        launcher.write_kept(self.paths, handle.run_id, record)
        handle.close(release=True)
        if state == "failed":
            self.say("leaving run %s open after the failed step; rp stop %s ends it" % (handle.run_id, handle.run_id))
            self._end("run %s was left open after a failed step; rp stop %s ends it" % (handle.run_id, handle.run_id))
        else:
            self.say("kept run %s at the title for the next command; rp stop %s ends it"
                     % (handle.run_id, handle.run_id))

    def _kept_mismatch(self, kept_id, kept, run):
        """Why a kept warm or starting game can't be used for run, or None when it matches."""
        state, sc = kept.get("state"), run.job.sc
        if state == "title":
            if self.fresh:
                return "--fresh asks for a new launch"
            if sc.fresh:
                return "the scenario asks for a fresh launch"
            if (kept.get("runs") or 0) >= RUNS_PER_GAME:
                return "%d runs in one game are enough" % RUNS_PER_GAME
        elif state != "starting":
            return "run %s isn't reusable (%s)" % (kept_id, state)
        if kept.get("profile") != sc.profile["name"]:
            return "it runs profile %s, not %s" % (kept.get("profile"), sc.profile["name"])
        if kept.get("start") != sc.start:
            return "it started another way"
        if sc.run.get("level") == "L1" and not (kept.get("l1") or kept.get("l1_clean")):
            return "it wasn't checked as clean for L1"
        allowed_cf = {c.casefold() for c in (kept.get("consoleAllow") or [])}
        allowed, collect, _ = self._requirements(run)
        if not set(collect).issubset(kept.get("collect") or []):
            return "it has no baseline for all requested trace files"
        need_cf = {c.casefold() for c in allowed}
        if not (need_cf <= allowed_cf):
            return "it doesn't allow all console commands this scenario needs"
        if not _toggles_match(kept.get("toggles"), scenario.toggles(sc, run.variant)):
            return "its plugin toggles differ"
        if kept.get("profileSpecSha") is not None and kept["profileSpecSha"] != _profile_sha(sc.profile):
            return "the scenario's profile differs"
        ok, _ = profiles.verify(self.paths, sc.profile["name"])
        if not ok:
            return "the profile on disk has changed"
        if profiles.marker_of(self.paths, sc.profile["name"]) is not None:
            if ready._profile_job(self.paths, sc.profile, False) is not None:
                return "the profile or a side-loaded build changed since this game started"
            if ready._members_job(self.paths, lambda _: None) is not None:
                return "the member check is due"
        mutated = _outside_mutations(self.paths.lab_root / "runs" / kept_id, kept.get("callsCount") or 0)
        if mutated:
            return "it was modified outside the scenario (%s)" % ", ".join(mutated[:3])
        return None

    def _attach_kept(self, kept_id, kept, first):
        """Attaches to a matching warm ('title') or background ('starting') game. Returns _Game or None."""
        sc = first.job.sc
        toggles = scenario.toggles(sc, first.variant)
        toggled = list(kept.get("toggled_plugins") or scenario._toggled_plugins(self.paths, sc.profile["name"], toggles))
        for job in dict.fromkeys(r.job for r in list(self.todo) if self._shares(first, r)):
            if job.prepared is None:
                job.prepared = []
        if kept.get("state") == "starting":
            self.say("waiting for run %s to reach the title" % kept_id)
            started, before = time.monotonic(), lab.lock_info(self.paths)
            try:
                handle = launcher.await_ready(self.paths, kept_id)
            except (launcher.HeldRun, launcher.InUse) as e:
                self._end(str(e))
                return None
            except LAUNCH_ERRORS as e:
                launcher.clear_kept(self.paths, kept_id)
                self._no_game(first, e, before)
                return None
            mutated = _outside_mutations(handle.run_dir, kept.get("callsCount") or 0)
            if mutated:
                self._stop_kept(kept_id, kept, "it was modified while starting (%s)" % ", ".join(mutated[:3]),
                                handle=handle)
                return None
            launcher.clear_kept(self.paths, kept_id)
            self.failed.pop(first.kind, None)
            game = _Game(handle, list(kept.get("consoleAllow") or []), toggles, toggled,
                         time.monotonic() - started, reused=False, first_run=first, collect=kept.get("collect") or [])
            game.tested = ready.tested(self.paths, sc, toggles)
            self.say("at the title after %d s" % game.launch_s)
            return game
        # state == "title": warm kept game
        try:
            handle = launcher.attach(self.paths, kept_id)
        except launcher.LaunchError as e:
            if os.path.lexists(self.paths.lab_root / "runs" / kept_id / "stop.json"):
                launcher.clear_kept(self.paths, kept_id)
                return None
            if launcher.is_held(self.paths.lab_root / "runs" / kept_id):
                self._end(str(e))
                return None
            self.say("couldn't reuse kept run %s: %s" % (kept_id, e))
            self._stop_kept(kept_id, kept, str(e))
            return None
        if handle.proc.wait(0):
            handle.close(release=False)
            self._stop_kept(kept_id, kept, "the game ended")
            return None
        cloud = self._cloud_handle(handle)
        if cloud is not None:
            self._stop_kept(kept_id, kept, cloud, handle=handle)
            return None
        try:
            hello = handle.client.hello()
        except client.RunPilotError as e:
            self._stop_kept(kept_id, kept, "the game didn't answer: %s" % e, handle=handle)
            return None
        if not (isinstance(hello, dict) and hello.get("ready") is True and hello.get("stage") in (None, "title")):
            self._stop_kept(kept_id, kept, "it is no longer at the title", handle=handle)
            return None
        first_mb = kept.get("firstPrivateMb")
        now_mem = _memory(handle)
        grown = now_mem.get("privateMb", 0) - (first_mb if first_mb is not None else now_mem.get("privateMb", 0))
        if now_mem.get("freeMb", FREE_MB) < FREE_MB and grown >= GROWN_MB:
            self._stop_kept(kept_id, kept, "the PC is low on memory and the game has grown by %d MB" % grown,
                            handle=handle)
            return None
        b = kept.get("boot") if isinstance(kept.get("boot"), dict) else {}
        game = _Game(handle, list(kept.get("consoleAllow") or []), toggles, toggled, 0.0, reused=True,
                     prior_runs=int(kept.get("runs") or 0), kept_sets=kept.get("sets") or [],
                     first_private_mb=first_mb, startup_logs=b.get("startup_logs") or [], first_run=first,
                     collect=kept.get("collect") or [])
        game.hello = kept.get("hello") or hello
        game.tested = kept.get("tested") or ready.tested(self.paths, sc, toggles)
        if b:
            game.boot = (list(b.get("logs") or []), list(b.get("events") or []),
                         int(b.get("logs_dropped") or 0), int(b.get("events_dropped") or 0))
        game.runner = _SavedCursor(kept.get("cursors"))
        self.say("reusing run %s at the title (run %d in this game)" % (handle.run_id, game.prior_runs + 1))
        return game

    def _stop_kept(self, kept_id, kept, why, handle=None):
        """Stops a kept warm/starting game that can't be reused, checking its saves first. True if clean."""
        self.say("stopping kept run %s: %s" % (kept_id, why))
        if handle is None:
            try:
                handle = launcher.attach(self.paths, kept_id)
            except launcher.HeldRun as e:
                self._end(str(e))
                return False
            except launcher.LaunchError as e:
                stop_rec = jsonio.read(self.paths.lab_root / "runs" / kept_id / "stop.json")
                if isinstance(stop_rec, dict):
                    launcher.clear_kept(self.paths, kept_id)
                    if kept.get("sets"):
                        finalize_kept(self.paths, kept_id, kept, stop_rec)
                    if not launcher.unchanged(stop_rec.get("diff")):
                        self._end("the save check of run %s isn't clean" % kept_id)
                        return False
                    return True
                if kept.get("state") == "starting":
                    self._end("run %s is still starting (%s); wait for it or run rp stop %s" % (kept_id, why, kept_id))
                    return False
                self._end("couldn't stop kept run %s: %s" % (kept_id, e))
                return False
        result = launcher.stop(self.paths, handle, say=self.say)
        if result.get("held"):
            if kept.get("sets"):
                finalize_kept(self.paths, kept_id, kept, result)
            self._end("run %s is held for your decision" % kept_id)
            return False
        if result.get("closing"):
            self._end("run %s's game is still closing, so its save check is still to come" % kept_id)
            return False
        if result.get("running"):
            self._end("run %s's game is still running: it didn't quit and couldn't be stopped" % kept_id)
            return False
        launcher.clear_kept(self.paths, kept_id)
        if kept.get("sets"):
            finalize_kept(self.paths, kept_id, kept, result)
        if not launcher.unchanged(result.get("diff")):
            self._end("the save check of run %s isn't clean" % kept_id)
            return False
        return True

    def _finish_prestarted(self):
        """Waits for a game pre-started while the previous game was graded."""
        run_id, first, allowed, collect, toggles, toggled, started = self._next_started
        self._next_started = None
        before = lab.lock_info(self.paths)
        try:
            handle = launcher.await_ready(self.paths, run_id)
        except (launcher.HeldRun, launcher.InUse) as e:
            self._end(str(e))
            return None, first
        except LAUNCH_ERRORS as e:
            launcher.clear_kept(self.paths, run_id)
            self._no_game(first, e, before)
            return None, first
        launcher.clear_kept(self.paths, run_id)
        self.failed.pop(first.kind, None)
        game = _Game(handle, allowed, toggles, toggled, time.monotonic() - started, first_run=first, collect=collect)
        game.tested = ready.tested(self.paths, first.job.sc, toggles)
        self.say("at the title after %d s" % game.launch_s)
        return game, first

    def _prelaunch_after_stop(self, game):
        """Starts the next launch right after a clean stop and before grading/ledger run."""
        if self.todo:
            first = self.todo[0]
            for job in dict.fromkeys(r.job for r in list(self.todo) if self._shares(first, r)):
                self._ready(job)
            if first.job.refused or first not in self.todo:
                return
            allowed, collect, _ = self._requirements(first)
            started = time.monotonic()
            try:
                toggles = scenario._ensure_profile(self.paths, first.job.sc, first.variant)
                toggled = scenario._toggled_plugins(self.paths, first.job.sc.profile["name"], toggles)
                extra = {"allow_experimental": True} if self.allow_experimental else {}
                s = launcher.start(self.paths, first.job.sc.profile["name"], label=first.variant,
                                   reason="scenario %s variant %s" % (first.job.sc.name, first.variant),
                                   scenario=scenario.launch_info(first.job.sc, allowed, collect), say=self.say, **extra)
                if s.watcher is not None:
                    s.watcher.close()
                launcher.write_kept(self.paths, s.run_id, {
                    "state": "starting", "runId": s.run_id, "profile": first.job.sc.profile["name"],
                    "l1": first.job.sc.run.get("level") == "L1", "toggles": dict(toggles),
                    "toggled_plugins": list(toggled), "start": first.job.sc.start,
                    "consoleAllow": list(allowed), "collect": collect,
                    "profileSpecSha": _profile_sha(first.job.sc.profile),
                    "runs": 0, "sets": [], "callsCount": 0, "since": now().isoformat(timespec="seconds"),
                    "reason": "prelaunched for %s" % first,
                })
                self._next_started = (s.run_id, first, allowed, collect, toggles, toggled, started)
                self.say("started next launch %s while grading %s" % (s.run_id, game.played[-1]))
            except LAUNCH_ERRORS as e:
                self.say("couldn't start the next launch early: %s" % e)
            return
        last = game.played[-1]
        sc = last.job.sc
        try:
            extra = {"allow_experimental": True} if self.allow_experimental else {}
            s = launcher.start(self.paths, sc.profile["name"], label=last.variant,
                               reason="prelaunch after %s %s" % (sc.name, last.variant),
                               scenario=scenario.launch_info(sc, game.allowed, game.collect), say=self.say, **extra)
            if s.watcher is not None:
                s.watcher.close()
            launcher.write_kept(self.paths, s.run_id, {
                "state": "starting", "runId": s.run_id, "profile": sc.profile["name"],
                "l1": sc.run.get("level") == "L1", "toggles": dict(game.toggles),
                "toggled_plugins": list(game.toggled_plugins), "start": sc.start,
                "consoleAllow": list(game.allowed), "collect": game.collect,
                "profileSpecSha": _profile_sha(sc.profile),
                "runs": 0, "sets": [], "callsCount": 0, "since": now().isoformat(timespec="seconds"),
                "reason": "prelaunched after %s" % last,
            })
            self.prelaunched = s.run_id
            self.say("started next launch %s in the background; rp status or rp stop %s follows it"
                     % (s.run_id, s.run_id))
        except LAUNCH_ERRORS as e:
            self.say("couldn't start the next launch: %s" % e)

    def _cut_short(self, game, e):
        """Stops a game whose play broke off. What its stop finds goes into the sets and is said, as at any other stop."""
        game.played = [run for run in game.played if run.v is not None]
        if not game.played:
            run_id, result = game.handle.run_id, launcher.stop(self.paths, game.handle, say=self.say)
            self.say(launcher.held_text(run_id) if result.get("held") else launcher.failure_text(
                result.get("failure") or "run %s is collected" % run_id, result, run_id))
            return
        last = game.played[-1]
        if not last.done and not last.v["error"]:
            last.v["error"] = "the play was interrupted (%s)" % type(e).__name__
        if not last.back:
            self._left(last, "the play was interrupted")
        self._stop(game, wait=False)
        if self.over is not None:
            self.say(self.over)
        self.over = self.over or "the play was interrupted"

    def _ready(self, job):
        """Makes the lab ready for a job, once and before the first game that plays one of its runs: all its variants test
        one build."""
        if job.prepared is None:
            try:
                job.prepared = ready.make(self.paths, job.sc, self.say, self.prepare)
            except LAUNCH_ERRORS as e:
                job.refused = str(e)
                self.todo = [r for r in self.todo if r.job is not job]

    def _requirements(self, first):
        """Snapshot the union before launch, even if only a later run requests a trace."""
        sharing = [r for r in self.todo if self._shares(first, r)]
        allowed = sorted({c for r in sharing for c in r.job.sc.console_allow})
        collect = list(dict.fromkeys(p for r in sharing for p in r.job.sc.collect))
        return allowed, collect, len(sharing) - 1

    def _shares(self, a, b):
        """Whether two runs may share a game."""
        return a is b or (a.kind == b.kind and not (self.fresh or a.job.sc.fresh or b.job.sc.fresh))

    def _runs(self, game, run):
        while True:
            self.todo.remove(run)
            game.played.append(run)
            game.starts.append(now().timestamp())
            self._run(game, run)
            run.done = True
            self._write(run.job)
            if self.keep_on_fail and run.step_failed and not game.died and not game.handle.proc.wait(0):
                if self._cloud(game) is None:
                    game.kept_open = "failed"
                    return
            if run.attempt == 1 and run.v["error"] is None and _inconclusive(run.v):
                self.todo.insert(0, _Run(run.job, run.variant, 2))        # once more, from a fresh launch
            following = next((r for r in self.todo
                              if self._shares(run, r) and not (run.refused and _same_refused(run, r))), None)
            if following is None:
                return
            reset_loss = run.job.reuse_after_loss and following.job.reuse_after_loss and _standard_loss(run)
            why = self._doubt(game, run, reset_loss) or self._back(game, run, reset_loss)
            if why is not None:
                if self.over is None and why != CLOUD_CHANGED:         # after that one the stop holds the run
                    self.say("the next run gets a fresh game: %s" % why)
                return
            following.after_loss = reset_loss
            run = following

    def _doubt(self, game, run, reset_loss=False):
        """Why this game shouldn't be used for another run, or None."""
        v = run.v
        if v["error"]:
            return "this run ended with an error"
        if _inconclusive(v):
            return "a phase was inconclusive"
        if not reset_loss:
            if any(e.get("kind") == "run.gameover" or (e.get("kind") == "character.death"
                   and (e.get("data") or {}).get("player") is True) for e in v["events"]):
                return "the player died"
            pilot = (v.get("results") or {}).get("autopilot")
            if run.job.reuse_after_loss and (not isinstance(pilot, dict) or pilot.get("ended") != "done"
                                            or v.get("events_dropped") != 0 or v.get("logs_dropped") != 0):
                return "incomplete evidence of benchmark completion or loss"
        if game.prior_runs + len(game.played) >= RUNS_PER_GAME:
            return "%d runs in one game are enough" % RUNS_PER_GAME
        now_mem = _memory(game.handle)
        first_mb = game.first_private_mb if game.first_private_mb is not None else (game.played[0].v["game"] or {}).get("privateMb")
        grown = now_mem.get("privateMb", 0) - (first_mb if first_mb is not None else now_mem.get("privateMb", 0))
        if now_mem.get("freeMb", FREE_MB) < FREE_MB and grown >= GROWN_MB:
            return "the PC is low on memory and the game has grown by %d MB" % grown
        return self._cloud(game)

    def _cloud(self, game):
        return self._cloud_handle(game.handle)

    def _cloud_handle(self, handle):
        """What is wrong with Steam's cloud copy, or None."""
        try:
            changed = baseline.steam_check(self.paths, handle.run_dir)
        except Exception as e:             # what can't be checked counts as changed: the stop looks again, and holds
            return "Steam's cloud copy couldn't be checked: %s" % e
        return CLOUD_CHANGED if changed else None

    def _end(self, why):
        """Nothing more is played, for this reason too."""
        self.over = why if self.over is None else "%s; %s" % (self.over, why)

    def _left(self, run, why):
        """Ends the play when the run set plugin settings, which weren't put back because of why."""
        names = _settings_set(run)
        if names:
            self._end("%s may still be as the run %s set it, and the next launch would start with that: %s"
                      % (", ".join(names), run, why))

    def _put_back(self, game):
        """Sends the last run of a game back to the title when it set a plugin setting, because only run.end puts that
        back. It takes some seconds, so no other run is sent back before its game stops."""
        run = game.played[-1]
        if run.back or not _settings_set(run):
            return
        why = "the game ended first" if game.died or game.handle.proc.wait(0) else self._cloud(game)
        if why is None:
            self._back(game, run)
        else:
            self._left(run, why)

    def _back(self, game, run, reset_loss=False):
        """Ends the run and goes back to the title. Why the game can't be used again, or None. It ends the play when a
        plugin setting is, or may be, still as the run set it."""
        v, runner, started = run.v, run.runner, time.monotonic()
        logs, events = len(runner.logs), len(runner.events)
        logs_lost, events_lost = runner.logs_dropped, runner.events_dropped
        why, r = None, {}
        end_cmd = "run.end" if run.job.sc.session_command == "run.start" else "session.end"
        try:
            r = runner.call(end_cmd, timeout_s=RUN_END_S)
            runner.pull()
        except steps.StepFailed as e:
            why = "the way back to the title failed: %s" % e
            _catch_up(runner)
        except steps.Died:
            game.died, why = True, "the game ended on the way back to the title"
            v["error"] = v["error"] or why
        run.back = True
        v["times"]["back"] = round(time.monotonic() - started, 2)
        # What the game and the mods wrote while the run was torn down belongs to this run, not to the next.
        v["after"] = {"logs": runner.logs[logs:], "events": runner.events[events:],
                      "settings": r.get("settingsRestored") or []}
        v["logs_dropped"] += runner.logs_dropped - logs_lost
        v["events_dropped"] += runner.events_dropped - events_lost
        self._write(run.job)
        if why is not None:
            self._left(run, why)
            return why
        if r.get("settingsStuck"):
            why = "settings that wouldn't go back, and the next launch would start with them: %s" \
                % ", ".join(r["settingsStuck"])
            self._end(why)
            return why
        had = v["manifest"].get("unlocks") if isinstance(v["manifest"], dict) else None
        if had is not None and r.get("unlocks") != had:
            return "the run unlocked something, so the next one could find other items"
        if reset_loss:
            # The command must have torn down this run. Its events belong to
            # the failed trial only. A new run gets its own cursor and manifest.
            if (r.get("stage") != "title" or type(r.get("unlocks")) is not int or r.get("settingsStuck") != []
                    or not isinstance(r.get("settingsRestored"), list)
                    or runner.events_dropped or runner.logs_dropped
                    or sum(e.get("kind") == "run.end" for e in v["after"]["events"]) != 1):
                return "could not verify the return to title after a loss"
            problem = self._cloud(game)
            if problem:
                return problem
            self.say("verified a clean return after a benchmark loss")
        self.say("back at the title after %d s" % v["times"]["back"])
        return None

    # --- one run ---

    def _run(self, game, run):
        """Plays the run into run.v, which stays pending until the game has stopped."""
        handle, nth = game.handle, game.prior_runs + len(game.played)
        v = self._begin(run)
        game_info = dict(_memory(handle), nth=nth)
        if run.after_loss:
            game_info["afterLoss"] = True
        if game.reused:
            game_info["kept"] = True
        if game.first_private_mb is None and "privateMb" in game_info:
            game.first_private_mb = game_info["privateMb"]
        v.update(run_id=handle.run_id, hello=game.hello, toggles=game.toggles, toggled_plugins=game.toggled_plugins,
                 game=game_info, start=boots.start_note(game.hello) or v["start"], **game.tested)
        if nth == 1:
            v["times"]["launch"] = round(game.launch_s, 2)
        else:
            self.say("run %d in this game: %s" % (nth, run))
        # The game allows every command a run in it needs. One that isn't this scenario's own would fail it when it
        # plays alone, so it fails here too.
        own = {c.casefold() for c in run.job.sc.console_allow} | consolenames.BUILT_IN
        borrowed = {c.casefold() for c in game.allowed} - own
        runner = game.runner = run.runner = steps.Runner(handle, after=game.runner, borrowed=borrowed)
        try:
            if v["error"] is None:
                self._steps(game, run, runner)
                sight.finish(runner)
            else:                          # the profile isn't what was asked for, so a run in it would prove nothing
                self._boot(game, runner)
        except steps.StepFailed as e:
            v["error"] = v["error"] or str(e)
            run.step_failed = True
            if e.refused and run.refused is None:
                run.refused = (None, v["error"])
            try:
                sight.finish(runner, failed=True)
            except (steps.StepFailed, steps.Died):
                pass
            _catch_up(runner)
        except steps.Died as e:
            game.died = True
            v["error"] = "%s during the run" % e
            _catch_up(runner)
        logs, events, logs_lost, events_lost = ([], [], 0, 0) if nth == 1 or game.boot is None else game.boot
        v["logs"] = logs + [r for r in runner.logs if not r.get("startup")]
        v["startup_logs"] = [r for r in runner.logs if r.get("startup")] if nth == 1 \
            else (list(game.startup_logs) if game.reused else game.played[0].v["startup_logs"])
        v["events_dropped"] = events_lost + runner.events_dropped
        v["logs_dropped"] = logs_lost + runner.logs_dropped
        v["samples"], v["frames"], v["markers"] = runner.samples, runner.frames, runner.markers
        v["results"], v["steps"], v["events"] = runner.results, runner.steps, events + runner.events

    def _steps(self, game, run, runner):
        sc, v = run.job.sc, run.v
        started = time.monotonic()
        who = runner.api.who = "%s/%s" % (sc.name, run.variant)         # in the run's log of calls
        if sc.watch:                       # at the title: it needs no run, and its scan would stall the first steps
            sight.start_watch(runner, sc.watch, scenario.WATCH_S)
        self._boot(game, runner)
        if sc.run:
            v["manifest"] = runner.call(sc.session_command, dict(sc.run), timeout_s=scenario.RUN_START_S)
            if not (isinstance(v["manifest"], dict) and v["manifest"].get("ready") is True):
                runner.settle()
        else:
            v["manifest"] = {"game": sc.game, "bootOnly": True, "ready": True}
        playing = time.monotonic()
        v["times"]["start"] = round(playing - started, 2)
        try:
            for pname in run.job.phases:
                status, plist = v["phases"][pname], sc.phases[pname]
                self.say("phase %s (%d steps)" % (pname, len(plist)))
                try:
                    for i, step in enumerate(plist):
                        runner.api.who = "%s/%s/%d" % (who, pname, i + 1)
                        try:
                            runner.run(step, pname, i + 1)
                        except steps.StepFailed as e:
                            raise steps.StepFailed("phase %s step %d (%s): %s"
                                                   % (pname, i + 1, step["kind"], e), refused=e.refused) from None
                    status["status"] = "ok"
                except steps.Inconclusive as e:
                    status.update(status="inconclusive", why=str(e), evidence=e.evidence)
                    if run.attempt == 1:
                        return             # the variant runs once more from a fresh launch
                except steps.StepFailed as e:
                    status.update(status="error", why=str(e))
                    if e.refused:
                        run.refused = (pname, str(e))
                    raise
        finally:
            runner.api.who = who
            v["times"]["steps"] = round(time.monotonic() - playing, 2)

    def _boot(self, game, runner):
        """Reads what the game and the mods wrote before its first run, once for each game, and marks it boot."""
        if game.boot is None:
            runner.pull()
            for rec in runner.logs + runner.events:
                if not rec.get("startup"):
                    rec["boot"] = True
            game.boot = ([r for r in runner.logs if r.get("boot")], list(runner.events),
                         runner.logs_dropped, runner.events_dropped)

    # --- the end of a game ---

    def _stop(self, game, wait=True):
        """Ends the game and gives each run it played the stop's answers. After a crash the save check that counts is
        the one after Steam settles; until it is in, or when it isn't waited for, no run's saves pass."""
        handle, last, started = game.handle, game.played[-1], time.monotonic()
        died = game.died or handle.proc.wait(0)
        if died:
            runner, into = game.runner, last.v.get("after") or last.v
            logs, events = len(runner.logs), len(runner.events)
            logs_lost, events_lost = runner.logs_dropped, runner.events_dropped
            _catch_up(runner)              # it ended on the way back or after the last read
            into["logs"] += runner.logs[logs:]
            into["events"] += runner.events[events:]
            last.v["logs_dropped"] += runner.logs_dropped - logs_lost
            last.v["events_dropped"] += runner.events_dropped - events_lost
            handle.close(release=False)
            result = launcher.collect(self.paths, handle.run_id)
            last.v["error"] = last.v["error"] or "the game ended during the run"
        else:
            result = launcher.stop(self.paths, handle, say=self.say)
        last.v["times"]["stop"] = round(time.monotonic() - started, 2)
        ended = result.get("exit")
        reason = ended.get("reason") if isinstance(ended, dict) else ended
        if reason == "lobby":
            last.v["error"] = last.v["error"] or "a lobby appeared or couldn't be ruled out, so the game ended itself"
        owed = False                       # whether the watcher still has to check the saves once more
        if result.get("held"):
            self._end("run %s is held for your decision" % handle.run_id)
        elif result.get("closing"):
            self._end("run %s's game is still closing, so its save check is still to come" % handle.run_id)
        elif result.get("running"):
            self._end("run %s's game is still running: it didn't quit and couldn't be stopped" % handle.run_id)
        elif not launcher.unchanged(result.get("diff")):
            self._end("the save check of run %s isn't clean" % handle.run_id)
        else:
            owed = bool(result.get("failure")) or (died and reason not in watch.CLEAN_EXITS)
            self.unsettled = None if owed else (handle.run_id, False)
        if owed:
            result = dict(result, diff={"error": TO_COME})
        if not result.get("held") and not result.get("closing") and not result.get("running"):
            launcher.clear_kept(self.paths, handle.run_id)
        if self.prelaunch and wait and self.over is None and not owed and reason != "lobby":
            self._prelaunch_after_stop(game)
        watched = _watched(handle.run_dir)
        all_starts = [s["start"] for s in game.kept_sets] + list(game.starts)
        offset = len(game.kept_sets)
        if game.kept_sets:
            finalize_kept(self.paths, handle.run_id, {"sets": game.kept_sets}, result,
                          all_starts=all_starts, has_later=True)
        for i, run in enumerate(game.played):
            v, mine = run.v, _window(all_starts, offset + i)
            v["stop"] = dict(result, focus=[f for f in result["focus"] if mine(f)]) if result.get("focus") else result
            if result.get("held"):
                run.job.rs["held"] = {"variant": run.variant, "run_id": handle.run_id,
                                      "steam_changed": result.get("steam_changed"), "paused": bool(result.get("paused"))}
            else:
                # The runs before the last one were back at the title when the game ended itself.
                v["exit"] = ended if run is last or reason in watch.CLEAN_EXITS else {"reason": "run.end"}
                v["registry"], v["steam"] = result.get("registry"), result.get("steam")
                v["focus"] = v["stop"].get("focus") or []
                _collected(v, result, run.job.sc.collect)
            v["events"] = sorted(v["events"] + [e for e in watched if mine(e)], key=_wall)   # stable: seq order in a tie
            del v["pending"]
        self._write_all(game)
        if owed and not wait:
            self.say("run %s: %s" % (handle.run_id, launcher.SETTLE_PENDING))
        elif owed:
            diff = self._settle(handle.run_id, True)
            for run in game.played:
                run.v["stop"] = dict(run.v["stop"], diff=diff)
                run.v["registry"], run.v["steam"] = diff.get("registry"), diff.get("steam")
            self._write_all(game)
            if game.kept_sets:
                finalize_kept(self.paths, handle.run_id, {"sets": game.kept_sets},
                              dict(result, diffAfterSettle=diff), all_starts=all_starts, has_later=True)
        if reason == "lobby":
            self._end("a lobby appeared or couldn't be ruled out in run %s" % handle.run_id)
        self._ledger(game)

    def _write_all(self, game):
        for job in dict.fromkeys(run.job for run in game.played):
            self._write(job)

    def _settle(self, run_id, owed):
        """A run that crashed keeps the lab locked until Steam has settled and its saves are checked once more, about
        five minutes later. Waits for that and returns what it found, an error when it was owed and never came."""
        started, said = time.monotonic(), False
        while True:
            info = lab.lock_info(self.paths)
            if not (isinstance(info, dict) and info.get("alive") and info.get("runId") == run_id):
                break
            waited = time.monotonic() - started
            if waited >= SETTLE_WAIT_S:
                why = "the last save check of run %s didn't come within %d s" % (run_id, waited)
                self._end(why)
                return {"error": why}
            if not said:
                self.say("waiting for the last save check of run %s (%d minutes after a crash)"
                         % (run_id, launcher.QUIET_S // 60))
                said = True
            time.sleep(SETTLE_POLL_S)
        stop = jsonio.read(self.paths.lab_root / "runs" / run_id / "stop.json")
        found = stop.get("diffAfterSettle") if isinstance(stop, dict) else None
        if found is None and owed:
            why = "the last save check of run %s never came" % run_id
            self._end(why)
            return {"error": why}
        if found is not None and not launcher.unchanged(found):
            self._end("the last save check of run %s isn't clean" % run_id)
        return found if isinstance(found, dict) else {"error": "it can't be read"}

    def _no_game(self, run, e, before):
        """A launch that failed: its run says so, and after FAILED_LAUNCHES in a row so do the others of its kind.
        before is the lab's lock as it was before the launch."""
        text = "the launch failed: %s" % e
        self.say(text)
        tried = self.failed[run.kind] = self.failed.get(run.kind, 0) + 1
        info, stop = lab.lock_info(self.paths), getattr(e, "stop", None)
        if isinstance(e, (launcher.HeldRun, launcher.InUse)):
            self._end(str(e))                               # its watcher has the lab for as long as that goes on
        elif isinstance(stop, dict) and not (launcher.unchanged(stop.get("diff"))
                                           and launcher.unchanged(stop.get("diffAfterSettle", stop.get("diff")))):
            self._end("the save check of run %s isn't clean" % stop.get("runId"))
        elif isinstance(info, dict) and info.get("alive") and "locked by run" not in str(e) \
                and info.get("runId") != (before or {}).get("runId"):
            self.unsettled = info.get("runId"), True        # the game came up: its watcher has the lab
        failed = [run]
        if tried >= FAILED_LAUNCHES:
            failed += [r for r in self.todo if r is not run and r.kind == run.kind]
        for r in failed:
            self.todo.remove(r)
            self._begin(r).update(error=text if r is run else "not tried, because %d launches in a row failed: %s"
                                  % (tried, e))
            if r is run and self._came_up(stop):
                r.v["launch_stop"] = stop
            del r.v["pending"]
            self._write(r.job)

    def _came_up(self, stop):
        """Whether the failed launch with this stop record had a game. Steam can take the start and never answer, which
        leaves a stop record too, and no process in run.json."""
        if not isinstance(stop, dict) or not lab.RUN_ID_RE.fullmatch(str(stop.get("runId"))):
            return False
        started = launcher._read(self.paths.lab_root / "runs" / stop["runId"] / "run.json")
        return isinstance(started, dict) and started.get("pid") is not None

    def _skip_refused(self, run):
        """A request the game refused for what it asks will fail every repeat the same way, so the rest aren't tried."""
        _, why = run.refused
        skipped = [r for r in self.todo if _same_refused(run, r)]
        for r in skipped:
            self.todo.remove(r)
            self._begin(r).update(error="not tried, because the game refused it: %s" % why)
            del r.v["pending"]
            self._write(r.job)

    # --- the sets ---

    def _begin(self, run):
        """The run's empty result, in its set. The set begins with its first run."""
        job = run.job
        if job.rs is None:
            when = now()
            base = set_id = "%s-%s" % (when.strftime("%Y%m%d-%H%M%S"), job.sc.name)
            n = 1
            while (self.paths.lab_root / "results" / set_id).exists():
                n += 1
                set_id = "%s-%d" % (base, n)
            job.rs = {"set_id": set_id, "scenario": job.sc.name, "issue": job.sc.issue, "regression": job.sc.regression,
                      "created": when.isoformat(timespec="seconds"), "variants": [], "rows": {}, "comparable": None,
                      "diffs": [], "held": None, "ended_early": None, "phases": job.phases if job.partial else None,
                      "profile_kind": job.sc.profile.get("kind"),
                      "scenario_file": self._file(job.sc)}
        v = run.v = blank(run.variant, run.attempt, job.sc.phases)
        v["start"] = boots.asked_note(job.sc.start)            # a launch that fails leaves it at that
        for p in job.sc.phases:
            if p not in job.phases:
                v["phases"][p]["why"] = "left out"
        v["pending"] = True                # until the game has stopped
        played = job.rs["variants"]
        before = next((i for i, other in enumerate(played) if other["variant"] == run.variant), None)
        if before is None:
            played.append(v)
        else:
            played[before] = v             # the second attempt takes the first one's place
        return v

    def _file(self, sc):
        """The scenario as it was loaded: whoever reads the set later may find another file under its name."""
        return {"name": redact.text(Path(sc.path).name, self.ctx), "sha256": hashlib.sha256(sc.text.encode("utf-8")).hexdigest(),
                "text": redact.text(sc.text, self.ctx)}

    def _write(self, job):
        job.rs["prepared"], job.rs["sideload_md5"] = job.prepared or [], ready.md5s(job.rs["variants"])
        checks.grade(job.sc, job.rs, extra_rows=job.extra_rows)
        out = self.paths.lab_root / "results" / job.rs["set_id"] / "results.json"
        config.assert_writable(self.paths, out)
        out.parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_atomic(out, job.rs)

    def _ledger(self, game):
        """Every round is evidence for the issues that show only now and then."""
        try:
            issuewatch.record(self.paths, game.handle.run_id)
        except Exception as e:             # whatever it is, the sets are on disk and stand; rp issues reads the run
            for run in game.played:                                                  # folders again
                run.job.rs["watch_error"] = "the issue watch couldn't record this set: %s" % e
            self._write_all(game)


def blank(variant, attempt, phases):
    """A run's result before it is played."""
    return {"variant": variant, "run_id": None, "attempt": attempt, "manifest": None, "hello": None, "events": [],
            "logs": [], "startup_logs": [], "events_dropped": 0, "logs_dropped": 0, "samples": [], "frames": [],
            "markers": [], "results": {}, "steps": [],
            "times": {}, "game": None, "start": None, "toggles": {}, "toggled_plugins": [],
            "phases": {p: {"status": "not_run", "why": None} for p in phases},
            "exit": None, "registry": None, "steam": None, "focus": [], "collected_files": [],
            "collect_missing": [], "stop": None, "error": None}


def _settings_set(run):
    """The plugin settings that the steps played of a run set, by name."""
    found = []
    for s in run.runner.steps if run.runner is not None else []:
        arg = run.job.sc.phases[s["phase"]][s["step"] - 1]["arg"]
        if s["kind"] == "call" and arg["command"] == "config.set":
            a = arg.get("args") or {}
            found.append("%s [%s] %s" % (a.get("file") or a.get("guid"), a.get("section"), a.get("key")))
    return list(dict.fromkeys(found))


def _memory(handle):
    """What the game holds and what the PC has free, in MB; empty when it can't be read."""
    try:
        return {"privateMb": handle.proc.private_mb(), "freeMb": procs.free_mb()}
    except procs.ProcError:
        return {}


def _standard_loss(run):
    """Only a completed autopilot benchmark with both signals can reset after death."""
    v, spec = run.v, run.job.sc.run
    manifest = v.get("manifest") or {}
    pilot = (v.get("results") or {}).get("autopilot") or {}
    if (run.step_failed or run.refused or not run.done or v.get("error") or v.get("events_dropped") != 0
            or v.get("logs_dropped") != 0 or not isinstance(pilot, dict) or pilot.get("ended") != "run over"
            or not isinstance(manifest, dict) or manifest.get("ready") is not True
            or type(manifest.get("unlocks")) is not int or manifest["unlocks"] < 0
            or not isinstance(manifest.get("applied"), list) or not manifest["applied"]
            or not all(isinstance(a, dict) and a.get("ok") is True for a in manifest["applied"])
            or manifest.get("runSeedRead") != spec["seed"]
            or any(manifest.get(k) != spec[k] for k in ("survivor", "stage", "seed", "level", "difficulty"))
            or manifest.get("god") != "off" or manifest.get("pod") is not False):
        return False
    signals = []
    for e in v["events"]:
        kind, data = e["kind"], e.get("data") or {}
        if kind == "run.gameover" and (data.get("ending") != "StandardLoss" or data.get("win") is not False):
            return False
        if kind in ("autopilot.begin", "run.gameover", "run.end") or (
                kind == "character.death" and data.get("player") is True):
            signals.append(kind)
    return signals == ["autopilot.begin", "character.death", "run.gameover"]


def _inconclusive(v):
    return any(p["status"] == "inconclusive" for p in v["phases"].values())


def _same_refused(run, other):
    """Whether other would play the same scenario, variant and steps up to the one the game refused for run."""
    if (other.kind != run.kind or other.variant != run.variant
            or other.job.sc.name != run.job.sc.name or other.job.sc.text != run.job.sc.text):
        return False
    pname, _ = run.refused
    if pname is None:                      # refused in watch or run.start, before any phase
        return True
    if pname not in other.job.phases:
        return False
    at = run.job.phases.index(pname) + 1
    return other.job.phases[:at] == run.job.phases[:at]


def _window(starts, i):
    """Whether a record with a wall time fell in run i of a game: from its start to the next one's. The first run's
    window begins with the game, and the last one's never ends."""
    lo = starts[i] if i else -math.inf
    hi = starts[i + 1] if i + 1 < len(starts) else None
    return lambda rec: lo <= _wall(rec) and (hi is None or _wall(rec) < hi)


def _wall(rec):
    """When a record was made: the game writes that as wall (its t is game time), the watcher as t."""
    try:
        return datetime.fromisoformat(rec.get("wall") or rec.get("t")).timestamp()
    except (TypeError, ValueError):
        return math.inf


def _catch_up(runner):
    """Reads on after a run broke off: the reason often came last. A game that is gone or hangs doesn't answer, but each
    record is in its run folder as well. The numbers run on without a gap, so one that is missing there was lost."""
    with contextlib.suppress(steps.StepFailed, steps.Died):
        runner.alive()
        runner.pull()
        return
    for name, cursor in (("events", "event_cursor"), ("logs", "log_cursor")):
        seen, new = getattr(runner, cursor), []
        with contextlib.suppress(OSError):
            new = [r for r in issuewatch._lines(runner.handle.run_dir / (name + ".jsonl")) if r.get("seq", 0) > seen]
        getattr(runner, name).extend(new)
        numbers = {r["seq"] for r in new}
        newest = max(numbers, default=seen)
        lost = name + "_dropped"
        setattr(runner, lost, getattr(runner, lost) + newest - seen - len(numbers))
        setattr(runner, cursor, newest)


def _watched(run_dir):
    out = []
    try:
        lines = (run_dir / "watch.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("kind") in scenario.WATCH_KINDS:
            out.append(dict(rec, source="watch"))
    return out


def _profile_sha(profile):
    return hashlib.sha256(json.dumps(profile, sort_keys=True).encode("utf-8")).hexdigest()


def _asked_saves(sc, variant):
    own = list(sc.checks.get("all", [])) + list(sc.checks.get(variant, []))
    return any(c.get("kind") == "saves_unchanged" for c in own)


def _toggles_match(kept_toggles, wanted_toggles):
    kept_off = {scenario._key(k) for k, v in (kept_toggles or {}).items() if not v}
    wanted_off = {scenario._key(k) for k, v in (wanted_toggles or {}).items() if not v}
    return kept_off == wanted_off


def _calls_count(run_dir):
    try:
        return len((Path(run_dir) / "calls.jsonl").read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return 0


def _outside_mutations(run_dir, since_count):
    """Mutating commands logged in calls.jsonl after since_count lines."""
    try:
        lines = (Path(run_dir) / "calls.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    found = []
    for line in lines[int(since_count or 0):]:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        cmd = rec.get("command") if isinstance(rec, dict) else None
        if isinstance(cmd, str) and cmd not in READ_ONLY_COMMANDS:
            found.append(cmd)
    return list(dict.fromkeys(found))


def _collected(v, result, patterns):
    """Filter process-wide collection results for each scenario, including earlier kept sets."""
    if patterns:
        v["collected_files"] = [f for f in (result.get("collectedFiles") or [])
                                if isinstance(f, dict) and isinstance(f.get("source"), str)
                                and launcher.matches_collect(f["source"], patterns)]
        missing = set(result.get("collectMissing") or [])
        v["collect_missing"] = [p for p in patterns if p in missing]


def finalize_kept(paths, run_id, kept, stop_result, all_starts=None, has_later=False):
    """Finalizes pending result sets that ran in a kept game once it stops (or is held, or finishes its settle check)."""
    sets = [s for s in (kept.get("sets") or []) if isinstance(s, dict) and s.get("set_id") and s.get("variant")]
    if not sets or not isinstance(stop_result, dict):
        return
    ended = stop_result.get("exit")
    reason = ended.get("reason") if isinstance(ended, dict) else ended
    effective = dict(stop_result)
    if isinstance(stop_result.get("diffAfterSettle"), dict):
        effective["diff"] = stop_result["diffAfterSettle"]
    elif (not stop_result.get("held") and not stop_result.get("closing") and not stop_result.get("running")
          and launcher.unchanged(stop_result.get("diff")) and bool(stop_result.get("failure"))):
        effective["diff"] = {"error": TO_COME}
    starts = list(all_starts) if all_starts is not None else [s.get("start", 0.0) for s in sets]
    watched = _watched(paths.lab_root / "runs" / run_id)
    for i, entry in enumerate(sets):
        out = paths.lab_root / "results" / str(entry["set_id"]) / "results.json"
        try:
            rs = jsonio.read(out)
        except (ValueError, OSError):
            continue
        if not isinstance(rs, dict):
            continue
        variant = entry["variant"]
        vr = next((v for v in rs.get("variants") or [] if v.get("variant") == variant and v.get("run_id") == run_id), None)
        if vr is None:
            continue
        mine = _window(starts, i)
        is_last = (not has_later) and (i == len(sets) - 1)
        vr["stop"] = (dict(effective, focus=[f for f in effective["focus"] if mine(f)])
                      if effective.get("focus") else dict(effective))
        if effective.get("held"):
            rs["held"] = {"variant": variant, "run_id": run_id,
                          "steam_changed": effective.get("steam_changed"), "paused": bool(effective.get("paused"))}
        else:
            if isinstance(rs.get("held"), dict) and rs["held"].get("run_id") == run_id:
                rs["held"] = None
            vr["exit"] = ended if is_last or reason in watch.CLEAN_EXITS else {"reason": "run.end"}
            diff_src = effective.get("diff") if isinstance(effective.get("diff"), dict) else {}
            vr["registry"] = diff_src.get("registry") if "registry" in diff_src else effective.get("registry")
            vr["steam"] = diff_src.get("steam") if "steam" in diff_src else effective.get("steam")
            vr["focus"] = vr["stop"].get("focus") or []
            _collected(vr, effective, entry.get("collect"))
            base_events = [e for e in vr.get("events") or [] if e.get("source") != "watch"]
            vr["events"] = sorted(base_events + [e for e in watched if mine(e)], key=_wall)
            vr.pop("pending", None)
            if reason == "lobby" and is_last:
                vr["error"] = vr.get("error") or "a lobby appeared or couldn't be ruled out, so the game ended itself"
        _regrade_at_stop(rs, variant, vr, asked_saves=bool(entry.get("asked_saves")))
        with contextlib.suppress(config.UnsafePathError, OSError):
            config.assert_writable(paths, out)
            jsonio.write_atomic(out, rs)
    if not effective.get("held") and not effective.get("closing") and not effective.get("running"):
        with contextlib.suppress(Exception):
            issuewatch.record(paths, run_id)


def _regrade_at_stop(rs, variant, vr, asked_saves=True):
    """Re-grades AT_STOP rows and verdict for a finalized kept-game variant without needing the scenario file."""
    rows = list((rs.get("rows") or {}).get(variant) or [])
    if vr.get("error") and not any(r.get("name") == "the variant ran" for r in rows):
        rows.insert(0, dataclasses.asdict(checks.Row("the variant ran", "FAIL", "the run plays every phase",
                                                     [str(vr["error"])])))
    updated = []
    has_saves = False
    for row in rows:
        kind = row.get("kind")
        if kind in checks.AT_STOP:
            fresh_row = checks._graded({"kind": kind, "args": {}}, vr)
            if kind == "saves_unchanged":
                has_saves = True
                if not asked_saves and fresh_row["status"] == "PASS":
                    continue
            updated.append(fresh_row)
        else:
            updated.append(row)
    began = not vr.get("error") or isinstance(vr.get("manifest"), dict)
    if began and not has_saves:
        fresh_saves = checks._graded(checks.SAVES_CHECK, vr)
        if asked_saves or fresh_saves["status"] != "PASS":
            updated.append(fresh_saves)
    if (vr.get("game") or {}).get("kept") and not any(r.get("name") == checks.KEPT_GAME for r in updated):
        updated.append(dataclasses.asdict(checks.kept_row(vr)))
    updated.sort(key=lambda r: not checks.is_cause(r))
    rs.setdefault("rows", {})[variant] = updated
    rs.setdefault("verdicts", {})[variant] = checks._verdict(updated)
