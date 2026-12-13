"""What the bridge does with the numbers the game keeps: closing a variant's last window, and reading the arguments of
the checks on them when a scenario loads. Grading is in the checks module."""

import math

from . import client, steps
from .catalog import near

END_MARK = "variant-end"       # closes a variant's last window; it isn't one of the scenario's own marks
SOUNDS = "sounds"              # the preset of calls.watch that counts the sounds the game asks for
MAX_METHODS = 16
SKILLS = ("primary", "secondary", "utility", "special", "equipment", "dot", "hazard", "none")
DAMAGE_NAMES = ("attacker", "victim", "inflictor", "dot")
TEAMS = ("enemies", "allies")    # a sample step takes these two, a damage check can't
DAMAGE_RANGES = ("hits", "each", "total", "proc")
SERIES_EXPECT = ("never", "present_on_all", "dropped_on_all", "unchanged", "decreasing", "increasing", "constant",
                 "present", "absent")
SERIES_RANGES = ("first", "last", "change")
NOT_NUMBERS = ("pos", "velocity", "buffs")       # the sample fields a series check can't read


class _Wrong(Exception):
    pass


def finish(runner, failed=False):
    """Reads what is new at the end of a variant. The game sends a window's numbers once an edge closes it, so a mark
    closes the last one first. A game that can't take the mark costs only that window: a check that needs it says so.
    After a failed step a stalled game isn't waited for again."""
    try:
        if not (failed and runner.api.health().get("stalled")):
            runner.call("harness.mark", {"name": END_MARK})
    except (steps.StepFailed, client.RunPilotError):
        pass
    runner.pull()


def start_watch(runner, watch, timeout_s):
    """Sends a scenario's watch to the game: what makes an event, and the calls to count."""
    events = {k: v for k, v in watch.items() if k != "calls"}
    if events:
        runner.call("events.watch", events, timeout_s=timeout_s)
    if watch.get("calls"):
        runner.call("calls.watch", {"methods": [c for c in watch["calls"] if c != SOUNDS],
                                    "presets": [c for c in watch["calls"] if c == SOUNDS]}, timeout_s=timeout_s)


# ---- the arguments, when a scenario loads ----------------------------------------------------------------

def wrong_watch(watch):
    """What is wrong with the methods in a scenario's watch as written, or None. Whether they exist, only the game can
    say."""
    try:
        if "calls" in watch:
            _watch_args(watch["calls"])
    except _Wrong as e:
        return "watch.calls: %s" % e
    return None


def wrong_args(kind, args, phases, watch):
    """What is wrong with a check's arguments as written, or None. phases is the scenario's parsed steps: a check may
    only name marks and samples that a step makes, and calls that the watch counts. The checks without numbers aren't
    looked at."""
    try:
        if kind == "damage":
            _damage_args(args, phases)
        elif kind == "series":
            _series_args(args, phases)
        elif kind == "calls":
            _calls_args(args, phases, watch)
    except _Wrong as e:
        return str(e)
    return None


def _need(cond, what):
    if not cond:
        raise _Wrong(what)


def _damage_args(a, phases):
    _known(a, ("after", "before", "skill", "crit", "health_lost_by") + DAMAGE_NAMES + DAMAGE_RANGES)
    _edges(a, phases)
    groups = [s["arg"].get("as") for s in _steps(phases, "spawn")]
    groups += [(s["arg"].get("args") or {}).get("as") for s in _steps(phases, "call") if s["arg"]["command"] == "spawn"]
    for key in DAMAGE_NAMES:
        _need(key not in a or (isinstance(a[key], str) and a[key]), "%s is a name; * stands for anything" % key)
    for key in ("attacker", "victim"):
        name = a[key].casefold() if key in a else ""
        _need(name not in groups, "%s takes a body name such as GolemBody, not the spawn group %s" % (key, a.get(key)))
        _need(name not in TEAMS, "%s takes a body name such as GolemBody, not %s: a hit's row has no teams"
              % (key, a.get(key)))
    _need(a.get("skill", "any") in SKILLS + ("any",), "skill is one of %s, any" % ", ".join(SKILLS))
    _need(isinstance(a.get("crit", True), bool), "crit is true or false")
    for key in DAMAGE_RANGES:
        _range(a, key, whole=key == "hits")
    if "health_lost_by" in a:
        sampled = [of[:-3] for of in _sampled(phases) if of.endswith(".hp")]
        _need(a["health_lost_by"] in sampled, "health_lost_by names a target a sample step reads hp of: %s"
              % (", ".join(sampled) or "there is none"))


def _series_args(a, phases):
    _known(a, ("of", "expect", "after", "before", "for_s", "min", "max") + SERIES_RANGES)
    _edges(a, phases)
    read = _sampled(phases)
    sampled = [of for of in read if of.partition(".")[2] not in NOT_NUMBERS]
    ends = dict.fromkeys(of.partition(".")[0] + ".alive" for of in read)     # the game writes a body's end unasked
    sampled += [of for of in ends if of not in sampled]
    _need(a.get("of") in sampled, "of is <target>.<field>, a number that a sample step reads: %s"
          % (", ".join(sampled) or "there is none"))
    _need(a.get("expect") in SERIES_EXPECT or ("expect" not in a and set(a) & {"min", "max", *SERIES_RANGES}),
          "expect is one of %s; without it, give min, max, first, last or change" % ", ".join(SERIES_EXPECT))
    _need("for_s" not in a or (steps._num(a["for_s"]) and a["for_s"] > 0), "for_s is seconds above 0")
    every = {k: a[k] for k in ("min", "max") if k in a}
    if every:
        _range({"min and max": every}, "min and max")
    for key in SERIES_RANGES:
        _range(a, key)


