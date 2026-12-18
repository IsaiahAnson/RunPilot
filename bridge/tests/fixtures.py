"""Fake game, Steam and mod-manager trees for the lab tests. Nothing here reads or writes the real folders."""

import contextlib
import csv
import ctypes
import hashlib
import os
import shutil
import re
import struct
import subprocess
from ctypes import wintypes
from pathlib import Path

import yaml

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
    if not path.parent.is_dir():              # it mostly is, and a mkdir that finds it there takes four times as long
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
_TOKEN_ADJUST_PRIVILEGES = 0x0020
_TOKEN_QUERY = 0x0008


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", _LUID), ("Attributes", wintypes.DWORD)]


class _TOKEN_PRIVILEGES(ctypes.Structure):
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", _LUID_AND_ATTRIBUTES * 1)]


_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.GetCurrentProcess.argtypes = []
_k32.CloseHandle.restype = wintypes.BOOL
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_adv.OpenProcessToken.restype = wintypes.BOOL
_adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_adv.LookupPrivilegeValueW.restype = wintypes.BOOL
_adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
_adv.AdjustTokenPrivileges.restype = wintypes.BOOL
_adv.AdjustTokenPrivileges.argtypes = [
    wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(_TOKEN_PRIVILEGES), wintypes.DWORD,
    ctypes.POINTER(_TOKEN_PRIVILEGES), ctypes.POINTER(wintypes.DWORD)]


def sddl_trustee(sid):
    """The trustee string Windows writes for sid in SDDL: sid itself, or an alias such as 'LA' for the built-in
    Administrator (RID -500)."""
    psd = ctypes.c_void_p()
    if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:(A;;FA;;;%s)" % sid, 1,
                                                                     ctypes.byref(psd), None):
        raise ctypes.WinError(ctypes.get_last_error())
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
    aces = [ace.split(";") for ace in re.findall(r"\(([^)]*)\)", sddl)]
    return aces[0][5]


@contextlib.contextmanager
def without_debug_privilege():
    """Temporarily disables SeDebugPrivilege on this process's token, if held, so OpenProcess obeys process DACLs
    even on an elevated runner. Restores the prior privilege state on exit."""
    token = wintypes.HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), _TOKEN_ADJUST_PRIVILEGES | _TOKEN_QUERY,
                                 ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    prev = _TOKEN_PRIVILEGES()
    try:
        luid = _LUID()
        if _adv.LookupPrivilegeValueW(None, "SeDebugPrivilege", ctypes.byref(luid)):
            disable = _TOKEN_PRIVILEGES(1, (_LUID_AND_ATTRIBUTES(luid, 0),))
            need = wintypes.DWORD()
            if not _adv.AdjustTokenPrivileges(token, False, ctypes.byref(disable), ctypes.sizeof(prev),
                                              ctypes.byref(prev), ctypes.byref(need)):
                raise ctypes.WinError(ctypes.get_last_error())
        yield
    finally:
        if prev.PrivilegeCount:
            _adv.AdjustTokenPrivileges(token, False, ctypes.byref(prev), 0, None, None)
        _k32.CloseHandle(token)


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


# ---- a fake mod-manager profile and a stub RunPilot build ----------------------------------------------

def _compressed(n):
    """An ECMA-335 compressed unsigned integer."""
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return struct.pack(">H", 0x8000 | n)
    return struct.pack(">I", 0xC0000000 | n)


def _ser_string(text):
    raw = text.encode("utf-8")
    return _compressed(len(raw)) + raw


def _pad4(data):
    return bytes(data) + b"\0" * (-len(data) % 4)


class _Heap:
    """A #Strings or #Blob heap. Index 0 is the empty item; equal items share an index."""

    def __init__(self, blob):
        self.data = bytearray(b"\0")
        self.blob = blob
        self.seen = {}

    def add(self, item):
        if not item:
            return 0
        if item not in self.seen:
            self.seen[item] = len(self.data)
            self.data += _compressed(len(item)) + item if self.blob else item.encode("utf-8") + b"\0"
        return self.seen[item]


