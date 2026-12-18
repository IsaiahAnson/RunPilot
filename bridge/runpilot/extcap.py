"""Tier 0 external-watch helpers: Win32 background window discovery, PrintWindow JPEG capture via built-in
gdiplus.dll (zero pip dependencies), graceful WM_CLOSE, and ExternalClient implementing the RunPilot Client API
for any Windows game with zero DLL injection."""

import ctypes
import json
import os
import re
import time
from ctypes import wintypes
from datetime import datetime, timezone
from pathlib import Path

from . import config, jsonio, procs

PW_CLIENTONLY = 0x1
PW_RENDERFULLCONTENT = 0x2
BI_RGB = 0
DIB_RGB_COLORS = 0
WM_CLOSE = 0x0010
SRCCOPY = 0x00CC0020

_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

_ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumWindows.argtypes = [_ENUMPROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetWindowRect.restype = wintypes.BOOL
_user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetClientRect.restype = wintypes.BOOL
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
_user32.PrintWindow.restype = wintypes.BOOL
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostMessageW.restype = wintypes.BOOL
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.ReleaseDC.restype = ctypes.c_int

_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.DeleteDC.argtypes = [wintypes.HDC]
_gdi32.DeleteDC.restype = wintypes.BOOL
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteObject.restype = wintypes.BOOL
_gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT,
                                    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
_gdi32.CreateDIBSection.restype = wintypes.HBITMAP


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", ctypes.c_uint32),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", wintypes.BOOL),
        ("SuppressExternalCodecs", wintypes.BOOL),
    ]


# Standard GDI+ JPEG encoder CLSID {557CF401-1A04-11D3-9A73-0000F81EF32E}
_JPEG_CLSID = _GUID(0x557CF401, 0x1A04, 0x11D3, (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))


def _window_title(hwnd):
    n = _user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def list_windows(pid):
    """Visible top-level windows owned by pid, largest first: [(hwnd, title, (l, t, r, b))]."""
    found = []

    def each(hwnd, _):
        owner = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and _user32.IsWindowVisible(hwnd):
            r = wintypes.RECT()
            if _user32.GetWindowRect(hwnd, ctypes.byref(r)):
                w, h = max(0, r.right - r.left), max(0, r.bottom - r.top)
                if w > 0 and h > 0:
                    found.append((w * h, hwnd, _window_title(hwnd), (r.left, r.top, r.right, r.bottom)))
        return True

    _user32.EnumWindows(_ENUMPROC(each), 0)
    found.sort(key=lambda item: item[0], reverse=True)
    return [(hwnd, title, rect) for _, hwnd, title, rect in found]


def find_window(pid):
    """Largest visible top-level window for pid: (hwnd, title, (l, t, r, b)), or None."""
    wins = list_windows(pid)
    return wins[0] if wins else None


def close_windows(pid):
    """Sends WM_CLOSE to every visible top-level window of pid; returns how many received it."""
    sent = 0
    for hwnd, _, _ in list_windows(pid):
        if _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
            sent += 1
    return sent


