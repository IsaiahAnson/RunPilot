"""The mistakes of a scenario that show without a game: a word that the game or a check doesn't know, a value of the
wrong kind, and a name that nothing in the file makes. Each would cost a launch to find out. Every message names the
nearest right word. The numbers of damage, series and calls checks are read in the sight module, pictures in picture."""

import re

from .catalog import ACT_STEPS, BUTTONS, COMMANDS, EVENTS, GOD, LEVELS, SAMPLE_FIELDS, SLOTS, near

OPS = ("eq", "ne", "lt", "le", "gt", "ge", "contains", "in")            # checks.OPS has what each one does
OP_WORDS = {"equal": "eq", "equals": "eq", "is": "eq", "==": "eq", "=": "eq", "not": "ne", "!=": "ne", "<": "lt", "<=": "le",
            ">": "gt", ">=": "ge"}
CHECK_ARGS = {
    "log": ("text", "contains", "contains_any", "none_of", "pattern", "level", "source", "plugin", "phase", "after",
            "min", "max"),
    "event": ("kind", "match", "after", "within_s", "min", "max"),
    "state": ("path", "op", "value"),
    "saves_unchanged": (), "single_player": (), "pc_untouched": (),
    "no_new_errors": ("except",), "plugin_loaded": ("guid", "version"),
    "startup_threw": ("expected",), "mod_applied": ("sideload", "except"),
}
STATE_ROOTS = ("manifest", "hello", "exit", "phases", "results")
# Events that come only for the names a scenario watches: the list in watch, and the field that has the name.
WATCHED = {"projectile.spawned": ("projectiles", "prefab"), "state.entered": ("states", "state")}
AIMS = ("player", "enemies", "allies", "enemy", "pickup", "interactable", "teleporter")      # targets that aren't groups
GROUP = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
ACT_EXTRAS = {"for_s": ("hold", "move"), "within_m": ("move_to", "interact"), "timeout_s": ("move_to", "interact")}
KINDS = {"string": "text", "integer": "a whole number", "number": "a number", "bool": "true or false",
         "string[]": "a list of texts", "number[3]": "[x, y, z]", "object": "a mapping", "object[]": "a list of mappings",
         "last_projectile|number[3]": "last_projectile or [x, y, z]"}


class Wrong(ValueError):
    """What is wrong, in words that go behind the place it's at."""


def need(cond, what):
    if not cond:
        raise Wrong(what)


def known(given, words):
    """Every key of given is one of words."""
    for key in given:
        need(key in words, "it doesn't know %s%s; it takes %s"
             % (key, near(key, words), ", ".join(words) or "no arguments"))


def one_of(name, value, words):
    quotes = "; in quotes, because YAML reads on, off, yes and no as true and false" if isinstance(value, bool) else ""
    need(isinstance(value, str) and value in words, "%s is one of %s, not %s%s%s"
         % (name, ", ".join(words), value, near(value, words), quotes))


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _fits(kind, value):
    if "|" in kind:
        return any(_fits(k, value) for k in kind.split("|"))
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "number":
        return _number(value)
    if kind == "integer":
        return _number(value) and value == value // 1
    if kind == "number[3]":
        return isinstance(value, list) and len(value) == 3 and all(map(_number, value))
    if kind == "object":
        return isinstance(value, dict)
    if kind.endswith("[]"):
        return isinstance(value, list) and all(_fits(kind[:-2], v) for v in value)
    return isinstance(value, str) if kind == "string" else value == kind


def args(table, given):
    """given against one command's arguments. The game takes an empty value for one that wasn't given."""
    known(given, table)
    for name, (kind, required, choices) in table.items():
        value = given.get(name)
        need(value is not None or not required, "it needs %s" % name)
        if value is None:
            continue
        if choices:
            one_of(name, value, choices)
        need(_fits(kind, value), "%s is %s, not %r%s" % (
            name, KINDS[kind], value, "; put it in quotes" if kind == "string" else ""))


def run(given):
    args(COMMANDS["run.start"], given)
    known(given.get("loadout") or {}, SLOTS)


def button(value):
    need(isinstance(value, str) and value.casefold() in BUTTONS, "there is no button %s%s; the game reads %s"
         % (value, near(value, BUTTONS), ", ".join(BUTTONS[:10])))


