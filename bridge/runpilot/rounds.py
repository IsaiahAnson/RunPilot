"""Plays scenarios: which runs share a game, and the games one after another.

A launch takes the better part of a minute and the next run in the same game a few seconds, so runs that need the same
profile, files, level and start share a game, through run.end. Whatever leaves doubt gets a fresh launch: an
error, a death, an unlock. Nothing is played after a save check that isn't clean, nor after a run whose plugin settings
may not be back: the mods keep them in the lab's profile, so the next launch would start with them. Each set is graded
and written after every run, and again when its game has stopped and the save check is in. A game that crashed gets a
second save check minutes later, and that one counts for every run it played."""

import contextlib
import hashlib
import json
import math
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

    def __init__(self, sc, variants=None, phases=None):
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
        sc = job.sc
        self.kind = json.dumps([sc.profile, sc.run.get("level") == "L1", sorted(scenario.toggles(sc, variant).items()),
                                sc.start], sort_keys=True)

    def __str__(self):
        return "%s %s" % (self.job.sc.name, self.variant)


class _Game:
    """A launched game and the runs played in it."""

    def __init__(self, handle, allowed, toggles, toggled_plugins, launch_s):
        self.handle, self.allowed, self.launch_s = handle, allowed, launch_s
        self.toggles, self.toggled_plugins = toggles, toggled_plugins
        self.played, self.starts, self.runner, self.died = [], [], None, False
        self.boot = None                  # (logs, events, logs_dropped, events_dropped) before first run.start: every run's
        self.tested = {}                  # what ready.tested found: build, saved settings, and error if it's another game
        try:
            self.hello = handle.client._get("/v1/hello")["result"]
        except client.RunPilotError:
            self.hello = None


def play(paths, jobs, fresh=False, say=None, prepare=True):
    """Plays the jobs, each into its own result set (lab/results/<setId>/results.json), in as few games as they allow;
    fresh gives every run its own. say gets a line at each stage. Before a job's first game the lab is made ready for
    it (ready.make, which takes prepare); a job that it can't be made ready for isn't played, and its refused says why.
    Returns the sets that began, in order, and why nothing more may be played (None when nothing is wrong). That can
    come from the very last game as well, with everything played."""
    return _Player(paths, jobs, fresh, say or (lambda text: None), prepare).play()


