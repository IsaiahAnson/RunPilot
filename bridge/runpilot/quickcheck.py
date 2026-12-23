"""Quick check for a mod without a scenario (issue #90).

Given a mod's local folder or mod-manager package name, this module:
1. Resolves the mod, its DLLs, plugin GUIDs and dependencies (from mods.yml, manifest.json and [BepInDependency]).
2. Builds a minimal lab profile and an in-memory one-short-stage scenario, then plays it through rounds.play so every
   safety layer (pre-flight, lab lock, save/registry/Steam baseline checks, offline single-player, PC-untouched) runs
   unchanged.
3. Reports whether the mod loaded, any errors with its name on them, and the time it adds to the start compared with
   the baseline profile's launches in boots.jsonl.
"""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat

import yaml

from . import baseline, boots, checks, launcher, profiles, ready, rounds, scenario, steps
from .fsutil import REPARSE, plain_dir, plain_file, strictly_under

DEFAULT_SOURCE = "Default"
DEFAULT_BASE = "smoke"
STAGE_RUN = {"survivor": "CommandoBody", "seed": 7, "stage": "golemplains", "pod": False, "difficulty": "Easy",
             "level": "L0"}
STAGE_TIMEOUT_S = 600          # real seconds for one short stage at 2x speed with loot: near and charge: after_boss
GENERIC_DIRS = frozenset(("out", "bin", "dist", "build", "release", "debug", "netstandard2.0", "netstandard2.1",
                          "net472", "net48", "net6.0", "net8.0"))
META_FILES = frozenset(("manifest.json", "readme.md", "changelog.md", "icon.png", "license", "license.txt",
                        "license.md"))
MIN_NAME_LEN = 3               # shorter tokens (e.g. "ui") match unrelated log text
PATCHER_BAD = ("could not load", "failed to load", "not applied", "was skipped")
STAGE_CHECKS = ("event: stage.start", "event: stage.complete", "event: run.gameover")

_SLUG_RE = re.compile(r"[^a-z0-9]+")


@dataclass
class ModTarget:
    """A resolved mod ready to become a lab profile and a one-stage scenario."""
    target: str
    kind: str                  # "package" or "folder"
    name: str                  # display name (package name or Author-Mod / folder name)
    package: str               # package folder name under BepInEx
    short_name: str            # name without author prefix
    profile_name: str          # lab profile name (check-<slug>)
    source: str                # source mod-manager profile
    packages: list             # mods.yml package names to request
    sideloads: list            # [{from, to, md5, ...}] for local folders
    guids: list                # sorted [BepInPlugin] GUIDs scanned from the mod's DLLs
    dlls: list                 # DLL filenames belonging to the mod
    plugin_dlls: list          # DLL filenames that declared [BepInPlugin]
    is_patcher: bool           # True when the mod installs DLLs under patchers/ or monomod/
    unresolved_deps: list      # [BepInDependency] GUIDs not found in source


def profile_name_for(short_name, full_name):
    """A deterministic lab profile name `check-<slug>` fitting lab.PROFILE_RE (1..32 chars)."""
    slug = _SLUG_RE.sub("-", str(short_name or "").lower()).strip("-")
    if not slug:
        slug = _SLUG_RE.sub("-", str(full_name or "").lower()).strip("-")
    digest = hashlib.sha256(str(full_name).encode("utf-8")).hexdigest()[:6]
    if not slug:
        name = "check-mod-" + digest
    elif len("check-" + slug) <= 32:
        name = "check-" + slug
    else:
        name = "check-%s-%s" % (slug[:19].rstrip("-") or "mod", digest)
    profiles.check_name(name)
    return name


def _looks_like_path(text):
    return any(c in text for c in "/\\:") or text.startswith(".")


def _find_package(mods, asked, source):
    """Finds a package in mods by full name (with optional -x.y.z version) or unique short name after '-'."""
    base = profiles._base_name(asked.strip())
    cf = base.casefold()
    for m in mods:
        if m.name.casefold() == cf:
            return m
    short = [m for m in mods if "-" in m.name and m.name.split("-", 1)[1].casefold() == cf]
    enabled = [m for m in short if m.enabled]
    if len(enabled) == 1:
        return enabled[0]
    if len(short) == 1:
        return short[0]
    if len(short) > 1:
        raise profiles.ProfileError("more than one package in %s matches %s: %s; give the full package name"
                                    % (source, asked, ", ".join(m.name for m in short)))
    raise profiles.ProfileError("no package named %s in source profile %s" % (asked, source))


def _tmm_package_for_dir(src, mods, folder):
    """If folder is directly <src>/BepInEx/<root>/<pkg> for a package in mods.yml, returns that Mod, else None."""
    real_folder = os.path.normcase(os.path.realpath(folder))
    by_cf = {m.name.casefold(): m for m in mods}
    bx = src / "BepInEx"
    for root in profiles.PACKAGE_ROOTS + ("core",):
        base = bx / root
        if not plain_dir(base):
            continue
        real_base = os.path.normcase(os.path.realpath(base))
        if os.path.dirname(real_folder) == real_base:
            mod = by_cf.get(os.path.basename(real_folder).casefold())
            if mod is not None:
                return mod
    return None


