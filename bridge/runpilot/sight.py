"""What the bridge does with the numbers the game keeps: closing a variant's last window, and reading the arguments of
the checks on them when a scenario loads. Grading is in the checks module."""

import math

from . import client, steps

END_MARK = "variant-end"       # closes a variant's last window; it isn't one of the scenario's own marks
SKILLS = ("primary", "secondary", "utility", "special", "equipment", "dot", "hazard", "none")
DAMAGE_NAMES = ("attacker", "victim", "inflictor", "dot")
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


# ---- the arguments, when a scenario loads ----------------------------------------------------------------

def wrong_args(kind, args, phases):
    """What is wrong with a check's arguments as written, or None. phases is the scenario's parsed steps: a check may
    only name marks and samples that a step makes. The checks without numbers aren't looked at."""
    try:
        if kind == "damage":
            _damage_args(args, phases)
        elif kind == "series":
            _series_args(args, phases)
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
    for key in DAMAGE_NAMES:
        _need(key not in a or (isinstance(a[key], str) and a[key]), "%s is a name; * stands for anything" % key)
    for key in ("attacker", "victim"):
        _need(a.get(key) is None or a[key] not in groups,
              "%s takes a body name such as GolemBody, not the spawn group %s" % (key, a.get(key)))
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
    sampled = [of for of in _sampled(phases) if of.partition(".")[2] not in NOT_NUMBERS]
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


def _known(a, keys):
    unknown = [str(k) for k in a if k not in keys]
    _need(not unknown, "it doesn't know %s; it takes %s" % (", ".join(unknown), ", ".join(keys)))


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
    for key in ("after", "before"):
        _need(key not in a or a[key] in marks, "%s: no step marks %s" % (key, a.get(key)))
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
