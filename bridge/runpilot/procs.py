"""The bridge's only door to PowerShell, to starting processes outside the package, and to ending one.

- run_ps() runs a PowerShell script. Every string in a script goes in through ps_quote(). Inside stay_open(),
  wmi_create()'s scripts share one PowerShell.
- wmi_create() starts a process through WMI from structured arguments; it is the only place that builds a
  command line.
- open_process() gives a ProcHandle. Reads go through the handle, so the pid can't be reused under it, and
  terminate() ends the process only after re-checking it is the one recorded in an Expect.
- snapshot(), listener_pid() and the desktop queries are plain Win32 calls, cheap enough for a 250 ms loop.
"""

import base64
import contextlib
import ctypes
import json
import os
import queue
import re
import secrets
import socket
import struct
import subprocess
import threading
import time
from collections import namedtuple
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Optional


class ProcError(Exception):
    """A PowerShell, WMI or process step failed, or a process isn't the one expected."""


class ProcMismatch(ProcError):
    """The process could be read, and it isn't the one expected."""


ProcEntry = namedtuple("ProcEntry", "pid ppid exe")

STEAM_EXE = "steam.exe"
# A process being torn down can't be read for up to about a second while wait(0) still says it runs.
EXITING_WAIT_MS = 2000
GAME_EXE = "Risk of Rain 2.exe"


# ---- PowerShell -------------------------------------------------------------------------------------

# PowerShell ends a single-quoted string at any of these, and reads each one doubled as one literal quote.
_SINGLE_QUOTES = "'\u2018\u2019\u201a\u201b"
_MAX_ENCODED = 30000   # the whole command line must stay under 32767 characters

_PRELUDE = (
    "$ErrorActionPreference = 'Stop'\n"
    "$ProgressPreference = 'SilentlyContinue'\n"
    "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false\n"
)


def ps_quote(s):
    """s as a PowerShell single-quoted literal: nothing in it expands."""
    if not isinstance(s, str):
        raise TypeError("ps_quote takes a str, not %s" % type(s).__name__)
    if "\x00" in s:
        raise ValueError("a NUL can't travel in a PowerShell string")
    return "'" + "".join(c + c if c in _SINGLE_QUOTES else c for c in s) + "'"


def _encode(script):
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _powershell():
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    exe = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return exe if os.path.isfile(exe) else "powershell.exe"


def _text(raw):
    s = raw.decode("utf-8", errors="replace")
    return s[1:] if s.startswith("\ufeff") else s


