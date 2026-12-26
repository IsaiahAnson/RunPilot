r"""Lab profiles: copies of a mod-manager profile in <lab>\profiles\<name> that RunPilot launches.

A minimal profile holds the named packages and their dependencies. A mirror holds every enabled package of the
source, plus the package folders that sit there without a mods.yml entry (local builds). Both get RunPilot's
guard and plugin, the lab's logging settings and a marker, runpilot.profile.json, recording what went in.

The source profile is only read. Every source file and folder is checked before anything is copied: no link,
no junction and no file with a second hard link. A new profile is built in a temp folder beside its final place
and swapped in, so a failed create or replace leaves any old profile as it was.

Packages that may write outside the profile (network mods, a named game-root writer, and code that asks Unity
for persistentDataPath) are found by reading each DLL's .NET metadata. They are turned off by renaming their
DLLs to *.dll.old, except a persist writer that loads after RunPilot, whose writes RunPilot redirects.
"""

import contextlib
import hashlib
import os
import re
import shutil
import stat
import struct
import threading
import uuid
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path, PureWindowsPath

import yaml

from . import config, games, jsonio, lab
from .fsutil import READONLY, REPARSE, plain_dir, plain_file, retrying, strictly_under, unlink

MARKER = "runpilot.profile.json"
RUNPILOT_GUID = "com.Mentalize.RunPilot"
RUNPILOT_FOLDER = "RunPilot"
BUILD_FILES = (("guard", "patchers", "RunPilot.Guard.dll"), ("dll", "plugins", "RunPilot.dll"),
               ("core", "plugins", "RunPilot.Core.dll"))
EXCLUDED = ("RiskofThunder-BepInEx_GUI", "Mentalize-CompatShield", "Local-CompatShield")
NEVER_COPIED = ("MMHOOK", RUNPILOT_FOLDER)     # HookGenPatcher rebuilds MMHOOK on launch; RunPilot installs its own
CONTAMINATING = ("StartInBazaar", "StartBonusMod", "LobbyVotesSave", "ProperSave", "AutoBuyShop", "AutoSprint")
ROOT_FILES = ("winhttp.dll", "doorstop_config.ini", ".doorstop_version")
PACKAGE_ROOTS = ("plugins", "patchers", "monomod")
SIDELOAD_ROOTS = (("OneDrive", "Desktop", "RoR2 Mod Watcher"), ("Projects",))
GUI_EXE = "bepinex_gui.exe"
MMHOOK_FILE = "BepInEx/plugins/MMHOOK/MMHOOK_RoR2.dll"       # HookGenPatcher generates it for the game's RoR2.dll
READERS = 8                    # threads that read files: a cold file costs its open, about a tenth of a second each
READ_CHUNK = 1 << 18
READ_CLOSE_S = 1               # leaving a read_ahead waits this long at most for the reads under way to close
LAB_CONFIG = (       # (file in BepInEx\config, section, key, value), applied in this order
    ("BepInEx.cfg", "Logging.Console", "Enabled", "false"),
    ("BepInEx.cfg", "Logging", "UnityLogListening", "true"),
    ("BepInEx.cfg", "Logging.Disk", "Enabled", "true"),
    ("BepInEx.cfg", "Logging.Disk", "WriteUnityLog", "true"),
    ("BepInEx.cfg", "Logging.Disk", "LogLevels", "All"),
    ("BepInEx.cfg", "Logging.Disk", "AppendLog", "false"),
    ("BepInEx.GUI.cfg", "Settings", "Enable BepInEx GUI", "false"),
)
ARROW = "→"

_RESERVED = re.compile(r"con|prn|aux|nul|com[0-9]|lpt[0-9]")
_PACKAGE_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.]*-[A-Za-z0-9_][A-Za-z0-9_.-]*")
_VERSIONED_RE = re.compile(r"(.+)-\d+\.\d+\.\d+")
MD5_RE = re.compile(r"[0-9A-Fa-f]{32}")
_BAD_PART_RE = re.compile(r'[<>:"|?*\x00-\x1f]')
_SECTION_RE = re.compile(r"\s*\[([^\]]*)\]\s*")
_KEY_RE = re.compile(r"(\s*)([^=#\[\s][^=]*?)\s*=\s*(.*?)\s*")
_DEFAULT_RE = re.compile(r"# Default value:(.*)")
_BOM = b"\xef\xbb\xbf"

Mod = namedtuple("Mod", "name version enabled deps")
Sideload = namedtuple("Sideload", "src dest_rel md5")
DllScan = namedtuple("DllScan", "plugins persist")
_Load = namedtuple("_Load", "data parts name shown md5 sha256")


class ProfileError(Exception):
    """A profile that can't be made, changed or checked as asked. A failed create or toggle has changed nothing."""


@contextlib.contextmanager
def _file_errors(what):
    """Turns an OSError in here, or in the function this decorates, into a ProfileError that says what went wrong and
    names the file, without its path: that holds the user's name."""
    try:
        yield
    except OSError as e:
        name = Path(str(e.filename or "")).name
        why = e.strerror or type(e).__name__
        if isinstance(e, PermissionError):
            why += "; does another program have it open?"
        raise ProfileError("%s: %s%s" % (what, name and name + ": ", why)) from None


# ---- names and mods.yml --------------------------------------------------------------------------------

def check_name(name):
    """Raises ProfileError unless name is a lab profile name: 1 to 32 of a-z, 0-9 and -, not starting with -,
    and not a Windows device name."""
    if not isinstance(name, str) or not lab.PROFILE_RE.fullmatch(name):
        raise ProfileError("a profile name is 1 to 32 lowercase letters, digits and hyphens, not starting "
                           "with a hyphen: %r" % (name,))
    if _RESERVED.fullmatch(name):
        raise ProfileError("%s is a Windows device name" % name)


def read_mods(profile_dir):
    """The packages in profile_dir's mods.yml, in its order. A missing `enabled` means enabled."""
    return _read_mods(profile_dir)[0]


def _read_mods(profile_dir):
    try:
        entries = yaml.safe_load((Path(profile_dir) / "mods.yml").read_text("utf-8-sig"))
    except FileNotFoundError:
        raise ProfileError("the source profile has no mods.yml") from None
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ProfileError("can't read the source profile's mods.yml (%s)" % type(e).__name__) from None
    entries = [] if entries is None else entries
    if not isinstance(entries, type([])):
        raise ProfileError("the source profile's mods.yml isn't a list of packages")
    mods = []
    for entry in entries:
        try:
            name = entry["name"]
            v = entry["versionNumber"]
            version = "%d.%d.%d" % (int(v["major"]), int(v["minor"]), int(v["patch"]))
            deps = entry.get("dependencies") or []
            enabled = bool(entry.get("enabled", True))
        except (TypeError, KeyError, ValueError, AttributeError):
            raise ProfileError("mods.yml has an entry RunPilot can't read") from None
        if not (isinstance(name, str) and _PACKAGE_RE.fullmatch(name) and ".." not in name
                and not name.endswith(".")):
            raise ProfileError("mods.yml names a package RunPilot won't use as a folder name: %r" % (name,))
        if not isinstance(deps, type([])) or not all(isinstance(d, str) for d in deps):
            raise ProfileError("%s has dependencies RunPilot can't read" % name)
        mods.append(Mod(name, version, enabled, [*deps]))
    return mods, entries


def closure(mods, wanted, excluded=None):
    """The packages in wanted and everything they depend on, in mods' order. Dependencies are followed
    breadth-first by base name (Owner-Name-1.2.3 is Owner-Name). EXCLUDED packages are left out."""
    return _closure(mods, wanted, excluded)[0]


def _closure(mods, wanted, excluded=None):
    by_name = {m.name: m for m in mods}
    for name in wanted:
        if _is_excluded(name, excluded):
            raise ProfileError("%s is left out of every lab profile" % name)
    keep, left_out, missing, seen = set(), [], [], set()
    todo = [(name, None) for name in wanted]
    while todo:
        name, needed_by = todo.pop(0)
        if name in seen:
            continue
        seen.add(name)
        if _is_excluded(name, excluded):
            left_out.append(name)
            continue
        mod = by_name.get(name)
        if mod is None:
            missing.append(name if needed_by is None else "%s (needed by %s)" % (name, needed_by))
            continue
        keep.add(name)
        todo.extend((_base_name(dep), name) for dep in mod.deps)
    if missing:
        raise ProfileError("not in the source profile: %s" % ", ".join(missing))
    in_source = [m.name for m in mods if m.name in left_out]
    return [m for m in mods if m.name in keep], in_source + [n for n in left_out if n not in by_name]


def _base_name(dep):
    m = _VERSIONED_RE.fullmatch(dep)
    return m.group(1) if m else dep


_EXCLUDED_CASEFOLDED = frozenset({e.casefold() for e in EXCLUDED})


def _is_excluded(name, excluded=None):
    pool = EXCLUDED if excluded is None else excluded
    if pool == EXCLUDED:
        return name.casefold() in _EXCLUDED_CASEFOLDED
    return name.casefold() in {e.casefold() for e in pool}


# ---- creating a profile ----------------------------------------------------------------------------------

