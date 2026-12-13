"""Checks: grading what a variant recorded into rows that carry their evidence.

A row is PASS, FAIL, SKIP, LOOK or INCONCLUSIVE. Missing data is FAIL with `no data: <what>`, never a silent
pass. evaluate() grades one check against one variant; compare() says whether two variants' manifests differ
only by the toggle; grade() fills a result set's rows, verdicts, comparable and diffs."""

import re
from dataclasses import asdict, dataclass, field

from . import launcher
from .sight import DAMAGE_RANGES, END_MARK, SERIES_EXPECT, SERIES_RANGES, SOUNDS
from .steps import _num, matches

BLOCKING_GUARD = "OutputBadFileResults"       # the lab's own profile files were bad
PC_KINDS = ("harness.focus_stolen", "harness.cursor_clipped")
ERROR_LEVELS = ("error", "fatal")
DROP = 0.99                                   # "dropped" and "unchanged" turn on a 1% fall below the baseline
EVIDENCE_MAX = 6
SAME_S = 0.001                                # two times this close are the same edge
NEAR = 0.01                                   # the game rounds its sums to 0.001; a limit allows for that
IGNORED_MANIFEST_KEYS = ("runId", "plugins", "profile", "ready", "notReady")      # the last two are about timing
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
    return Row(name, "PASS" if _count_ok(count, lo, hi) else "FAIL", expect, evidence, {"count": count})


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
    return Row(name, "PASS" if _count_ok(len(hits), lo, hi) else "FAIL", expect, evidence, {"count": len(hits)})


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


def _sample_steps(vr, target):
    """Each sample step that read the target, in order: (when it began, when its last point was taken, {member: its
    fields}, whether the game cut it). One that found nobody has no times of its own. It began after the last event
    before it, and after the last point of the step before it."""
    steps, last = [], 0
    for sample in vr.get("samples") or []:
        result = sample.get("result") or {}
        series = result.get("series") or {}
        times = [p[0] for members in series.values() for fields in members.values() for pts in fields.values() for p in pts]
        began = min(times, default=max(last, sample.get("afterT") or 0))
        last = max(times, default=last)
        if target in series:
            steps.append((began, last, series[target], bool(result.get("truncated"))))
    return steps


def _ended(steps, ends):
    """{member: when} for the bodies that died or vanished before their own time in ends. The sampler's last point of such
    a body is alive false. One that was gone before the next step began is just not in that one: its time is None."""
    ended = {}
    for member, end in ends.items():
        read = [series.get(member) for began, _, series, _ in steps if began < end - SAME_S]
        found = [fields for fields in read if fields is not None]
        died = [t for t, alive in found[-1].get("alive") or [] if not alive and t <= end] if found else []
        if died or (found and read[-1] is None):
            ended[member] = died[0] if died else None
    return ended


def _end_text(t):
    return "was gone by the next sample" if t is None else "died or vanished at t=%s" % t


def _cut_text(steps, start, end):
    """Where a sample taken in that time stops short, as a list of one text, or of none."""
    return ["the game kept no samples after t=%s, because there were too many" % last
            for _, last, _, short in steps if short and start <= last <= end][:1]


def _series_ranges(args):
    """The numbers a series check gives, as ranges by what they hold for."""
    every = {k: args[k] for k in ("min", "max") if args.get(k) is not None}
    return dict({"every sample": every} if every else {}, **{k: args[k] for k in SERIES_RANGES if args.get(k)})


