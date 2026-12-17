"""What the game's side of RunPilot knows: its commands with their arguments, its events with their fields, and the short
lists of names. It is a copy, so that a scenario can be checked without a game; test_lint compares it with the plugin's
source, and docs/PROTOCOL.md says what each one does."""

import difflib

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
    "autopilot.cover": "seeking danger",
    "autopilot.novaImpact": "radius distance coreBlocked surfaceBlocked plannedBlocked tracked leadS searches routes blasts hit reports damage",
    "autopilot.drop": "target why",
    "autopilot.fall": "goal from pos move vel jumped dodged dodgedInAir sawEdge zone airS intent redirected requested correction fallback plannedDrop pursuit keptSide",
    "autopilot.ledge": "goal pos move vel sawEdge intent redirected requested correction fallback plannedDrop pursuit keptSide",
    "autopilot.pursuitWaypoint": "pos anchor waypoint gain continued keptSide correction",
    "autopilot.pursuitTurn": "pos requested intent side reason previousSafe",
    "autopilot.pursuitReplan": "pos waypoint gain",
    "autopilot.fetch": "target name dist how item",
    "autopilot.goal": "goal why hp level noGear retreatEnd retreatSeconds exitHp",
    "autopilot.combat": "target bossVisible bossTarget bossHp danger hp style",
    "autopilot.roster": "bodies",
    "autopilot.style": "style band near far source secondary special utility",
    "autopilot.search": "point",
    "autopilot.reward": "why seconds expected",
    "autopilot.hopeless": "goal stage why",
    "autopilot.loot": "target name dist how detour",
    "autopilot.skip": "target item why",
    "autopilot.stuck": "goal target id why pos next dist pathLeft heightGap reachable navAgent",
    "autopilot.where": "pos goal hp zone charge reachable bold pathLeft",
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
WATCHER_EVENTS = {"harness.focus_stolen": ("pid", "hwnd"), "harness.focus_returned": ("hwnd", "heldMs"),
                  "harness.cursor_clipped": ("rect",), "harness.cursor_released": ("rect", "afterExit"),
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