@_file_errors("couldn't build the profile")
def create(paths, name, kind, source, packages, sideloads=(), replace=False, build_dir=None, check_only=False,
           take=None):
    r"""Builds lab profile `name` from the mod-manager profile `source` and returns its marker.

    kind "minimal" copies `packages` and their closure; "mirror" copies every enabled package (and takes no
    package list). Sideloads add local builds. With replace an existing profile is swapped for the new one
    once the new one is complete; without it an existing profile is an error. With check_only nothing is made:
    it refuses what it would refuse before the first copy, and returns None.

    take, {"from": another mod-manager profile, "packages": [names]}, has a mirror hold those packages as that
    profile has them, also ones the source doesn't have. BepInEx and every setting stay the source's.
    """
    check_name(name)
    if paths.spec.mod_manager.provider == "none":
        return _create_unmodded(paths, name, replace=replace, check_only=check_only)
    if kind not in ("minimal", "mirror"):
        raise ProfileError("a profile's kind is minimal or mirror, not %r" % (kind,))
    if isinstance(packages, (str, bytes)):
        raise ProfileError("packages is a list of package names, not one string")
    requested = [*packages] if packages else []
    if kind == "minimal" and not requested:
        raise ProfileError("a minimal profile needs at least one package")
    if kind == "mirror" and requested:
        raise ProfileError("a mirror copies every enabled package, so it takes no package list")
    if take is not None and kind != "mirror":
        raise ProfileError("only a mirror can take packages from another profile")
    chosen, entries, copies, unlisted, left_out, take = _planned(paths, kind, source, requested, take)
    build = _build_files(paths, build_dir)
    loads = _check_sideloads(paths, sideloads)

    root = paths.lab_root / "profiles"
    final = root / name
    old = os.path.lexists(final)
    if old and not replace:
        raise ProfileError("profile %s already exists; replace it to build it again" % name)
    if old:
        _collect(final, [], [])               # a link or junction anywhere in it stops the replace here
    config.assert_writable(paths, root)
    if check_only:
        return None
    root.mkdir(parents=True, exist_ok=True)
    temp = root / (".%s.%s.new" % (name, uuid.uuid4().hex[:8]))
    try:
        config.assert_writable(paths, temp)
        temp.mkdir()
        marker = _fill(paths, temp, kind, source, requested, chosen, entries, unlisted, left_out, copies, build, loads,
                       take)
        _swap(paths, temp, final, name, old)
    except BaseException:
        with contextlib.suppress(OSError, ProfileError):
            if os.path.lexists(temp):
                _remove_tree(paths, temp, name)
        raise
    return marker


def _planned(paths, kind, source, requested, take):
    """(chosen, entries, copies, unlisted, left_out, take) for a profile that create would build now."""
    src = _source_dir(paths, source)
    mods, entries = _read_mods(src)
    excluded_list = paths.spec.mod_manager.excluded_packages
    if kind == "minimal":
        chosen, excluded = _closure(mods, requested, excluded_list)
        disabled = [m.name for m in chosen if not m.enabled]
        if disabled:
            raise ProfileError("disabled in the source profile: %s" % ", ".join(disabled))
    else:
        chosen = [m for m in mods if m.enabled and not _is_excluded(m.name, excluded_list)]
        excluded = [m.name for m in mods if m.enabled and _is_excluded(m.name, excluded_list)]
    if take is None:
        copies, unlisted, left_out = _plan(src, mods, chosen, kind == "mirror", excluded_list)
    else:
        taken, taken_entries, taken_copies, taken_left_out = _take(paths, source, take)
        own = [m for m in chosen if m.name not in taken]
        copies, unlisted, left_out = _plan(src, mods + [*taken.values()], own, True, excluded_list)
        copies, left_out = copies + taken_copies, left_out + taken_left_out
        place = {m.name: i for i, m in enumerate(mods)}
        chosen = sorted(own + [*taken.values()], key=lambda m: place.get(m.name, len(place)))
        entries = [e for e in entries if e["name"] not in taken] + taken_entries
        entries.sort(key=lambda e: place.get(e["name"], len(place)))
        take = {"from": take["from"], "packages": {name: mod.version for name, mod in taken.items()}}
    return chosen, entries, copies, unlisted, excluded + left_out, take


def _mirror_additions(marker, src, mods, other, other_mods, taken, excluded):
    """Reapply the copy rules to the package lists verify already read. Only the main source supplies
    unlisted folders and the loader. A package taken from another profile comes entirely from there."""
    known = set(marker.get("packages", {}))
    own = [m for m in mods if m.name in known and m.name.casefold() not in taken]
    selected = [m for m in other_mods if m.name.casefold() in taken]
    copies = _plan(src, mods + selected, own, True, excluded)[0]
    if selected:
        others = _plan(other, other_mods, selected, False, excluded)[0]
        copies.extend(c for c in others if (package_of(c[1]) or "").casefold() in taken)
    got = {rel.casefold() for rel in marker.get("files", {})}
    got.update(("BepInEx/" + s["dest"]).casefold() for s in marker.get("sideloads", []))
    return [rel for _, rel, hashed in copies if hashed and rel.casefold() not in got]


def has_plugin(profile_dir, name):
    """Whether package name of a mod-manager profile has a plugin, which the game lists once it is loaded. A library or a
    patcher has none."""
    folder = Path(profile_dir) / "BepInEx" / "plugins" / name
    return plain_dir(folder) and any(scan_dll(path).plugins for path in _files_under(folder)
                                     if path.name.casefold().endswith(".dll"))


def _take(paths, source, take):
    """({name: Mod}, their mods.yml entries, copies, left_out) for the packages that take names, the last two as _plan
    gives them. Only what is in a package's own folders counts: BepInEx's files and the settings are the source's."""
    other, names = take["from"], [*take["packages"]]
    excluded_list = paths.spec.mod_manager.excluded_packages
    if not names:
        raise ProfileError("take names no package")
    src = _source_dir(paths, other)
    if other.casefold() == source.casefold():
        raise ProfileError("packages are taken from another profile than the source")
    try:
        mods, entries = _read_mods(src)
        taken = {m.name: m for m in mods if m.name in names}
        for problem, found in (
                ("left out of every lab profile", [n for n in names if _is_excluded(n, excluded_list)]),
                ("not in %s" % other, [n for n in names if n not in taken]),
                ("disabled in %s" % other, [n for n, m in taken.items() if not m.enabled]),
                ("no folder of its own in %s" % other, [n for n in names if not own_folder(src, n)])):
            if found:
                raise ProfileError("%s: %s" % (problem, ", ".join(found)))
        copies, _, left_out = _plan(src, mods, [*taken.values()], False, excluded_list)
    except ProfileError as e:
        raise ProfileError("can't take packages from %s: %s" % (other, e)) from None
    wanted = {name.casefold() for name in taken}
    return (taken, [e for e in entries if e["name"] in taken],
            [copy for copy in copies if copy[2] and (package_of(copy[1]) or "").casefold() in wanted], left_out)


def own_folder(profile_dir, name):
    """Whether package name has a folder of its own in a mod-manager profile. BepInEx itself has none."""
    return any(plain_dir(Path(profile_dir) / "BepInEx" / root / name) for root in PACKAGE_ROOTS + ("core",))


def _source_dir(paths, source):
    if (not isinstance(source, str) or source in ("", ".", "..") or any(c in source for c in "\\/:")
            or not plain_dir(paths.tmm_profiles / source)):
        raise ProfileError("no mod-manager profile named %r" % (source,))
    return paths.tmm_profiles / source


def _plan(src, mods, chosen, mirror, excluded_list=None):
    """(copies, unlisted, left_out) for a new profile. copies are (source file, rel, hashed) with rel relative to
    the profile and written with "/"; config files aren't hashed, since mods rewrite them. unlisted names the
    package folders a mirror copies without a mods.yml entry. left_out lists, in this order, the EXCLUDED
    package folders a mirror found without an entry, RunPilot folders it found, the loose files in plugins,
    patchers and monomod, and the BepInEx GUI exes inside copied folders, each relative to BepInEx."""
    copies, unlisted, excluded_folders, runpilot_dirs, loose, gui = [], [], [], [], [], []
    for name in ROOT_FILES:
        _plan_file(src / name, name, copies, required=True)
    bx = src / "BepInEx"
    _need_plain_dir(bx, "BepInEx")
    listed = {m.name.casefold() for m in mods}
    wanted = {m.name.casefold() for m in chosen}
    never = {n.casefold() for n in NEVER_COPIED}

    def copied(root, folder_name):
        cf = folder_name.casefold()
        if cf == RUNPILOT_FOLDER.casefold():
            if mirror:
                runpilot_dirs.append("%s/%s" % (root, folder_name))
            return False
        if cf in never:
            return False
        if cf in wanted:
            return True
        if mirror and cf not in listed:
            if _is_excluded(folder_name, excluded_list):
                excluded_folders.append(folder_name)
                return False
            unlisted.append(folder_name)
            return True
        return False

    core = bx / "core"
    _need_plain_dir(core, "BepInEx/core")
    for entry in _entries(core):
        rel = "BepInEx/core/" + entry.name
        if _is_dir(entry.path):
            if copied("core", entry.name):
                _plan_tree(Path(entry.path), rel, copies, gui)
        else:
            _plan_file(Path(entry.path), rel, copies)
    if os.path.lexists(bx / "config"):
        config_files = []
        _plan_tree(bx / "config", "BepInEx/config", config_files, gui)
        copies.extend((s, rel, False) for s, rel, _ in config_files)
    for root in PACKAGE_ROOTS:
        base = bx / root
        if not os.path.lexists(base):
            continue
        _need_plain_dir(base, "BepInEx/" + root)
        for entry in _entries(base):
            if _is_dir(entry.path):
                if copied(root, entry.name):
                    _plan_tree(Path(entry.path), "BepInEx/%s/%s" % (root, entry.name), copies, gui)
            elif mirror:
                loose.append("%s/%s" % (root, entry.name))
    unlisted = sorted(set(unlisted), key=str.casefold)
    return copies, unlisted, sorted(set(excluded_folders), key=str.casefold) + runpilot_dirs + loose + gui


