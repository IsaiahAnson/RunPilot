"""The Update Gate's reckoning: what a played game of the whole mod pack says, and what the games with and without the
waiting updates say next to each other. Nothing here starts a game, and nothing here asks the mod manager anything.

Every played game leaves one row in <lab>\\update-gate.jsonl, which outlives the lab's run folders. A row says which
pack it was (the files the profile got and what is off in it), on which build of the game and of RunPilot, how long it
was played, how far it got, and which errors the log had, by signature. A later gate takes the rows with the same key
instead of a launch, so an ordinary week costs two launches.

A row that is missing something says so and never stands in for anything, and data that is missing is never "clear".
"""

import hashlib
import json
import re
from collections import namedtuple

from . import checks, config, issuewatch, jsonio, profiles

LEDGER = "update-gate.jsonl"
RUNS = 2                       # played games a side needs: one sighting of an error proves nothing
PLAY_S = 180                   # game seconds of play
NO_STEAM = "steam init failed"
NO_START = "no start"          # what shown_in calls a pack that didn't come to the title
IGNORE = "update-gate-ignore.txt"
LOUD_TIMES, LOUD_LINES = 10, 100        # a known error counts when it comes this much oftener, and this often
UNCHANGED = "unchanged"        # what a row says of the owner's saves after a clean check
RECKONED = 3                   # raise it when facts() reads a game in another way: older rows then stand in no more

Changes = namedtuple("Changes", "updates added untakeable notes")
Comparison = namedtuple("Comparison", "new louder lost no_start once gone ignored")
Split = namedtuple("Split", "held left exact wide tied", defaults=([],))


class Spent(Exception):
    """No launch is left for the search."""


# ---- one played game -------------------------------------------------------------------------------------

def pack_of(marker):
    """The mod pack a lab profile holds, as one hash: its files and the folders that are off. Not its settings, which
    the mods rewrite at every start."""
    off = sorted(path for path, state in (marker.get("toggles") or {}).items() if state == "off")
    return _sha([sorted((marker.get("files") or {}).items()), off])


def runpilot_of(marker):
    return _sha(sorted((marker.get("runpilot") or {}).items()))


def plays_of(steps):
    """What a run of the gate plays, its start and its steps, as one hash."""
    return _sha([RECKONED, steps])


def facts(vr, marker, build, play_s, side, set_id, at, *, saves, plays):
    """The row for one variant's record vr, played from the lab profile with this marker on game build `build`. side is
    "before" or "after", at an ISO time, saves what was wrong with the save check after it or None, plays plays_of its
    steps. An error's text is its whole first line: it can hold a name, so whoever shows it redacts it first and cuts it
    then."""
    reached, why = _reached(vr, play_s)
    dropped = vr.get("logs_dropped") or 0
    if reached == "played" and dropped:
        why = "%d log records were dropped" % dropped
    if reached == "played" and saves:
        why = saves
    boot = checks.boot_logs(vr)
    early = {id(r) for r in boot}
    at_start = _errors([*(vr.get("startup_logs") or []), *boot])
    in_play = _errors(r for r in vr.get("logs") or [] if id(r) not in early)
    for sig in [s for s in in_play if s in at_start]:          # one error, however long it goes on
        at_start[sig]["n"] += in_play.pop(sig)["n"]
    loaded, broken, plugins = _mods(vr, marker)
    return {"run": vr.get("run_id") or (vr.get("launch_stop") or {}).get("runId") or set_id, "set": set_id, "at": at,
            "side": side, "pack": pack_of(marker), "build": build, "runpilot": runpilot_of(marker), "play": play_s,
            "plays": plays, "saves": saves or UNCHANGED, "reached": reached, "why": why, "dropped": dropped,
            "boot": at_start, "inplay": in_play, "loaded": loaded, "plugins": plugins,
            "broken": broken, "off": sorted({path.split("/")[1] for path, state in (marker.get("toggles") or {}).items()
                                             if state == "off" and "/" in path}),
            "packages": dict(marker.get("packages") or {})}


