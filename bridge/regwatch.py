"""RunPilot's registry watcher: the only RunPilot code that touches the registry.

Run it as its own process, started through WMI, so it reads and writes the real HKCU hive rather than an
app package's shadow of it:

    python -B -I regwatch.py snapshot <run>\\registry.json [--key KEY]
    python -B -I regwatch.py watch <pid> <pidCreated> <run> [--key KEY]
    python -B -I regwatch.py settle <run> [--key KEY]
    python -B -I regwatch.py restore <run> [--yes] [--key KEY]

It watches the game's own key (HOPOO_KEY). --key may name a key under HKCU\\Software\\RunPilotTest\\ for
tests; any other key is refused. It only reads HKCU\\Software\\Unity Technologies, never writes it, opens
every key with OpenKeyEx (never CreateKey, so a missing key stays missing) and reads no environment variable.

Exit codes: 0 done; 1 refused or failed, with the reason in the result file; 2 bad arguments, nothing written.
Each result file is written last and atomically, so a result file that exists is complete.

Values are stored as {type, data}: dword and qword as numbers, sz as text, every other type as the hex of its
raw bytes. An sz that isn't exactly its text plus one terminator is stored as {"hex": <its raw bytes>}.
"""

import ctypes
import hashlib
import json
import os
import re
import sys
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path

import yaml

HOPOO_KEY = "HKCU\\Software\\Hopoo Games, LLC\\Risk of Rain 2"
UNITY_KEY = "HKCU\\Software\\Unity Technologies"
TEST_PREFIX = "HKCU\\Software\\RunPilotTest\\"
HKCU_PREFIX = "HKCU\\"
HKCU_SOFTWARE = "HKCU\\Software\\"
DEVICE_ID = "DeviceId"
NO_PRE = "no pre-launch snapshot"
_GAME_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_GAMES_DIR = Path(__file__).resolve().parents[1] / "games"

TYPE_NAMES = {winreg.REG_NONE: "none", winreg.REG_SZ: "sz", winreg.REG_EXPAND_SZ: "expand_sz",
              winreg.REG_BINARY: "binary", winreg.REG_DWORD: "dword", winreg.REG_DWORD_BIG_ENDIAN: "dword_be",
              winreg.REG_LINK: "link", winreg.REG_MULTI_SZ: "multi_sz", winreg.REG_RESOURCE_LIST: "resource_list",
              winreg.REG_FULL_RESOURCE_DESCRIPTOR: "full_resource_descriptor",
              winreg.REG_RESOURCE_REQUIREMENTS_LIST: "resource_requirements_list", winreg.REG_QWORD: "qword"}
TYPE_CODES = {name: code for code, name in TYPE_NAMES.items()}

