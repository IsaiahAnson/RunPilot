r"""rp selftest <profile>: design section 14, items 1-6 (plan Task 15). It launches the game several times on
the given lab profile, so it runs live only (LIVE A, Task 16). Each check prints PASS, FAIL or NOT PROVEN, and
the last line is RESULT selftest pass=N fail=M unproven=K.

Launches: boot (items 1, 3 and 6 in one run; in Risk of Rain 2 it starts a stage and leaves it, so that the game
saves), five fail-dead cases (item 2), three exit paths (item 4) and his PC (item 5). Everything it changes in the
lab profile for a case (extra-members.txt, the throwing patcher, RunPilot.dll renamed away) is put back in a finally
once that case's game has exited.
"""

import collections
import ctypes
import http.client
import json
import os
import re
import shutil
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import baseline, catalog, config, games, jsonio, lab, launcher, procs, rounds, scenario, steps

PASS, FAIL, UNPROVEN = "PASS", "FAIL", "NOT PROVEN"
IDLE_NEEDED_MS = 200_000
IDLE_WAIT_S = 600
UNLOCK_WAIT_S = launcher.QUIET_S + 120
DEAD_WAIT_S = launcher.HOOKGEN_LIMIT_S + 60
BREAK_WAIT_S = 120             # the stop record of a run whose item broke off gets this long
SAVE_WAIT_S = 30               # the game saves within a second of leaving a run; a full PC takes longer
SAVING_RUN = {"survivor": "CommandoBody", "seed": 4242, "stage": "golemplains", "pod": False}
SAVED_PROFILES = "cloud/UserProfiles/*.xml"            # a mod may keep files of its own next to them
MISSING_MEMBER = "method|UnityEngine.CoreModule.dll|UnityEngine.Application|RunPilotSelfTestMissingMember|"
STEAMWORKS_LINE = "Facepunch.Steamworks"


class Rows:
    def __init__(self, say):
        self.say, self.rows = say, []
        self.unread = None                            # the folder of the run whose save check hasn't been read yet

    def begins(self, hook=None):
        """before_start for a launch, with the item's own hook: from here on this run owes a save check. A hook that
        fails ends the launch before there is a game, so nothing is owed then."""
        def before_start(run_dir):
            if hook is not None:
                hook(run_dir)
            self.unread = Path(run_dir)
        return before_start

    def add(self, name, status, detail=""):
        self.rows.append((name, status, detail))
        self.say("%-10s %s%s" % (status, name, " (%s)" % detail if detail else ""))

    def check(self, name, ok, detail=""):
        self.add(name, PASS if ok else FAIL, detail)

    def count(self, status):
        return sum(1 for r in self.rows if r[1] == status)


class IsolationFailed(Exception):
    """No other test may launch once a baseline comparison fails or is missing."""


class Held(launcher.HeldRun):
    """A run is held for his decision (Steam's cloud copy changed). The selftest stops at once and leaves that
    game paused: only rp stop <run> --yes, on his word, ends it (design section 8, stop step 1)."""

    def __init__(self, run_id):
        super().__init__(launcher.held_text(run_id))
        self.run_id = run_id


def run(paths, profile, say, only=None, allow_experimental=False):
    """Runs every item, or with only just the one of that name (boot, fail_dead, exit_paths, his_pc) for a quick
    live recheck. A partial run says so and never returns 0. Returns 3 when a run is held, its own or one that keeps it
    from launching. An experimental game needs allow_experimental, as a launch does."""
    if not paths.spec.is_verified and not allow_experimental:
        say("game %s is experimental (not yet verified by rp selftest); pass --allow-experimental to run its self-test"
            % paths.spec.id)
        return 2
    items = ITEMS
    if only is not None:
        items = tuple(item for item in ITEMS if item.__name__ == only)
        if not items:
            say("no selftest item is named %s; the items are %s" % (only, ", ".join(i.__name__ for i in ITEMS)))
            return 2
    rows, held = Rows(say), False
    for item in items:
        try:
            item(paths, profile, rows)
        except (launcher.HeldRun, IsolationFailed) as e:
            rows.add(item.__name__, FAIL, str(e))
            held = isinstance(e, launcher.HeldRun)
            break
        except Exception as e:                        # a broken item may never have reached its save check
            rows.add(item.__name__, FAIL, "%s: %s" % (type(e).__name__, e))
            _saves_after_a_break(paths, rows, item.__name__)
            break
    passed, failed, unproven = rows.count(PASS), rows.count(FAIL), rows.count(UNPROVEN)
    if only is not None:
        say("RESULT selftest PARTIAL (%s only) pass=%d fail=%d unproven=%d" % (only, passed, failed, unproven))
        return 3 if held else 1
    say("RESULT selftest pass=%d fail=%d unproven=%d" % (passed, failed, unproven))
    return 3 if held else 0 if failed == 0 and unproven == 0 else 1


# ---- helpers -----------------------------------------------------------------------------------------------

def _wait_unlocked(paths):
    deadline = time.monotonic() + UNLOCK_WAIT_S
    while True:
        info = lab.lock_info(paths)
        if info is None or not info.get("alive"):
            return
        held = launcher.held_run(paths)
        if held is not None:                          # its watcher has the lab until he decides
            raise launcher.HeldRun(launcher.held_text(held))
        if time.monotonic() >= deadline:
            raise launcher.LaunchError("the lab stayed locked by run %s" % info.get("runId"))
        time.sleep(2)


