"""Checks: grading what a variant recorded into rows that carry their evidence.

A row is PASS, FAIL, SKIP, LOOK or INCONCLUSIVE. Missing data is FAIL with `no data: <what>`, never a silent
pass. evaluate() grades one check against one variant; compare() says whether two variants' manifests differ
only by the toggle; grade() fills a result set's rows, verdicts, comparable and diffs."""

import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import launcher, picture
from .sight import DAMAGE_RANGES, END_MARK, SERIES_EXPECT, SERIES_RANGES, SOUNDS
from .steps import _num, matches

BLOCKING_GUARD = "OutputBadFileResults"       # the lab's own profile files were bad
PC_KINDS = ("harness.focus_stolen", "harness.cursor_clipped")
ERROR_LEVELS = ("error", "fatal")
DROP = 0.99                                   # "dropped" and "unchanged" turn on a 1% fall below the baseline
EVIDENCE_MAX = 6
SAME_S = 0.001                                # two times this close are the same edge
NEAR = 0.01                                   # the game rounds its sums to 0.001; a limit allows for that
# ready and notReady are about timing. unlocks counts those of a mod under test only while the mod is loaded.
IGNORED_MANIFEST_KEYS = ("runId", "plugins", "profile", "ready", "notReady", "unlocks")
HAPPENS = ("present", "present_on_all", "dropped_on_all", "decreasing", "increasing")     # these want something to happen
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
MISSING = re.compile(r"because it has missing dependencies: (.+)")        # GUIDs, some with " (v1.2.0 or newer)"
NO_TYPE = "TypeLoadException: Failure has occurred while loading a type."     # all Mono says when a DLL isn't there
# The top of the stack when Unity couldn't even make a plugin's class, so that none of the mod's code ran.
NO_CLASS = re.compile(r"(?:Stack trace:)?[ \r\n]*(?:at )?UnityEngine[.]GameObject[.:]AddComponent\b")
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


def _dropped_text(count, word):
    return "%s %s dropped by the game" % (_plural(count, word), "was" if count == 1 else "were")


def _marker(vr, name):
    for m in vr.get("markers") or []:
        if m.get("name") == name and isinstance(m.get("t"), (int, float)):
            return m
    raise _NoData("no marker named %s" % name)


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
    where = "startup" if rec.get("startup") else "%st=%s" % ("while the game started, " if rec.get("boot") else "",
                                                             rec.get("t"))
    return "%s%s (%s)" % (line, " x%d" % repeat if repeat > 1 else "", where)