def _series_texts(args, ranges):
    """The row's name and its expectation: the word, then the numbers. A report shows one row per name, so the name has
    all that tells two checks apart. A word alone needs no more than itself."""
    want = args.get("expect")
    words = {"never": "0 in every sample of every member", "absent": "0 in every sample of every member",
             "present_on_all": "above 0 at least once on every member", "present": "above 0 at least once",
             "dropped_on_all": "every member falls at least 1% below its baseline",
             "unchanged": "no member falls more than 1% below its baseline",
             "decreasing": "every member ends below its baseline",
             "increasing": "every member ends above its baseline",
             "constant": "every member stays within 1% of its baseline"}
    asked, expect = ([], []) if want is None and ranges else ([str(want)], [words.get(want, "a known expectation")])
    asked += ["%s %s" % (k, args[k]) for k in ("after", "before") if args.get(k)]
    asked += ["for %s s" % args["for_s"]] if args.get("for_s") is not None else []
    numbers = ["%s %s" % (k, _range_text(r)) for k, r in ranges.items()]
    return ", ".join([" ".join(["series:", str(args.get("of"))] + asked)] + numbers), "; ".join(expect + numbers)


def _series_line(member, s, numbers, outside, ended):
    tail = "; " + ended if ended else ""
    if not numbers:
        return "%s: baseline %s, min %s, max %s, last %s over %d samples%s" % (
            member, s["baseline"], s["min"], s["max"], s["last"], s["samples"], tail)
    return "%s: first %s, last %s, change %s, lowest %s, highest %s over %d samples%s" % (
        member, s["baseline"], s["last"], s["change"], s["min"], s["max"], s["samples"],
        ("; outside: " + ", ".join(outside) if outside else "") + tail)


# What a check asks that a body's end can still break, that a sample the game left out can, and that takes two samples.
END_BREAKS = {"min", "last", "change", "unchanged", "constant", "increasing"}
GAP_BREAKS = END_BREAKS | {"max", "never", "absent", "decreasing"}
TAKES_TWO = {"change", "unchanged", "constant"}


def _unseen(args, members, ended, cut):
    """What a check asks that the samples can't show, though none of them speaks against it."""
    asked = {args.get("expect")} | {k for k in ("min", "max") + SERIES_RANGES if args.get(k) is not None}
    why = ["%s %s" % end for end in sorted(ended.items())] if asked & END_BREAKS else []
    why += cut if asked & GAP_BREAKS else []
    if asked & TAKES_TWO:
        why += ["%s has one sample, and a change takes two" % m for m, pts in sorted(members.items()) if len(pts) == 1]
    return why


def _series(args, vr):
    of, want, ranges = str(args.get("of")), args.get("expect"), _series_ranges(args)
    target, _, fld = of.partition(".")
    name, expect = _series_texts(args, ranges)
    if want not in SERIES_EXPECT and not (want is None and ranges):
        return Row(name, "FAIL", expect, ["unknown expect %r; it is one of %s" % (want, ", ".join(SERIES_EXPECT))])
    try:
        start = _marker(vr, args["after"])["t"] if args.get("after") else None
        end = _marker(vr, args["before"])["t"] if args.get("before") else None
    except _NoData as e:
        return _no_data(name, expect, str(e))
    members = _points(vr, target, fld)
    ends = dict.fromkeys(members, float("inf") if end is None else end)
    if start is not None:
        members = {m: [p for p in pts if p[0] >= start] for m, pts in members.items()}
    if end is not None:
        members = {m: [p for p in pts if p[0] <= end] for m, pts in members.items()}
    if args.get("for_s") is not None:
        for m, pts in members.items():
            t0 = start if start is not None else (pts[0][0] if pts else 0)
            ends[m] = min(ends[m], t0 + args["for_s"])
            members[m] = [p for p in pts if p[0] <= ends[m]]
    if not members:
        return _no_data(name, expect, "no samples of %s" % of)
    empty = sorted(m for m, pts in members.items() if not pts)
    if empty:
        return _no_data(name, expect, "no samples of %s for %s in that window" % (of, ", ".join(empty)))

    bad, summary, outside = [], {}, {}
    for m, pts in sorted(members.items()):
        values = [v for _, v in pts]
        base, low, high, last = values[0], min(values), max(values), values[-1]
        change = round(last - base, 6)                         # 380.2 - 480 is -99.80000000000001
        summary[m] = {"baseline": base, "min": low, "max": high, "last": last, "change": change, "samples": len(values)}
        found = {"every sample": (low, high), "first": (base, base), "last": (last, last), "change": (change, change)}
        outside[m] = [k for k, r in ranges.items() if found[k][0] < r.get("min", found[k][0])
                      or found[k][1] > r.get("max", found[k][1])]
        ok = {"never": high <= 0, "absent": high <= 0, "present_on_all": high > 0, "present": high > 0,
              "dropped_on_all": low <= base * DROP, "unchanged": low >= base * DROP,
              "decreasing": last < base, "increasing": last > base,
              "constant": low >= base * DROP and high <= base * (2 - DROP)}.get(want, True)
        if not ok:
            bad.append(m)
    if want == "present":
        bad = [] if len(bad) < len(members) else bad           # one member is enough
    bad = sorted(m for m in members if m in bad or outside[m])
    steps = _sample_steps(vr, target)
    ended = {m: _end_text(t) for m, t in _ended(steps, ends).items() if t is None or fld != "alive"}   # alive shows its own
    shown = bad if bad else sorted(members)
    evidence = [_series_line(m, summary[m], bool(ranges), outside[m], ended.get(m)) for m in shown[:EVIDENCE_MAX]]
    unseen = [] if bad else _unseen(args, members, ended, _cut_text(steps, start or 0, max(ends.values())))
    if unseen:
        row = _no_data(name, expect, "; ".join(unseen[:EVIDENCE_MAX]))
        row.evidence += evidence
        return row
    if len(shown) > EVIDENCE_MAX:
        evidence.append("and %d more" % (len(shown) - EVIDENCE_MAX))
    return Row(name, "FAIL" if bad else "PASS", expect, evidence, {"members": summary, "failed": bad})