def _reached(vr, play_s):
    """(how far the game got, why it got no further). refused: no game came up, or Steam let it do nothing. nothing: it
    came up and ended before the title. timeout: the lab gave up waiting for the title. run: it was at the title,
    and the play wasn't seen to its end. played."""
    error = vr.get("error")
    if vr.get("manifest") is None and vr.get("hello") is None:
        came_up = vr.get("launch_stop") and NO_STEAM not in str(error)
        if came_up and "the wait for the title screen took longer than" in str(error):
            return "timeout", error
        return ("nothing" if came_up else "refused"), error or "the launch left no record"
    phase = (vr.get("phases") or {}).get("play") or {}
    if error or phase.get("status") != "ok":
        return "run", error or phase.get("why") or "the play phase is %s" % (phase.get("status") or "missing")
    pilot = (vr.get("results") or {}).get("autopilot")
    seconds = pilot.get("seconds") if isinstance(pilot, dict) else None
    if not isinstance(seconds, (int, float)):
        return "run", "nothing says how long it played"
    if pilot.get("ended") != "done" or seconds < play_s - 1:
        return "run", "the run was over after %d s of %d" % (seconds, play_s)
    return _read_in_full(vr)


def _read_in_full(vr):
    """Whether the start-up log says all there is. The loader writes a line before it starts a plugin, so one without a
    line was started in a part of the log that nobody read, and its errors would be there too. RunPilot's own is where the
    read-back ends."""
    if not vr.get("startup_logs"):
        return "run", "no start-up log was read"
    mods = ["%s %s" % (p.get("name"), p.get("version")) for p in checks._plugins(vr)
            if p.get("guid") != profiles.RUNPILOT_GUID]
    if not mods:
        return "run", "the game listed no mods"
    begun = {found.group(1) for found in (checks.LOADING.match(str(r.get("text") or ""))
                                          for r in [*vr["startup_logs"], *checks.boot_logs(vr)]) if found}
    silent = sum(mod not in begun for mod in mods)
    if silent:
        return "run", "the start-up log wasn't read in full: it has no line for %d of %d mods" % (silent, len(mods))
    return "played", None


def _errors(records):
    """{signature: {n, level, source, plugin, text}} for the errors among the log records."""
    found = {}
    for r in records:
        if str(r.get("level")).casefold() not in checks.ERROR_LEVELS:
            continue
        text = next(iter(str(r.get("text") or "").splitlines()), "")
        sig = r.get("sig") or "raw:" + hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:8]
        same = found.setdefault(sig, {
            "n": 0, "level": r["level"], "source": r.get("source"), "plugin": r.get("plugin"), "text": text})
        same["n"] += r.get("repeat") or 1
    return found


def _mods(vr, marker):
    """(loaded, broken, plugins), with one package per distinct plugin ID under each display name. The game lists a plugin
    whose start failed like any other; one the loader left out over a missing dependency it doesn't list at all, and
    that one is found by its name."""
    listed, names, plugins = set(), {}, {}
    for p in checks._plugins(vr):
        parts = str(p.get("file") or "").replace("\\", "/").split("/")
        if len(parts) > 2:
            listed.add(parts[1])
            guid, name = p.get("guid"), p.get("name")
            if guid and name and guid != profiles.RUNPILOT_GUID:
                plugins.setdefault(str(name), {})[str(guid).casefold()] = parts[1]
            for key in (p.get("guid"), "%s %s" % (p.get("name"), p.get("version"))):
                names[str(key).casefold()] = parts[1]
    by_name = {_plain(package.split("-", 1)[-1]): package for package in marker.get("packages") or {}}
    broken = set()
    for _, mod, did in checks._broken_starts([*(vr.get("startup_logs") or []), *checks.boot_logs(vr)]):
        package = names.get(mod.casefold()) or by_name.get(_plain(mod.rpartition(" ")[0]))
        if did == "couldn't start" and package:
            broken.add(package)
    return sorted(listed - broken), sorted(broken), {
        name: sorted(package for package in ids.values() if package not in broken) for name, ids in plugins.items()}