def run_ps(script, timeout=60):
    """Run script in Windows PowerShell and return its output (UTF-8, LF, trailing newlines dropped).

    Raises ProcError when the script fails or runs past timeout seconds.
    """
    if not isinstance(script, str):
        raise TypeError("run_ps takes a str")
    if "\x00" in script:
        raise ValueError("a NUL can't travel in a PowerShell script")
    wrapped = _PRELUDE + "try {\n" + script + "\n} catch {\n[Console]::Error.WriteLine($_.Exception.Message)\nexit 1\n}\n"
    encoded = _encode(wrapped)
    if len(encoded) > _MAX_ENCODED:
        raise ValueError("the PowerShell script is too long for one command line")
    argv = [_powershell(), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise ProcError("PowerShell took longer than %s s" % timeout) from None
    out = _text(done.stdout).replace("\r\n", "\n")
    if done.returncode != 0:
        why = _text(done.stderr).strip() or out.strip() or "no message"
        raise ProcError("PowerShell failed (exit %d): %s" % (done.returncode, why[:2000]))
    return out.rstrip("\n")


# One line in, one line out: "<mark> <script>" and "<mark><+ or -><output or message>", both parts in base64. The
# script gets a scope of its own. The query loads what wmi_create needs while nothing waits for it yet.
_LOOP = _PRELUDE + r'''
try { $null = Get-CimInstance -ClassName Win32_Process -Filter 'ProcessId = 4' -Property Name } catch { }
while ($null -ne ($line = [Console]::In.ReadLine())) {
    $mark, $code = $line.Split(' ')
    try {
        $said = @(& ([scriptblock]::Create([Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($code))))) -join "`n"
        $mark += '+'
    } catch {
        $said = $_.Exception.Message
        $mark += '-'
    }
    [Console]::Out.WriteLine($mark + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($said)))
}
'''


class _Shell:
    """A PowerShell that stays open and runs one script after another."""

    def __init__(self):
        self._ps = subprocess.Popen([_powershell(), "-NoProfile", "-NonInteractive", "-EncodedCommand", _encode(_LOOP)],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        self._lines = queue.SimpleQueue()
        self._reader = threading.Thread(target=self._read, name="runpilot-powershell", daemon=True)
        self._reader.start()

    def _read(self):
        for line in self._ps.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def ask(self, script, timeout):
        """The script's output, or None when the PowerShell was gone and nothing of the script has run."""
        mark = secrets.token_hex(8)
        try:
            self._ps.stdin.write(("%s %s\n" % (mark, _encode(script))).encode("ascii"))
            self._ps.stdin.flush()
        except (OSError, ValueError):      # the line's end never got there, so the script didn't start
            return None
        deadline = time.monotonic() + timeout
        while True:
            try:
                line = self._lines.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                self.close()
                raise ProcError("PowerShell took longer than %s s" % timeout) from None
            if line is None:
                self.close()
                raise ProcError("PowerShell ended before it answered")
            line = line.decode("ascii", errors="replace").strip()
            if line.startswith(mark):      # anything else is something the script printed by itself
                break
        said = _text(base64.b64decode(line[len(mark) + 1:])).replace("\r\n", "\n")
        if line[len(mark)] != "+":
            raise ProcError("PowerShell failed: %s" % (said.strip()[:2000] or "no message"))
        return said.rstrip("\n")

    def close(self):
        self._ps.kill()
        self._ps.wait()
        self._reader.join(5)
        for pipe in (self._ps.stdin, self._ps.stdout):
            with contextlib.suppress(OSError):
                pipe.close()


_own = threading.local()


@contextlib.contextmanager
def stay_open():
    """Inside this block wmi_create's scripts go to one PowerShell that stays open. Starting one takes about 1 s, and
    3 to 4 s on a busy PC. This one starts at once and on the side, so it is up by the time the first script comes.
    It serves the thread that opened it and ends with the block."""
    if getattr(_own, "shell", None) is not None:
        yield
        return
    try:
        _own.shell = _Shell()
    except OSError:
        _own.shell = None
    try:
        yield
    finally:
        shell, _own.shell = _own.shell, None
        if shell is not None:
            shell.close()


def _ask(script, timeout=60):
    """run_ps in this thread's open PowerShell, or in one of its own when there is none. A script that may have run
    is never sent a second time: it may have started the game."""
    shell = getattr(_own, "shell", None)
    out = shell.ask(script, timeout) if shell is not None else None
    return out if out is not None else run_ps(script, timeout)


# ---- WMI process creation ---------------------------------------------------------------------------

_WMI_CODES = {2: "access denied", 3: "insufficient privilege", 8: "unknown failure", 9: "path not found",
              21: "invalid parameter"}


def wmi_create(argv, cwd, hidden=True):
    """Start argv (a list of strings) in folder cwd through WMI Win32_Process.Create and return its pid.

    The process starts outside this one's job and console. hidden=True gives it a hidden window.
    """
    if not isinstance(argv, (list, tuple)):
        raise TypeError("argv must be a list of strings")
    if not argv:
        raise ValueError("argv is empty")
    parts = []
    for arg in argv:
        arg = os.fspath(arg) if isinstance(arg, os.PathLike) else arg
        if not isinstance(arg, str):
            raise TypeError("argv holds a %s, not a string" % type(arg).__name__)
        if "\x00" in arg:
            raise ValueError("argv holds a NUL")
        parts.append(arg)
    cwd = os.fspath(cwd) if isinstance(cwd, os.PathLike) else cwd
    if not isinstance(cwd, str):
        raise TypeError("cwd must be a string")
    if not cwd or "\x00" in cwd or not PureWindowsPath(cwd).is_absolute():
        raise ValueError("cwd must be an absolute folder")

    arguments = "CommandLine = %s; CurrentDirectory = %s" % (ps_quote(subprocess.list2cmdline(parts)), ps_quote(cwd))
    lines = []
    if hidden:
        lines.append("$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ ShowWindow = [uint16]0 }")
        arguments += "; ProcessStartupInformation = $si"
    lines.append("$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ %s }" % arguments)
    lines.append("ConvertTo-Json -Compress -InputObject @{ ReturnValue = [int]$r.ReturnValue; ProcessId = [int]$r.ProcessId }")
    out = _ask("\n".join(lines))
    try:
        reply = json.loads(out)
    except ValueError:
        raise ProcError("WMI gave no readable answer") from None
    if not isinstance(reply, dict):
        raise ProcError("WMI gave no readable answer")
    code, pid = reply.get("ReturnValue"), reply.get("ProcessId")
    if code != 0:
        why = _WMI_CODES.get(code, "see the WMI docs") if isinstance(code, int) else "no code"
        raise ProcError("Win32_Process.Create returned %s (%s)" % (code, why))
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise ProcError("Win32_Process.Create returned no process id")
    return pid


# ---- Win32 ------------------------------------------------------------------------------------------

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_ntdll = ctypes.WinDLL("ntdll")
_iphlp = ctypes.WinDLL("iphlpapi")
_adv = ctypes.WinDLL("advapi32", use_last_error=True)

PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
_ACCESS = PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
_QUERY_ACCESS = SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_TH32CS_SNAPPROCESS = 0x2
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_PROCESS_BASIC_INFORMATION = 0
_PROCESS_COMMAND_LINE_INFORMATION = 60
_AF_INET = 2
_AF_INET6 = 23
_TCP_TABLE_OWNER_PID_LISTENER = 3
_ERROR_INSUFFICIENT_BUFFER = 122
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000


class _FILETIME(ctypes.Structure):
    _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


class _PROCESS_BASIC_INFORMATION_T(ctypes.Structure):
    _fields_ = [("ExitStatus", ctypes.c_long), ("PebBaseAddress", ctypes.c_void_p),
                ("AffinityMask", ctypes.c_size_t), ("BasePriority", ctypes.c_long),
                ("UniqueProcessId", ctypes.c_size_t), ("InheritedFromUniqueProcessId", ctypes.c_size_t)]


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort), ("Buffer", ctypes.c_void_p)]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class _PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [(name, ctypes.c_uint64) for name in (
        "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
        "ullAvailExtendedVirtual")]


