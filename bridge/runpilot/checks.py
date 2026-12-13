"""Checks: grading what a variant recorded into rows that carry their evidence.

A row is PASS, FAIL, SKIP, LOOK or INCONCLUSIVE. Missing data is FAIL with `no data: <what>`, never a silent
pass. evaluate() grades one check against one variant; compare() says whether two variants' manifests differ
only by the toggle; grade() fills a result set's rows, verdicts, comparable and diffs."""

import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import launcher
from .steps import matches

BLOCKING_GUARD = "OutputBadFileResults"       # the lab's own profile files were bad
PC_KINDS = ("harness.focus_stolen", "harness.cursor_clipped")
ERROR_LEVELS = ("error", "fatal")
DROP = 0.99                                   # "dropped" and "unchanged" turn on a 1% fall below the baseline
EVIDENCE_MAX = 6
IGNORED_MANIFEST_KEYS = ("runId", "plugins", "profile", "ready", "notReady")      # the last two are about timing
HAPPENS = ("present", "present_on_all", "dropped_on_all", "decreasing", "increasing")     # these want something to happen
SERIES_EXPECT = ("never", "present_on_all", "dropped_on_all", "unchanged", "decreasing", "increasing", "constant",
                 "present", "absent")
OPS = {"eq": lambda a, b: a == b, "ne": lambda a, b: a != b, "lt": lambda a, b: a < b, "le": lambda a, b: a <= b,
       "gt": lambda a, b: a > b, "ge": lambda a, b: a >= b, "contains": lambda a, b: b in a,
       "in": lambda a, b: a in b}
FINE = ("PASS", "LOOK")                       # the only words that make a pass; LOOK is a frame for a reviewer
CAUSES = ("startup_threw", "mod_applied")     # how the game and the mod under test started: nothing after it means much
AROUND = ("saves_unchanged", "single_player", "pc_untouched", "no_new_errors", "plugin_loaded") + CAUSES
NO_BEHAVIOUR = "no behaviour check: this shows the mod loads, not that it works"       # when AROUND is all there was
STARTS = "Awake|Start|OnEnable"
# Such a method in a stack: Type.Start (), Type:Start(), the body of one that is a coroutine, or the detour a hook on it
# leaves, which names the method between angle brackets.
START_FRAME = re.compile(
    r"^\s*(?:at )?(?:\(wrapper [^)]*\) )?(?:[^\s(<]*<([^\s<>]+)::(%s)>|([^\s(<]+)[.:](%s) ?\(|"
    r"([^\s(<]+)[+/]<(%s)>d__\d+[.:]MoveNext ?\()" % (STARTS, STARTS, STARTS))
# How the names of types that aren't a mod's begin: the game's and those of what ships with it, .NET's (a process, a
# listener and every async method have a Start), and the loader's, which is under everything a plugin does in Awake. The
# game has types without a namespace too. Those count as a mod's: a plugin owns the record, and a scenario can say that
# it expects the error.
NOT_A_MODS = frozenset(("RoR2", "EntityStates", "HG", "ThreeEyedGames", "VultureHunter", "KinematicCharacterController", "AK",
                        "Tayx", "UnityEngine", "Unity", "TMPro", "Rewired", "BepInEx", "System"))
LOADING = re.compile(r"Loading \[(.+)\]$")                                   # the loader's line before it starts a plugin
BY_LOADER = re.compile(r"BepInEx\.Bootstrap\.Chainloader(?:\.|::?)Start\b")      # and its frame while it does
NOT_APPLIED = ("not applied", "was skipped")


@dataclass
class Row:
    name: str
    status: str
    expect: str
    evidence: list = field(default_factory=list)
    data: dict = field(default_factory=dict)


class _NoData(Exception):
    pass


def _no_data(name, expect, what):
    return Row(name, "FAIL", expect, ["no data: %s" % what])


def _marker(vr, name):
    for m in vr.get("markers") or []:
        if m.get("name") == name and isinstance(m.get("t"), (int, float)):
            return m
    raise _NoData("no marker named %s" % name)


def _count_ok(count, lo, hi):
    return (lo is None or count >= lo) and (hi is None or count <= hi)


def _bounds(args):
    lo, hi = args.get("min"), args.get("max")
    if lo is None and hi is None:
        lo = 1
    return lo, hi


def _bounds_text(lo, hi):
    if lo is not None and hi is not None:
        return "exactly %d" % lo if lo == hi else "%d to %d" % (lo, hi)
    return "at least %d" % lo if lo is not None else ("none" if hi == 0 else "at most %d" % hi)


# ---- log -------------------------------------------------------------------------------------------------

def _entry(rec):
    return "%s\n%s" % (rec.get("text") or "", rec.get("stack") or "")