def event(kind, fields, match="match"):
    need(isinstance(kind, str) and kind in EVENTS, "there is no event %s%s; docs/PROTOCOL.md section 5 has them"
         % (kind, near(kind, EVENTS)))
    need(isinstance(fields, dict), "%s is a mapping of the event's fields" % match)
    for key in fields:
        need(key in EVENTS[kind], "%s has no field %s%s; it has %s"
             % (kind, key, near(key, EVENTS[kind]), ", ".join(EVENTS[kind]) or "none"))


def until(given):
    """The condition of a wait_for, as state.wait takes it."""
    args(COMMANDS["state.wait"], given)
    if given.get("near") is not None:
        aim = given["near"]
        known(aim, ("to", "m"))
        need(isinstance(aim.get("to"), str) and aim["to"] or _fits("number[3]", aim.get("to")),
             "near.to is a target or [x, y, z]")
        need(_number(aim.get("m")) and aim["m"] > 0, "near.m is a distance above 0")


def autopilot(given):
    """autopilot.start's until."""
    known(given, ("seconds", "stage", "event", "match"))
    if given.get("event") is not None:
        event(given["event"], given.get("match") or {})


def sample_fields(fields):
    for f in fields:
        need(isinstance(f, str) and (f in SAMPLE_FIELDS or f.startswith("buffs.") and len(f) > 6),
             "there is no field %s%s; a sample reads %s or buffs.<BuffDef name>"
             % (f, near(f, SAMPLE_FIELDS), ", ".join(SAMPLE_FIELDS)))


def act(given):
    for i, s in enumerate(given):
        try:
            _act_step(s)
        except Wrong as e:
            raise Wrong("act step %d: %s" % (i + 1, e)) from None


def _act_step(s):
    kinds = [k for k in s if k not in ACT_EXTRAS]
    for k in kinds:
        need(k in ACT_STEPS, "it doesn't know %s%s; an act step is one of %s"
             % (k, near(k, list(ACT_STEPS) + list(ACT_EXTRAS)), ", ".join(ACT_STEPS)))
    need(len(kinds) == 1, "it needs exactly one of %s" % ", ".join(ACT_STEPS))
    kind, value = kinds[0], s[kinds[0]]
    for extra, where in ACT_EXTRAS.items():
        need(extra not in s or kind in where, "%s goes with %s, not with %s" % (extra, " and ".join(where), kind))
        need(extra not in s or _number(s[extra]) and s[extra] > 0, "%s is a number above 0" % extra)
    if kind in ("hold", "tap") or kind == "release" and str(value).casefold() != "all":
        button(value)
    elif ACT_STEPS[kind]:
        need(isinstance(value, dict), "%s is a mapping of %s" % (kind, ", ".join(ACT_STEPS[kind])))
        if kind == "wait_for" and "event" not in value:
            until(value)
            return
        known(value, ACT_STEPS[kind])
        if kind == "wait_for":
            event(value["event"], value.get("match") or {})


def command(name, given):
    need(isinstance(name, str) and name in COMMANDS, "there is no command %s%s; docs/PROTOCOL.md section 4 has them"
         % (name, near(name, COMMANDS)))
    try:
        args(COMMANDS[name], given)
        if name == "run.start":
            run(given)
        elif name == "state.wait":
            until(given)
        elif name == "state.sample":
            sample_fields(given["fields"])
        elif name == "autopilot.start":
            autopilot(given.get("until") or {})
        elif name == "act":
            act(given["steps"])
    except Wrong as e:
        raise Wrong("%s: %s" % (name, e)) from None