def _entries(folder):
    return sorted(os.scandir(folder), key=lambda e: e.name.casefold())


def _is_dir(path):
    return stat.S_ISDIR(os.lstat(path).st_mode)


def _need_plain_dir(path, rel):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise ProfileError("the source profile has no %s folder" % rel) from None
    if st.st_file_attributes & REPARSE:
        raise ProfileError("the source profile holds a link or junction: %s" % rel)
    if not stat.S_ISDIR(st.st_mode):
        raise ProfileError("the source profile's %s isn't a folder" % rel)


def _plan_file(path, rel, out, required=False):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if required:
            raise ProfileError("the source profile has no %s" % rel) from None
        return
    if st.st_file_attributes & REPARSE:
        raise ProfileError("the source profile holds a link or junction: %s" % rel)
    if not stat.S_ISREG(st.st_mode):
        raise ProfileError("the source profile's %s isn't a file" % rel)
    if st.st_nlink > 1:
        raise ProfileError("the source profile holds a file with a second hard link: %s" % rel)
    out.append((Path(path), rel, True))


def _plan_tree(folder, rel, out, gui):
    _need_plain_dir(folder, rel)
    for entry in _entries(folder):
        child = rel + "/" + entry.name
        st = os.lstat(entry.path)
        if st.st_file_attributes & REPARSE:
            raise ProfileError("the source profile holds a link or junction: %s" % child)
        if stat.S_ISDIR(st.st_mode):
            _plan_tree(Path(entry.path), child, out, gui)
        elif entry.name.casefold() == GUI_EXE:
            gui.append(child[len("BepInEx/"):])
        else:
            _plan_file(Path(entry.path), child, out)


def _expected_build_files(paths):
    """[(key, root, dest_name, kind, source)] for this game's RunPilot connector files.
    kind is 'build' (under plugin/out or build_dir) or 'repo' (relative to repo root)."""
    mm = paths.spec.mod_manager
    plugin_dll = mm.plugin_dll or ("RunPilot.dll" if paths.game == games.DEFAULT_GAME else "RunPilot.Unity.Host.dll")
    items = [
        ("guard", "patchers", "RunPilot.Guard.dll", "build", "RunPilot.Guard.dll"),
        ("dll", "plugins", plugin_dll, "build", plugin_dll),
        ("core", "plugins", "RunPilot.Core.dll", "build", "RunPilot.Core.dll"),
    ]
    if mm.adapter_dll:
        items.append(("adapter", "plugins", mm.adapter_dll, "build", mm.adapter_dll))
    if mm.guard_manifest:
        items.append(("manifest", "patchers", "guard-manifest.json", "repo", mm.guard_manifest))
    return items


@_file_errors("can't read RunPilot's build")
def _build_files(paths, build_dir):
    """{key: (root, file name, bytes)} for this game's RunPilot connector files; ProfileError names a missing one."""
    build = Path(build_dir) if build_dir is not None else Path(paths.repo_root) / "plugin" / "out"
    repo = Path(paths.repo_root)
    if not (repo / "games").is_dir():
        repo = games.REPO_ROOT
    found = {}
    for key, root, dest_name, kind, source in _expected_build_files(paths):
        if kind == "build":
            path = build / source
            if not plain_file(path):
                raise ProfileError("the RunPilot build has no %s; run tools/build.ps1" % source)
        else:
            path = repo.joinpath(*source.split("/"))
            if not plain_file(path):
                raise ProfileError("the game's guard manifest is missing: %s" % source)
        found[key] = (root, dest_name, retrying(path.read_bytes))         # a build that is finishing still holds it
    return found


def build_shas(paths, build_dir=None):
    """{key: sha256} for RunPilot's current build, as a marker's runpilot has them."""
    return {key: hashlib.sha256(data).hexdigest() for key, (_, _, data) in _build_files(paths, build_dir).items()}


def _home(paths):
    return config.home_dir(paths)


@_file_errors("can't read the sideload")
def _check_sideloads(paths, sideloads):
    home = Path(os.path.realpath(_home(paths)))
    roots = [os.path.realpath(home.joinpath(*parts)) for parts in SIDELOAD_ROOTS]
    loads, dests = [], set()
    for item in sideloads:
        if not isinstance(item, Sideload):
            raise ProfileError("a sideload is a profiles.Sideload(src, dest_rel, md5)")
        real = os.path.realpath(item.src)
        shown = Path(str(item.src)).name
        if not any(strictly_under(real, r) for r in roots):
            raise ProfileError("a sideload comes from %%USERPROFILE%%\\Projects or the RoR2 Mod Watcher folder, "
                               "and %s doesn't" % shown)
        try:
            st = os.lstat(real)
        except FileNotFoundError:
            raise ProfileError("sideload %s doesn't exist" % shown) from None
        if st.st_file_attributes & REPARSE or not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            raise ProfileError("sideload %s isn't a plain file with one name" % shown)
        parts = _rel_parts(item.dest_rel)
        if len(parts) < 2 or parts[0].casefold() not in PACKAGE_ROOTS or parts[1].casefold() == "runpilot":
            raise ProfileError("a sideload goes into a package folder under plugins, patchers or monomod, "
                               "not %r" % (item.dest_rel,))
        parts = [parts[0].casefold()] + parts[1:]
        data = retrying(Path(real).read_bytes)
        md5 = hashlib.md5(data).hexdigest()
        if item.md5 is not None and md5 != str(item.md5).lower():
            raise ProfileError("sideload %s has md5 %s, not %s" % (shown, md5, item.md5))
        dest = "/".join(parts + [Path(real).name]).casefold()
        if dest in dests:
            raise ProfileError("two sideloads go to %s" % dest)
        dests.add(dest)
        loads.append(_Load(data, parts, Path(real).name, "~/" + Path(os.path.relpath(real, home)).as_posix(),
                           md5, hashlib.sha256(data).hexdigest()))
    return loads


def sideload_dest(item):
    """The place of a Sideload as a marker names it: its folder under BepInEx and its file name."""
    return "/".join(_rel_parts(item.dest_rel) + [Path(os.path.realpath(item.src)).name])


def asked_sideload(paths, item):
    """(dest, item) for a Sideload that is asked for: its place, and its md5 filled in. One without an md5 asks for
    the file as it is now, which is read under create's rules."""
    md5 = item.md5 if item.md5 is not None else _check_sideloads(paths, [item])[0].md5
    return sideload_dest(item), item._replace(md5=md5.lower())


def _rel_parts(rel):
    """rel, a path relative to a profile's BepInEx folder, as its parts with . and .. worked out.
    ProfileError when it's absolute, names a drive, leaves the folder or holds a character Windows refuses."""
    if not isinstance(rel, str):
        raise ProfileError("a path inside the profile is text, not %r" % (rel,))
    pure = PureWindowsPath(rel)
    if pure.drive or pure.root:
        raise ProfileError("%s isn't a path inside the profile" % rel)
    parts = []
    for part in pure.parts:
        if part == ".":
            continue
        if part == "..":
            if not parts:
                raise ProfileError("%s leaves the profile" % rel)
            parts.pop()
        elif _BAD_PART_RE.search(part) or part.endswith((".", " ")):
            raise ProfileError("%s isn't a path RunPilot will use" % rel)
        else:
            parts.append(part)
    return parts


def _fill(paths, temp, kind, source, requested, chosen, entries, unlisted, excluded, copies, build, loads, take=None):
    """Writes the new profile into temp and returns its marker."""
    real_temp = os.path.realpath(temp)
    made = set()
    files = {}
    for src, rel, hashed in copies:
        dest = temp.joinpath(*rel.split("/"))
        _prepare(paths, dest, real_temp, made)
        retrying(shutil.copyfile, src, dest)
        if hashed:
            files[rel] = _sha256(dest)
    bx = temp / "BepInEx"
    for root, file_name, data in build.values():
        dest = bx / root / RUNPILOT_FOLDER / file_name
        _prepare(paths, dest, real_temp, made)
        dest.write_bytes(data)
    records = []
    for load in loads:
        dest = bx.joinpath(*load.parts, load.name)
        _prepare(paths, dest, real_temp, made)
        dest.write_bytes(load.data)
        rel = "/".join(["BepInEx"] + load.parts + [load.name])
        for key in [k for k in files if k.casefold() == rel.casefold()]:
            del files[key]
        records.append({"src": load.shown, "dest": "/".join(load.parts + [load.name]), "sha256": load.sha256,
                        "md5": load.md5})
    apply_lab_config(temp, paths)
    names = {m.name for m in chosen}
    subset = [e for e in entries if isinstance(e, dict) and e.get("name") in names]
    _write(paths, temp / "mods.yml", yaml.safe_dump(subset, sort_keys=False, allow_unicode=True).encode("utf-8"))

    writers = _outside_writers(bx)
    wanted = {n.casefold() for n in requested}
    toggles = {}
    for writer in writers:
        if not _stays_off(writer):
            continue
        refused = "%s may write outside the profile (%s) and would have to stay off, so " % (writer["package"],
                                                                                             writer["why"])
        if writer["package"].casefold() in wanted:
            raise ProfileError(refused + "it can't be one of the packages asked for")
        for load in loads:
            if load.parts[1].casefold() == writer["package"].casefold() and load.name.casefold().endswith(".dll"):
                raise ProfileError(refused + "%s can't be side-loaded into it" % load.name)
        for root in PACKAGE_ROOTS + ("core",):
            folder = bx / root / writer["package"]
            if plain_dir(folder):
                moves = _moves(temp, folder, False, set())
                if moves:
                    _rename_all(paths, temp, moves)
                    toggles["%s/%s" % (root, writer["package"])] = "off"
    folders = [m.name for m in chosen] + unlisted
    marker = {
        "kind": kind,
        "source": source,
        "requested": requested,
        "packages": {m.name: m.version for m in chosen},
        "closure": [m.name for m in chosen],
        "unlisted": unlisted,
        "excluded": excluded,
        "files": files,
        "sideloads": records,
        "runpilot": {key: hashlib.sha256(data).hexdigest() for key, (_, _, data) in build.items()},
        "contaminated": [n for n in folders
                         if any(c.casefold() in n.casefold() for c in paths.spec.mod_manager.contaminating_packages)],
        "outsideWriters": writers,
        "toggles": toggles,
        "created": datetime.now().isoformat(timespec="seconds"),
    }
    if take:
        marker["take"] = take
    _write_marker(paths, temp, marker)
    return marker