def _log_line(rec):
    line = "[%s] %s: %s" % (rec.get("level"), rec.get("source"), rec.get("text") or "")          # whole: the report cuts it after redaction
    repeat = rec.get("repeat") or 1
    where = "startup" if rec.get("startup") else "t=%s" % rec.get("t")
    return "%s%s (%s)" % (line, " x%d" % repeat if repeat > 1 else "", where)


def _same(a, b):
    return isinstance(a, str) and isinstance(b, str) and a.casefold() == b.casefold()


def _log(args, vr):
    parts = []
    for key in ("text", "contains", "pattern"):
        if args.get(key) is not None:
            parts.append("%s %r" % ("matching" if key == "pattern" else "containing", args[key]))
    if args.get("contains_any"):
        parts.append("containing any of %s" % ", ".join(map(repr, args["contains_any"])))
    for key in ("level", "source", "plugin"):
        if args.get(key) is not None:
            parts.append("%s %s" % (key, args[key]))
    scope = "at startup" if args.get("phase") == "startup" else \
        ("after %s" % args["after"] if args.get("after") else "in the whole run")
    none_of = args.get("none_of")
    lo, hi = (None, 0) if none_of else _bounds(args)
    if none_of:
        name = "log: none of %s %s" % (", ".join(map(repr, none_of)), scope)
    else:
        name = "log: lines %s %s" % (" ".join(parts) or "of any kind", scope)
    expect = "%s matching lines" % _bounds_text(lo, hi)

    if args.get("phase") == "startup":
        pool = list(vr.get("startup_logs") or [])
        if not pool:
            return _no_data(name, expect, "no startup log records were read")
    elif args.get("after"):
        try:
            mark = _marker(vr, args["after"])
        except _NoData as e:                    # under the check's own name: the A/B table joins rows by name
            return _no_data(name, expect, str(e))
        if not vr.get("logs"):                  # a marker alone doesn't show that the lines after it were read
            return _no_data(name, expect, "no live log records were read")
        pool = [r for r in vr.get("logs") or [] if isinstance(r.get("t"), (int, float)) and r["t"] >= mark["t"]]
    else:
        pool = list(vr.get("startup_logs") or []) + list(vr.get("logs") or [])
        if not pool:
            return _no_data(name, expect, "no log records were read")

    pattern = re.compile(args["pattern"]) if args.get("pattern") is not None else None

    def hit(rec):
        entry = _entry(rec)
        for key in ("level", "source", "plugin"):
            if args.get(key) is not None and not _same(rec.get(key), args[key]):
                return False
        for key in ("text", "contains"):
            if args.get(key) is not None and args[key] not in entry:
                return False
        if pattern is not None and not pattern.search(entry):
            return False
        if args.get("contains_any") and not any(s in entry for s in args["contains_any"]):
            return False
        if none_of and not any(s in entry for s in none_of):
            return False
        return True

    hits = [r for r in pool if hit(r)]
    count = sum(r.get("repeat") or 1 for r in hits)
    evidence = ["%d matching line%s" % (count, "" if count == 1 else "s")] if not hits else []
    evidence += [_log_line(r) for r in hits[:EVIDENCE_MAX]]
    if len(hits) > EVIDENCE_MAX:
        evidence.append("and %d more" % (len(hits) - EVIDENCE_MAX))
    return Row(name, "PASS" if _count_ok(count, lo, hi) else "FAIL", expect, evidence,
               {"count": count, "short": lo is not None and count < lo})


# ---- event -----------------------------------------------------------------------------------------------

def _event(args, vr):
    kind, match = args.get("kind"), args.get("match") or {}
    lo, hi = _bounds(args)
    name = "event: %s%s%s" % (kind, " with " + ", ".join("%s %s" % kv for kv in match.items()) if match else "",
                              " after %s" % args["after"] if args.get("after") else "")
    if args.get("within_s") is not None:
        name += " within %s s" % args["within_s"]
    expect = "%s such events" % _bounds_text(lo, hi)
    events = [e for e in vr.get("events") or [] if e.get("kind") == kind]
    try:
        start = _marker(vr, args["after"])["t"] if args.get("after") else None
    except _NoData as e:
        return _no_data(name, expect, str(e))
    if start is not None:
        events = [e for e in events if isinstance(e.get("t"), (int, float)) and e["t"] >= start]
    if args.get("within_s") is not None:
        if start is None:
            times = [e["t"] for e in vr.get("events") or [] if isinstance(e.get("t"), (int, float))]
            if not times:
                return _no_data(name, expect, "no timed events were recorded")
            start = min(times)
        events = [e for e in events if isinstance(e.get("t"), (int, float)) and e["t"] <= start + args["within_s"]]
    hits = [e for e in events
            if all(k in (e.get("data") or {}) and matches(e["data"][k], v) for k, v in match.items())]
    evidence = ["%d such event%s" % (len(hits), "" if len(hits) == 1 else "s")]
    evidence += ["t=%s %s %s" % (e.get("t"), e.get("kind"), e.get("data") or {}) for e in hits[:EVIDENCE_MAX]]
    return Row(name, "PASS" if _count_ok(len(hits), lo, hi) else "FAIL", expect, evidence,
               {"count": len(hits), "short": lo is not None and len(hits) < lo})


