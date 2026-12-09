"""Fake game, Steam and mod-manager trees for the lab tests. Nothing here reads or writes the real folders."""

import csv
import ctypes
import hashlib
import os
import re
import subprocess
from ctypes import wintypes
from pathlib import Path

from runpilot import config

HIS_GUID = "0f2b4c6d-8e9a-4b1c-9d2e-3f4a5b6c7d8e"
OTHER_GUID = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
HIS_NAME = "Fake Player"

# CRLF line ends and a UTF-8 e-acute, so a copy that isn't byte for byte shows up
HIS_XML = (b'<?xml version="1.0" encoding="utf-8"?>\r\n<UserProfile>\r\n  <name>Fake Player</name>\r\n'
           b'  <coins>4242</coins>\r\n  <note>caf\xc3\xa9 &amp; more</note>\r\n'
           b'  <stats>kills=10</stats>\r\n</UserProfile>\r\n')
OTHER_XML = HIS_XML.replace(b"Fake Player", b"Second Slot").replace(b"<coins>4242</coins>", b"<coins>7</coins>")
GAME_CFG = b"language en;\r\nuser_profile_main " + HIS_GUID.encode("ascii") + b";\r\nvolume_master 0.8;\r\n"
# a BOM, his profile line in the middle, and no line end after the last line
CLOUD_CFG = (b"\xef\xbb\xbfvolume_master 0.6;\r\nuser_profile_main " + HIS_GUID.encode("ascii")
             + b";\r\nfps_max 144;\r\nmouse_look_sensitivity 2.5;")
CLOUD_KEPT = ["volume_master 0.6;", "fps_max 144;", "mouse_look_sensitivity 2.5;"]
TEMPLATE_LINES = ["user_profile_main <testguid>;", "intro_skip 1;", "splash_skip 1;", "volume_master 0;",
                  "audio_focused_only 1;", "fps_max 60;", "window_mode Window;", "resolution 1280x720x60;"]


def world_env(root, **extra):
    """An environment whose every folder sits under root."""
    root = Path(root)
    home = root / "home"
    env = {
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "TEMP": str(home / "AppData" / "Local" / "Temp"),
        "RUNPILOT_STEAM_DIR": str(root / "steam"),
        "RUNPILOT_STEAM_ID3": "12345",
        "RUNPILOT_LAB": str(root / "lab"),
        "RUNPILOT_ARTIFACTS": str(root / "artifacts"),
    }
    env.update(extra)
    return env


def make_world(root, **extra):
    """Writes a fake game, Steam cloud and mod-manager tree under root and returns its Paths."""
    paths = config.load(world_env(root, **extra))
    put(paths.game_exe, b"MZ fake game")
    put(paths.game_config_dir / "config.cfg", GAME_CFG)
    put(paths.remote_dir / "UserProfiles" / (HIS_GUID + ".xml"), HIS_XML)
    put(paths.remote_dir / "UserProfiles" / (OTHER_GUID + ".xml"), OTHER_XML)
    put(paths.remote_dir / "UserProfiles" / "config.cfg", CLOUD_CFG)
    put(paths.tmm_profiles / "Default" / "BepInEx" / "plugins" / "Some-Mod" / "SomeMod.dll", b"MZ mod")
    return paths


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def tree_state(*roots):
    """{"<root index>:<relative path>": None for a folder, (sha256, mtime_ns) for a file} under roots.
    Keys are relative, so a failed comparison prints no home folder."""
    state = {}
    for i, root in enumerate(roots):
        for dirpath, dirnames, filenames in os.walk(root):
            for name in dirnames:
                state["%d:%s" % (i, os.path.relpath(os.path.join(dirpath, name), root))] = None
            for name in filenames:
                p = os.path.join(dirpath, name)
                key = "%d:%s" % (i, os.path.relpath(p, root))
                state[key] = (hashlib.sha256(Path(p).read_bytes()).hexdigest(), os.stat(p).st_mtime_ns)
    return state


