"""JSON files for the bridge: whole-file writes that never leave half a file, reads, and JSON Lines appends.

Callers check the destination with config.assert_writable first; these helpers write where they are told.
"""

import contextlib
import json
import os
import time
import uuid
from pathlib import Path

# How long write_atomic keeps retrying while a reader holds the old file open. On Windows a reader that
# opened the file without FILE_SHARE_DELETE (Python's open() does that) blocks the replace until it closes.
REPLACE_WAIT_S = 1.0
_REPLACE_STEP_S = 0.025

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
    """Append each obj to path as one line of JSON: UTF-8, LF, all in a single write."""
    text = ""
    for obj in objs:
        line = _dumps(obj, separators=(",", ":"))
        for ch, escaped in _LINE_BREAKS.items():
            line = line.replace(ch, escaped)
        text += line + "\n"
    with open(path, "ab") as f:
        f.write(text.encode("utf-8"))