def mean_brightness_bgra(raw):
    """Mean luminance (0..255) over 32-bit BGRA pixel bytes, matching CaptureInfo.MeanBrightness."""
    if not raw or len(raw) < 4:
        return 0.0
    step = max(4, (len(raw) // 4 // 16384) * 4)
    total = 0.0
    count = 0
    for i in range(0, len(raw) - 3, step):
        b, g, r = raw[i], raw[i + 1], raw[i + 2]
        total += 0.2126 * r + 0.7152 * g + 0.0722 * b
        count += 1
    return round(total / count, 2) if count else 0.0


def capture_window_jpeg(hwnd, dest_path):
    """Captures hwnd in the background via Win32 PrintWindow (no focus steal) and saves a JPEG via gdiplus.dll."""
    t0 = time.monotonic()
    rect = wintypes.RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise OSError("GetWindowRect failed for hwnd %s" % hwnd)
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w <= 0 or h <= 0:
        raise OSError("window has zero area (%dx%d)" % (w, h))

    hdc_win = _user32.GetDC(hwnd)
    if not hdc_win:
        raise OSError("GetDC failed")
    hdc_mem = None
    hbmp = None
    old = None
    try:
        hdc_mem = _gdi32.CreateCompatibleDC(hdc_win)
        if not hdc_mem:
            raise OSError("CreateCompatibleDC failed")
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(hdc_mem, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            raise OSError("CreateDIBSection failed")
        old = _gdi32.SelectObject(hdc_mem, hbmp)
        ok = _user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)
        if not ok:
            ok = _user32.PrintWindow(hwnd, hdc_mem, 0)
        if not ok:
            raise OSError("PrintWindow failed")
        raw = ctypes.string_at(bits.value, w * h * 4)
        brightness = mean_brightness_bgra(raw)
        _save_hbitmap_jpeg(hbmp, str(dest_path))
    finally:
        if old is not None and hdc_mem:
            _gdi32.SelectObject(hdc_mem, old)
        if hbmp:
            _gdi32.DeleteObject(hbmp)
        if hdc_mem:
            _gdi32.DeleteDC(hdc_mem)
        _user32.ReleaseDC(hwnd, hdc_win)

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    size = Path(dest_path).stat().st_size
    return {"width": w, "height": h, "bytes": size, "brightness": brightness, "mainMs": elapsed_ms}


def _save_hbitmap_jpeg(hbmp, path):
    gdiplus = ctypes.WinDLL("gdiplus", use_last_error=True)
    gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(_GdiplusStartupInput), ctypes.c_void_p]
    gdiplus.GdiplusStartup.restype = ctypes.c_int
    gdiplus.GdiplusShutdown.argtypes = [ctypes.c_void_p]
    gdiplus.GdipCreateBitmapFromHBITMAP.argtypes = [wintypes.HBITMAP, wintypes.HPALETTE, ctypes.POINTER(ctypes.c_void_p)]
    gdiplus.GdipCreateBitmapFromHBITMAP.restype = ctypes.c_int
    gdiplus.GdipSaveImageToFile.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(_GUID), ctypes.c_void_p]
    gdiplus.GdipSaveImageToFile.restype = ctypes.c_int
    gdiplus.GdipDisposeImage.argtypes = [ctypes.c_void_p]
    gdiplus.GdipDisposeImage.restype = ctypes.c_int

    token = ctypes.c_void_p()
    si = _GdiplusStartupInput(1, None, False, False)
    st = gdiplus.GdiplusStartup(ctypes.byref(token), ctypes.byref(si), None)
    if st != 0:
        raise OSError("GdiplusStartup failed (%d)" % st)
    img = ctypes.c_void_p()
    try:
        st = gdiplus.GdipCreateBitmapFromHBITMAP(hbmp, None, ctypes.byref(img))
        if st != 0 or not img.value:
            raise OSError("GdipCreateBitmapFromHBITMAP failed (%d)" % st)
        st = gdiplus.GdipSaveImageToFile(img, path, ctypes.byref(_JPEG_CLSID), None)
        if st != 0:
            raise OSError("GdipSaveImageToFile failed (%d)" % st)
    finally:
        if img.value:
            gdiplus.GdipDisposeImage(img)
        gdiplus.GdiplusShutdown(token)


