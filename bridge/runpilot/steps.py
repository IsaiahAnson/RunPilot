"""Scenario steps: checking them when a scenario loads, and running them against a live game.

A step is a one-key mapping, `{<kind>: <args>}`, plus an optional `id`. Each kind maps to plugin commands; waits
run on game time inside the plugin. The Runner keeps what the checks read later: markers with their event and
log cursors, samples, frames, spawn groups and the last projectile."""

import math
import re
import time

from . import client, lint
from .catalog import near

STEP_KINDS = ("teleport", "spawn", "look", "tap", "hold", "move", "act", "wait", "wait_for", "assert_near", "mark",
              "respawn", "sample", "capture", "console", "give", "god", "call", "autopilot")
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")          # PROTOCOL section 4: marks, groups, captures, samples
NAME_WANT = "a name of 1 to 40 lowercase letters, digits and hyphens, not starting with a hyphen"
POLL_MS = 1000                                            # no long-poll outlives a look at the game's handle
JOB_POLL_MS = 5000
CALL_S = 30
STAGE_SET_S = 230          # stage.set waits up to 120 s for the stage, 60 s for the new body and 20 s until it can act
WALK_TIMEOUT_S = 120       # a move_to or interact step's timeout_s when it gives none (ActSteps.DefaultWalkTimeoutS)
STALL_WAIT_S = 60          # how long a call waits for frames to come back (a stage load freezes the game)
STALL_POLL_S = 0.25
SETTLE_S = 180              # how long a fresh stage may take to draw steady frames
SETTLE_STEADY_S = 2.0       # frames count as steady after this long with every look under SETTLE_FRAME_MS
SETTLE_FRAME_MS = 250
WAIT_KEYS = {"seconds": "s", "ticks": "ticks", "frames": "frames"}
# What wait_for can ask the game about a body (UntilSpec.Conditions and Others; a test compares them). The game
# checks the values.
UNTIL_CONDITIONS = ("alive", "ready", "riding", "grounded", "still", "vulnerable", "count", "can_cast", "buff",
                    "no_buff", "hp_below", "hp_above", "near")
UNTIL_OTHERS = ("who", "any", "for_s", "timeout_s", "optional")
UNTIL_TIMEOUT_S = 30       # a condition's timeout_s when it gives none (UntilSpec.DefaultTimeoutS)
AUTOPILOT_KEYS = ("until", "loot", "speed", "timeout_s")    # autopilot.start's args, and the job's deadline
AUTOPILOT_LOOT = ("full", "near", "none")
AUTOPILOT_SPEED = (1, 3)
AUTOPILOT_UNTIL = ("seconds", "stage", "event", "match")
# One piece of a console line, as the game cuts it: a comment, a quoted text, the end of a command, or a word.
CONSOLE_TOKEN = re.compile(r"""//[^\n]*|/\*.*?(?:\*/|\Z)|(?P<quoted>"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?)|(?P<end>[;\n])"""
                           r"""|(?P<word>[\w.:-]+)""", re.DOTALL)
LOG_POLL_S = 0.25          # the game holds no request open for a log line, so wait_for asks again this often
MAPPING_KINDS = ("teleport", "spawn", "look", "hold", "move", "wait", "wait_for", "assert_near", "respawn", "sample",
                 "capture", "give", "call", "autopilot")
WRONG_REQUEST = frozenset(("invalid_request", "forbidden", "method_not_allowed", "too_large", "unsupported_media"))


class StepError(Exception):
    """A step that is wrong as written (found at load)."""


class StepFailed(Exception):
    """A step that couldn't do its job in the live game. refused is True when the game turned the request down for
    what it asked (an unknown name, a wrong argument, a blocked command), so trying the same run again can't help."""

    def __init__(self, message, refused=False):
        super().__init__(message)
        self.refused = refused


class Inconclusive(Exception):
    """The setup didn't reach the condition under test; evidence says how far off it was."""

    def __init__(self, why, evidence=None):
        super().__init__(why)
        self.evidence = evidence


class Died(Exception):
    """The game's process ended while a step ran."""