def _proto(dll, name, restype, argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = argtypes


_proto(_k32, "OpenProcess", wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD])
_proto(_k32, "CloseHandle", wintypes.BOOL, [wintypes.HANDLE])
_proto(_k32, "WaitForSingleObject", wintypes.DWORD, [wintypes.HANDLE, wintypes.DWORD])
_proto(_k32, "GetExitCodeProcess", wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)])
_proto(_k32, "TerminateProcess", wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT])
_proto(_k32, "GetProcessTimes", wintypes.BOOL, [wintypes.HANDLE] + [ctypes.POINTER(_FILETIME)] * 4)
_proto(_k32, "QueryFullProcessImageNameW", wintypes.BOOL,
       [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)])
_proto(_k32, "CreateToolhelp32Snapshot", wintypes.HANDLE, [wintypes.DWORD, wintypes.DWORD])
_proto(_k32, "Process32FirstW", wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)])
_proto(_k32, "Process32NextW", wintypes.BOOL, [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)])
_proto(_k32, "GetTickCount", wintypes.DWORD, [])
_proto(_k32, "K32GetProcessMemoryInfo", wintypes.BOOL,
       [wintypes.HANDLE, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS_EX), wintypes.DWORD])
_proto(_k32, "GlobalMemoryStatusEx", wintypes.BOOL, [ctypes.POINTER(_MEMORYSTATUSEX)])
_proto(_k32, "GetCurrentProcess", wintypes.HANDLE, [])
_proto(_k32, "GetSystemTimes", wintypes.BOOL, [ctypes.POINTER(_FILETIME)] * 3)
_proto(_k32, "LocalFree", ctypes.c_void_p, [ctypes.c_void_p])
_proto(_adv, "OpenProcessToken", wintypes.BOOL, [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)])
_proto(_adv, "GetTokenInformation", wintypes.BOOL,
       [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)])
