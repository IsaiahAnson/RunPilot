"""What the game's side of RunPilot knows: its commands with their arguments, its events with their fields, and the short
lists of names. It is a copy, so that a scenario can be checked without a game; test_lint compares it with the plugin's
source, and docs/PROTOCOL.md says what each one does."""

import difflib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from . import games

SLOTS = ("primary", "secondary", "utility", "special")
GOD = ("off", "master", "buddha")
TEAMS = ("Monster", "Player", "Neutral", "Lunar", "Void")
LEVELS = ("fatal", "error", "warning", "message", "info", "debug")
SAMPLE_FIELDS = ("hp", "hpFrac", "shield", "barrier", "pos", "alive", "velocity", "buffs")      # and buffs.<BuffDef name>
BUTTONS = ("primary", "secondary", "utility", "special", "jump", "sprint", "interact", "equipment", "ping", "key_item",
           "keyitem", "m1", "m2", "shift", "r", "space", "e", "q", "ctrl")                       # in any case
ONOFF = ("on", "off")


def _args(text="", **choices):
    """{name: (type, required, choices)} from words like count:integer, with a ! after the type of a required one."""
    pairs = (word.split(":") for word in text.split())
    return {name: (kind.rstrip("!"), kind.endswith("!"), choices.get(name)) for name, kind in pairs}


COMMANDS = {
    "act": _args("steps:object[]!"),
    "autopilot.start": _args("until:object loot:string speed:number", loot=("full", "near", "none")),
    "autopilot.status": _args(),
    "autopilot.stop": _args(),
    "calls.read": _args(),
    "calls.watch": _args("methods:object[] presets:string[]"),
    "capture.save": _args("name:string! size:string hud:bool"),
    "combat.read": _args(),
    "config.get": _args("file:string guid:string section:string! key:string!"),
    "config.set": _args("file:string guid:string section:string! key:string! value:string!"),
    "console.run": _args("line:string!"),
    "debug.app_quit": _args(),
    "debug.hang": _args("s:number!"),
    "director.set": _args("combat:string interactables:string charge:string", combat=ONOFF, interactables=ONOFF,
                          charge=("full", "after_boss")),
    "enemies.kill_all": _args("force:bool"),
    "equipment.give": _args("equipment:string!"),
    "events.watch": _args("projectiles:string[] states:string[]"),
    "game.status": _args(),
    "harness.mark": _args("name:string!"),
    "input.release": _args(),
    "input.set": _args("move:object hold:string[] release:string[] tap:string[] look:object ttlMs:integer"),
    "items.give": _args("item:string! count:integer to:string", to=("player",)),
    "items.remove": _args("item:string! count:integer"),
    "level.set": _args("level:integer!"),
    "look.at": _args("target:string point:number[3] yaw:number pitch:number track:bool"),
    "money.set": _args("amount:integer!"),
    "player.god": _args("mode:string!", mode=GOD),
    "player.respawn": _args("at:number[3] yaw:number wait_ready:bool"),
    "player.teleport": _args("to:number[3] target:string yaw:number"),
    "run.end": _args(),
    "run.start": _args("survivor:string! seed:integer! stage:string! pod:bool difficulty:string loadout:object "
                       "artifacts:string[] rules:object level:string god:string", level=("L0", "L1"), god=GOD),
    "skills.ready": _args("skill:string! wait_s:number", skill=SLOTS),
    "spawn": _args("master:string! count:integer at:number[3] distance:number bearing:number "
                   "around:last_projectile|number[3] spread:number team:string elite:string braindead:bool god:bool "
                   "as:string", team=TEAMS),
    "stage.set": _args("scene:string!"),
    "state.get": _args("sections:string[] detail:string", detail=("brief", "full")),
    "state.peek": _args("of:string! path:string!"),
    "state.sample": _args("targets:string[]! fields:string[]! everyS:number! forS:number! as:string"),
    "state.wait": _args("who:string alive:bool ready:bool riding:bool grounded:bool still:bool vulnerable:bool "
                        "count:integer can_cast:string buff:string no_buff:string hp_below:number hp_above:number "
                        "near:object any:bool for_s:number timeout_s:number optional:bool", can_cast=SLOTS),
    "stopwatch.set": _args("seconds:number!"),
    "time.scale": _args("value:number!"),
}