# ---- series ----------------------------------------------------------------------------------------------

def _points(vr, target, fld):
    """{member: [(t, value)] by time} for target.field, joined over every sample step."""
    members = {}
    for sample in vr.get("samples") or []:
        series = ((sample.get("result") or {}).get("series") or {}).get(target)
        if not isinstance(series, dict):
            continue
        for member, fields in series.items():
            pts = members.setdefault(member, [])
            for p in (fields or {}).get(fld) or []:
                if isinstance(p, list) and len(p) == 2 and all(isinstance(x, (int, float)) for x in p):
                    pts.append((p[0], p[1]))
    return {m: sorted(pts) for m, pts in members.items()}


def _series(args, vr):
    of, want = str(args.get("of")), args.get("expect")
    target, _, fld = of.partition(".")
    name = "series: %s %s%s" % (of, want, " after %s" % args["after"] if args.get("after") else "")
    expect = {"never": "0 in every sample of every member", "absent": "0 in every sample of every member",
              "present_on_all": "above 0 at least once on every member", "present": "above 0 at least once",
              "dropped_on_all": "every member falls at least 1% below its baseline",
              "unchanged": "no member falls more than 1% below its baseline",
              "decreasing": "every member ends below its baseline",
              "increasing": "every member ends above its baseline",
              "constant": "every member stays within 1% of its baseline"}.get(want, "a known expectation")
    if want not in SERIES_EXPECT:
        return Row(name, "FAIL", expect, ["unknown expect %r; it is one of %s" % (want, ", ".join(SERIES_EXPECT))])
    try:
        start = _marker(vr, args["after"])["t"] if args.get("after") else None
    except _NoData as e:
        return _no_data(name, expect, str(e))
    members = _points(vr, target, fld)
    if start is not None:
        members = {m: [p for p in pts if p[0] >= start] for m, pts in members.items()}
    if args.get("for_s") is not None:
        for m, pts in members.items():
            t0 = start if start is not None else (pts[0][0] if pts else 0)
            members[m] = [p for p in pts if p[0] <= t0 + args["for_s"]]
    if not members:
        return _no_data(name, expect, "no samples of %s" % of)
    empty = sorted(m for m, pts in members.items() if not pts)
    if empty:
        return _no_data(name, expect, "no samples of %s for %s in that window" % (of, ", ".join(empty)))

    bad, summary = [], {}
    for m, pts in sorted(members.items()):
        values = [v for _, v in pts]
        base, low, high, last = values[0], min(values), max(values), values[-1]
        summary[m] = {"baseline": base, "min": low, "max": high, "last": last, "samples": len(values)}
        ok = {"never": high <= 0, "absent": high <= 0, "present_on_all": high > 0, "present": high > 0,
              "dropped_on_all": low <= base * DROP, "unchanged": low >= base * DROP,
              "decreasing": last < base, "increasing": last > base,
              "constant": low >= base * DROP and high <= base * (2 - DROP)}[want]
        if not ok:
            bad.append(m)
    if want == "present":
        bad = [] if len(bad) < len(members) else bad           # one member is enough
    shown = bad if bad else sorted(members)
    evidence = ["%s: baseline %s, min %s, max %s, last %s over %d samples"
                % (m, summary[m]["baseline"], summary[m]["min"], summary[m]["max"], summary[m]["last"],
                   summary[m]["samples"]) for m in shown[:EVIDENCE_MAX]]
    if len(shown) > EVIDENCE_MAX:
        evidence.append("and %d more" % (len(shown) - EVIDENCE_MAX))
    return Row(name, "FAIL" if bad else "PASS", expect, evidence,
               {"members": summary, "failed": bad, "short": bool(bad) and want in HAPPENS})


# ---- state and screen ------------------------------------------------------------------------------------

def _state(args, vr):
    path, op, value = str(args.get("path")), args.get("op"), args.get("value")
    name = "state: %s %s %r" % (path, op, value)
    expect = "%s %s %r" % (path, op, value)
    if op not in OPS:
        return Row(name, "FAIL", expect, ["unknown op %r; it is one of %s" % (op, ", ".join(OPS))])
    at = {k: vr.get(k) for k in ("manifest", "hello", "exit", "phases", "results")}
    for part in path.split("."):
        if isinstance(at, dict) and part in at:
            at = at[part]
        elif isinstance(at, list) and part.isdigit() and int(part) < len(at):
            at = at[int(part)]
        else:
            return _no_data(name, expect, "nothing at %s" % path)
    try:
        ok = bool(OPS[op](at, value))
    except TypeError:
        return Row(name, "FAIL", expect, ["can't compare %r with %r" % (at, value)])
    return Row(name, "PASS" if ok else "FAIL", expect, ["%s is %r" % (path, at)], {"value": at})