# ---- what the game counted between two marks -------------------------------------------------------------

def _windows(vr, kind, args):
    """The data of every window of one kind between the check's two marks, in order. Without after they begin with the
    run, without before they go on to the end of the variant. A window that isn't on record is no data: nobody knows
    what happened in it."""
    what = kind.replace(".", " ")
    events = vr.get("events") or []
    found = sorted((e["data"] for e in events if e.get("kind") == kind and isinstance(e.get("data"), dict)
                    and _num(e["data"].get("fromT")) and _num(e["data"].get("toT"))), key=lambda w: w["fromT"])
    if args.get("after"):
        start = _marker(vr, args["after"])["t"]
    else:
        start = max((w["fromT"] for w in found if w.get("window") == "run.start"), default=None)
        if start is None:
            raise _NoData("no %s begins at the run's start" % what)
    if args.get("before"):
        end = _marker(vr, args["before"])["t"]
    else:
        end = max((e["t"] for e in events if e.get("kind") == "harness.mark" and _num(e.get("t"))
                   and (e.get("data") or {}).get("name") == END_MARK), default=None)
        if end is None:
            raise _NoData("the variant's last %s was never closed" % what)
    if end <= start:
        raise _NoData("%s isn't after %s" % (args.get("before") or "the end", args.get("after") or "the run's start"))
    picked, at = [], start
    for w in found:
        if start - SAME_S < w["fromT"] < end - SAME_S and abs(w["fromT"] - at) <= SAME_S:
            picked.append(w)
            at = w["toT"]
    if abs(at - end) > SAME_S:
        raise _NoData("the %s from t=%s on isn't on record" % (what, at))
    return picked


def _edges_text(args):
    edges = ["%s %s" % (k, args[k]) for k in ("after", "before") if args.get(k)]
    return ", ".join(edges) or "in the whole run"


def _text(number):
    return ("%.3f" % number).rstrip("0").rstrip(".")


def _range_text(r):
    lo, hi = r.get("min"), r.get("max")
    if lo is not None and hi is not None:
        return "exactly %s" % _text(lo) if lo == hi else "%s to %s" % (_text(lo), _text(hi))
    return "at least %s" % _text(lo) if lo is not None else "at most %s" % _text(hi)


