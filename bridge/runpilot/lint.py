"""The mistakes of a scenario that show without a game: a word that the game or a check doesn't know, a value of the
wrong kind, and a name that nothing in the file makes. Each would cost a launch to find out. Every message names the
nearest right word. The numbers of damage, series and calls checks are read in the sight module, pictures in picture."""

import re
from pathlib import PureWindowsPath

from . import catalog as _catalog
from .catalog import ACT_STEPS, AUTOPILOT_UNTIL, BUTTONS, COMMANDS, EVENTS, GOD, LEVELS, SAMPLE_FIELDS, \
    SLOTS, WATCHER_EVENTS, near


def _cat(cat):
    return _catalog.for_game() if cat is None else cat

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
BODIES = ("player", "enemies", "allies")                             # what a sample and a condition's who can read
POINTS = ("enemy", "pickup", "interactable", "teleporter")           # what a look can aim at
OTHERS = ("who", "any", "for_s", "timeout_s", "optional")            # state.wait's arguments that are no condition
GROUP = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
ACT_EXTRAS = {"for_s": ("hold", "move"), "within_m": ("move_to", "interact"), "timeout_s": ("move_to", "interact")}
KINDS = {"string": "text", "integer": "a whole number", "number": "a number", "bool": "true or false",
         "string[]": "a list of texts", "number[3]": "[x, y, z]", "object": "a mapping", "object[]": "a list of mappings",
         "last_projectile|number[3]": "last_projectile or [x, y, z]"}
_BAD_COLLECT_CHARS = re.compile(r'[<>:"|\x00-\x1f]')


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


def run(given, cat=None):
    c = _cat(cat)
    cmd = c.commands.get(c.session_command)
    need(cmd is not None, "game %s has no %s command" % (c.game, c.session_command))
    args(cmd, given)
    if c.slots:
        known(given.get("loadout") or {}, c.slots)
    for key in ("loadout", "rules"):
        for name, value in (given.get(key) or {}).items():
            need(isinstance(value, str) and value.strip(), "%s: %s is a name, in quotes when it is a number" % (key, name))


def collect(given):
    """The scenario's collect: a list of relative glob patterns inside the lab profile, normalized to /."""
    need(isinstance(given, list), "it is a list of relative file patterns, not %r" % (given,))
    patterns = []
    for item in given:
        need(isinstance(item, str) and item.strip(),
             "each pattern is a non-empty relative path, not %r" % (item,))
        need(not _BAD_COLLECT_CHARS.search(item),
             "%r holds a character a file path can't have" % (item,))
        pure = PureWindowsPath(item)
        need(not pure.drive and not pure.root and not item.startswith(("/", "\\")),
             "%r must be a relative path inside the lab profile, not an absolute path" % (item,))
        need(not item.endswith(("/", "\\")),
             "%r names a folder; name files or a pattern such as %s*" % (item, item.replace("\\", "/")))
        parts = re.split(r"[\\/]", item)
        need(all(part not in ("", ".", "..") for part in parts),
             "%r must not contain empty segments, '.' or '..'" % (item,))
        patterns.append("/".join(parts))
    return list(dict.fromkeys(patterns))


def button(value, cat=None):
    buttons = _cat(cat).buttons
    need(bool(buttons), "this game defines no virtual buttons")
    need(isinstance(value, str) and value.casefold() in buttons, "there is no button %s%s; the game reads %s"
         % (value, near(value, buttons), ", ".join(buttons[:10])))


def event(kind, fields, events=None, in_game=False, cat=None):
    """in_game: the game compares the fields itself, and takes no short name for a state."""
    if events is None:
        events = _cat(cat).events
    need(isinstance(kind, str) and kind in events, "there is no event %s%s; docs/PROTOCOL.md section 5 has them"
         % (kind, near(kind, events)))
    need(isinstance(fields, dict), "match is a mapping of the event's fields")
    for key in fields:
        need(key in events[kind], "%s has no field %s%s; it has %s"
             % (kind, key, near(key, events[kind]), ", ".join(events[kind]) or "none"))
    state = fields.get("state") if in_game and kind == "state.entered" else None
    need(not isinstance(state, str) or "." in state,
         "the game compares this itself, so state is the type's full name, such as EntityStates.Commando.%s" % state)


def until(given, cat=None):
    """The condition of a wait_for, as state.wait takes it."""
    c = _cat(cat)
    args(c.commands["state.wait"], given)
    need(None not in given.values(), "%s has no value" % next((k for k, v in given.items() if v is None), ""))
    need(set(given) - set(OTHERS), "it needs a condition: %s" % ", ".join(k for k in c.commands["state.wait"] if k not in OTHERS))
    if given.get("near") is not None:
        aim = given["near"]
        known(aim, ("to", "m"))
        need(isinstance(aim.get("to"), str) and aim["to"] or _fits("number[3]", aim.get("to")),
             "near.to is a target or [x, y, z]")
        need(_number(aim.get("m")) and aim["m"] > 0, "near.m is a distance above 0")