def _walk_plain(folder, rel=()):
    """Yields (Path, relative parts tuple) for every plain file under folder; refuses links, junctions and hard links."""
    with os.scandir(folder) as it:
        entries = sorted(it, key=lambda e: e.name.casefold())
    for entry in entries:
        st = os.lstat(entry.path)
        if st.st_file_attributes & REPARSE:
            raise profiles.ProfileError("mod folder holds a link or junction: %s" % "/".join(rel + (entry.name,)))
        child = Path(entry.path)
        if stat.S_ISDIR(st.st_mode):
            yield from _walk_plain(child, rel + (entry.name,))
        elif stat.S_ISREG(st.st_mode):
            if st.st_nlink > 1:
                raise profiles.ProfileError("mod folder holds a file with a second hard link: %s"
                                            % "/".join(rel + (entry.name,)))
            yield child, rel + (entry.name,)
        else:
            raise profiles.ProfileError("mod folder holds a special file: %s" % "/".join(rel + (entry.name,)))


def _read_manifest(folder):
    """Reads optional Thunderstore manifest.json from folder. Returns dict or None."""
    path = folder / "manifest.json"
    if not os.path.lexists(path):
        return None
    if not plain_file(path):
        raise profiles.ProfileError("manifest.json in %s isn't a plain file" % folder.name)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise profiles.ProfileError("can't read manifest.json in %s: %s" % (folder.name, type(e).__name__)) from None
    if not isinstance(data, dict):
        raise profiles.ProfileError("manifest.json in %s must be a JSON object" % folder.name)
    return data


def _collect_local_files(folder):
    """Collects (abs_path, root, inner_parts) from a local mod folder across Thunderstore, package-root or flat layouts."""
    bx = folder / "BepInEx"
    if os.path.lexists(bx):
        if not plain_dir(bx):
            raise profiles.ProfileError("BepInEx in %s isn't a plain folder" % folder.name)
        roots = [r for r in profiles.PACKAGE_ROOTS if os.path.lexists(bx / r)]
        if roots:
            entries = []
            for root in roots:
                sub = bx / root
                if not plain_dir(sub):
                    raise profiles.ProfileError("BepInEx/%s in %s isn't a plain folder" % (root, folder.name))
                for path, parts in _walk_plain(sub):
                    entries.append((path, root, parts))
            return entries

    roots = [r for r in profiles.PACKAGE_ROOTS if os.path.lexists(folder / r) and plain_dir(folder / r)]
    if roots:
        entries = []
        for root in roots:
            for path, parts in _walk_plain(folder / root):
                entries.append((path, root, parts))
        return entries

    entries = []
    for path, parts in _walk_plain(folder):
        if len(parts) == 1 and parts[0].casefold() in META_FILES:
            continue
        entries.append((path, "plugins", parts))
    return entries


def _scan_package_guids(src, pkg_name):
    """Returns (guids, dlls, plugin_dlls, is_patcher) for a package folder in src (read-only)."""
    bx = src / "BepInEx"
    guids, dlls, plugin_dlls = [], [], []
    is_patcher = False
    for root in profiles.PACKAGE_ROOTS + ("core",):
        folder = bx / root / pkg_name
        if not plain_dir(folder):
            continue
        for path, _ in _walk_plain(folder):
            if path.name.casefold() == profiles.GUI_EXE or not path.name.casefold().endswith(".dll"):
                continue
            dlls.append(path.name)
            if root in ("patchers", "monomod"):
                is_patcher = True
            scan = profiles.scan_dll(path)
            if scan.plugins:
                plugin_dlls.append(path.name)
                guids.extend(g for g in scan.plugins if g not in guids)
    return sorted(guids, key=str.casefold), dlls, plugin_dlls, is_patcher


def _index_package_guids(src, pkg_names):
    """{casefolded guid: package name} for the packages named in pkg_names (best-effort, read-only)."""
    found = {}
    bx = src / "BepInEx"
    for pkg in pkg_names:
        for root in profiles.PACKAGE_ROOTS + ("core",):
            folder = bx / root / pkg
            if not plain_dir(folder):
                continue
            try:
                files = list(_walk_plain(folder))
            except (profiles.ProfileError, OSError):
                continue
            for path, _ in files:
                if not path.name.casefold().endswith(".dll"):
                    continue
                try:
                    scan = profiles.scan_dll(path)
                except (profiles.ProfileError, OSError):
                    continue
                for guid in scan.plugins:
                    found.setdefault(guid.casefold(), pkg)
    return found


def _resolve_dep_guids(src, mods, packages, needed_guids):
    """Resolves [BepInDependency] GUIDs against enabled packages in src. Returns (added_packages, unresolved_guids)."""
    if not needed_guids:
        return [], []
    by_cf = {m.name.casefold(): m for m in mods}
    in_src = [by_cf[p.casefold()].name for p in packages if p.casefold() in by_cf]
    already = []
    if in_src:
        try:
            already = [m.name for m in profiles.closure(mods, in_src)]
        except profiles.ProfileError:
            already = list(in_src)
    covered = _index_package_guids(src, already)
    remaining = [g for g in needed_guids if g.casefold() not in covered]
    if not remaining:
        return [], []
    scanned = {n.casefold() for n in already}
    candidates = [m.name for m in mods if m.enabled and not profiles._is_excluded(m.name)
                  and m.name.casefold() not in scanned]
    added, unresolved = [], []
    found_map = {}
    for pkg in candidates:
        pkg_guids = _index_package_guids(src, [pkg])
        found_map.update(pkg_guids)
        if all(g.casefold() in found_map for g in remaining):
            break
    for g in remaining:
        pkg = found_map.get(g.casefold())
        if pkg is not None:
            if pkg not in added and pkg.casefold() not in {p.casefold() for p in packages}:
                added.append(pkg)
        else:
            unresolved.append(g)
    return added, unresolved