def _wait_settled(paths, run_dir):
    """The stop record once the run's watcher let the lab go, which it does after it wrote the check after Steam
    settled; None when that is still to come. Another run may have the lab by then."""
    run_dir = Path(run_dir)
    deadline = time.monotonic() + UNLOCK_WAIT_S
    while True:
        try:
            info = lab.lock_info(paths) or {}
        except lab.LabError:
            info = {"alive": True}                    # no runId: it can't be read just now
        if not info.get("alive") or info.get("runId") not in (None, run_dir.name):
            return launcher._read(run_dir / "stop.json") or {}
        if time.monotonic() >= deadline:
            return None
        time.sleep(2)


def _wait_stop(run_dir, timeout_s=DEAD_WAIT_S):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        stop = launcher._read(Path(run_dir) / "stop.json")
        if isinstance(stop, dict):
            return stop
        time.sleep(0.5)
    return None


def _watch_kinds(run_dir):
    path = Path(run_dir) / "watch.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def _exit_reason(stop):
    ended = (stop or {}).get("exit")
    return ended.get("reason") if isinstance(ended, dict) else ended


def _registry_row(rows, label, registry):
    """The registry row. A game that names no registry key has nothing to compare, which proves nothing (rule 7)."""
    if isinstance(registry, dict) and registry.get("notApplicable") is True:
        rows.add(label, UNPROVEN, "the game names no registry key, so nothing was compared")
    else:
        same = baseline.registry_unchanged(registry)
        rows.check(label, same, "" if same else "; ".join(baseline.registry_lines(registry)))


def _unarmed_ended(stop):
    """Only the guard can prove the game stopped before an unarmed host reached its saves."""
    if not isinstance(stop, dict):
        return False, "%s" % stop
    reason, failure = str(_exit_reason(stop) or ""), str(stop.get("failure") or "")
    ok = reason.startswith("guard:") and reason.endswith(": not armed")
    return ok, reason or failure or "no exit reason and no failure"


def _diff_detail(stop):
    if launcher.still_there(stop):
        return launcher.still_there(stop)
    diff = (stop or {}).get("diff")
    if not isinstance(diff, dict):
        return "no save check"
    if "error" in diff:
        return diff["error"]
    if launcher.unchanged(diff):
        return ""
    lines = baseline.describe(diff).splitlines()      # a heading, then a line for each change
    return "; ".join(line.removeprefix("- ") for line in lines[1:] or lines)


def _check_isolation(rows, label, stop):
    diff = stop.get("diff") if isinstance(stop, dict) else None
    if not isinstance(diff, dict) or not all(isinstance(diff.get(k), list) for k in ("added", "changed", "removed")):
        why = "a part of it is missing" if isinstance(diff, dict) and "error" not in diff else _diff_detail(stop)
        raise IsolationFailed("%s failed, stopping the self-test. No complete save comparison: %s" % (label, why))
    if not launcher.unchanged(diff):
        raise IsolationFailed("%s failed, stopping the self-test. %s" % (label, _diff_detail(stop)))
    rows.add(label, PASS)