def duplicates(before, after):
    """By package, names loaded once in every baseline run and more than once in a single updated run.
    An author handoff can leave the old DLL beside a new dependency. Name both suppliers when reporting updates."""
    found = {}
    if not before:
        return found
    for row in after:
        for name, packages in row.get("plugins", {}).items():
            if len(packages) < 2 or any(len(r.get("plugins", {}).get(name, [])) != 1 for r in before):
                continue
            for package in set(packages).union(*(r["plugins"][name] for r in before)):
                counts = found.setdefault(package, {})
                counts[name] = max(len(packages), counts.get(name, 0))
    return found


def _plain(name):
    return re.sub(r"[\W_]", "", name).casefold()


def _sha(obj):
    return hashlib.sha256(json.dumps(obj).encode("utf-8")).hexdigest()


# ---- the ledger ------------------------------------------------------------------------------------------

def complete(row):
    """Whether a row says all there is to say about its game, and the owner's saves are as they were."""
    return row["reached"] == "played" and row["dropped"] == 0 and row.get("saves") == UNCHANGED


def key(row):
    """What has to be the same for one game to stand in for another."""
    return row["pack"], row["build"], row["runpilot"], row["play"], row.get("plays")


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


def stand_ins(found, wanted_key, want=RUNS, *, also=None):
    """The newest complete rows with that key or a matching whole-run key (also) for a short search. A start that
    didn't finish disqualifies older evidence of either length, so a crash can't disappear on the next call."""
    eligible = (wanted_key,) if also is None else (wanted_key, also)
    matches = []
    for row in reversed(found):
        if len(matches) >= want:
            break
        if key(row) not in eligible or row["reached"] == "refused":
            continue
        if not complete(row):
            break
        matches.append(row)
    return matches


def unfinished(found, wanted_key):
    """The rows with that key whose game came up and that aren't complete, oldest first."""
    return [r for r in found if key(r) == wanted_key and r["reached"] != "refused" and not complete(r)]


def last_build(found, pack, build, play, plays):
    """A side of complete rows of a pack from one other build of the game than `build`, the last one that has a side, or
    nothing. No more can be played on that build, so a crash there takes none of them away."""
    for r in reversed(found):
        if (r["pack"], r["play"], r.get("plays")) == (pack, play, plays) and r["build"] not in (None, build):
            side = _whole(found, key(r))[:RUNS]
            if len(side) == RUNS:
                return side
    return []


def _whole(found, wanted_key):
    return [r for r in reversed(found) if complete(r) and key(r) == wanted_key]


# ---- errors that the owner called harmless -----------------------------------------------------------------

def ignored(paths):
    """{signature: why} from <lab>\\update-gate-ignore.txt: a "<signature>  <day>  <why>" a line, # for a comment."""
    return {sig: " ".join(rest[1:]) for sig, *rest in (line.split(None, 2) for line in _ignore_lines(paths)
                                                       if line.strip() and not line.startswith("#"))}


def ignore(paths, sig, why, day):
    """Puts a signature on that list, in place of the line it has there."""
    kept = [line for line in _ignore_lines(paths) if line.split(None, 1)[:1] != [sig]]
    kept.append("%s  %s  %s" % (sig, day, " ".join(why.split())))
    profiles._write(paths, paths.lab_root / IGNORE, ("\n".join(kept) + "\n").encode("utf-8"))


def _ignore_lines(paths):
    try:
        return (paths.lab_root / IGNORE).read_text("utf-8-sig").splitlines()
    except FileNotFoundError:
        return []


# ---- what changed ------------------------------------------------------------------------------------------