def all_text_under(root):
    """Every name and every file's text under root, lowercased, for leak checks."""
    parts = []
    for dirpath, dirnames, filenames in os.walk(root):
        parts.extend(dirnames)
        for name in filenames:
            parts.append(name)
            parts.append(Path(dirpath, name).read_bytes().decode("utf-8", "replace"))
    return "\n".join(parts).lower()


def strip_name(xml):
    """xml (bytes) without the text of its first <name> element."""
    return re.sub(rb"<name>[^<]*</name>", b"<name></name>", xml, count=1)


def run_id_at(when, profile="old", label=""):
    return when.strftime("%Y%m%d-%H%M%S") + "-" + profile + ("-" + label if label else "")


def make_run(paths, when, profile="old", keep=False, frames=True):
    """A finished run folder dated `when`, shaped as new_run and a game leave it."""
    run = paths.lab_root / "runs" / run_id_at(when, profile)
    (run / "cloud" / "UserProfiles").mkdir(parents=True)
    (run / "persist").mkdir()
    (run / "events.jsonl").write_bytes(b"{}\n")
    if frames:
        (run / "frames").mkdir()
        (run / "frames" / "f-0001.png").write_bytes(b"png")
    if keep:
        (run / "keep").write_bytes(b"")
    return run


def user_sid():
    """The current user's SID from whoami. Its output also holds the user name, so it is never printed."""
    whoami = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "whoami.exe"
    out = subprocess.run([str(whoami), "/user", "/fo", "csv", "/nh"], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, check=True).stdout
    return next(csv.reader([out.strip()]))[-1]


_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
_adv.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                       ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.POINTER(ctypes.c_void_p)]
_adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
_adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
    ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]
_k32.LocalFree.restype = ctypes.c_void_p
_k32.LocalFree.argtypes = [ctypes.c_void_p]
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 4


def dacl(path):
    """(DACL flags, [ACE fields]) of path, read through the Win32 API: ("PAI", [["A", "OICI", "FA", "", "", sid]])."""
    psd = ctypes.c_void_p()
    rc = _adv.GetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION,
                                    None, None, None, None, ctypes.byref(psd))
    if rc:
        raise OSError(rc, "GetNamedSecurityInfoW failed")
    try:
        text = wintypes.LPWSTR()
        if not _adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(psd, 1, _DACL_SECURITY_INFORMATION,
                                                                         ctypes.byref(text), None):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            sddl = text.value or ""
        finally:
            _k32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        _k32.LocalFree(psd)
    head = re.match(r"D:([A-Z]*)", sddl)
    return (head.group(1) if head else ""), [ace.split(";") for ace in re.findall(r"\(([^)]*)\)", sddl)]


_adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
_adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
_adv.GetSecurityDescriptorDacl.restype = wintypes.BOOL
_adv.GetSecurityDescriptorDacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL),
                                           ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)]
_adv.SetSecurityInfo.restype = wintypes.DWORD
_adv.SetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p,
                                 ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
_SE_KERNEL_OBJECT = 6
_QUERY_ONLY = 0x00100000 | 0x1000   # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION


def restrict_to_query(popen):
    """Rewrites a child's DACL so this user may only wait on it and query it, the access a medium-integrity
    process gets to an elevated one. Popen's own handle keeps its rights, so kill() still works."""
    psd = ctypes.c_void_p()
    sddl = "D:(A;;0x%X;;;%s)" % (_QUERY_ONLY, user_sid())
    if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(psd), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        present, defaulted, pacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not _adv.GetSecurityDescriptorDacl(psd, ctypes.byref(present), ctypes.byref(pacl),
                                              ctypes.byref(defaulted)):
            raise ctypes.WinError(ctypes.get_last_error())
        rc = _adv.SetSecurityInfo(int(popen._handle), _SE_KERNEL_OBJECT, _DACL_SECURITY_INFORMATION,
                                  None, None, pacl, None)
        if rc:
            raise OSError(rc, "SetSecurityInfo failed")
    finally:
        _k32.LocalFree(psd)