def _bepinex_pack(mods):
    """The enabled BepInExPack package in mods.yml, or None."""
    for m in mods:
        if m.enabled and m.name.casefold() == "bbepis-bepinexpack":
            return m.name
    for m in mods:
        if m.enabled and "bepinexpack" in m.name.casefold() and not profiles._is_excluded(m.name):
            return m.name
    return None


def _resolve_folder(paths, src, mods, folder, source, extra_deps):
    """Resolves a local mod folder into its package name, sideloads, GUIDs and dependency packages."""
    home = Path(os.path.realpath(profiles._home(paths)))
    roots = [os.path.realpath(home.joinpath(*parts)) for parts in profiles.SIDELOAD_ROOTS]
    real = os.path.realpath(folder)
    if not any(strictly_under(real, r) for r in roots):
        raise profiles.ProfileError(
            "a local mod folder must come from %%USERPROFILE%%\\Projects or the RoR2 Mod Watcher folder, "
            "and %s doesn't" % folder.name)
    folder = Path(real)
    manifest = _read_manifest(folder)
    entries = _collect_local_files(folder)
    dll_entries = [(p, r, parts) for p, r, parts in entries if p.name.casefold().endswith(".dll")]
    if not dll_entries:
        raise profiles.ProfileError("no DLL found in %s" % folder.name)

    own_guids, dep_guids, plugin_dlls, dll_is_plugin = [], [], [], {}
    for path, _, _ in dll_entries:
        scan = profiles.scan_dll(path)
        has_plugin = bool(scan.plugins)
        dll_is_plugin[path] = has_plugin
        if has_plugin:
            plugin_dlls.append(path.name)
            for guid, deps in scan.plugins.items():
                if guid not in own_guids:
                    own_guids.append(guid)
                dep_guids.extend(d for d in deps if d not in dep_guids)

    m_name = manifest.get("name") if manifest else None
    m_author = manifest.get("author") if manifest else None
    if isinstance(m_name, str) and m_name.strip():
        pkg = "%s-%s" % (m_author.strip(), m_name.strip()) if isinstance(m_author, str) and m_author.strip() else m_name.strip()
    elif folder.name.casefold() in GENERIC_DIRS:
        pkg = Path(plugin_dlls[0] if plugin_dlls else dll_entries[0][0].name).stem
    else:
        pkg = folder.name

    parts_check = profiles._rel_parts(pkg)
    if (len(parts_check) != 1 or parts_check[0].casefold() == profiles.RUNPILOT_FOLDER.casefold()
            or profiles._RESERVED.fullmatch(parts_check[0].casefold())):
        raise profiles.ProfileError("mod folder name %r can't be used as a package folder under BepInEx" % (pkg,))
    pkg = parts_check[0]
    short_name = pkg.split("-", 1)[1] if "-" in pkg else pkg

    # Map every collected file to its BepInEx destination folder.
    mapped = []
    seen_dests = set()
    plugin_tos = set()
    for path, root, inner_parts in entries:
        dirs = list(inner_parts[:-1])
        dest_parts = [root] + dirs if dirs and dirs[0].casefold() == pkg.casefold() else [root, pkg] + dirs
        to = "/".join(dest_parts)
        key = (to + "/" + path.name).casefold()
        if key in seen_dests:
            raise profiles.ProfileError("two files in %s map to %s" % (folder.name, key))
        seen_dests.add(key)
        if dll_is_plugin.get(path):
            plugin_tos.add(to.casefold())
        mapped.append((path, root, to))

    sideloads = []
    for path, root, to in mapped:
        item = {"from": str(path), "to": to, "md5": None}
        # A helper library DLL in its own subfolder writes no log; don't let mod_applied flag it when plugins exist.
        if (path.name.casefold().endswith(".dll") and own_guids and not dll_is_plugin.get(path)
                and root == "plugins" and to.casefold() not in plugin_tos):
            item["log"] = False
        sideloads.append(item)

    # Dependencies: manifest.json + extra_deps + [BepInDependency] GUIDs.
    by_cf = {m.name.casefold(): m for m in mods}
    packages = []
    raw_deps = manifest.get("dependencies") if manifest else None
    if raw_deps is not None:
        if not isinstance(raw_deps, list) or not all(isinstance(d, str) for d in raw_deps):
            raise profiles.ProfileError("manifest.json in %s has dependencies RunPilot can't read" % folder.name)
        for dep in raw_deps:
            base = profiles._base_name(dep.strip())
            if not base or profiles._is_excluded(base):
                continue
            mod = by_cf.get(base.casefold())
            if mod is None:
                raise profiles.ProfileError("not in the source profile %s: %s (needed by %s)" % (source, base, pkg))
            if mod.name not in packages:
                packages.append(mod.name)
    for dep in extra_deps:
        if dep not in packages:
            packages.append(dep)

    own_cf = {g.casefold() for g in own_guids} | {profiles.RUNPILOT_GUID.casefold()}
    needed_guids = [g for g in dep_guids if g.casefold() not in own_cf]
    added, unresolved = _resolve_dep_guids(src, mods, packages, needed_guids)
    for p in added:
        if p not in packages:
            packages.append(p)

    if not packages:
        base_pack = _bepinex_pack(mods)
        if base_pack is None:
            raise profiles.ProfileError(
                "%s declared no dependencies and source profile %s has no enabled BepInExPack; pass --deps <package>"
                % (pkg, source))
        packages = [base_pack]

    is_patcher = any(r in ("patchers", "monomod") for p, r, _ in dll_entries)
    return {
        "kind": "folder", "name": pkg, "package": pkg, "short_name": short_name,
        "packages": packages, "sideloads": sideloads,
        "guids": sorted(own_guids, key=str.casefold), "dlls": [p.name for p, _, _ in dll_entries],
        "plugin_dlls": plugin_dlls, "is_patcher": is_patcher, "unresolved_deps": unresolved,
    }