def _clock():
    return time


def _need(cond, what):
    if not cond:
        raise StepError(what)


def _name(value, what):
    _need(isinstance(value, str) and NAME_RE.fullmatch(value) is not None,
          "%s must be %s, not %r" % (what, NAME_WANT, value))


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _vec3(value):
    return isinstance(value, list) and len(value) == 3 and all(_num(v) for v in value)


def parse(raw, where, cat=None):
    """{kind, arg, id} for one step as written. where names it in errors ("phase main step 2")."""
    if not isinstance(raw, dict):
        raise StepError("%s: a step is a mapping like {tap: special}, not %r" % (where, raw))
    kinds = [k for k in raw if k != "id"]
    if len(kinds) != 1 or kinds[0] not in STEP_KINDS:
        raise StepError("%s: unknown step %s%s; a step is one of %s" % (
            where, ", ".join(repr(k) for k in kinds) or "(none)",
            near(kinds[0], STEP_KINDS) if len(kinds) == 1 else "", ", ".join(STEP_KINDS)))
    kind, arg = kinds[0], raw[kinds[0]]
    step_id = raw.get("id", kind)
    try:
        _need(isinstance(step_id, str) and step_id, "id must be text")
        _check(kind, arg)
        lint.step(kind, arg, cat=cat)
    except (StepError, lint.Wrong) as e:
        raise StepError("%s (%s): %s" % (where, kind, e)) from None
    return {"kind": kind, "arg": arg, "id": step_id}


def _check(kind, a):
    d = a if isinstance(a, dict) else {}
    if kind in MAPPING_KINDS:
        _need(isinstance(a, dict), "its value is a mapping")
    if kind == "teleport":
        _need(_vec3(d.get("pos")) != isinstance(d.get("target"), str), "it needs pos: [x, y, z] or target: <name>")
    elif kind == "spawn":
        _need(isinstance(d.get("master"), str), "it needs master")
        if "as" in d:
            _name(d["as"], "as")
    elif kind == "look":
        _need(isinstance(d.get("at"), str) or _vec3(d.get("at")), "it needs at: <target> or at: [x, y, z]")
    elif kind in ("tap", "god", "console", "mark"):
        _need(isinstance(a, str) and a, "its value is text")
        if kind == "mark":
            _name(a, "the mark's name")
    elif kind == "hold":
        _need(isinstance(d.get("btn"), str) and _num(d.get("for_s")), "it needs btn and for_s")
    elif kind == "move":
        _need(_num(d.get("x")) and _num(d.get("y")) and _num(d.get("for_s")), "it needs x, y and for_s")
    elif kind == "act":
        _need(isinstance(a, list) and a and all(isinstance(s, dict) for s in a), "its value is a list of act steps")
    elif kind == "wait":
        _need(len(d) == 1 and next(iter(d)) in WAIT_KEYS and _num(next(iter(d.values()))),
              "it needs exactly one of seconds, ticks, frames")
    elif kind == "wait_for":
        _check_wait_for(d)
    elif kind == "assert_near":
        _need(d.get("of") == "last_projectile", "of is last_projectile")
        _need(isinstance(d.get("targets"), str) and _num(d.get("max_m")), "it needs targets: <group> and max_m")
    elif kind == "sample":
        targets = d.get("targets")
        _need(isinstance(targets, str) or (isinstance(targets, list) and targets
                                           and all(isinstance(t, str) for t in targets)), "it needs targets")
        _need(isinstance(d.get("fields"), list) and d["fields"], "it needs fields")
        _need(_num(d.get("every_s")) and _num(d.get("for_s")), "it needs every_s and for_s")
        if "as" in d:
            _name(d["as"], "as")
    elif kind == "capture":
        _name(d.get("name"), "the capture's name")
    elif kind == "give":
        _need(isinstance(d.get("item"), str), "it needs item")
    elif kind == "call":
        _need(isinstance(d.get("command"), str), "it needs command")
        _need(isinstance(d.get("args", {}), dict), "args is a mapping")
    elif kind == "autopilot":
        _need(_num(d.get("timeout_s")), "it needs timeout_s")
        unknown = [str(k) for k in d if k not in AUTOPILOT_KEYS]
        _need(not unknown, "it doesn't know %s; it takes %s" % (", ".join(unknown), ", ".join(AUTOPILOT_KEYS)))
        _need(d.get("loot", "full") in AUTOPILOT_LOOT, "loot is one of %s" % ", ".join(AUTOPILOT_LOOT))
        speed, (low, high) = d.get("speed", 1), AUTOPILOT_SPEED
        _need(_num(speed) and low <= speed <= high, "speed is a number from %d to %d" % (low, high))
        until = d.get("until", {})
        _need(isinstance(until, dict) and all(k in AUTOPILOT_UNTIL for k in until),
              "until takes %s, not %s" % (", ".join(AUTOPILOT_UNTIL), until))
        _need("match" not in until or (isinstance(until["match"], dict) and "event" in until),
              "until's match is a mapping of the event's fields, next to event")