def _plural(count, word):
    return "%d %s%s" % (count, word, "" if count == 1 else "s")


def _count_text(r, word):
    """`no hits`, `at least 1 hit`, `2 to 3 hits`."""
    return "no %ss" % word if r.get("max") == 0 else \
        "%s %s%s" % (_range_text(r), word, "" if r.get("max", r.get("min")) == 1 else "s")


def _like(name, want):
    """True when the name is the one written in want, where * stands for anything. Capitals don't count."""
    return re.fullmatch(".*".join(map(re.escape, want.split("*"))), name, re.IGNORECASE | re.DOTALL) is not None


# ---- damage ----------------------------------------------------------------------------------------------

WORDS = ("player", "any", "none")             # what can stand in a name's place


def _lowered(args):
    """The arguments with those words in lowercase. In a name capitals don't count, so they don't in a word for one."""
    return {k: v.casefold() if isinstance(v, str) and v.casefold() in WORDS else v for k, v in args.items()}


def _fits(name, want):
    """True when a name the game gave is the one the check asks for. `*` stands for anything, `none` for no name."""
    if want in (None, "any"):
        return True
    if name is None or want == "none":
        return name is None and want == "none"
    return _like(name, want)


def _skill_fits(tag, want):
    """The game's tag is one skill or several at once (`Primary, Special`; SkillMask is all four)."""
    tags = {t.strip().casefold() for t in str(tag).split(",")}
    if "skillmask" in tags:
        tags |= {"primary", "secondary", "utility", "special"}
    return want in (None, "any") or ("nonespecified" if want == "none" else want) in tags


def _hit_fits(row, args):
    for key, players in (("attacker", "byPlayer"), ("victim", "onPlayer")):
        if not (row.get(players) is True if args.get(key) == "player" else _fits(row.get(key), args.get(key))):
            return False
    return _fits(row.get("inflictor"), args.get("inflictor")) and _fits(row.get("dot"), args.get("dot")) \
        and _skill_fits(row.get("skill"), args.get("skill")) and args.get("crit") in (None, row.get("crit"))


def _hidden_hits(args, windows):
    """Why hits the check asks about may be missing from its windows."""
    victim = args.get("victim")
    gods = [g for w in windows for g in w["god"]
            if (g.get("player") if victim == "player" else _fits(g.get("body"), victim))]
    other = ", or name another victim" if victim in (None, "any") else ""          # the player can hit himself too
    why = ["god master hides hits; use god: buddha" + other] if any(g.get("player") for g in gods) else \
        ["%s was in god mode, and the game doesn't report hits on it" % b for b in sorted({str(g["body"]) for g in gods})]
    mixed = sum(r.get("hits") or 0 for w in windows for r in w["rows"] if r.get("other"))
    if mixed:
        why.append("a window had more than 500 rows, so %s can't be told apart; put the marks closer together"
                   % _plural(mixed, "hit"))
    lost = sum(w.get("lost") or 0 for w in windows)
    if lost:
        why.append("%s couldn't be read" % _plural(lost, "hit"))
    return why


def _sum(rows, key):
    if not all(_num(r.get(key)) for r in rows):
        raise _NoData("a hit of infinite damage spoiled the numbers")
    return round(sum(r[key] for r in rows), 3)


def _hits_text(rows):
    """`10 hits, 100 damage (9.5 to 12 each), 100 of health, proc 10`, with a ? for a number that was spoiled."""
    def over(key, fn):
        values = [r.get(key) for r in rows]
        return _text(fn(values)) if all(map(_num, values)) else "?"
    text = _plural(sum(r.get("hits") or 0 for r in rows), "hit")
    if not rows:
        return text
    each = " to ".join(dict.fromkeys((over("min", min), over("max", max))))          # once when they're the same
    text += ", %s damage (%s each), %s of health, proc %s" % (over("dealt", sum), each, over("toHealth", sum),
                                                             over("proc", sum))
    kills = sum(r.get("kills") or 0 for r in rows)
    return text + (", %s" % _plural(kills, "kill") if kills else "")