def _resolve_package(src, mods, mod, source, extra_deps):
    """Resolves a mod-manager package into its GUIDs, DLLs and package request list."""
    if profiles._is_excluded(mod.name):
        raise profiles.ProfileError("%s is left out of every lab profile" % mod.name)
    if not mod.enabled:
        raise profiles.ProfileError("disabled in the source profile %s: %s" % (source, mod.name))
    guids, dlls, plugin_dlls, is_patcher = _scan_package_guids(src, mod.name)
    short_name = mod.name.split("-", 1)[1] if "-" in mod.name else mod.name
    packages = list(dict.fromkeys([mod.name] + list(extra_deps)))
    return {
        "kind": "package", "name": mod.name, "package": mod.name, "short_name": short_name,
        "packages": packages, "sideloads": [],
        "guids": guids, "dlls": dlls, "plugin_dlls": plugin_dlls,
        "is_patcher": is_patcher, "unresolved_deps": [],
    }


def resolve(paths, mod, source=DEFAULT_SOURCE, profile=None, extra_deps=()):
    """Resolves a mod folder or package name into a ModTarget."""
    if not isinstance(mod, str) or not mod.strip():
        raise profiles.ProfileError("give a mod's folder or package name")
    asked = mod.strip()
    src = profiles._source_dir(paths, source)
    mods = profiles.read_mods(src)
    resolved_extra = [_find_package(mods, dep, source).name for dep in extra_deps]

    candidate = Path(asked)
    if os.path.lexists(candidate):
        st = os.lstat(candidate)
        if st.st_file_attributes & REPARSE:
            raise profiles.ProfileError("mod folder holds a link or junction: %s" % candidate.name)
        if stat.S_ISDIR(st.st_mode):
            tmm_mod = _tmm_package_for_dir(src, mods, candidate)
            if tmm_mod is not None:
                info = _resolve_package(src, mods, tmm_mod, source, resolved_extra)
            else:
                info = _resolve_folder(paths, src, mods, candidate, source, resolved_extra)
        else:
            raise profiles.ProfileError("give the mod's folder or package name, not a file: %s" % candidate.name)
    elif _looks_like_path(asked):
        raise profiles.ProfileError("no mod folder at %s" % asked)
    else:
        found = _find_package(mods, asked, source)
        info = _resolve_package(src, mods, found, source, resolved_extra)

    if profile is not None:
        profiles.check_name(profile)
        profile_name = profile
    else:
        profile_name = profile_name_for(info["short_name"], info["name"])

    return ModTarget(target=asked, profile_name=profile_name, source=source, **info)


# ---- building the one-stage scenario ---------------------------------------------------------------------

def _portable_from(paths, raw_path):
    """Replaces the home folder prefix with %USERPROFILE% for the scenario text stored in results.json."""
    if paths is None:
        return str(raw_path)
    home = os.path.realpath(profiles._home(paths))
    real = os.path.realpath(raw_path)
    if strictly_under(real, home):
        rel = Path(os.path.relpath(real, home)).as_posix()
        return "%USERPROFILE%/" + rel
    return str(raw_path)


def build_scenario(target, paths=None):
    """Builds the in-memory Scenario that boots target's lab profile and plays one short stage."""
    raw_steps = [
        {"wait": {"seconds": 2}},
        {"mark": "start"},
        {"call": {"command": "director.set", "args": {"charge": "after_boss"}}},
        {"autopilot": {"until": {"stage": 2}, "loot": "near", "speed": 2, "timeout_s": STAGE_TIMEOUT_S}},
    ]
    parsed_steps = [steps.parse(s, "phase short-stage step %d" % (i + 1)) for i, s in enumerate(raw_steps)]
    all_checks = [
        {"kind": "saves_unchanged", "args": {}},
        {"kind": "single_player", "args": {}},
        {"kind": "pc_untouched", "args": {}},
        {"kind": "event", "args": {"kind": "stage.start", "min": 2}},
        {"kind": "event", "args": {"kind": "stage.complete", "min": 1}},
        {"kind": "event", "args": {"kind": "run.gameover", "max": 0}},
    ]
    for guid in target.guids:
        all_checks.append({"kind": "plugin_loaded", "args": {"guid": guid}})

    profile = {
        "name": target.profile_name,
        "kind": "minimal",
        "source": target.source,
        "packages": list(target.packages),
        "sideload": [dict(s) for s in target.sideloads],
    }
    yaml_profile = dict(profile, sideload=[
        dict({k: v for k, v in s.items() if k != "md5"}, **{"from": _portable_from(paths, s["from"])})
        for s in target.sideloads
    ])
    yaml_doc = {
        "name": target.profile_name,
        "profile": yaml_profile,
        "run": dict(STAGE_RUN),
        "fresh": True,
        "phases": {"short-stage": raw_steps},
        "checks": {"all": [{c["kind"]: c["args"]} for c in all_checks]},
    }
    text = yaml.safe_dump(yaml_doc, sort_keys=False, allow_unicode=True)
    return scenario.Scenario(
        name=target.profile_name,
        issue=None,
        regression=[],
        profile=profile,
        variants={},
        run=dict(STAGE_RUN),
        watch={},
        console_allow=[],
        fresh=True,
        phases={"short-stage": parsed_steps},
        needs={},
        checks={"all": all_checks},
        path="%s.yaml" % target.profile_name,
        start=None,
        expect_startup_errors=(),
        text=text,
    )