def step(kind, a):
    """One step whose shape is right already."""
    if kind == "teleport":
        known(a, ("pos", "target", "yaw"))
        need(a.get("yaw") is None or _number(a["yaw"]), "yaw is a number")
    elif kind == "look":
        known(a, ("at",))
    elif kind == "tap":
        button(a)
    elif kind == "hold":
        known(a, ("btn", "for_s"))
        button(a["btn"])
    elif kind == "move":
        known(a, ("x", "y", "for_s"))
    elif kind == "god":
        one_of("god", a, GOD)
    elif kind == "act":
        act(a)
    elif kind == "wait_for":
        if "skill_ready" in a:
            one_of("skill_ready", a["skill_ready"], SLOTS)
        elif "event" in a:
            event(a["event"], {k: v for k, v in a.items() if k not in ("event", "timeout_s")})
        elif "log" in a:
            log_names(a)
        else:
            until(a)
    elif kind == "assert_near":
        known(a, ("of", "targets", "max_m"))
    elif kind == "sample":
        known(a, ("targets", "fields", "every_s", "for_s", "as"))
        sample_fields(a["fields"])
    elif kind == "give":
        args({k: v for k, v in COMMANDS["items.give"].items() if k != "to"}, a)
    elif kind == "call":
        known(a, ("command", "args", "timeout_s"))
        need(a.get("timeout_s") is None or _number(a["timeout_s"]) and a["timeout_s"] > 0, "timeout_s is seconds above 0")
        command(a["command"], a.get("args") or {})
    elif kind == "autopilot":
        autopilot(a.get("until") or {})
    elif kind in ("spawn", "respawn", "capture"):
        args(COMMANDS[{"spawn": "spawn", "respawn": "player.respawn", "capture": "capture.save"}[kind]], a)


# ---- names that something else in the file makes ---------------------------------------------------------

def names(phases, watch):
    """Every spawn group a step names is one that a step before it makes, and every event that needs a watch has it.
    Returns the place and what is wrong, or None."""
    groups, seen = set(), watched(phases, watch)
    for phase, plist in phases.items():
        for i, s in enumerate(plist):
            try:
                for target in _targets(s):
                    _group(target, groups)
                for kind, match in _events(s):
                    _is_watched(kind, match, seen)
            except Wrong as e:
                return "phase %s step %d (%s): %s" % (phase, i + 1, s["kind"], e)
            made = _command(s, "spawn") if s["kind"] == "call" else s["arg"] if s["kind"] == "spawn" else {}
            groups.update([made["as"]] if made.get("as") else [])
    return None


def _command(s, name):
    """The arguments of a call step of this command, else {}."""
    return (s["arg"].get("args") or {}) if s["kind"] == "call" and s["arg"]["command"] == name else {}


def _acts(s):
    return s["arg"] if s["kind"] == "act" else _command(s, "act").get("steps") or []


def _conditions(s):
    own = [s["arg"]] if s["kind"] == "wait_for" and not {"event", "log", "skill_ready"} & set(s["arg"]) else []
    return own + [_command(s, "state.wait")] + [a["wait_for"] for a in _acts(s) if "wait_for" in a]


def _targets(s):
    """Every target a step names that may be a spawn group."""
    kind, a = s["kind"], s["arg"]
    found = [_command(s, "look.at").get("target"), _command(s, "player.teleport").get("target")]
    found += _command(s, "state.sample").get("targets") or []
    if kind in ("look", "teleport"):
        found.append(a.get("at" if kind == "look" else "target"))
    elif kind in ("sample", "assert_near"):
        found += [a["targets"]] if isinstance(a["targets"], str) else a["targets"]
    found += [x["look"].get("target") for x in _acts(s) if "look" in x]
    for c in _conditions(s):
        found += [c.get("who"), (c.get("near") or {}).get("to")]
    return [t for t in found if isinstance(t, str)]


def _group(target, groups):
    """A body's name has capitals or ends in body; any other plain name is a group's."""
    name, center, _ = target.partition(".center")
    if center or (name not in AIMS and GROUP.fullmatch(name) and not name.endswith("body")):
        need(name in groups, "no step before it spawns a group as: %s%s" % (name, near(name, groups)))


def _events(s):
    kind, a = s["kind"], s["arg"]
    if kind == "wait_for" and "event" in a:
        yield a["event"], a
    if kind == "assert_near":
        yield "projectile.spawned", {}
    given = a if kind == "autopilot" else _command(s, "autopilot.start")
    for c in [given.get("until") or {}] + [x["wait_for"] for x in _acts(s) if "wait_for" in x]:
        if c.get("event"):
            yield c["event"], c.get("match") or {}