_advapi = ctypes.WinDLL("advapi32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi.RegQueryValueExW.restype = wintypes.LONG
_advapi.RegQueryValueExW.argtypes = [wintypes.HKEY, wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD),
                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
_advapi.RegSetValueExW.restype = wintypes.LONG
_advapi.RegSetValueExW.argtypes = [wintypes.HKEY, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD]
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.GetProcessTimes.restype = wintypes.BOOL
_k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.CloseHandle.restype = wintypes.BOOL
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_SYNCHRONIZE = 0x00100000
_QUERY_LIMITED = 0x1000
_INFINITE = 0xFFFFFFFF
_ERROR_MORE_DATA = 234


class Refused(Exception):
    """The command can't run as asked; the message goes into the result file."""


class Usage(Exception):
    """Bad arguments: nothing is written."""


# --- keys and values ------------------------------------------------------------------------------------------

def _plain_subpath(key, prefix):
    if not isinstance(key, str) or not key.startswith(prefix):
        return False
    parts = key[len(prefix):].split("\\")
    return bool(parts) and all(p and p not in (".", "..") and "/" not in p and "\0" not in p for p in parts)


def game_key(game_id, games_dir=None):
    """The allowlisted HKCU registry key declared in `<repo>/games/<game_id>/game.yaml`, or raises Usage."""
    if not isinstance(game_id, str) or not _GAME_ID_RE.fullmatch(game_id):
        raise Usage("--game must name a registered game id")
    manifest = Path(_GAMES_DIR if games_dir is None else games_dir) / game_id / "game.yaml"
    if not manifest.is_file():
        raise Usage("unknown game %r" % game_id)
    try:
        raw = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise Usage("can't read game manifest for %s: %s" % (game_id, e)) from None
    key = ((raw or {}).get("safety") or {}).get("registry_key") if isinstance(raw, dict) else None
    if not _plain_subpath(key, HKCU_SOFTWARE):
        raise Usage("game %s has no allowlisted registry key" % game_id)
    return key


def valid_key(key):
    """True for the Hopoo key and for keys under the test prefix with plain parts."""
    if key == HOPOO_KEY:
        return True
    return _plain_subpath(key, TEST_PREFIX)


def _subkey(key):
    return key[len(HKCU_PREFIX):]


def _raw(hkey, name):
    """(type code, raw bytes) of one value."""
    kind, size = wintypes.DWORD(), wintypes.DWORD(0)
    while True:
        buf = ctypes.create_string_buffer(max(size.value, 1))
        size = wintypes.DWORD(len(buf))
        rc = _advapi.RegQueryValueExW(int(hkey), name, None, ctypes.byref(kind), buf, ctypes.byref(size))
        if rc == _ERROR_MORE_DATA:
            size = wintypes.DWORD(size.value + 2)
            continue
        if rc:
            raise OSError(rc, "can't read registry value %r" % name)
        return kind.value, buf.raw[:size.value]


def _encode_value(code, raw):
    kind = TYPE_NAMES.get(code, "type_%d" % code)
    if code == winreg.REG_DWORD and len(raw) == 4:
        return {"type": kind, "data": int.from_bytes(raw, "little")}
    if code == winreg.REG_QWORD and len(raw) == 8:
        return {"type": kind, "data": int.from_bytes(raw, "little")}
    if code == winreg.REG_SZ:
        if len(raw) % 2 == 0:
            text = raw.decode("utf-16-le", "surrogatepass").split("\0", 1)[0]
            if (text + "\0").encode("utf-16-le", "surrogatepass") == raw:
                return {"type": kind, "data": text}
        return {"type": kind, "data": {"hex": raw.hex()}}     # odd length, no terminator, or text after it
    return {"type": kind, "data": raw.hex()}


def _decode_value(value):
    """(type code, raw bytes) for a stored {type, data}."""
    kind, data = value["type"], value["data"]
    code = TYPE_CODES.get(kind)
    if code is None:
        if not kind.startswith("type_") or not kind[5:].isdigit():
            raise ValueError("unknown registry type %r" % kind)
        code = int(kind[5:])
    if isinstance(data, bool):
        raise ValueError("bad registry data")
    if code == winreg.REG_DWORD and isinstance(data, int):
        return code, data.to_bytes(4, "little")
    if code == winreg.REG_QWORD and isinstance(data, int):
        return code, data.to_bytes(8, "little")
    if code == winreg.REG_SZ:
        if isinstance(data, str):
            return code, (data + "\0").encode("utf-16-le", "surrogatepass")
        if isinstance(data, dict) and set(data) == {"hex"} and isinstance(data["hex"], str):
            return code, bytes.fromhex(data["hex"])
        raise ValueError("bad registry data")
    return code, bytes.fromhex(data)


def _device_id_hash():
    """(the Unity key exists, SHA-256 hex of its DeviceId value or None). The id itself is never kept."""
    try:
        hkey = winreg.OpenKeyEx(winreg.HKEY_CURRENT_USER, _subkey(UNITY_KEY), 0, winreg.KEY_READ)
    except FileNotFoundError:
        return False, None
    with hkey:
        try:
            value, _ = winreg.QueryValueEx(hkey, DEVICE_ID)
        except FileNotFoundError:
            return True, None
    if isinstance(value, str):
        data = value.encode("utf-8")
    elif isinstance(value, bytes):
        data = value.rstrip(b"\0")
    else:
        data = str(value).encode("utf-8")
    return True, hashlib.sha256(data).hexdigest()


def snapshot(key):
    """{key, exists, lastWrite, values:{name:{type, data}}, unityKey, unityDeviceId} for key, read only."""
    unity_key, device = _device_id_hash()
    out = {"key": key, "exists": False, "lastWrite": None, "values": {}, "unityKey": unity_key,
           "unityDeviceId": device}
    try:
        hkey = winreg.OpenKeyEx(winreg.HKEY_CURRENT_USER, _subkey(key), 0, winreg.KEY_READ)
    except FileNotFoundError:
        return out
    with hkey:
        _, count, last_write = winreg.QueryInfoKey(hkey)
        names = [winreg.EnumValue(hkey, i)[0] for i in range(count)]
        out["exists"], out["lastWrite"] = True, int(last_write)
        out["values"] = {name: _encode_value(*_raw(hkey, name)) for name in sorted(names)}
    return out


# --- pure diff, check and restore plan --------------------------------------------------------------------------

def diff(before, after):
    """{changed:[{name, type, before, after}], added, removed, lastWriteChanged}; added and removed list
    {name, type, data}. Names compare exactly, as they are stored."""
    b, a = before["values"], after["values"]
    changed = [{"name": n, "type": a[n]["type"], "before": b[n]["data"], "after": a[n]["data"]}
               for n in sorted(set(b) & set(a)) if b[n] != a[n]]
    added = [{"name": n, "type": a[n]["type"], "data": a[n]["data"]} for n in sorted(set(a) - set(b))]
    removed = [{"name": n, "type": b[n]["type"], "data": b[n]["data"]} for n in sorted(set(b) - set(a))]
    return {"changed": changed, "added": added, "removed": removed,
            "lastWriteChanged": before.get("lastWrite") != after.get("lastWrite")}


def check(pre, first, post):
    """The run's registry check: post against the pre-launch snapshot, with the watcher's first look as early."""
    if pre is None:
        return {"error": NO_PRE}
    out = diff(pre, post)
    was, now = pre.get("unityDeviceId"), post.get("unityDeviceId")
    out["deviceId"] = ("unchanged" if was == now else "appeared" if was is None
                       else "removed" if now is None else "changed")
    out["unityKeyAppeared"] = not pre.get("unityKey") and bool(post.get("unityKey"))
    out["early"] = diff(pre, first)
    return out


def plan_restore(pre, chk, current):
    """(ops, skipped) that undo exactly what chk lists. ops are (op, name, type, data): every delete first,
    then every set, each sorted by name, since value names ignore case. A value that no longer holds what the
    run left is skipped."""
    values = current["values"]
    deletes, sets, skipped = [], [], []
    for a in chk.get("added", []):
        if values.get(a["name"]) == {"type": a["type"], "data": a["data"]}:
            deletes.append(("delete", a["name"], None, None))
        else:
            skipped.append(a["name"])
    deleted = {d[1].casefold() for d in deletes}
    for c in chk.get("changed", []):
        name = c["name"]
        if values.get(name) == {"type": c["type"], "data": c["after"]} and name in pre["values"]:
            sets.append(("set", name, pre["values"][name]["type"], pre["values"][name]["data"]))
        else:
            skipped.append(name)
    for r in chk.get("removed", []):
        name = r["name"]
        clash = any(n.casefold() == name.casefold() and n.casefold() not in deleted for n in values)
        if clash or name not in pre["values"]:
            skipped.append(name)
        else:
            sets.append(("set", name, pre["values"][name]["type"], pre["values"][name]["data"]))
    return sorted(deletes, key=lambda o: o[1]) + sorted(sets, key=lambda o: o[1]), skipped


def _remaining(ops, pre, snap):
    """The op names whose value still differs from the pre-launch snapshot."""
    return sorted(name for _, name, _, _ in ops if snap["values"].get(name) != pre["values"].get(name))


# --- files and processes -----------------------------------------------------------------------------------------

def _write(path, obj):
    tmp = path.with_name("%s.%s.tmp" % (path.name, uuid.uuid4().hex[:8]))
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True), "utf-8")
    os.replace(tmp, path)