def _screen(args, vr):
    want = args.get("frame")
    name = "screen: %s" % want
    for frame in vr.get("frames") or []:
        if frame.get("name") == want:
            evidence = ["frame %s" % frame.get("path")]
            if frame.get("gameTime") is not None:
                evidence.append("game time %s" % frame["gameTime"])
            return Row(name, "LOOK", "a reviewer looks at the frame", evidence,
                       {"frame": frame.get("path"), "gameTime": frame.get("gameTime")})
    return _no_data(name, "a reviewer looks at the frame", "no captured frame named %s" % want)


# ---- built-ins -------------------------------------------------------------------------------------------

def _saves_unchanged(args, vr):
    name, expect = "saves unchanged", "no save, registry or Steam cloud change, and no bad profile file"
    blocked = [dict(e.get("data") or {}) for e in vr.get("events") or [] if e.get("kind") == "harness.guard_blocked"]
    data = {"blocked": blocked}
    stop = vr.get("stop")
    diff = stop.get("diff") if isinstance(stop, dict) else None
    if isinstance(stop, dict) and stop.get("closing"):
        return Row(name, "FAIL", expect, ["not known yet: the game's process was still closing"], data)
    if not isinstance(diff, dict):
        return Row(name, "FAIL", expect, ["no data: the run has no save check"], data)
    if "error" in diff:
        return Row(name, "FAIL", expect, ["the save check failed: %s" % diff["error"]], data)
    evidence = []
    for key, label in (("changed", "changed"), ("added", "added"), ("removed", "removed"),
                       ("steam", "Steam cloud"), ("guard", "guard")):
        if diff.get(key):
            evidence.append("%s: %s" % (label, ", ".join(map(str, diff[key][:EVIDENCE_MAX]))))
    reg = diff.get("registry")
    if not isinstance(reg, dict):
        evidence.append("no data: the run has no registry check")
    elif "error" in reg:
        evidence.append("the registry check failed: %s" % reg["error"])
    else:
        for key in ("changed", "added", "removed"):
            if reg.get(key):
                evidence.append("registry %s: %s" % (key, ", ".join(map(str, reg[key][:EVIDENCE_MAX]))))
        if reg.get("deviceId") != "unchanged":
            evidence.append("registry: the device id changed")
        if reg.get("unityKeyAppeared"):
            evidence.append("registry: a Unity key appeared")
    if not launcher.unchanged(diff) and not evidence:
        evidence.append("the save check found a change it couldn't name")
    bad = [b for b in blocked if b.get("what") == BLOCKING_GUARD]
    for b in bad:
        evidence.append("the game found bad profile files in the lab: %s" % ", ".join(map(str, b.get("files") or [])))
    if evidence:
        return Row(name, "FAIL", expect, evidence, data)
    return Row(name, "PASS", expect, ["the save, registry and Steam cloud checks found no change"]
               + (["%d blocked call%s (nothing was written)" % (len(blocked), "" if len(blocked) == 1 else "s")]
                  if blocked else []), data)


def _single_player(args, vr):
    name, expect = "single player", "a single-player run that didn't end over a lobby"
    manifest, ended = vr.get("manifest"), vr.get("exit")
    reason = ended.get("reason") if isinstance(ended, dict) else ended
    if not isinstance(manifest, dict):
        return _no_data(name, expect, "the run has no manifest")
    if reason is None:
        return _no_data(name, expect, "the run has no exit reason")
    if reason == "lobby":
        return Row(name, "FAIL", expect, ["the game ended itself because a lobby appeared"])
    return Row(name, "PASS", expect, ["run.start made a single-player run; the game ended: %s" % reason])


def _at(rec):
    """When a record happened, as evidence reads it: a wall time in 12-hour form, or the game time as t=."""
    from . import report
    if rec.get("wall") is not None:
        return report.clock(rec["wall"]) or "an unknown time"
    return "t=%s" % rec.get("t")


