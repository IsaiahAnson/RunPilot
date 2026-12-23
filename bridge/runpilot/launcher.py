r"""Launching, attaching to, stopping and collecting a lab run (design section 8, plan Task 15).

preflight checks the PC; start takes the lock, the backups and the registry snapshot, writes session.json and
run.json, has Steam start the game with the one allowed command line, and starts the watcher (rp watch) with
the lock; launch then waits for hello and attaches. Every process this module ends is ended through a handle
it opened, against the procs.Expect recorded for it. Nothing here sends the token before the API listener's
owner is checked against the game's pid.
"""

import base64
import contextlib
import fnmatch
import hashlib
import json
import os
import re
import secrets
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import baseline, boots, client, config, extcap, fsutil, games, jsonio, lab, lint, procs, profiles

clock = time

PROTOCOL = 1
OWNER = "rp"
PORT = 17630
LEASE_TTL_MS = 5000
WINDOW = {"width": 1280, "height": 720}
PLUGIN_GUID = "com.Mentalize.RunPilot"
PLUGIN_VERSION = "0.2.0"

GUARD_DEADLINE_S = 30          # BepInEx's log and a finished guard.json, from the process start: max(10 s, 3 x 9.7 s), LIVE A
PRELOADER_LIMIT_S = 120        # the same wait while BepInEx is still patching with the guard loaded: no game code runs yet
HOOKGEN_LIMIT_S = 600          # while HookGenerator runs, the guard wait extends up to this
HELLO_DEADLINE_S = 240
HELLO_NO_MMHOOK_S = 600        # the first boot of a profile builds MMHOOK
FIND_DEADLINE_S = 60           # Steam has this long to start the game
CHILD_GRACE_S = 10             # the game's children get this long after the game exits
QUIET_MAX_S = 1800             # the settle hold gives up waiting for Steam after this long and checks anyway
MEMBER_CHECKS_KEPT = 8         # member checks on record, one for each branch's rows
QUIET_S = 300                  # after a failure the lock waits for this long without a RoR2 start
STOP_WAIT_S = 60               # stop and a failed launch wait this long for the watcher's stop.json
QUIT_GRACE_S = 10              # a quitting game gets this long before it is ended through its handle
CLOSE_WAIT_S = 300             # a game that wrote its exit record gets this long to go: 177 s on a full PC (issue 73)
CLOSE_GRACE_S = 60             # one that is still there after this may have hung, so it is ended too
CLOSE_SAY_S = 15               # how often a stop says it is still waiting for that
UNLOCK_WAIT_S = 10             # stop waits this long for the watcher to let go of the lab after stop.json: about 50 ms
UNLOCK_EVERY_S = 0.05
HEALTH_TIMEOUT_S = 2
LEASE_WAIT_S = 6
TICK_S = 0.25
LAUNCH_WAIT_S = HOOKGEN_LIMIT_S + HELLO_NO_MMHOOK_S + FIND_DEADLINE_S
GAME_EXIT_WAIT_MS = 5000
REGWATCH_WAIT_MS = 60_000     # regwatch checks the registry once the game is gone, and starts late on a full PC
CRASH_EXE = "unitycrashhandler64.exe"
GUI_EXE = "bepinex_gui.exe"
DOORSTOP_FILES = ("winhttp.dll", ".doorstop_version")
# Files and folders RunPilot owns directly inside a run folder; collected mod files never overwrite them.
RUN_ARTIFACTS = frozenset(name.casefold() for name in (
    "LogOutput.log", "Player.log", "run.json", "session.json", "guard.json", "hello.json",
    "exit.json", "stop.json", "boot.json", "failed.json", "held.json", "stopping.json",
    "terminated.json", "registry.json", "registry-check.json", "registry-restore.json",
    "watch.jsonl", "events.jsonl", "logs.jsonl", "calls.jsonl", "keep",
    "baseline", "cloud", "persist", "frames", "crashes",
))
_STEAM_LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\].*Remove 632360 from running list", re.M)


class LaunchError(Exception):
    """stop is the stop record of the game that the failed launch ended, if it came that far."""

    def __init__(self, text="", stop=None):
        super().__init__(text)
        self.stop = stop


class InUse(LaunchError):
    """Somebody else drives the run's game, so this command neither gets it nor ends it."""


class HeldRun(LaunchError):
    """Refused because a run waits for Mentalize's decision. A command that ends on it has exit code 3, like the one
    that held the run."""


class _EndedStale(str):
    """The problem a stale game was: it is ended, and stop is its stop record."""
    stop = None


def _clock():
    return globals()["clock"]


# ---- small helpers ---------------------------------------------------------------------------------------

def _b64(n):
    return base64.urlsafe_b64encode(secrets.token_bytes(n)).rstrip(b"=").decode("ascii")


def _iso(ts, spec="seconds"):
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec=spec)


def _parse_iso(text):
    try:
        return datetime.fromisoformat(text).timestamp()
    except (TypeError, ValueError):
        return None


