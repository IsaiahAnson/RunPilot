"""JSON files for the bridge: whole-file writes that never leave half a file, reads, and JSON Lines appends.

Callers check the destination with config.assert_writable first; these helpers write where they are told.
"""

import contextlib
import ctypes
import json
import msvcrt
import os
import time
import uuid
from ctypes import wintypes
from pathlib import Path

# How long write_atomic keeps retrying while a reader holds the old file open. On Windows a reader that
# opened the file without FILE_SHARE_DELETE (Python's open() does that) blocks the replace until it closes.
REPLACE_WAIT_S = 1.0
_REPLACE_STEP_S = 0.025

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE]
_FILE_APPEND_DATA, _SHARE_ALL, _OPEN_ALWAYS, _ATTRIBUTE_NORMAL = 0x4, 0x7, 4, 0x80
_INVALID_HANDLE = wintypes.HANDLE(-1).value

# str.splitlines() also breaks at these, so a JSON Lines record keeps them escaped.
_LINE_BREAKS = {ch: json.dumps(ch)[1:-1] for ch in (chr(0x2028), chr(0x2029), chr(0x85))}


def _dumps(obj, **kw):
    # allow_nan=False: NaN and Infinity aren't JSON, and the plugin's parser refuses them
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, **kw)


def write_atomic(path, obj):
    """Write obj as UTF-8 JSON to path: a temp file in the same folder, flushed, then swapped in.

    A bad object (TypeError, ValueError) fails before anything touches the disk, and a failed write
    leaves the old file as it was.
    """
    path = Path(path)
    data = (_dumps(obj, indent=2) + "\n").encode("utf-8")
    tmp = path.with_name(".%s.%s.tmp" % (path.name, uuid.uuid4().hex[:12]))
    try:
        with open(tmp, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _replace(src, dst):
    deadline = time.monotonic() + REPLACE_WAIT_S
    while True:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(_REPLACE_STEP_S)


def read(path, default=None):
    """The JSON in path (a UTF-8 BOM is fine), or default when the file doesn't exist. Bad JSON raises ValueError."""
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return default
    return json.loads(raw.decode("utf-8-sig"))


def append_jsonl(path, *objs):
    """Append each obj to path as one line of JSON: UTF-8, LF, all in a single write. Lines from several
    processes stay whole."""
    text = ""
    for obj in objs:
        line = _dumps(obj, separators=(",", ":"))
        for ch, escaped in _LINE_BREAKS.items():
            line = line.replace(ch, escaped)
        text += line + "\n"
    with open(path, "ab", buffering=0, opener=_append_only) as f:
        f.write(text.encode("utf-8"))


def _append_only(path, _flags):
    """An opener whose file can be appended to and nothing else. Windows then puts each write at the end by itself.
    Python's own append mode looks for the end first and writes there afterwards: two processes that do that at the same
    moment overwrite each other."""
    handle = _k32.CreateFileW(path, _FILE_APPEND_DATA, _SHARE_ALL, None, _OPEN_ALWAYS, _ATTRIBUTE_NORMAL, None)
    if handle == _INVALID_HANDLE:
        error = ctypes.get_last_error()
        raise OSError(0, ctypes.FormatError(error), path, error)
    return msvcrt.open_osfhandle(handle, os.O_APPEND)