EVENTS = {kind: tuple(fields.split()) for kind, fields in {
    "autopilot.begin": "stage until loot speed charge",
    "autopilot.bossFire": "held",
    "autopilot.crossing": "crossing projectile lead",
    "autopilot.evadeChance": "crossing lead retreat",
    "autopilot.shotOutcome": "crossing outcome health chance watched",
    "autopilot.melee": "tap metres retreat boss",
    "autopilot.cover": "seeking danger",
    "autopilot.novaFooting": "action pos origin distance requested intent correction",
    "autopilot.novaImpact": "radius distance coreBlocked surfaceBlocked plannedBlocked tracked leadS primaryRequested outgoingReports outgoingDamage searches routes plans blasts hit reports damage probes probeCells passing shelterCells withinWalk beforeImpact shortCells tenCells unknownSpeed",
    "autopilot.drop": "target why",
    "autopilot.fall": "goal from pos move vel jumped dodged dodgedInAir sawEdge zone airS intent redirected requested correction fallback plannedDrop fallId waypoint linkEnd expectedY jumpSource ballistaAtS blinkAtS takeoffHitAgeS takeoffAttacker takeoffDamage takeoffForce",
    "autopilot.flight": "from peak pos airS displaced fallId ballistaAtS blinkAtS ballistaFrom ballistaLast aim",
    "autopilot.landed": "fallId pos airS displaced goal waypoint",
    "autopilot.relocation": "relocationId from pos metres dt wasGrounded grounded mapZone goal fallId",
    "autopilot.waypointRejected": "pos waypoint rise jumpLimit slope",
    "autopilot.pathStart": "phase pos blocked start walkM pathM nodes walkable",
    "autopilot.shelfRoute": "pos heading rise distance finished climbing gain",
    "autopilot.slide": "phase pos target jumped",
    "autopilot.link": "phase pos target predictedS elapsedS extra interrupted",
    "autopilot.ledge": "goal pos move vel sawEdge intent redirected requested correction fallback plannedDrop waypoint",
    "autopilot.airDash": "target distance height alignment",
    "autopilot.assaultCheck": "decision pos aim probe",
    "autopilot.assault": "phase pos aim move",
    "autopilot.ballista": "decision pos aim target probe",
    "autopilot.hopBlocked": "pos intent",
    "autopilot.fetch": "target name dist how item",
    "autopilot.goal": "goal pos visible aimChanges walkStops pathResets why hp level noGear retreatEnd retreatSeconds exitHp",
    "autopilot.combat": "target bossVisible bossTarget bossHp danger hp style",
    "autopilot.roster": "bodies",
    "autopilot.style": "style band near far source secondary special utility",
    "autopilot.search": "point bossPath bossHow bossLine why",
    "autopilot.reward": "why seconds expected",
    "autopilot.hopeless": "goal stage why",
    "autopilot.loot": "target name dist how detour money affordable measured carefulTrip",
    "autopilot.lootFire": "held",
    "autopilot.skip": "target item why",
    "autopilot.stuck": "goal target id why pos next dist pathLeft heightGap reachable navAgent how progressM lastProgressAgoS",
    "autopilot.landing": "from landing pathLeft",
    "autopilot.walk": "pos grounded next goal dist reachable routed onPath wrongFloor bold move correction jumpM lastJump jumpAgoS dropping stuckWindows pathResets resetWhy",
    "autopilot.where": "pos goal hp zone charge reachable bold pathLeft lastLanding lastRelocation money affordable measured chest chestDist carefulTrip nearestChest nearestPath nearestDetour nearestCareful",
    "boot.mark": "name",
    "boss.defeated": "name",
    "boss.start": "name",
    "buff.added": "buff",
    "buff.removed": "buff",
    "calls.window": "window fromT toT methods failed sounds truncated",
    "character.death": "victim killer team damageType player position",
    "chat": "text",
    "damage.player": "damage fraction attacker health",
    "damage.summary": "dealt taken hitsDealt hitsTaken bossDealt",
    "damage.window": "window fromT toT rows truncated lost god",
    "equipment.used": "equipment player",
    "harness.console_blocked": "command why",
    "harness.cursor_released": "rect",
    "harness.exit": "reason code",
    "harness.guard_blocked": "what key firstPlugin files",
    "harness.lease_expired": "leaseId owner",
    "harness.mark": "name",
    "harness.ready": "stage",
    "harness.stall": "frameAgeMs",
    "harness.startup_unfinished": "steps logbook gaveUp",
    "input.owner": "owner",
    "interact": "object id player",
    "inventory.changed": "changes",
    "item.pickup": "item count body player",
    "log.error_loop": "sig plugin text count windowS",
    "log.new_error": "sig level plugin text",
    "log.storm": "lines windowS",
    "pause.changed": "paused",
    "player.levelup": "level",
    "player.respawned": "body oldBody oldAlive position by",
    "projectile.spawned": "prefab position owner",
    "purchase": "object costType cost player itemsTaken equipmentTaken reward",
    "run.end": "",
    "run.gameover": "ending win",
    "run.start": "seed",
    "scene.changed": "scene",
    "stage.complete": "scene",
    "stage.start": "scene",
    "state.entered": "machine state entity position",
    "teleporter.filled": "charge",
    "teleporter.state": "state charge",
    "time.scale": "value",
}.items()}