def changes(mods, next_mods, has_folder):
    """What the updates profile (next_mods) has over the main one (mods), both as profiles.read_mods gives them.

    updates are the packages of the main profile that are newer there, {name: (old, new)}; added are those the main
    profile doesn't have on and an update needs. Anything else that differs is named in notes and stays as it is in the
    main profile. A package without a folder of its own (has_folder) can't be taken: untakeable, {name: why}."""
    have, there = ({m.name: m for m in side if not profiles._is_excluded(m.name)} for side in (mods, next_mods))
    updates, added, untakeable, notes = {}, {}, {}, []
    for name, mod in have.items():
        new = there.get(name)
        if not mod.enabled or new is None or not new.enabled or _number(new.version) <= _number(mod.version):
            continue
        if has_folder(name):
            updates[name] = (mod.version, new.version)
        else:
            untakeable[name] = "%s has no folder of its own, so the lab can't take it" % new.version
    todo = [*updates]
    while todo:
        for dep in there[todo.pop(0)].deps:
            name = profiles._base_name(dep)
            new, old = there.get(name), have.get(name)
            if new is None or not new.enabled or name in updates or name in added or old is not None and old.enabled:
                continue
            if has_folder(name):
                added[name] = new.version
                todo.append(name)
            else:
                untakeable[name] = "%s has no folder of its own, so the lab can't take it" % new.version
    for name, mod in have.items():
        new = there.get(name)
        if name in added:
            continue
        if new is None:
            if mod.enabled:
                notes.append("%s isn't in the updates profile" % name)
        elif not mod.enabled:
            if _number(new.version) > _number(mod.version):
                notes.append("%s %s is off in the main profile" % (name, new.version))
        elif _number(new.version) < _number(mod.version):
            notes.append("%s is older in the updates profile: %s, not %s" % (name, new.version, mod.version))
        elif new.version != mod.version and not new.enabled:
            notes.append("%s %s is disabled in the updates profile" % (name, new.version))
    notes += ["%s is only in the updates profile, and no update needs it" % name for name, new in there.items()
              if name not in have and new.enabled and name not in added and name not in untakeable]
    return Changes(updates, added, untakeable, notes)


def groups(found, mods, next_mods):
    """The packages that changes() found, as tuples of those that have to go together, in mods.yml order. Two belong
    together only when one needs a version of the other that the main profile doesn't have: nearly every mod lists the
    same few libraries, and tying them all to a library's update would leave nothing to search."""
    have, there = {m.name: m for m in mods if m.enabled}, {m.name: m for m in next_mods}
    place = {}
    for m in [*mods, *next_mods]:
        place.setdefault(m.name, len(place))
    names = sorted([*found.updates, *found.added], key=place.get)
    group = {name: [name] for name in names}
    for name in names:
        for dep in there[name].deps:
            other = profiles._base_name(dep)
            if other not in group or group[other] is group[name]:
                continue
            if other not in have or _number(dep[len(other) + 1:] or "0") > _number(have[other].version):
                group[name].extend(group[other])
                for moved in group[other]:
                    group[moved] = group[name]
    return [*dict.fromkeys(tuple(sorted(group[name], key=place.get)) for name in names)]


def _number(version):
    return tuple(int(part) for part in version.split("."))


# ---- comparing the two sides ---------------------------------------------------------------------------------

def compare(before, after, ignore=()):
    """What the "after" rows have that the "before" rows don't, each error as the row has it plus where (boot only when
    it was at the start every time), runs (how many of the `of` runs had it) and least (how often it has to come to
    count)."""
    had, has = [_seen(r) for r in before], [_seen(r) for r in after]
    new, louder, once, skipped = {}, {}, {}, []
    for sig in dict.fromkeys(s for seen in has for s in seen):
        known = max((seen[sig]["n"] for seen in had if sig in seen), default=0)
        least = max(LOUD_LINES, LOUD_TIMES * known) if known else 1
        hits = [seen[sig] for seen in has if sig in seen and seen[sig]["n"] >= least]
        if not hits:
            continue
        if sig in ignore:
            skipped.append(sig)
            continue
        (once if len(hits) < RUNS else louder if known else new)[sig] = _together(hits, least, len(has))
    gone = {sig: _together([seen[sig] for seen in had], 1, len(had)) for sig in (had[0] if had else {})
            if after and all(map(complete, after)) and all(sig in seen for seen in had)
            and not any(sig in seen for seen in has)}
    ran, runs = [set(r["loaded"]) for r in before if _at_title(r)], [r for r in after if _at_title(r)]
    lost = sorted(name for name in (set.intersection(*ran) if ran else ())
                  if sum(name not in r["loaded"] for r in runs) >= RUNS)
    no_start = bool(before) and all(r["reached"] == "played" for r in before) and len(after) >= RUNS \
        and all(r["reached"] == "nothing" for r in after)
    return Comparison(new, louder, lost, no_start, once, gone, sorted(skipped))