def _hit_line(row):
    how = [str(row.get("skill")), "inflictor %s" % (row.get("inflictor") or "none")]
    how += ["dot %s" % row["dot"]] if row.get("dot") else []
    how += ["crit"] if row.get("crit") else []
    return "%s on %s (%s): %s" % (row.get("attacker") or "no body", row.get("victim"), ", ".join(how), _hits_text([row]))


def _health_lost(vr, target, windows):
    """What the samples of a target lost in that time: each body's first health less its last. A body that died in it
    lost more than they show."""
    members, steps = _points(vr, target, "hp"), _sample_steps(vr, target)
    start, end = windows[0]["fromT"], windows[-1]["toT"]
    if not members:
        raise _NoData("no samples of %s.hp" % target)
    lost = 0
    for member, points in sorted(members.items()):
        inside = [v for t, v in points if start - SAME_S <= t <= end + SAME_S]
        if len(inside) < 2:
            raise _NoData("fewer than two samples of %s.hp for %s in that time" % (target, member))
        lost += inside[0] - inside[-1]
    unseen = ["%s %s" % (m, _end_text(t)) for m, t in sorted(_ended(steps, dict.fromkeys(members, end)).items())]
    killed = {r.get("victim") for w in windows for r in w["rows"] if r.get("kills")}
    unseen += ["a %s was killed, and the samples don't show what that took" % body
               for body in sorted(killed & {m.rpartition("#")[0] for m in members})]
    unseen += _cut_text(steps, start, end)
    if unseen:
        raise _NoData("; ".join(unseen[:EVIDENCE_MAX]))
    return round(lost, 3)


def _damage_texts(args, wants):
    """The row's name, which says whose hits, and its expectation, which says how many and how much. The name ends with
    the expectation too: a report shows one row per name, and the same hits may be asked for twice."""
    who = [{None: "anyone", "any": "anyone", "none": "no body"}.get(args.get(k), args.get(k)) for k in ("attacker", "victim")]
    parts = ["%s on %s" % tuple(who)]
    parts += ["%s %s" % (k, args[k]) for k in ("skill", "inflictor", "dot") if args.get(k) not in (None, "any")]
    if args.get("crit") is not None:
        parts.append("crits only" if args["crit"] else "no crits")
    expect = [_count_text(wants["hits"], "hit")]
    expect += ["%s %s" % (k, _range_text(r)) for k, r in wants.items() if k != "hits"]
    if args.get("health_lost_by"):
        expect.append("the health %s lost in the samples" % args["health_lost_by"])
    return "damage: %s" % ", ".join(parts + [_edges_text(args)] + expect), "; ".join(expect)