def _prepare(paths, dest, real_temp, made):
    """Makes dest's folder and checks dest may be written and stays inside the new profile."""
    folder = dest.parent
    if folder not in made:
        config.assert_writable(paths, folder)
        folder.mkdir(parents=True, exist_ok=True)
        made.add(folder)
    config.assert_writable(paths, dest)
    if not strictly_under(os.path.realpath(dest), real_temp):
        raise ProfileError("%s would land outside the profile" % dest.name)


def _swap(paths, temp, final, name, old):
    """Puts the finished temp folder in final's place. An old profile is moved aside first and deleted after."""
    aside = None
    if old:
        aside = final.with_name(".%s.%s.old" % (name, uuid.uuid4().hex[:8]))
        config.assert_writable(paths, aside)
        try:
            retrying(os.rename, final, aside)
        except OSError:
            raise ProfileError("profile %s is in use; is the game running from it?" % name) from None
    try:
        retrying(os.rename, temp, final)
    except OSError:
        if aside is not None:
            with contextlib.suppress(OSError):
                os.rename(aside, final)
        raise ProfileError("couldn't put profile %s in place" % name) from None
    if aside is not None:
        _keep_hooks(paths, aside, final)
        with contextlib.suppress(OSError, ProfileError):
            _remove_tree(paths, aside, name)


def _keep_hooks(paths, old, new):
    """Moves the generated MMHOOK file from the old profile into the new one when this game uses one."""
    mmhook = paths.spec.mod_manager.mmhook_file
    if not mmhook:
        return
    src, dst = (folder.joinpath(*mmhook.split("/")) for folder in (old, new))
    with contextlib.suppress(Exception):
        if plain_file(src) and not os.path.lexists(dst):
            config.assert_writable(paths, dst)
            dst.parent.mkdir(exist_ok=True)
            retrying(os.rename, src, dst)


def _remove_tree(paths, target, name):
    r"""Deletes target, which must be <lab>\profiles\<name> or one of its .<name>.*.new|old siblings, once all
    of it has been checked: no link, junction or file with a second hard link."""
    root = os.path.realpath(paths.lab_root / "profiles")
    real = os.path.realpath(target)
    base = os.path.basename(real)
    if (os.path.normcase(os.path.dirname(real)) != os.path.normcase(root)
            or not (base == name or base.startswith("." + name + "."))):
        raise ProfileError("won't delete %s: it isn't one of profile %s's folders" % (base, name))
    config.assert_writable(paths, real)
    files, folders = [], []
    _collect(Path(real), files, folders)
    for path, readonly in files:
        if readonly:
            os.chmod(path, stat.S_IWRITE)
        unlink(path)
    for folder in folders:
        retrying(os.rmdir, folder)
    retrying(os.rmdir, real)


def _collect(folder, files, folders):
    for entry in os.scandir(folder):
        st = os.lstat(entry.path)
        if st.st_file_attributes & REPARSE:
            raise ProfileError("profile folder %s holds a link or junction" % Path(folder).name)
        if stat.S_ISDIR(st.st_mode):
            _collect(entry.path, files, folders)
            folders.append(entry.path)
        elif st.st_nlink > 1:
            raise ProfileError("profile folder %s holds a file with a second hard link" % Path(folder).name)
        else:
            files.append((entry.path, bool(st.st_file_attributes & READONLY)))


# ---- outside writers -------------------------------------------------------------------------------------

def _outside_writers(bx):
    """[{package, guids, why, before}] for the package folders under bx's plugins, patchers, monomod and core,
    RunPilot's own left out, sorted by package."""
    packages = {}
    for root in PACKAGE_ROOTS + ("core",):
        base = bx / root
        if not plain_dir(base):
            continue
        for entry in _entries(base):
            if entry.name.casefold() == RUNPILOT_FOLDER.casefold() or not _is_dir(entry.path):
                continue
            package = packages.setdefault(entry.name.casefold(), {"name": entry.name, "dlls": []})
            for path in _files_under(Path(entry.path)):
                if path.name.casefold().endswith(".dll"):
                    package["dlls"].append((path, root != "plugins"))
    every = {}
    for package in packages.values():
        package["guids"], package["persist"] = [], False
        for path, _ in package["dlls"]:
            scan = _scan(path, Path(os.path.relpath(path, bx)).as_posix())
            package["persist"] = package["persist"] or scan.persist
            for guid, deps in scan.plugins.items():
                if guid not in package["guids"]:
                    package["guids"].append(guid)
                merged = every.setdefault(guid, [])
                merged.extend(d for d in deps if d not in merged)
    every.setdefault(RUNPILOT_GUID, [])
    early = _loads_before_runpilot(every)
    writers = []
    for package in sorted(packages.values(), key=lambda p: p["name"].casefold()):
        cf = package["name"].casefold()
        if not package["dlls"]:
            continue
        if "thunderstoreinterface" in cf:
            why = "network"
        elif "riskofwaitingredux" in cf:
            why = "game-root"
        elif package["persist"]:
            why = "persist"
        else:
            continue
        before = (any(outside for _, outside in package["dlls"]) or not package["guids"]
                  or any(g.casefold() in early for g in package["guids"]))
        writers.append({"package": package["name"], "guids": sorted(package["guids"], key=str.casefold),
                        "why": why, "before": before})
    return writers


def turned_off_by(paths, name, package):
    """The packages of lab profile name that have package, an outside writer, load before RunPilot, so that it stays off:
    those that load that early themselves and need one of its plugins, directly or through others."""
    prof = _profile_dir(paths, name)
    marker = _read_marker(prof, name)
    plugins, owner = {RUNPILOT_GUID: []}, {}
    for rel in marker["files"]:
        if package_of(rel) and rel.casefold().endswith(".dll"):
            for guid, deps in scan_dll(_current(prof, rel, _toggles(marker))).plugins.items():
                plugins.setdefault(guid, []).extend(deps)
                owner.setdefault(guid.casefold(), package_of(rel))
    needs = {}
    for guid, deps in plugins.items():
        needs.setdefault(guid.casefold(), []).extend(d.casefold() for d in deps)
    found = set()
    for early in _loads_before_runpilot(plugins):
        todo, seen = [early], set()
        while todo:
            guid = todo.pop()
            if guid not in seen:
                seen.add(guid)
                todo.extend(needs.get(guid, ()))
        if package in {owner.get(guid) for guid in seen}:
            found.add(owner.get(early))
    return found - {package, None}


def packages_off(paths, name):
    """[{package, guids, needed_by}] for the outside writers that are off in lab profile name: their plugins, and the
    packages whose own list of dependencies has them. Those can't start here, and that is the lab's doing."""
    prof = _profile_dir(paths, name)
    marker = _read_marker(prof, name)
    toggles, on = _toggles(marker), set()
    for rel in _dlls(marker):
        if not _off_by(rel, toggles):
            on.add(str(package_of(rel)).casefold())
    needs = {mod.name: {_base_name(dep).casefold() for dep in mod.deps} for mod in read_mods(prof)}
    return [{"package": writer["package"], "guids": writer["guids"],
             "needed_by": sorted(mod for mod, deps in needs.items() if writer["package"].casefold() in deps)}
            for writer in marker.get("outsideWriters") or []
            if _stays_off(writer) and writer["package"].casefold() not in on]


def _stays_off(writer):
    """Whether a lab profile has this outside writer off. RunPilot redirects the writes of one that loads after it."""
    return writer["why"] != "persist" or writer["before"]


def load_order(plugins):
    """BepInEx 5.4's chainloader order for {guid: [dependency guids]}: GUIDs sorted ignoring case, then a
    depth-first walk that places each plugin's dependencies first. Dependencies are looked up ignoring case but
    tracked by their exact spelling, as the chainloader does; one that isn't installed counts as having none.
    Returns the installed GUIDs only. A cycle raises ProfileError (the chainloader then loads nothing)."""
    key_of, deps_of = {}, {}
    for guid, deps in plugins.items():
        cf = guid.casefold()
        if cf not in key_of:
            key_of[cf], deps_of[cf] = guid, []
        merged = deps_of[cf]
        merged.extend(d for d in deps if d not in merged)
    order, visited, placed = [], set(), set()

    def visit(node, trail):
        if node in visited:
            if node not in placed:
                raise ProfileError("the plugins' dependencies form a cycle: %s" % " -> ".join(trail + [node]))
            return
        visited.add(node)
        trail.append(node)
        for dep in deps_of.get(node.casefold(), ()):
            visit(dep, trail)
        trail.pop()
        placed.add(node)
        order.append(node)

    for cf in sorted(key_of):
        visit(key_of[cf], [])
    installed = set(key_of.values())
    return [g for g in order if g in installed]