_proto(_adv, "ConvertSidToStringSidW", wintypes.BOOL, [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)])
_proto(_adv, "ConvertStringSecurityDescriptorToSecurityDescriptorW", wintypes.BOOL,
       [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p])
_proto(_adv, "GetSecurityDescriptorDacl", wintypes.BOOL,
       [ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)])
_proto(_adv, "SetNamedSecurityInfoW", wintypes.DWORD,
       [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p])
_proto(_ntdll, "NtQueryInformationProcess", ctypes.c_long,
       [wintypes.HANDLE, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)])
_proto(_iphlp, "GetExtendedTcpTable", wintypes.DWORD,
       [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG, ctypes.c_int, wintypes.ULONG])
_proto(_u32, "GetForegroundWindow", wintypes.HWND, [])
_proto(_u32, "GetWindowThreadProcessId", wintypes.DWORD, [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)])
_proto(_u32, "GetClipCursor", wintypes.BOOL, [ctypes.POINTER(wintypes.RECT)])
_proto(_u32, "ClipCursor", wintypes.BOOL, [ctypes.POINTER(wintypes.RECT)])
_proto(_u32, "GetClientRect", wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)])
_proto(_u32, "ClientToScreen", wintypes.BOOL, [wintypes.HWND, ctypes.POINTER(wintypes.POINT)])
_proto(_u32, "IsWindowVisible", wintypes.BOOL, [wintypes.HWND])
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_proto(_u32, "EnumWindows", wintypes.BOOL, [_WNDENUMPROC, wintypes.LPARAM])
_proto(_u32, "GetSystemMetrics", ctypes.c_int, [ctypes.c_int])
_proto(_u32, "GetLastInputInfo", wintypes.BOOL, [ctypes.POINTER(_LASTINPUTINFO)])
_proto(_u32, "ShowWindowAsync", wintypes.BOOL, [wintypes.HWND, ctypes.c_int])
_proto(_u32, "IsWindow", wintypes.BOOL, [wintypes.HWND])
_proto(_k32, "SetThreadExecutionState", wintypes.DWORD, [wintypes.DWORD])
_shell32 = ctypes.WinDLL("shell32")
_proto(_shell32, "SHQueryUserNotificationState", ctypes.c_long, [ctypes.POINTER(ctypes.c_int)])
try:
    _proto(_u32, "SetThreadDpiAwarenessContext", ctypes.c_void_p, [ctypes.c_void_p])
    _HAS_DPI_CONTEXT = True
except AttributeError:   # before Windows 10 1607
    _HAS_DPI_CONTEXT = False


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _win_error(what):
    return ProcError("%s (Windows error %d)" % (what, ctypes.get_last_error()))


# ---- process handles --------------------------------------------------------------------------------

# Run ids look like 20261209-060100-<profile>[-<label>], so one run's id can be the start of another's.
# A match must not touch another run-id character on either side.
_RUN_ID_CHAR = "A-Za-z0-9_-"


def _has_run_id(cmdline, run_id):
    pattern = "(?<![%s])%s(?![%s])" % (_RUN_ID_CHAR, re.escape(run_id), _RUN_ID_CHAR)
    return re.search(pattern, cmdline) is not None


@dataclass(frozen=True)
class Expect:
    """Who a process was when it was first opened or classified: its image path, its creation time
    (FILETIME ticks) and, when known, the run id in its command line or its parent's pid."""

    image: str
    created: int
    run_id: Optional[str] = None
    parent_pid: Optional[int] = None

    def __post_init__(self):
        if not isinstance(self.image, str) or not self.image:
            raise ValueError("an Expect needs the image path")
        if not _is_int(self.created) or self.created <= 0:
            raise ValueError("an Expect needs the creation time")
        if self.run_id is not None and (not isinstance(self.run_id, str) or not self.run_id):
            raise ValueError("an Expect's run id must be a non-empty string")
        if self.parent_pid is not None and (not _is_int(self.parent_pid) or self.parent_pid <= 0):
            raise ValueError("an Expect's parent pid must be a positive int")