def _calls_args(a, phases, watch):
    _known(a, ("of", "after", "before", "min", "max"))
    _edges(a, phases)
    of, names = a.get("of"), _counted(phases, watch)
    sound = isinstance(of, str) and of.startswith(SOUNDS + ".") and of != SOUNDS + "."
    _need((SOUNDS + ".<name>" if sound else of) in names, "of is a name that watch.calls counts: %s"
          % (", ".join(names) or "there is none"))
    limits = {k: a[k] for k in ("min", "max") if k in a}
    if limits:
        _range({"min and max": limits}, "min and max", whole=True)


def _counted(phases, watch):
    """What a calls check can ask for: what the scenario's watch counts, or a calls.watch step does."""
    items = list(watch.get("calls") or [])
    for s in _steps(phases, "call"):
        given = s["arg"].get("args") or {}
        if s["arg"]["command"] == "calls.watch":
            items += [i for key in ("methods", "presets") if isinstance(given.get(key), list) for i in given[key]]
    names = [i["as"] for i in items if isinstance(i, dict) and isinstance(i.get("as"), str)]
    return names + ([SOUNDS + ".<name>"] if SOUNDS in items else [])


def _watch_args(calls):
    what = "{as, type, method, params?} or the word %s" % SOUNDS
    _need(isinstance(calls, list) and calls, "it's a list, each %s" % what)
    _need(sum(c != SOUNDS for c in calls) <= MAX_METHODS, "at most %d methods" % MAX_METHODS)
    seen = set()
    for i, c in enumerate(calls):
        where = "%d: " % (i + 1)
        _need(c == SOUNDS or isinstance(c, dict), where + "it's %s" % what)
        if isinstance(c, dict):
            _watched_method(c, where)
        name = c if c == SOUNDS else c["as"]
        _need(name not in seen, where + "%s is there twice" % name)
        seen.add(name)


def _watched_method(c, where):
    unknown = [str(k) for k in c if k not in ("as", "type", "method", "params")]
    _need(not unknown, where + "it doesn't know %s; it takes as, type, method, params" % ", ".join(unknown))
    name = c.get("as")
    _need(isinstance(name, str) and steps.NAME_RE.fullmatch(name) and name != SOUNDS,
          where + "as must be %s, and not %s" % (steps.NAME_WANT, SOUNDS))
    for key in ("type", "method"):
        _need(isinstance(c.get(key), str) and c[key].strip(), where + "%s is the %s" % (
            key, "type's full name, such as EntityStates.Mage.Weapon.PrepWall" if key == "type" else "method's own name"))
    _need("," not in c["type"], where + "type is a full name without its assembly")
    _need(isinstance(c.get("params", []), list) and all(isinstance(p, str) and p for p in c.get("params", [])),
          where + "params is a list of type names, such as [System.Int32]")


def _known(a, keys):
    unknown = [str(k) for k in a if k not in keys]
    _need(not unknown, "it doesn't know %s%s; it takes %s"
          % (", ".join(unknown), near(unknown[0], keys) if unknown else "", ", ".join(keys)))


def _steps(phases, kind):
    return [s for plist in phases.values() for s in plist if s["kind"] == kind]


def _sampled(phases):
    """Every `<target>.<field>` that a sample step reads, in file order."""
    found = {}
    for s in _steps(phases, "sample"):
        targets = s["arg"]["targets"]
        for target in [targets] if isinstance(targets, str) else targets:
            found.update(dict.fromkeys("%s.%s" % (target, field) for field in s["arg"]["fields"]))
    return list(found)


def _edges(a, phases):
    """after and before name marks of the scenario, in the order the steps make them."""
    marks = [s["arg"] for s in _steps(phases, "mark")]
    _need(END_MARK not in marks, "a step marks %s, the bridge's own name for the variant's end" % END_MARK)
    for key in ("after", "before"):
        _need(key not in a or a[key] in marks, "%s: no step marks %s%s" % (key, a.get(key), near(a.get(key), marks)))
    if "after" in a and "before" in a:
        _need(marks.index(a["after"]) < marks.index(a["before"]),
              "before: the mark %s comes before %s, or is the same one" % (a["before"], a["after"]))


def _range(a, key, whole=False):
    if key not in a:
        return
    r = a[key]
    _need(isinstance(r, dict) and r and set(r) <= {"min", "max"}, "%s is {min: ..., max: ...}, or one of the two" % key)
    for value in r.values():
        _need(steps._num(value) and math.isfinite(value), "%s: min and max are numbers" % key)
        _need(not whole or (isinstance(value, int) and value >= 0), "%s: min and max are whole numbers from 0" % key)
    _need(len(r) < 2 or r["min"] <= r["max"], "%s: min is more than max" % key)
