"""A fake Windows host for the launcher and watcher tests: a process table, a clock that steps the in-process
watcher and the fake game while time passes, and a lab with one profile. Nothing here starts a real process
or touches the real game, Steam or mod-manager folders."""

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from runpilot import boots, jsonio, lab
from runpilot import procs as real_procs
from tests import fake_game, fixtures

STEAM_PID = 100
BUILD_ID = "26929763"
VIRTUAL = (0, 0, 3840, 1080)
FILETIME_EPOCH = 11644473600


def filetime(unix):
    return int((unix + FILETIME_EPOCH) * 10_000_000)


def unix_time(ticks):
    return ticks / 10_000_000 - FILETIME_EPOCH


class FakeClock:
    """time(), monotonic() and sleep(). sleep() moves time on in 0.25 s slices and steps every runner after
    each slice, so a watcher or game registered here runs while the code under test waits."""

    def __init__(self):
        self.now = time.time()
        self.mono = 1000.0
        self.runners = []
        self.errors = []
        self._stepping = False
        self._moving = threading.Lock()          # a fake game on this clock moves it from its own threads

    def time(self):
        return self.now

    def monotonic(self):
        return self.mono

    def add(self, fn):
        self.runners.append(fn)

    def remove(self, fn):
        if fn in self.runners:
            self.runners.remove(fn)

    def after(self, s, fn):
        """Runs fn once, as soon as s seconds have passed."""
        at = self.mono + s

        def step():
            if self.mono >= at - 1e-9:
                self.remove(step)
                fn()
        self.add(step)

    def datetimes(self):
        """datetime, with this clock's time as its now()."""
        clock = self

        class Clocked(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromtimestamp(clock.time(), tz)
        return Clocked

    def tick(self, s):
        """Moves time on, and nothing else happens."""
        with self._moving:
            self.now += s
            self.mono += s

    def sleep(self, s):
        left = max(0.0, float(s))
        while True:
            dt = min(0.25, left)
            self.tick(dt)
            left -= dt
            self._step()
            if left <= 1e-9:
                return

    advance = sleep

    def _step(self):
        if self._stepping:
            return
        self._stepping = True
        try:
            for fn in list(self.runners):
                try:
                    fn()
                except Exception as e:        # a runner that breaks is a test failure, not a hang
                    self.errors.append(e)
                    self.remove(fn)
        finally:
            self._stepping = False


def fake_time(test, *modules):
    """A FakeClock that these modules take for time until the test ends: their waits cost no real time."""
    clock = FakeClock()
    for module in modules:
        patcher = mock.patch.object(module, "time", clock)
        patcher.start()
        test.addCleanup(patcher.stop)
    return clock


class FakeProc:
    def __init__(self, pid, exe, image, cmdline="", ppid=1, created=1, alive=True):
        self.pid, self.exe, self.image, self.cmdline = pid, exe, str(image), cmdline
        self.ppid, self.created, self.alive, self.code = ppid, created, alive, None if alive else 0
        self.closing = False              # it has ended itself and is still giving its memory back


class FakeHandle:
    def __init__(self, fake, proc):
        self.fake, self.proc, self.pid = fake, proc, proc.pid

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        pass

    def image_path(self):
        return self.proc.image

    def created(self):
        return self.proc.created

    def cmdline(self):
        return self.proc.cmdline

    def parent_pid(self):
        return self.proc.ppid

    def wait(self, ms):
        return not self.proc.alive

    def exit_code(self):
        return None if self.proc.alive else self.proc.code

    def expect(self, run_id=None, parent_pid=None):
        recorded = real_procs.Expect(self.proc.image, self.proc.created, run_id=run_id, parent_pid=parent_pid)
        self._check(recorded)
        return recorded

    def _check(self, expect):
        if os.path.normcase(self.proc.image) != os.path.normcase(expect.image):
            raise real_procs.ProcMismatch("another program")
        if self.proc.created != expect.created:
            raise real_procs.ProcMismatch("another start time")
        if expect.run_id is not None and not real_procs._has_run_id(self.proc.cmdline, expect.run_id):
            raise real_procs.ProcMismatch("another run")
        if expect.parent_pid is not None and self.proc.ppid != expect.parent_pid:
            raise real_procs.ProcMismatch("another parent")

    def terminate(self, expect, code=1):
        if not isinstance(expect, real_procs.Expect):
            raise TypeError("terminate needs an Expect")
        if not self.proc.alive:
            return False
        self._check(expect)
        if self.proc.closing:
            raise real_procs.ProcError("can't end process %d: access is denied" % self.pid)
        self.proc.alive, self.proc.code = False, code
        self.fake.terminated.append(self.pid)
        self.fake.terminate_expects.append(expect)
        self.fake.terminated_at.append(self.fake.clock.time() if self.fake.clock is not None else None)
        return True


class FakeProcs:
    """Stands in for runpilot.procs. Anything not faked here comes from the real module (Expect, errors,
    exe names). This test process itself is real, so the lab lock can be handed to it."""

    def __init__(self, procs=(), clock=None):
        self.table = {}
        self.clock = clock
        self.terminated, self.terminate_expects, self.created, self.demoted, self.awake = [], [], [], [], []
        self.terminated_at = []
        self.listener = {}
        self.own_listeners = {}
        self.fg_hwnd, self.hwnd_pid, self.fg_after_demote = 0, {}, 0
        self.idle, self.clip, self.vs = 10 ** 6, VIRTUAL, VIRTUAL
        self.client, self.released, self.release_ok = {}, [], True
        self.notification = 5
        self.steam = True
        self.on_create = None
        self.shell_open = False          # inside stay_open(), where scripts don't start a PowerShell each
        # Stay off the usual Windows PID sequence. The real runner owns the lab lock.
        self._next = 5001
        for p in procs:
            self.add(p)

    def __getattr__(self, name):
        return getattr(real_procs, name)

    def add(self, proc):
        self.table[proc.pid] = proc
        return proc

    def spawn(self, exe, image, cmdline="", ppid=1, alive=True):
        self._next += 4
        # open_process and is_running delegate this one PID to the real OS.
        while self._next == os.getpid() or self._next in self.table:
            self._next += 4
        now = self.clock.time() if self.clock is not None else time.time()
        return self.add(FakeProc(self._next, exe, image, cmdline, ppid, filetime(now), alive))

    def snapshot(self):
        return [real_procs.ProcEntry(p.pid, p.ppid, p.exe) for p in self.table.values() if p.alive]

    def open_process(self, pid):
        if pid == os.getpid():
            return real_procs.open_process(pid)
        proc = self.table.get(pid)
        return FakeHandle(self, proc) if proc is not None else None

    def is_running(self, pid, created):
        if pid == os.getpid():
            return real_procs.is_running(pid, created)
        proc = self.table.get(pid)
        return proc is not None and proc.alive and proc.created == created

    @contextlib.contextmanager
    def stay_open(self):
        self.shell_open = True
        try:
            yield
        finally:
            self.shell_open = False

    def wmi_create(self, argv, cwd, hidden=True):
        argv = [os.fspath(a) for a in argv]
        self.created.append({"argv": argv, "line": subprocess.list2cmdline(argv), "cwd": str(cwd), "hidden": hidden,
                             "shell_open": self.shell_open})
        pid = self.on_create(argv, cwd, hidden) if self.on_create is not None else None
        if pid is None:
            pid = self.spawn(Path(argv[0]).name, argv[0], subprocess.list2cmdline(argv), alive=False).pid
        return pid

    def listener_pid(self, port):
        return self.listener.get(port)

    def listeners(self, pid):
        return sorted(self.own_listeners.get(pid, []))

    def foreground_hwnd(self):
        return self.fg_hwnd

    def window_pid(self, hwnd):
        return self.hwnd_pid.get(hwnd, 0)

    def demote_window(self, hwnd):
        self.demoted.append(hwnd)
        self.fg_hwnd = self.fg_after_demote
        return True

    def idle_ms(self):
        return self.idle

    def clip_rect(self):
        return self.clip

    def virtual_screen(self):
        return self.vs

    def client_rects(self, pids):
        return [r for pid in sorted(pids) for r in self.client.get(pid, [])]

    def release_clip(self):
        if not self.release_ok:
            return False
        self.released.append(self.clip)
        self.clip = self.vs
        return True

    def notification_state(self):
        return self.notification

    def keep_awake(self, on=True):
        self.awake.append(on)
        return True

    def steam_running(self):
        return self.steam

    def game_running(self):
        return any(p.alive and p.exe.lower() == real_procs.GAME_EXE.lower() for p in self.table.values())


# ---- a lab on a fake world ------------------------------------------------------------------------------

APPMANIFEST = ('"AppState"\n{\n\t"appid"\t\t"632360"\n\t"StateFlags"\t\t"%s"\n\t"buildid"\t\t"%s"\n'
               '\t"TargetBuildID"\t\t"%s"\n}\n')
LOCALCONFIG = ('"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
               '\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t\t"632360"\n\t\t\t\t\t{\n\t\t\t\t\t\t"LastPlayed"\t\t"1700000000"\n'
               '%s\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n')


def world_env(root):
    root = Path(root)
    return fixtures.world_env(root, RUNPILOT_LAB=str(root / "Test Lab"), RUNPILOT_STEAM_DIR=str(root / "Steam Dir"))


def make_lab(root, profile="smoke"):
    """A fake world, an initialised lab, profile `profile` and every file preflight reads, all ready to launch."""
    paths = fixtures.make_world(root, RUNPILOT_LAB=str(Path(root) / "Test Lab"),
                                RUNPILOT_STEAM_DIR=str(Path(root) / "Steam Dir"))
    fixtures.make_saves(paths)
    lab.init(paths)
    set_manifest(paths)
    set_launch_options(paths, None)
    fixtures.put(paths.gameprocess_log, b"[2026-12-09 09:00:00] SSGL: started\r\n")
    for name, data in (("winhttp.dll", b"MZ doorstop"), (".doorstop_version", b"4.3.0"),
                       ("doorstop_config.ini", b"[General]\r\nenabled = false\r\n")):
        fixtures.put(paths.game_dir / name, data)
    prof = profile_dir(paths, profile)
    for name, data in (("winhttp.dll", b"MZ doorstop"), (".doorstop_version", b"4.3.0"),
                       ("doorstop_config.ini", b"[General]\r\nenabled = true\r\n")):
        fixtures.put(prof / name, data)
    fixtures.put(prof / "runpilot.profile.json", b'{"name": "%s", "kind": "mirror", "contaminated": []}'
                 % profile.encode())
    fixtures.put(prof / "BepInEx" / "core" / "BepInEx.Preloader.dll", b"MZ preloader")
    fixtures.put(prof / "BepInEx" / "plugins" / "MMHOOK" / "MMHOOK_RoR2.dll", b"MZ mmhook")
    log = prof / "BepInEx" / "LogOutput.log"
    fixtures.put(log, b"[Info   :   BepInEx] an old boot\r\n")
    os.utime(log, (time.time() - 86400, time.time() - 86400))
    mark_members_ok(paths)
    return paths


def profile_dir(paths, profile="smoke"):
    return paths.lab_root / "profiles" / profile


def set_manifest(paths, state="4", build=BUILD_ID, target=BUILD_ID):
    fixtures.put(paths.appmanifest, (APPMANIFEST % (state, build, target)).encode())


def set_launch_options(paths, options):
    extra = "" if options is None else '\t\t\t\t\t\t"LaunchOptions"\t\t"%s"\n' % options
    fixtures.put(paths.localconfig, (LOCALCONFIG % extra).encode())


def mark_members_ok(paths, build=BUILD_ID):
    sha = hashlib.sha256((paths.repo_root / "plugin" / "RunPilot" / "GameMembers.cs").read_bytes()).hexdigest()
    jsonio.write_atomic(paths.lab_root / "members-ok.json", {"buildId": build, "gameMembersSha": sha})


def game_cmdline(paths, args):
    """The game's own command line when Steam starts it with args."""
    return subprocess.list2cmdline([str(paths.game_exe)] + list(args))


def start_block(asked):
    """hello's start object, as the plugin answers what the session asked for."""
    left = set(boots.SHORTCUTS if asked == "game" else asked["without"] if asked else ())
    if left & {"title", "intro", "splash"}:
        left |= {"intro", "splash"}               # neither goes without the title, nor without the other
    return {"mode": "game" if asked == "game" else "lab", "on": [n for n in boots.SHORTCUTS if n not in left],
            "leftOut": [n for n in boots.SHORTCUTS if n in left], "missing": []}


class GameScript:
    """The fake game's part: after Steam starts it, it rewrites LogOutput.log, writes guard.json and hello.json
    at the given seconds, and exits through LabExit when the fake API is asked to quit."""

    def __init__(self, fake, clock, paths, api=None, profile="smoke", log_at=1.0, log_text="[Info] BepInEx 5.4\r\n",
                 guard_at=2.0, finished=True, hello_at=3.0, hello=None, listener=None, quit_exit_s=0.5):
        self.fake, self.clock, self.paths, self.api, self.profile = fake, clock, paths, api, profile
        self.log_at, self.log_text, self.guard_at, self.finished = log_at, log_text, guard_at, finished
        self.hello_at, self.hello, self.listener, self.quit_exit_s = hello_at, dict(hello or {}), listener, quit_exit_s
        self.proc = self.run_dir = None
        self.done = set()
        self.quit_at = self.gone_at = None
        self.close_s = 0                  # seconds the process stays after its exit record (a busy PC, issue 73)
        self.log_later = None             # (seconds, text): the log is rewritten again, e.g. with HookGenerator's Done.

    def start(self, proc, run_dir):
        self.proc, self.run_dir, self.t0 = proc, Path(run_dir), self.clock.time()
        if self.api is not None:
            self.api.token = jsonio.read(self.run_dir / "run.json")["token"]
        self.clock.add(self.step)

    def once(self, name, at):
        if at is None or name in self.done or self.clock.time() - self.t0 < at:
            return False
        self.done.add(name)
        return True

    def step(self):
        if not self.proc.alive:
            self.clock.remove(self.step)
            return
        if self.once("log", self.log_at):
            log = profile_dir(self.paths, self.profile) / "BepInEx" / "LogOutput.log"
            log.write_text(self.log_text, encoding="utf-8")
            os.utime(log, (self.clock.time(), self.clock.time()))
        if self.log_later is not None and self.once("log_later", self.log_later[0]):
            log = profile_dir(self.paths, self.profile) / "BepInEx" / "LogOutput.log"
            log.write_text(self.log_later[1], encoding="utf-8")
            os.utime(log, (self.clock.time(), self.clock.time()))
        if self.once("guard", self.guard_at):
            record = {"pid": self.proc.pid, "processStart": "x", "guard": "0.2.0", "runId": self.run_dir.name}
            if self.finished:
                record["finished"] = True
            jsonio.write_atomic(self.run_dir / "guard.json", record)
        if self.once("hello", self.hello_at):
            hello = {"protocol": 1, "runId": self.run_dir.name, "pid": self.proc.pid, "armed": True,
                     "ready": True, "why": None, "stage": "title", "port": self.api.port if self.api else 17630,
                     "start": start_block(jsonio.read(self.run_dir / "session.json").get("start"))}
            hello.update(self.hello)
            jsonio.write_atomic(self.run_dir / "hello.json", hello)
            if self.api is not None:
                self.api.hello = dict(hello)
            self.fake.listener[hello["port"]] = self.listener if self.listener is not None else self.proc.pid
        if self.api is not None and self.api.quit_requested and self.quit_at is None:
            self.quit_at = self.clock.time() + self.quit_exit_s
        if self.gone_at is not None:
            if self.clock.time() >= self.gone_at:
                self.proc.alive = False
            return
        if self.quit_at is not None and self.clock.time() >= self.quit_at:
            self.exit("quit-requested")

    def exit(self, reason="quit-requested", code=0):
        jsonio.write_atomic(self.run_dir / "exit.json", {"reason": reason, "code": code, "frame": 10,
                                                         "utc": "2026-12-09T15:00:00.000Z"})
        self.proc.code = code
        if self.close_s:
            self.proc.closing, self.gone_at = True, self.clock.time() + self.close_s
        else:
            self.proc.alive = False


def install_host(test, paths, fake, clock, script=None, watcher=True):
    """Routes Steam starts to a fake game (driven by script) and `rp watch` starts to an in-process watcher
    stepped by the clock; regwatch starts become exited processes."""
    from runpilot import watch

    test.watchers = []

    def on_create(argv, cwd, hidden):
        if os.path.normcase(argv[0]) == os.path.normcase(str(paths.steam_exe)):
            game = fake.spawn(real_procs.GAME_EXE, paths.game_exe, game_cmdline(paths, argv[3:]), ppid=STEAM_PID)
            if script is not None:
                run_dir = Path(argv[argv.index("-logFile") + 1]).parent
                script.start(game, run_dir)
            return fake.spawn("steam.exe", paths.steam_exe, alive=False).pid
        if len(argv) > 4 and argv[3].endswith("rp.py") and argv[4] == "watch":
            if not watcher:
                raise real_procs.ProcError("Win32_Process.Create returned 9 (path not found)")
            run = watch.Run(argv[argv.index("--run-dir") + 1], clock=clock)
            test.watchers.append(run)
            clock.add(run.step)
            return os.getpid()
        return None

    fake.on_create = on_create
    fake.add(FakeProc(STEAM_PID, "steam.exe", paths.steam_exe, created=filetime(clock.time() - 3600)))


class HostTestCase(unittest.TestCase):
    """A ready lab on a fake host: launcher and watch see FakeProcs and FakeClock, registry snapshots are
    faked, profile verify passes, baseline.verify is wrapped so calls can be counted, a new run folder is put on
    self.private instead of through icacls (test_lab does that for real), and the fake game's API runs on a real
    port of 127.0.0.1."""

    profile = "smoke"

    def setUp(self):
        from runpilot import baseline, launcher, profiles, watch
        self.launcher, self.watch = launcher, watch
        self.root = Path(tempfile.mkdtemp(prefix="rp-host-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.P = make_lab(self.root, self.profile)
        self.clock = FakeClock()
        self.fake = FakeProcs(clock=self.clock)
        self.limits = fake_game.patient(self)
        self.api = fake_game.FakeGame("not-yet")
        self.addCleanup(self.api.stop)
        self.reg_values = {}
        self.handles = []
        self.addCleanup(self._stop_keepers)
        for mod in (launcher, watch):
            self._patch(mod, "procs", self.fake)
            self._patch(mod, "clock", self.clock)
        self._patch(baseline, "procs", self.fake)
        self._patch(baseline, "registry_snapshot", self._snapshot)
        self.profile_problems = []
        self._patch(profiles, "verify", lambda paths, name, build_dir=None: (not self.profile_problems,
                                                                               list(self.profile_problems)))
        self.verify = mock.MagicMock(wraps=baseline.verify)
        self._patch(baseline, "verify", self.verify)
        self.private = []                 # the run folders made owner-only, each with what was in it by then
        self._patch(lab, "_owner_only", lambda folder: self.private.append((folder, os.listdir(folder))))
        self.script = GameScript(self.fake, self.clock, self.P, api=self.api, profile=self.profile)
        install_host(self, self.P, self.fake, self.clock, self.script)

    def _patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _snapshot(self, paths, run_dir, key=None):
        record = {"key": "HKCU\\Software\\Hopoo Games, LLC\\Risk of Rain 2", "exists": True, "lastWrite": 1,
                  "values": dict(self.reg_values), "unityKey": None, "unityDeviceId": None}
        jsonio.write_atomic(Path(run_dir) / "registry.json", record)
        return record

    def _stop_keepers(self):
        for handle in self.handles:
            if handle.keeper is not None:
                handle.keeper.stop()

    def tearDown(self):
        self.assertEqual(self.clock.errors, [], "a watcher or the fake game raised")

    def launch(self, **kw):
        handle = self.launcher.launch(self.P, self.profile, reason="test", **kw)
        self.handles.append(handle)
        return handle

    def game_pid(self):
        games = [p.pid for p in self.fake.table.values() if p.exe == real_procs.GAME_EXE]
        return games[-1] if games else None

    def run_dirs(self):
        return sorted((self.P.lab_root / "runs").iterdir())

    def watch_log(self, run_dir):
        path = Path(run_dir) / "watch.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def kinds(self, run_dir):
        return [r["kind"] for r in self.watch_log(run_dir)]

    def new_run(self, label=""):
        """A run folder with run.json and the pre baseline, as launch leaves it before the game starts."""
        from runpilot import baseline, config
        run_dir = lab.new_run(self.P, self.profile, label)
        baseline.capture(self.P, run_dir, "pre")
        jsonio.write_atomic(run_dir / "run.json", {
            "runId": run_dir.name, "profile": self.profile, "reason": "test", "label": label,
            "created": datetime.now().astimezone().isoformat(timespec="milliseconds"), "token": "t" * 43,
            "expect": "ours", "paths": config.to_json(self.P), "doorstopIniSha256": "0" * 64})
        return run_dir

    def ours_args(self, run_dir):
        prof = profile_dir(self.P, self.profile)
        return ["--doorstop-enabled", "true", "--doorstop-target-assembly",
                str(prof / "BepInEx" / "core" / "BepInEx.Preloader.dll"), "--runpilot", str(Path(run_dir) / "session.json"),
                "-logFile", str(Path(run_dir) / "Player.log"), "-screen-fullscreen", "0", "-screen-width", "1280",
                "-screen-height", "720", "-silent-crashes"]

    def add_game(self, pid, args, alive=True):
        return self.fake.add(FakeProc(pid, real_procs.GAME_EXE, self.P.game_exe, game_cmdline(self.P, args),
                                      ppid=STEAM_PID, created=filetime(self.clock.time()), alive=alive))