def _loads_before_runpilot(plugins):
    """The casefolded GUIDs that may load before RunPilot: those load_order puts first, those whose order
    against RunPilot's GUID .NET might judge differently (_unsure), and everything either depends on."""
    target = RUNPILOT_GUID.casefold()
    order = load_order(plugins)
    at = next(i for i, g in enumerate(order) if g.casefold() == target)
    early = {g.casefold() for g in order[:at]}
    early |= {g.casefold() for g in plugins if g.casefold() != target and _unsure(g.casefold(), target)}
    deps_of = {}
    for guid, deps in plugins.items():
        deps_of.setdefault(guid.casefold(), []).extend(deps)
    stack = [*early]
    while stack:
        for dep in deps_of.get(stack.pop(), ()):
            cf = dep.casefold()
            if cf not in early and cf != target:
                early.add(cf)
                stack.append(cf)
    return early


def _unsure(a, b):
    """True when .NET's culture-aware compare might order casefolded a and b unlike str order does: where they
    first differ, a character present isn't an ASCII letter or digit. Equal GUIDs are unsure too."""
    for x, y in zip(a, b):
        if x != y:
            return not (_alnum(x) and _alnum(y))
    if len(a) == len(b):
        return True
    return not _alnum((a if len(a) > len(b) else b)[min(len(a), len(b))])


def _alnum(c):
    return c.isascii() and c.isalnum()


# ---- .NET metadata ---------------------------------------------------------------------------------------

class _Bad(Exception):
    pass


# HasCustomAttribute's tables in tag order (ECMA-335 II.24.2.6)
_HAS_CUSTOM_ATTRIBUTE = (0x06, 0x04, 0x01, 0x02, 0x08, 0x09, 0x0A, 0x00, 0x0E, 0x17, 0x14, 0x11, 0x1A, 0x1B, 0x20,
                         0x23, 0x26, 0x27, 0x28, 0x2A, 0x2C, 0x2B)


def scan_dll(path):
    """DllScan(plugins, persist) for a DLL: plugins maps each [BepInPlugin] GUID to its [BepInDependency] GUIDs,
    persist says whether a MemberRef is named get_persistentDataPath. A file without a CLI header (a native DLL,
    or no PE image at all) gives ({}, False); a .NET image whose metadata doesn't parse raises ProfileError."""
    return _scan(Path(path), Path(path).name)


def _scan(path, shown):
    data = path.read_bytes()
    cli = _cli_directory(data)
    if cli is None:
        return DllScan({}, False)
    try:
        return _read_metadata(data, *cli)
    except (_Bad, struct.error, IndexError, KeyError, ValueError, UnicodeDecodeError):
        raise ProfileError("can't read the .NET metadata of %s" % shown) from None


def _cli_directory(data):
    """(CLI header RVA, optional header offset, its size, section count) when data is a PE image with a CLI
    header, else None."""
    try:
        if data[:2] != b"MZ":
            return None
        lfanew = struct.unpack_from("<I", data, 0x3C)[0]
        if data[lfanew:lfanew + 4] != b"PE\0\0":
            return None
        sections, opt_size = struct.unpack_from("<H", data, lfanew + 6)[0], struct.unpack_from("<H", data, lfanew + 20)[0]
        opt = lfanew + 24
        magic = struct.unpack_from("<H", data, opt)[0]
        if magic == 0x10B:
            count_at, dirs_at = 92, 96
        elif magic == 0x20B:
            count_at, dirs_at = 108, 112
        else:
            return None
        if struct.unpack_from("<I", data, opt + count_at)[0] <= 14 or opt_size < dirs_at + 15 * 8:
            return None
        rva, size = struct.unpack_from("<II", data, opt + dirs_at + 14 * 8)
    except struct.error:
        return None
    if rva == 0 or size == 0:
        return None
    return rva, opt, opt_size, sections


def _read_metadata(data, cli_rva, opt, opt_size, section_count):
    sections = [struct.unpack_from("<IIII", data, opt + opt_size + 40 * i + 8) for i in range(section_count)]

    def at(rva, size):
        for vsize, va, raw_size, raw_ptr in sections:
            if va <= rva < va + (vsize or raw_size):
                off = rva - va
                if off + size > raw_size or raw_ptr + off + size > len(data):
                    raise _Bad()
                return raw_ptr + off
        raise _Bad()

    md_rva, md_size = struct.unpack_from("<II", data, at(cli_rva, 72) + 8)
    md = at(md_rva, md_size)
    if md_size < 20 or struct.unpack_from("<I", data, md)[0] != 0x424A5342:
        raise _Bad()
    p = md + 16 + struct.unpack_from("<I", data, md + 12)[0]
    stream_count = struct.unpack_from("<H", data, p + 2)[0]
    p += 4
    streams = {}
    for _ in range(stream_count):
        off, size = struct.unpack_from("<II", data, p)
        end = data.index(b"\0", p + 8, min(p + 8 + 32, md + md_size))
        name = data[p + 8:end].decode("ascii")
        p += 8 + ((end - (p + 8) + 4) & ~3)
        if off + size > md_size:
            raise _Bad()
        streams[name] = (md + off, size)
    tables = streams.get("#~") or streams.get("#-")
    if tables is None or "#Strings" not in streams:
        raise _Bad()
    t, t_size = tables
    heap_sizes = data[t + 6]
    valid = struct.unpack_from("<Q", data, t + 8)[0]
    rows = [0] * 64
    p = t + 24
    for i in range(64):
        if valid >> i & 1:
            rows[i] = struct.unpack_from("<I", data, p)[0]
            p += 4
    if heap_sizes & 0x40:
        p += 4
    s = 4 if heap_sizes & 1 else 2
    g = 4 if heap_sizes & 2 else 2
    b = 4 if heap_sizes & 4 else 2

    def simple(*tabs):
        return 2 if max(rows[x] for x in tabs) < 0x10000 else 4

    def coded(bits, *tabs):
        return 2 if max(rows[x] for x in tabs) < 1 << (16 - bits) else 4

    tdor = coded(2, 0x02, 0x01, 0x1B)
    scope = coded(2, 0x00, 0x1A, 0x23, 0x01)
    mrp = coded(3, 0x02, 0x01, 0x1A, 0x06, 0x1B)
    hca = coded(5, *_HAS_CUSTOM_ATTRIBUTE)
    cat = coded(3, 0x06, 0x0A)
    widths = {
        0x00: 2 + s + 3 * g, 0x01: scope + 2 * s, 0x02: 4 + 2 * s + tdor + simple(0x04, 0x03) + simple(0x06, 0x05),
        0x03: simple(0x04), 0x04: 2 + s + b, 0x05: simple(0x06), 0x06: 8 + s + b + simple(0x08, 0x07),
        0x07: simple(0x08), 0x08: 4 + s, 0x09: simple(0x02) + tdor, 0x0A: mrp + s + b,
        0x0B: 2 + coded(2, 0x04, 0x08, 0x17) + b, 0x0C: hca + cat + b,
    }
    starts = {}
    for table in range(0x0D):
        starts[table] = p
        p += rows[table] * widths[table]
    if p > t + t_size:
        raise _Bad()

    def field(off, width):
        return struct.unpack_from("<H" if width == 2 else "<I", data, off)[0]

    def table_rows(table, *layout):
        out = []
        for i in range(rows[table]):
            off, row = starts[table] + i * widths[table], []
            for width in layout:
                row.append(field(off, width))
                off += width
            out.append(row)
        return out

    strings_at, strings_size = streams["#Strings"]

    def string(i):
        if i >= strings_size:
            raise _Bad()
        end = data.index(b"\0", strings_at + i, strings_at + strings_size)
        return data[strings_at + i:end].decode("utf-8")

    def blob(i):
        if "#Blob" not in streams:
            raise _Bad()
        blob_at, blob_size = streams["#Blob"]
        n, used = _uncompress(data, blob_at + i)
        start = blob_at + i + used
        if i >= blob_size or start + n > blob_at + blob_size:
            raise _Bad()
        return data[start:start + n]

    def row_of(items, index):
        if not 1 <= index <= len(items):
            raise _Bad()
        return items[index - 1]

    typerefs = table_rows(0x01, scope, s, s)
    typedefs = table_rows(0x02, 4, s, s, tdor, simple(0x04, 0x03), simple(0x06, 0x05))
    memberrefs = table_rows(0x0A, mrp, s, b)
    persist = any(string(name) == "get_persistentDataPath" for _, name, _ in memberrefs)

    def attribute_type(ctor):
        if ctor & 7 != 3:                       # a MethodDef: an attribute class of this assembly
            return None
        parent = row_of(memberrefs, ctor >> 3)[0]
        if parent & 7 == 1:
            _, name, namespace = row_of(typerefs, parent >> 3)
        elif parent & 7 == 0:
            _, name, namespace = row_of(typedefs, parent >> 3)[:3]
        else:
            return None
        return string(namespace), string(name)

    guids_of, deps_of = {}, {}
    for parent, ctor, value in table_rows(0x0C, hca, cat, b):
        if parent & 0x1F != 3:                  # only attributes on a TypeDef
            continue
        kind = attribute_type(ctor)
        if kind not in (("BepInEx", "BepInPlugin"), ("BepInEx", "BepInDependency")):
            continue
        first = _first_string(blob(value))
        if first is not None:
            (guids_of if kind[1] == "BepInPlugin" else deps_of).setdefault(parent >> 5, []).append(first)
    plugins = {}
    for typedef in sorted(guids_of):
        for guid in guids_of[typedef]:
            deps = plugins.setdefault(guid, [])
            deps.extend(d for d in deps_of.get(typedef, ()) if d not in deps)
    return DllScan(plugins, persist)