# Records of the bridge's own watcher. They join a run's events before it is graded, so only a check can ask for them.
WATCHER_EVENTS = {"harness.focus_stolen": ("pid", "hwnd", "elapsedMs"),
                  "harness.focus_returned": ("hwnd", "heldMs", "elapsedMs"),
                  "harness.cursor_clipped": ("rect", "ownership"), "harness.cursor_released": ("rect", "afterExit"),
                  "focus_user": ("pid", "hwnd")}

# An act step's kinds: the arguments of its value when that is a mapping, else None.
ACT_STEPS = {"hold": None, "tap": None, "release": None, "move": _args("x:number y:number"),
             "move_to": _args("target:string point:number[3]"),
             "look": _args("target:string point:number[3] yaw:number pitch:number track:bool"),
             "interact": _args("target:string!"), "choose": _args("index:integer!"),
             "wait": _args("s:number frames:integer ticks:integer"),
             "wait_for": _args("event:string! match:object timeout_s:number"), "key_item_cycle": None}
AUTOPILOT_UNTIL = _args("seconds:number stage:integer event:string match:object")


def near(word, words):
    """" (did you mean X?)" for the word of words that is spelt most like this one, or nothing."""
    plain = {str(w).casefold().replace("_", "").replace(".", ""): str(w) for w in words}
    found = difflib.get_close_matches(str(word).casefold().replace("_", "").replace(".", ""), plain, 1, 0.6)
    return " (did you mean %s?)" % plain[found[0]] if found else ""


# ---- Protocol v1.1 multi-game catalog --------------------------------------------------------------------

CORE_COMMAND_NAMES = (
    "act", "calls.read", "calls.watch", "capture.save", "config.get", "config.set",
    "debug.app_quit", "debug.hang", "events.watch", "game.status", "harness.mark", "input.release",
    "input.set", "look.at", "state.get", "state.peek", "state.sample", "state.wait", "time.scale",
)
CORE_COMMANDS = {
    **{name: COMMANDS[name] for name in CORE_COMMAND_NAMES},
    "config.get": _args("file:string guid:string plugin:string section:string key:string"),
    "config.set": _args("file:string guid:string plugin:string section:string! key:string! value:string!"),
    "events.watch": _args("kind:string! match:object timeout_s:number count:integer"),
    "state.sample": _args("for_s:number hz:number sections:string[]"),
    "scene.tree": _args("depth:integer filter:string max:integer"),
    "ui.list": _args("filter:string max:integer"),
    "ui.click": _args("text:string path:string index:integer"),
    "input.key": _args("key:string button:string for_s:number"),
    "input.axis": _args("axis:string! value:number! for_s:number"),
}

CORE_EVENT_NAMES = (
    "boot.mark", "calls.window", "harness.console_blocked", "harness.cursor_released", "harness.exit",
    "harness.guard_blocked", "harness.lease_expired", "harness.mark", "harness.ready", "harness.stall",
    "input.owner", "log.error_loop", "log.new_error", "log.storm", "pause.changed", "scene.changed",
    "time.scale",
)
CORE_EVENTS = {
    **{name: EVENTS[name] for name in CORE_EVENT_NAMES},
    "scene.changed": ("scene", "previous"),
}

CORE_SETUP_COMMANDS = frozenset((
    "config.get", "config.set", "events.watch", "harness.mark", "input.axis", "input.key",
    "input.release", "scene.tree", "state.sample", "time.scale", "ui.click", "ui.list",
))
ROR2_SETUP_COMMANDS = frozenset((
    "items.give", "items.remove", "equipment.give", "money.set", "level.set", "spawn",
    "enemies.kill_all", "director.set", "player.god", "player.respawn", "player.teleport",
    "stage.set", "time.scale", "stopwatch.set", "config.get", "config.set", "harness.mark", "events.watch",
    "state.sample", "skills.ready",
))


@dataclass(frozen=True)
class GameCatalog:
    game: str
    session_command: str
    commands: dict
    events: dict
    buttons: tuple
    slots: tuple
    god: tuple
    teams: tuple
    levels: tuple
    sample_fields: tuple
    act_steps: dict
    autopilot_until: dict
    watcher_events: dict
    setup_commands: frozenset