class _Player:
    def __init__(self, paths, jobs, fresh, say, prepare):
        self.paths, self.jobs, self.fresh, self.say, self.prepare = paths, list(jobs), fresh, say, prepare
        self.todo = [_Run(job, name) for job in self.jobs for name in job.variants]
        self.over = None                  # why nothing more is played
        self.failed = {}                  # a run's kind -> its launches that failed in a row
        self.unsettled = None             # (run id, owed) of a run that may still have the lab, as _settle takes it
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
        first = self.todo[0]
        for job in dict.fromkeys(r.job for r in list(self.todo) if self._shares(first, r)):
            self._ready(job)
        if first.job.refused:
            return
        sharing = [r for r in self.todo if self._shares(first, r)]      # without the jobs that were refused
        allowed, others = sorted({c for r in sharing for c in r.job.sc.console_allow}), len(sharing) - 1
        collect = list(dict.fromkeys(p for r in sharing for p in r.job.sc.collect))
        self.say("starting a game for %s%s" % (first, " and up to %d more runs" % min(others, RUNS_PER_GAME - 1)
                                               if others else ""))
        started, before = time.monotonic(), lab.lock_info(self.paths)
        try:
            toggles = scenario._ensure_profile(self.paths, first.job.sc, first.variant)
            toggled = scenario._toggled_plugins(self.paths, first.job.sc.profile["name"], toggles)
            handle = scenario._launch_when_free(self.paths, first.job.sc, first.variant, allowed, collect)
        except LAUNCH_ERRORS as e:
            self._no_game(first, e, before)
            return
        self.failed.pop(first.kind, None)
        game = _Game(handle, allowed, toggles, toggled, time.monotonic() - started)
        game.tested = ready.tested(self.paths, first.job.sc, toggles)
        self.say("at the title after %d s" % game.launch_s)
        try:
            self._runs(game, first)
            self._put_back(game)
        except BaseException as e:         # a bug here, or Ctrl+C: the game still has to go, and its saves be checked
            self._cut_short(game, e)
            raise
        self._stop(game)
        if self.over is None and game.played and game.played[-1].refused:
            self._skip_refused(game.played[-1])

    def _cut_short(self, game, e):
        """Stops a game whose play broke off. What its stop finds goes into the sets and is said, as at any other stop."""
        game.played = [run for run in game.played if run.v is not None]
        if not game.played:
            launcher.stop(self.paths, game.handle, say=self.say)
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
            if run.attempt == 1 and run.v["error"] is None and _inconclusive(run.v):
                self.todo.insert(0, _Run(run.job, run.variant, 2))        # once more, from a fresh launch
            following = next((r for r in self.todo
                              if self._shares(run, r) and not (run.refused and _same_refused(run, r))), None)
            if following is None:
                return
            why = self._doubt(game, run) or self._back(game, run)
            if why is not None:
                if self.over is None and why != CLOUD_CHANGED:         # after that one the stop holds the run
                    self.say("the next run gets a fresh game: %s" % why)
                return
            run = following

    def _doubt(self, game, run):
        """Why this game shouldn't be used for another run, or None."""
        v = run.v
        if v["error"]:
            return "this run ended with an error"
        if _inconclusive(v):
            return "a phase was inconclusive"
        if any(e.get("kind") == "run.gameover" or (e.get("kind") == "character.death"
                                                   and (e.get("data") or {}).get("player") is True) for e in v["events"]):
            return "the player died"
        if len(game.played) >= RUNS_PER_GAME:
            return "%d runs in one game are enough" % RUNS_PER_GAME
        now, first = _memory(game.handle), game.played[0].v["game"] or {}
        grown = now.get("privateMb", 0) - first.get("privateMb", now.get("privateMb", 0))
        if now.get("freeMb", FREE_MB) < FREE_MB and grown >= GROWN_MB:
            return "the PC is low on memory and the game has grown by %d MB" % grown
        return self._cloud(game)

    def _cloud(self, game):
        """What is wrong with Steam's cloud copy, or None."""
        try:
            changed = baseline.steam_check(self.paths, game.handle.run_dir)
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

    def _back(self, game, run):
        """Ends the run and goes back to the title. Why the game can't be used again, or None. It ends the play when a
        plugin setting is, or may be, still as the run set it."""
        v, runner, started = run.v, run.runner, time.monotonic()
        logs, events = len(runner.logs), len(runner.events)
        why, r = None, {}
        try:
            r = runner.call("run.end", timeout_s=RUN_END_S)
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
        self.say("back at the title after %d s" % v["times"]["back"])
        return None

    # --- one run ---

    def _run(self, game, run):
        """Plays the run into run.v, which stays pending until the game has stopped."""
        handle, nth = game.handle, len(game.played)
        v = self._begin(run)
        v.update(run_id=handle.run_id, hello=game.hello, toggles=game.toggles, toggled_plugins=game.toggled_plugins,
                 game=dict(_memory(handle), nth=nth), start=boots.start_note(game.hello) or v["start"], **game.tested)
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
            else game.played[0].v["startup_logs"]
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
        v["manifest"] = runner.call("run.start", dict(sc.run), timeout_s=scenario.RUN_START_S)
        if not (isinstance(v["manifest"], dict) and v["manifest"].get("ready") is True):
            runner.settle()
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
            if into is last.v:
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
            last.v["error"] = last.v["error"] or "a lobby appeared, so the game ended itself"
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
        watched = _watched(handle.run_dir)
        for i, run in enumerate(game.played):
            v, mine = run.v, _window(game.starts, i)
            v["stop"] = dict(result, focus=[f for f in result["focus"] if mine(f)]) if result.get("focus") else result
            if result.get("held"):
                run.job.rs["held"] = {"variant": run.variant, "run_id": handle.run_id,
                                      "steam_changed": result.get("steam_changed"), "paused": bool(result.get("paused"))}
            else:
                # The runs before the last one were back at the title when the game ended itself.
                v["exit"] = ended if run is last or reason in watch.CLEAN_EXITS else {"reason": "run.end"}
                v["registry"], v["steam"] = result.get("registry"), result.get("steam")
                v["focus"] = v["stop"].get("focus") or []
                if run.job.sc.collect:
                    v["collected_files"] = [f for f in (result.get("collectedFiles") or [])
                                            if isinstance(f, dict) and isinstance(f.get("source"), str)
                                            and launcher.matches_collect(f["source"], run.job.sc.collect)]
                    missing = set(result.get("collectMissing") or [])
                    v["collect_missing"] = [p for p in run.job.sc.collect if p in missing]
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
        if reason == "lobby":
            self._end("a lobby appeared in run %s" % handle.run_id)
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
        if isinstance(stop, dict) and not (launcher.unchanged(stop.get("diff"))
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
            del r.v["pending"]
            self._write(r.job)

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
        checks.grade(job.sc, job.rs)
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
    record is in its run folder as well."""
    with contextlib.suppress(steps.StepFailed, steps.Died):
        runner.alive()
        runner.pull()
        return
    for name, cursor in (("events", "event_cursor"), ("logs", "log_cursor")):
        seen, new = getattr(runner, cursor), []
        with contextlib.suppress(OSError):
            new = [r for r in issuewatch._lines(runner.handle.run_dir / (name + ".jsonl")) if r.get("seq", 0) > seen]
        getattr(runner, name).extend(new)
        setattr(runner, cursor, max([seen] + [r["seq"] for r in new]))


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