def _uncompress(data, off):
    """An ECMA-335 compressed unsigned integer at off: (value, bytes used)."""
    first = data[off]
    if first & 0x80 == 0:
        return first, 1
    if first & 0xC0 == 0x80:
        return (first & 0x3F) << 8 | data[off + 1], 2
    if first & 0xE0 == 0xC0:
        return (first & 0x1F) << 24 | data[off + 1] << 16 | data[off + 2] << 8 | data[off + 3], 4
    raise _Bad()


def _first_string(value):
    """The first constructor argument of a custom attribute blob when it's a string; None when it's null."""
    if value[:2] != b"\x01\x00" or len(value) < 3:
        raise _Bad()
    if value[2] == 0xFF:
        return None
    n, used = _uncompress(value, 2)
    if 2 + used + n > len(value):
        raise _Bad()
    return value[2 + used:2 + used + n].decode("utf-8")


# ---- toggles ---------------------------------------------------------------------------------------------

def toggle(paths, name, rel, on):
    r"""Turns the DLLs under rel (a package folder or a DLL under the profile's BepInEx\plugins, patchers, monomod
    or core) off, by renaming each *.dll to *.dll.old, or back on. A DLL that came off in the source profile stays
    off. Returns {rel, state, files}; the marker records the state. Nothing is renamed when it raises."""
    check_name(name)
    prof = _profile_dir(paths, name)
    marker = _read_marker(prof, name)
    # _toggle_target gives the target resolved, so the profile is resolved the same way: with a junction as the
    # lab root the relative names below would otherwise start with ..\ and match nothing in the marker.
    prof = Path(os.path.realpath(prof))
    key, target = _toggle_target(prof / "BepInEx", rel)
    kept_off = {k.casefold() for k in marker.get("files", {}) if k.casefold().endswith(".dll.old")}
    moves = _moves(prof, target, on, kept_off)
    if not moves:
        raise ProfileError("no DLL to turn %s under %s" % ("on" if on else "off", key))
    _rename_all(paths, prof, moves)
    state = "on" if on else "off"
    toggles = marker.setdefault("toggles", {})
    below = key.casefold() + "/"
    for inner in [k for k in toggles if k.casefold().startswith(below)]:
        del toggles[inner]                       # the renames just set everything under key
    toggles[key] = state
    _write_marker(paths, prof, marker)
    return {"rel": key, "state": state, "files": [_rel(prof, dst) for _, dst in moves]}


def _toggle_target(bx, rel):
    """(marker key, path) for rel. The key is relative to BepInEx, in the folders' own spelling, and names a DLL
    by its .dll name even while it's off."""
    parts = _rel_parts(rel)
    if not parts:
        raise ProfileError("name a package folder or DLL inside BepInEx, not BepInEx itself")
    target = bx.joinpath(*parts)
    if not os.path.lexists(target) and target.name.casefold().endswith(".dll"):
        target = target.with_name(target.name + ".old")
    if not os.path.lexists(target):
        raise ProfileError("nothing at %s" % rel)
    real, real_bx = os.path.realpath(target), os.path.realpath(bx)
    if not strictly_under(real, real_bx):
        raise ProfileError("%s leaves the profile's BepInEx folder" % rel)
    inside = Path(os.path.relpath(real, real_bx)).parts
    if len(inside) < 2 or inside[0].casefold() not in PACKAGE_ROOTS + ("core",):
        raise ProfileError("toggle works on a package folder or DLL under plugins, patchers, monomod or core, "
                           "not %s" % rel)
    if inside[1].casefold() == RUNPILOT_FOLDER.casefold():
        raise ProfileError("RunPilot's own folders stay on")
    if inside[0].casefold() == "core" and len(inside) == 2 and not _is_dir(real):
        raise ProfileError("BepInEx's own core files stay on")
    key = "/".join(inside)
    if key.casefold().endswith(".dll.old"):
        key = key[:-4]
    return key, Path(real)


def _moves(prof, target, on, kept_off):
    """[(from, to)] renames that turn target's DLLs on or off, sorted; ProfileError when a new name is taken."""
    files = [target] if not _is_dir(target) else _files_under(target)
    moves = []
    for path in sorted(files, key=lambda f: _rel(prof, f).casefold()):
        lower = path.name.casefold()
        if on and lower.endswith(".dll.old") and _rel(prof, path).casefold() not in kept_off:
            moves.append((path, path.with_name(path.name[:-4])))
        elif not on and lower.endswith(".dll"):
            moves.append((path, path.with_name(path.name + ".old")))
    for _, dst in moves:
        if os.path.lexists(dst):
            raise ProfileError("can't rename: %s is already there" % _rel(prof, dst))
    return moves


def _files_under(folder):
    """Every file under folder; a link or junction raises ProfileError."""
    found = []
    for entry in os.scandir(folder):
        st = os.lstat(entry.path)
        if st.st_file_attributes & REPARSE:
            raise ProfileError("%s holds a link or junction" % Path(folder).name)
        if stat.S_ISDIR(st.st_mode):
            found.extend(_files_under(Path(entry.path)))
        else:
            found.append(Path(entry.path))
    return found


def _rename_all(paths, prof, moves):
    """Renames every (from, to) in order; on a failure puts back the ones done and raises ProfileError."""
    done = []
    try:
        for src, dst in moves:
            config.assert_writable(paths, dst)
            retrying(os.rename, src, dst)
            done.append((src, dst))
    except BaseException as e:
        for src, dst in reversed(done):
            with contextlib.suppress(OSError):
                retrying(os.rename, dst, src)
        if isinstance(e, OSError):
            failed = moves[len(done)][0]
            raise ProfileError("couldn't rename %s; is the game running from this profile?" % _rel(prof, failed)) \
                from None
        raise


def _rel(prof, path):
    return Path(os.path.relpath(path, prof)).as_posix()


# ---- verify and refresh ----------------------------------------------------------------------------------

def hash_files(files):
    """{path: sha256} for files, None for one that can't be read. READERS threads read them side by side: on a cold
    start nearly all the time goes into opening one file after the other."""
    files = [*dict.fromkeys(files)]
    with ThreadPoolExecutor(READERS) as pool:
        return dict(zip(files, pool.map(_sha_or_none, files)))


@contextlib.contextmanager
def read_ahead(paths, name):
    """While this is open, threads of its own read the files that a boot of lab profile name opens first and no check
    reads, so a cold boot finds them in Windows' file cache. It decides nothing and nothing waits for it: an error
    ends that one read, and on the way out the reads under way stop, close their files, and no other begins. An
    open file would keep HookGenPatcher from replacing it."""
    stop, pool, reads = threading.Event(), None, []
    with contextlib.suppress(Exception):
        pool = ThreadPoolExecutor(READERS)
        for path in _boot_files(paths, name) if name else ():
            reads.append(pool.submit(_read_through, path, stop))
    try:
        yield
    finally:
        stop.set()
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
            wait([r for r in reads if not r.cancelled()], READ_CLOSE_S)      # wait never counts a cancelled one as done


def _boot_files(paths, name):
    """The profile's generated MMHOOK file (when the game uses one) and the game's Managed DLLs, every one of which
    BepInEx opens before the first patcher runs."""
    mmhook = paths.spec.mod_manager.mmhook_file
    head = [(paths.lab_root / "profiles" / name).joinpath(*mmhook.split("/"))] if mmhook else []
    return head + (sorted(paths.managed_dir.glob("*.dll")) if paths.managed_dir.is_dir() else [])


def _read_through(path, stop):
    with open(path, "rb") as f:
        while not stop.is_set() and f.read(READ_CHUNK):
            pass


def _create_unmodded(paths, name, replace=False, check_only=False):
    """Lightweight marker-only lab profile for games with mod_manager.provider == 'none' (e.g. external-watch)."""
    root = paths.lab_root / "profiles"
    final = root / name
    old = os.path.lexists(final)
    if old and not replace:
        raise ProfileError("profile %s already exists; replace it to build it again" % name)
    if old:
        _collect(final, [], [])
    config.assert_writable(paths, root)
    if check_only:
        return None
    root.mkdir(parents=True, exist_ok=True)
    temp = root / (".%s.%s.new" % (name, uuid.uuid4().hex[:8]))
    try:
        config.assert_writable(paths, temp)
        temp.mkdir()
        marker = {
            "kind": "vanilla",
            "modManager": "none",
            "game": paths.game,
            "source": "none",
            "requested": [],
            "packages": {},
            "closure": [],
            "unlisted": [],
            "excluded": [],
            "files": {},
            "sideloads": [],
            "runpilot": {},
            "contaminated": [],
            "outsideWriters": [],
            "toggles": {},
            "created": datetime.now().isoformat(timespec="seconds"),
        }
        _write_marker(paths, temp, marker)
        _swap(paths, temp, final, name, old)
        return marker
    except BaseException:
        with contextlib.suppress(OSError, ProfileError):
            _remove_tree(paths, temp, name)
        raise