def _parse_schema_file(game_id, path):
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    commands = dict(CORE_COMMANDS)
    setup = set(CORE_SETUP_COMMANDS)
    for name, entry in (raw.get("commands") or {}).items():
        if isinstance(entry, str):
            commands[name] = _args(entry)
        elif isinstance(entry, dict):
            choices = {k: tuple(v) for k, v in (entry.get("choices") or {}).items()}
            commands[name] = _args(entry.get("args") or "", **choices)
            if entry.get("category") == "setup":
                setup.add(name)
    events = dict(CORE_EVENTS)
    for kind, fields in (raw.get("events") or {}).items():
        events[kind] = tuple(fields.split()) if isinstance(fields, str) else tuple(fields or ())
    act_steps = {}
    raw_acts = raw.get("act_steps")
    if isinstance(raw_acts, dict):
        for k, v in raw_acts.items():
            act_steps[k] = _args(v) if isinstance(v, str) and v else None
    else:
        act_steps = {k: ACT_STEPS[k] for k in ("hold", "tap", "release", "move", "look", "wait", "wait_for")}
    god = tuple(raw.get("god") or ((commands.get("player.god") or {}).get("mode", (None, None, None))[2] or ("off", "on")))
    return GameCatalog(
        game=game_id,
        session_command=str(raw.get("session_command") or "session.start"),
        commands=commands,
        events=events,
        buttons=tuple(str(b).casefold() for b in (raw.get("buttons") or ())),
        slots=tuple(raw.get("slots") or ()),
        god=god,
        teams=tuple(raw.get("teams") or ()),
        levels=LEVELS,
        sample_fields=tuple(raw.get("sample_fields") or ("pos", "hp", "alive")),
        act_steps=act_steps,
        autopilot_until=AUTOPILOT_UNTIL,
        watcher_events=WATCHER_EVENTS,
        setup_commands=frozenset(setup),
    )


@lru_cache(maxsize=64)
def _for_game_cached(root_str, game_id):
    if game_id == games.DEFAULT_GAME:
        return GameCatalog(
            game=game_id,
            session_command="run.start",
            commands=COMMANDS,
            events=EVENTS,
            buttons=BUTTONS,
            slots=SLOTS,
            god=GOD,
            teams=TEAMS,
            levels=LEVELS,
            sample_fields=SAMPLE_FIELDS,
            act_steps=ACT_STEPS,
            autopilot_until=AUTOPILOT_UNTIL,
            watcher_events=WATCHER_EVENTS,
            setup_commands=ROR2_SETUP_COMMANDS,
        )
    path = games.schema_path(game_id, repo_root=Path(root_str))
    if path is not None:
        return _parse_schema_file(game_id, path)
    return GameCatalog(
        game=game_id,
        session_command="session.start",
        commands=dict(CORE_COMMANDS),
        events=dict(CORE_EVENTS),
        buttons=(),
        slots=(),
        god=("off", "on"),
        teams=(),
        levels=LEVELS,
        sample_fields=("pos", "hp", "alive"),
        act_steps={k: ACT_STEPS[k] for k in ("wait", "wait_for")},
        autopilot_until=AUTOPILOT_UNTIL,
        watcher_events=WATCHER_EVENTS,
        setup_commands=CORE_SETUP_COMMANDS,
    )


def for_game(game_id=games.DEFAULT_GAME, repo_root=None):
    """GameCatalog for game_id (ror2 returns the full RoR2 catalog; other games merge core + schema.yaml)."""
    gid = games.check_id(game_id)
    root = Path(games.REPO_ROOT if repo_root is None else repo_root).resolve()
    return _for_game_cached(str(root), gid)


def protocol_capabilities(hello):
    """Normalized Protocol v1 / v1.1 capability view from a /v1/hello payload."""
    hello = hello if isinstance(hello, dict) else {}
    caps = hello.get("capabilities")
    if isinstance(caps, list):
        cap_set = frozenset(str(c) for c in caps if isinstance(c, str))
    else:
        # Protocol v1.0 (RoR2) plugins predate explicit capabilities lists.
        cap_set = frozenset((
            "guard.fail_dead", "save.isolated", "focus.shield", "logs.capture",
            "capture.frame", "peek", "calls.watch", "config.rw", "input.virtual",
            "session.control", "autopilot",
        ))
    connector = hello.get("connector") if isinstance(hello.get("connector"), dict) else {"id": "unity-bepinex5"}
    adapter = hello.get("adapter") if isinstance(hello.get("adapter"), dict) else {"game": games.DEFAULT_GAME, "tier": 3}
    return {
        "protocol": hello.get("protocol", 1),
        "protocolMinor": hello.get("protocolMinor", 0),
        "connector": connector,
        "adapter": adapter,
        "capabilities": cap_set,
        "safety": hello.get("safety") if isinstance(hello.get("safety"), dict) else {},
        "schema": hello.get("schema") if isinstance(hello.get("schema"), dict) else {},
    }