def _check_saves(paths, rows, label, run_dir, stop):
    """Reads every save check of a run, or ends the self-test. A run that ended in a failure, as the one without the
    plugin always does, has two: its watcher keeps the lab until Steam has settled, about five minutes, and checks
    again. A launch only prints what that one found, so it is waited for and read here, whatever the first said."""
    rows.unread, first = None, None
    try:
        _check_isolation(rows, label, stop)
    except IsolationFailed as e:
        first = e
    if isinstance(stop, dict) and stop.get("failure") and paths.spec.has_steam:
        if first is not None:
            rows.say(str(first))                      # its row comes after the wait, with what the last check found
        rows.say("waiting for the last save check of run %s (about %d minutes after the game ended)"
                 % (Path(run_dir).name, launcher.QUIET_S // 60))
        label = "%s, checked again after Steam settled" % label
        settled = _wait_settled(paths, run_dir)
        try:
            if settled is None:
                raise IsolationFailed("%s failed, stopping the self-test. %s" % (label, launcher.SETTLE_PENDING))
            _check_isolation(rows, label, {"diff": settled.get("diffAfterSettle")})
        except IsolationFailed as e:
            raise e if first is None else IsolationFailed("%s; %s" % (first, e))
    if first is not None:
        raise first


def _saves_after_a_break(paths, rows, name):
    """An item that broke off left its run's save check unread: a changed save has to be named all the same."""
    run_dir, label = rows.unread, "%s broke off: the saves are unchanged" % name
    if run_dir is None:
        return
    try:
        _check_saves(paths, rows, label, run_dir, _wait_stop(run_dir, BREAK_WAIT_S))
    except Exception as e:
        rows.add(label, FAIL, str(e))


def _ensure_stopped(paths, handle, stop=None):
    """Ends a launched run that a failed check left running, through stop's Steam check (never --yes). stop is
    a result already in hand, which is not stopped again. A held result raises Held and leaves the game paused."""
    if stop is None and handle is not None and not handle.proc.wait(0):
        try:
            stop = launcher.stop(paths, handle)
        except Exception:
            stop = None
    if isinstance(stop, dict) and stop.get("held"):
        raise Held(handle.run_id)


def _start_hang(handle, s):
    """debug.hang for s seconds, answered with its job id at once (wait_ms 0) so the caller can probe the
    game while its main thread is blocked."""
    return handle.client.call("debug.hang", {"s": s}, lease_id=handle.keeper.lease_id, follow=False, wait_ms=0)


def _convar(text, name):
    m = re.search(re.escape(name) + r"""\W*?"?(-?[0-9][0-9.]*)"?""", text or "")
    return m.group(1) if m else None


def _same_number(a, b):
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return False


# ---- item 1 (with 3 and 6): boot, isolation, API ------------------------------------------------------------

def _is_external(paths):
    return paths is not None and paths.spec.connector == "external-watch"


def _probe_call(paths):
    """A lightweight mutating command available on this game for API auth/lease/hang checks."""
    cat = catalog.for_game(paths.game)
    if "console.run" in cat.commands:
        return "console.run", {"line": "echo selftest"}
    return "harness.mark", {"name": "selftest"}


def boot(paths, profile, rows):
    _wait_unlocked(paths)
    handle = launcher.launch(paths, profile, label="selftest-boot", reason="selftest: boot and exit", selftest=True,
                             allow_experimental=True, before_start=rows.begins(), say=rows.say)
    stop, ran = None, False
    spec = paths.spec
    try:
        args = handle.proc.cmdline() or ""
        if "-silent-crashes" in spec.launch.extra_args or spec.has_doorstop:
            rows.check("1 boot: -silent-crashes is in the game's own command line", "-silent-crashes" in args.split())
        if _is_external(paths):
            hello = launcher._read(handle.run_dir / "hello.json") or {}
            rows.check("1 boot: external-watch hello is ready", hello.get("ready") is True
                       and (hello.get("connector") or {}).get("id") == "external-watch")
        else:
            guard = launcher._read(handle.run_dir / "guard.json") or {}
            rows.check("1 boot: guard.json finished in time", guard.get("finished") is True and guard.get("pid") == handle.pid)
            hello = handle.client.hello()
            rows.check("1 boot: hello is armed", hello.get("armed") is True)
            blocked = (hello.get("guard") or {}).get("blockedRegistryWrites")
            rows.check("1 boot: blockedRegistryWrites is recorded", isinstance(blocked, int), "%s" % blocked)
            pins = hello.get("pins") or {}
            cat = catalog.for_game(paths.game)
            if "console.run" in cat.commands:
                for name in ("volume_master", "audio_focused_only"):
                    out = handle.client.call("console.run", {"line": name}, lease_id=handle.keeper.lease_id)
                    text = "\n".join((out or {}).get("lines", []))
                    value = _convar(text, name)
                    rows.check("1 boot: %s reads back as hello's pin" % name, _same_number(value, pins.get(name)),
                               "read %s, pin %s" % (value, pins.get(name)))
            else:
                rows.check("1 boot: audio_volume and vsync_count pins recorded",
                           pins.get("audio_volume") == "0" and pins.get("vsync_count") == "0", "%s" % pins)
            if spec.safety.save_mode == "cloud-redirect":
                test = hello.get("testProfile") or {}
                rows.check("3 isolation: only RunPilot Test loads", test.get("name") == lab.TEST_PROFILE_NAME
                           and test.get("fileSystem") == "lab", "%s" % test)
            elif spec.safety.save_mode == "persist-redirect":
                safety = hello.get("safety") or {}
                rows.check("3 isolation: persistentDataPath redirected to run persist folder",
                           safety.get("persistRedirected") is True, "%s" % safety)
            api(paths, handle, rows)
            if spec.safety.save_mode == "cloud-redirect":
                ran = _run_that_saves(handle, rows)
        stop = launcher.stop(paths, handle)
    finally:
        try:
            _ensure_stopped(paths, handle, stop)
        finally:
            handle.close(release=False)
    _check_saves(paths, rows, "1 boot: every baseline matches", handle.run_dir, stop)
    if not _is_external(paths):
        rows.check("1 boot: exit goes through LabExit", _exit_reason(stop) == "quit-requested", "%s" % _exit_reason(stop))
    key_label = "the Hopoo key" if paths.game == games.DEFAULT_GAME else (spec.safety.registry_key or "the registry key")
    _registry_row(rows, "1 boot: %s matches from outside, LastWriteTime included" % key_label, stop.get("registry"))
    if not _is_external(paths):
        rows.check("3 isolation: no guard kill fired", not str(_exit_reason(stop)).startswith("guard:"))
    if spec.safety.save_mode == "cloud-redirect":
        label = "3 isolation: the test profile's writes land in the run's cloud copy"
        wrote = _written(handle.run_dir, SAVED_PROFILES)
        if wrote or ran:
            rows.check(label, bool(wrote), wrote[0].name if wrote else
                       "no profile was saved there within %d s of leaving a run" % SAVE_WAIT_S)
        else:
            rows.add(label, UNPROVEN, "the game saves when a run is left, and that didn't finish")
    elif spec.safety.save_mode == "persist-redirect":
        wrote = _written(handle.run_dir, "persist/**/*")
        if wrote:
            rows.add("3 isolation: persisted writes land in the run's persist folder", PASS,
                     "%d files (%s)" % (len(wrote), wrote[0].name))
        else:
            rows.add("3 isolation: persisted writes land in the run's persist folder", UNPROVEN,
                     "the game persisted nothing during this run")


def _written(run_dir, pattern):
    """The files of the run that match and were written after it began, so not what the lab had copied there. When the
    run doesn't say when it began, nothing counts."""
    since = launcher._parse_iso((launcher._read(run_dir / "run.json") or {}).get("created"))
    if since is None:
        return []
    return [p for p in run_dir.glob(pattern) if p.is_file() and p.stat().st_mtime > since]


def _run_that_saves(handle, rows):
    """Starts a run and leaves it, and gives the game time to save. It saves the profile whenever a run is left,
    whatever that holds. The wait looks only at the file's time: the game wants the file for itself when it saves.
    Returns whether the run was left."""
    label, runner = "3 isolation: a run starts and ends", steps.Runner(handle)
    try:
        runner.call("run.start", SAVING_RUN, timeout_s=scenario.RUN_START_S)
        runner.call("run.end", timeout_s=rounds.RUN_END_S)
    except (steps.StepFailed, steps.Died) as e:
        rows.add(label, FAIL, str(e))
        return False
    rows.add(label, PASS)
    deadline = time.monotonic() + SAVE_WAIT_S
    while not _written(handle.run_dir, SAVED_PROFILES) and time.monotonic() < deadline:
        time.sleep(0.25)
    return True


def _request(port, token, method, path, body=None, headers=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        hdrs = {"Host": host or "127.0.0.1:%d" % port}
        if token is not None:
            hdrs["Authorization"] = "Bearer " + token
        if body is not None:
            hdrs["Content-Type"] = "application/json; charset=utf-8"
        hdrs.update(headers or {})
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def _standard_headers(headers):
    return (headers.get("cache-control", "").lower() == "no-store" and headers.get("x-content-type-options",
                                                                                 "").lower() == "nosniff"
            and not any(k.startswith("access-control-") for k in headers))


def api(paths, handle, rows):
    port, pid = handle.client.port, handle.pid
    token = (launcher._read(handle.run_dir / "run.json") or {}).get("token")
    lease = handle.keeper.lease_id
    probe_cmd, probe_args = _probe_call(paths)
    call = json.dumps({"command": probe_cmd, "args": probe_args}).encode("utf-8")
    cases = [("wrong token answers 401", _request(port, "x" * 43, "GET", "/v1/health"), 401, True),
             ("an Origin header answers 403", _request(port, token, "GET", "/v1/health",
                                                       headers={"Origin": "http://example.invalid"}), 403, True),
             ("Host: localhost answers 400", _request(port, token, "GET", "/v1/health",
                                                      host="localhost:%d" % port), 400, False),
             ("a call without the lease answers 409", _request(port, token, "POST", "/v1/call", body=call), 409, True),
             ("a body that isn't JSON answers 400", _request(port, token, "POST", "/v1/call", body=b"not json"), 400,
              True),
             ("health answers 200", _request(port, token, "GET", "/v1/health"), 200, True)]
    bad_headers = []
    for name, (status, headers, _data), want, ours in cases:
        rows.check("6 api: %s" % name, status == want, "got %d" % status)
        if ours and not _standard_headers(headers):
            bad_headers.append(name)
    rows.check("6 api: no-store, nosniff and no Access-Control-* on every response", not bad_headers,
               ", ".join(bad_headers) + (" (Mono answers a foreign Host itself)" if not bad_headers else ""))
    rows.check("6 api: the API listener is the game's", procs.listener_pid(port) == pid)
    found = procs.listeners(pid)
    rows.check("6 api: the game listens on 127.0.0.1 only", bool(found) and all(ip == "127.0.0.1" for ip, _ in found),
               ", ".join("%s:%d" % f for f in found))
    _repeated_call(port, token, rows)
    _start_hang(handle, 10)
    time.sleep(4)
    held = json.dumps({"command": probe_cmd, "args": probe_args, "leaseId": lease}).encode("utf-8")
    status, _h, _d = _request(port, token, "POST", "/v1/call", body=held)
    health, _h, _d = _request(port, token, "GET", "/v1/health")
    rows.check("6 api: a call during a hang answers 503 while health answers", status == 503 and health == 200,
               "call %d, health %d" % (status, health))
    bad, _h, _d = _request(port, token, "POST", "/v1/call", body=b"not json")
    rows.check("6 api: a body that isn't JSON answers 400 during a hang too", bad == 400, "got %d" % bad)
    time.sleep(7)
    _frames_while_covered(handle, rows)
    _long_polls(handle, rows)


def _repeated_call(port, token, rows):
    """One call sent twice with the same requestId: the second answer must carry the first one's job."""
    body = json.dumps({"command": "game.status", "args": {},
                       "requestId": "selftest-%d" % time.monotonic_ns()}).encode("utf-8")
    jobs = []
    for _ in range(2):
        status, _h, data = _request(port, token, "POST", "/v1/call", body=body)
        try:
            job = (json.loads(data.decode("utf-8")).get("job") or {}).get("id")
        except (ValueError, AttributeError):
            job = None
        jobs.append((status, job))
    same = jobs[0] == jobs[1] and jobs[0][0] == 200 and jobs[0][1] is not None
    rows.check("6 api: a call sent again with its requestId gets the first call's job", same,
               "%s and %s" % tuple("%s %s" % j for j in jobs))


def _long_polls(handle, rows):
    _events, nxt, _dropped = handle.client.events(after=0, wait_ms=0)
    results, threads = [], []

    def poll():
        t0 = time.monotonic()
        try:
            handle.client.events(after=nxt + 10 ** 6, wait_ms=1000)
            results.append(time.monotonic() - t0)
        except Exception as e:
            results.append(e)

    for _ in range(5):
        t = threading.Thread(target=poll, daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(10)
    ok = len(results) == 5 and all(isinstance(r, float) and r < 5 for r in results)
    rows.check("6 api: 5 concurrent 1 s event long-polls return", ok, ", ".join(
        "%.1f s" % r if isinstance(r, float) else type(r).__name__ for r in results))


# ---- a window over the game, without activating ------------------------------------------------------------

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", _WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR)]


_user32.DefWindowProcW.restype = ctypes.c_ssize_t
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                    wintypes.HINSTANCE, wintypes.LPVOID]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_user32.EnumWindows.argtypes = [_ENUMPROC, wintypes.LPARAM]
_user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]

_WS_POPUP, _WS_EX_TOPMOST, _WS_EX_NOACTIVATE, _WS_EX_TOOLWINDOW = 0x80000000, 0x8, 0x08000000, 0x80
_SW_SHOWNOACTIVATE, _WM_QUIT = 4, 0x12
_PROC = _WNDPROC(lambda h, m, w, l: _user32.DefWindowProcW(h, m, w, l))


def game_window_rect(pid):
    """The rectangle of pid's largest visible top-level window, or None."""
    best = []

    def each(hwnd, _):
        owner = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and _user32.IsWindowVisible(hwnd):
            r = wintypes.RECT()
            if _user32.GetWindowRect(hwnd, ctypes.byref(r)):
                best.append(((r.right - r.left) * (r.bottom - r.top), (r.left, r.top, r.right, r.bottom)))
        return True

    _user32.EnumWindows(_ENUMPROC(each), 0)
    return max(best)[1] if best else None


class Cover:
    """A topmost, no-activate popup over rect, on its own thread with its own message loop."""

    def __init__(self, rect):
        self.rect, self.hwnd, self.tid, self.error = rect, None, None, None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self._thread.start()
        self._ready.wait(5)
        if self.hwnd is None:
            raise OSError(self.error or "the cover window didn't open")
        return self

    def __exit__(self, *exc):
        if self.tid is not None:
            _user32.PostThreadMessageW(self.tid, _WM_QUIT, 0, 0)
        self._thread.join(5)

    def _run(self):
        try:
            self.tid = _kernel32.GetCurrentThreadId()
            inst = _kernel32.GetModuleHandleW(None)
            wc = _WNDCLASSW(lpfnWndProc=_PROC, hInstance=inst, lpszClassName="RunPilotSelfTestCover")
            _user32.RegisterClassW(ctypes.byref(wc))
            left, top, right, bottom = self.rect
            self.hwnd = _user32.CreateWindowExW(_WS_EX_TOPMOST | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW,
                                                "RunPilotSelfTestCover", "RunPilot selftest", _WS_POPUP, left, top,
                                                right - left, bottom - top, None, None, inst, None)
            if not self.hwnd:
                self.error = "CreateWindowExW failed: %d" % ctypes.get_last_error()
                return
            _user32.ShowWindow(self.hwnd, _SW_SHOWNOACTIVATE)
        finally:
            self._ready.set()
        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _user32.DispatchMessageW(ctypes.byref(msg))
        _user32.DestroyWindow(self.hwnd)


def _frames_while_covered(handle, rows):
    name = "6 api: frames advance >= 30 in 2 s while unfocused and covered"
    rect = game_window_rect(handle.pid)
    if rect is None:
        rows.add(name, UNPROVEN, "the game's window wasn't found")
        return
    try:
        with Cover(rect):
            time.sleep(0.5)
            unfocused = procs.foreground_pid() != handle.pid
            f0 = handle.client.health().get("frame")
            time.sleep(2)
            f1 = handle.client.health().get("frame")
    except OSError as e:
        rows.add(name, UNPROVEN, str(e))
        return
    advanced = (f1 - f0) if isinstance(f0, int) and isinstance(f1, int) else None
    rows.check(name, unfocused and advanced is not None and advanced >= 30,
               "%s frames%s" % (advanced, "" if unfocused else ", but the game had the focus"))


# ---- item 2: fail dead -------------------------------------------------------------------------------------

def _fail_dead_verdict(run_dir, stop, patcher_target=None):
    """(status, detail) for "the game ends itself before Steamworks". PASS needs evidence the case ran: the
    watcher attached a game, ended nothing, and the game's Player.log exists without the Steamworks line."""
    if stop is None:
        return FAIL, "no stop.json"
    kinds = [r.get("kind") for r in _watch_kinds(run_dir)]
    if "game_ended" in kinds:
        return FAIL, "the watcher had to end it"
    if "attached" not in kinds:
        return UNPROVEN, "the game never started: %s" % (stop.get("failure") or "no attached record")
    try:
        text = (Path(run_dir) / "Player.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return UNPROVEN, "no Player.log to check"
    if STEAMWORKS_LINE in text:
        return FAIL, "Player.log shows %s" % STEAMWORKS_LINE
    if stop.get("failure"):
        return FAIL, stop["failure"]
    if patcher_target:
        expected = "guard:%s loaded without the guard's patches" % Path(patcher_target).stem
        if _exit_reason(stop) != expected:
            return FAIL, "no missing guard marker for %s" % patcher_target
    return PASS, ""


# The self-test's own edits inside the lab profile. Each passes config.assert_writable first, so a junction
# planted in the profile can't send the write somewhere else. The delete that undoes an edit runs after a
# modded game has had the profile to itself, so it asks again at that moment.

def _plant_member(paths, prof, undo):
    target = prof / "patchers" / "RunPilot" / "extra-members.txt"
    config.assert_writable(paths, target)
    target.write_text(MISSING_MEMBER + "\n", encoding="utf-8")

    def remove():
        config.assert_writable(paths, target)
        target.unlink(missing_ok=True)
    undo.append(remove)


def _plant_patcher(paths, prof, patcher_src, undo):
    target = "RoR2.dll"
    if paths.spec.mod_manager.guard_manifest:
        manifest = jsonio.read(prof / "patchers" / "RunPilot" / "guard-manifest.json")
        targets = manifest.get("targetDlls") or []
        if not targets:
            raise ValueError("the guard names no target for the throwing patcher")
        target = "Assembly-CSharp.dll" if "Assembly-CSharp.dll" in targets else targets[0]
    folder = prof / "patchers" / "RunPilotSelfTest"
    config.assert_writable(paths, folder / patcher_src.name)
    config.assert_writable(paths, folder / "target.txt")
    folder.mkdir(parents=True)

    def remove():
        config.assert_writable(paths, folder / patcher_src.name)
        shutil.rmtree(folder, ignore_errors=True)
    undo.append(remove)
    (folder / "target.txt").write_text(target, encoding="utf-8")
    shutil.copyfile(patcher_src, folder / patcher_src.name)
    return target


def _undo_all(undo):
    """Runs every cleanup; one that fails doesn't stop the rest, and the first failure is raised at the end."""
    failed = None
    for fn in undo:
        try:
            fn()
        except Exception as e:
            failed = failed or e
    if failed is not None:
        raise failed


def _dll_off(paths, dll):
    """Renames the DLL aside and returns its new path."""
    off = dll.with_name(dll.name + ".selftest-off")
    for path in (dll, off):
        config.assert_writable(paths, path)
    os.rename(dll, off)
    return off


def _dll_on(paths, dll):
    off = dll.with_name(dll.name + ".selftest-off")
    for path in (dll, off):
        config.assert_writable(paths, path)
    if off.exists() and not dll.exists():
        os.rename(off, dll)


def fail_dead(paths, profile, rows):
    if _is_external(paths) or not paths.spec.has_doorstop:
        rows.add("2 fail dead: no in-process guard for %s connector" % paths.spec.connector, UNPROVEN,
                 "no Doorstop guard to prove fail-dead")
        return
    prof = launcher.profile_dir(paths, profile) / "BepInEx"
    patcher_src = paths.repo_root / "plugin" / "out" / "RunPilot.SelfTest.dll"

    def stale(run_dir, undo):
        session = jsonio.read(run_dir / "session.json")
        session["created"] = launcher._iso(time.time() - 600)
        config.assert_writable(paths, run_dir / "session.json")
        jsonio.write_atomic(run_dir / "session.json", session)

    def missing_member(run_dir, undo):
        _plant_member(paths, prof, undo)

    def throwing_patcher(run_dir, undo):
        nonlocal patcher_target
        patcher_target = _plant_patcher(paths, prof, patcher_src, undo)

    cases = [("without --runpilot", dict(runpilot=False), None), ("with a stale session", {}, stale),
             ("with the member check failing", {}, missing_member),
             ("with a throwing patcher", {}, throwing_patcher)]
    for name, kw, hook in cases:
        patcher_target = None
        if hook is throwing_patcher and not patcher_src.is_file():
            rows.add("2 fail dead: %s" % name, UNPROVEN, "plugin\\out\\RunPilot.SelfTest.dll isn't built")
            continue
        _wait_unlocked(paths)
        undo = []
        try:
            started = launcher.start(paths, profile, label="selftest-dead", reason="selftest: fail dead %s" % name,
                                     selftest=True, expect="lab", allow_experimental=True,
                                     before_start=rows.begins((lambda d, h=hook: h(d, undo)) if hook else None),
                                     say=rows.say, **kw)
            stop = _wait_stop(started.run_dir)
            started.close()
        finally:
            _undo_all(undo)
        status, detail = _fail_dead_verdict(started.run_dir, stop, patcher_target)
        rows.add("2 fail dead: %s, the game ends itself before Steamworks" % name, status, detail)
        _check_saves(paths, rows, "2 fail dead: %s, the saves are unchanged" % name, started.run_dir, stop)
    plugin_dll = paths.spec.mod_manager.plugin_dll or "RunPilot.dll"
    dll = prof / "plugins" / "RunPilot" / plugin_dll
    _wait_unlocked(paths)

    def rename(run_dir):
        _dll_off(paths, dll)

    try:
        started = launcher.start(paths, profile, label="selftest-unarmed", reason="selftest: %s missing" % plugin_dll,
                                 selftest=True, allow_experimental=True, before_start=rows.begins(rename),
                                 say=rows.say)
        stop = _wait_stop(started.run_dir)
        started.close()
    finally:
        _dll_on(paths, dll)
    if paths.spec.safety.save_mode == "cloud-redirect":
        rows.check("2 fail dead: without %s, exit.json reads guard:LoadUserProfiles: not armed" % plugin_dll,
                   _exit_reason(stop) == "guard:LoadUserProfiles: not armed", "%s" % _exit_reason(stop))
    else:
        ok, detail = _unarmed_ended(stop)
        rows.check("2 fail dead: without %s, the unarmed game is ended" % plugin_dll, ok, detail)
    # Nothing shims the game's cursor writes in this case, and a clip outlives the game: the watcher frees it.
    free, clip = _cursor_free()                       # before the save checks, which take minutes
    rows.check("2 fail dead: without %s, the cursor is free afterwards" % plugin_dll, free, clip)
    _check_saves(paths, rows, "2 fail dead: without %s, the saves are unchanged" % plugin_dll, started.run_dir, stop)


def _cursor_free():
    """(free, detail): whether the cursor clip is the whole virtual screen right now."""
    try:
        clip, full = tuple(procs.clip_rect()), tuple(procs.virtual_screen())
    except procs.ProcError as e:
        return False, "can't read the cursor clip: %s" % e
    return clip == full, "free" if clip == full else "clipped to %s" % (list(clip),)


# ---- item 4: exit paths ------------------------------------------------------------------------------------

def _launch(paths, profile, label, reason, say, **kw):
    _wait_unlocked(paths)
    return launcher.launch(paths, profile, label=label, reason=reason, selftest=True, allow_experimental=True, say=say,
                           **kw)


def _quit(handle):
    """(ok, detail) for a quit that has to work while the game hangs. RunPilot's part ends with exit.json, and that is
    held to 1 s. The process still has to go, but Windows takes its memory back first, for minutes on a full PC."""
    asked, t0 = time.time(), time.monotonic()
    handle.client.quit(handle.keeper.lease_id)
    gone = handle.proc.wait(5000)
    record = launcher._read(handle.run_dir / "exit.json")
    if not gone and isinstance(record, dict):
        gone = handle.proc.wait(launcher.CLOSE_WAIT_S * 1000)
    total = time.monotonic() - t0
    process = "the game was %s after %.2f s" % ("gone" if gone else "still there", total)
    done = launcher._parse_iso(record.get("utc")) if isinstance(record, dict) else None
    if done is None:
        return False, "no exit record; %s" % process
    if record.get("reason") != "quit-requested":
        return False, "the game ended for another reason: %s; %s" % (record.get("reason"), process)
    took = done - asked                               # both by this PC's clock; well below 0 it was set back meanwhile
    return gone and -0.1 < took < 1.0, "RunPilot was done after %.2f s, %s" % (took, process)


def exit_paths(paths, profile, rows):
    if _is_external(paths):
        rows.add("4 exit: no in-process API for external-watch", UNPROVEN,
                 "Tier 0 external-watch has no in-process hang/orphan/AppQuit path")
        return
    handle = _launch(paths, profile, "selftest-quit", "selftest: quit during a hang", before_start=rows.begins(),
                     say=rows.say)
    try:
        _start_hang(handle, 30)
        time.sleep(2)
        quit_ok, quit_detail = _quit(handle)
    finally:
        _ensure_stopped(paths, handle)
        handle.close(release=False)
    stop = _wait_stop(handle.run_dir, 120)
    rows.check("4 exit: /v1/quit during a hang exits in under 1 s", quit_ok, quit_detail)
    _check_saves(paths, rows, "4 exit: quit during a hang leaves the saves unchanged", handle.run_dir, stop)

    handle = _launch(paths, profile, "selftest-orphan", "selftest: orphan exit during a hang",
                     before_start=rows.begins(), say=rows.say, orphan_minutes=0.25)
    try:
        _start_hang(handle, 60)
        handle.keeper.stop(release=False)
        deadline = time.monotonic() + 30
        reason = None
        while time.monotonic() < deadline and reason is None:
            reason = (launcher._read(handle.run_dir / "exit.json") or {}).get("reason")
            time.sleep(0.5)
    finally:
        _ensure_stopped(paths, handle)
    stop = _wait_stop(handle.run_dir, 120)
    rows.check("4 exit: orphanExitMinutes 0.25 during a hang ends with orphan within 30 s", reason == "orphan",
               "%s" % reason)
    _check_saves(paths, rows, "4 exit: orphan exit leaves the saves unchanged", handle.run_dir, stop)

    handle = _launch(paths, profile, "selftest-appquit", "selftest: Application.Quit", before_start=rows.begins(),
                     say=rows.say)
    try:
        try:
            handle.client.call("debug.app_quit", {}, lease_id=handle.keeper.lease_id, timeout_ms=5000, wait_ms=5000)
        except Exception:
            pass                                       # the game may end before it answers
        handle.proc.wait(15000)
    finally:
        _ensure_stopped(paths, handle)
        handle.close(release=False)
    stop = _wait_stop(handle.run_dir, 120)
    rows.check("4 exit: debug.app_quit leaves exit.json quit-intercepted", _exit_reason(stop) == "quit-intercepted",
               "%s" % _exit_reason(stop))
    _check_saves(paths, rows, "4 exit: debug.app_quit leaves the config unchanged", handle.run_dir, stop)


# ---- item 5: his PC ----------------------------------------------------------------------------------------

FOCUS_BACK_MS = 1000
SAMPLE_MS = 100


def focus_row(records, in_front_samples):
    """(ok, detail) for item 5's foreground row, from the watcher's records and the number of 0.1 s samples that
    saw the game tree in front. Unity's new window takes the foreground when it is created, before the plugin
    is up (LIVE A), so "never" can't be had; what is proven is that every time was given back within
    FOCUS_BACK_MS, and that none was counted as his (nobody was at the PC)."""
    stolen = [r for r in records if r.get("kind") == "harness.focus_stolen"]
    back = [r["data"].get("heldMs") for r in records if r.get("kind") == "harness.focus_returned"]
    his = [r for r in records if r.get("kind") == "focus_user"]
    if his:
        return False, "%d focus switch(es) were counted as his, with nobody at the PC" % len(his)
    if not stolen:
        if in_front_samples:
            # the guard's boot focus thread gave it back before the watcher's 0.25 s tick could see it; n
            # samples 0.1 s apart bound the time at (n + 1) * 100 ms.
            bound = (in_front_samples + 1) * SAMPLE_MS
            return bound <= FOCUS_BACK_MS, ("in front in %d of the 0.1 s samples (under %d ms), too short for the "
                                            "watcher to record" % (in_front_samples, bound))
        return True, "never in front"
    if len(back) < len(stolen):
        return False, "in front %d time(s), not given back %d time(s)" % (len(stolen), len(stolen) - len(back))
    worst = max(ms if isinstance(ms, int) else FOCUS_BACK_MS + 1 for ms in back)
    times = "in front %d time%s, given back within %d ms" % (len(stolen), "" if len(stolen) == 1 else "s", worst)
    return worst <= FOCUS_BACK_MS, times


def his_pc(paths, profile, rows):
    name = "5 his PC"
    deadline = time.monotonic() + IDLE_WAIT_S
    while procs.idle_ms() < IDLE_NEEDED_MS and time.monotonic() < deadline:
        time.sleep(5)
    idle = procs.idle_ms()
    if idle < IDLE_NEEDED_MS:
        rows.add(name, UNPROVEN, "idle %d s at launch; it needs 200 s" % (idle // 1000))
        return
    samples, done = [], threading.Event()
    full = tuple(procs.virtual_screen())
    before_free, before = _cursor_free()

    def sample():
        while not done.is_set():
            try:
                samples.append((procs.foreground_pid(), tuple(procs.clip_rect())))
            except procs.ProcError:
                pass
            time.sleep(SAMPLE_MS / 1000)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    handle = stop = watcher_pid = None
    try:
        handle = _launch(paths, profile, "selftest-pc", "selftest: his PC", before_start=rows.begins(), say=rows.say)
        # The lock names the watcher only while the run lives; after the stop it is gone.
        info = lab.lock_info(paths)
        if isinstance(info, dict) and info.get("runId") == handle.run_id:
            watcher_pid = info.get("pid")
        time.sleep(10)
        stop = launcher.stop(paths, handle)
    finally:
        done.set()
        sampler.join(5)
        if handle is not None:
            try:
                _ensure_stopped(paths, handle, stop)
            finally:
                handle.close(release=False)
    tree = {handle.pid}
    run = launcher._read(handle.run_dir / "run.json") or {}
    if isinstance(run.get("regwatch"), dict):
        tree.add(run["regwatch"].get("pid"))
    records = _watch_kinds(handle.run_dir)
    tree |= {r["data"].get("pid") for r in records if r.get("kind") == "child_seen"}
    if watcher_pid is not None:
        tree.add(watcher_pid)
    took = [pid for pid, _clip in samples if pid in tree]
    clipped = [clip for _pid, clip in samples if clip != full]
    detail = "idle %d s at launch; title and exit only until run.start exists; %s" % (
        idle // 1000, "watcher pid %s in the tree" % watcher_pid if watcher_pid is not None
        else "the watcher wasn't found, so it isn't in the tree")
    focus_ok, focus_detail = focus_row(records, len(took))
    rows.check("5 his PC: the game tree never kept the foreground (given back within 1 s)", focus_ok,
               "%s; %s" % (focus_detail, detail))
    seen = collections.Counter(clipped).most_common(3)
    clip_detail = detail + "".join("; clipped to %s in %d of %d samples" % (list(c), n, len(samples)) for c, n in seen)
    if not before_free:
        clip_detail += "; before the launch it was already %s" % before
    rows.check("5 his PC: the cursor clip stayed the virtual screen", not clipped, clip_detail)
    free, after = _cursor_free()
    rows.check("5 his PC: the cursor is free after the exit", free, after)
    _check_saves(paths, rows, "5 his PC: the saves are unchanged", handle.run_dir, stop)


ITEMS = (boot, fail_dead, exit_paths, his_pc)