def _refresh_if_drifted(paths, target, sc, say):
    """If an existing check profile has drifted from its source profile (e.g. an updated package in Default),
    rebuilds it under the lab lock so the check tests the current mod instead of failing pre-flight."""
    marker = profiles.marker_of(paths, target.profile_name)
    if marker is None:
        return
    if ready._profile_job(paths, sc.profile, True) is not None:
        return                                     # ready.make will already rebuild or refresh it
    ok, problems = profiles.verify(paths, target.profile_name)
    if ok or not any(p.startswith("source profile changed:") for p in problems):
        return
    loads = [profiles.asked_sideload(paths, profiles.Sideload(Path(s["from"]), s["to"], s["md5"]))[1]
             for s in target.sideloads]
    with ready._lab_held(paths, target.profile_name):
        profiles.create(paths, target.profile_name, "minimal", target.source, target.packages,
                        sideloads=loads, replace=True)
    say("the source profile changed since profile %s was built; rebuilt it" % target.profile_name)


# ---- analyzing the result --------------------------------------------------------------------------------

def _mod_matchers(target, vr):
    """(guids_cf, source_keys, text_patterns) identifying target in log records."""
    guids_cf = {g.casefold() for g in target.guids}
    runtime_names = []
    dll_names_cf = {d.casefold() for d in target.dlls}
    for p in checks._plugins(vr or {}):
        p_guid = str(p.get("guid") or "")
        p_file = Path(str(p.get("file") or "")).name.casefold()
        if (p_guid and p_guid.casefold() in guids_cf) or (p_file and p_file in dll_names_cf):
            if p_guid:
                guids_cf.add(p_guid.casefold())
            if isinstance(p.get("name"), str) and p["name"].strip():
                runtime_names.append(p["name"].strip())

    raw_names = [target.name, target.package, target.short_name]
    raw_names += [Path(d).stem for d in target.dlls]
    raw_names += runtime_names
    raw_names += list(target.guids)

    source_keys = {checks._letters(n) for n in raw_names if len(checks._letters(n)) >= MIN_NAME_LEN}
    tokens = []
    seen_tok = set()
    for n in raw_names:
        if not isinstance(n, str):
            continue
        t = n.strip()
        if len(t) >= MIN_NAME_LEN and t.casefold() not in seen_tok:
            seen_tok.add(t.casefold())
            tokens.append(t)
    patterns = [re.compile(r"(?<![A-Za-z0-9])" + re.escape(t) + r"(?![A-Za-z0-9])", re.IGNORECASE) for t in tokens]
    return guids_cf, source_keys, patterns


def _label_matches(label, guids_cf, source_keys, patterns):
    if not isinstance(label, str) or not label.strip():
        return False
    low = label.strip().casefold()
    head = low.rpartition(" ")[0] if " " in low else low
    if low in guids_cf or head in guids_cf:
        return True
    if checks._letters(low) in source_keys or checks._letters(head) in source_keys:
        return True
    return any(pat.search(label) for pat in patterns)


