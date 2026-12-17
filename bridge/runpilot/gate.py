"""The Update Gate's reckoning: what a played game of the whole mod pack says, and what the games with and without the
waiting updates say next to each other. Nothing here starts a game, and nothing here asks the mod manager anything.

Every played game leaves one row in <lab>\\update-gate.jsonl, which outlives the lab's run folders. A row says which pack
it was (the files the profile got and what is off in it), on which build of the game and of RunPilot, how long it was
played, how far it got, and which errors the log had, by signature. A later gate takes the rows with the same key
instead of a launch, so an ordinary week costs two launches.

A row that is missing something says so and never stands in for anything.
"""

import hashlib
import json
import re

from . import checks, config, issuewatch, jsonio

LEDGER = "update-gate.jsonl"
RUNS = 2                       # played games a side needs: one sighting of an error proves nothing
PLAY_S = 180                   # game seconds of play
NO_STEAM = "steam init failed"


# ---- one played game -------------------------------------------------------------------------------------

def pack_of(marker):
    """The mod pack a lab profile holds, as one hash: its files and the folders that are off. Not its settings, which
    the mods rewrite at every start."""
    off = sorted(path for path, state in (marker.get("toggles") or {}).items() if state == "off")
    return _sha([sorted((marker.get("files") or {}).items()), off])


def runpilot_of(marker):
    return _sha(sorted((marker.get("runpilot") or {}).items()))


def facts(vr, marker, build, play_s, side, set_id, at):
    """The row for one variant's record vr, played from the lab profile with this marker on game build `build`. side is
    "before" or "after", at an ISO time. An error's text is its whole first line: it can hold a name, so whoever shows
    it redacts it first and cuts it then."""
    reached, why = _reached(vr)
    dropped = vr.get("logs_dropped") or 0
    if reached == "played" and dropped:
        why = "%d log records were dropped" % dropped
    boot = checks.boot_logs(vr)
    early = {id(r) for r in boot}
    at_start = _errors([*(vr.get("startup_logs") or []), *boot])
    in_play = _errors(r for r in vr.get("logs") or [] if id(r) not in early)
    for sig in [s for s in in_play if s in at_start]:          # one error, however long it goes on
        at_start[sig]["n"] += in_play.pop(sig)["n"]
    loaded, broken = _mods(vr, marker)
    return {"run": vr.get("run_id") or (vr.get("launch_stop") or {}).get("runId") or set_id, "set": set_id, "at": at,
            "side": side, "pack": pack_of(marker), "build": build, "runpilot": runpilot_of(marker), "play": play_s,
            "reached": reached, "why": why, "dropped": dropped, "boot": at_start, "inplay": in_play, "loaded": loaded,
            "broken": broken, "off": sorted({path.split("/")[1] for path, state in (marker.get("toggles") or {}).items()
                                             if state == "off" and "/" in path}),
            "packages": dict(marker.get("packages") or {})}


def _reached(vr):
    """(how far the game got, why it got no further). refused: no game came up, or Steam let it do nothing. nothing: it
    came up and ended before the title. run: it was at the title, and the play wasn't seen to its end. played."""
    error = vr.get("error")
    if vr.get("manifest") is None and vr.get("hello") is None:
        came_up = vr.get("launch_stop") and NO_STEAM not in str(error)
        return ("nothing" if came_up else "refused"), error or "the launch left no record"
    phase = (vr.get("phases") or {}).get("play") or {}
    if error or phase.get("status") != "ok":
        return "run", error or phase.get("why") or "the play phase is %s" % (phase.get("status") or "missing")
    if not vr.get("startup_logs"):
        return "run", "no start-up log was read"
    return "played", None


def _errors(records):
    """{signature: {n, level, source, plugin, text}} for the errors among the log records."""
    found = {}
    for r in records:
        if str(r.get("level")).casefold() not in checks.ERROR_LEVELS:
            continue
        text = next(iter(str(r.get("text") or "").splitlines()), "")
        same = found.setdefault(r.get("sig") or "raw:" + text, {
            "n": 0, "level": r["level"], "source": r.get("source"), "plugin": r.get("plugin"), "text": text})
        same["n"] += r.get("repeat") or 1
    return found


def _mods(vr, marker):
    """(loaded, broken), the packages whose plugins run and those with one that couldn't start. The game lists a plugin
    whose start failed like any other; one the loader left out over a missing dependency it doesn't list at all, and
    that one is found by its name."""
    listed, names = set(), {}
    for p in checks._plugins(vr):
        parts = str(p.get("file") or "").replace("\\", "/").split("/")
        if len(parts) > 2:
            listed.add(parts[1])
            for key in (p.get("guid"), "%s %s" % (p.get("name"), p.get("version"))):
                names[str(key).casefold()] = parts[1]
    by_name = {_plain(package.split("-", 1)[-1]): package for package in marker.get("packages") or {}}
    broken = set()
    for _, mod, did in checks._broken_starts([*(vr.get("startup_logs") or []), *checks.boot_logs(vr)]):
        package = names.get(mod.casefold()) or by_name.get(_plain(mod.rpartition(" ")[0]))
        if did == "couldn't start" and package:
            broken.add(package)
    return sorted(listed - broken), sorted(broken)


def _plain(name):
    return re.sub(r"[\W_]", "", name).casefold()


def _sha(obj):
    return hashlib.sha256(json.dumps(obj).encode("utf-8")).hexdigest()


# ---- the ledger ------------------------------------------------------------------------------------------

def complete(row):
    """Whether a row says all there is to say about its game."""
    return row["reached"] == "played" and row["dropped"] == 0


def key(row):
    """What has to be the same for one game to stand in for another."""
    return row["pack"], row["build"], row["runpilot"], row["play"]


def ledger(paths):
    return paths.lab_root / LEDGER


def rows(paths):
    """The rows on file, oldest first, one per run."""
    found = {}
    for r in issuewatch._lines(ledger(paths)):
        if isinstance(r.get("run"), str):
            found.setdefault(r["run"], r)
    return [*found.values()]


def record(paths, row):
    """Puts a row on file, unless its run has one."""
    if row["run"] in {r["run"] for r in rows(paths)}:
        return
    target = config.assert_writable(paths, ledger(paths))
    if target.is_file() and not target.read_bytes().endswith(b"\n"):
        with open(target, "ab") as f:                      # a write that was cut short: the next row gets its own line
            f.write(b"\n")
    jsonio.append_jsonl(target, row)


def stand_ins(found, wanted_key, want=RUNS):
    """The newest complete rows with that key, want of them at most. The caller plays what is missing."""
    return [r for r in reversed(found) if complete(r) and key(r) == wanted_key][:want]