def _sha(path):
    if not fsutil.plain_file(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read(path):
    try:
        return jsonio.read(path)
    except (ValueError, OSError):
        return None


def _write(paths, path, obj):
    config.assert_writable(paths, path)
    jsonio.write_atomic(path, obj)


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _same_path(a, b):
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def _run_dir(paths, run_id):
    if not isinstance(run_id, str) or not lab.RUN_ID_RE.fullmatch(run_id):
        raise LaunchError("not a run id: %r" % (run_id,))
    return paths.lab_root / "runs" / run_id


KEPT_STATES = ("title", "failed", "starting")


def held_text(run_id):
    return "run %s is held for your decision; rp stop %s --yes ends it" % (run_id, run_id)


def held_run(paths):
    """The newest run of this game that is held, or None. Until he decides it refuses every launch, any command's."""
    return next((run_dir.name for run_dir in reversed(_run_dirs(paths)) if is_held(run_dir)), None)


def held_info(paths, run_id):
    """The record of a run held for Mentalize's decision ({owner, since, ...}, never the lease id), or None."""
    held = _read(_run_dir(paths, run_id) / "held.json")
    if not isinstance(held, dict):
        return None
    return {k: v for k, v in held.items() if k != "leaseId"}


def kept_info(paths, run_id):
    """The record of a run kept warm at the title, left open after a failed step, or starting in the background,
    or None. Never returns a token or lease id."""
    if paths is None:
        return None
    try:
        run_dir = _run_dir(paths, run_id)
    except LaunchError:
        return None
    kept = _read(run_dir / "kept.json")
    if not isinstance(kept, dict) or kept.get("state") not in KEPT_STATES:
        return None
    return {k: v for k, v in kept.items() if k not in ("token", "leaseId")}


def is_kept(run_dir):
    return os.path.lexists(Path(run_dir) / "kept.json")


def write_kept(paths, run_id, record):
    """Writes kept.json for run_id. Never writes a token or lease id."""
    if not isinstance(record, dict) or record.get("state") not in KEPT_STATES:
        raise ValueError("kept.json state must be one of %s" % ", ".join(KEPT_STATES))
    clean = {k: v for k, v in record.items() if k not in ("token", "leaseId")}
    _write(paths, _run_dir(paths, run_id) / "kept.json", clean)


def clear_kept(paths, run_id):
    if paths is None:
        return
    try:
        path = _run_dir(paths, run_id) / "kept.json"
    except LaunchError:
        return
    if os.path.lexists(path):
        config.assert_writable(paths, path)
        fsutil.unlink(path)


def find_kept(paths):
    """(run_id, kept_record) for the live kept/starting run (without stop.json), else (None, None)."""
    if paths is None:
        return None, None
    first = live_run(paths)
    seen = set()
    candidates = ([first] if first else []) + [d.name for d in reversed(_run_dirs(paths))]
    for run_id in candidates:
        if not run_id or run_id in seen:
            continue
        seen.add(run_id)
        try:
            run_dir = _run_dir(paths, run_id)
        except LaunchError:
            continue
        if os.path.lexists(run_dir / "stop.json"):
            continue
        kept = kept_info(paths, run_id)
        if kept is not None:
            return run_id, kept
    return None, None


def _run_record(run_dir):
    run = _read(run_dir / "run.json")
    return run if isinstance(run, dict) else {}


def _run_dirs(paths):
    runs = paths.lab_root / "runs"
    if not fsutil.plain_dir(runs):
        return []
    return sorted(p for p in runs.iterdir() if lab.RUN_ID_RE.fullmatch(p.name) and fsutil.plain_dir(p))


def profile_dir(paths, profile):
    return paths.lab_root / "profiles" / profile


# ---- Steam's VDF files -----------------------------------------------------------------------------------

_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|(\S+)', re.S)


def parse_vdf(text):
    """A Valve KeyValues text as nested dicts, keys lowercased; read by brace depth, unquoted words allowed."""
    root, stack, key = {}, [], None
    cur = root
    for m in _VDF_TOKEN.finditer(text):
        s, brace, bare = m.groups()
        if brace == "{":
            child = {}
            if key is not None:
                cur[key.lower()] = child
            stack.append(cur)
            cur, key = child, None
        elif brace == "}":
            if not stack:
                break
            cur, key = stack.pop(), None
        else:
            word = s if s is not None else bare
            if key is None:
                key = word
            else:
                cur[key.lower()] = word
                key = None
    return root


STEAM_FILE_WAIT_S = 5          # how long a Steam file that Steam has open for writing is read again
STEAM_FILE_EVERY_S = 0.25


class SteamFileLocked(LaunchError):
    """Steam kept one of its files open for writing for the whole wait."""


def _vdf_file(path):
    """The parsed file, {} when it isn't there. Steam rewrites its files while it runs (localconfig.vdf right
    after a game closes), and a read at that moment is refused: it is tried again for STEAM_FILE_WAIT_S."""
    if not fsutil.plain_file(path):
        return {}
    c = _clock()
    deadline = c.monotonic() + STEAM_FILE_WAIT_S
    while True:
        try:
            data = Path(path).read_bytes()
            break
        except PermissionError:
            if c.monotonic() >= deadline:
                raise SteamFileLocked("Steam has %s locked" % Path(path).name) from None
            c.sleep(STEAM_FILE_EVERY_S)
    return parse_vdf(data.decode("utf-8", "replace"))


def app_state(paths):
    """{stateflags, buildid, targetbuildid} from RoR2's appmanifest, as strings ("" when missing)."""
    state = _vdf_file(paths.appmanifest).get("appstate", {})
    if not isinstance(state, dict):
        state = {}
    return {k: str(state.get(k, "")) for k in ("stateflags", "buildid", "targetbuildid")}


def state_flags(paths):
    return app_state(paths)["stateflags"]


def launch_options(paths):
    """The game's Steam launch options from localconfig.vdf, or ""."""
    app_id = paths.steam_app_id or config.APP_ID
    node = _vdf_file(paths.localconfig)
    for key in ("userlocalconfigstore", "software", "valve", "steam", "apps", app_id):
        node = node.get(key) if isinstance(node, dict) else None
        if node is None:
            return ""
    value = node.get("launchoptions", "") if isinstance(node, dict) else ""
    return value if isinstance(value, str) else ""


# ---- preflight -------------------------------------------------------------------------------------------

# Presentation mode is the one state that stops a launch. A full-screen game or app in front no longer does:
# Mentalize plays or works in full screen while a live run goes on in the background (his call, 2026-12-10).
BUSY_PROBLEM = "Windows is in presentation mode"
PRESENTATION_STATE = 4


def _busy():
    """True in presentation mode (4). A state that can't be read counts as not busy."""
    try:
        return procs.notification_state() == PRESENTATION_STATE
    except procs.ProcError:
        return False


def preflight(paths, profile, end_stale=True, l1=False, allow_experimental=False):
    """Everything that stops a launch now, one sentence each; empty when ready. With end_stale, a leftover
    game of an earlier run is ended through its handle when the stale-game rule allows it. The files the boot
    opens first are read on the side meanwhile (profiles.read_ahead), which decides nothing here."""
    with profiles.read_ahead(paths, profile):
        return _problems(paths, profile, end_stale, l1, allow_experimental)


# The save modes a connector really carries out. Any other pair would start the game on its real saves (rule 1).
# unreal-native: the game starts with -UserDir=<run>\persist, and its plugin ends any start whose user folder is
# anywhere else before game code runs.
SAVE_MODES_DONE = frozenset({("unity-bepinex5", "cloud-redirect"), ("unity-bepinex5", "persist-redirect"),
                             ("unreal-native", "ue-userdir")})
# Unreal reads a -Name=value argument up to the first space, and a quote changes how it reads it.
_UE_CUTS = re.compile(r'[\s"]')


def _problems(paths, profile, end_stale, l1, allow_experimental=False):
    problems = []
    spec = paths.spec
    if not spec.is_verified and not allow_experimental:
        problems.append("game %s is experimental (not yet verified by rp selftest); pass --allow-experimental to launch"
                        % spec.id)
    if (spec.connector, spec.safety.save_mode) not in SAVE_MODES_DONE:
        problems.append("%s can't keep its saves apart yet: save mode %s through %s isn't built, so RunPilot won't "
                        "launch it" % (spec.name, spec.safety.save_mode, spec.connector))
    if spec.connector == "unreal-native" and _UE_CUTS.search(str(paths.lab_root)):
        problems.append("the lab folder's path has a space or a quote, where Unreal cuts its command line, so the game "
                        "would miss its session and save folder; set RUNPILOT_LAB to a folder without one")
    if spec.has_steam and not procs.steam_running():
        problems.append("Steam isn't running")
    if not spec.has_steam and not fsutil.plain_file(paths.game_exe):
        problems.append("%s executable is missing: %s" % (spec.name, paths.game_exe.name))
    state = {"stateflags": "4", "buildid": "local", "targetbuildid": ""}
    if spec.has_steam:
        try:
            state = app_state(paths)
        except SteamFileLocked as e:              # nothing below can be judged without the game's build
            return problems + ["%s, so the game's update state can't be read; try again in a moment" % e]
        target = state["targetbuildid"]
        if state["stateflags"] != "4" or (target not in ("", "0") and target != state["buildid"]):
            problems.append("a game update is pending")
        try:
            if launch_options(paths).strip():
                label = "RoR2" if paths.game == games.DEFAULT_GAME else spec.name
                problems.append("%s has Steam launch options set" % label)
        except SteamFileLocked as e:
            problems.append("%s, so the launch options can't be read; try again in a moment" % e)
    if not members_checked(paths, state["buildid"]):
        problems.append("the member check hasn't run for build %s; run rp doctor --members" % state["buildid"])
    if _busy():
        problems.append(BUSY_PROBLEM)
    prof = profile_dir(paths, profile) if profile else None
    if spec.has_doorstop and prof is not None and any(_sha(paths.game_dir / n) is None or _sha(paths.game_dir / n) != _sha(prof / n)
                                                      for n in DOORSTOP_FILES):
        problems.append("the game folder's Doorstop files differ from the profile's")
    for run_dir in _run_dirs(paths):
        if is_held(run_dir):
            problems.append(held_text(run_dir.name))
        kept = _read(run_dir / "kept.json")
        if isinstance(kept, dict) and kept.get("state") == "failed" and not os.path.lexists(run_dir / "stop.json"):
            problems.append("run %s was left open after a failed step; rp stop %s ends it" % (run_dir.name, run_dir.name))
    info = lab.lock_info(paths)
    if info is not None and info.get("alive"):
        problems.append("the lab lock is being written" if info.get("unreadable")
                        else "the lab is locked by run %s" % info.get("runId"))
    problems += _running(paths, info, end_stale)
    if prof is None:
        return problems
    try:
        _ok, found = profiles.verify(paths, profile)
        problems += list(found)
    except Exception as e:                        # a profile that can't be read is a problem, not a crash
        problems.append(str(e) or type(e).__name__)
    if l1:
        marker = _read(prof / "runpilot.profile.json")
        if not isinstance(marker, dict) or marker.get("contaminated"):
            problems.append("profile %s is contaminated for L1" % profile)
    return problems


def _member_checks(paths):
    """The checks on record, newest first: the file's own buildId and gameMembersSha, then its earlier ones. Each
    branch has its own member rows and they share one lab, so one branch's check must not undo another's."""
    ok = _read(paths.lab_root / "members-ok.json")
    if not isinstance(ok, dict):
        return []
    earlier = ok.get("earlier")
    found = [ok] + (earlier if isinstance(earlier, list) else [])
    return [(c.get("buildId"), c.get("gameMembersSha")) for c in found if isinstance(c, dict)]


def _members_sha(paths):
    mm = paths.spec.mod_manager
    rel = mm.members_file or mm.guard_manifest
    if not rel:
        return None
    return _sha(paths.repo_root.joinpath(*rel.replace("\\", "/").split("/")))


def members_checked(paths, build):
    mm = paths.spec.mod_manager
    if not (mm.members_file or mm.guard_manifest):
        return True
    sha = _members_sha(paths)
    return bool(build) and sha is not None and (build, sha) in _member_checks(paths)


def record_members_checked(paths, build, *, checked_sha=None):
    """Puts this checkout's member rows on record as checked against the game build."""
    this = (build, checked_sha if checked_sha is not None else _members_sha(paths))
    checks = [this] + [c for c in _member_checks(paths) if c != this and all(isinstance(x, str) for x in c)]
    rows = [{"buildId": b, "gameMembersSha": s} for b, s in checks[:MEMBER_CHECKS_KEPT]]
    _write(paths, paths.lab_root / "members-ok.json", dict(rows[0], earlier=rows[1:]))


def _running(paths, lock, end_stale):
    problems, other = [], False
    game_exe = paths.game_exe.name.lower()
    gui_exes = paths.spec.launch.gui_exes
    crash_exes = paths.spec.launch.crash_exes
    for e in procs.snapshot():
        name = e.exe.lower()
        if name == game_exe:
            verdict = _stale_game(paths, e.pid, lock, end_stale)
            if verdict == "other":
                other = True
            elif isinstance(verdict, tuple):
                _ended, run_id, stop = verdict
                problems.append(_EndedStale("run %s's game was stale and was ended; %s Launch again once you've read it"
                                            % (run_id, failure_text("its run is collected", stop, run_id).rstrip(".") + ".")))
                problems[-1].stop = stop
            elif verdict is not None:
                problems.append("run %s is live" % verdict)
        elif name in gui_exes:
            other = True
        elif name in crash_exes:
            handle = procs.open_process(e.pid)
            if handle is None:
                continue
            with handle:
                try:
                    other = other or _same_path(Path(handle.image_path()).parent, paths.game_dir)
                except procs.ProcError:
                    other = True
    if other:
        problems.insert(0, "%s is already running" % paths.spec.name)
    return problems


def _run_for_pid(paths, pid):
    for run_dir in reversed(_run_dirs(paths)):
        run = _read(run_dir / "run.json")
        if isinstance(run, dict) and run.get("pid") == pid and run.get("runId") == run_dir.name:
            return run_dir, run
    return None, None


class _Pid:
    def __init__(self, pid):
        self.pid = pid


def _stale_game(paths, pid, lock, end_stale):
    """None when the game is gone, a run id when it is a live run's, "other" otherwise. A stale game is ended
    through its handle, its children with it, and its run is collected (stop.json, the save check) before any
    new baseline is taken: ("ended", run id, stop)."""
    run_dir, run = _run_for_pid(paths, pid)
    if run is None:
        return "other"
    run_id = run_dir.name
    handle = procs.open_process(pid)
    if handle is None:
        return None
    with handle:
        try:
            if not _same_path(handle.image_path(), paths.game_exe) or handle.created() != run.get("pidCreated"):
                return "other"
            expect = handle.expect(run_id=run_id)
        except procs.ProcError:
            return "other"
        if isinstance(lock, dict) and lock.get("runId") == run_id and lock.get("alive"):
            return run_id
        hello = _read(run_dir / "hello.json")
        port = hello.get("port") if isinstance(hello, dict) and hello.get("pid") == pid else run.get("port")
        if is_held(run_dir) or _api_answers(port, pid, run.get("token")) or not end_stale:
            return run_id
        try:
            handle.terminate(expect)
        except procs.ProcError:
            return "other"
        _write(paths, run_dir / "terminated.json", {"by": "preflight", "why": "stale game"})
        handle.wait(GAME_EXIT_WAIT_MS)
    _end_children(paths, _Pid(pid))
    stop = collect(paths, run_id, terminated=True, failure="stale game")
    return ("ended", run_id, stop)


def _api_answers(port, pid, token):
    """True when the game's API gives any answer within 2 s. The token goes out only to the game's listener."""
    if not _whole(port) or not 0 < port < 65536 or not isinstance(token, str):
        return False
    if procs.listener_pid(port) != pid:
        return False
    try:
        client.Client(port, token, timeout_s=HEALTH_TIMEOUT_S).health()
        return True
    except client.RunPilotError as e:
        return e.status is not None


# ---- the command line ------------------------------------------------------------------------------------

def _session_game_fields(paths):
    """The session fields of a game other than Risk of Rain 2: its id, its connector and the adapter file the Unity
    host loads (None for no adapter; the host loads no other)."""
    if paths.game == games.DEFAULT_GAME:
        return {}
    adapter = paths.spec.mod_manager.adapter_dll
    return {"game": paths.game, "connector": paths.spec.connector,
            "adapter": Path(adapter.replace("\\", "/")).name if adapter else None}


def game_argv(paths, profile, run_dir, runpilot=True):
    """The command line RunPilot starts the game with. Supports steam-doorstop (Unity BepInEx 5), steam-direct, and
    direct (standalone non-Steam games of any engine). runpilot=False drops only --runpilot <session> (for Unreal,
    -RunPilotSession=): an Unreal game keeps -UserDir, so its saves stay in the run folder either way."""
    run_dir = Path(run_dir)
    spec = paths.spec
    if spec.connector == "unreal-native":
        argv = [str(paths.game_exe)]
        if runpilot:
            argv.append("-RunPilotSession=%s" % (run_dir / "session.json"))
        return argv + ["-UserDir=%s" % (run_dir / "persist"), "-windowed", "-ResX=%d" % spec.launch.window_width,
                       "-ResY=%d" % spec.launch.window_height] + list(spec.launch.extra_args)
    if spec.launch.provider == "direct":
        return [str(paths.game_exe)] + list(spec.launch.extra_args)
    app_id = paths.steam_app_id or config.APP_ID
    argv = [str(paths.steam_exe), "-applaunch", app_id]
    if spec.launch.provider == "steam-direct":
        return argv + list(spec.launch.extra_args)
    if spec.has_doorstop:
        argv += ["--doorstop-enabled", "true", "--doorstop-target-assembly",
                 str(profile_dir(paths, profile) / "BepInEx" / "core" / "BepInEx.Preloader.dll")]
    if runpilot:
        argv += ["--runpilot", str(run_dir / "session.json")]
    return argv + ["-logFile", str(run_dir / "Player.log"), "-screen-fullscreen", "0", "-screen-width",
                   str(spec.launch.window_width), "-screen-height", str(spec.launch.window_height), "-silent-crashes"]


def watch_argv(paths, run_dir):
    return [str(paths.python_exe), "-B", "-I", str(paths.repo_root / "bridge" / "rp.py"), "watch", "--run-dir",
            str(run_dir)]


def _crossplay_on(snapshot, paths=None):
    prefix = paths.spec.safety.crossplay_registry_prefix if paths is not None else "egstoggle_h"
    if not prefix:
        return False
    values = (snapshot or {}).get("values") or {}
    return any(name.lower().startswith(prefix.lower()) and isinstance(v, dict) and v.get("data") == 1
               for name, v in values.items())


def _games_running(paths=None):
    names = ((paths.game_exe.name.lower(),) + paths.spec.launch.gui_exes if paths is not None
             else (procs.GAME_EXE.lower(), GUI_EXE))
    return any(e.exe.lower() in names for e in procs.snapshot())


# ---- start and launch ------------------------------------------------------------------------------------

class Started:
    """A run whose game Steam was asked to start, with the watcher's process handle (None when the watcher
    runs in-process) and, once attached, the game's handle and Expect."""

    def __init__(self, paths, run_id, run_dir, watcher):
        self.paths, self.run_id, self.run_dir, self.watcher = paths, run_id, Path(run_dir), watcher
        self.game = self.expect = None

    def close(self):
        for h in (self.game, self.watcher):
            if h is not None:
                try:
                    h.close()
                except Exception:
                    pass


class RunHandle:
    """An attached run: the game's handle and Expect, an API client and, with the lease, a running keeper."""

    def __init__(self, run_id, run_dir, pid, proc, client_, keeper, expect):
        self.run_id, self.run_dir, self.pid, self.proc = run_id, Path(run_dir), pid, proc
        self.client, self.keeper, self.expect = client_, keeper, expect
        self.boot = []                    # what launch has to say about how long the start took

    def __repr__(self):
        return "RunHandle(%s, pid=%d)" % (self.run_id, self.pid)

    def take_lease(self):
        """Takes the session lease, for a handle that was attached without it, and returns its id. A held run is
        refused: nothing changes its game until it is answered."""
        refuse_held(self.run_id, self.run_dir)
        keeper = client.LeaseKeeper(self.client, OWNER, may_take=lambda: not is_held(self.run_dir))
        try:
            keeper.start(wait_s=LEASE_WAIT_S)
        except client.RunPilotError as e:
            kind = InUse if e.kind == "conflict" else LaunchError
            raise kind("couldn't take run %s's lease: %s" % (self.run_id, e)) from None
        self.keeper = keeper
        return keeper.lease_id

    def close(self, release=True):
        if self.keeper is not None:
            self.keeper.stop(release=release)


def is_held(run_dir):
    """True while the run waits for his decision: only its watcher keeps a lease on it then."""
    return os.path.lexists(run_dir / "held.json")


def closing_text(run_id):
    return ("run %s's game has ended its run but its process is still closing; the save check comes once it is gone"
            % run_id)


def run_is_over(paths, run_id):
    """_ended_its_run by run id."""
    return bool(lab.RUN_ID_RE.fullmatch(run_id)) and _ended_its_run(_run_dir(paths, run_id))


def is_starting(paths, run_id):
    """True for a run that rp launch --no-wait began and that hasn't said hello, which stop_starting can stop. Its kept
    record goes on saying "starting" once its game is up, and then only stop may end it: that looks at Steam's file."""
    kept = kept_info(paths, run_id)
    return (kept is not None and kept.get("state") == "starting" and _watcher_alive(paths, run_id)
            and not os.path.lexists(_run_dir(paths, run_id) / "hello.json"))


def run_is_held(paths, run_id):
    """is_held by run id. A name that is no run id has no run."""
    return bool(lab.RUN_ID_RE.fullmatch(run_id)) and is_held(_run_dir(paths, run_id))


def refuse_held(run_id, run_dir):
    if is_held(run_dir):
        raise HeldRun(held_text(run_id))


def start(paths, profile, label="", reason="", scenario=None, selftest=False, orphan_minutes=10, before_start=None,
          expect="ours", runpilot=True, allow_experimental=False, say=None):
    """Steps 1-10 of a launch: returns Started once Steam has the command and the watcher holds the lock. say gets what
    the save checks of the run before it left open (last_run_warning)."""
    if expect not in ("ours", "lab"):
        raise ValueError("expect is ours or lab")
    scenario = scenario or {}
    try:
        asked = boots.choice(scenario.get("start"))
    except ValueError as e:
        raise LaunchError(str(e)) from None
    raw_collect = scenario.get("collect")
    if raw_collect is None:
        collect_patterns = []
    else:
        try:
            collect_patterns = lint.collect(raw_collect)
        except lint.Wrong as e:
            raise LaunchError("collect: %s" % e) from None
    with procs.stay_open():              # the PowerShell for the three WMI starts comes up during the pre-flight
        return _start(paths, profile, label, reason, scenario, asked, collect_patterns, selftest, orphan_minutes,
                      before_start, expect, runpilot, allow_experimental, say)


def _start(paths, profile, label, reason, scenario, asked, collect_patterns, selftest, orphan_minutes, before_start,
           expect, runpilot, allow_experimental=False, say=None):
    problems = preflight(paths, profile, l1=bool(scenario.get("l1")), allow_experimental=allow_experimental)
    if problems:
        held = held_run(paths)
        kind = HeldRun if held is not None and held_text(held) in problems else LaunchError
        raise kind("; ".join(problems), next((p.stop for p in problems if isinstance(p, _EndedStale)), None))
    run_dir = lab.new_run(paths, profile, label)
    run_id = run_dir.name
    lock = lab.Lock(paths, run_id)
    try:
        lock.acquire()
    except lab.LabError as e:
        raise LaunchError(str(e)) from None
    try:
        warning = last_run_warning(paths)          # not before the lab is ours: until then a settle check may still run
        if warning is not None and say is not None:
            say(warning)
        with ThreadPoolExecutor(1) as side:        # both only read, and neither needs the other
            copied = side.submit(baseline.capture, paths, run_dir, "pre")
            snap = baseline.registry_snapshot(paths, run_dir)
        copied.result()
        if _crossplay_on(snap, paths):
            raise LaunchError("crossplay (EOS) is on")
        try:
            hwnd = int(procs.foreground_hwnd() or 0)
        except procs.ProcError:
            hwnd = 0
        token, now = _b64(32), _clock().time()
        prof = profile_dir(paths, profile)
        template = _read(paths.lab_root / "cloud-template" / "template.json") or {}
        spec = paths.spec
        session = {
            "protocol": PROTOCOL, "runId": run_id, "created": _iso(now), "nonce": _b64(16), "token": token,
            "labRoot": str(paths.lab_root), "bepinexRoot": str(prof / "BepInEx"), "runDir": str(run_dir),
            "cloudDir": str(run_dir / "cloud"), "persistDir": str(run_dir / "persist"),
            "testProfileGuid": template.get("testGuid") if spec.safety.save_mode == "cloud-redirect" else (template.get("testGuid") or ""),
            "port": PORT, "leaseTtlMs": LEASE_TTL_MS,
            "orphanExitMinutes": orphan_minutes, "consoleAllow": list(scenario.get("consoleAllow", [])),
            "selftest": bool(selftest), "start": asked,
            "window": {"width": spec.launch.window_width, "height": spec.launch.window_height},
            "returnFocusHwnd": hwnd,
            "expectPlugins": [{"guid": PLUGIN_GUID, "version": PLUGIN_VERSION}]}
        session.update(_session_game_fields(paths))
        _write(paths, run_dir / "session.json", session)
        run_record = {
            "runId": run_id, "profile": profile, "reason": reason, "label": label, "created": _iso(now, "milliseconds"),
            "token": token, "expect": expect, "paths": config.to_json(paths),
            "doorstopIniSha256": _sha(paths.game_dir / "doorstop_config.ini"),
            "boot": boots.at_start(paths, profile, asked),
        }
        if collect_patterns:
            run_record["collect"] = collect_patterns
            run_record["collectBefore"] = _snapshot_collect(prof, collect_patterns)
        _write(paths, run_dir / "run.json", run_record)
        if before_start is not None:
            before_start(run_dir)
        if _games_running(paths):
            raise LaunchError("%s is already running" % spec.name)
        try:
            cwd = str(paths.game_dir) if spec.launch.provider == "direct" else str(paths.steam_dir)
            started_pid = procs.wmi_create(game_argv(paths, profile, run_dir, runpilot), cwd, hidden=False)
            if spec.launch.provider == "direct" and _whole(started_pid):
                run_record["launchedPid"] = started_pid
                _write(paths, run_dir / "run.json", run_record)
        except procs.ProcError as e:
            # WMI says the start failed, but Steam may have the command all the same. The run is treated as
            # started: the watcher's work is done here, which ends a game that did start, leaves a stop
            # record and holds the lab through the quiet period before the lock goes.
            _watch_in_process(paths, run_dir, lock, "the launcher didn't start the game: %s" % e)
    except BaseException as e:
        lock.release()
        if isinstance(e, (procs.ProcError, baseline.BaselineError, lab.LabError, config.UnsafePathError)):
            raise LaunchError(str(e)) from e
        raise
    try:
        pid = procs.wmi_create(watch_argv(paths, run_dir), str(run_dir))
        watcher = procs.open_process(pid)
        if watcher is None:
            raise procs.ProcError("the watcher exited at once")
        lock.handover(pid, watcher.created())
    except (procs.ProcError, lab.LabError, ValueError):
        _watch_in_process(paths, run_dir, lock, "the watcher didn't start")
    return Started(paths, run_id, run_dir, watcher)


def _watch_in_process(paths, run_dir, lock, reason):
    """The watcher's failure path, here: ends our game, collects, holds the lock through the quiet period."""
    from . import watch
    flow = watch.Run(run_dir, clock=_clock(), lock=lock, failure=reason)
    while not flow.done:
        flow.step()
        _clock().sleep(TICK_S)
    stop = _read(Path(run_dir) / "stop.json")
    raise LaunchError(failure_text(reason, stop, Path(run_dir).name), stop)


# After a failed run Steam can still write to the cloud copy, so the watcher checks the saves again once Steam
# has been quiet for QUIET_S. Until then the first check isn't the last word.
SETTLE_PENDING = ("The check after Steam settles is still to come (about %d minutes after Steam goes quiet); "
                  "rp status shows it." % (QUIET_S // 60))


def failure_text(reason, stop, run_id):
    diff = stop.get("diff") if isinstance(stop, dict) else None
    if still_there(stop):
        return "run %s isn't collected yet. %s" % (run_id, still_there(stop))
    if not isinstance(diff, dict):
        return reason
    saves = "The save check failed: %s" % diff["error"] if "error" in diff else baseline.describe(diff, run_id)
    return "\n".join(["%s. %s" % (reason, saves)] + missed_lines(stop))


def missed_lines(stop):
    """What a stop record says is missing from it: a line on what couldn't be gathered, one on a collect that failed."""
    missed = [m for m in stop.get("notCollected") or [] if isinstance(m, dict)]
    lines = []
    if missed:
        lines.append("Not collected: " + ", ".join("%s (%s)" % (m.get("what"), m.get("error")) for m in missed))
    if stop.get("collectError"):
        lines.append("Collecting the run failed: %s; its watch.jsonl says where" % stop["collectError"])
    return lines


def clean(stop):
    """True when a stop's save check found nothing changed and nothing went wrong while the run was collected."""
    return unchanged(stop.get("diff")) and not stop.get("collectError")


STILL_CLOSING = ("The save check is not known yet: the game has ended its run but its process is still closing. "
                 "The watcher checks the saves once it is gone; rp status prints the result")
STILL_RUNNING = ("The save check is not known yet: the game is still running. It didn't quit and couldn't be stopped. "
                 "The watcher checks the saves once it is gone; rp status prints the result")


def still_there(stop):
    """Why the save check of a stop isn't known yet: its game is closing, or still running. None when it is gone."""
    if not isinstance(stop, dict):
        return None
    return STILL_CLOSING if stop.get("closing") else STILL_RUNNING if stop.get("running") else None


def exit_text(result):
    """One line on how a stop's game ended, or that it is still there."""
    ended = result.get("exit")
    why = ended.get("reason") if isinstance(ended, dict) else ended
    if result.get("running"):
        return "the game is still running"
    return ("the game ended its run and is still closing: %s" if result.get("closing") else "the game ended: %s") % why


class _Ended(Exception):
    def __init__(self, stop):
        ended = (stop or {}).get("exit")
        why = ended.get("reason") if isinstance(ended, dict) else ended
        super().__init__("the run ended: %s" % why if why else "the run ended")
        self.stop = stop


def _poll(s, cond, what, deadline):
    c = _clock()
    while True:
        stop = _read(s.run_dir / "stop.json")
        if isinstance(stop, dict):
            raise _Ended(stop)
        if s.game is not None and s.game.wait(0):
            raise LaunchError("the game exited during %s" % what)
        if s.watcher is not None and s.watcher.wait(0):
            raise LaunchError("the watcher stopped during %s" % what)
        found = cond()
        if found:
            return found
        if c.monotonic() >= deadline:
            raise LaunchError("%s took longer than %d s" % (what, LAUNCH_WAIT_S))
        c.sleep(TICK_S)


def launch(paths, profile, label="", reason="", scenario=None, selftest=False, orphan_minutes=10, before_start=None,
           allow_experimental=False, say=None):
    """Starts a run and waits until the game says ready; returns the attached RunHandle (lease held). say is start's."""
    s = start(paths, profile, label, reason, scenario, selftest, orphan_minutes, before_start,
              allow_experimental=allow_experimental, say=say)
    handle = None
    try:
        handle = _await_ready(paths, s)
        handle.boot = boots.at_ready(paths, s.run_dir, _clock())
        return handle
    except (LaunchError, _Ended, client.RunPilotError, procs.ProcError) as e:
        if handle is not None:
            handle.close()
        _fail_started(paths, s, e)
    finally:
        if handle is None:
            s.close()
        elif s.watcher is not None:
            s.watcher.close()


def await_ready(paths, run_id):
    """Waits for a run already started by start() to reach the title and attaches (lease held)."""
    run_dir = _run_dir(paths, run_id)
    stop_rec = _read(run_dir / "stop.json")
    if isinstance(stop_rec, dict):
        raise LaunchError(failure_text(stop_rec.get("failure") or "run %s already ended" % run_id, stop_rec, run_id),
                          stop_rec)
    info = lab.lock_info(paths)
    watcher = None
    if isinstance(info, dict) and info.get("runId") == run_id and info.get("alive") and _whole(info.get("pid")):
        watcher = procs.open_process(info["pid"])
    if watcher is None and not _watcher_alive(paths, run_id) and not isinstance(_read(run_dir / "hello.json"), dict):
        run = _read(run_dir / "run.json")
        if not (isinstance(run, dict) and _whole(run.get("pid"))):
            raise LaunchError("run %s's watcher stopped before the game started" % run_id)
    s = Started(paths, run_id, run_dir, watcher)
    handle = None
    try:
        handle = _await_ready(paths, s)
        handle.boot = boots.at_ready(paths, s.run_dir, _clock())
        return handle
    except (LaunchError, _Ended, client.RunPilotError, procs.ProcError) as e:
        if handle is not None:
            handle.close()
        _fail_started(paths, s, e)
    finally:
        if handle is None:
            s.close()
        elif s.watcher is not None:
            s.watcher.close()


def stop_starting(paths, run_id):
    """Stops a run that is still booting (is_starting) by signalling its watcher, and returns its stop record."""
    run_dir = _run_dir(paths, run_id)
    stop_path = run_dir / "stop.json"
    existing = _read(stop_path)
    if isinstance(existing, dict):
        return existing
    refuse_held(run_id, run_dir)
    _write(paths, run_dir / "failed.json", {"reason": "stopped before hello"})
    c = _clock()
    deadline = c.monotonic() + STOP_WAIT_S + CHILD_GRACE_S
    while not os.path.lexists(stop_path):
        if not _watcher_alive(paths, run_id) or c.monotonic() >= deadline:
            break
        c.sleep(TICK_S)
    result = _read(stop_path)
    if not isinstance(result, dict):
        result = collect(paths, run_id, failure="stopped before hello")
    return result


def _await_ready(paths, s):
    deadline = _clock().monotonic() + LAUNCH_WAIT_S

    def attached():
        run = _read(s.run_dir / "run.json")
        return run if isinstance(run, dict) and _whole(run.get("pid")) and _whole(run.get("pidCreated")) else None

    run = _poll(s, attached, "the game start", deadline)
    s.game, s.expect = _open_game(paths, s.run_id, run)

    def hello():
        if paths.spec.connector == "external-watch":
            h = _read(s.run_dir / "hello.json")
            return h if isinstance(h, dict) and h.get("pid") == run["pid"] else None
        guard = _read(s.run_dir / "guard.json")
        if not isinstance(guard, dict) or guard.get("pid") != run["pid"] or guard.get("finished") is not True:
            return None                     # no hello counts before a finished guard; the watcher owns that deadline
        h = _read(s.run_dir / "hello.json")
        return h if isinstance(h, dict) and h.get("pid") == run["pid"] else None

    h = _poll(s, hello, "the guard and hello wait", deadline)
    if h.get("protocol") != PROTOCOL:
        raise LaunchError("the game speaks protocol %r; this bridge speaks protocol %d" % (h.get("protocol"), PROTOCOL))
    if h.get("why") == "steam init failed":
        raise LaunchError("steam init failed")
    if h.get("armed") is not True:
        raise LaunchError("the game isn't armed: %s" % (h.get("why") or "no reason given"))
    asked = (run.get("boot") or {}).get("start")
    if paths.spec.connector != "external-watch" and not boots.taken(asked, h):
        raise LaunchError("the game took no notice of the start it was asked for (%s): the profile has an older build of "
                          "RunPilot, and rp profile refresh %s gives it this one" % (boots.words(asked), run.get("profile")))
    handle = attach(paths, s.run_id)
    if paths.spec.connector == "external-watch":
        return handle
    try:
        def ready():
            info = handle.client.hello()
            if info.get("why") == "steam init failed":
                raise LaunchError("steam init failed")
            return info.get("ready") is True

        _poll(s, ready, "the wait for the title screen", deadline)
    except BaseException:
        handle.close()
        raise
    return handle


def _take_over(paths, s, reason):
    """Does a dead watcher's work in this process. The watcher is gone and left no stop record, so nothing
    watches the game (it may not even have been found yet). Its lock is stale: this takes it back, then finds
    and ends the game, collects and holds the lab through the quiet period. False when someone else holds the
    lab, which leaves a plain collect."""
    lock = lab.Lock(paths, s.run_id)
    try:
        lock.acquire()
    except lab.LabError:
        return False
    _watch_in_process(paths, s.run_dir, lock, reason)
    return True


def _fail_started(paths, s, error):
    """A launch failed after Steam started the game: ends it through its handle, lets the watcher collect,
    and raises LaunchError with the save check in it. One that is held or in use by now is left as it is."""
    reason = str(error)
    stop_path = s.run_dir / "stop.json"
    stop = error.stop if isinstance(error, _Ended) else _read(stop_path)
    if not isinstance(stop, dict):
        if isinstance(error, HeldRun):
            raise error
        if isinstance(error, InUse):
            raise InUse("%s; its game goes on, and rp stop %s ends it once nobody else drives it" % (reason, s.run_id))
        if is_held(s.run_dir):
            raise HeldRun("%s; %s" % (reason, held_text(s.run_id)))
    if not isinstance(stop, dict) and s.watcher is not None and s.watcher.wait(0):
        _take_over(paths, s, reason)
    if not isinstance(stop, dict):
        _write(paths, s.run_dir / "failed.json", {"reason": reason})
        if s.game is not None:
            try:
                if s.game.terminate(s.expect):
                    _write(paths, s.run_dir / "terminated.json", {"by": "launch", "why": reason})
            except procs.ProcError:
                pass
            s.game.wait(GAME_EXIT_WAIT_MS)
        c = _clock()
        deadline = c.monotonic() + STOP_WAIT_S + CHILD_GRACE_S
        while not os.path.lexists(stop_path):
            if (s.watcher is not None and s.watcher.wait(0)) or c.monotonic() >= deadline:
                break
            c.sleep(TICK_S)
        stop = _read(stop_path)
        if not isinstance(stop, dict) and s.watcher is not None and s.watcher.wait(0):
            # The watcher died during that wait. A game this launch never found is still running.
            if _take_over(paths, s, reason):
                stop = _read(stop_path)
        if not isinstance(stop, dict):
            stop = collect(paths, s.run_id, failure=reason)
    text = failure_text(stop.get("failure") or reason, stop, s.run_id)
    if _watcher_alive(paths, s.run_id) and not isinstance(stop.get("diffAfterSettle"), dict):
        text += "\n" + SETTLE_PENDING
    raise LaunchError(text, stop)


# ---- attach ----------------------------------------------------------------------------------------------

def _open_game(paths, run_id, run):
    pid, created = run.get("pid"), run.get("pidCreated")
    proc = procs.open_process(pid) if _whole(pid) else None
    if proc is None:
        raise LaunchError("run %s's game isn't running" % run_id)
    try:
        if not _same_path(proc.image_path(), paths.game_exe) or proc.created() != created:
            raise LaunchError("process %d is another program now, not run %s's game" % (pid, run_id))
        expect = proc.expect(run_id=run_id) if (
            run.get("expect", "ours") == "ours" and paths.spec.has_doorstop
        ) else proc.expect()
    except procs.ProcError as e:
        proc.close()
        raise LaunchError("process %d isn't run %s's game: %s" % (pid, run_id, e)) from None
    except LaunchError:
        proc.close()
        raise
    return proc, expect


def orphaned_run(paths, run_id):
    """True for a run nothing will collect: run.json names a game, there is no stop.json, no live watcher holds
    the lab lock for it, and its game isn't running (or its pid is another program now). rp stop collects it."""
    try:
        run_dir = _run_dir(paths, run_id)
    except LaunchError:
        return False
    run = _read(run_dir / "run.json")
    if not isinstance(run, dict) or not _whole(run.get("pid")) or os.path.lexists(run_dir / "stop.json"):
        return False
    if _watcher_alive(paths, run_id):
        return False
    try:
        proc, _expect = _open_game(paths, run_id, run)
    except LaunchError:
        return True
    proc.close()
    return False


def live_run(paths):
    """The run id of the live run: the lock's, else the newest with a game and no stop.json; or None."""
    info = lab.lock_info(paths)
    if isinstance(info, dict) and isinstance(info.get("runId"), str):
        return info["runId"]
    for run_dir in reversed(_run_dirs(paths)):
        run = _read(run_dir / "run.json")
        if isinstance(run, dict) and _whole(run.get("pid")) and not os.path.lexists(run_dir / "stop.json"):
            return run_dir.name
    return None


def _call_log(paths, run_dir):
    """The run's log of calls, or None when its path isn't one to write to: that mustn't keep anyone from the run."""
    try:
        return client.CallLog(config.assert_writable(paths, run_dir / "calls.jsonl"))
    except config.UnsafePathError:
        return None


def held_game(paths, run_id=None):
    """The held game of run_id (the live run when None) without its API, for his yes when attach can't reach it: stop
    ends it through its process then. None when nothing is held, or the game's run is over."""
    run_id = live_run(paths) if run_id is None else run_id
    if run_id is None or not run_is_held(paths, run_id) or run_is_over(paths, run_id):
        return None
    run_dir = _run_dir(paths, run_id)
    run = _run_record(run_dir)
    try:
        proc, expect = _open_game(paths, run_id, run)
    except LaunchError:
        return None
    return RunHandle(run_id, run_dir, run["pid"], proc, None, None, expect)


def attach(paths, run_id=None, lease=True):
    """Re-opens run_id's game (the live run when None) by handle and, with lease, takes the lease."""
    if run_id is None:
        run_id = live_run(paths)
        if run_id is None:
            raise LaunchError("no run is live")
    run_dir = _run_dir(paths, run_id)
    run = _read(run_dir / "run.json")
    if not isinstance(run, dict) or not _whole(run.get("pid")):
        raise LaunchError("run %s has no game" % run_id)
    if lease:
        refuse_held(run_id, run_dir)
    hello = _read(run_dir / "hello.json")
    if paths.spec.connector == "external-watch" and isinstance(hello, dict) and hello.get("pid") == run["pid"]:
        proc, expect = _open_game(paths, run_id, run)
        api = extcap.ExternalClient(paths, run_id, run_dir, proc, expect)
        return RunHandle(run_id, run_dir, run["pid"], proc, api, None, expect)
    port = hello.get("port") if isinstance(hello, dict) and hello.get("pid") == run["pid"] else None
    if not _whole(port) or not 0 < port < 65536:
        raise LaunchError("run %s's game hasn't said hello" % run_id)
    proc, expect = _open_game(paths, run_id, run)
    listener = procs.listener_pid(port)
    if listener != run["pid"]:
        proc.close()
        if _ended_its_run(run_dir):
            raise LaunchError(closing_text(run_id))
        if listener is None:
            raise LaunchError("run %s's game doesn't listen on its API port %d" % (run_id, port))
        raise LaunchError("another program holds the API port %d" % port)
    api = client.Client(port, run.get("token"), log=_call_log(paths, run_dir))
    handle = RunHandle(run_id, run_dir, run["pid"], proc, api, None, expect)
    if lease:
        try:
            handle.take_lease()
        except LaunchError:
            proc.close()
            raise
    return handle


# ---- stop and collect ------------------------------------------------------------------------------------

def _soft_call(handle, command, args, lease_id):
    """True when the command ran; False when the game has no such command or can't run it now."""
    try:
        handle.client.call(command, args, lease_id=lease_id, timeout_ms=5000, wait_ms=5000)
        return True
    except client.RunPilotError as e:
        if e.kind in ("not_found", "precondition_failed"):
            return False
        raise


def _hold(paths, handle, held):
    """Pauses the game of a run that waits for his decision, leaves it to its watcher with the lease this handle has,
    and returns what stop says then. held is what held.json says, or will say."""
    run_dir, run_id, keeper = handle.run_dir, handle.run_id, handle.keeper
    lease_id = keeper.lease_id if keeper is not None else None        # None with yes: nothing can pause it
    taken = paused = False
    if lease_id is not None:
        taken = _pause_call(handle, "input.release", {}, lease_id)
        paused = _pause_call(handle, "time.scale", {"value": 0}, lease_id)
    # Somebody else's hold may have a lease of its watcher's by now, so ours goes in only when the game still takes it.
    # A record nobody can read is replaced: neither the watcher nor his yes can go by it.
    ours = taken or paused or not isinstance(_read(run_dir / "held.json"), dict)
    if ours:
        _write(paths, run_dir / "held.json",
               dict(held, leaseId=lease_id, owner=keeper.owner if keeper is not None else None))
    if keeper is not None:
        keeper.stop(release=not ours)
    # the watcher is what keeps a lease on a held run; without it the orphan exit ends the game by itself
    result = {"steam_changed": held.get("steamChanged") or [], "paused": paused, "held": True,
              "unwatched": not _watcher_alive(paths, run_id)}
    if held.get("steamCheckError"):
        result["steam_error"] = held["steamCheckError"]
    kept = kept_info(paths, run_id)
    if isinstance(kept, dict) and kept.get("sets"):
        from . import rounds
        rounds.finalize_kept(paths, run_id, kept, result)
    return result


def _pause_call(handle, command, args, lease_id):
    """_soft_call for the hold: any failure (503 while stalled, a timeout, a lost socket) means not applied,
    and the run is held all the same."""
    try:
        return _soft_call(handle, command, args, lease_id)
    except (client.RunPilotError, OSError):
        return False


def _ended_its_run(run_dir):
    """True when something shows that the game's run is over, whether or not its process is gone."""
    return any(os.path.lexists(run_dir / name) for name in ("exit.json", "terminated.json"))


def _held_lease(run_dir):
    """The id of the lease a held run has, or None: the run isn't held, or nobody has taken one for it yet."""
    held = _read(run_dir / "held.json")
    return held.get("leaseId") if isinstance(held, dict) else None


def _watcher_alive(paths, run_id):
    info = lab.lock_info(paths)
    return isinstance(info, dict) and info.get("runId") == run_id and bool(info.get("alive"))


def _wait_let_go(paths, run_id):
    """Waits until the lab lock no longer names a collected run. Its watcher writes stop.json a moment before it
    lets go, and a launch in that moment was refused ("the lab is locked by run ...")."""
    c = _clock()
    deadline = c.monotonic() + UNLOCK_WAIT_S
    while _watcher_alive(paths, run_id) and c.monotonic() < deadline:
        c.sleep(UNLOCK_EVERY_S)


def stop(paths, handle, yes=False, say=None):
    """Ends the run. A Steam cloud change found first pauses and holds the run instead and returns
    {steam_changed, paused, held}. Otherwise quits, waits for stop.json and returns it. yes answers a hold: it
    skips the Steam check only for a run that is already held (held.json exists). On a run nobody held, the
    check still runs first, because once the game exits Steam uploads a changed cloud file to every device.
    Without yes a run that is held stays held, also when a new check would find nothing.

    A game whose exit record exists may take minutes to go on a full PC. Only the watcher, which waits for the
    process, can make the whole save check then, so this waits for it (say gets a line now and then), and at
    the limit returns {closing: True, exit, diff: None} instead of a half-made check. A game that neither quit nor
    could be ended, so that nothing shows its run is over, gives {running: True}: it has no exit and no check.

    It returns once the watcher has let go of the lab, so the next launch can follow at once. After a failure the
    watcher keeps the lab until Steam has settled, and that isn't waited for."""
    run_dir, run_id = handle.run_dir, handle.run_id
    held = _read(run_dir / "held.json")
    over = is_held(run_dir) and _ended_its_run(run_dir)       # answered, and closing: there is nothing left to hold
    if is_held(run_dir) and not yes and not over and not handle.proc.wait(0):
        return _hold(paths, handle, held if isinstance(held, dict) else {
            "steamCheckError": "held.json can't be read", "since": _iso(_clock().time())})
    answered = over or yes and isinstance(held, dict)
    check_steam = paths.spec.has_steam and paths.spec.safety.steam_cloud
    if check_steam and not answered and not handle.proc.wait(0):
        try:
            changed, check_error = baseline.steam_check(paths, run_dir), None
        except Exception as e:                            # an unknown result holds, as for the registry check
            changed, check_error = [], "%s: %s" % (type(e).__name__, e)
        if changed or check_error:
            held = {"steamChanged": changed, "since": _iso(_clock().time())}
            if check_error:
                held["steamCheckError"] = check_error
            return _hold(paths, handle, held)
    temp = None
    if handle.client is None:                             # held_game's: nobody to ask, so it is ended by its handle
        lease_id = None
    elif isinstance(handle.client, extcap.ExternalClient):
        lease_id = "external"
    elif handle.keeper is not None:
        lease_id = handle.keeper.lease_id
    else:
        lease_id = _held_lease(run_dir)
        if lease_id is None and not handle.proc.wait(0):
            temp = client.LeaseKeeper(handle.client, OWNER)
            try:
                lease_id = temp.start(wait_s=LEASE_WAIT_S)
            except client.RunPilotError:                  # the watcher may have taken it for the hold meanwhile
                temp, lease_id = None, _held_lease(run_dir)
    quit_error = None
    if not handle.proc.wait(0):
        # before the game is asked to go: the watcher tells a game rp stop is ending from a crash by this file
        _write(paths, run_dir / "stopping.json", {"by": "rp stop"})
    if not handle.proc.wait(0) and lease_id is not None:
        try:
            handle.client.quit(lease_id)
        except client.RunPilotError as e:
            quit_error = e
    c = _clock()
    t0 = c.monotonic()
    stop_path, exit_path = run_dir / "stop.json", run_dir / "exit.json"
    gone_at, next_say = None, CLOSE_SAY_S
    while not os.path.lexists(stop_path):
        waited = c.monotonic() - t0
        if handle.proc.wait(0):
            gone_at = waited if gone_at is None else gone_at
            if not _watcher_alive(paths, run_id) or waited - gone_at >= STOP_WAIT_S:
                break
        else:
            closing = os.path.lexists(exit_path)
            if waited >= (CLOSE_WAIT_S if closing else STOP_WAIT_S):
                break
            if closing and waited >= next_say:
                next_say += CLOSE_SAY_S
                if say is not None:
                    say("the game is still closing (%d s)" % waited)
            if waited >= CLOSE_GRACE_S if closing else (waited >= QUIT_GRACE_S or lease_id is None
                                                        or quit_error is not None):
                try:
                    if handle.proc.terminate(handle.expect):
                        _write(paths, run_dir / "terminated.json", {"by": "rp stop", "why": "it didn't quit"})
                except procs.ProcError:
                    pass
        c.sleep(TICK_S)
    for keeper in (handle.keeper, temp):
        if keeper is not None:
            keeper.stop(release=not handle.proc.wait(0))
    result = _read(stop_path)
    if not isinstance(result, dict):
        there = not handle.proc.wait(0)
        if there and is_held(run_dir) and not _ended_its_run(run_dir):       # collecting it would drop the hold
            return {"runId": run_id, "running": True}
        if there and _watcher_alive(paths, run_id):
            if not _ended_its_run(run_dir):
                return {"runId": run_id, "running": True}
            ended = _read(exit_path)
            return {"runId": run_id, "closing": True, "diff": None,
                    "exit": {k: ended.get(k) for k in ("reason", "code")} if isinstance(ended, dict) else "terminated"}
        _end_children(paths, handle)
        result = collect(paths, run_id, failure="the game's process was still there when its run was collected"
                         if there else None)
    if not result.get("failure"):
        _wait_let_go(paths, run_id)
        now = _read(stop_path)                    # what failed after stop.json was written is added to it
        result = now if isinstance(now, dict) else result
    kept = kept_info(paths, run_id)
    if kept is not None and not result.get("running") and not result.get("closing"):
        clear_kept(paths, run_id)
        if kept.get("sets"):
            from . import rounds
            rounds.finalize_kept(paths, run_id, kept, result)
    return result


def _end_children(paths, handle):
    """The watcher's child ending, for a run whose watcher is gone: the crash handler attached to the game
    and the BepInEx GUI it started, each through a handle and an Expect."""
    crash_exes = paths.spec.launch.crash_exes
    gui_exes = paths.spec.launch.gui_exes
    for e in procs.snapshot():
        name = e.exe.lower()
        if name not in crash_exes and name not in gui_exes:
            continue
        child = procs.open_process(e.pid)
        if child is None:
            continue
        with child:
            try:
                if name in crash_exes:
                    m = re.search(r"--attach\s+(\d+)", child.cmdline() or "", re.I)
                    if not m or int(m.group(1)) != handle.pid:
                        continue
                    expect = child.expect()
                elif child.parent_pid() == handle.pid:
                    expect = child.expect(parent_pid=handle.pid)
                else:
                    continue
                child.terminate(expect)
            except procs.ProcError:
                pass


def unchanged(diff):
    return (isinstance(diff, dict) and "error" not in diff and not diff.get("changed") and not diff.get("added")
            and not diff.get("removed") and not diff.get("steam") and not diff.get("guard")
            and baseline.registry_unchanged(diff.get("registry")))


def _last_collected(paths):
    for run_dir in reversed(_run_dirs(paths)):
        if isinstance(_read(run_dir / "stop.json"), dict):
            return run_dir.name
    return None


def ended_report(paths, run_id=None):
    """(text, ok) for a run that has been collected, the newest one when run_id is None; None when there is no
    such run. text names the exit, any failure, the save check and, after a failure, the check made once Steam
    had settled: its result, or that it is still to come, or that it never ran. ok is True only when every
    check that should have run did and found nothing changed. A run that ended by itself (a crash, the orphan
    exit, a closed window) is collected by the watcher with nobody watching the output; this is how its verdict
    still reaches him."""
    if run_id is None:
        run_id = _last_collected(paths)
        if run_id is None:
            return None
    try:
        run_dir = _run_dir(paths, run_id)
    except LaunchError:
        return None
    stop = _read(run_dir / "stop.json")
    if not isinstance(stop, dict):
        return None
    ended = stop.get("exit")
    why = ended.get("reason") if isinstance(ended, dict) else ended
    head = "run %s ended%s" % (run_id, ": %s" % why if why else "")
    if stop.get("failure"):
        head += " (%s)" % stop["failure"]
    text, ok = failure_text(head, stop, run_id), clean(stop)
    settle = stop.get("diffAfterSettle")
    if isinstance(settle, dict):
        if "error" in settle:
            text, ok = "%s\nAfter Steam settled: %s" % (text, settle["error"]), False
        elif stop.get("settleTimedOut"):
            text, ok = ("%s\nSteam hadn't gone quiet after %d minutes, so the later check ran anyway and proves "
                        "less: %s" % (text, QUIET_MAX_S // 60, baseline.describe(settle, run_id))), False
        elif unchanged(settle):
            text += "\nAfter Steam settled: still nothing changed."
        else:
            text, ok = "%s\nAfter Steam settled: %s" % (text, baseline.describe(settle, run_id)), False
    elif stop.get("failure") and paths.spec.has_steam:         # without Steam nothing writes to the saves any more
        if _watcher_alive(paths, run_id):
            text += "\n" + SETTLE_PENDING
        else:
            text += ("\nThe check after Steam settles never ran: the watcher ended first, so whether Steam changed "
                     "anything after the first check isn't known.")
        ok = False
    if "registryAfterSettle" in stop:
        detail = {"match": "matched the pre-launch snapshot", "changed": "differed from the pre-launch snapshot"}
        text += "\nThe later registry snapshot %s. The unattached launch remains unverified." % (
            detail.get(stop["registryAfterSettle"], "could not be verified"))
        ok = False
    return text, ok


LAST_RUN = "before this launch, run "           # begins a last_run_warning: so the MCP server knows it among other lines
# What a run folder has only once its watcher or its game was there. A launch that was refused leaves one without them.
CAME_UP = ("watch.jsonl", "guard.json", "hello.json", "exit.json")


def _came_up(run_dir, run):
    return _whole(run.get("pid")) or any(os.path.lexists(run_dir / name) for name in CAME_UP)


def last_run_warning(paths):
    """What a launch has to say about the run before it: that one of its save checks found a change, failed or never
    ran. None when they all ran and found nothing. The launch takes a new copy of the saves to compare with, so nobody
    would look for it afterwards."""
    for run_dir in reversed(_run_dirs(paths)):
        run_id = run_dir.name
        if os.path.lexists(run_dir / "stop.json"):
            text, ok = ended_report(paths, run_id) or (
                "run %s's stop record can't be read, so what its save checks found isn't known" % run_id, False)
            return None if ok else "before this launch, " + text
        run = _run_record(run_dir)
        if _came_up(run_dir, run):
            return "%s%s was never collected: its watcher ended first, so its save check never ran%s" % (
                LAST_RUN, run_id, "; rp stop %s makes it now" % run_id if _whole(run.get("pid")) else "")
    return None


def mark_keep(paths, run_dir):
    keep = Path(run_dir) / "keep"
    config.assert_writable(paths, keep)
    if not os.path.lexists(keep):
        keep.write_bytes(b"")


def _wait_regwatch(paths, run):
    rw = run.get("regwatch") if isinstance(run, dict) else None
    if not isinstance(rw, dict) or not _whole(rw.get("pid")) or not _whole(rw.get("created")):
        return
    with contextlib.suppress(procs.ProcError):        # without the wait the save check may say the registry answer is missing
        proc = procs.open_process(rw["pid"]) if procs.is_running(rw["pid"], rw["created"]) else None
        if proc is None:
            return
        with proc:
            if _same_path(proc.image_path(), paths.python_exe) and proc.created() == rw["created"]:
                proc.wait(REGWATCH_WAIT_MS)


# What gathering a run's files can meet: one that is locked, gone or too big for the disk, a path that isn't safe, or a
# lab lock that can't be read.
_GATHER_ERRORS = (OSError, ValueError, config.UnsafePathError, lab.LabError)


def _missed(problems, what, e):
    """Notes something that couldn't be gathered, without the path the error may name."""
    problems.append({"what": what, "error": getattr(e, "strerror", None) or type(e).__name__})


def kind_of(e):
    """An error for stop.json: its type and what Windows says, or our own words, but no text that may name a path."""
    said = str(e) if isinstance(e, (LaunchError, baseline.BaselineError)) else getattr(e, "strerror", None)
    return "%s: %s" % (type(e).__name__, said) if said else type(e).__name__


def _gather(problems, what, fn, *args):
    """fn's answer, or None with the failure in problems: nothing a run left may cost its save check."""
    try:
        return fn(*args)
    except _GATHER_ERRORS as e:
        _missed(problems, what, e)
        return None


def _written_over_by(paths, run_dir, profile):
    """The run whose game has written the profile's log and files since this run, or None. rp stop can collect a run
    that nobody did after the next launch. While this one has the lab there was none, whatever a folder's time says."""
    since = _parse_iso(_run_record(run_dir).get("created"))
    if since is None or _watcher_alive(paths, run_dir.name):
        return None
    return next((d.name for _, d, run in _later_runs(paths, run_dir.name, profile, since) if _came_up(d, run)), None)


def _copy_log(paths, run_dir, profile):
    """Copies the profile's LogOutput.log into the run. True when there was one."""
    if not isinstance(profile, str) or not profile:
        return False
    log = profile_dir(paths, profile) / "BepInEx" / "LogOutput.log"
    if not fsutil.plain_file(log):
        return False
    dest = run_dir / "LogOutput.log"
    config.assert_writable(paths, dest)
    shutil.copyfile(log, dest)
    return True


def _crashes(paths, run_dir, since, problems):
    """The names of the crash folders from this run's time, copied into it. One that can't be copied is still named."""
    # An Unreal game writes its crash reports, an ensure's included, under the user folder RunPilot gave this run.
    folder = run_dir / "persist" / "Saved" / "Crashes" if paths.spec.connector == "unreal-native" else paths.crash_dir
    if since is None or not fsutil.plain_dir(folder):
        return []
    found = []
    for entry in sorted(folder.iterdir(), key=lambda p: p.name):
        try:
            if not fsutil.plain_dir(entry) or entry.stat().st_mtime < since - 1:
                continue
        except OSError:
            continue
        found.append(entry.name)
        dest = run_dir / "crashes" / entry.name
        try:
            config.assert_writable(paths, dest)
            shutil.copytree(entry, dest, dirs_exist_ok=True)
        except _GATHER_ERRORS as e:
            _missed(problems, "crashes/%s" % entry.name, e)
    return found


def _steam_removed(paths, since):
    if not fsutil.plain_file(paths.gameprocess_log):
        return False
    app_id = paths.steam_app_id or config.APP_ID
    pattern = _STEAM_LINE if app_id == config.APP_ID else re.compile(
        r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\].*Remove %s from running list" % re.escape(app_id), re.M
    )
    with open(paths.gameprocess_log, "rb") as f:
        text = f.read().decode("utf-8", "replace")
    for m in pattern.finditer(text):
        try:
            stamp = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            continue
        if since is None or stamp >= since - 2:
            return True
    return False


GUARD_EXIT_NAME = "runpilot-guard-exit.json"


def _later_runs(paths, run_id, profile, since):
    """[(created, run folder, run.json)] of the profile's runs that were created after since, the first one first. The
    local time in a run's name can't tell: it comes twice when the clock goes back."""
    later = []
    for run_dir in _run_dirs(paths):
        run = _run_record(run_dir) if run_dir.name != run_id else {}
        when = _parse_iso(run.get("created")) if run.get("profile") == profile else None
        if when is not None and when > since:
            later.append((when, run_dir, run))
    return sorted(later, key=lambda r: r[0])


def _next_run_created(paths, run_id, profile, since):
    """When the profile's next run after this one was created, or None, also when the runs can't be looked through."""
    try:
        later = _later_runs(paths, run_id, profile, since)
    except OSError:
        return None
    return later[0][0] if later else None


def _early_guard_exit(paths, run_id, profile, since):
    """The guard's record of a kill it made before it had claimed the run, or None. Such a kill may not write
    into the run folder, so the record lies in the lab profile. One older than this run belongs to an earlier
    run, and one from after the profile's next launch belongs to that one."""
    if not isinstance(profile, str) or not profile or since is None:
        return None
    try:
        record = _read(profile_dir(paths, profile) / GUARD_EXIT_NAME)
    except LaunchError:
        return None
    if not isinstance(record, dict) or not isinstance(record.get("utc"), str):
        return None
    when = _parse_iso(record["utc"].replace("Z", "+00:00"))
    if when is None or when < since:
        return None
    until = _next_run_created(paths, run_id, profile, since)
    return record if until is None or when < until else None


def _segments_match(rel_parts, pat_parts):
    """Whether path segments rel_parts match glob pattern segments pat_parts, supporting ** for zero or more folders."""
    seen = set()

    def rec(ri, pi):
        key = (ri, pi)
        if key in seen:
            return False
        seen.add(key)
        while pi < len(pat_parts):
            seg = pat_parts[pi]
            if seg == "**":
                if pi == len(pat_parts) - 1:
                    return ri < len(rel_parts)
                return any(rec(k, pi + 1) for k in range(ri, len(rel_parts)))
            if ri >= len(rel_parts) or not fnmatch.fnmatch(rel_parts[ri], seg):
                return False
            ri += 1
            pi += 1
        return ri == len(rel_parts)

    return rec(0, 0)


def matches_collect(rel, patterns):
    """True when relative posix path rel matches any validated collect pattern."""
    rel_parts = rel.replace("\\", "/").split("/")
    return any(_segments_match(rel_parts, pat.replace("\\", "/").split("/")) for pat in patterns)


def _match_collect(prof, pattern):
    """Plain files under prof matching a validated relative glob pattern, as (rel_posix, Path) sorted by path.
    Never traverses or returns links, junctions or anything resolving outside prof."""
    if not fsutil.plain_dir(prof):
        return []
    real_prof = os.path.realpath(prof)
    parts = pattern.replace("\\", "/").split("/")
    found = {}
    visited = set()

    def walk(folder, rel_parts, idx):
        key = (os.path.normcase(str(folder)), idx)
        if key in visited or not fsutil.plain_dir(folder):
            return
        visited.add(key)
        seg = parts[idx]
        last = idx == len(parts) - 1
        if seg == "**":
            if not last:
                walk(folder, rel_parts, idx + 1)
            try:
                entries = list(os.scandir(folder))
            except OSError:
                return
            for entry in entries:
                p = Path(entry.path)
                child_rel = rel_parts + (entry.name,)
                if fsutil.plain_dir(p):
                    walk(p, child_rel, idx)
                elif last and fsutil.plain_file(p) and fsutil.strictly_under(os.path.realpath(p), real_prof):
                    rel = "/".join(child_rel)
                    found[rel.casefold()] = (rel, p)
            return
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return
        for entry in entries:
            if not fnmatch.fnmatch(entry.name, seg):
                continue
            p = Path(entry.path)
            child_rel = rel_parts + (entry.name,)
            if last:
                if fsutil.plain_file(p) and fsutil.strictly_under(os.path.realpath(p), real_prof):
                    rel = "/".join(child_rel)
                    found[rel.casefold()] = (rel, p)
            elif fsutil.plain_dir(p):
                walk(p, child_rel, idx + 1)

    walk(prof, (), 0)
    return sorted(found.values(), key=lambda item: item[0].casefold())


def _file_stamp(path):
    if not fsutil.plain_file(path):
        return None
    try:
        st = os.lstat(path)
        sha = fsutil.retrying(_sha, path)
    except OSError:
        return None
    if sha is None:
        return None
    return {"size": st.st_size, "mtimeNs": st.st_mtime_ns, "sha256": sha}


def _snapshot_collect(prof, patterns):
    """Snapshot of plain files matching patterns under prof before the run, keyed by casefolded relative posix path."""
    snap = {}
    for pat in patterns:
        for rel, path in _match_collect(prof, pat):
            key = rel.casefold()
            if key not in snap:
                stamp = _file_stamp(path)
                if stamp is not None:
                    snap[key] = stamp
    return snap


def _is_new_or_changed(rel, path, before_map, since):
    """True when path was created or changed since the pre-run snapshot (or since run creation when no snapshot)."""
    if before_map is not None:
        prev = before_map.get(rel.casefold())
        if prev is None:
            return True
        if not isinstance(prev, dict):
            return True
        cur = _file_stamp(path)
        if cur is None:
            return False
        if cur["size"] != prev.get("size") or cur["mtimeNs"] != prev.get("mtimeNs"):
            return True
        return "sha256" in prev and cur["sha256"] != prev["sha256"]
    if since is None:
        return True
    try:
        return os.lstat(path).st_mtime >= since - 1
    except OSError:
        return False


def _unique_dest(run_dir, filename, taken):
    """A destination file name directly in run_dir that never collides with RunPilot artifacts or existing entries."""
    base = Path(filename)
    stem, suffix = base.stem, base.suffix
    candidate = filename
    n = 2
    while candidate.casefold() in taken or os.path.lexists(run_dir / candidate):
        candidate = "%s-%d%s" % (stem, n, suffix)
        n += 1
    taken.add(candidate.casefold())
    return candidate


def _collect_files(paths, run_dir, profile, run, since):
    """Copies newly written or modified profile files matching run['collect'] into run_dir next to LogOutput.log.
    Returns (copied, missing, errors), or None when the run asked to collect nothing."""
    raw_patterns = run.get("collect")
    if not isinstance(raw_patterns, list) or not raw_patterns:
        return None
    prof = None
    if isinstance(profile, str) and lab.PROFILE_RE.fullmatch(profile):
        cand = profile_dir(paths, profile)
        if fsutil.plain_dir(cand) and fsutil.strictly_under(os.path.realpath(cand),
                                                            os.path.realpath(paths.lab_root / "profiles")):
            prof = cand
    real_run_dir = os.path.realpath(run_dir)
    before = run.get("collectBefore")
    before_map = ({k.replace("\\", "/").casefold(): v for k, v in before.items() if isinstance(k, str)}
                  if isinstance(before, dict) else None)
    taken = set(RUN_ARTIFACTS)
    try:
        for entry in os.scandir(run_dir):
            taken.add(entry.name.casefold())
    except OSError:
        pass
    copied, missing, errors = [], [], []
    seen = {}
    for raw in raw_patterns:
        try:
            pat = lint.collect([raw])[0]
        except lint.Wrong as e:
            errors.append({"pattern": raw, "error": str(e)})
            missing.append(raw)
            continue
        matches = _match_collect(prof, pat) if prof is not None else []
        matched_new = False
        for rel, src in matches:
            key = rel.casefold()
            if key in seen:
                if seen[key]:
                    matched_new = True
                continue
            if not _is_new_or_changed(rel, src, before_map, since):
                continue
            dest_name = _unique_dest(run_dir, src.name, taken)
            dest = run_dir / dest_name
            try:
                if not fsutil.plain_file(src):
                    continue
                config.assert_writable(paths, dest)
                if not fsutil.strictly_under(os.path.realpath(dest), real_run_dir):
                    raise config.UnsafePathError("refusing to write outside run folder: %s" % dest)
                fsutil.retrying(shutil.copyfile, src, dest)
            except OSError as e:
                seen[key] = False
                errors.append({"source": rel, "error": e.strerror or type(e).__name__})
                continue
            except config.UnsafePathError:
                seen[key] = False
                errors.append({"source": rel, "error": "unsafe destination path"})
                continue
            seen[key] = True
            matched_new = True
            copied.append({"source": rel, "file": dest_name})
        if not matched_new:
            missing.append(pat)
    return copied, missing, errors


def collect(paths, run_id, terminated=False, failure=None, file_start=True):
    """Gathers what the run left: the exit, the save check, the registry check, Steam's record, crash folders,
    focus events and logs. Writes stop.json (and keep when anything changed) and returns the same dict. What can't be
    gathered is named under notCollected, and the saves are checked all the same. The run's line in boots.jsonl comes
    last; the watcher, which holds the lab meanwhile, files it itself once it has let go."""
    run_dir = _run_dir(paths, run_id)
    run = _read(run_dir / "run.json") or {}
    since = _parse_iso(run.get("created"))
    _wait_regwatch(paths, run)
    ended = _how_it_ended(paths, run_id, run, since, terminated)
    logs, problems = {}, []
    profile = run.get("profile")
    later = _gather(problems, "LogOutput.log", _written_over_by, paths, run_dir, profile)
    if later is not None:
        problems.append({"what": "LogOutput.log", "error": "run %s has written over it" % later})
        profile = None                              # its files aren't this run's either
    elif _gather(problems, "LogOutput.log", _copy_log, paths, run_dir, profile):
        logs["logOutput"] = True
    logs["playerLog"] = fsutil.plain_file(run_dir / "Player.log")
    collected_mod = _collect_files(paths, run_dir, profile, run, since)
    crashes = _gather(problems, "crashes", _crashes, paths, run_dir, since, problems)
    try:
        diff = baseline.verify(paths, run_dir)
    except (baseline.BaselineError, OSError, ValueError) as e:
        diff = {"error": str(e)}
    focus = []
    logs["watch"] = False                       # true once the watcher's log shows it found the game: an empty
    watch_log = run_dir / "watch.jsonl"         # focus list means "nothing was taken" only when it was watching
    if fsutil.plain_file(watch_log):
        text = _gather(problems, "watch.jsonl", lambda: watch_log.read_text(encoding="utf-8", errors="replace"))
        for line in (text or "").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("kind") == "attached":
                logs["watch"] = True
            if isinstance(rec, dict) and rec.get("kind") in ("harness.focus_stolen", "harness.cursor_clipped",
                                                             "harness.cursor_released", "focus_user"):
                focus.append(rec)
    result = {"runId": run_id, "exit": ended, "diff": diff, "registry": diff.get("registry"),
              "steam": diff.get("steam"), "crashes": crashes, "focus": focus, "logs": logs,
              "steamRemoved": _gather(problems, "Steam's process log", _steam_removed, paths, since),
              "collected": _iso(_clock().time(), "milliseconds")}
    if problems:
        result["notCollected"] = problems
    if collected_mod is not None:
        copied, missing, collect_errors = collected_mod
        result["collectedFiles"] = copied
        result["collectMissing"] = missing
        if collect_errors:
            result["collectErrors"] = collect_errors
    if failure:
        result["failure"] = failure
    _file_stop(paths, run_id, result)
    if not unchanged(diff):
        mark_keep(paths, run_dir)
    if file_start:
        boots.record(paths, run_id)
    return result


def _how_it_ended(paths, run_id, run, since, terminated=False):
    run_dir = _run_dir(paths, run_id)
    exit_json = _read(run_dir / "exit.json")
    if terminated or os.path.lexists(run_dir / "terminated.json"):
        return "terminated"
    if isinstance(exit_json, dict):
        return {"reason": exit_json.get("reason"), "code": exit_json.get("code")}
    early = _early_guard_exit(paths, run_id, run.get("profile"), since)
    return {"reason": early.get("reason"), "code": early.get("code"), "early": True} if early else "gone"


def _bad_end(run_dir, ended):
    """The failure that a game which ended this way leaves, as its watcher names it, or None."""
    from . import watch
    if ended == "terminated" or _run_record(run_dir).get("expect", "ours") != "ours":     # without RunPilot no exit says why
        return None
    return watch.bad_end(run_dir, ended.get("reason") if isinstance(ended, dict) else None)


def _file_stop(paths, run_id, result):
    """Writes stop.json, and closes what the run left open: a hold, and the result sets of a kept game."""
    run_dir = _run_dir(paths, run_id)
    # collect runs once the game is gone, so a hold has nothing left to hold. Its record moves into stop.json
    # (without the lease id) and the file goes, whoever collects: a hold whose watcher died must not block
    # every later launch.
    held_path = run_dir / "held.json"
    held = _read(held_path)
    if isinstance(held, dict):
        result["heldWhenEnded"] = {k: held[k] for k in ("steamChanged", "steamCheckError", "since") if k in held}
    kept_path = run_dir / "kept.json"
    kept = _read(kept_path)
    if isinstance(kept, dict):
        result["keptWhenEnded"] = {k: kept[k] for k in ("state", "since", "reason", "runs") if k in kept}
        if kept.get("sets"):
            result["keptSets"] = list(kept["sets"])
    # A scenario collects its crashed game as well as the watcher does, or instead of a dead one, and knows no reason.
    # Without a failure nobody misses the check after Steam settles.
    if not result.get("failure"):
        before = _read(run_dir / "stop.json")
        failure = (before.get("failure") if isinstance(before, dict) else None) or _bad_end(run_dir, result.get("exit"))
        if failure:
            result["failure"] = failure
    _write(paths, run_dir / "stop.json", result)
    try:
        for path in (held_path, kept_path):
            if os.path.lexists(path):
                config.assert_writable(paths, path)
                fsutil.unlink(path)
    finally:                                      # with stop.json there, nobody looks at a kept run's sets again
        if isinstance(kept, dict) and kept.get("sets"):
            from . import rounds
            rounds.finalize_kept(paths, run_id, kept, result)


def collect_failed(paths, run_id, error, failure=None, terminated=False):
    """What the watcher does when collect itself raised: checks the saves all the same, says in stop.json what went
    wrong and keeps the run. A stop.json that collect had written by then keeps what it says."""
    run_dir = _run_dir(paths, run_id)
    problems = []
    _gather(problems, "the keep mark", mark_keep, paths, run_dir)
    stop = _read(run_dir / "stop.json")
    if isinstance(stop, dict):
        stop["collectError"] = kind_of(error)
        if failure:
            stop.setdefault("failure", failure)
        _write(paths, run_dir / "stop.json", stop)
        if stop.get("keptSets"):                  # finishing them may be what failed
            from . import rounds
            rounds.finalize_kept(paths, run_id, {"sets": stop["keptSets"]}, stop)
        return
    run = _read(run_dir / "run.json")
    run = run if isinstance(run, dict) else {}
    # Whatever may have broken collect can break its parts here too, so each has a try of its own.
    with contextlib.suppress(Exception):
        _wait_regwatch(paths, run)
    try:
        diff = baseline.verify(paths, run_dir)
    except Exception as e:                        # a check that wasn't made has to be said
        diff = {"error": kind_of(e)}
    try:
        ended = _how_it_ended(paths, run_id, run, _parse_iso(run.get("created")), terminated)
    except Exception:
        ended = "gone"
    # nothing else is known: with no watch in logs and no list of crashes, the checks that need them fail
    stop = {"runId": run_id, "exit": ended, "diff": diff, "registry": diff.get("registry"), "steam": diff.get("steam"),
            "crashes": None, "focus": [], "logs": {"watch": False}, "collected": _iso(_clock().time(), "milliseconds"),
            "collectError": kind_of(error)}
    if problems:
        stop["notCollected"] = problems
    if failure:
        stop["failure"] = failure
    patterns = run.get("collect")
    if isinstance(patterns, list) and patterns:
        stop["collectedFiles"], stop["collectMissing"] = [], patterns
    _file_stop(paths, run_id, stop)
