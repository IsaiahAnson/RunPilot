"""The save baseline around a run: a full backup before launch, a check of every save afterwards, Steam's
per-file cloud check, and the registry, which only bridge/regwatch.py touches (started through WMI here).

Saves are only ever read. Every write goes under the run folder, through config.assert_writable.
"""

import collections
import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path

from . import config, fsutil, games, jsonio, procs

TAGS = ("pre", "steam-live")
UNCHANGED = "Your saves and settings didn't change"
PRELOADER_LOG = re.compile(r"(?i)^preloader_.*\.log$")
REGWATCH_WAIT_MS = 60_000
CHUNK = 1 << 20

Source = collections.namedtuple("Source", "key path kind required")


class BaselineError(Exception):
    """The baseline can't be taken or checked."""


def _resolve_source_path(paths, template):
    mapping = {
        "app_user_dir": str(paths.app_user_dir),
        "game_config_dir": str(paths.game_config_dir),
        "run_history_dir": str(paths.run_history_dir),
        "game_dir": str(paths.game_dir),
        "game_data_dir": str(paths.game_data_dir),
        "locallow": str(paths.locallow),
        "stats_bin": str(paths.stats_bin),
        "local_app_data": str(config.home_dir(paths) / "AppData" / "Local"),
    }
    try:
        return Path(template.format(**mapping))
    except KeyError as e:
        raise BaselineError("unknown baseline path placeholder: %s" % e) from None


def sources(paths):
    """Every place a run could change saves or settings for this game, in manifest order."""
    return [Source(s.key, _resolve_source_path(paths, s.path), s.kind, s.required)
            for s in paths.spec.safety.baseline_sources]


# --- listing and hashing -------------------------------------------------------------------------------------------

def _link_error(path):
    return BaselineError("a save folder holds a link or junction, which a backup won't follow: %s" % path.name)


def _files(src):
    """{rel: absolute path} of src's files, or None when src is missing. Refuses links and junctions."""
    if src.kind == "file":
        if not os.path.lexists(src.path):
            return None
        if not fsutil.plain_file(src.path):
            raise _link_error(src.path)
        return {src.path.name: src.path}
    if not os.path.lexists(src.path):
        return None
    if not fsutil.plain_dir(src.path):
        raise _link_error(src.path)
    out = {}
    if src.kind == "top":
        for entry in os.scandir(src.path):
            path = Path(entry.path)
            if fsutil.plain_file(path):
                out[entry.name] = path
            elif not fsutil.plain_dir(path):
                raise _link_error(path)
        return out
    for dirpath, dirnames, filenames in os.walk(src.path):
        for name in dirnames:
            if not fsutil.plain_dir(os.path.join(dirpath, name)):
                raise _link_error(Path(dirpath, name))
        for name in filenames:
            path = Path(dirpath, name)
            if not fsutil.plain_file(path):
                raise _link_error(path)
            out[path.relative_to(src.path).as_posix()] = path
    return out


def _hash(path, copy_to=None):
    """{sha256, size, mtime} of path, copying its bytes to copy_to on the way."""
    mtime = os.stat(path).st_mtime_ns
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as f:
        out = open(copy_to, "xb") if copy_to else None
        try:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                digest.update(chunk)
                size += len(chunk)
                if out:
                    out.write(chunk)
        finally:
            if out:
                out.close()
    return {"sha256": digest.hexdigest(), "size": size, "mtime": mtime}


def _plan(paths, chosen):
    """{key: {rel: path}} for the chosen sources; raises before anything is copied."""
    plan = {}
    for src in chosen:
        files = _files(src)
        if files is None:
            if src.required:
                raise BaselineError("%s is missing: %s" % (src.key, src.path.name))
            files = {}
        plan[src.key] = files
    return plan