def broke(c):
    return bool(c.new or c.louder or c.lost or c.no_start)


def shown_in(c, row):
    """The breaks in c that this row has: signatures, packages that loaded nothing, and NO_START."""
    seen = _seen(row)
    return [sig for sig, rec in [*c.new.items(), *c.louder.items()] if sig in seen and seen[sig]["n"] >= rec["least"]] \
        + [name for name in c.lost if _at_title(row) and name not in row["loaded"] and name not in row["off"]] \
        + [NO_START] * (c.no_start and row["reached"] == "nothing")


def _seen(row):
    return {sig: dict(rec, where=where) for where in ("inplay", "boot") for sig, rec in row[where].items()}


def _together(hits, least, of):
    return dict(max(hits, key=lambda hit: hit["n"]), runs=len(hits), of=of, least=least,
                where="boot" if all(hit["where"] == "boot" for hit in hits) else "inplay")


def _at_title(row):
    """A game that never came to its title lists no plugins, which says nothing about them."""
    return row["reached"] in ("run", "played")


# ---- the verdict -----------------------------------------------------------------------------------------------

def judge(before, after, c, found, off, plugged=(), game=False):
    """{word, why, untested} for the rows of both sides, their comparison c, the changes found, the packages the lab keeps
    off on both, and those that have a plugin, which the game lists once it is loaded. word is clear, hold or not tested.
    What is missing on the "before" side leaves nothing to hold a break against, so that goes first; a break that two
    "after" runs showed counts whatever else is missing there. game: the sides are one pack on two builds of the game, and
    no mod changed."""
    untested = dict(found.untakeable, **idle([*found.updates, *found.added], before, after, off, plugged, c.lost))
    ran = {name for r in (*before, *after) for name in r["loaded"]} - {*off}

    def said(word, why):
        return {"word": word, "why": why, "untested": untested}

    for same in (before, after) if game else ([*before, *after],):
        if len({r["build"] for r in same}) > 1:
            return said("not tested", "the game was updated meanwhile")
        if len({r["runpilot"] for r in same}) > 1:
            return said("not tested", "RunPilot's build changed meanwhile")
    nothing = "no update could be tested in the lab"
    if not game and all(name in untested and name not in ran for name in found.updates):
        return said("not tested", nothing)
    short = _short(before, "on the old build" if game else "without the updates")
    if short:
        return said("not tested", short)
    if c.no_start:
        return said("hold", "the pack doesn't start %s: %s" % (
            "on the new build" if game else "with these updates", after[-1]["why"]))
    if broke(c):
        return said("hold", ", ".join(
            [_count(len(some), what) for some, what in ((c.new, "new error"), (c.louder, "louder error")) if some]
            + ["%s no longer loads" % name for name in c.lost]))
    short = _short(after, "on the new build" if game else "with the updates")
    if short:
        return said("not tested", short)
    if not game and all(name in untested for name in found.updates):
        return said("not tested", nothing)
    return said("clear", played(after))