def _damage(args, vr):
    args = _lowered(args)
    wants = dict({"hits": {"min": 1}}, **{k: args[k] for k in DAMAGE_RANGES if args.get(k)})
    name, expect = _damage_texts(args, wants)
    target, evidence = args.get("health_lost_by"), []
    try:
        windows = _windows(vr, "damage.window", args)
        for w in windows:
            if not (isinstance(w.get("rows"), list) and isinstance(w.get("god"), list)):
                raise _NoData("the damage window %s can't be read" % w.get("window"))
        rows = [r for w in windows for r in w["rows"] if not r.get("other")]
        hits = [r for r in rows if _hit_fits(r, args)]
        shown = hits or rows                  # with no hit that fits, the others show a name written wrong
        evidence = [_hits_text(hits)] + [("" if hits else "not counted: ") + _hit_line(r) for r in shown[:EVIDENCE_MAX]]
        if len(shown) > EVIDENCE_MAX:
            evidence.append("and %s more" % _plural(len(shown) - EVIDENCE_MAX, "row"))

        # A hit the windows don't show can add to a sum and break a limit, but it can't take anything away.
        short = broken = limited = False
        for key, want in wants.items():
            if key == "each":
                low = min((_sum([r], "min") for r in hits), default=want.get("min", 0))
                high = max((_sum([r], "max") for r in hits), default=want.get("max", 0))
            else:
                low = high = _sum(hits, {"total": "dealt"}.get(key, key))
            under = low < want.get("min", low) - NEAR
            broken |= high > want.get("max", high) + NEAR or (under and key == "each")
            short |= under
            limited |= "max" in want or key == "each"
        if target:
            if any(r.get("kills") for r in hits):
                raise _NoData("a hit killed, and a kill counts more than the health that was left")
            lost, took = _health_lost(vr, target, windows), _sum(hits, "toHealth")
            evidence.insert(1, "%s lost %s in the samples, these hits took %s" % (target, _text(lost), _text(took)))
            near = max(1, abs(lost) / 100)
            short |= took < lost - near
            broken |= took > lost + near
            limited = True
        hidden = _hidden_hits(args, windows)
        if hidden and not broken and (short or limited):
            raise _NoData("; ".join(hidden))
    except _NoData as e:
        row = _no_data(name, expect, str(e))
        row.evidence += evidence
        return row
    data = {"hits": sum(r["hits"] for r in hits), "windows": [w.get("window") for w in windows]}
    return Row(name, "FAIL" if short or broken else "PASS", expect, evidence, data)


# ---- calls -----------------------------------------------------------------------------------------------

def _method_rows(of, windows):
    """(the method's row in each window, why calls may be missing from them)."""
    rows = []
    for w in windows:
        row = next((r for r in w["methods"] if r.get("as") == of), None)
        if row is None:
            raise _NoData("the watch didn't count %s in the window %s" % (of, w.get("window")))
        rows.append(row)
    copied = "%s is so short that the runtime may have copied it into a caller before the watch, and such a call isn't " \
             "counted" % of
    return rows, [copied] if any(r.get("short") for r in rows) else []


def _sound_id(name):
    """The sound engine's own number for a name: the 32-bit FNV-1 hash of its lowercase letters."""
    number = 2166136261
    for byte in name.lower().encode("ascii", "replace"):
        number = (number * 16777619 & 0xFFFFFFFF) ^ byte
    return number


def _sound_rows(want, windows):
    """(the rows of the sounds that fit, the other ones, why sounds may be missing from the first). The game asks for
    some sounds by number only: a whole name fits its number, a pattern can't be held against one."""
    hits, rest, unnamed, mixed = [], [], 0, 0
    for w in windows:
        if not isinstance(w.get("sounds"), list):
            raise _NoData("the watch didn't count %s in the window %s" % (SOUNDS, w.get("window")))
        for r in w["sounds"]:
            name, exact = r.get("name"), "*" not in want
            if want == "*" or (name and _like(name, want)) or (exact and r.get("id") == _sound_id(want)):
                hits.append(r)
                continue
            rest.append(r)
            if r.get("other"):
                mixed += r.get("count") or 0
            elif not name and not exact:
                unnamed += r.get("count") or 0
    why = ["%s came without a name, only a number" % _plural(unnamed, "sound")] if unnamed else []
    if mixed:
        why.append("more than 300 different sounds came in a window, so %s can't be told apart; put the marks closer "
                   "together" % _plural(mixed, "sound"))
    return hits, rest, why


def _sound_lines(rows):
    """`Play_shot: 3 calls` for each sound, added up over the windows."""
    counts = {}
    for r in rows:
        label = "all the rest" if r.get("other") else r.get("name") or "number %s" % r.get("id")
        counts[label] = counts.get(label, 0) + r["count"]
    lines = ["%s: %s" % (label, _plural(count, "call")) for label, count in counts.items()]
    return lines[:EVIDENCE_MAX] + (["and %s more" % _plural(len(lines) - EVIDENCE_MAX, "sound")]
                                   if len(lines) > EVIDENCE_MAX else [])