def watched(phases, watch):
    """What the scenario's watch and its events.watch steps name: {projectiles: [...], states: [...]}."""
    calls = [_command(s, "events.watch") for plist in phases.values() for s in plist]
    return {key: [n for w in [watch] + calls for n in w.get(key) or []] for key in ("projectiles", "states")}


def _is_watched(kind, match, seen):
    if kind not in WATCHED:
        return
    key, field = WATCHED[kind]
    need(seen[key], "%s comes only for watched names; list them in watch.%s" % (kind, key))
    want = match.get(field)
    short = [str(n).rsplit(".", 1)[-1] for n in seen[key]]
    need(not isinstance(want, str) or want.rsplit(".", 1)[-1] in short,
         "nothing watches %s%s; %s comes only for the names in watch.%s" % (want, near(want, short), kind, key))


# ---- checks ----------------------------------------------------------------------------------------------

def log_names(a):
    if a.get("level") is not None:
        level = a["level"]
        one_of("level", level.casefold() if isinstance(level, str) else level, LEVELS)


def check(kind, a, phases, watch):
    """One check's arguments; phases are the scenario's parsed steps."""
    if kind not in CHECK_ARGS:
        return
    known(a, CHECK_ARGS[kind])
    if kind in ("log", "event"):
        for key, value in a.items():
            need(value is not None, "%s has no value" % key)
        _counts(a)
        marks = [s["arg"] for plist in phases.values() for s in plist if s["kind"] == "mark"]
        need("after" not in a or a["after"] in marks, "after: no step marks %s%s" % (a.get("after"), near(a.get("after"), marks)))
    if kind == "log":
        _log(a)
    elif kind == "event":
        need("kind" in a, "it needs kind, the event's")
        event(a["kind"], a.get("match", {}))
        _is_watched(a["kind"], a.get("match", {}), watched(phases, watch))
        need("within_s" not in a or _number(a["within_s"]) and a["within_s"] > 0, "within_s is seconds above 0")
    elif kind == "state":
        _state(a, phases)
    elif kind == "plugin_loaded":
        need(isinstance(a.get("guid"), str) and a["guid"], "it needs guid, the plugin's")


def _counts(a):
    for key in ("min", "max"):
        need(key not in a or _fits("integer", a[key]) and a[key] >= 0, "%s is a whole number from 0" % key)
    need("min" not in a or "max" not in a or a["min"] <= a["max"], "min is more than max")


def _log(a):
    for key in ("text", "contains", "pattern", "source", "plugin"):
        need(key not in a or isinstance(a[key], str), "%s is text; put it in quotes" % key)
    log_names(a)
    if "pattern" in a:
        try:
            re.compile(a["pattern"])
        except re.error as e:
            raise Wrong("pattern isn't a regular expression: %s" % e) from None
    if "phase" in a:
        need(a["phase"] == "startup", "phase is startup, or left out, not %s" % a["phase"])
        need("after" not in a, "after a mark there are no lines of phase: startup; give one of the two")
    need("none_of" not in a or "min" not in a, "none_of asks for no line at all, so it can't have a min")


def _state(a, phases):
    need(isinstance(a.get("path"), str) and a["path"], "it needs path, such as manifest.seed")
    op = a.get("op")
    need(op in OPS, "op is one of %s, not %s%s" % (
        ", ".join(OPS), op, near(OP_WORDS.get(str(op).casefold(), op), OPS)))
    need("value" in a, "it needs value, what %s is compared with" % a["path"])
    root, _, rest = a["path"].partition(".")
    one_of("path's first part", root, STATE_ROOTS)
    first = rest.partition(".")[0]
    if root == "phases" and rest:
        one_of("the phase in path", first, list(phases))
    elif root == "results" and rest:
        keep = list(dict.fromkeys(s["id"] for plist in phases.values() for s in plist if _keeps_result(s)))
        need(first in keep, "no step keeps a result as %s%s; the steps that do have the ids %s"
             % (first, near(first, keep), ", ".join(keep) or "(none)"))


def _keeps_result(s):
    return s["kind"] in ("act", "console", "call", "autopilot") or s["kind"] == "wait_for" and s["arg"] in _conditions(s)