def _pc_untouched(args, vr):
    name, expect = "didn't take your PC", "no stolen focus and no clipped cursor"
    stop = vr.get("stop")
    if not isinstance(stop, dict):
        return _no_data(name, expect, "the run has no watcher record")
    seen = [e for e in vr.get("events") or [] if e.get("kind") in PC_KINDS]
    seen += [f for f in stop.get("focus") or [] if isinstance(f, dict) and f.get("kind") in PC_KINDS]
    if seen:
        return Row(name, "FAIL", expect, ["%s at %s" % (e.get("kind"), _at(e)) for e in seen[:EVIDENCE_MAX]],
                   {"count": len(seen)})
    logs = stop.get("logs")
    if not (isinstance(logs, dict) and logs.get("watch") is True):      # nothing seen, but was anything watching?
        return _no_data(name, expect, "the watcher left no record of watching the game")
    return Row(name, "PASS", expect, ["the watcher saw no stolen focus and no clipped cursor"])


def _no_new_errors(args, vr):
    skip = args.get("except") or []
    name, expect = "no new errors", "no error or fatal line during the run"
    if not vr.get("logs"):                      # an empty capture proves nothing about the run
        return _no_data(name, expect, "no live log records were read")
    hits = [r for r in vr.get("logs") or []
            if str(r.get("level")).casefold() in ERROR_LEVELS and not any(s in _entry(r) for s in skip)]
    if hits:
        return Row(name, "FAIL", expect, [_log_line(r) for r in hits[:EVIDENCE_MAX]],
                   {"count": sum(r.get("repeat") or 1 for r in hits)})
    return Row(name, "PASS", expect, ["no error or fatal line in %d live records" % len(vr.get("logs") or [])])


def _plugin_loaded(args, vr):
    guid, version = str(args.get("guid")), args.get("version")
    name = "plugin loaded: %s%s" % (guid, " " + str(version) if version else "")
    expect = "the plugin is in the run's plugin list"
    manifest = vr.get("manifest")
    if not isinstance(manifest, dict) or not isinstance(manifest.get("plugins"), list):
        return _no_data(name, expect, "the run has no manifest")
    for entry in manifest["plugins"]:
        g, _, v = str(entry).partition("@")
        if g.casefold() == guid.casefold():
            if version is None or v == str(version):
                return Row(name, "PASS", expect, [str(entry)])
            return Row(name, "FAIL", expect, ["found %s, not version %s" % (entry, version)])
    return Row(name, "FAIL", expect, ["not among the run's %d plugins" % len(manifest["plugins"])])


# ---- how the game started ---------------------------------------------------------------------------------

def boot_logs(vr):
    """The live records from before the game's first run began. A later run in the same game holds a copy of them."""
    if vr.get("boot_logs") is not None:
        return vr["boot_logs"]
    began = min((e["t"] for e in vr.get("events") or [] if e.get("kind") == "run.start"
                 and isinstance(e.get("t"), (int, float))), default=math.inf)
    return [r for r in vr.get("logs") or [] if not isinstance(r.get("t"), (int, float)) or r["t"] < began]


def _plugins(vr):
    """The game's own list of the plugins it loaded: {guid, name, version, file} each."""
    hello = vr.get("hello")
    return [p for p in (hello.get("plugins") or [] if isinstance(hello, dict) else []) if isinstance(p, dict)]


def _first(lines):
    return lines[:EVIDENCE_MAX] + (["and %d more" % (len(lines) - EVIDENCE_MAX)] if len(lines) > EVIDENCE_MAX else [])


def _own_start(stack):
    """The first frame that is a mod's own Awake, Start or OnEnable, as Type.Method, or None."""
    for line in str(stack or "").splitlines():
        found = START_FRAME.match(line)
        if found:
            owner, method = (g for g in found.groups() if g)
            if owner.split(".")[0] not in NOT_A_MODS:
                return "%s.%s" % (owner, method)
    return None


def _broken_starts(pool):
    """(record, mod, what it did) for every error that broke a mod's start. mod is its GUID, or the name and version the
    loader writes: when a type that a plugin needs is gone, its Awake never runs, and no frame and no owner is its own.
    The loader is in that stack, and its line before the error says which plugin it was starting."""
    loading = None
    for rec in pool:
        text, stack = str(rec.get("text") or ""), str(rec.get("stack") or "")
        loader = _same(rec.get("source"), "BepInEx")
        begins = LOADING.match(text) if loader else None
        loading = begins.group(1) if begins else loading
        if str(rec.get("level")).casefold() not in ERROR_LEVELS:
            continue
        mod, where = rec.get("plugin"), _own_start(stack)
        if loader:                                  # its own errors are about what it couldn't load or run
            named = re.search(r"\[(.+?)\]", text)
            yield rec, named.group(1) if named else "a mod", "couldn't start"
        elif mod and where:
            yield rec, mod, "%s in %s" % ("threw" if rec.get("exception") else "had an error", where)
        elif BY_LOADER.search(stack):
            yield rec, loading or mod or "a mod", "couldn't start"      # the owner may be a library that the mod called