def make_plugin_dll(path, guid, deps=(), persist=False):
    """Writes a minimal .NET assembly: PE32 and CLI headers, then #~, #Strings, #US, #GUID and #Blob streams.
    Its class Fake.Plugin (extending BepInEx.BaseUnityPlugin) carries [BepInPlugin(guid, "Fake", "1.0.0")] and
    one [BepInDependency(dep)] per dep. With persist it also holds a MemberRef
    UnityEngine.Application::get_persistentDataPath. A guid of None leaves out [BepInPlugin]."""
    s, b = _Heap(False), _Heap(True)

    def u16(v):
        return struct.pack("<H", v)

    # TypeRef rows: (ResolutionScope, name, namespace). AssemblyRef n is (n << 2) | 2, TypeRef n is (n << 2) | 3.
    typerefs = [(1 << 2 | 2, "BaseUnityPlugin", "BepInEx"), (1 << 2 | 2, "BepInPlugin", "BepInEx"),
                (1 << 2 | 2, "BepInDependency", "BepInEx"), (2 << 2 | 2, "Application", "UnityEngine"),
                (3 << 2 | 3, "DependencyFlags", "")]
    # MemberRef rows: (MemberRefParent, name, signature). TypeRef n is (n << 3) | 1.
    memberrefs = [(2 << 3 | 1, ".ctor", bytes([0x20, 3, 1, 0x0E, 0x0E, 0x0E])),          # (string, string, string)
                  (3 << 3 | 1, ".ctor", bytes([0x20, 2, 1, 0x0E, 0x11, 5 << 2 | 1]))]    # (string, DependencyFlags)
    if persist:
        memberrefs.append((4 << 3 | 1, "get_persistentDataPath", bytes([0x00, 0, 0x0E])))
    # CustomAttribute rows, all on TypeDef 2 ((2 << 5) | 3); MemberRef n as the constructor is (n << 3) | 3.
    attrs = []
    if guid is not None:
        attrs.append((2 << 5 | 3, 1 << 3 | 3, b"\x01\x00" + _ser_string(guid) + _ser_string("Fake")
                      + _ser_string("1.0.0") + b"\0\0"))
    for dep in deps:
        attrs.append((2 << 5 | 3, 2 << 3 | 3, b"\x01\x00" + _ser_string(dep) + struct.pack("<i", 1) + b"\0\0"))
    tables = {
        0x00: [u16(0) + u16(s.add("fake.dll")) + u16(1) + u16(0) + u16(0)],
        0x01: [u16(scope) + u16(s.add(n)) + u16(s.add(ns)) for scope, n, ns in typerefs],
        0x02: [struct.pack("<I", 0) + u16(s.add("<Module>")) + u16(0) + u16(0) + u16(1) + u16(1),
               struct.pack("<I", 0x100001) + u16(s.add("Plugin")) + u16(s.add("Fake")) + u16(1 << 2 | 1)
               + u16(1) + u16(1)],
        0x0A: [u16(parent) + u16(s.add(n)) + u16(b.add(sig)) for parent, n, sig in memberrefs],
        0x0C: [u16(parent) + u16(ctor) + u16(b.add(value)) for parent, ctor, value in attrs],
        0x20: [struct.pack("<IHHHHI", 0x8004, 1, 0, 0, 0, 0) + u16(0) + u16(s.add("FakePlugin")) + u16(0)],
        0x23: [struct.pack("<HHHHI", 5, 4, 0, 0, 0) + u16(0) + u16(s.add("BepInEx")) + u16(0) + u16(0),
               struct.pack("<HHHHI", 0, 0, 0, 0, 0) + u16(0) + u16(s.add("UnityEngine.CoreModule")) + u16(0)
               + u16(0)],
    }
    tables = {t: rows for t, rows in tables.items() if rows}      # a table with no rows isn't in the image
    tilde = struct.pack("<IBBBBQQ", 0, 2, 0, 0, 1, sum(1 << t for t in tables), 0x16003301FA00)
    tilde += b"".join(struct.pack("<I", len(tables[t])) for t in sorted(tables))
    tilde += b"".join(b"".join(tables[t]) for t in sorted(tables))
    streams = [("#~", _pad4(tilde)), ("#Strings", _pad4(s.data)), ("#US", _pad4(b"\0")),
               ("#GUID", hashlib.md5(str(guid).encode("utf-8")).digest()), ("#Blob", _pad4(b.data))]
    version = _pad4(b"v4.0.30319\0")
    root = struct.pack("<IHHII", 0x424A5342, 1, 1, 0, len(version)) + version + struct.pack("<HH", 0, len(streams))
    names = [_pad4(n.encode("ascii") + b"\0") for n, _ in streams]
    offset = len(root) + sum(8 + len(n) for n in names)
    headers, body = b"", b""
    for (_, data), name in zip(streams, names):
        headers += struct.pack("<II", offset + len(body), len(data)) + name
        body += data
    metadata = root + headers + body

    text_rva, file_align, sect_align = 0x2000, 0x200, 0x2000
    text = struct.pack("<IHHIII", 72, 2, 5, text_rva + 72, len(metadata), 1) + b"\0" * 52 + metadata
    raw_size = -(-len(text) // file_align) * file_align
    dos = bytearray(0x80)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x80)
    coff = struct.pack("<HHIIIHH", 0x14C, 1, 0, 0, 0, 224, 0x2102)
    opt = bytearray(224)
    struct.pack_into("<HBBIIIIIII", opt, 0, 0x10B, 8, 0, raw_size, 0, 0, 0, text_rva, 0, 0x10000000)
    struct.pack_into("<II", opt, 32, sect_align, file_align)
    struct.pack_into("<HHHHHH", opt, 40, 4, 0, 0, 0, 4, 0)
    struct.pack_into("<III", opt, 56, text_rva + -(-len(text) // sect_align) * sect_align, 0x200, 0)
    struct.pack_into("<HH", opt, 68, 3, 0x8540)
    struct.pack_into("<IIIIII", opt, 72, 0x100000, 0x1000, 0x100000, 0x1000, 0, 16)
    struct.pack_into("<II", opt, 96 + 14 * 8, text_rva, 72)        # the CLI header's data directory
    section = struct.pack("<8sIIIIIIHHI", b".text", len(text), text_rva, raw_size, 0x200, 0, 0, 0, 0, 0x60000020)
    head = bytes(dos) + b"PE\0\0" + coff + bytes(opt) + section
    put(Path(path), head + b"\0" * (0x200 - len(head)) + text + b"\0" * (raw_size - len(text)))


# (name, version, dependencies as mods.yml writes them, enabled)
FAKE_MODS = (
    ("bbepis-BepInExPack", "5.4.2121", (), True),
    ("RiskofThunder-HookGenPatcher", "1.2.3", (), True),
    ("RiskofThunder-BepInEx_GUI", "3.0.3", ("bbepis-BepInExPack-5.4.2121",), True),
    ("RiskofThunder-R2API_Core", "5.1.5", ("RiskofThunder-HookGenPatcher-1.2.3", "RiskofThunder-BepInEx_GUI-3.0.3"),
     True),
    ("amogus_lovers-StandaloneAncientScepter", "1.1.38",
     ("RiskofThunder-R2API_Core-5.1.5", "bbepis-BepInExPack-5.4.2121"), True),
    ("IHarbHD-DebugToolkit", "3.15.0", (), True),
    ("Fake-StartInBazaar", "1.0.0", (), True),
    ("Other-CoreLib", "1.0.0", (), True),
    ("Fake-Disabled", "2.0.0", (), False),
)
SCEPTER_GUID = "com.DestroyedClone.AncientScepter"

# CRLF, and every value the lab sets starts out the other way
BEPINEX_CFG = (b"[Caching]\r\n\r\n## Enable/disable assembly metadata cache\r\n# Setting type: Boolean\r\n"
               b"EnableAssemblyCache = true\r\n\r\n"
               b"[Logging]\r\n\r\nUnityLogListening = false\r\nLogConsoleToUnityLog = false\r\n\r\n"
               b"[Logging.Console]\r\n\r\n## Enables showing a console for log output.\r\nEnabled = true\r\n"
               b"LogLevels = Fatal, Error, Warning, Message, Info\r\n\r\n"
               b"[Logging.Disk]\r\n\r\nWriteUnityLog = false\r\nAppendLog = true\r\nEnabled = true\r\n"
               b"LogLevels = Fatal, Error, Warning, Message, Info\r\n")
GUI_CFG = (b"[Settings]\r\n\r\n## Enable the custom BepInEx GUI\r\n# Setting type: Boolean\r\n"
           b"Enable BepInEx GUI = true\r\n\r\nClose Window When Game Loaded = false\r\n")
BUILD_FILES = {"RunPilot.Guard.dll": b"MZ guard stub", "RunPilot.dll": b"MZ plugin stub",
               "RunPilot.Core.dll": b"MZ core stub"}


def mods_entry(name, version, deps=(), enabled=True):
    """One mods.yml entry, shaped like the mod manager's."""
    major, minor, patch = (int(x) for x in version.split("."))
    owner, display = name.split("-", 1)
    return {"manifestVersion": 1, "name": name, "authorName": owner, "websiteUrl": "", "displayName": display,
            "description": "fake", "gameVersion": "0", "networkMode": "both", "packageType": "other",
            "installMode": "managed", "installedAtTime": 1764000000000, "loaders": [],
            "dependencies": list(deps), "incompatibilities": [], "optionalDependencies": [],
            "versionNumber": {"major": major, "minor": minor, "patch": patch}, "enabled": enabled}


def write_mods(profile, entries):
    put(Path(profile) / "mods.yml", yaml.safe_dump(list(entries), sort_keys=False, allow_unicode=True).encode("utf-8"))


def add_package(profile, name, version, deps=(), enabled=True):
    """Adds an entry to profile's mods.yml (its files are the caller's)."""
    path = Path(profile) / "mods.yml"
    write_mods(profile, yaml.safe_load(path.read_text("utf-8")) + [mods_entry(name, version, deps, enabled)])


def make_fake_default(paths):
    """Writes the mod manager's profile "Default" (on top of make_world's Some-Mod folder) and returns its folder."""
    prof = paths.tmm_profiles / "Default"
    bx = prof / "BepInEx"
    put(prof / "winhttp.dll", b"MZ doorstop")
    put(prof / "doorstop_config.ini", b"[General]\r\nenabled=true\r\n")
    put(prof / ".doorstop_version", b"4\r\n")
    put(prof / "_state" / "installed.json", b"{}")
    put(bx / "core" / "BepInEx.dll", b"MZ core BepInEx")
    put(bx / "core" / "BepInEx.Preloader.dll", b"MZ core preloader")
    put(bx / "core" / "Other-CoreLib" / "CoreLib.dll", b"MZ core lib")
    put(bx / "patchers" / "RiskofThunder-HookGenPatcher" / "BepInEx.MonoMod.HookGenPatcher.dll", b"MZ hookgen")
    put(bx / "patchers" / "RiskofThunder-BepInEx_GUI" / "BepInEx.GUI.Loader.dll", b"MZ gui loader")
    put(bx / "patchers" / "RiskofThunder-BepInEx_GUI" / "BepInEx.GUI" / "bepinex_gui.exe", b"MZ gui exe")
    put(bx / "patchers" / "Mentalize-SomePatch" / "SomePatch.dll", b"MZ unlisted patch")
    make_plugin_dll(bx / "plugins" / "RiskofThunder-R2API_Core" / "R2API.Core" / "R2API.Core.dll", "com.bepis.r2api")
    make_plugin_dll(bx / "plugins" / "amogus_lovers-StandaloneAncientScepter" / "AncientScepter.dll", SCEPTER_GUID,
                    deps=["com.bepis.r2api"])
    put(bx / "plugins" / "amogus_lovers-StandaloneAncientScepter" / "lang" / "en.json", b'{"x": "y"}')
    make_plugin_dll(bx / "plugins" / "IHarbHD-DebugToolkit" / "DebugToolkit.dll", "iHarbHD.DebugToolkit")
    make_plugin_dll(bx / "plugins" / "Fake-StartInBazaar" / "StartInBazaar.dll", "fake.startinbazaar")
    put(bx / "plugins" / "Fake-Disabled" / "Disabled.dll.old", b"MZ disabled")
    put(bx / "plugins" / "MMHOOK" / "MMHOOK_RoR2.dll", b"MZ hooks")
    put(bx / "config" / "BepInEx.cfg", BEPINEX_CFG)
    put(bx / "config" / "BepInEx.GUI.cfg", GUI_CFG)
    put(bx / "config" / (SCEPTER_GUID + ".cfg"), b"[General]\r\nEnabled = true\r\n")
    put(bx / "config" / "sub" / "data.json", b"{}")
    put(bx / "LogOutput.log", b"a log")
    put(bx / "cache" / "chainloader_typeloader.dat", b"a cache")
    write_mods(prof, [mods_entry(n, v, d, e) for n, v, d, e in FAKE_MODS])
    return prof


def set_version(profile, name, version):
    """Has the mod manager put another version of a listed package into profile's mods.yml."""
    entries = yaml.safe_load((Path(profile) / "mods.yml").read_text("utf-8"))
    next(e for e in entries if e["name"] == name)["versionNumber"] = mods_entry(name, version)["versionNumber"]
    write_mods(profile, entries)


def make_updates_profile(paths, bumps, name="Updates"):
    """A second mod-manager profile: Default with the packages in bumps, {name: version}, at that version, and nothing
    the mod manager doesn't list. Each DLL of those is one byte longer, so it is told from the old one."""
    old, prof = paths.tmm_profiles / "Default", paths.tmm_profiles / name
    shutil.copytree(old, prof)
    listed = {e["name"] for e in yaml.safe_load((prof / "mods.yml").read_text("utf-8"))}
    for root in ("plugins", "patchers"):
        for folder in (prof / "BepInEx" / root).iterdir():
            if folder.is_dir() and folder.name not in listed:
                shutil.rmtree(folder)
    for package, version in bumps.items():
        set_version(prof, package, version)
        for dll in (prof / "BepInEx").glob("*/%s/**/*.dll" % package):
            dll.write_bytes(dll.read_bytes() + b"\0")
    return prof


def make_build_dir(root):
    """A stand-in for plugin\\out holding RunPilot's three DLLs."""
    build = Path(root) / "build"
    for name, data in BUILD_FILES.items():
        put(build / name, data)
    return build


# --- Task 11: the save set around a make_world tree ---------------------------------------------------------

EMPTY_CHECK = {"changed": [], "added": [], "removed": [], "lastWriteChanged": False, "deviceId": "unchanged",
               "unityKeyAppeared": False,
               "early": {"changed": [], "added": [], "removed": [], "lastWriteChanged": False}}
EMPTY_DIFF = {"changed": [], "added": [], "removed": [], "steam": [], "registry": EMPTY_CHECK, "guard": []}


def remotecache_text(remote_dir, change=417):
    """A remotecache.vdf shaped like Steam's for the files under remote_dir: tabs, LF line ends, a SHA-1 per file."""
    lines = ['"632360"', "{", '\t"ChangeNumber"\t\t"%d"' % change, '\t"OSType"\t\t"0"']
    for path in sorted(p for p in Path(remote_dir).rglob("*") if p.is_file()):
        data = path.read_bytes()
        lines += ['\t"%s"' % path.relative_to(remote_dir).as_posix(), "\t{",
                  '\t\t"root"\t\t"0"', '\t\t"size"\t\t"%d"' % len(data), '\t\t"localtime"\t\t"1765000000"',
                  '\t\t"time"\t\t"1765000000"', '\t\t"remotetime"\t\t"1765000000"',
                  '\t\t"sha"\t\t"%s"' % hashlib.sha1(data).hexdigest(), '\t\t"syncstate"\t\t"1"',
                  '\t\t"persiststate"\t\t"0"', '\t\t"platformstosync2"\t\t"-1"', "\t}"]
    return "\n".join(lines + ["}"]) + "\n"


def make_saves(paths):
    """Adds the rest of the save set to a make_world tree: Steam's remote cache and stats, the run history,
    LocalLow and the game's own top-level files, plus a file in a subfolder of each top-only folder."""
    put(paths.app_user_dir / "remotecache.vdf", remotecache_text(paths.remote_dir).encode("utf-8"))
    put(paths.run_history_dir / "run-a.xml", b"<RunReport>a</RunReport>\r\n")
    put(paths.run_history_dir / "run-b.xml", b"<RunReport>b</RunReport>\r\n")
    put(paths.locallow / "Player.log", b"Initialize engine version\r\n")
    put(paths.locallow / "ProperSave" / "save.json", b'{"stage": 3}')
    put(paths.stats_bin, b"\x00\x01stats")
    put(paths.game_dir / "UnityPlayer.dll", b"MZ unity")
    put(paths.game_dir / "BepInEx" / "core" / "BepInEx.dll", b"MZ bepinex")
    data = paths.game_dir / (config.GAME_NAME + "_Data")
    put(data / "globalgamemanagers", b"unity data")
    put(data / "Managed" / "RoR2.dll", b"MZ ror2")