def verify(paths, name, build_dir=None):
    """(ok, problems) for lab profile name: its files against the marker (toggled DLLs under their current
    names), RunPilot's files against the marker and the build, the sideloads and their sources, the lab config,
    a BepInEx GUI exe, and the source profile against the packages and files it gave. Every file is hashed, all in
    one go; the problems come in the marker's order."""
    check_name(name)
    prof = _profile_dir(paths, name)
    marker = _read_marker(prof, name)
    if paths.spec.mod_manager.provider == "none" or marker.get("modManager") == "none":
        if paths.spec.mod_manager.provider != "none":
            return False, ["profile %s is an unmodded profile, but game %s uses %s" % (
                name, paths.game, paths.spec.mod_manager.provider)]
        return True, []
    toggles = _toggles(marker)
    own = [(rel, _current(prof, rel, toggles), digest) for rel, digest in marker.get("files", {}).items()]
    expected = set()
    for key, root, file_name, _, _ in _expected_build_files(paths):
        rel = "BepInEx/%s/%s/%s" % (root, RUNPILOT_FOLDER, file_name)
        own.append((rel, prof / rel, marker.get("runpilot", {}).get(key)))
        expected.add(rel.casefold())
    loads = [(record, _current(prof, "BepInEx/" + record["dest"], toggles), source_of(paths, record))
             for record in marker.get("sideloads", [])]
    source_problems, given = _source_drift(paths, marker)
    sha = hash_files([path for _, path, _ in own + given]
                     + [path for _, copy, source in loads for path in (copy, source) if path is not None])
    problems = []
    for rel, path, digest in own:
        if sha[path] != digest:
            problems.append(("file missing: " if sha[path] is None else "file changed: ") + rel)
    try:
        build = _build_files(paths, build_dir)
    except ProfileError as e:
        problems.append(str(e))
    else:
        if set(build) != set(marker.get("runpilot", {})) or any(
                hashlib.sha256(data).hexdigest() != marker.get("runpilot", {}).get(key)
                for key, (_, _, data) in build.items()):
            problems.append("RunPilot build changed; run rp profile refresh %s" % name)
    for record, copy, source in loads:
        if sha[copy] != record["sha256"]:
            problems.append(("sideload missing: " if sha[copy] is None else "sideload changed: ") + record["dest"])
        if source is None or sha[source] != record["sha256"]:
            problems.append("sideload source changed: " + record["dest"])
    # The guard loads a guard-manifest.json it finds next to it, and the host could find an adapter there, so
    # RunPilot's folders hold its own files and nothing else.
    for root in ("patchers", "plugins"):
        try:
            found = _runpilot_files(prof, root)
        except ProfileError as e:
            problems.append(str(e))
            continue
        for path in found:
            rel = path.relative_to(prof).as_posix()
            if rel.casefold() not in expected:
                problems.append("unexpected file in RunPilot's folder: %s; run rp profile refresh %s" % (rel, name))
    if any(p.name.casefold() == GUI_EXE for p in _all_files(prof)):
        problems.append("bepinex_gui.exe is in the profile")
    problems.extend("lab config changed: " + key for key in _lab_config_drift(prof))
    problems.extend(source_problems)
    for rel, path, digest in given:
        if sha[path] is None:
            problems.append("source profile changed: %s (removed)" % rel)
        elif sha[path] != digest:
            problems.append("source profile changed: %s" % rel)
    return not problems, problems


def is_on(marker, dest):
    """False for a DLL that a toggle has off, so that it doesn't load. dest is its place under BepInEx."""
    return _off_by("BepInEx/" + dest, _toggles(marker)) is None


def left_off(marker, named):
    """{toggle: path to turn on} for what is off in a profile although nothing says it should be. Two things may say
    so: the paths named, which a scenario's variants set before each launch, and create, which has outside writers
    off, with all that is in their folders. For a toggle inside a named path that whole path is turned on: the variants
    look at no toggle but their own."""
    toggles, kept = _toggles(marker), _kept_off(marker)
    named = {"/".join(_rel_parts(rel)).casefold(): rel for rel in named}
    found = {}
    for rel in _dlls(marker):
        toggle = _off_by(rel, toggles)
        if toggle is None or toggle.casefold() in named:
            continue
        around = next((named[path] for path in named if toggle.casefold().startswith(path + "/")), None)
        if around or not any(_covers(path, rel) for path in kept):
            found[toggle] = around or toggle
    return found


def not_as_toggled(marker, wanted):
    """{place: whether it is on} for the DLLs of a profile that wanted, {path: on}, would have the other way round. One
    that is in none of its paths should be on, but create may have it off. Where two of them cover a DLL, either will
    do."""
    toggles, kept = _toggles(marker), _kept_off(marker)
    wanted = [("/".join(_rel_parts(rel)).casefold(), on) for rel, on in wanted.items()]
    found = {}
    for rel in sorted(_dlls(marker), key=str.casefold):
        on = _off_by(rel, toggles) is None
        should = {state for path, state in wanted if _covers(path, rel)}
        if on not in should and (should or not on and not any(_covers(path, rel) for path in kept)):
            found[rel[len("BepInEx/"):]] = on
    return found


def _dlls(marker):
    """The DLLs of a profile that a toggle can reach, as its marker calls them."""
    every = [*marker.get("files", {}), *("BepInEx/" + record["dest"] for record in marker.get("sideloads", []))]
    return [rel for rel in every if rel.startswith("BepInEx/") and rel.casefold().endswith(".dll")]


def _kept_off(marker):
    """The folders under BepInEx, casefolded, that create turned off because of an outside writer."""
    return {"%s/%s" % (root, writer["package"].casefold()) for root in PACKAGE_ROOTS + ("core",)
            for writer in marker.get("outsideWriters") or [] if _stays_off(writer)}


def _toggles(marker):
    """[(casefolded path, state, path as the marker has it)]"""
    return [(key.casefold(), state, key) for key, state in marker.get("toggles", {}).items()]


def _off_by(rel, toggles):
    """The toggle that has the file the marker calls rel off, or None. Only a DLL can be off, and its most specific
    toggle decides."""
    if not rel.casefold().endswith(".dll") or not rel.startswith("BepInEx/"):
        return None
    hits = [(len(path), state, key) for path, state, key in toggles if _covers(path, rel)]
    return max(hits)[2] if hits and max(hits)[1] == "off" else None


def _covers(path, rel):
    """Whether path, casefolded and under BepInEx, is the file the marker calls rel or a folder around it."""
    inner = rel[len("BepInEx/"):].casefold()
    return inner == path or inner.startswith(path + "/")


def _current(prof, rel, toggles):
    """Where the file the marker calls rel is now: one that is off has .old on its name."""
    path = prof.joinpath(*rel.split("/"))
    return path.with_name(path.name + ".old") if _off_by(rel, toggles) is not None else path


def source_of(paths, record):
    """The file a sideload record came from (its src is ~/<path under the home folder>), or None without one."""
    src = record["src"]
    return _home(paths).joinpath(*src[2:].split("/")) if src.startswith("~/") else None


def source_holds(paths, record):
    """True while the file a sideload record came from still holds what the profile got from it."""
    source = source_of(paths, record)
    return source is not None and _sha_or_none(source) == record["sha256"]


def _runpilot_files(prof, root):
    """The files in RunPilot's folder under BepInEx/root. A link or junction there, or the folder being one, raises
    ProfileError: removing stray files must never follow one out of the profile."""
    folder = prof / "BepInEx" / root / RUNPILOT_FOLDER
    if not os.path.lexists(folder):
        return []
    rel = folder.relative_to(prof).as_posix()
    problem = "RunPilot's folder %s holds a link or junction; remove it by hand" % rel
    if not plain_dir(folder):
        raise ProfileError(problem)
    try:
        return sorted(_files_under(folder))
    except ProfileError:
        raise ProfileError(problem) from None


def _all_files(folder):
    for dirpath, _, filenames in os.walk(folder):
        for file_name in filenames:
            yield Path(dirpath, file_name)


def _source_drift(paths, marker):
    """(problems, files): what changed in the source profile's packages since, and the files it gave that have to be
    the same still, as (rel, path, sha256). A changed package's own files are covered by its line. A package that was
    taken from a second profile is held against that one."""
    take = marker.get("take") or {"from": None, "packages": {}}
    found = []
    for source in [marker.get("source")] + [take["from"]] * bool(take["packages"]):
        if not isinstance(source, str) or not plain_dir(paths.tmm_profiles / source):
            return ["source profile missing: %s" % source], []
        try:
            found.append((paths.tmm_profiles / source, read_mods(paths.tmm_profiles / source)))
        except ProfileError as e:
            return ["source profile unreadable: %s" % e], []
    (src, mods), (other, other_mods) = found[0], found[-1]
    now = {m.name: m for m in mods if m.name not in take["packages"]}
    now.update({m.name: m for m in other_mods if m.name in take["packages"]})
    taken = {p.casefold() for p in take["packages"]}
    out, changed = [], set()
    for package, old in marker.get("packages", {}).items():
        mod = now.get(package)
        if mod is None:
            new = "(removed)"
        elif not mod.enabled:
            new = "(disabled)"
        elif mod.version != old:
            new = mod.version
        else:
            continue
        changed.add(package.casefold())
        out.append("source profile changed: %s %s %s %s" % (package, old, ARROW, new))
    if marker.get("kind") == "mirror":
        known = {p.casefold() for p in marker.get("packages", {})}
        excluded_list = paths.spec.mod_manager.excluded_packages
        for mod in mods:
            if mod.enabled and not _is_excluded(mod.name, excluded_list) and mod.name.casefold() not in known:
                out.append("source profile changed: %s (none) %s %s" % (mod.name, ARROW, mod.version))
        try:
            with _file_errors("can't check the mirror source"):
                added = _mirror_additions(marker, src, mods, other, other_mods, taken, excluded_list)
            out.extend("source profile changed: %s (added)" % rel for rel in added
                       if (package_of(rel) or "").casefold() not in changed)
        except ProfileError as e:
            out.append("source profile unreadable: %s" % e)
    files = []
    for rel, digest in marker.get("files", {}).items():
        package = (package_of(rel) or "").casefold()
        if package not in changed:
            files.append((rel, (other if package in taken else src).joinpath(*rel.split("/")), digest))
    return out, files