def _check_wait_for(d):
    named = [k for k in ("event", "skill_ready", "log") if k in d]
    _need(len(named) < 2, "it takes only one of event, skill_ready and log")
    known = {"event": None, "skill_ready": ("skill_ready", "timeout_s"),          # an event matches any other key
             "log": ("log", "source", "level", "timeout_s")}[named[0]] if named else UNTIL_CONDITIONS + UNTIL_OTHERS
    unknown = [str(k) for k in d if known is not None and k not in known]
    _need(not unknown, "it doesn't know %s; it takes %s" % (", ".join(unknown), ", ".join(known or ())))
    if named:
        _need(isinstance(d[named[0]], str) and d[named[0]], "%s is text" % named[0])
        _need("timeout_s" in d, "it needs timeout_s")
    else:
        _need(any(k in UNTIL_CONDITIONS for k in d),
              "it needs event, skill_ready, log, or a condition: %s" % ", ".join(UNTIL_CONDITIONS))
    _need("timeout_s" not in d or (_num(d["timeout_s"]) and d["timeout_s"] > 0), "timeout_s is seconds above 0")


def matches(value, want):
    """A string matches the full value or its last dotted segment; anything else must be equal."""
    if isinstance(want, str) and isinstance(value, str):
        return value == want or value.rsplit(".", 1)[-1] == want
    return value == want


def console_commands(line):
    """The names of the commands on a console line, in small letters: the game takes several with ; between them, and
    a name's capitals don't count."""
    names, first = [], True
    for token in CONSOLE_TOKEN.finditer(line):
        if token["end"]:
            first = True
        elif first and (token["quoted"] or token["word"]):
            names.append((token["word"] or token["quoted"].strip("\"'")).casefold())
            first = False
    return names


def walk_seconds(act_steps):
    """The real seconds an act list's walk steps (move_to, interact) may take: each one's timeout_s, or the
    game's default when it gives none."""
    total = 0
    for s in act_steps:
        if isinstance(s, dict) and ("move_to" in s or "interact" in s):
            given = s.get("timeout_s")
            total += given if _num(given) and given > 0 else WALK_TIMEOUT_S
    return total


def act_seconds(act_steps):
    """The longest an act list may take. A wait or a hold counts game seconds, which pass slower than real ones on a
    busy PC, so it gets three times its length; a condition's limit and a walk's are real seconds in the game."""
    total, real = 0, 0
    for s in act_steps:
        if not isinstance(s, dict):
            continue
        wait, wait_for = ([s[k] if isinstance(s.get(k), dict) else {} for k in ("wait", "wait_for")])
        if wait_for and "event" not in wait_for:
            real += wait_for["timeout_s"] if _num(wait_for.get("timeout_s")) else UNTIL_TIMEOUT_S
            wait_for = {}
        total += sum(value for value in (s.get("for_s"), wait.get("s"), wait_for.get("timeout_s")) if _num(value))
    return 3 * total + real + walk_seconds(act_steps)


def _restarting(e):
    """True for the empty 200 a rebuilding listener gives (client._request)."""
    return e.status == 200 and e.kind == "unavailable" and e.retryable