def autopilot(given, cat=None):
    """autopilot.start's until."""
    c = _cat(cat)
    args(c.autopilot_until, given)
    if given.get("event") is not None:
        event(given["event"], given.get("match") or {}, in_game=True, cat=c)


def sample_fields(fields, cat=None):
    allowed = _cat(cat).sample_fields
    for f in fields:
        need(isinstance(f, str) and (f in allowed or f.startswith("buffs.") and len(f) > 6),
             "there is no field %s%s; a sample reads %s or buffs.<BuffDef name>"
             % (f, near(f, allowed), ", ".join(allowed)))


def act(given, cat=None):
    c = _cat(cat)
    for i, s in enumerate(given):
        try:
            _act_step(s, c)
        except Wrong as e:
            raise Wrong("act step %d: %s" % (i + 1, e)) from None


def _act_step(s, cat=None):
    c = _cat(cat)
    act_steps = c.act_steps
    kinds = [k for k in s if k not in ACT_EXTRAS]
    for k in kinds:
        need(k in act_steps, "it doesn't know %s%s; an act step is one of %s"
             % (k, near(k, list(act_steps) + list(ACT_EXTRAS)), ", ".join(act_steps)))
    need(len(kinds) == 1, "it needs exactly one of %s" % ", ".join(act_steps))
    kind, value = kinds[0], s[kinds[0]]
    for extra, where in ACT_EXTRAS.items():
        need(extra not in s or kind in where, "%s goes with %s, not with %s" % (extra, " and ".join(where), kind))
        need(extra not in s or _number(s[extra]) and s[extra] > 0, "%s is a number above 0" % extra)
    if kind in ("hold", "tap") or kind == "release" and str(value).casefold() != "all":
        button(value, c)
    elif act_steps[kind]:
        need(isinstance(value, dict), "%s is a mapping of %s" % (kind, ", ".join(act_steps[kind])))
        if kind == "wait_for" and "event" not in value:
            until(value, c)
            return
        args(act_steps[kind], value)
        need(None not in value.values(), "%s: a value is missing" % kind)
        if kind == "wait_for":
            event(value["event"], value.get("match") or {}, in_game=True, cat=c)
        elif kind in ("wait", "move_to"):
            need(len(value) == 1, "%s takes exactly one of %s" % (kind, ", ".join(act_steps[kind])))
        elif kind == "look":
            need(set(value) - {"track"}, "look needs target, point, yaw or pitch")
    elif kind == "key_item_cycle":
        need(_number(value) and value in (1, -1), "key_item_cycle is 1 (next) or -1 (previous)")


def command(name, given, cat=None):
    c = _cat(cat)
    need(isinstance(name, str) and name in c.commands, "there is no command %s%s; docs/PROTOCOL.md section 4 has them"
         % (name, near(name, c.commands)))
    try:
        args(c.commands[name], given)
        if name == c.session_command:
            run(given, c)
        elif name == "state.wait":
            until(given, c)
        elif name == "state.sample" and "fields" in given:
            sample_fields(given["fields"], c)
        elif name == "autopilot.start":
            autopilot(given.get("until") or {}, c)
        elif name == "act":
            act(given["steps"], c)
    except Wrong as e:
        raise Wrong("%s: %s" % (name, e)) from None


def step(kind, a, cat=None):
    """One step whose shape is right already."""
    c = _cat(cat)
    if kind == "teleport":
        known(a, ("pos", "target", "yaw"))
        need(a.get("yaw") is None or _number(a["yaw"]), "yaw is a number")
    elif kind == "look":
        known(a, ("at",))
    elif kind == "tap":
        button(a, c)
    elif kind == "hold":
        known(a, ("btn", "for_s"))
        button(a["btn"], c)
    elif kind == "move":
        known(a, ("x", "y", "for_s"))
    elif kind == "god":
        one_of("god", a, c.god)
    elif kind == "act":
        act(a, c)
    elif kind == "wait_for":
        if "skill_ready" in a:
            one_of("skill_ready", a["skill_ready"], c.slots)
        elif "event" in a:
            event(a["event"], {k: v for k, v in a.items() if k not in ("event", "timeout_s")}, cat=c)
        elif "log" in a:
            log_names(a)
        else:
            until(a, c)
    elif kind == "assert_near":
        known(a, ("of", "targets", "max_m"))
    elif kind == "sample":
        known(a, ("targets", "fields", "every_s", "for_s", "as"))
        sample_fields(a["fields"], c)
    elif kind == "give":
        need("items.give" in c.commands, "game %s has no items.give command" % c.game)
        args(c.commands["items.give"], a)
    elif kind == "call":
        known(a, ("command", "args", "timeout_s"))
        need(a.get("timeout_s") is None or _number(a["timeout_s"]) and a["timeout_s"] > 0, "timeout_s is seconds above 0")
        command(a["command"], a.get("args") or {}, c)
    elif kind == "autopilot":
        need("autopilot.start" in c.commands, "game %s has no autopilot.start command" % c.game)
        autopilot(a.get("until") or {}, c)
    elif kind in ("spawn", "respawn", "capture"):
        cmd_name = {"spawn": "spawn", "respawn": "player.respawn", "capture": "capture.save"}[kind]
        need(cmd_name in c.commands, "game %s has no %s command" % (c.game, cmd_name))
        args(c.commands[cmd_name], a)