def check_loaded(target, vr, rs=None):
    """Checks whether target loaded. Missing evidence is always ok=False (Rule 7)."""
    if vr is None:
        return {"status": "unknown", "ok": False, "detail": "no run took place", "found": [],
                "missing": list(target.guids or target.dlls)}
    rows = ((rs or {}).get("rows") or {}).get(scenario.DEFAULT_VARIANT) or []
    mod_applied = next((r for r in rows if r.get("kind") == "mod_applied" and r.get("status") != "PASS"), None)

    hello = vr.get("hello")
    has_hello = isinstance(hello, dict) and isinstance(hello.get("plugins"), list)
    hello_by_guid = {str(p.get("guid") or "").casefold(): p for p in checks._plugins(vr) if p.get("guid")}
    manifest = vr.get("manifest")
    manifest_plugins = manifest.get("plugins") if isinstance(manifest, dict) and isinstance(manifest.get("plugins"), list) else None
    manifest_by_guid = {}
    if manifest_plugins is not None:
        for entry in manifest_plugins:
            g, _, v = str(entry).partition("@")
            manifest_by_guid[g.casefold()] = v

    if target.guids:
        if not has_hello and manifest_plugins is None:
            why = vr.get("error") or "the game didn't report its loaded plugins"
            return {"status": "unknown", "ok": False, "detail": "no data: %s" % why, "found": [],
                    "missing": list(target.guids)}
        found, missing = [], []
        for guid in target.guids:
            cf = guid.casefold()
            in_hello = cf in hello_by_guid if has_hello else True
            in_manifest = cf in manifest_by_guid if manifest_plugins is not None else True
            if in_hello and in_manifest:
                ver = (hello_by_guid.get(cf) or {}).get("version") or manifest_by_guid.get(cf)
                found.append("%s %s" % (guid, ver) if ver else guid)
            else:
                missing.append(guid)
        if missing:
            return {"status": "no", "ok": False, "detail": "missing: %s" % ", ".join(missing),
                    "found": found, "missing": missing}
        if mod_applied is not None and mod_applied.get("status") == "FAIL" and not checks._nothing_read(mod_applied):
            ev = "; ".join((mod_applied.get("evidence") or [])[:1])
            return {"status": "no", "ok": False, "detail": "loaded (%s), but did not apply: %s" % (", ".join(found), ev),
                    "found": found, "missing": []}
        return {"status": "yes", "ok": True, "detail": ", ".join(found), "found": found, "missing": []}

    if target.dlls:
        startup = list(vr.get("startup_logs") or [])
        if not startup:
            return {"status": "unknown", "ok": False, "detail": "no data: no startup log records were read",
                    "found": [], "missing": list(target.dlls)}
        if mod_applied is not None:
            ev = "; ".join((mod_applied.get("evidence") or [])[:1])
            return {"status": "no", "ok": False, "detail": ev or "mod did not apply",
                    "found": [], "missing": list(target.dlls)}
        guids_cf, source_keys, patterns = _mod_matchers(target, vr)
        pool = startup + list(vr.get("logs") or [])
        seen = []
        for rec in pool:
            if str(rec.get("level")).casefold() in checks.ERROR_LEVELS:
                continue
            entry = checks._entry(rec)
            low = entry.casefold()
            if any(w in low for w in PATCHER_BAD):
                continue
            from_mod = checks._letters(rec.get("source")) in source_keys
            from_loader = checks._same(rec.get("source"), "BepInEx") and any(pat.search(entry) for pat in patterns)
            if from_mod or from_loader:
                seen.append(rec)
        if seen:
            return {"status": "yes", "ok": True, "detail": "seen in log (%s)" % ", ".join(target.dlls),
                    "found": list(target.dlls), "missing": []}
        return {"status": "no", "ok": False,
                "detail": "not in the game's plugin list, and no log line mentions %s" % ", ".join(target.dlls),
                "found": [], "missing": list(target.dlls)}

    # A package with no DLLs of its own (e.g. a metapack or BepInExPack).
    if not vr.get("startup_logs") or (not has_hello and manifest_plugins is None):
        return {"status": "unknown", "ok": False, "detail": "no data: startup logs or plugin list missing",
                "found": [], "missing": []}
    count = len(hello_by_guid) if has_hello else len(manifest_by_guid)
    return {"status": "yes", "ok": True, "detail": "no DLLs of its own (%d plugins loaded)" % count,
            "found": [], "missing": []}


def find_mod_errors(target, vr):
    """Finds error/fatal log records that carry target's name, GUID or DLL stem. Missing logs -> ok=False (Rule 7)."""
    if vr is None:
        return {"status": "unknown", "ok": False, "unique": 0, "total": 0, "records_read": 0, "live_read": 0,
                "lines": [], "detail": "no data: no run took place"}
    startup = list(vr.get("startup_logs") or [])
    logs = list(vr.get("logs") or [])
    after_logs = list((vr.get("after") or {}).get("logs") or [])
    pool = startup + logs + after_logs
    live = checks._live(vr)
    if not pool:
        return {"status": "unknown", "ok": False, "unique": 0, "total": 0, "records_read": 0, "live_read": 0,
                "lines": [], "detail": "no data: no log records were read"}

    guids_cf, source_keys, patterns = _mod_matchers(target, vr)
    boot_pool = startup + list(checks.boot_logs(vr))
    broken_ids = {id(rec) for rec, mod_label, _ in checks._broken_starts(boot_pool)
                  if _label_matches(mod_label, guids_cf, source_keys, patterns)}

    grouped = {}
    for rec in pool:
        if str(rec.get("level")).casefold() not in checks.ERROR_LEVELS:
            continue
        entry = checks._entry(rec)
        matched = (
            str(rec.get("plugin") or "").casefold() in guids_cf
            or checks._letters(rec.get("source")) in source_keys
            or id(rec) in broken_ids
            or any(pat.search(entry) for pat in patterns)
        )
        if not matched:
            continue
        sig = rec.get("sig")
        key = ("sig", sig) if sig else ("raw", rec.get("text") or "", rec.get("stack") or "")
        slot = grouped.setdefault(key, {"rec": rec, "count": 0})
        slot["count"] += rec.get("repeat") or 1

    if grouped:
        total = sum(v["count"] for v in grouped.values())
        lines = [checks._log_line(dict(v["rec"], repeat=v["count"])) for v in grouped.values()]
        shown = lines[:checks.EVIDENCE_MAX]
        if len(lines) > checks.EVIDENCE_MAX:
            shown.append("and %d more" % (len(lines) - checks.EVIDENCE_MAX))
        detail = "%d error%s (%d line%s) naming %s" % (
            len(grouped), "" if len(grouped) == 1 else "s", total, "" if total == 1 else "s", target.short_name)
        return {"status": "found", "ok": False, "unique": len(grouped), "total": total,
                "records_read": len(pool), "live_read": len(live), "lines": shown, "detail": detail}

    if not live:
        return {"status": "unknown", "ok": False, "unique": 0, "total": 0, "records_read": len(pool),
                "live_read": 0, "lines": [], "detail": "no data: no live log records were read"}

    return {"status": "none", "ok": True, "unique": 0, "total": 0, "records_read": len(pool),
            "live_read": len(live), "lines": [],
            "detail": "none naming %s (in %d log records)" % (target.short_name, len(pool))}


