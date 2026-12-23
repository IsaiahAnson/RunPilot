r"""rp watch: the process, focus and Steam watcher of one lab run (design section 8).

launch starts it through WMI right after the game and hands it the lab lock. It reads every path from the run's
run.json, finds the game, holds the guard and hello deadlines, ends any RoR2 that isn't the run's own (never his
own game), demotes a stolen focus, and renews a held run's lease. Once the game has exited it ends the game's
children, collects the run (launcher.collect) and releases the lock. After a failure it keeps the lock until
Steam has settled: StateFlags 4 and no RoR2 start for 5 minutes, then it verifies the saves again.

Watcher is one 250 ms look at the processes; Run is the whole flow, one step at a time, so tests can drive it
on a fake clock.
"""

import os
import re
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import baseline, boots, client, config, fsutil, games, jsonio, lab, launcher, procs

clock = time
TICK_S = 0.25
CRASH_EXE = "unitycrashhandler64.exe"
GUI_EXE = "bepinex_gui.exe"
USER_INPUT_MS = 1000          # a focus switch this soon after his own input is his
# exit.json reasons that are an ordinary end of a run. Any other reason after hello (signin-not-lab, lobby, a
# guard reason) is a safety exit: it is a failure and gets the settle hold, whichever tick sees it first.
# game-exit: an Unreal game ended itself (its window closed, or its own code quit), as quit-intercepted is for Unity.
CLEAN_EXITS = ("quit-requested", "orphan", "quit-intercepted", "game-exit")
STOP_MARKERS = ("stopping.json", "terminated.json")
WINDOW_RECTS = 4              # how many of the game window's places the cursor check remembers
HEALTH_EVERY_S = 1.0
RENEW_EVERY_S = 2.0
ADOPT_WAIT_S = 30.0           # how long the watcher waits for launch to hand it the lock
LOG_READ_MAX = 1 << 20
FILETIME_EPOCH_S = 11644473600
GUARD_LOADED = " from [RunPilot.Guard "            # BepInEx's line for the guard's patcher, before any patcher runs
PRELOADER_DONE = "BepInEx] Preloader finished"     # after the last patcher, before any game code
_ATTACH = re.compile(r"--attach\s+(\d+)", re.IGNORECASE)


def _clock():
    return globals()["clock"]


def _unix(filetime_ticks):
    return filetime_ticks / 10_000_000 - FILETIME_EPOCH_S


def bad_end(run_dir, why):
    """The failure that a game leaves which said hello and then ended for this reason (why in exit.json, None without one),
    or None when that is an ordinary end."""
    if why is not None:
        return None if why in CLEAN_EXITS else "the game ended itself: %s" % why
    # no exit record: a crash or a kill, unless rp stop is ending it (it writes stopping.json before it asks the game to quit)
    if any(os.path.lexists(run_dir / name) for name in STOP_MARKERS):
        return None
    return "the game ended without an exit record (a crash or a kill)"


# ---- the command line ----------------------------------------------------------------------------------