def _wrong_request(e, call=False):
    """True when the game refused the request for what it asked, not for timing or game state."""
    if e.retryable:
        return False
    return e.kind in WRONG_REQUEST or (call and e.kind == "not_found")


class Runner:
    """Runs steps against one attached run. handle is the launcher's RunHandle (lease held)."""

    def __init__(self, handle, after=None, borrowed=()):
        """after is the runner of the run before this one in the same game: this one reads on where that one stopped.
        borrowed are the console commands that game allows for other scenarios only, in small letters."""
        self.handle, self.api, self.borrowed = handle, handle.client, borrowed
        self._dedupe = None
        self.lease = handle.keeper.lease_id if handle.keeper is not None else None
        self.events, self.logs = [], []
        self.events_dropped, self.logs_dropped = 0, 0
        self.event_cursor = after.event_cursor if after is not None else 0
        self.log_cursor = after.log_cursor if after is not None else 0
        self.log_at = after.log_at if after is not None else (0, 0)    # the newest line read: (its record, its repeat)
        self.markers, self.samples, self.frames = [], [], []
        self.groups = {}                       # spawn `as` -> the bodies that call returned
        self.results = {}                      # a step's id -> the answer of its call, act, console, condition or round
        self.steps = []                        # one record a step: where it was and how long it took
        self._prev_cursor = self.event_cursor  # the event cursor when the step before this one began
        self._prev_log = self.log_at           # and the newest log line

    # --- talking to the game ---

    def alive(self):
        if self.handle.proc.wait(0):
            raise Died("the game ended")

    def settle(self):
        """Waits until the game has drawn steady frames for SETTLE_STEADY_S. A stage load draws a frame every few
        seconds for a while; a call sent then sits in the queue past its deadline, and a tap lands on a frozen game."""
        started, steady_from = time.monotonic(), None
        while True:
            self.alive()
            try:
                h = self.api.health()
            except client.RunPilotError as e:
                raise StepFailed("the game's health didn't answer: %s" % e) from None
            now = time.monotonic()
            age = h.get("frameAgeMs")
            if not h.get("stalled") and isinstance(age, (int, float)) and age < SETTLE_FRAME_MS:
                steady_from = steady_from if steady_from is not None else now
                if now - steady_from >= SETTLE_STEADY_S:
                    return
            else:
                steady_from = None
            if now - started >= SETTLE_S:
                raise StepFailed("the stage didn't reach steady frames within %d s" % SETTLE_S)
            time.sleep(STALL_POLL_S)

    def _dedupes(self):
        """True when the game answers a repeated requestId with the first call's job, as its health says."""
        if self._dedupe is None:
            self._dedupe = self.api.health().get("requestIds") is True
        return self._dedupe

    def _wait_out(self, e, waited_from, what):
        """One more short wait for a stalled or rebuilding game; raises e, with how long it lasted, once
        STALL_WAIT_S has passed. Returns when the wait began."""
        waited_from = waited_from if waited_from is not None else time.monotonic()
        if time.monotonic() - waited_from >= STALL_WAIT_S:
            raise client.RunPilotError(e.kind, e.status, "%s; still no %s after %d s" % (e.message, what,
                                                                                         STALL_WAIT_S)) from None
        self.alive()
        time.sleep(STALL_POLL_S)
        return waited_from

    def call(self, command, args=None, timeout_s=CALL_S):
        """The command's result. A job is followed in 5 s looks, with the game's handle checked between them."""
        self.alive()
        if command in ("run.start", "session.start"):
            self.pull()
            self._prev_log = self.log_at       # a first wait for a log line isn't met by what the boot wrote
        following = False
        try:
            waited_from, lost = None, None
            request_id = client.new_request_id()             # the same for every try, so the game runs it once
            while True:
                try:
                    if lost is not None and not self._dedupes():
                        raise client.RunPilotError(lost.kind, lost.status, "%s. This game doesn't know request "
                                                   "ids, so the command isn't sent again: it may have run"
                                                   % lost.message) from None
                    r = self.api.call(command, args or {}, lease_id=self.lease, timeout_ms=int(timeout_s * 1000),
                                      wait_ms=JOB_POLL_MS, follow=False, request_id=request_id)
                    break
                except client.RunPilotError as e:
                    # A stalled game refuses the call before running it. A listener that is being rebuilt answers
                    # an empty 200, and the call may or may not have reached the game: it is sent again with the
                    # same requestId, which the game answers with the first call's job.
                    stalled = e.status == 503 and "stalled" in e.message
                    restarting = _restarting(e)
                    if not (stalled or restarting):
                        raise
                    lost = e if restarting and lost is None else lost
                    waited_from = self._wait_out(e, waited_from, "frame" if stalled else "answer")
            if not (isinstance(r, dict) and set(r) == {"jobId"}):
                return r
            following = True
            waited_from = None
            while True:
                self.alive()
                try:
                    env = self.api.job(r["jobId"], wait_ms=JOB_POLL_MS)
                except client.RunPilotError as e:
                    if not _restarting(e):                   # asking about a job changes nothing: ask again
                        raise
                    waited_from = self._wait_out(e, waited_from, "answer")
                    continue
                waited_from = None
                if "result" in env and (env.get("job") or {}).get("state", "done") == "done":
                    return env["result"]
        except client.RunPilotError as e:
            if self.handle.proc.wait(0):
                raise Died("the game ended") from None
            raise StepFailed("%s failed: %s" % (command, e),
                             refused=_wrong_request(e, call=not following)) from e          # the MCP server reads the kind from the cause

    def pull(self):
        """Reads every new event and log record into events and logs and moves the cursors."""
        try:
            while True:
                got, nxt, lost = self.api.events(after=self.event_cursor, limit=500)
                self.events_dropped += lost or 0
                self.events += got
                done = nxt == self.event_cursor or len(got) < 500
                self.event_cursor = max(self.event_cursor, nxt)
                if done:
                    break
            while True:
                # The newest record is read again: the same line within a second only counts up its repeat.
                got, nxt, lost, _ = self.api.logs(after=max(0, self.log_cursor - 1), limit=500)
                self.logs_dropped += lost or 0
                new, again = got, self.log_at
                if got:
                    self.log_at = (got[-1]["seq"], got[-1].get("repeat") or 1)
                if got and got[0]["seq"] == self.log_cursor:
                    if self.logs:
                        self.logs[-1].update(got[0])
                        new = got[1:]
                    elif (got[0]["seq"], got[0].get("repeat") or 1) <= again:
                        new = got[1:]              # the run before this one read it, and it hasn't come again since
                self.logs += new
                done = nxt == self.log_cursor or len(got) < 500
                self.log_cursor = max(self.log_cursor, nxt)
                if done:
                    break
        except client.RunPilotError as e:
            if self.handle.proc.wait(0):
                raise Died("the game ended") from None
            raise StepFailed("reading events and logs failed: %s" % e) from None

    # --- steps ---

    def run(self, step, phase, index):
        """Runs one step. Raises StepFailed, Inconclusive or Died."""
        self.pull()
        before = self._prev_cursor
        self._log_before, self._prev_log = self._prev_log, self.log_at
        self._prev_cursor = self.event_cursor
        self.markers.append({"id": step["id"], "phase": phase, "step": index, "kind": step["kind"],
                             "eventCursor": self.event_cursor, "logCursor": self.log_cursor,
                             "t": round(_clock().time(), 3)})
        started, ok, missed = time.monotonic(), False, None
        try:
            missed = getattr(self, "_" + step["kind"])(step["arg"], step, phase, before)
            ok = True
        finally:
            self.steps.append(dict({"phase": phase, "step": index, "id": step["id"], "kind": step["kind"], "ok": ok,
                                    "s": round(time.monotonic() - started, 2)}, **missed or {}))

    def _teleport(self, a, *_):
        args = {"to": a["pos"]} if "pos" in a else {"target": a["target"]}
        if "yaw" in a:
            args["yaw"] = a["yaw"]
        self.call("player.teleport", args)

    def _spawn(self, a, *_):
        bodies = self.call("spawn", dict(a))
        if "as" in a:
            self.groups[a["as"]] = bodies if isinstance(bodies, list) else []

    def _look(self, a, *_):
        self.call("look.at", {"target": a["at"]} if isinstance(a["at"], str) else {"point": a["at"]})

    def _act(self, a, step=None, *_):
        r = self.call("act", {"steps": a}, timeout_s=act_seconds(a) + CALL_S)
        if step is not None:
            self.results[step["id"]] = r

    def _tap(self, a, *_):
        self._act([{"tap": a}])

    def _hold(self, a, *_):
        self._act([{"hold": a["btn"], "for_s": a["for_s"]}])

    def _move(self, a, *_):
        self._act([{"move": {"x": a["x"], "y": a["y"]}, "for_s": a["for_s"]}])

    def _wait(self, a, *_):
        key, value = next(iter(a.items()))
        self._act([{"wait": {WAIT_KEYS[key]: value}}])

    def _wait_for(self, a, step, phase, before):
        """Returns what the step's record says beyond ok: notMet, for an optional condition that never came true."""
        if "skill_ready" in a:
            r = self.call("skills.ready", {"skill": a["skill_ready"], "wait_s": a["timeout_s"]},
                          timeout_s=a["timeout_s"] + CALL_S)
            if isinstance(r, dict) and r.get("ready") is False:
                raise StepFailed("skill %s wasn't ready within %s s%s" % (
                    a["skill_ready"], a["timeout_s"], ": %s" % r["notReady"] if r.get("notReady") else ""))
            return
        if "log" in a:
            return self._wait_for_log(a)
        if "event" not in a:
            r = self.call("state.wait", dict(a), timeout_s=a.get("timeout_s", UNTIL_TIMEOUT_S) + CALL_S)
            self.results[step["id"]] = r
            return {"notMet": r.get("notMet")} if isinstance(r, dict) and r.get("met") is False else None
        kind = a["event"]
        want = {k: v for k, v in a.items() if k not in ("event", "timeout_s")}
        # From the step before this one: the event may come while that step (the tap) is still answering.
        cursor = before
        deadline = _clock().monotonic() + a["timeout_s"]
        while True:
            self.alive()
            left_ms = int(max(0, deadline - _clock().monotonic()) * 1000)
            try:
                got, nxt, _ = self.api.events(after=cursor, wait_ms=min(POLL_MS, left_ms), kinds=[kind], limit=500)
            except client.RunPilotError as e:
                if self.handle.proc.wait(0):
                    raise Died("the game ended") from None
                raise StepFailed("waiting for %s failed: %s" % (kind, e), refused=_wrong_request(e)) from None
            for e in got:
                data = e.get("data") or {}
                if all(k in data and matches(data[k], v) for k, v in want.items()):
                    # The next step starts after this event, so a second wait_for needs a second event.
                    self._prev_cursor = max(self._prev_cursor, e.get("seq") or 0)
                    return
            cursor = max(cursor, nxt)
            if _clock().monotonic() >= deadline:
                raise StepFailed("no %s event%s within %s s" % (
                    kind, (" with " + ", ".join("%s %s" % kv for kv in want.items())) if want else "",
                    a["timeout_s"]))

    def _wait_for_log(self, a):
        """Waits for a log line that contains the text (and has the source and level, when given), from the step
        before this one on: the line may come while that step is still answering. A line that came again in the
        record it was counted in before is a new line."""
        deadline = _clock().monotonic() + a["timeout_s"]
        seq, repeat = self._log_before
        at = sum(1 for r in self.logs if r["seq"] < seq)
        while True:
            self.pull()
            for rec in self.logs[at:]:
                if rec["seq"] == seq and (rec.get("repeat") or 1) <= repeat:
                    continue
                if a["log"] in "%s\n%s" % (rec.get("text") or "", rec.get("stack") or "") and all(
                        key not in a or str(rec.get(key)).casefold() == str(a[key]).casefold()
                        for key in ("source", "level")):
                    # A second wait_for needs a second line, also one that was there before this wait began.
                    self._prev_log = (rec["seq"], repeat + 1 if rec["seq"] == seq else 1)
                    return
            at = max(0, len(self.logs) - 1)
            if _clock().monotonic() >= deadline:
                raise StepFailed("no log line with %r%s within %s s" % (
                    a["log"], "".join(" and %s %s" % (k, a[k]) for k in ("source", "level") if k in a), a["timeout_s"]))
            time.sleep(LOG_POLL_S)

    def _assert_near(self, a, *_):
        self.pull()
        shots = [e for e in self.events if e.get("kind") == "projectile.spawned"
                 and isinstance((e.get("data") or {}).get("position"), list)]
        if not shots:
            raise Inconclusive("no projectile was seen, so nothing landed near %s" % a["targets"])
        at = shots[-1]["data"]["position"]
        bodies = [b for b in self.groups.get(a["targets"], [])
                  if isinstance(b, dict) and isinstance(b.get("position"), list)]
        if not bodies:
            raise StepFailed("assert_near: no spawn step made group %s" % a["targets"])
        distances = sorted(round(math.dist(at, b["position"]), 1) for b in bodies)
        if distances[0] > a["max_m"]:
            raise Inconclusive("the last projectile landed %s m from the nearest of %s (limit %s m)"
                               % (distances[0], a["targets"], a["max_m"]),
                               {"projectile": at, "distances": distances, "max_m": a["max_m"]})

    def _mark(self, a, *_):
        r = self.call("harness.mark", {"name": a})
        self.pull()
        self.markers.append({"name": a, "seq": r.get("seq"), "t": r.get("t"), "frame": r.get("frame"),
                             "eventCursor": r.get("seq"), "logCursor": self.log_cursor})

    def _respawn(self, a, *_):
        self.call("player.respawn", {k: a[k] for k in ("at", "yaw", "wait_ready") if k in a})

    def _sample(self, a, step, phase, *_):
        targets = [a["targets"]] if isinstance(a["targets"], str) else list(a["targets"])
        args = {"targets": targets, "fields": a["fields"], "everyS": a["every_s"], "forS": a["for_s"]}
        if "as" in a:
            args["as"] = a["as"]
        after = self.events[-1].get("t") if self.events else None       # a sample of nobody has no time of its own
        result = self.call("state.sample", args, timeout_s=3 * a["for_s"] + CALL_S)
        self.samples.append({"id": step["id"], "phase": phase, "targets": targets, "fields": a["fields"],
                             "afterT": after, "result": result})

    def _capture(self, a, step, phase, *_):
        r = self.call("capture.save", {k: a[k] for k in ("name", "size", "hud") if k in a})
        self.frames.append(dict(r if isinstance(r, dict) else {}, name=a["name"], phase=phase))

    def _console(self, a, step, *_):
        self._own_commands(a)
        self.results[step["id"]] = self.call("console.run", {"line": a})

    def _own_commands(self, line):
        """Fails a console line that the game runs only because another scenario in it asked for the command."""
        for command in console_commands(str(line)):
            if command in self.borrowed:
                raise StepFailed("%s isn't in this scenario's console_allow" % command, refused=True)

    def _give(self, a, *_):
        self.call("items.give", {k: a[k] for k in ("item", "count") if k in a})

    def _god(self, a, *_):
        self.call("player.god", {"mode": a})

    def _call(self, a, step, *_):
        if a["command"] == "console.run":
            self._own_commands((a.get("args") or {}).get("line"))
        usual = STAGE_SET_S if a["command"] == "stage.set" else CALL_S
        self.results[step["id"]] = self.call(a["command"], a.get("args") or {}, timeout_s=a.get("timeout_s", usual))

    def _autopilot(self, a, step, *_):
        """Waits for the autopilot job; its summary is kept under the step's id. A cancelled or failed job fails
        the step with the job's message."""
        self.results[step["id"]] = self.call("autopilot.start", {k: v for k, v in a.items() if k != "timeout_s"},
                                             timeout_s=a["timeout_s"])