def _read(path):
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None


def _run_dir(text):
    """A run folder: an existing plain folder whose parent is named runs."""
    path = Path(text)
    if not path.is_absolute():
        raise Usage("the run folder must be an absolute path")
    try:
        attrs = os.lstat(path).st_file_attributes
    except (FileNotFoundError, NotADirectoryError):
        raise Usage("no such run folder") from None
    if not path.is_dir() or attrs & 0x400 or path.parent.name.lower() != "runs":
        raise Usage("not a run folder (a plain folder inside a runs folder)")
    return path


def _wait_exit(pid, created):
    """Returns once the process pid that started at created has exited, by any path."""
    handle = _k32.OpenProcess(_SYNCHRONIZE | _QUERY_LIMITED, False, pid)
    if not handle:
        return                                     # already gone
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not _k32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            raise OSError(ctypes.get_last_error(), "can't read the start time of process %d" % pid)
        if (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime != created:
            return                                 # the pid was reused: the process we watch has exited
        _k32.WaitForSingleObject(handle, _INFINITE)
    finally:
        _k32.CloseHandle(handle)


# --- commands ------------------------------------------------------------------------------------------------------

def cmd_snapshot(out, key):
    _write(out, snapshot(key))
    return 0


def cmd_settle(run, key):
    """A point-in-time comparison only. No watch, early sample or restore data."""
    status = "unverified"
    try:
        pre = _read(run / "registry.json")
        if isinstance(pre, dict) and pre.get("key") == key:
            post = snapshot(key)
            if pre.keys() == post.keys():
                status = "match" if pre == post else "changed"
    except (OSError, ValueError):
        pass
    _write(run / "registry-settle.json", {"status": status})
    return 0 if status == "match" else 1


def cmd_watch(pid, created, run, key):
    first = snapshot(key)
    _wait_exit(pid, created)
    post = snapshot(key)
    result = check(_read(run / "registry.json"), first, post)
    _write(run / "registry-check.json", result)
    return 1 if "error" in result else 0


def cmd_restore(run, key, yes):
    out = run / "registry-restore.json"
    ops, skipped, pre = [], [], None
    try:
        pre = _read(run / "registry.json")
        if pre is None:
            raise Refused("no registry.json in the run folder")
        if pre.get("key") != key:
            raise Refused("registry.json is for another key than %s" % key)
        chk = _read(run / "registry-check.json")
        if chk is None:
            raise Refused("no registry-check.json in the run folder")
        if "error" in chk:
            raise Refused("registry-check.json holds an error: %s" % chk["error"])
        current = snapshot(key)
        ops, skipped = plan_restore(pre, chk, current)
        if yes and ops:
            if not current["exists"]:
                raise Refused("the key is gone, so there is nothing to restore into")
            _apply(key, ops)
            current = snapshot(key)
    except Refused as e:
        _write(out, {"error": str(e), "ops": [], "skipped": [], "applied": False, "remaining": []})
        return 1
    except OSError as e:
        _write(out, {"error": "restore failed: %s" % e, "ops": [{"op": o[0], "name": o[1]} for o in ops],
                     "skipped": skipped, "applied": False, "remaining": _remaining(ops, pre, snapshot(key))})
        return 1
    _write(out, {"ops": [{"op": o[0], "name": o[1]} for o in ops], "skipped": skipped, "applied": bool(yes),
                 "remaining": _remaining(ops, pre, current)})
    return 0


def _apply(key, ops):
    with winreg.OpenKeyEx(winreg.HKEY_CURRENT_USER, _subkey(key), 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as hkey:
        for op, name, kind, data in ops:
            if op == "delete":
                winreg.DeleteValue(hkey, name)
                continue
            code, raw = _decode_value({"type": kind, "data": data})
            buf = ctypes.create_string_buffer(raw, len(raw))
            rc = _advapi.RegSetValueExW(int(hkey), name, 0, code, buf, len(raw))
            if rc:
                raise OSError(rc, "can't set registry value %r" % name)


def _parse(argv):
    args, key, game, yes = list(argv), None, None, False
    if "--key" in args:
        i = args.index("--key")
        if i + 1 >= len(args) or args.count("--key") != 1:
            raise Usage("--key needs one key")
        key = args[i + 1]
        del args[i:i + 2]
        if not valid_key(key) or key == HOPOO_KEY:
            raise Usage("--key may only name a key under %s" % TEST_PREFIX)
    if "--game" in args:
        i = args.index("--game")
        if i + 1 >= len(args) or args.count("--game") != 1:
            raise Usage("--game needs one game id")
        game = args[i + 1]
        del args[i:i + 2]
        if key is not None:
            raise Usage("--key and --game can't be combined")
        key = game_key(game)
    if "--yes" in args:
        if args.count("--yes") != 1 or not args or args[0] != "restore":
            raise Usage("--yes belongs to restore")
        args.remove("--yes")
        yes = True
    if not args:
        raise Usage("usage: regwatch.py snapshot|watch|settle|restore ...")
    cmd, rest = args[0], args[1:]
    key = key or HOPOO_KEY
    if cmd == "snapshot" and len(rest) == 1:
        out = Path(rest[0])
        if not out.is_absolute() or out.name != "registry.json":
            raise Usage("snapshot writes an absolute ...\\registry.json")
        _run_dir(str(out.parent))
        return lambda: cmd_snapshot(out, key)
    if cmd == "watch" and len(rest) == 3:
        try:
            pid, created = int(rest[0]), int(rest[1])
        except ValueError:
            raise Usage("watch takes a pid and its start time as numbers") from None
        if not 0 < pid <= 0xFFFFFFFF or created < 0:
            raise Usage("watch takes a pid and its start time as numbers")
        run = _run_dir(rest[2])
        return lambda: cmd_watch(pid, created, run, key)
    if cmd == "settle" and len(rest) == 1:
        run = _run_dir(rest[0])
        return lambda: cmd_settle(run, key)
    if cmd == "restore" and len(rest) == 1:
        run = _run_dir(rest[0])
        return lambda: cmd_restore(run, key, yes)
    raise Usage("usage: regwatch.py snapshot <out.json> | watch <pid> <created> <run> | settle <run> | restore <run> [--yes]")


def main(argv):
    try:
        command = _parse(argv)
    except Usage as e:
        print("regwatch: %s" % e, file=sys.stderr)
        return 2
    return command()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