def _nt_cmdline(handle):
    need = ctypes.c_ulong(0)
    _ntdll.NtQueryInformationProcess(handle, _PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(need))
    if not need.value:
        raise OSError("NtQueryInformationProcess gave no size for the command line")
    buf = ctypes.create_string_buffer(need.value)
    status = _ntdll.NtQueryInformationProcess(handle, _PROCESS_COMMAND_LINE_INFORMATION, buf, need.value,
                                              ctypes.byref(need))
    if status < 0:
        raise OSError("NtQueryInformationProcess failed: 0x%08X" % (status & 0xFFFFFFFF))
    text = _UNICODE_STRING.from_buffer(buf)
    if not text.Buffer or not text.Length:
        return ""
    return ctypes.wstring_at(text.Buffer, text.Length // 2)


class ProcHandle:
    """An open handle to one process: PROCESS_TERMINATE, SYNCHRONIZE and PROCESS_QUERY_LIMITED_INFORMATION."""

    def __init__(self, pid, handle):
        self.pid = pid
        self._h = handle

    def __repr__(self):
        return "ProcHandle(pid=%d%s)" % (self.pid, "" if self._h else ", closed")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        with contextlib.suppress(Exception):
            self.close()

    def close(self):
        handle, self._h = self._h, None
        if handle:
            _k32.CloseHandle(handle)

    def _live(self):
        if not self._h:
            raise ProcError("the handle to process %d is closed" % self.pid)
        return self._h

    def image_path(self):
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if not _k32.QueryFullProcessImageNameW(self._live(), 0, buf, ctypes.byref(size)):
            raise _win_error("can't read the image path of process %d" % self.pid)
        return buf.value

    def created(self):
        times = [_FILETIME() for _ in range(4)]
        if not _k32.GetProcessTimes(self._live(), *[ctypes.byref(t) for t in times]):
            raise _win_error("can't read the start time of process %d" % self.pid)
        return (times[0].hi << 32) | times[0].lo

    def parent_pid(self):
        info = _PROCESS_BASIC_INFORMATION_T()
        status = _ntdll.NtQueryInformationProcess(self._live(), _PROCESS_BASIC_INFORMATION, ctypes.byref(info),
                                                  ctypes.sizeof(info), None)
        if status < 0:
            raise ProcError("can't read the parent of process %d: 0x%08X" % (self.pid, status & 0xFFFFFFFF))
        return int(info.InheritedFromUniqueProcessId)

    def cmdline(self):
        handle = self._live()
        try:
            return _nt_cmdline(handle)
        except OSError:
            pass
        # The handle stays open, so this pid still names the same process while CIM looks it up.
        out = run_ps("(Get-CimInstance -ClassName Win32_Process -Filter 'ProcessId = %d').CommandLine" % self.pid)
        if not out:
            raise ProcError("can't read the command line of process %d" % self.pid)
        return out

    def private_mb(self):
        """The memory the process holds for itself, in MB."""
        info = _PROCESS_MEMORY_COUNTERS_EX()
        info.cb = ctypes.sizeof(info)
        if not _k32.K32GetProcessMemoryInfo(self._live(), ctypes.byref(info), info.cb):
            raise _win_error("can't read the memory of process %d" % self.pid)
        return int(info.PrivateUsage >> 20)

    def wait(self, ms):
        """True once the process has exited, False if it still runs after ms milliseconds."""
        if not _is_int(ms) or not 0 <= ms <= 0xFFFFFFFE:
            raise ValueError("wait takes milliseconds as an int")
        result = _k32.WaitForSingleObject(self._live(), ms)
        if result == _WAIT_OBJECT_0:
            return True
        if result == _WAIT_TIMEOUT:
            return False
        raise _win_error("waiting on process %d failed" % self.pid)

    def exit_code(self):
        """The exit code, or None while the process runs."""
        if not self.wait(0):
            return None
        code = wintypes.DWORD()
        if not _k32.GetExitCodeProcess(self._live(), ctypes.byref(code)):
            raise _win_error("can't read the exit code of process %d" % self.pid)
        return code.value

    def expect(self, run_id=None, parent_pid=None):
        """Record who this process is now, for a later terminate(). Checks run_id and parent_pid first."""
        recorded = Expect(self.image_path(), self.created(), run_id=run_id, parent_pid=parent_pid)
        self._check(recorded)
        return recorded

    def _check(self, expect):
        if os.path.normcase(self.image_path()) != os.path.normcase(expect.image):
            raise ProcMismatch("process %d runs another program than the one recorded" % self.pid)
        if self.created() != expect.created:
            raise ProcMismatch("process %d started at another time than the one recorded: its pid was reused" % self.pid)
        if expect.run_id is not None and not _has_run_id(self.cmdline(), expect.run_id):
            raise ProcMismatch("process %d doesn't carry run %s" % (self.pid, expect.run_id))
        if expect.parent_pid is not None and self.parent_pid() != expect.parent_pid:
            raise ProcMismatch("process %d has another parent than the one recorded" % self.pid)

    def terminate(self, expect, code=1):
        """End the process if it is still the one in expect. True if it ended it, False if it had already
        exited. Any mismatch raises ProcError and leaves the process running."""
        if not isinstance(expect, Expect):
            raise TypeError("terminate needs the procs.Expect recorded for this process")
        if not _is_int(code) or not 0 <= code <= 0xFFFFFFFF:
            raise ValueError("the exit code must be a 32-bit unsigned int")
        handle = self._live()
        if self.wait(0):
            return False
        try:
            self._check(expect)
        except ProcError as e:
            # Mid-exit, its details can't be read (or read empty) while wait(0) still says it runs: that's gone.
            if self.wait(0 if isinstance(e, ProcMismatch) else EXITING_WAIT_MS):
                return False
            raise
        if not _k32.TerminateProcess(handle, code):
            error = _win_error("can't end process %d" % self.pid)
            if self.wait(0):
                return False
            raise error
        return True


def open_process(pid):
    """A ProcHandle for pid, or None when no process has that pid or it can't be opened."""
    if not _is_int(pid) or not 0 < pid <= 0xFFFFFFFF:
        raise ValueError("not a process id: %r" % (pid,))
    handle = _k32.OpenProcess(_ACCESS, False, pid)
    return ProcHandle(pid, handle) if handle else None


def is_running(pid, created):
    """True while a process with this pid and this creation time (FILETIME ticks) still runs.

    It opens the process for waiting and querying only, the access a normal process also gets to an
    elevated one, so it sees processes this user may not end. False when none matches."""
    if not _is_int(pid) or not 0 < pid <= 0xFFFFFFFF:
        raise ValueError("not a process id: %r" % (pid,))
    if not _is_int(created) or created <= 0:
        raise ValueError("not a process creation time: %r" % (created,))
    handle = _k32.OpenProcess(_QUERY_ACCESS, False, pid)
    if not handle:
        return False
    with ProcHandle(pid, handle) as proc:
        return not proc.wait(0) and proc.created() == created


def snapshot():
    """Every process now: ProcEntry(pid, ppid, exe), exe being the file name only."""
    snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE:
        raise _win_error("can't list processes")
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        found = []
        more = _k32.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            found.append(ProcEntry(entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile))
            more = _k32.Process32NextW(snap, ctypes.byref(entry))
        return found
    finally:
        _k32.CloseHandle(snap)


def _running(exe):
    exe = exe.lower()
    return any(p.exe.lower() == exe for p in snapshot())


def steam_running():
    return _running(STEAM_EXE)


def game_running():
    return _running(GAME_EXE)


# ---- network and desktop ----------------------------------------------------------------------------

def _tcp_listeners():
    size = wintypes.DWORD(16384)
    for _ in range(8):
        buf = ctypes.create_string_buffer(size.value)
        result = _iphlp.GetExtendedTcpTable(buf, ctypes.byref(size), False, _AF_INET,
                                            _TCP_TABLE_OWNER_PID_LISTENER, 0)
        if result == 0:
            break
        if result != _ERROR_INSUFFICIENT_BUFFER:
            raise ProcError("can't read the TCP table (error %d)" % result)
    else:
        raise ProcError("the TCP table kept growing while it was read")
    count = struct.unpack_from("<I", buf, 0)[0]
    rows = []
    for i in range(count):
        _state, addr, port, _raddr, _rport, pid = struct.unpack_from("<6I", buf, 4 + 24 * i)
        rows.append((socket.inet_ntoa(struct.pack("<I", addr)), socket.ntohs(port & 0xFFFF), pid))
    return rows


def _pick_listener(rows, port):
    for addr, row_port, pid in rows:
        if addr == "127.0.0.1" and row_port == port:
            return pid
    return None


def listener_pid(port):
    """The pid listening on 127.0.0.1:port, or None. Listeners on other addresses don't count."""
    if not _is_int(port) or not 0 < port < 65536:
        raise ValueError("not a TCP port: %r" % (port,))
    return _pick_listener(_tcp_listeners(), port)


def _tcp6_listeners():
    size = wintypes.DWORD(16384)
    for _ in range(8):
        buf = ctypes.create_string_buffer(size.value)
        result = _iphlp.GetExtendedTcpTable(buf, ctypes.byref(size), False, _AF_INET6,
                                            _TCP_TABLE_OWNER_PID_LISTENER, 0)
        if result == 0:
            break
        if result != _ERROR_INSUFFICIENT_BUFFER:
            raise ProcError("can't read the TCP6 table (error %d)" % result)
    else:
        raise ProcError("the TCP6 table kept growing while it was read")
    count = struct.unpack_from("<I", buf, 0)[0]
    rows = []
    for i in range(count):   # MIB_TCP6ROW_OWNER_PID: local addr[16], scope, port, remote addr[16], scope, port, state, pid
        off = 4 + 56 * i
        addr = bytes(buf[off:off + 16])
        port = struct.unpack_from("<I", buf, off + 20)[0]
        pid = struct.unpack_from("<I", buf, off + 52)[0]
        rows.append((socket.inet_ntop(socket.AF_INET6, addr), socket.ntohs(port & 0xFFFF), pid))
    return rows


def listeners(pid):
    """Every TCP listener pid owns, IPv4 and IPv6, as (address, port)."""
    if not _is_int(pid) or not 0 < pid <= 0xFFFFFFFF:
        raise ValueError("not a process id: %r" % (pid,))
    return sorted((addr, port) for addr, port, owner in _tcp_listeners() + _tcp6_listeners() if owner == pid)


def foreground_hwnd():
    """The foreground window's handle, or 0 when there is none."""
    return _u32.GetForegroundWindow() or 0


def window_pid(hwnd):
    """The pid owning window hwnd, or 0."""
    if not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


_SW_MINIMIZE = 6
_SW_SHOWNOACTIVATE = 4


def demote_window(hwnd):
    """Takes the foreground from hwnd without closing or hiding it: minimize, then show it again without
    activating it, so the window keeps rendering and the next window in z-order gets the foreground."""
    if not hwnd or not _u32.IsWindow(hwnd):
        return False
    _u32.ShowWindowAsync(hwnd, _SW_MINIMIZE)
    _u32.ShowWindowAsync(hwnd, _SW_SHOWNOACTIVATE)
    return True


# SHQueryUserNotificationState: 2 busy (a full-screen app), 3 a Direct3D full-screen game, 4 presentation mode


def notification_state():
    """The shell's user notification state (QUNS_*), or 0 when it can't be read."""
    state = ctypes.c_int(0)
    if _shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
        return 0
    return state.value


_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def keep_awake(on=True):
    """Keeps the PC from sleeping while this thread asks (ES_CONTINUOUS | ES_SYSTEM_REQUIRED); on=False ends it."""
    flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if on else 0)
    return _k32.SetThreadExecutionState(flags) != 0