def package_of(rel):
    """The package folder that rel, a file as a marker names it, is in, or None for one of BepInEx's own files."""
    parts = rel.split("/")
    return parts[2] if len(parts) >= 4 and parts[0] == "BepInEx" else None


def refresh_runpilot(paths, name, build_dir=None):
    """Installs the current RunPilot build into lab profile name, removes any other file from RunPilot's folders
    there, and returns the updated marker."""
    check_name(name)
    prof = _profile_dir(paths, name)
    marker = _read_marker(prof, name)
    if paths.spec.mod_manager.provider == "none":
        return marker
    build = _build_files(paths, build_dir)
    for root in ("patchers", "plugins"):
        _runpilot_files(prof, root)                  # refuses a link or junction before anything is written
    for root, file_name, data in build.values():
        try:
            _write(paths, prof / "BepInEx" / root / RUNPILOT_FOLDER / file_name, data)
        except OSError:
            raise ProfileError("couldn't replace %s; is the game running from this profile?" % file_name) from None
    keep = {(root, file_name.casefold()) for root, file_name, _ in build.values()}
    real_prof = os.path.realpath(prof)
    for root in ("patchers", "plugins"):
        folder = prof / "BepInEx" / root / RUNPILOT_FOLDER
        for path in _runpilot_files(prof, root):
            if path.parent == folder and (root, path.name.casefold()) in keep:
                continue
            if not strictly_under(os.path.realpath(path), real_prof):
                raise ProfileError("%s isn't inside the profile; nothing was removed past it" % path.name)
            config.assert_writable(paths, path)
            try:
                retrying(os.unlink, path)
            except OSError:
                raise ProfileError("couldn't remove %s; is the game running from this profile?" % path.name) from None
    marker["runpilot"] = {key: hashlib.sha256(data).hexdigest() for key, (_, _, data) in build.items()}
    _write_marker(paths, prof, marker)
    return marker


# ---- the lab config --------------------------------------------------------------------------------------

def apply_lab_config(profile_dir, paths):
    r"""Sets LAB_CONFIG's keys in profile_dir's BepInEx\config files, keeping every other byte: a missing key
    goes at the end of its section and a missing section at the end of the file. BepInEx.GUI.cfg is only
    changed when it exists; a missing BepInEx.cfg is written with just these keys. Writes go through
    config.assert_writable."""
    folder = Path(profile_dir) / "BepInEx" / "config"
    for file_name in ("BepInEx.cfg", "BepInEx.GUI.cfg"):
        path = folder / file_name
        settings = [(section, key, value) for f, section, key, value in LAB_CONFIG if f == file_name]
        if os.path.lexists(path):
            if not plain_file(path):
                raise ProfileError("%s isn't a plain file" % file_name)
            raw = path.read_bytes()
        elif file_name == "BepInEx.cfg":
            raw = None
        else:
            continue
        new = _set_keys(raw, settings)
        if new != raw:
            _write(paths, path, new)


def _set_keys(raw, settings):
    bom = _BOM if raw is not None and raw.startswith(_BOM) else b""
    text = (raw or b"")[len(bom):].decode("utf-8", "surrogateescape")
    newline = "\n" if "\n" in text and "\r\n" not in text else "\r\n"
    lines = text.splitlines(keepends=True)
    for section, key, value in settings:
        found = False
        for i, (sec, k, current, indent) in _keys(lines):
            if sec == section and k == key:
                found = True
                if current.strip().casefold() != value.casefold():
                    body = lines[i].rstrip("\r\n")
                    lines[i] = "%s%s = %s%s" % (indent, key, value, lines[i][len(body):])
        if found:
            continue
        line = "%s = %s%s" % (key, value, newline)
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        end = _section_end(lines, section)
        if end is None:
            lines.extend(([newline] if lines else []) + ["[%s]%s" % (section, newline), line])
        else:
            lines.insert(end, line)
    return bom + "".join(lines).encode("utf-8", "surrogateescape")


def _keys(lines):
    """(index, (section, key, value, indent)) for each key line under a section."""
    section = None
    for i, line in enumerate(lines):
        body = line.rstrip("\r\n")
        header = _SECTION_RE.fullmatch(body)
        if header:
            section = header.group(1).strip()
            continue
        if section is None or body.lstrip().startswith("#"):
            continue
        m = _KEY_RE.fullmatch(body)
        if m:
            yield i, (section, m.group(2), m.group(3), m.group(1))


def _section_end(lines, section):
    """The index just after the last non-blank line of the last [section], or None when there is none."""
    end = None
    current = None
    for i, line in enumerate(lines):
        header = _SECTION_RE.fullmatch(line.rstrip("\r\n"))
        if header:
            current = header.group(1).strip()
            if current == section:
                end = i + 1
            continue
        if current == section and line.strip():
            end = i + 1
    return end


def _lab_config_drift(prof):
    """"<file> [<section>] <key>" for each LAB_CONFIG key whose value differs (ignoring case) or is missing.
    BepInEx.GUI.cfg counts only when present."""
    drift = []
    folder = prof / "BepInEx" / "config"
    for file_name in ("BepInEx.cfg", "BepInEx.GUI.cfg"):
        try:
            text = (folder / file_name).read_bytes().decode("utf-8", "surrogateescape").lstrip("﻿")
        except FileNotFoundError:
            if file_name == "BepInEx.cfg":
                drift.append("BepInEx.cfg is missing")
            continue
        values = {(sec, k): v.strip().casefold() for _, (sec, k, v, _) in _keys(text.splitlines(keepends=True))}
        for f, section, key, value in LAB_CONFIG:
            if f == file_name and values.get((section, key)) != value.casefold():
                drift.append("%s [%s] %s" % (file_name, section, key))
    return drift


# ---- the tested mod's settings ---------------------------------------------------------------------------

def sideload_settings(paths, name):
    r"""(changed, unread) for the sideloaded DLLs of lab profile name that are on. changed has {file, key, default,
    saved} for every plugin setting among them whose saved value isn't its default. A plugin that loads writes both
    into config\<GUID>.cfg, so ask once the game is up: before that the file can be from another build. unread names
    the DLLs whose settings can't be found: a patcher has no GUID, and a plugin without that file has no settings or
    keeps them in one with another name."""
    prof = _profile_dir(paths, name)
    marker = _read_marker(prof, name)
    toggles = _toggles(marker)
    changed, unread = [], []
    for record in marker.get("sideloads", []):
        path = _current(prof, "BepInEx/" + record["dest"], toggles)
        if path.suffix.casefold() != ".dll":                 # it is off, or no DLL
            continue
        try:
            guids = sorted(scan_dll(path).plugins)
            for guid in guids:
                changed += _changed_settings(prof.joinpath("BepInEx", *_rel_parts("config/%s.cfg" % guid)))
        except (ProfileError, OSError):
            guids = []
        if not guids:
            unread.append(record["dest"])
    return changed, unread


def _changed_settings(path):
    """The keys of a plugin's config file whose value isn't the one in the "# Default value:" line above it. A key
    without that line is left over from a build that had it."""
    lines = path.read_bytes().decode("utf-8", "replace").lstrip("\ufeff").splitlines()
    changed = []
    for i, (section, key, saved, _) in _keys(lines):
        default = _default_above(lines, i)
        if default is not None and default != saved:
            changed.append({"file": path.name, "key": "[%s] %s" % (section, key), "default": default, "saved": saved})
    return changed


def _default_above(lines, i):
    while i > 0 and lines[i - 1].startswith("#"):
        i -= 1
        m = _DEFAULT_RE.fullmatch(lines[i])
        if m:
            return m.group(1).strip()
    return None


# ---- the marker, files and listing -----------------------------------------------------------------------

def _profile_dir(paths, name):
    prof = paths.lab_root / "profiles" / name
    if not plain_dir(prof):
        raise ProfileError("no lab profile named %s" % name)
    return prof


def marker_of(paths, name):
    """Lab profile name's marker, or None when there is no such profile."""
    check_name(name)
    prof = paths.lab_root / "profiles" / name
    return _read_marker(prof, name) if plain_dir(prof) else None


def _read_marker(prof, name):
    try:
        marker = jsonio.read(prof / MARKER)
    except (OSError, ValueError):
        marker = None
    if not isinstance(marker, dict):
        raise ProfileError("profile %s has no readable %s" % (name, MARKER))
    return marker


def _write_marker(paths, prof, marker):
    path = prof / MARKER
    config.assert_writable(paths, path)
    jsonio.write_atomic(path, marker)


def _write(paths, path, data):
    """Writes data to a temp name beside path, then swaps it in."""
    config.assert_writable(paths, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".%s.%s.tmp" % (path.name, uuid.uuid4().hex[:12]))
    try:
        with open(tmp, "xb") as f:
            f.write(data)
        retrying(os.replace, tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _sha_or_none(path):
    try:
        return _sha256(path)
    except OSError:
        return None


def list(paths):
    """Every lab profile by name: its kind, source, created, packages, contaminated and toggles, or an error
    when it has no readable marker. Folders whose names start with a dot (builds in progress) are skipped."""
    root = paths.lab_root / "profiles"
    if not plain_dir(root):
        return []
    found = []
    for entry in sorted(os.scandir(root), key=lambda e: e.name):
        if entry.name.startswith(".") or not _is_dir(entry.path):
            continue
        try:
            marker = _read_marker(Path(entry.path), entry.name)
        except ProfileError as e:
            found.append({"name": entry.name, "error": str(e)})
            continue
        found.append({"name": entry.name, "kind": marker.get("kind"), "source": marker.get("source"),
                      "created": marker.get("created"), "packages": marker.get("packages", {}),
                      "contaminated": marker.get("contaminated", []), "toggles": marker.get("toggles", {})})
    return found