def measure_start(paths, vr, base_profile=DEFAULT_BASE, start=None):
    """Measures this run's startup time and compares it with base_profile's median in boots.jsonl."""
    info = {"seconds": None, "added": None, "base_profile": base_profile, "base_median": None, "base_count": 0,
            "cpu": None, "gap": None}
    if vr is None or not vr.get("run_id"):
        return info
    run_id = vr["run_id"]
    row = boots.of_run(paths, run_id)
    if row is not None:
        info["seconds"] = boots._span(row.get("at") or {}, None, "ready")
        info["cpu"] = row.get("cpu")
        info["gap"] = row.get("gap")
    if info["seconds"] is None and (vr.get("hello") is not None or vr.get("manifest") is not None):
        launch_s = (vr.get("times") or {}).get("launch")
        if isinstance(launch_s, (int, float)) and not isinstance(launch_s, bool):
            info["seconds"] = round(float(launch_s), 2)
    base_median, base_count = boots.baseline_ready(paths, profile=base_profile, start=start, exclude=run_id)
    info["base_median"], info["base_count"] = base_median, base_count
    if info["seconds"] is not None and base_median is not None:
        info["added"] = round(info["seconds"] - base_median, 2)
    return info


def _stage_summary(vr, rows):
    if vr is None:
        return {"ok": False, "detail": "not played", "seconds": None}
    steps_s = (vr.get("times") or {}).get("steps")
    stage_rows = [r for r in rows if any(str(r.get("name") or "").startswith(p) for p in STAGE_CHECKS)]
    failed = [r for r in stage_rows if r.get("status") != "PASS"]
    if vr.get("error"):
        return {"ok": False, "detail": "failed: %s" % vr["error"], "seconds": steps_s}
    if not stage_rows:
        return {"ok": False, "detail": "no data: stage checks didn't run", "seconds": steps_s}
    if failed:
        why = "; ".join("%s (%s)" % (r["name"], "; ".join((r.get("evidence") or [])[:1])) for r in failed[:2])
        return {"ok": False, "detail": "failed: %s" % why, "seconds": steps_s}
    took = " in %.0f s" % steps_s if isinstance(steps_s, (int, float)) else ""
    return {"ok": True, "detail": "cleared stage 1%s" % took, "seconds": steps_s}


def _saves_summary(vr, rows):
    if vr is None:
        return {"ok": False, "detail": "no run took place"}
    stop = vr.get("stop")
    diff = stop.get("diff") if isinstance(stop, dict) else None
    saves_row = next((r for r in rows if r.get("kind") == "saves_unchanged"), None)
    if isinstance(diff, dict):
        text = "the save check failed: %s" % diff["error"] if "error" in diff else baseline.describe(diff, vr.get("run_id"))
        ok = launcher.unchanged(diff) and (saves_row is None or saves_row.get("status") == "PASS")
        return {"ok": ok, "detail": text}
    if launcher.still_there(stop):
        return {"ok": False, "detail": launcher.still_there(stop)}
    if saves_row is not None:
        return {"ok": saves_row.get("status") == "PASS", "detail": "; ".join((saves_row.get("evidence") or [])[:2])}
    return {"ok": False, "detail": "no save check was recorded"}


def _mod_rows(target, vr, rs):
    """Grade the same mod evidence the CLI shows, including patchers without a plugin GUID."""
    loaded = check_loaded(target, vr, rs)
    errors = find_mod_errors(target, vr)
    for kind, name, expect, result in (
        ("quick_loaded", "mod loaded", "the requested mod loaded", loaded),
        ("quick_errors", "mod errors", "no error or fatal line naming the mod", errors),
    ):
        yield {"kind": kind, "name": name, "expect": expect, "status": "PASS" if result["ok"] else "FAIL",
               "evidence": result.get("lines") or [result["detail"]], "data": result}