def _live(vr):
    """The log records of the run itself. A run also holds those of its game's start, marked boot, and they don't show
    that anything was read after it."""
    return [r for r in vr.get("logs") or [] if not r.get("boot")]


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
        if not _live(vr):                       # a marker alone doesn't show that the lines after it were read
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
    short, broken = lo is not None and count < lo, hi is not None and count > hi
    dropped = vr.get("logs_dropped") or 0
    if dropped > 0 and not broken and (short or hi is not None):      # a dropped line can only add to the count
        row = _no_data(name, expect, _dropped_text(dropped, "log record"))
        row.evidence += evidence
        return row
    return Row(name, "FAIL" if short or broken else "PASS", expect, evidence,
               {"count": count, "short": short})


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
    dropped = vr.get("events_dropped") or 0
    if start is not None:
        events = [e for e in events if isinstance(e.get("t"), (int, float)) and e["t"] >= start]
    if args.get("within_s") is not None:
        if start is None:
            if dropped > 0:                     # an earlier event may have been dropped, so min(times) isn't known
                return _no_data(name, expect, _dropped_text(dropped, "event"))
            times = [e["t"] for e in vr.get("events") or [] if isinstance(e.get("t"), (int, float)) and not e.get("boot")]
            if not times:
                return _no_data(name, expect, "no timed events were recorded")
            start = min(times)
        events = [e for e in events if isinstance(e.get("t"), (int, float)) and e["t"] <= start + args["within_s"]]
    hits = [e for e in events
            if all(k in (e.get("data") or {}) and matches(e["data"][k], v) for k, v in match.items())]
    evidence = ["%d such event%s" % (len(hits), "" if len(hits) == 1 else "s")]
    evidence += ["%st=%s %s %s" % ("while the game started, " if e.get("boot") else "", e.get("t"), e.get("kind"),
                                   e.get("data") or {}) for e in hits[:EVIDENCE_MAX]]
    short, broken = lo is not None and len(hits) < lo, hi is not None and len(hits) > hi
    if dropped > 0 and not broken and (short or hi is not None):      # a dropped event can only add to the count
        row = _no_data(name, expect, _dropped_text(dropped, "event"))
        row.evidence += evidence
        return row
    # Boot records can be shared across runs. Watcher notices alone don't show the game's stream was read.
    if not hits and not any(e.get("kind") and not e.get("boot") and e.get("source") != "watch"
                            for e in vr.get("events") or []):
        return _no_data(name, expect, "no live game events were read")
    return Row(name, "FAIL" if short or broken else "PASS", expect, evidence,
               {"count": len(hits), "short": short})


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
    return Row(name, "FAIL" if bad else "PASS", expect, evidence,
               {"members": summary, "failed": bad, "short": bool(bad) and want in HAPPENS})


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
        start = max((w["fromT"] for w in found if w.get("window") in ("run.start", "session.start")), default=None)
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
    if isinstance(stop, dict) and (stop.get("closing") or stop.get("running")):
        return Row(name, "FAIL", expect, ["not known yet: the game%s" % (
            "'s process was still closing" if stop.get("closing") else " was still running")], data)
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
    elif reg.get("notApplicable") is not True:
        for key in ("changed", "added", "removed"):
            if reg.get(key):                          # names only: the data can be an id or a sign-in token
                evidence.append("registry %s: %s" % (key, ", ".join(r["name"] for r in reg[key][:EVIDENCE_MAX])))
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
    found = "the save, registry and Steam cloud checks found no change"
    if reg.get("notApplicable") is True:
        found = "the save and Steam cloud checks found no change; the game names no registry key, so none was compared"
    return Row(name, "PASS", expect, [found]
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
        return Row(name, "FAIL", expect, ["the game ended itself because a lobby appeared or couldn't be ruled out"])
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
    # The stop record repeats the watcher's events without the source tag.
    # Pair identical copies one for one. Any occurrence still fails the check.
    copies = [{k: v for k, v in e.items() if k != "source"} for e in seen
              if e.get("source") == "watch" and e.get("t") and isinstance(e.get("data"), dict)]
    for record in stop.get("focus") or []:
        if not isinstance(record, dict) or record.get("kind") not in PC_KINDS:
            continue
        if record in copies:
            copies.remove(record)
        else:
            seen.append(record)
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
    live = _live(vr)
    if not live:                                # an empty capture proves nothing about the run
        return _no_data(name, expect, "no live log records were read")
    hits = [r for r in vr.get("logs") or []
            if str(r.get("level")).casefold() in ERROR_LEVELS and not any(s in _entry(r) for s in skip)]
    if hits:
        return Row(name, "FAIL", expect, [_log_line(r) for r in hits[:EVIDENCE_MAX]],
                   {"count": sum(r.get("repeat") or 1 for r in hits)})
    dropped = vr.get("logs_dropped") or 0
    if dropped > 0:
        return _no_data(name, expect, _dropped_text(dropped, "log record"))
    return Row(name, "PASS", expect, ["no error or fatal line in %d live records" % len(live)])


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
    """The live records from before the game's first run began. Every run of a game holds them, marked boot. A game that
    never got as far as its first run has no marks, and nothing but such records."""
    marked = [r for r in vr.get("logs") or [] if r.get("boot")]
    if marked:
        return marked
    began = min((e["t"] for e in vr.get("events") or [] if e.get("kind") in ("run.start", "session.start")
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


def _lab_has_off(vr, rec, plugin):
    """The packages that a mod couldn't start without and that the lab itself keeps off, or [] when the error may be the
    mod's own. The loader names the plugins it misses, and the lab has to have every one of them off. When the plugin's
    class couldn't be made for a type that the error doesn't name, its package's list of dependencies says it."""
    off, text = vr.get("kept_off") or [], str(rec.get("text") or "").strip()
    named = MISSING.search(text) if _same(rec.get("source"), "BepInEx") else None
    if named:
        owner = {guid.casefold(): k["package"] for k in off for guid in k["guids"]}
        needs = [owner.get(need.partition(" (")[0].strip().casefold()) for need in named.group(1).split(", ")]
        return sorted(set(needs)) if all(needs) else []
    if text != NO_TYPE or not NO_CLASS.match(str(rec.get("stack") or "")):
        return []
    folder = str(plugin.get("file") or "").replace("\\", "/").casefold().split("/")[1:2]
    return sorted(k["package"] for k in off if folder and folder[0] in map(str.casefold, k["needed_by"]))


def _startup_threw(args, vr):
    """args: expected, the plugins (GUID or name) whose error the scenario counts on. A mod that only misses one the lab
    keeps off isn't broken. It wasn't tested either, so the row is INCONCLUSIVE then."""
    name = "the mods started without errors"
    expect = "every mod loads, and none has an error in its own Awake, Start or OnEnable before the first run"
    known = {str(key).casefold(): p for p in _plugins(vr)
             for key in (p.get("guid"), "%s %s" % (p.get("name"), p.get("version")))}
    expected = {str(x).casefold(): x for x in args.get("expected") or []}
    pool, found = list(vr.get("startup_logs") or []) + list(boot_logs(vr)), {}
    for rec, mod, did in _broken_starts(pool):
        same = found.setdefault((mod, rec.get("sig") or rec.get("text")), {"rec": rec, "did": did, "count": 0})
        same["count"] += rec.get("repeat") or 1
    bad, good, untested, came, count = [], [], [], set(), 0
    for (mod, _), hit in found.items():
        p = known.get(mod.casefold()) or {}
        who = "%s %s" % (p["name"], p.get("version")) if p.get("name") else mod
        said = _log_line(dict(hit["rec"], repeat=hit["count"]))
        line = "%s %s: %s" % (who, hit["did"], said)
        off = _lab_has_off(vr, hit["rec"], p)
        names = {str(x).casefold() for x in (mod, mod.rpartition(" ")[0], p.get("guid"), p.get("name")) if x}
        if names & set(expected):
            good.append("expected: %s" % line)
            came |= names
        elif off:
            untested.append("%s needs %s, which the lab keeps off, so this run didn't test it: %s" % (
                who, " and ".join(off), said))
        else:
            bad.append(line)
            count += hit["count"]
    if bad:
        return Row(name, "FAIL", expect, _first(bad + untested), {"count": count})
    if not vr.get("startup_logs"):
        return _no_data(name, expect, "no startup log records were read")
    dropped = vr.get("logs_dropped") or 0
    if dropped > 0:
        return _no_data(name, expect, _dropped_text(dropped, "log record"))
    missing = [x for key, x in expected.items() if key not in came]
    if missing:                                 # nothing was broken, so a patch that stops the error shows nothing
        return Row(name, "INCONCLUSIVE", expect,
                   _first(["the scenario expects an error from %s, and none came" % ", ".join(missing)]
                          + untested + good))
    if untested:
        return Row(name, "INCONCLUSIVE", expect, _first(untested + good), {"untested": len(untested)})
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
    pool = list(vr.get("startup_logs") or []) + list(vr.get("logs") or [])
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
    dropped = vr.get("logs_dropped") or 0
    if dropped > 0:
        return _no_data(name, expect, _dropped_text(dropped, "log record"))
    unheard = [", ".join(p["dlls"]) for p in packages if not p["guids"] and not any(_theirs(p, rec) for rec in lines)]
    if unheard:
        return _no_data(name, expect, "no line in the log is from %s, and the game's plugin list doesn't have it. If it "
                        "logs under another name, its sideload says so: log: <name>" % ", ".join(unheard))
    return Row(name, "PASS", expect, ["no such line among their %d" % len(lines) if lines else
                                      "the game's plugin list has them, and they wrote no line"])


EVALUATORS = {"log": _log, "event": _event, "series": _series, "state": _state, "screen": _screen,
              "saves_unchanged": _saves_unchanged, "single_player": _single_player, "pc_untouched": _pc_untouched,
              "no_new_errors": _no_new_errors, "plugin_loaded": _plugin_loaded, "damage": _damage,
              "calls": _calls, "startup_threw": _startup_threw, "mod_applied": _mod_applied}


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
KEPT_GAME = "a fresh game of its own"                                # the row of a run that used a kept game


def kept_row(vr):
    """The INCONCLUSIVE row for a variant that ran in a kept game: a kept game never gives the final verdict."""
    nth = (vr.get("game") or {}).get("nth") or 1
    return Row(KEPT_GAME, "INCONCLUSIVE", "a fresh game of its own (--fresh)",
               ["ran in a kept game (run %d in %s); a fresh launch (--fresh) is the final verdict"
                % (nth, vr.get("run_id") or "its game")])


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


def _contrast(check, vr, row):
    """A PASS requires evidence for this outcome which doesn't also satisfy the other one."""
    label = "contrast " + check["contrast"]
    row.expect = "%s (%s)" % (row.name, row.expect)
    row.name = label
    kind = check["kind"]
    if row.status != "PASS":
        return row
    if "required_toggles" in check:
        game = vr.get("game") or {}
        if not isinstance(game, dict) or type(game.get("nth")) is not int or game["nth"] != 1 or game.get("kept"):
            return _no_data(label, row.expect, "contrast requires a fresh launch")
        if vr.get("toggles") != check["required_toggles"]:
            return _no_data(label, row.expect, "the recorded toggles differ from this variant")
    if kind in ("event", "log") and check["args"].get("after"):
        start = _marker(vr, check["args"]["after"])["t"]
        stream = "events" if kind == "event" else "logs"
        if not any(_num(record.get("t")) and record["t"] >= start and not record.get("boot")
                   and record.get("source") != "watch" for record in vr.get(stream) or []):
            return _no_data(label, row.expect, "no live %s after the marker" % stream)
    if kind == "event" and (vr.get("events_dropped") != 0 or not vr.get("events")):
        return _no_data(label, row.expect, "missing or incomplete event recording")
    if kind == "log" and vr.get("logs_dropped") != 0:
        return _no_data(label, row.expect, "incomplete log recording")
    other = evaluate({"kind": kind, "args": check["opposite"]}, vr)
    if other.status == "PASS":
        row.status = "FAIL"
        row.evidence.insert(0, "the same observation satisfies both outcomes")
    elif _nothing_read(asdict(other)):
        return _no_data(label, row.expect, "insufficient evidence to distinguish the other outcome")
    return row


def _graded(check, vr, cut=None):
    """The check's row, as a set holds it. While the game still runs (pending), what its stop answers is INCONCLUSIVE.
    cut says why part of the run wasn't played. What a check misses may lie in that part then, so no data is SKIP and
    too little of something is INCONCLUSIVE; one that found something wrong still fails."""
    row = evaluate(check, vr)
    if "contrast" in check:
        row = _contrast(check, vr, row)
    if check["kind"] in AT_STOP:
        if vr.get("pending"):
            row.status, row.evidence = "INCONCLUSIVE", ["the game is still running; its stop answers this"]
    elif cut and row.status == "FAIL" and check["kind"] not in CAUSES:       # the start was over before that part
        none = _nothing_read(asdict(row))
        if none or row.data.get("short"):
            row.status, row.evidence = "SKIP" if none else "INCONCLUSIVE", [cut] + row.evidence
    result = dict(asdict(row), kind=check["kind"])
    if "contrast" in check:
        result["contrast"] = check["contrast"]
    return result


def _told(sc, check, variant):
    """The check with what it has to know about the scenario. What the check says itself counts instead."""
    broken = sc.expect_startup_errors
    more = {"startup_threw": {"expected": broken.get("all", []) + broken.get(variant, [])},
            "mod_applied": {"sideload": sc.mods(variant)}}.get(check["kind"], {})
    if "contrast" in check:
        from .scenario import toggles
        check = dict(check, required_toggles=toggles(sc, variant))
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
    if vr.get("run_id") and vr.get("build", "no such key in an old set") is None:
        out.append(Row("the build that ran is the one asked for", "FAIL", "the profile holds what the scenario asks for",
                       ["no data: nobody could read what the profile held once the game was up"]))
    if partial:
        out.append(Row(PARTIAL, "INCONCLUSIVE", "a whole run of the scenario", ["played %s; left out %s" % (
            ", ".join(partial), ", ".join(p for p in sc.phases if p not in partial))]))
        cut = cut or "some phases were left out"
    if (vr.get("game") or {}).get("kept"):
        out.append(kept_row(vr))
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


def grade(sc, rs, extra_rows=None):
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
    if extra_rows is not None:
        for name, vr in ran.items():
            if not vr.get("pending"):
                rows[name].extend(extra_rows(vr, rs))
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
