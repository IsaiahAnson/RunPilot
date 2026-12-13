"""Checks: grading what a variant recorded into rows that carry their evidence.

A row is PASS, FAIL, SKIP, LOOK or INCONCLUSIVE. Missing data is FAIL with `no data: <what>`, never a silent
pass. evaluate() grades one check against one variant; compare() says whether two variants' manifests differ
only by the toggle; grade() fills a result set's rows, verdicts, comparable and diffs."""

import re
from dataclasses import asdict, dataclass, field

from . import launcher, picture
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
    name, expect = picture.title(args)
    try:
        status, evidence, data = picture.judge(args, vr.get("frames") or [])
    except picture.NoPicture as e:
        row = _no_data(name, expect, str(e))
        if e.path is not None:
            row.evidence.append("frame %s" % e.path)
        return row
    return Row(name, status, expect, evidence, data)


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


EVALUATORS = {"log": _log, "event": _event, "series": _series, "state": _state, "screen": _screen,
              "saves_unchanged": _saves_unchanged, "single_player": _single_player, "pc_untouched": _pc_untouched,
              "no_new_errors": _no_new_errors, "plugin_loaded": _plugin_loaded}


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


def looks(rows):
    """One line naming the rows that only a person can judge, each with its file, or None without any. They don't
    stop a PASS, so whoever reads the verdict has to be told."""
    found = ["%s: %s" % (r["name"], (r.get("evidence") or ["no file"])[0]) for r in rows if r["status"] == "LOOK"]
    return "LOOK, a person has to judge: %s" % "; ".join(found) if found else None


def _build_diffs(a, b):
    """The same for what two variants' profiles held: RunPilot's own files and the sideloads, by sha256. Sets from
    before that was on record have nothing to compare."""
    if "build" not in a and "build" not in b:
        return []
    unknown = [v["variant"] for v in (a, b) if not v.get("build")]
    if unknown:
        return ["build: not on record for %s" % " and ".join(unknown)]
    one, two = (dict(v["build"]["runpilot"], **{s["to"]: s["sha256"] for s in v["build"]["sideloads"]}) for v in (a, b))
    return ["build: %s %s vs %s" % (name, one.get(name, "none")[:8], two.get(name, "none")[:8])
            for name in sorted(set(one) | set(two)) if one.get(name) != two.get(name)]


SAVES_CHECK = {"kind": "saves_unchanged", "args": {}}
AT_STOP = ("saves_unchanged", "single_player", "pc_untouched")       # only the game's stop can answer these
PARTIAL = "every phase was played"                                   # the row of a run that played only some


def _graded(check, vr, cut=None):
    """The check's row, as a set holds it. While the game still runs (pending), what its stop answers is INCONCLUSIVE.
    cut says why part of the run wasn't played. What a check misses may lie in that part then, so no data is SKIP and
    too little of something is INCONCLUSIVE; one that found something wrong still fails."""
    row = evaluate(check, vr)
    if check["kind"] in AT_STOP:
        if vr.get("pending"):
            row.status, row.evidence = "INCONCLUSIVE", ["the game is still running; its stop answers this"]
    elif cut and row.status == "FAIL":
        none = bool(row.evidence) and str(row.evidence[0]).startswith("no data")
        if none or row.data.get("short"):
            row.status, row.evidence = "SKIP" if none else "INCONCLUSIVE", [cut] + row.evidence
    return dict(asdict(row), kind=check["kind"])


def _rows(sc, vr, partial):
    """Every row of a variant that was launched or should have been."""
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
    if vr.get("error") and not isinstance(vr.get("manifest"), dict):
        return [asdict(r) for r in out]          # no run began, so there is nothing to check
    wanted = list(sc.checks.get("all", [])) + list(sc.checks.get(vr["variant"], []))
    rows = [asdict(r) for r in out] + [_graded(c, vr, cut) for c in wanted]
    if not any(c["kind"] == "saves_unchanged" for c in wanted):
        row = _graded(SAVES_CHECK, vr)           # a dirty save check fails the variant whatever the scenario asks
        if row["status"] != "PASS":
            rows.append(row)
    return rows


def _verdict(rows):
    statuses = [r["status"] for r in rows]
    if "FAIL" in statuses:
        return "FAIL"
    if "INCONCLUSIVE" in statuses:
        return "INCONCLUSIVE"
    return "SKIP" if all(s == "SKIP" for s in statuses) else "PASS"     # no rows at all: nothing was checked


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
            d += _build_diffs(first, other)
            diffs += ["%s vs %s: %s" % (first["variant"], other["variant"], line) for line in d] \
                if len(usable) > 2 else d
        rs["comparable"], rs["diffs"] = not diffs, diffs
    return rs