# ---- names that something else in the file makes ---------------------------------------------------------

def watch_lists(watch):
    """The watch's projectiles and states; its calls are read in the sight module."""
    args(COMMANDS["events.watch"], {k: v for k, v in watch.items() if k != "calls"})


def names(phases, watch, cat=None):
    """Every spawn group a step names is one that a step before it makes, and every event that needs a watch has it.
    Returns the place and what is wrong, or None."""
    c = _cat(cat)
    groups, spawned, seen = set(), set(), watched(phases, watch)
    tp_choices = (((c.commands.get("player.teleport") or {}).get("target") or (None, None, None))[2]) or ()
    has_spawn = "spawn" in c.commands
    for phase, plist in phases.items():
        for i, s in enumerate(plist):
            try:
                for role, target in _targets(s):
                    if role == "teleport" and (target in tp_choices or not has_spawn):
                        continue
                    _group(role, target, groups, spawned)
                for kind, match in _events(s):
                    _is_watched(kind, match, seen)
            except Wrong as e:
                return "phase %s step %d (%s): %s" % (phase, i + 1, s["kind"], e)
            made = _command(s, "spawn") if s["kind"] == "call" else s["arg"] if s["kind"] == "spawn" else {}
            groups.update([made["as"]] if made.get("as") else [])
            spawned.update([made["as"]] if made.get("as") and s["kind"] == "spawn" else [])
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
    """Every target a step names that may be a spawn group, each with what reads it."""
    kind, a = s["kind"], s["arg"]
    found = [("look", _command(s, "look.at").get("target")), ("teleport", _command(s, "player.teleport").get("target"))]
    found += [("bodies", t) for t in _command(s, "state.sample").get("targets") or []]
    if kind in ("look", "teleport"):
        found.append((kind, a.get("at" if kind == "look" else "target")))
    elif kind in ("sample", "assert_near"):
        targets = [a["targets"]] if isinstance(a["targets"], str) else a["targets"]
        found += [("near" if kind == "assert_near" else "bodies", t) for t in targets]
    found += [("look", x["look"].get("target")) for x in _acts(s) if "look" in x]
    for c in _conditions(s):
        found += [("bodies", c.get("who")), ("any", (c.get("near") or {}).get("to"))]
    return [(role, t) for role, t in found if isinstance(t, str)]


def _group(role, target, groups, spawned):
    """groups: every one made so far; spawned: those of spawn steps. A body's name has capitals or ends in body; any
    other plain name is a group's. What a look aims at may be an object, so there only a near miss is refused."""
    if role == "near":
        need(target in spawned, "no spawn step before it makes %s%s, and assert_near knows only their groups"
             % (target, near(target, spawned)))
        return
    if target in BODIES + POINTS:
        words = {"look": POINTS, "teleport": ("teleporter",), "bodies": BODIES}.get(role, BODIES + POINTS)
        need(target in words, "%s is no target here; it takes %s%s" % (
            target, ", ".join(words), {"bodies": "", "teleport": " or a spawn group"}.get(role, " or <group>.center")))
        return
    name, center, _ = target.partition(".center")
    need(not center or role not in ("bodies", "teleport"), "%s is no target here; give the group, %s" % (target, name))
    need(role != "look" or center or name not in groups, "a look aims at a point: give %s.center" % name)
    if center or (GROUP.fullmatch(name) and not name.endswith("body")):
        hint = near(name, groups)
        need(name in groups or (role == "look" and not center and not hint),
             "no step before it spawns a group as: %s%s" % (name, hint))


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
    # A type inside a type is Outer+Inner. The game finds it by Inner too, but its event says the whole name.
    short = [n.rsplit(".", 1)[-1] for n in seen[key]]
    tail = want.rsplit(".", 1)[-1] if isinstance(want, str) else None
    need(tail is None or tail in short or tail.rsplit("+", 1)[-1] in short,
         "nothing watches %s%s; %s comes only for the names in watch.%s" % (want, near(want, short), kind, key))


# ---- checks ----------------------------------------------------------------------------------------------

def log_names(a):
    if a.get("level") is not None:
        level = a["level"]
        one_of("level", level.casefold() if isinstance(level, str) else level, LEVELS)


def check(kind, a, phases, watch, cat=None):
    """One check's arguments; phases are the scenario's parsed steps."""
    c = _cat(cat)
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
        event(a["kind"], a.get("match", {}), dict(c.events, **c.watcher_events), cat=c)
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