def split_cmdline(line):
    """The arguments of a Windows command line, split the way CommandLineToArgvW and the C runtime split them."""
    args, i, n = [], 0, len(line)
    while i < n and line[i] in " \t":
        i += 1
    if i >= n:
        return args
    if line[i] == '"':                     # the program name: no escapes, up to the next quote
        j = line.find('"', i + 1)
        j = n if j < 0 else j
        args.append(line[i + 1:j])
        i = j + 1
    else:
        j = i
        while j < n and line[j] not in " \t":
            j += 1
        args.append(line[i:j])
        i = j
    while True:
        while i < n and line[i] in " \t":
            i += 1
        if i >= n:
            return args
        cur, quoted = [], False
        while i < n and (quoted or line[i] not in " \t"):
            c = line[i]
            if c == "\\":
                k = i
                while k < n and line[k] == "\\":
                    k += 1
                count = k - i
                if k < n and line[k] == '"':
                    cur.append("\\" * (count // 2))
                    if count % 2:
                        cur.append('"')
                        i = k + 1
                    else:
                        i = k                # the quote opens or closes a quoted part
                else:
                    cur.append("\\" * count)
                    i = k
                continue
            if c == '"':
                if quoted and i + 1 < n and line[i + 1] == '"':
                    cur.append('"')
                    i += 2
                    continue
                quoted = not quoted
                i += 1
                continue
            cur.append(c)
            i += 1
        args.append("".join(cur))


def _value_after(args, *names):
    wanted = {n.lower() for n in names}
    for k in range(1, len(args) - 1):
        if args[k].lower() in wanted:
            return args[k + 1]
    return None


def _norm(path):
    return os.path.normcase(os.path.normpath(str(path)))


def _inside(path, root):
    return _norm(path).startswith(_norm(root).rstrip("\\/") + os.sep)


def classify(cmdline, run_id, paths, pid=None, launched_pid=None, claim_external=False):
    """ours (it carries this run's --runpilot session, matches a direct-exe launchedPid, or is the sole unclaimed
    steam-direct external-watch process), his (its Doorstop target is in the mod manager's profiles), lab (its target
    is in the lab's profiles) or foreign. his is checked first: a game booting his own profile is never ours, whatever
    else its command line holds."""
    args = split_cmdline(cmdline or "")
    target = _value_after(args, "--doorstop-target-assembly", "--doorstop-target")
    if target and _inside(target, paths.tmm_profiles):
        return "his"
    session = _value_after(args, "--runpilot")
    if session and _norm(session) == _norm(paths.lab_root / "runs" / run_id / "session.json"):
        return "ours"
    if launched_pid is not None and pid is not None and pid == launched_pid:
        return "ours"
    if (claim_external and not paths.spec.has_doorstop and paths.spec.connector == "external-watch"
            and paths.spec.launch.provider == "steam-direct" and launched_pid is None):
        return "ours"
    if target and _inside(target, paths.lab_root / "profiles"):
        return "lab"
    return "foreign"


def attached_to(cmdline):
    """The pid in a crash handler's --attach <pid>, or None."""
    m = _ATTACH.search(cmdline or "")
    return int(m.group(1)) if m else None


# ---- one look at the processes -------------------------------------------------------------------------

class Seen:
    """A RoR2 process, opened by handle when first seen."""

    def __init__(self, pid, handle, kind, expect, clock, max_age=None):
        self.pid, self.handle, self.kind, self.expect = pid, handle, kind, expect
        self.start = _unix(expect.created)            # wall time, for comparing with file times only
        # The same moment on the monotonic clock, worked out once: every deadline counts from here, so a
        # wall-clock step (a time sync, DST) can't shorten or stretch one. That one sum still reads the wall
        # clock. max_age bounds it: a process that wasn't listed at the watcher's last look is no older than
        # the time since then, whatever the wall clock did in between.
        age = max(0.0, clock.time() - self.start)
        self.start_mono = clock.monotonic() - (age if max_age is None else min(age, max_age))
        self.ended = False
        self.by_us = False
        self.lab_kill = False


class Child:
    def __init__(self, pid, name, handle, expect):
        self.pid, self.name, self.handle, self.expect = pid, name, handle, expect


class Watcher:
    """Each tick(): opens and classifies every new Risk of Rain 2.exe, tracks the game's children, demotes a
    focus the game took without his input, frees a cursor clip it holds, and logs every observation to
    watch.jsonl.

    - his: raises LaunchError("your own game started") and never touches it;
    - a second ours, or any other RoR2 next to the game: raises LaunchError("another launcher raced");
    - lab and foreign before the game: ended through their handle (unguarded). With expect "lab" (the
      selftest's fail-dead cases) a lab-profile game gets the guard deadline first; a foreign one never does;
    - quiet (after a failed run): anything but his is ended."""

    def __init__(self, paths, run_id, own_handle=None, expect="ours", clock=None, launched_pid=None):
        if expect not in ("ours", "lab"):
            raise ValueError("expect is ours or lab")
        self.paths, self.run_id, self.expect_kind = paths, run_id, expect
        self._launched_pid = launched_pid
        self._game_exe = paths.game_exe.name.lower()
        self._crash_exes = paths.spec.launch.crash_exes
        self._gui_exes = paths.spec.launch.gui_exes
        self.clock = clock if clock is not None else _clock()
        self.run_dir = paths.lab_root / "runs" / run_id
        self.log_path = self.run_dir / "watch.jsonl"
        config.assert_writable(paths, self.log_path)
        self.seen = {}
        self.game = None
        self.children = {}
        self.skipped = set()
        self.unguarded = False
        self.quiet = False
        self.last_start = None
        self.kill_after_s = launcher.GUARD_DEADLINE_S
        self.owner = None
        self.port = None
        self.token = None
        self._client = None
        self._next_health = 0.0
        self._fg = None
        self._fg_user = None
        self._stolen = None           # (hwnd, monotonic) of a foreground the game took and hasn't given back yet
        self._looked = None           # (monotonic, the game pids listed) at the previous tick
        self.booting = True           # until hello: Unity's new window takes the foreground, and never by his choice
        # A clip that predates attachment may belong to the user's foreground app.
        # Never acquire it just because a game window later covers the same point.
        try:
            self._clip = tuple(procs.clip_rect())
        except procs.ProcError:
            self._clip = None
        self._clip_ambiguous = True
        self._clip_reported = None
        self._windows = []
        if own_handle is not None:
            kind = classify(own_handle.cmdline(), run_id, paths, pid=own_handle.pid,
                            launched_pid=self._launched_pid, claim_external=True)
            rec = Seen(own_handle.pid, own_handle, kind,
                       own_handle.expect(run_id=run_id if (kind == "ours" and paths.spec.has_doorstop) else None), self.clock)
            self.seen[rec.pid] = rec
            self.game = rec

    # -- the log --
    def log(self, kind, data=None):
        when = datetime.fromtimestamp(self.clock.time()).astimezone().isoformat(timespec="milliseconds")
        jsonio.append_jsonl(self.log_path, {"t": when, "kind": kind, "data": data or {}})

    # -- a tick --
    def tick(self):
        looked = self.clock.monotonic()               # before the listing: what it misses started after this
        entries = procs.snapshot()
        games_pids = {e.pid for e in entries if e.exe.lower() == self._game_exe}
        before, self._looked = self._looked, (looked, games_pids)
        fresh = []
        for pid in sorted(games_pids):
            if pid not in self.seen:
                new = before is not None and pid not in before[1]
                rec = self._open_game(pid, max(0.0, self.clock.monotonic() - before[0]) if new else None)
                if rec is not None:
                    fresh.append(rec)
        self._mark_exits()
        now = self.clock.monotonic()
        for rec in fresh:
            self.last_start = now
            self.log("game_seen", {"pid": rec.pid, "kind": rec.kind})
        if any(r.kind == "his" for r in fresh) and not self.quiet:
            raise launcher.LaunchError("your own game started")
        failed = None
        for rec in fresh:                     # each on its own: one that fails must not leave the rest unplaced,
            try:                              # because none of them is ever "fresh" again
                self._place(rec)
            except Exception as e:
                self.log("place_failed", {"pid": rec.pid, "kind": rec.kind, "why": "%s: %s" % (type(e).__name__, e)})
                failed = failed or e
        if failed is not None:
            raise failed
        if self.game is not None and not self.quiet:
            if any(r is not self.game and r.kind != "his" and not r.ended and not r.lab_kill
                   for r in self.seen.values()):
                raise launcher.LaunchError("another launcher raced")
        self._lab_kills()
        if self.game is not None and not self.game.ended:
            self._track_children(entries)
            self._focus()
            self._cursor()

    def _open_game(self, pid, max_age=None):
        handle = procs.open_process(pid)
        if handle is None:
            return None
        can_claim = (self.game is None and not self.quiet
                     and not any(r.kind == "ours" for r in self.seen.values()))
        try:
            kind = classify(handle.cmdline(), self.run_id, self.paths, pid=pid,
                            launched_pid=self._launched_pid, claim_external=can_claim)
            expect = handle.expect(run_id=self.run_id if (kind == "ours" and self.paths.spec.has_doorstop) else None)
        except procs.ProcError:
            handle.close()
            return None                       # mid-exit or unreadable: the next tick looks again
        rec = Seen(pid, handle, kind, expect, self.clock, max_age)
        self.seen[pid] = rec
        return rec

    def _place(self, rec):
        if rec.kind == "his":
            return
        if self.quiet:
            self._end(rec, "started after the run")
            return
        is_game = rec.kind == "ours" or (self.expect_kind == "lab" and rec.kind == "lab")
        if self.game is None and is_game:
            self.game = rec
            if self.expect_kind == "lab":
                rec.lab_kill = True           # a fail-dead case must end itself; it gets the guard deadline
            return
        if self.game is not None and rec.kind == "ours":
            raise launcher.LaunchError("another launcher raced")
        if self.expect_kind == "lab" and rec.kind == "lab":
            rec.lab_kill = True               # the guard runs in a lab-profile boot: it waits out the guard deadline
            return
        # foreign has no Doorstop target: a vanilla game on his real profile with no guard in it. It gets no
        # deadline in either mode: before the game it is ended at once, next to the game tick() calls it a race.
        if self.game is None:
            self._end(rec, "started without this run's arguments")
            self.unguarded = True

    def _mark_exits(self):
        for rec in self.seen.values():
            if not rec.ended and rec.handle.wait(0):
                rec.ended = True
                code = None
                try:
                    code = rec.handle.exit_code()
                except procs.ProcError:
                    pass
                self.log("game_exited", {"pid": rec.pid, "kind": rec.kind, "code": code})

    def _lab_kills(self):
        now = self.clock.monotonic()
        for rec in list(self.seen.values()):
            if rec.lab_kill and not rec.ended and now >= rec.start_mono + self.kill_after_s:
                self._end(rec, "the guard deadline passed")

    def _end(self, rec, why):
        try:
            ended = rec.handle.terminate(rec.expect)
        except procs.ProcError as e:
            self.log("end_failed", {"pid": rec.pid, "why": str(e)})
            return False
        rec.ended = True
        rec.by_us = rec.by_us or ended
        self.log("game_ended" if ended else "game_gone", {"pid": rec.pid, "kind": rec.kind, "why": why})
        return ended

    def end_game(self, why):
        if self.game is not None and not self.game.ended:
            self._end(self.game, why)

    def game_exited(self):
        if self.game is None:
            return False
        if not self.game.ended and self.game.handle.wait(0):
            self._mark_exits()
        return self.game.ended

    # -- children --
    def _track_children(self, entries):
        for e in entries:
            name = e.exe.lower()
            if (name not in self._crash_exes and name not in self._gui_exes) or e.pid in self.children or e.pid in self.skipped:
                continue
            handle = procs.open_process(e.pid)
            if handle is None:
                continue
            try:
                if name in self._crash_exes:
                    ours = attached_to(handle.cmdline()) == self.game.pid
                    expect = handle.expect() if ours else None
                else:
                    ours = handle.parent_pid() == self.game.pid
                    expect = handle.expect(parent_pid=self.game.pid) if ours else None
            except procs.ProcError:
                handle.close()
                continue
            if not ours:
                self.skipped.add(e.pid)
                handle.close()
                continue
            self.children[e.pid] = Child(e.pid, name, handle, expect)
            self.log("child_seen", {"pid": e.pid, "exe": e.exe})

    def children_running(self):
        return [c for c in self.children.values() if not c.handle.wait(0)]

    def end_children(self):
        """Ends every tracked child still running, after re-reading that it still belongs to the game."""
        for child in self.children_running():
            try:
                if child.name in self._crash_exes:
                    if attached_to(child.handle.cmdline()) != self.game.pid:
                        self.log("child_left", {"pid": child.pid, "why": "no longer attached to the game"})
                        continue
                elif child.handle.parent_pid() != self.game.pid:
                    self.log("child_left", {"pid": child.pid, "why": "another parent"})
                    continue
                child.handle.terminate(child.expect)
                self.log("child_ended", {"pid": child.pid, "exe": child.name})
            except procs.ProcError as e:
                self.log("end_failed", {"pid": child.pid, "why": str(e)})

    # -- his PC --
    def _human(self):
        """The input owner is Human. Until hello it counts as not Human; after hello it comes from /v1/health,
        at most once a second, and only once the API listener is the game's."""
        now = self.clock.monotonic()
        if self.port is not None and now >= self._next_health:
            self._next_health = now + HEALTH_EVERY_S
            if procs.listener_pid(self.port) == self.game.pid and self.token:
                try:
                    if self._client is None:
                        self._client = client.Client(self.port, self.token, timeout_s=2)
                    owner = self._client.health().get("owner")
                    if isinstance(owner, str):
                        self.owner = owner
                except client.RunPilotError:
                    pass
        return self.owner == "Human"

    def _focus(self):
        """Gives back a foreground the game took. Whoever owns input, the game keeps the foreground only when
        he gave it: his own input came within a second before the switch. The plugin's owner is Human by
        default, so the owner can't be what turns this net off (M2 review)."""
        hwnd = procs.foreground_hwnd()
        newly = hwnd != self._fg
        self._fg = hwnd
        tree = {self.game.pid} | set(self.children)
        owner_pid = procs.window_pid(hwnd) if hwnd else 0
        if not hwnd or owner_pid not in tree:
            self._fg_user = None
            if self._stolen is not None:
                taken, since = self._stolen
                self._stolen = None
                self.log("harness.focus_returned", {"hwnd": taken, "elapsedMs": self._game_ms(),
                                                    "heldMs": int((self.clock.monotonic() - since) * 1000)})
            return
        if newly:
            # During boot his input proves nothing: he can't have picked a window that has only just appeared.
            if not self.booting and procs.idle_ms() < USER_INPUT_MS:
                self._fg_user = hwnd
                self.log("focus_user", {"pid": owner_pid, "hwnd": hwnd})
                return
            self._fg_user = None
            if self._stolen is None:
                self._stolen = (hwnd, self.clock.monotonic())
            self.log("harness.focus_stolen", {"pid": owner_pid, "hwnd": hwnd, "elapsedMs": self._game_ms()})
        if hwnd == self._fg_user:
            return
        procs.demote_window(hwnd)

    def _game_ms(self):
        return round(1000 * (self.clock.monotonic() - self.game.start_mono))

    def _cursor(self, after_exit=False):
        """Logs a cursor clip, and frees one that is the lab game's own. Unity locks the cursor for a window
        that never had the foreground, and the clip outlives the process (LIVE A), so he could come back to a
        mouse stuck on one point. Only a clip that matches the game's window is touched, and never while he
        plays the lab game himself: the owner is Human and he put its window in front (_focus runs first)."""
        tree = {self.game.pid} | set(self.children)
        try:
            rect, full = tuple(procs.clip_rect()), tuple(procs.virtual_screen())
            if not after_exit:
                for client in procs.client_rects(tree):
                    if not self._windows:
                        self.log("window_seen", {"elapsedMs": self._game_ms()})
                    if client not in self._windows:
                        self._windows = (self._windows + [client])[-WINDOW_RECTS:]
        except procs.ProcError:
            self._clip = None
            return
        if rect == full:
            self._clip = full
            return
        front = procs.foreground_hwnd()
        pid = procs.window_pid(front) if front else 0
        he_plays = (not after_exit and bool(front) and front == self._fg_user
                    and pid in tree and self._human())
        ours = any(clip_is_games(rect, client, full) for client in self._windows)
        if rect != self._clip:
            self._clip_ambiguous = self._clip is None
            self._clip = rect
            self._clip_reported = None
        if not ours:
            self._clip_ambiguous = True
            if not he_plays and self._clip_reported is None:
                self.log("cursor_clip_other", {"rect": list(rect)})
                self._clip_reported = "other"
            return
        if he_plays:
            return
        if front and pid not in tree and not self._clip_ambiguous:
            try:
                self._clip_ambiguous = not pid or any(
                    clip_is_games(rect, client, full) for client in procs.client_rects({pid}))
            except procs.ProcError:
                self._clip_ambiguous = True
        # Keep a single failing observation even when attribution is insufficient
        # to change the desktop. Only a changed clip or a free sample starts over.
        if self._clip_reported != "match":
            self.log("harness.cursor_clipped", {"rect": list(rect),
                                               "ownership": "ambiguous" if self._clip_ambiguous else "matching"})
            self._clip_reported = "match"
        if self._clip_ambiguous:
            return
        try:
            if front != procs.foreground_hwnd() or rect != tuple(procs.clip_rect()):
                return
        except procs.ProcError:
            return
        if procs.release_clip():
            self.log("harness.cursor_released", {"rect": list(rect), "afterExit": after_exit})
            self._clip = full

    def cursor_after_exit(self):
        """Once the game has ended: frees a clip it left behind, whoever owned input."""
        if self.game is not None:
            self._cursor(after_exit=True)


def clip_is_games(clip, client, full):
    """True when the cursor clip is one the game's window set: its client rect (as Windows clamps it to the
    screen) for a confined cursor, or a single point inside or on the edge of it for a locked one. A free
    cursor, a smaller rect and another window's rect are not the game's. The plugin's CursorRules.ClipIsGames
    is the same rule. Rects are (left, top, right, bottom)."""
    def is_rect(r):
        return (isinstance(r, (tuple, list)) and len(r) == 4 and all(isinstance(v, int) for v in r)
                and r[2] >= r[0] and r[3] >= r[1])

    if not is_rect(clip) or not is_rect(client) or not is_rect(full):
        return False
    clip, client, full = tuple(clip), tuple(client), tuple(full)
    if clip == full:
        return False
    if clip[0] == clip[2] and clip[1] == clip[3]:
        return client[0] <= clip[0] <= client[2] and client[1] <= clip[1] <= client[3]
    return clip == (max(client[0], full[0]), max(client[1], full[1]), min(client[2], full[2]), min(client[3], full[3]))


# ---- the whole flow ------------------------------------------------------------------------------------

# What the Tier 0 watcher really does. Nothing redirects the game's saves, so it never claims save.isolated.
EXTERNAL_CAPABILITIES = ("focus.shield", "capture.frame", "logs.capture")


class WatchError(Exception):
    pass


class Run:
    """rp watch --run-dir <run>, one step at a time: start, find, guard, hello, running, ending, collect, then
    quiet after a failure, then done."""

    def __init__(self, run_dir, clock=None, lock=None, failure=None):
        run_dir = Path(run_dir)
        if not run_dir.is_absolute():
            raise WatchError("rp watch needs the run folder as an absolute path")
        self.clock = clock if clock is not None else _clock()
        self.run_dir = run_dir
        record = jsonio.read(run_dir / "run.json")
        if not isinstance(record, dict) or not isinstance(record.get("paths"), dict):
            raise WatchError("the run folder holds no readable run.json")
        self.record = record
        self.paths = config.from_json(record["paths"])
        self.run_id = record.get("runId")
        if not isinstance(self.run_id, str) or _norm(self.paths.lab_root / "runs" / self.run_id) != _norm(run_dir):
            raise WatchError("run.json doesn't name this run folder")
        self.profile = record.get("profile")
        self.expect_kind = record.get("expect", "ours")
        self.lock = lock
        self.failure = failure
        self.phase = "start"
        self.done = False
        self.watcher = None
        self.exit_mono = None
        self.quiet_mono = None
        self._next_renew = 0.0
        self._renew_client = None
        self._renew_trouble = None        # what watch.jsonl already says about the held lease
        self.t0 = self.clock.monotonic()
        self.mmhook_was_empty = None      # at attach: an empty MMHOOK means HookGenerator builds it this boot
        self.hookgen_seen = False         # LogOutput.log of this boot shows HookGenerator starting
        self.hookgen_done = None          # when the watcher first saw its Done. line
        self.quiet_error_since = None

    # -- helpers --
    def log(self, kind, data=None):
        if self.watcher is not None:
            self.watcher.log(kind, data)
        else:
            when = datetime.fromtimestamp(self.clock.time()).astimezone().isoformat(timespec="milliseconds")
            path = self.run_dir / "watch.jsonl"
            config.assert_writable(self.paths, path)
            jsonio.append_jsonl(path, {"t": when, "kind": kind, "data": data or {}})

    def _write_run(self):
        path = self.run_dir / "run.json"
        config.assert_writable(self.paths, path)
        jsonio.write_atomic(path, self.record)

    def _bepinex(self):
        return self.paths.lab_root / "profiles" / self.profile / "BepInEx"

    def _read(self, name):
        try:
            return jsonio.read(self.run_dir / name)
        except (ValueError, OSError):
            return None

    # -- a step --
    def step(self):
        if self.done:
            return
        try:
            if self.phase not in ("ending", "collect", "quiet") and self.failure is None:
                launch_failure = self._read("failed.json")
                if isinstance(launch_failure, dict):
                    raise launcher.LaunchError(str(launch_failure.get("reason") or "the launch failed"))
            getattr(self, "_" + self.phase)()
            self.quiet_error_since = None
        except Exception as e:                      # keep watching: a broken step must not strand the game
            if isinstance(e, launcher.LaunchError) and self.phase not in ("collect", "quiet"):
                if self._holding():                 # only rp stop --yes, on his word, ends a held run
                    self.log("held_error", {"error": str(e)})
                    return
                self._fail(str(e))
                return
            self.log("error", {"phase": self.phase, "error": "%s: %s" % (type(e).__name__, e),
                               "where": traceback.format_exc(limit=3)[-600:]})
            if self._holding():
                return
            if self.phase == "collect":
                self._collect_error(e)
                self._after_collect()
            elif self.phase == "quiet":
                self._quiet_error(e)
            else:
                self._fail("the watcher hit an error in %s: %s" % (self.phase, type(e).__name__))

    def _holding(self):
        """True while the run is held for his decision and its game still runs."""
        return self.phase == "running" and os.path.lexists(self.run_dir / "held.json")

    def _collect_error(self, e):
        """The lab is let go after this, so the save check collect didn't get to is made here, or its absence said."""
        try:
            launcher.collect_failed(self.paths, self.run_id, e, failure=self.failure, terminated=self._ended_by_us())
        except Exception as e2:
            self.log("error", {"phase": "collect", "error": "%s: %s" % (type(e2).__name__, e2)})

    def _quiet_error(self, e):
        """One error in the quiet hold is retried on the next tick. An error that lasts QUIET_S releases the
        lock, but the run is kept and stop.json says the settle check didn't run."""
        now = self.clock.monotonic()
        if self.quiet_error_since is None:
            self.quiet_error_since = now
        if now - self.quiet_error_since < launcher.QUIET_S:
            return
        try:
            stop = self._read("stop.json") or {}
            stop["diffAfterSettle"] = {"error": "the settle check didn't run: %s" % launcher.kind_of(e)}
            path = self.run_dir / "stop.json"
            config.assert_writable(self.paths, path)
            jsonio.write_atomic(path, stop)
            if stop.get("keptSets"):
                from . import rounds
                rounds.finalize_kept(self.paths, self.run_id, {"sets": stop["keptSets"]}, stop)
            launcher.mark_keep(self.paths, self.run_dir)
        except Exception as e2:
            self.log("error", {"phase": "quiet", "error": "%s: %s" % (type(e2).__name__, e2)})
        self._release()

    def _fail(self, reason):
        if self.failure is None:
            self.failure = reason
            self.log("failure", {"reason": reason})
        if self.watcher is not None:
            self.watcher.end_game("the run failed")
        if self.phase in ("start", "find", "guard", "hello", "running"):
            self.phase = "ending"

    def _exited(self):
        if self.watcher.game_exited():
            if self.failure is None:
                launch_failure = self._read("failed.json")
                if isinstance(launch_failure, dict):
                    self.failure = str(launch_failure.get("reason") or "the launch failed")
                elif self.expect_kind == "ours":
                    ended = self._read("exit.json")
                    why = ended.get("reason") if isinstance(ended, dict) else None
                    if self.phase in ("guard", "hello"):
                        self.failure = "the game exited before hello: %s" % (why or "it left no exit.json")
                    else:
                        self.failure = bad_end(self.run_dir, why)
                if self.failure is not None:
                    self.log("failure", {"reason": self.failure})
            self.phase = "ending"
            self._ending()
            return True
        return False

    # -- phases --
    def _start(self):
        if os.path.lexists(self.run_dir / "stop.json"):
            self.log("already_collected", {})      # a finished run is never watched again
            self.phase, self.done = "done", True
            return
        if self.lock is None:
            try:
                self.lock = lab.Lock.adopt(self.paths, self.run_id)
            except lab.LabError:
                if self.clock.monotonic() - self.t0 < ADOPT_WAIT_S:
                    return
                self.log("lock_not_held", {})      # without the lock this watcher ends nothing: it leaves
                self.phase, self.done = "done", True
                return
        procs.keep_awake(True)
        self.watcher = Watcher(self.paths, self.run_id, expect=self.expect_kind, clock=self.clock,
                               launched_pid=self.record.get("launchedPid"))
        self.watcher.token = self.record.get("token")
        self.log("watching", {"expect": self.expect_kind})
        self.phase = "find"

    def _find(self):
        w = self.watcher
        w.tick()
        if w.unguarded:
            raise launcher.LaunchError("the game started without RunPilot's arguments; it was ended")
        if w.game is None:
            if self.clock.monotonic() - self.t0 >= launcher.FIND_DEADLINE_S:
                raise launcher.LaunchError("the game didn't start within %d s" % launcher.FIND_DEADLINE_S)
            return
        game = w.game
        if self.paths.spec.mod_manager.mmhook_file:
            mmhook = self._bepinex() / "plugins" / "MMHOOK"
            self.mmhook_was_empty = not (fsutil.plain_dir(mmhook) and any(mmhook.iterdir()))
        else:
            self.mmhook_was_empty = False
        self.record.update(pid=game.pid, pidCreated=game.expect.created)
        self._write_run()
        self.log("attached", {"pid": game.pid, "pidCreated": game.expect.created})
        if self.paths.spec.safety.registry_key is None:
            chk_path = self.run_dir / "registry-check.json"
            config.assert_writable(self.paths, chk_path)
            jsonio.write_atomic(chk_path, {"notApplicable": True})
        else:
            argv = [str(self.paths.python_exe), "-B", "-I", str(self.paths.repo_root / "bridge" / "regwatch.py"), "watch",
                    str(game.pid), str(game.expect.created), str(self.run_dir)]
            if self.paths.game != games.DEFAULT_GAME:
                argv += ["--game", self.paths.game]
            try:
                rw = procs.wmi_create(argv, str(self.run_dir))
                handle = procs.open_process(rw)
                if handle is not None:
                    with handle:
                        self.record["regwatch"] = {"pid": rw, "created": handle.created()}
                    self._write_run()
            except procs.ProcError as e:
                self.log("regwatch_failed", {"why": str(e)})
        try:
            baseline.capture(self.paths, self.run_dir, "steam-live")
        except Exception as e:
            self.log("steam_live_failed", {"why": "%s: %s" % (type(e).__name__, e)})
        if self.failure is not None:
            self._fail(self.failure)
            return
        if self.paths.spec.connector == "external-watch":
            hello = {
                "protocol": launcher.PROTOCOL,
                "protocolMinor": 1,
                "runId": self.run_id,
                "pid": game.pid,
                "port": 0,
                "ready": True,
                "armed": True,
                "why": None,
                "stage": "running",
                "connector": {"id": "external-watch", "version": "0.2.0"},
                "adapter": {"game": self.paths.game, "version": "0.1.0", "tier": 0},
                "capabilities": list(EXTERNAL_CAPABILITIES),
                "safety": {
                    "saveMode": self.paths.spec.safety.save_mode,
                    "registryBlocked": False,
                    "persistRedirected": False,
                },
                "plugins": [],
            }
            hello_path = self.run_dir / "hello.json"
            config.assert_writable(self.paths, hello_path)
            jsonio.write_atomic(hello_path, hello)
            w.booting = False
            self.log("hello", {"port": 0, "protocol": launcher.PROTOCOL, "connector": "external-watch"})
            self.phase = "running"
            return
        self.phase = "guard"

    def _guard(self):
        w = self.watcher
        w.tick()
        if self._exited():
            return
        game = w.game
        if self.paths.spec.connector == "unreal-native":
            self._guard_unreal(game)
            return
        log = self._bepinex() / "LogOutput.log"
        started = _mtime(log) >= game.start - 1.0
        text = _read_text(log) if started else ""
        hookgen = False
        if "Starting HookGenerator" in text:
            self.hookgen_seen = True
            hookgen = "Done." not in text.split("Starting HookGenerator", 1)[1]
            if not hookgen and self.hookgen_done is None:
                self.hookgen_done = self.clock.monotonic()
        # After HookGenerator's Done. the guard still has to patch and finish, so it gets the base deadline
        # again from the moment Done. was seen; falling back to 30 s from the process start would end every
        # first boot of a new profile (M2 review).
        # BepInEx names the guard's patcher before any patcher runs, says PRELOADER_DONE after the last one, and
        # starts no game code in between, so a busy PC gets longer during that stretch.
        preloader_done = PRELOADER_DONE in text
        base = launcher.PRELOADER_LIMIT_S if GUARD_LOADED in text and not preloader_done else launcher.GUARD_DEADLINE_S
        if hookgen:
            limit = launcher.HOOKGEN_LIMIT_S
        elif self.hookgen_done is not None:
            limit = max(base, self.hookgen_done - game.start_mono + base)
        else:
            limit = base
        w.kill_after_s = limit
        if self.expect_kind == "lab":
            return                                  # the game should end itself; the watcher ends it at the limit
        guard = self._read("guard.json")
        names_game = isinstance(guard, dict) and guard.get("pid") == game.pid
        if names_game and guard.get("finished") is True:
            self.log("guard_ok", {"seconds": round(self.clock.monotonic() - game.start_mono, 1)})
            self.phase = "hello"
            return
        # past the preloader the game's own code runs: no finished guard by then is a failure whatever the time.
        # guard.json was read after the log, and the guard finishes it before BepInEx writes that line.
        if preloader_done or self.clock.monotonic() - game.start_mono >= limit:
            what = "the guard didn't finish" if names_game else "the guard didn't run"
            raise launcher.LaunchError("%s; %s" % (what, "BepInEx started from the lab profile" if started
                                                   else "BepInEx didn't start"))

    def _guard_unreal(self, game):
        """The Unreal plugin claims the run when its module starts, before any game code, and there is no loader log to
        read: a finished guard.json naming the game within GUARD_DEADLINE_S of its start, or the launch fails."""
        w = self.watcher
        w.kill_after_s = launcher.GUARD_DEADLINE_S
        if self.expect_kind == "lab":
            return                                  # the game should end itself; the watcher ends it at the limit
        guard = self._read("guard.json")
        names_game = isinstance(guard, dict) and guard.get("pid") == game.pid
        if names_game and guard.get("finished") is True:
            self.log("guard_ok", {"seconds": round(self.clock.monotonic() - game.start_mono, 1)})
            self.phase = "hello"
            return
        if self.clock.monotonic() - game.start_mono >= launcher.GUARD_DEADLINE_S:
            raise launcher.LaunchError("%s; the build may not carry the RunPilot plugin"
                                       % ("the guard didn't finish" if names_game else "the guard didn't run"))

    def _hello(self):
        w = self.watcher
        w.tick()
        if self._exited():
            return
        hello = self._read("hello.json")
        if isinstance(hello, dict) and hello.get("pid") == w.game.pid:
            port = hello.get("port")
            if hello.get("protocol") == launcher.PROTOCOL and isinstance(port, int) and 0 < port < 65536:
                w.port = port
            w.booting = False
            self.record["port"] = port
            self._write_run()
            self.log("hello", {"port": port, "protocol": hello.get("protocol")})
            self.phase = "running"
            return
        if not self.hookgen_seen:
            log = self._bepinex() / "LogOutput.log"
            self.hookgen_seen = _mtime(log) >= w.game.start - 1.0 and "Starting HookGenerator" in _read_text(log)
        slow = self.mmhook_was_empty is not False or self.hookgen_seen
        limit = launcher.HELLO_NO_MMHOOK_S if slow else launcher.HELLO_DEADLINE_S
        if self.clock.monotonic() - w.game.start_mono >= limit:
            raise launcher.LaunchError("the game didn't say hello within %d s" % limit)

    def _running(self):
        try:
            self.watcher.tick()
        except Exception:                           # his own game next to a held one is a fault on every tick
            self._keep_hold()
            raise
        if not self._exited():
            self._keep_hold()

    def _keep_hold(self):
        held = self._read("held.json")
        now = self.clock.monotonic()
        if isinstance(held, dict) and now >= self._next_renew:
            self._next_renew = now + RENEW_EVERY_S
            trouble = self._keep_lease(held)
            if trouble != self._renew_trouble and trouble is not None:      # once, however long it goes on
                self.log(*trouble)
            self._renew_trouble = trouble

    def _keep_lease(self, held):
        """Keeps a live lease on the held run, and gives the line for watch.jsonl when that didn't work. Without one the
        orphan exit ends the game, and Steam uploads the changed file without his answer. A lease that lapsed (the
        game's listener was restarting) can't be renewed, and a hold can be made without any (rp stop --yes on a run
        nobody held): then a new one is taken, and held.json names it, because rp stop --yes quits with that."""
        w = self.watcher
        try:
            listener = procs.listener_pid(w.port) if w.port is not None else None
        except procs.ProcError as e:
            return "renew_skipped", {"why": str(e)}
        if listener is None or listener != w.game.pid:
            return "renew_skipped", {"why": "the API listener isn't the game's"}
        owner, old = held.get("owner") or launcher.OWNER, held.get("leaseId")
        try:
            if self._renew_client is None:
                self._renew_client = client.Client(w.port, self.record.get("token"), timeout_s=2)
            if old is not None and self._renewed(owner, old):
                return None
            new = self._renew_client.lease("acquire", owner)["lease"]["id"]
        except client.RunPilotError as e:
            return "renew_failed", {"kind": e.kind}
        path = self.run_dir / "held.json"
        config.assert_writable(self.paths, path)
        jsonio.write_atomic(path, dict(held, leaseId=new, owner=owner))
        self.log("lease_taken", {"leaseId": new, "was": old})
        return None

    def _renewed(self, owner, lease_id):
        """True when the lease lives on, False when the game says it is gone."""
        try:
            self._renew_client.lease("renew", owner, lease_id)
            return True
        except client.RunPilotError as e:
            if e.kind != "conflict":
                raise
            return False

    def _ending(self):
        w = self.watcher
        now = self.clock.monotonic()
        if self.exit_mono is None:
            self.exit_mono = now
            if w is not None and w.game is not None and not w.game.ended:
                w.end_game("the run failed")
        if w is not None:
            if w.game_exited():
                w.cursor_after_exit()         # before the wait for its helpers: a stuck mouse can't wait 10 s
            if w.children_running() and now - self.exit_mono < launcher.CHILD_GRACE_S:
                return
            w.end_children()
        self.phase = "collect"
        self._collect()

    def _collect(self):
        launcher.collect(self.paths, self.run_id, terminated=self._ended_by_us(), failure=self.failure,
                         file_start=False)
        self._after_collect()
        boots.record(self.paths, self.run_id)      # last: whoever waited for stop.json wants the lab now

    def _ended_by_us(self):
        w = self.watcher
        return bool(w is not None and w.game is not None and w.game.by_us)

    def _after_collect(self):
        held = self.run_dir / "held.json"
        if os.path.lexists(held):
            config.assert_writable(self.paths, held)
            fsutil.unlink(held)
        if self.failure is None or not self.paths.spec.has_steam:
            self._release()
            return
        self.phase = "quiet"
        self.quiet_mono = self.clock.monotonic()
        if self.watcher is not None:
            self.watcher.quiet = True
        procs.keep_awake(False)              # the game is gone; waiting for Steam needn't keep the PC awake
        self.log("settling", {"reason": self.failure})

    def _quiet(self):
        w = self.watcher
        if w is None:
            w = self.watcher = Watcher(self.paths, self.run_id, expect=self.expect_kind, clock=self.clock)
            w.quiet = True
        w.tick()
        last = max(self.quiet_mono, w.last_start or 0.0)
        now = self.clock.monotonic()
        # Steam that never settles (an update that hangs, a manifest that never reads 4, a game that keeps
        # starting) doesn't hold the lab for ever: after QUIET_MAX_S the check runs anyway and says so.
        timed_out = now - self.quiet_mono >= launcher.QUIET_MAX_S
        if not timed_out and (not self._steam_settled() or now - last < launcher.QUIET_S):
            return
        diff = baseline.verify(self.paths, self.run_dir)
        stop = self._read("stop.json") or {}
        if not self.record.get("pid"):
            # A late game can start and end without regwatch ever attaching.
            # Keep the failed launch and its missing in-process evidence intact.
            stop["registryAfterSettle"] = "unverified"
            if not timed_out:
                status = baseline.registry_after_settle(self.paths, self.run_dir)
                w.tick()
                if (w.last_start or 0) > last or not self._steam_settled():
                    return
                stop["registryAfterSettle"] = status
            diff["registry"] = None
        stop["diffAfterSettle"] = diff
        if timed_out:
            stop["settleTimedOut"] = True
            self.log("settle_timed_out", {"afterS": int(now - self.quiet_mono)})
        path = self.run_dir / "stop.json"
        config.assert_writable(self.paths, path)
        jsonio.write_atomic(path, stop)
        if stop.get("keptSets"):
            from . import rounds
            rounds.finalize_kept(self.paths, self.run_id, {"sets": stop["keptSets"]}, stop)
        if timed_out or not launcher.unchanged(diff):
            launcher.mark_keep(self.paths, self.run_dir)
        self._release()

    def _steam_settled(self):
        """A file Steam still has open is Steam at work, not an error: the check waits for it, up to QUIET_MAX_S."""
        try:
            return launcher.state_flags(self.paths) == "4"
        except launcher.SteamFileLocked:
            return False

    def _release(self):
        if self.lock is not None:
            try:
                self.lock.release()
            except lab.LabError as e:
                self.log("release_failed", {"why": str(e)})
        procs.keep_awake(False)
        self.log("released", {"failure": self.failure})
        self.phase = "done"
        self.done = True


def _mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def _read_text(path):
    try:
        with open(path, "rb") as f:
            return f.read(LOG_READ_MAX).decode("utf-8", "replace")
    except OSError:
        return ""


def run(run_dir):
    """rp watch: runs the flow until the run is collected and the lock released. Returns 0."""
    flow = Run(run_dir)
    while not flow.done:
        flow.step()
        flow.clock.sleep(TICK_S)
    return 0