def foreground_pid():
    """The pid owning the foreground window, or 0 when there is none."""
    hwnd = _u32.GetForegroundWindow()
    if not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


@contextlib.contextmanager
def _physical_pixels():
    # Per-monitor DPI awareness (v2) for this thread only, so screen rects come back in physical pixels
    # on every monitor and can be compared with each other.
    previous = _u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4)) if _HAS_DPI_CONTEXT else None
    try:
        yield
    finally:
        if previous:
            _u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous))


def clip_rect():
    """The rectangle the cursor is confined to, as (left, top, right, bottom); the virtual screen when free."""
    rect = wintypes.RECT()
    with _physical_pixels():
        ok = _u32.GetClipCursor(ctypes.byref(rect))
    if not ok:
        raise _win_error("can't read the cursor clip")
    return (rect.left, rect.top, rect.right, rect.bottom)


def virtual_screen():
    """The rectangle spanning every monitor, as (left, top, right, bottom)."""
    with _physical_pixels():
        x, y = _u32.GetSystemMetrics(76), _u32.GetSystemMetrics(77)
        w, h = _u32.GetSystemMetrics(78), _u32.GetSystemMetrics(79)
    return (x, y, x + w, y + h)


def client_rects(pids):
    """The client rectangle, in screen pixels, of every visible top-level window the pids own, as
    (left, top, right, bottom). A minimized window has no client area and is left out."""
    pids, found = set(pids), []

    def each(hwnd, _lparam):
        if _u32.IsWindowVisible(hwnd) and window_pid(hwnd) in pids:
            rect, origin = wintypes.RECT(), wintypes.POINT(0, 0)
            if (_u32.GetClientRect(hwnd, ctypes.byref(rect)) and rect.right > 0 and rect.bottom > 0
                    and _u32.ClientToScreen(hwnd, ctypes.byref(origin))):
                found.append((origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom))
        return True

    callback = _WNDENUMPROC(each)
    with _physical_pixels():
        _u32.EnumWindows(callback, 0)
    return found