def summarize(paths, target, rs, base_profile=DEFAULT_BASE, over=None):
    """Builds the structured quick-check summary from a finished result set."""
    held = rs.get("held") if isinstance(rs, dict) else None
    vr = (rs.get("variants") or [None])[0] if isinstance(rs, dict) else None
    rows = ((rs or {}).get("rows") or {}).get(scenario.DEFAULT_VARIANT) or []
    graded = {r["kind"]: r["data"] for r in rows if r.get("kind") in ("quick_loaded", "quick_errors")}
    loaded = graded.get("quick_loaded") or check_loaded(target, vr, rs)
    errors = graded.get("quick_errors") or find_mod_errors(target, vr)
    start_time = measure_start(paths, vr, base_profile=base_profile)
    stage = _stage_summary(vr, rows)
    saves = _saves_summary(vr, rows)

    covered_kinds = {"saves_unchanged", "plugin_loaded", "quick_loaded", "quick_errors"}
    other_failures = [
        r for r in rows
        if checks.stands_out(r)
        and r.get("kind") not in covered_kinds
        and r.get("name") != "the variant ran"
        and not any(str(r.get("name") or "").startswith(p) for p in STAGE_CHECKS)
    ]

    verdict = ((rs or {}).get("verdicts") or {}).get(scenario.DEFAULT_VARIANT)
    ok = (not held and loaded["ok"] and errors["ok"] and stage["ok"] and saves["ok"]
          and not other_failures and verdict == "PASS" and over is None)
    exit_code = 3 if held else (0 if ok else 1)
    return {
        "target": target.name,
        "profile": target.profile_name,
        "set_id": rs.get("set_id") if isinstance(rs, dict) else None,
        "run_id": vr.get("run_id") if isinstance(vr, dict) else None,
        "held": held,
        "over": over,
        "loaded": loaded,
        "errors": errors,
        "start_time": start_time,
        "stage": stage,
        "saves": saves,
        "other_failures": other_failures,
        "ok": ok,
        "exit_code": exit_code,
    }


def _format_start_time(st):
    sec = st["seconds"]
    if sec is None:
        return "start time: not measured (the game didn't reach the title)"
    extras = []
    if st["added"] is not None:
        sign = "+" if st["added"] >= 0 else ""
        if st["base_count"] == 1:
            vs = "%s%.1f s vs %s's %.1f s (1 launch)" % (sign, st["added"], st["base_profile"], st["base_median"])
        else:
            vs = "%s%.1f s vs %s's %.1f s median of %d launches" % (
                sign, st["added"], st["base_profile"], st["base_median"], st["base_count"])
        line = "start time: %.1f s (%s)" % (sec, vs)
    else:
        line = ("start time: %.1f s (no baseline for %s in boots.jsonl yet; run rp launch %s once to measure added time)"
                % (sec, st["base_profile"], st["base_profile"]))
    if st["cpu"] is not None and st["cpu"] > boots.BUSY_PERCENT:
        extras.append("PC was %d%% busy" % st["cpu"])
    gap = st.get("gap")
    if isinstance(gap, dict) and isinstance(gap.get("s"), (int, float)) and gap["s"] > boots.GAP_S:
        extras.append("log stood still %.1f s before armed" % gap["s"])
    return "%s; %s" % (line, "; ".join(extras)) if extras else line


def format_report(summary):
    """Plain lines for the CLI to print through out.say."""
    if summary.get("held"):
        run_id = summary["held"].get("run_id")
        return [
            "Steam's cloud copy changed during the run, so the check stops here",
            launcher.held_text(run_id),
        ]
    lines = ["quick check: %s (profile %s)" % (summary["target"], summary["profile"])]
    loaded = summary["loaded"]
    lines.append("loaded: %s (%s)" % (loaded["status"], loaded["detail"]))
    errors = summary["errors"]
    if errors["status"] == "found":
        lines.append("errors: %s:" % errors["detail"])
        for entry in errors["lines"]:
            lines.append("  " + entry)
    else:
        lines.append("errors: %s" % errors["detail"])
    lines.append(_format_start_time(summary["start_time"]))
    lines.append("stage: %s" % summary["stage"]["detail"])
    lines.append("saves: %s" % summary["saves"]["detail"])
    for r in summary["other_failures"]:
        lines.append("  %s %s: %s" % (r["status"], r["name"], "; ".join((r.get("evidence") or [])[:2])))
    if summary.get("over"):
        lines.append("stopped early: %s" % summary["over"])
    verdict = "PASS" if summary["ok"] else "FAIL"
    if summary.get("set_id"):
        lines.append("result set %s: %s" % (summary["set_id"], verdict))
    else:
        lines.append("verdict: %s" % verdict)
    return lines


def run(paths, mod, source=DEFAULT_SOURCE, profile=None, extra_deps=(), base=DEFAULT_BASE, say=None):
    """Runs the quick check end to end. Returns (summary, exit_code)."""
    say = say or (lambda text: None)
    target = resolve(paths, mod, source=source, profile=profile, extra_deps=extra_deps)
    parts = ["%d package%s" % (len(target.packages), "" if len(target.packages) == 1 else "s")]
    if target.sideloads:
        parts.append("%d local file%s" % (len(target.sideloads), "" if len(target.sideloads) == 1 else "s"))
    say("checking %s on profile %s (%s)" % (target.name, target.profile_name, ", ".join(parts)))
    for dep in target.unresolved_deps:
        say("note: dependency %s wasn't found in %s (continuing; if required, BepInEx will report it)" % (dep, target.source))

    sc = build_scenario(target, paths)
    _refresh_if_drifted(paths, target, sc, say)
    job = rounds.Job(sc, extra_rows=lambda vr, rs: _mod_rows(target, vr, rs))
    _, over = rounds.play(paths, [job], fresh=True, say=say, prepare=True)
    summary = None if job.refused else summarize(paths, target, job.rs, base_profile=base, over=over)
    if summary is None or summary["exit_code"] == 1:
        held = launcher.held_run(paths)      # not this check's own run, which the summary shows: it kept the game away
        if held is not None:
            raise launcher.HeldRun(launcher.held_text(held))
    if summary is None:
        raise profiles.ProfileError(job.refused)
    return summary, summary["exit_code"]