def _startup_threw(args, vr):
    """args: expected, the plugins (GUID or name) whose error the scenario counts on."""
    name = "the mods started without errors"
    expect = "every mod loads, and none has an error in its own Awake, Start or OnEnable before the first run"
    known = {str(key).casefold(): p for p in _plugins(vr)
             for key in (p.get("guid"), "%s %s" % (p.get("name"), p.get("version")))}
    expected = {str(x).casefold(): x for x in args.get("expected") or []}
    pool, found = list(vr.get("startup_logs") or []) + list(boot_logs(vr)), {}
    for rec, mod, did in _broken_starts(pool):
        same = found.setdefault((mod, rec.get("sig") or rec.get("text")), {"rec": rec, "did": did, "count": 0})
        same["count"] += rec.get("repeat") or 1
    bad, good, came, count = [], [], set(), 0
    for (mod, _), hit in found.items():
        p = known.get(mod.casefold()) or {}
        line = "%s %s: %s" % ("%s %s" % (p["name"], p.get("version")) if p.get("name") else mod, hit["did"],
                              _log_line(dict(hit["rec"], repeat=hit["count"])))
        names = {str(x).casefold() for x in (mod, mod.rpartition(" ")[0], p.get("guid"), p.get("name")) if x}
        if names & set(expected):
            good.append("expected: %s" % line)
            came |= names
        else:
            bad.append(line)
            count += hit["count"]
    if bad:
        return Row(name, "FAIL", expect, _first(bad), {"count": count})
    if not vr.get("startup_logs"):
        return _no_data(name, expect, "no startup log records were read")
    missing = [x for key, x in expected.items() if key not in came]
    if missing:                                 # nothing was broken, so a patch that stops the error shows nothing
        return Row(name, "INCONCLUSIVE", expect,
                   _first(["the scenario expects an error from %s, and none came" % ", ".join(missing)] + good))
    if good:
        return Row(name, "PASS", expect, _first(good), {"expected": len(good)})
    return Row(name, "PASS", expect, ["no such error in the %d records of the start" % len(pool)])


def _letters(text):
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def _side_loaded(loads, vr):
    """The side-loaded DLLs by the folder they go to, each as {dlls, guids, names}. A plugin is known by its file: the
    game's list has its GUID and its log's name. A patcher isn't in that list, so its log's name is compared with its
    file's, its package's and the one the scenario gives."""
    loaded, packages = {str(p.get("file")).replace("\\", "/").casefold(): p for p in _plugins(vr)}, {}
    for load in loads:
        dll, to = Path(load["from"]), load["to"].replace("\\", "/").strip("/")
        package, p = to.rsplit("/", 1)[-1], loaded.get(("%s/%s" % (to, dll.name)).casefold()) or {}
        its = packages.setdefault(to.casefold(), {"dlls": [], "guids": set(), "names": set()})
        its["dlls"].append(dll.name)
        its["guids"] |= {str(p.get("guid") or "").casefold()} - {""}
        its["names"] |= {_letters(n) for n in (dll.stem, package.partition("-")[2] or package, p.get("name"),
                                               load.get("log"))} - {""}
    return list(packages.values())


def _theirs(package, rec):
    return str(rec.get("plugin") or "").casefold() in package["guids"] or _letters(rec.get("source")) in package["names"]


def _mod_applied(args, vr):
    """args: sideload, the DLLs to listen to, and except, texts of lines that say so and are fine. A mod that wrote no
    line counts only when the game's list has it: then its log's name is known, and it would have been heard."""
    name, expect = "the side-loaded mods applied", "no line of theirs says %s" % " or ".join(map(repr, NOT_APPLIED))
    packages, skip = _side_loaded(args.get("sideload") or [], vr), args.get("except") or []
    if not packages:
        return _no_data(name, expect, "the scenario side-loads no mod that writes a log")
    pool = list(vr.get("startup_logs") or []) + list(vr.get("boot_logs") or []) + list(vr.get("logs") or [])
    hits, lines = [], [rec for rec in pool if any(_theirs(p, rec) for p in packages)]
    for rec in lines:
        said = next((line for line in _entry(rec).splitlines() if any(w in line.casefold() for w in NOT_APPLIED)), None)
        if said is not None and not any(s in _entry(rec) for s in skip):
            hits.append(dict(rec, text=said.strip()))
    if hits:
        return Row(name, "FAIL", expect, _first([_log_line(r) for r in hits]),
                   {"count": sum(r.get("repeat") or 1 for r in hits)})
    if not vr.get("startup_logs"):
        return _no_data(name, expect, "no startup log records were read")
    unheard = [", ".join(p["dlls"]) for p in packages if not p["guids"] and not any(_theirs(p, rec) for rec in lines)]
    if unheard:
        return _no_data(name, expect, "no line in the log is from %s, and the game's plugin list doesn't have it. If it "
                        "logs under another name, its sideload says so: log: <name>" % ", ".join(unheard))
    return Row(name, "PASS", expect, ["no such line among their %d" % len(lines) if lines else
                                      "the game's plugin list has them, and they wrote no line"])