def _calls(args, vr):
    of = str(args.get("of"))
    wants = {k: args[k] for k in ("min", "max") if args.get(k) is not None} or {"min": 1}
    expect, evidence = _count_text(wants, "call"), []
    name = "calls: %s, %s, %s" % (of, _edges_text(args), expect)
    try:
        windows, sound = _windows(vr, "calls.window", args), of.startswith(SOUNDS + ".")
        for w in windows:
            failed = w.get("failed")
            rows = (w.get("methods") or []) + (w.get("sounds") or []) if isinstance(w.get("methods"), list) else None
            if rows is None or not isinstance(failed, list) or not all(_num(r.get("count")) for r in rows):
                raise _NoData("the calls window %s can't be read" % w.get("window"))
            for f in failed:
                if f.get("as") == (SOUNDS if sound else of):
                    raise _NoData("the watch couldn't count %s: %s" % (f["as"], f.get("why")))
        if sound:
            rows, rest, unseen = _sound_rows(of[len(SOUNDS) + 1:], windows)
        else:
            (rows, unseen), rest = _method_rows(of, windows), []
        count = sum(r["count"] for r in rows)
        times = [r[k] for r in rows for k in ("firstT", "lastT") if r["count"] and _num(r.get(k))]
        evidence = ["%s: %s%s" % (of, _plural(count, "call"), ", the first at t=%s, the last at t=%s" % (
            _text(min(times)), _text(max(times))) if times else "")]
        if sound:                               # with no sound that fits, the others show a name written wrong
            evidence += _sound_lines(rows) or ["not counted: " + line for line in _sound_lines(rest)]
        short, broken = count < wants.get("min", 0), count > wants.get("max", count)
        if unseen and not broken and (short or "max" in wants):      # a call that wasn't seen can only add to the count
            raise _NoData("; ".join(unseen))
    except _NoData as e:
        row = _no_data(name, expect, str(e))
        row.evidence += evidence
        return row
    return Row(name, "FAIL" if short or broken else "PASS", expect, evidence,
               {"count": count, "windows": [w.get("window") for w in windows]})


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


EVALUATORS = {"log": _log, "event": _event, "series": _series, "state": _state, "screen": _screen,
              "saves_unchanged": _saves_unchanged, "single_player": _single_player, "pc_untouched": _pc_untouched,
              "no_new_errors": _no_new_errors, "plugin_loaded": _plugin_loaded, "damage": _damage,
              "calls": _calls}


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
    rows = {}
    for name in sc.variant_names:
        wanted = list(sc.checks.get("all", [])) + list(sc.checks.get(name, []))
        vr = ran.get(name)
        if vr is None:
            rows[name] = [asdict(Row("%s: %s" % (c["kind"], c["args"]) if c["args"] else c["kind"], "SKIP",
                                     "", ["variant %s didn't run" % name])) for c in wanted]
        elif vr.get("error"):
            rows[name] = [asdict(Row("the variant ran", "FAIL", "the run plays every phase", [str(vr["error"])]))]
        else:
            out = [Row("INCONCLUSIVE %s: %s" % (pname, p.get("why")), "INCONCLUSIVE",
                       "the setup reaches the condition under test",
                       ["attempt %s" % vr.get("attempt")], {"evidence": p.get("evidence")})
                   for pname, p in (vr.get("phases") or {}).items() if p.get("status") == "inconclusive"]
            rows[name] = [asdict(r) for r in out] + [dict(asdict(evaluate(c, vr)), kind=c["kind"]) for c in wanted]
            if not any(c["kind"] == "saves_unchanged" for c in wanted):
                saves = SAVES_CHECK                  # a dirty save check fails the variant whatever the scenario asks
                row = evaluate(saves, vr)
                if row.status != "PASS":
                    rows[name].append(dict(asdict(row), kind=saves["kind"]))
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