class ExternalClient:
    """Client interface for Tier 0 external-watch runs (no in-process HTTP server)."""

    def __init__(self, paths, run_id, run_dir, proc, expect):
        self.paths = paths
        self.run_id = run_id
        self.run_dir = Path(run_dir)
        self.proc = proc
        self.expect = expect
        self.port = 0
        self.who = "cli"
        self._token = None
        self._seq = 0
        self._t0 = time.monotonic()

    def hello(self):
        data = jsonio.read(self.run_dir / "hello.json")
        return data if isinstance(data, dict) else {}

    def health(self):
        alive = not self.proc.wait(0)
        return {"ok": alive, "ready": alive, "pid": self.proc.pid, "frame": 0, "owner": "Human",
                "stalled": False, "requestIds": False, "connector": "external-watch"}

    def events(self, after=0, wait_ms=0):
        path = self.run_dir / "events.jsonl"
        out = []
        if path.is_file():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and (rec.get("seq") or 0) > after:
                    out.append(rec)
        nxt = out[-1]["seq"] if out else after
        return out, nxt, 0

    def logs(self, after=0, min=None, sig=None, plugin=None):
        return [], after, 0, {"counts": {}}

    def call(self, command, args=None, lease_id=None, timeout_ms=30000, wait_ms=5000, follow=True, request_id=None):
        from . import client as _client
        args = args or {}
        if command == "game.status":
            win = find_window(self.proc.pid)
            return {
                "game": self.paths.game,
                "connector": "external-watch",
                "tier": 0,
                "stage": "running",
                "ready": not self.proc.wait(0),
                "pid": self.proc.pid,
                "singlePlayer": True,
                "owner": "Human",
                "window": {"title": win[1], "rect": list(win[2]), "visible": True} if win else None,
            }
        if command == "state.get":
            win = find_window(self.proc.pid)
            return {
                "meta": {"gameId": self.paths.game, "tier": 0, "connector": "external-watch",
                         "t": round(time.monotonic() - self._t0, 3), "frame": 0},
                "window": {"title": win[1], "rect": list(win[2])} if win else None,
            }
        if command == "harness.mark":
            name = str(args.get("name") or "").strip()
            if not _NAME_RE.fullmatch(name):
                raise _client.RunPilotError("invalid_request", 400, "mark name must be 1..64 safe chars")
            self._seq += 1
            rec = {"seq": self._seq, "t": round(time.monotonic() - self._t0, 3),
                   "wall": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                   "frame": 0, "gt": None, "kind": "harness.mark", "data": {"name": name}}
            ev_path = self.run_dir / "events.jsonl"
            config.assert_writable(self.paths, ev_path)
            jsonio.append_jsonl(ev_path, rec)
            return {"seq": self._seq, "frame": 0, "t": rec["t"]}
        if command == "capture.save":
            name = str(args.get("name") or "frame").strip()
            if not _NAME_RE.fullmatch(name):
                raise _client.RunPilotError("invalid_request", 400, "capture name must be 1..64 safe chars")
            win = find_window(self.proc.pid)
            if win is None:
                raise _client.RunPilotError("unavailable", 503, "no visible window found for pid %d" % self.proc.pid)
            frames = self.run_dir / "frames"
            config.assert_writable(self.paths, frames)
            frames.mkdir(parents=True, exist_ok=True)
            dest = frames / ("%s-%s.jpg" % (datetime.now().strftime("%H%M%S"), name))
            config.assert_writable(self.paths, dest)
            info = capture_window_jpeg(win[0], dest)
            return {
                "path": str(dest),
                "frame": 0,
                "gameTime": None,
                "hud": True,
                "capturePath": "printwindow",
                "brightness": info["brightness"],
                "fade": None,
                "waitedS": 0.0,
                "mainMs": info["mainMs"],
                "bytes": info["bytes"],
            }
        raise _client.RunPilotError("not_found", 404, "command %r is not supported by external-watch (Tier 0)" % command)

    def quit(self, lease_id=None):
        """Requests graceful window close via WM_CLOSE and records exit.json if the process exits cleanly."""
        if not self.proc.wait(0):
            close_windows(self.proc.pid)
            if self.proc.wait(3000):
                exit_path = self.run_dir / "exit.json"
                if not os.path.lexists(exit_path):
                    config.assert_writable(self.paths, exit_path)
                    jsonio.write_atomic(exit_path, {
                        "reason": "quit-requested",
                        "code": 0,
                        "frame": 0,
                        "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                    })
                return {"ok": True}
        return {"ok": True}