def idle(names, before, after, off, plugged=(), lost=()):
    """{name: why} for those of the updated packages in names that the "after" rows don't speak for, because the new
    version didn't run in every one. One that is lost is a break, which is more than that."""
    dead = {name for r in before for name in r["broken"]} & {name for r in after for name in r["broken"]}
    had, has = ([r["loaded"] for r in rows if _at_title(r)] for rows in (before, after))
    why = {}
    for name in names:
        if name in off:
            why[name] = "the lab keeps it off"
        elif name in dead:
            why[name] = "it doesn't start in the lab, with or without the update"
        elif name in plugged and name not in lost and not all(name in loaded for loaded in has):
            why[name] = "the game didn't load it in every run with the update" if any(
                name in loaded for loaded in had + has) else "the game doesn't load it, with or without the update"
    return why


def played(side):
    """What clean runs of a side say, and no more than that."""
    return "no new errors in %s and %s of play" % (
        _count(len(side), "start"), _count(round(sum(r["play"] for r in side) / 60), "minute"))


def _short(side, which):
    """What a side lacks, or None: RUNS played games at least, and no other that wasn't played to its end."""
    good = sum(map(complete, side))
    if good == len(side) >= RUNS:
        return None
    why = next((r["why"] for r in side if not complete(r)), None)
    tip = "; a shorter --play may help" if any(r["reached"] == "played" and r["dropped"] for r in side) else ""
    return "the pack %s was played to its end in only %d of %d runs%s%s" % (
        which, good, max(len(side), RUNS), ": %s" % why if why else "", tip)


def _count(n, what):
    return "%d %s%s" % (n, what, "" if n == 1 else "s")


# ---- which update did it ---------------------------------------------------------------------------------------

def named(record, packages):
    """The packages whose name an error has in its plugin, source or text. Names under four letters are in any text."""
    text = _plain(" ".join(str(record.get(k) or "") for k in ("plugin", "source", "text")))
    return [p for p in packages if len(_plain(p.split("-", 1)[-1])) >= 4 and _plain(p.split("-", 1)[-1]) in text]


def split(groups, shows, tie=lambda parts, *halves: parts):
    """groups together show the break. shows(some) plays them and says whether they still do, or None when they can't be
    played without others; it raises Spent when no launch is left. tie(parts, *halves) is asked when two halves gave no
    yes and one no answer: it puts the parts, lists of groups, together that can't be played apart, and tied are the ones
    of held that are such a part. When the search can't go on, exact is False and nobody has played what is left. wide: the
    last of held is more than one part, and nobody has played them apart."""
    told = {}

    def breaks(parts):
        some = _joined(parts)
        if tuple(some) not in told:
            told[tuple(some)] = shows(some)
        return told[tuple(some)]

    held, left, down, tied = [], [*groups], [], []
    try:
        while left and (not held or breaks([left])):
            down = [[g] for g in left]
            while len(down) > 1:
                half, rest = down[:len(down) // 2], down[len(down) // 2:]
                if not breaks(half) and not breaks(rest):
                    if None not in (breaks(half), breaks(rest)):
                        # A break spans the halves. Keep only removals that still reproduce it.
                        # Work on parts, so a dependency group is never split here.
                        for part in down[:]:
                            if len(down) <= 2:
                                break
                            smaller = [p for p in down if p != part]
                            if breaks(smaller):
                                down = smaller
                        break
                    parts = tie(down, _joined(half), _joined(rest))
                    if len(parts) == len(down):
                        raise Spent()
                    down = parts
                else:
                    down = half if breaks(half) else rest
            # Being tied in a larger set doesn't prove that every member needs the others.
            # Test individual groups before putting the whole tie on hold.
            if len(down) == 1 and len(down[0]) > 1:
                for group in down[0]:
                    if breaks([[group]]):
                        down = [[group]]
                        break
            held.append(_joined(down))
            tied += [held[-1]] * (len(down) == 1 < len(held[-1]))
            left, down = [g for g in left if g not in held[-1]], []
    except Spent:
        last = _joined(down)
        if len(down) == 1 and len(last) > 1:
            tied.append(last)
        return Split(held + [last] * bool(last), [g for g in left if g not in last], False, len(down) > 1, tied)
    return Split(held, left, True, False, tied)


def _joined(parts):
    return [group for part in parts for group in part]