def capture(paths, run_dir, tag):
    """Copies the save set into run_dir\\baseline\\<tag>\\files\\<key>\\... and writes its manifest.json.
    pre takes every source; steam-live takes steam_app only. A tag is never captured twice."""
    if tag not in TAGS:
        raise ValueError("a baseline tag is one of %s" % ", ".join(TAGS))
    run_dir = Path(run_dir)
    base = run_dir / "baseline"
    final = base / tag
    config.assert_writable(paths, final)
    if os.path.lexists(final):
        raise BaselineError("the %s baseline was already taken" % tag)
    chosen = [s for s in sources(paths) if tag == "pre" or s.key == "steam_app"]
    plan = _plan(paths, chosen)
    tmp = base / (".%s.%s.tmp" % (tag, uuid.uuid4().hex[:8]))
    config.assert_writable(paths, tmp)
    manifest = {}
    try:
        for key, files in plan.items():
            manifest[key] = {}
            for rel, path in sorted(files.items()):
                dest = tmp / "files" / key / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                manifest[key][rel] = _hash(path, dest)
            (tmp / "files" / key).mkdir(parents=True, exist_ok=True)
        jsonio.write_atomic(tmp / "manifest.json", manifest)
        os.rename(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return manifest


def _current(src):
    files = _files(src) or {}
    return {rel: _hash(path) for rel, path in files.items()}


# --- verify --------------------------------------------------------------------------------------------------------

def _manifest(run_dir, tag):
    return jsonio.read(Path(run_dir) / "baseline" / tag / "manifest.json")


def verify(paths, run_dir):
    """{changed, added, removed, steam, registry, guard} against the pre-launch backup. steam_app goes through
    steam_check instead; registry is the run's registry-check.json or None."""
    pre = _manifest(run_dir, "pre")
    if pre is None:
        raise BaselineError("no pre-launch baseline in this run")
    changed, added, removed, guard = [], [], [], []
    for src in sources(paths):
        if src.key == "steam_app":
            continue
        before, now = pre.get(src.key, {}), _current(src)
        for rel in sorted(set(before) | set(now)):
            label = "%s/%s" % (src.key, rel)
            if rel not in now:
                removed.append(label)
            elif rel not in before:
                added.append(label)
                if src.key == "game_root" and PRELOADER_LOG.match(rel):
                    guard.append(rel)
            elif now[rel]["sha256"] != before[rel]["sha256"]:
                changed.append(label)
    return {"changed": sorted(changed), "added": sorted(added), "removed": sorted(removed),
            "steam": steam_check(paths, run_dir), "registry": jsonio.read(Path(run_dir) / "registry-check.json"),
            "guard": sorted(guard)}


# --- Steam -----------------------------------------------------------------------------------------------------------

_TOKEN = re.compile(r'\s*(?:"((?:[^"\\]|\\.)*)"|([{}])|(\S))', re.S)


def _tokens(text):
    pos, end = 0, len(text)
    while True:
        while pos < end and text[pos].isspace():
            pos += 1
        if pos >= end:
            return
        m = _TOKEN.match(text, pos)
        if m.group(3) is not None:
            raise BaselineError("remotecache.vdf has an unquoted value near offset %d" % m.start(3))
        pos = m.end()
        yield ("str", m.group(1)) if m.group(1) is not None else ("brace", m.group(2))


def parse_remotecache(text):
    """{file: {sha, size, time}} from Steam's remotecache.vdf: the app's block holds one block per file."""
    tokens = list(_tokens(text))

    def block(i):
        """(dict, next index) for a block whose "{" is at i."""
        if i >= len(tokens) or tokens[i] != ("brace", "{"):
            raise BaselineError("remotecache.vdf: expected { at token %d" % i)
        out, i = {}, i + 1
        while True:
            if i >= len(tokens):
                raise BaselineError("remotecache.vdf ends inside a block")
            if tokens[i] == ("brace", "}"):
                return out, i + 1
            if tokens[i][0] != "str" or i + 1 >= len(tokens):
                raise BaselineError("remotecache.vdf: expected a key at token %d" % i)
            key, nxt = tokens[i][1], tokens[i + 1]
            if nxt == ("brace", "{"):
                out[key], i = block(i + 1)
            elif nxt[0] == "str":
                out[key], i = nxt[1], i + 2
            else:
                raise BaselineError("remotecache.vdf: unexpected } after %r" % key)

    if not tokens or tokens[0][0] != "str":
        raise BaselineError("remotecache.vdf doesn't start with the app id")
    app, i = block(1)
    if i != len(tokens):
        raise BaselineError("remotecache.vdf has text after the app's block")
    files = {}
    for name, entry in app.items():
        if not isinstance(entry, dict):
            continue
        sha = entry.get("sha", "")
        if not re.fullmatch(r"[0-9a-fA-F]{40}", sha) or any(isinstance(v, dict) for v in entry.values()):
            raise BaselineError("remotecache.vdf: the entry for one file is malformed")
        try:
            files[name] = {"sha": sha.lower(), "size": int(entry["size"]), "time": int(entry["time"])}
        except (KeyError, ValueError):
            raise BaselineError("remotecache.vdf: the entry for one file lacks a size or time") from None
    return files


def _read_vdf(path):
    if not fsutil.plain_file(path):
        return {}
    return parse_remotecache(path.read_bytes().decode("utf-8-sig"))


def steam_check(paths, run_dir):
    """The cloud files (relative to remote\\) whose remotecache.vdf entry or own bytes differ from the
    steam-live backup, or from pre before steam-live exists. Other VDF fields are ignored."""
    tag = "steam-live" if _manifest(run_dir, "steam-live") is not None else "pre"
    manifest = _manifest(run_dir, tag)
    if manifest is None:
        raise BaselineError("no pre-launch baseline in this run")
    names = set()
    old_vdf = _read_vdf(Path(run_dir) / "baseline" / tag / "files" / "steam_app" / "remotecache.vdf")
    new_vdf = _read_vdf(paths.app_user_dir / "remotecache.vdf")
    for name in set(old_vdf) | set(new_vdf):
        if (old_vdf.get(name) or {}).get("sha") != (new_vdf.get(name) or {}).get("sha"):
            names.add(name)
    old = {rel[len("remote/"):]: e["sha256"] for rel, e in manifest.get("steam_app", {}).items()
           if rel.startswith("remote/")}
    remote = Source("remote", paths.remote_dir, "tree", False)
    new = {rel: e["sha256"] for rel, e in _current(remote).items()}
    for name in set(old) | set(new):
        if old.get(name) != new.get(name):
            names.add(name)
    return sorted(names)


# --- registry --------------------------------------------------------------------------------------------------------

def registry_unchanged(chk):
    """True when a registry check found nothing that changed; a missing check, or one with an error, never is.
    The watcher's early diff is evidence only and doesn't count."""
    if isinstance(chk, dict) and chk.get("notApplicable") is True and "error" not in chk:
        return True
    return (isinstance(chk, dict) and "error" not in chk and not chk.get("changed") and not chk.get("added")
            and not chk.get("removed") and not chk.get("lastWriteChanged") and not chk.get("unityKeyAppeared")
            and chk.get("deviceId") == "unchanged")


def _regwatch(paths, run_dir, args, result, key):
    """Starts regwatch through WMI, waits for it, and returns its result file (deleted first)."""
    run_dir = Path(run_dir)
    out = run_dir / result
    config.assert_writable(paths, out)
    fsutil.unlink(out)
    if key is None and paths.spec.safety.registry_key is None:
        na = {"notApplicable": True}
        jsonio.write_atomic(out, na)
        return na
    argv = [str(paths.python_exe), "-B", "-I", str(paths.repo_root / "bridge" / "regwatch.py"), *args]
    if key is not None:
        argv += ["--key", key]
    elif paths.game != games.DEFAULT_GAME:
        argv += ["--game", paths.game]
    pid = procs.wmi_create(argv, str(run_dir))
    proc = procs.open_process(pid)
    if proc is not None:
        with proc:
            try:
                ours = os.path.normcase(proc.image_path()) == os.path.normcase(str(paths.python_exe))
            except procs.ProcError:
                ours = True              # mid-exit, its image path can't be read for a moment: wait for it
            if ours and not proc.wait(REGWATCH_WAIT_MS):
                raise BaselineError("regwatch didn't finish %s in %d s" % (result, REGWATCH_WAIT_MS // 1000))
    data = jsonio.read(out)
    if data is None:
        raise BaselineError("regwatch wrote no %s" % result)
    return data


def registry_snapshot(paths, run_dir, key=None):
    """The game's registry key now, as run_dir\\registry.json. The first snapshot of his own key also
    becomes the lab's golden copy; a test key never does."""
    run_dir = Path(run_dir)
    snap = _regwatch(paths, run_dir, ["snapshot", str(run_dir / "registry.json")], "registry.json", key)
    golden = paths.lab_root / "golden" / "registry.json"
    if key is None and not os.path.lexists(golden):
        config.assert_writable(paths, golden)
        golden.parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_atomic(golden, snap)
    return snap


def registry_after_settle(paths, run_dir, key=None):
    """Only for a failed launch with no attached PID. Never replaces registry-check.json."""
    try:
        result = _regwatch(paths, run_dir, ["settle", str(run_dir)], "registry-settle.json", key)
    except (BaselineError, procs.ProcError, OSError, ValueError):
        return "unverified"
    if isinstance(result, dict) and result.get("status") in ("match", "changed"):
        return result["status"]
    return "unverified"


def registry_restore(paths, run_dir, dry_run=False, key=None):
    """Undoes what the run's registry-check.json lists (a plan only when dry_run); returns registry-restore.json."""
    args = ["restore", str(Path(run_dir))] + ([] if dry_run else ["--yes"])
    return _regwatch(paths, run_dir, args, "registry-restore.json", key)


# --- describe --------------------------------------------------------------------------------------------------------

def registry_lines(chk, run=None):
    """A plain line for each thing a registry check found."""
    if chk is None:
        return ["The registry check is missing, so registry changes are unknown"]
    if "error" in chk:
        return ["The registry check failed: %s" % chk["error"]]
    if chk.get("notApplicable") is True:
        return []
    lines = []
    for c in chk["changed"]:                          # only numbers are shown: a text can be an id or a sign-in token
        numbers = type(c["before"]) is int and type(c["after"]) is int
        shown = ": %d -> %d" % (c["before"], c["after"]) if numbers else " (not a number, so not shown)"
        lines.append("Registry value %s changed%s" % (c["name"], shown))
    lines += ["Registry value %s was added" % a["name"] for a in chk["added"]]
    lines += ["Registry value %s was removed" % r["name"] for r in chk["removed"]]
    if chk.get("lastWriteChanged") and not lines:
        lines.append("The game wrote its registry key, but no value changed")
    if chk.get("deviceId", "unchanged") != "unchanged":
        lines.append("Unity's device id %s (RunPilot never writes that key, so there is nothing to restore)"
                     % chk["deviceId"])
    if chk.get("unityKeyAppeared"):
        lines.append("The Unity Technologies registry key appeared (RunPilot never writes that key)")
    if chk["changed"] or chk["added"] or chk["removed"]:
        lines.append("To undo the registry changes, on his yes: rp registry restore %s --yes" % (run or "<run>"))
    return lines


def describe(diff, run=None):
    """Plain text for a verify result: the fixed sentence when nothing changed, else every change."""
    registry = diff.get("registry")
    guard = set(diff.get("guard", []))
    if (not diff["changed"] and not diff["added"] and not diff["removed"] and not diff["steam"] and not guard
            and registry_unchanged(registry)):
        return UNCHANGED
    found = diff["changed"] or diff["added"] or diff["removed"] or diff["steam"] or guard
    if not found and (registry is None or "error" in registry):
        return "Your saves and settings couldn't be fully checked:\n" + "\n".join(
            "- " + line for line in registry_lines(registry, run) + ["No other change was found"])
    lines = ["the guard failed: BepInEx's preloader crashed and wrote %s in the game folder" % g for g in sorted(guard)]
    lines += ["Changed: %s" % x for x in diff["changed"]]
    lines += ["Added: %s" % x for x in diff["added"] if not (x.startswith("game_root/") and x[10:] in guard)]
    lines += ["Removed: %s" % x for x in diff["removed"]]
    lines += ["Steam cloud file changed: %s" % x for x in diff["steam"]]
    lines += registry_lines(registry, run)
    return "Your saves and settings changed:\n" + "\n".join("- " + line for line in lines)