EVALUATORS = {"log": _log, "event": _event, "series": _series, "state": _state, "screen": _screen,
              "saves_unchanged": _saves_unchanged, "single_player": _single_player, "pc_untouched": _pc_untouched,
              "no_new_errors": _no_new_errors, "plugin_loaded": _plugin_loaded, "startup_threw": _startup_threw,
              "mod_applied": _mod_applied}


def evaluate(check, vr):
    """The Row for one check ({kind, args}) against one variant's result."""
    kind = check.get("kind")
    if kind not in EVALUATORS:
        raise ValueError("unknown check %r" % kind)
    try:
        return EVALUATORS[kind](check.get("args") or {}, vr)
    except _NoData as e:
        return _no_data("%s: %s" % (kind, check.get("args") or {}), "", str(e))


# ---- comparing and grading -------------------------------------------------------------------------------

def compare(a, b, toggled):
    """(comparable, diffs) for two manifests. They must match except for runId and for the plugins named in
    toggled (GUIDs of the files the variants turn on or off)."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False, ["a variant has no manifest"]
    off = {g.casefold() for g in toggled}
    diffs = []
    for key in sorted(set(a) | set(b)):
        if key in IGNORED_MANIFEST_KEYS:
            continue
        if a.get(key) != b.get(key):
            diffs.append("%s: %s vs %s" % (key, a.get(key), b.get(key)))
    pa = {p for p in a.get("plugins") or [] if str(p).partition("@")[0].casefold() not in off}
    pb = {p for p in b.get("plugins") or [] if str(p).partition("@")[0].casefold() not in off}
    if pa != pb:
        only = ["%s only in the first" % p for p in sorted(pa - pb)] + ["%s only in the second" % p for p in sorted(pb - pa)]
        diffs.append("plugins: " + ", ".join(only))
    if (a.get("profile") or {}).get("name") != (b.get("profile") or {}).get("name"):
        diffs.append("profile: %s vs %s" % ((a.get("profile") or {}).get("name"), (b.get("profile") or {}).get("name")))
    return not diffs, diffs


SAVES_CHECK = {"kind": "saves_unchanged", "args": {}}
AT_STOP = ("saves_unchanged", "single_player", "pc_untouched")       # only the game's stop can answer these
PARTIAL = "every phase was played"                                   # the row of a run that played only some


def _nothing_read(row):
    return str((row.get("evidence") or [""])[0]).startswith("no data")


def is_cause(row):
    """Whether a row says what broke before anything the run tests. It leads every report."""
    return row.get("kind") in CAUSES and row.get("status") == "FAIL" and not _nothing_read(row)


def causes(rs):
    """[(variant, row)] for every such row of a set."""
    return [(name, row) for name, rows in (rs.get("rows") or {}).items() for row in rows if is_cause(row)]


def stands_out(row):
    """Whether a listing of what went wrong names this row: anything but a pass, or what was left out on purpose."""
    return row.get("status") not in FINE + ("SKIP",)


def no_behaviour(rs):
    """Whether none of the checks that ran looked at what the mod does."""
    kinds = [row.get("kind") for rows in (rs.get("rows") or {}).values() for row in rows if row.get("status") != "SKIP"]
    return bool(kinds) and all(kind in AROUND for kind in kinds)


def _graded(check, vr, cut=None):
    """The check's row, as a set holds it. While the game still runs (pending), what its stop answers is INCONCLUSIVE.
    cut says why part of the run wasn't played. What a check misses may lie in that part then, so no data is SKIP and
    too little of something is INCONCLUSIVE; one that found something wrong still fails."""
    row = evaluate(check, vr)
    if check["kind"] in AT_STOP:
        if vr.get("pending"):
            row.status, row.evidence = "INCONCLUSIVE", ["the game is still running; its stop answers this"]
    elif cut and row.status == "FAIL" and check["kind"] not in CAUSES:       # the start was over before that part
        none = _nothing_read(asdict(row))
        if none or row.data.get("short"):
            row.status, row.evidence = "SKIP" if none else "INCONCLUSIVE", [cut] + row.evidence
    return dict(asdict(row), kind=check["kind"])


def _told(sc, check, variant):
    """The check with what it has to know about the scenario. What the check says itself counts instead."""
    broken = sc.expect_startup_errors
    more = {"startup_threw": {"expected": broken.get("all", []) + broken.get(variant, [])},
            "mod_applied": {"sideload": sc.mods(variant)}}.get(check["kind"], {})
    return dict(check, args=dict(more, **check["args"]))


def _start_row(sc, kind, vr):
    """One of CAUSES for a variant, whether or not the scenario asks for it. None when it can't apply: the variant has no
    side-loaded mod on, or its launch failed, so that no start is there to read."""
    if vr.get("run_id") is None or (kind == "mod_applied" and not sc.mods(vr["variant"])):
        return None
    return _graded(_told(sc, {"kind": kind, "args": {}}, vr["variant"]), vr)


def _rows(sc, vr, partial):
    """Every row of a variant that was launched or should have been. One that says what broke at the start is first."""
    out, cut = [], None
    if vr.get("error"):
        out.append(Row("the variant ran", "FAIL", "the run plays every phase", [str(vr["error"])]))
        cut = "the run broke off first"
    if partial:
        out.append(Row(PARTIAL, "INCONCLUSIVE", "a whole run of the scenario", ["played %s; left out %s" % (
            ", ".join(partial), ", ".join(p for p in sc.phases if p not in partial))]))
        cut = cut or "some phases were left out"
    out += [Row("INCONCLUSIVE %s: %s" % (pname, p.get("why")), "INCONCLUSIVE",
                "the setup reaches the condition under test",
                ["attempt %s" % vr.get("attempt")], {"evidence": p.get("evidence")})
            for pname, p in (vr.get("phases") or {}).items() if p.get("status") == "inconclusive"]
    began = not vr.get("error") or isinstance(vr.get("manifest"), dict)
    own = list(sc.checks.get("all", [])) + list(sc.checks.get(vr["variant"], []))
    if sc.mods() and not sc.mods(vr["variant"]):           # its side-loaded mods are all off, so none could apply
        own = [c for c in own if c["kind"] != "mod_applied"]
    if not began:                                # no run began, so there is nothing to check but the start, if there was one
        own = [c for c in own if c["kind"] in CAUSES and vr.get("run_id") is not None]
    wanted = [_told(sc, c, vr["variant"]) for c in own]
    asked = {c["kind"] for c in wanted}
    rows = [asdict(r) for r in out] + [_graded(c, vr, cut) for c in wanted]
    for row in (_start_row(sc, kind, vr) for kind in CAUSES if kind not in asked):
        if row and (row["status"] != "PASS" or row["data"].get("expected")):      # a clean one is no news
            rows.append(row)
    if began and "saves_unchanged" not in asked:
        row = _graded(SAVES_CHECK, vr)           # a dirty save check fails the variant whatever the scenario asks
        if row["status"] != "PASS":
            rows.append(row)
    return sorted(rows, key=lambda r: not is_cause(r))


def _verdict(rows):
    statuses = [r["status"] for r in rows]
    if "FAIL" in statuses:
        return "FAIL"
    if all(s == "SKIP" for s in statuses):       # no rows at all: nothing was checked
        return "SKIP"
    return "PASS" if all(s in FINE for s in statuses) else "INCONCLUSIVE"


def grade(sc, rs):
    """Fills rs.rows, rs.verdicts, rs.comparable and rs.diffs from the scenario's checks. Returns rs."""
    ran = {v["variant"]: v for v in rs.get("variants") or []}
    partial, rows = rs.get("phases"), {}
    why = ": %s" % rs["ended_early"] if rs.get("ended_early") else ""
    for name in sc.variant_names:
        vr = ran.get(name)
        if vr is None:
            wanted = list(sc.checks.get("all", [])) + list(sc.checks.get(name, []))
            rows[name] = [asdict(Row("%s: %s" % (c["kind"], c["args"]) if c["args"] else c["kind"], "SKIP",
                                     "", ["variant %s didn't run%s" % (name, why)])) for c in wanted]
        else:
            rows[name] = _rows(sc, vr, partial)
    for kind in CAUSES:                          # next to a variant that started badly, the others say that they didn't
        if any(r.get("kind") == kind for mine in rows.values() for r in mine):
            for name in set(rows) & set(ran):
                if not any(r.get("kind") == kind for r in rows[name]):
                    rows[name] += [r for r in [_start_row(sc, kind, ran[name])] if r]
    rs["rows"] = rows
    rs["verdicts"] = {name: _verdict(r) for name, r in rows.items()}

    usable = [v for v in rs.get("variants") or [] if not v.get("error")]
    rs["comparable"], rs["diffs"] = None, []
    if len(usable) >= 2:
        toggled = set()
        for v in usable:
            toggled |= set(v.get("toggled_plugins") or [])
        first, diffs = usable[0], []
        for other in usable[1:]:
            _, d = compare(first.get("manifest"), other.get("manifest"), toggled)
            diffs += ["%s vs %s: %s" % (first["variant"], other["variant"], line) for line in d] \
                if len(usable) > 2 else d
        rs["comparable"], rs["diffs"] = not diffs, diffs
    return rs