def release_clip():
    """Frees the cursor (ClipCursor(NULL)). True when Windows took it."""
    return bool(_u32.ClipCursor(None))


def idle_ms():
    """Milliseconds since the last keyboard or mouse input in this session."""
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not _u32.GetLastInputInfo(ctypes.byref(info)):
        raise _win_error("can't read the last input time")
    return (_k32.GetTickCount() - info.dwTime) & 0xFFFFFFFF


def free_mb():
    """The memory this PC has free, in MB."""
    info = _MEMORYSTATUSEX()
    info.dwLength = ctypes.sizeof(info)
    if not _k32.GlobalMemoryStatusEx(ctypes.byref(info)):
        raise _win_error("can't read how much memory is free")
    return int(info.ullAvailPhys >> 20)


def pc_times():
    """(idle, all) processor seconds of this PC since it started, over every core. Two readings tell how busy it was."""
    idle, kernel, user = (_FILETIME() for _ in range(3))
    if not _k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        raise _win_error("can't read the PC's processor times")
    seconds = lambda t: ((t.hi << 32) | t.lo) / 10_000_000
    return seconds(idle), seconds(kernel) + seconds(user)          # kernel time counts the idle time too


def current_user_sid():
    """The SID of the user this process runs as (S-1-5-21-...), so an ACL can name the user without the
    user name going on a command line."""
    token = wintypes.HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        raise _win_error("can't open this process's token")
    try:
        need = wintypes.DWORD()
        _adv.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(need))
        if not need.value:
            raise _win_error("can't size this process's token user")
        buf = ctypes.create_string_buffer(need.value)
        if not _adv.GetTokenInformation(token, _TOKEN_USER, buf, need, ctypes.byref(need)):
            raise _win_error("can't read this process's token user")
        sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]   # TOKEN_USER.User.Sid
        text = wintypes.LPWSTR()
        if not _adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise _win_error("can't write this user's SID as text")
        try:
            if not text.value:
                raise ProcError("this user's SID came back empty")
            return text.value
        finally:
            _k32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        _k32.CloseHandle(token)


def set_owner_only_acl(path):
    """Replaces path's DACL with a protected one granting full control to this user alone (by SID), dropping both
    inherited entries and any explicit entries for other principals."""
    sddl = "D:P(A;OICI;FA;;;%s)" % current_user_sid()
    psd = ctypes.c_void_p()
    if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(psd), None):
        raise _win_error("can't build owner-only security descriptor")
    try:
        present, defaulted, pacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not _adv.GetSecurityDescriptorDacl(psd, ctypes.byref(present), ctypes.byref(pacl), ctypes.byref(defaulted)):
            raise _win_error("can't read owner-only DACL")
        rc = _adv.SetNamedSecurityInfoW(
            str(path), _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
            None, None, pacl, None)
        if rc:
            raise ProcError("can't set owner-only ACL (Windows error %d)" % rc)
    finally:
        _k32.LocalFree(psd)
