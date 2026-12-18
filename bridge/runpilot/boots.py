r"""Where the seconds of a start go: one line per launch in <lab>\boots.jsonl, which outlives the lab's run folders.

record() writes a run's line when the run is collected, from what it leaves anyway: run.json, guard.json, hello.json,
watch.jsonl, logs.jsonl and events.jsonl. at_ready() is what rp launch says at its end, and table() is rp boots.

None of this may hold up or fail a launch or a save check. A file that is missing, old or broken costs the line what
only that file could tell, and nothing else.

`at` counts every moment from the Steam command. What a stage took counts from the last stage before it that is known,
so the stages of one start add up to the whole of it, and two starts are compared only where both count from the same
stage.

A start is also one of several kinds: the usual one uses every one of the lab's start-up shortcuts, and a run can ask
for the game's own start or for one without some of them (choice()). Only launches of one kind are compared.
"""

import json
import math
import os
import time
from collections import Counter
from datetime import datetime
from statistics import median

from . import config, jsonio, procs, profiles, redact

LEDGER = "boots.jsonl"
LAST = 20                      # how many launches a median is taken over
USUAL_FROM = 3                 # fewer launches than this don't say what is usual
SLOW_TIMES, SLOW_MORE_S = 1.5, 3.0
GAP_S = 3.0                    # a good start never left more than 0.8 s between two lines before RunPilot was armed
BUSY_PERCENT = 85
READY_WAIT_S = 1.0             # the game writes its events five times a second
LATE_S = 1800                  # no start takes this long, not even one that builds MMHOOK first
LINE_CHARS = 160
ARMED = "RunPilot: armed"
FILETIME_EPOCH_S = 11644473600

# In the order a start goes through them, with what a table calls them.
START = (("process", "the process"), ("claim", "the guard's claim"), ("guard", "the guard finished"), ("hello", "hello"),
         ("loaded", "loading finished"), ("late-steps", "the last start-up steps"), ("logbook", "the logbook"),
         ("title-asked", "the title asked for"), ("title", "the title up"), ("assets", "the assets in"), ("ready", "ready"))
RUN = (("run", "run.start"), ("host", "the host command"), ("lobby", "the lobby"), ("pregame", "the pre-game scene set up"),
       ("stage", "the stage"), ("player", "the player ready"))
NAMES = dict(START + RUN)
FROM_FILES = ("process", "claim", "guard", "hello", "ready")
MARKS = tuple(name for name in NAMES if name not in FROM_FILES)      # the plugin tells these (boot.mark)
PLAIN = (("process", "to the process"), ("hello", "to patch"), ("loaded", "to load"), ("ready", "to the title"))

SHORTCUTS = ("title", "intro", "splash", "late-steps", "logbook", "assets", "survivors", "loads", "scans")  # StartParts.Names, in its order
ANY = object()                 # every kind of start


# ---- which start a run asks for -----------------------------------------------------------------------------

def choice(asked):
    """The start asked for, in the one form session.json has it: None for the usual one, "game" for the game's own, or
    {"without": [names]}. ValueError says what is wrong with anything else."""
    if asked is None or asked == "game":
        return asked
    names = asked["without"] if isinstance(asked, dict) and set(asked) == {"without"} else None
    if not isinstance(names, list):
        raise ValueError("start is game, or {without: [...]} with some of %s; it can't be %r" % (", ".join(SHORTCUTS), asked))
    unknown = [str(n) for n in names if n not in SHORTCUTS]
    if unknown:
        raise ValueError("start is without %s, but there is no such shortcut; there are %s"
                         % (", ".join(unknown), ", ".join(SHORTCUTS)))
    return {"without": [n for n in SHORTCUTS if n in names]} if names else None


def words(start):
    return "the usual one" if start is None else "the game's own start" if start == "game" \
        else "without " + ", ".join(start["without"])


def taken(asked, hello):
    """Whether the game started as it was asked to. A build of RunPilot from before the choice, or from before one of the
    names, takes no notice of it."""
    if asked is None:
        return True
    start = hello.get("start")
    if not isinstance(start, dict):
        return False
    return start.get("mode") == "game" if asked == "game" else set(asked["without"]) <= set(start.get("leftOut") or ())


def start_note(hello):
    """How a game's start differed from the usual one, or None."""
    start = hello.get("start") if isinstance(hello, dict) else None
    if not isinstance(start, dict):
        return None                        # a build from before the choice has only the usual start
    if start.get("mode") == "game":
        return "The game's own start, with none of RunPilot's shortcuts"
    left, gone = start.get("leftOut"), start.get("missing")
    said = " without " + ", ".join(left) if left else ""
    if gone:
        said += ", where this game build has no place for " + ", ".join("%s (%s)" % (m["name"], m["why"]) for m in gone)
    return "The lab's start" + said if said else None


def asked_note(asked):
    """start_note for a game that never said how it started: what it was asked for."""
    return None if asked is None else start_note({"start": {"mode": "game"} if asked == "game" else {"leftOut": asked["without"]}})


# ---- reading what a run left --------------------------------------------------------------------------------

def _known(fn, *args):
    """fn(*args), or None when it can't be told: a broken file must not cost the line its other numbers."""
    try:
        return fn(*args)
    except Exception:
        return None


def _dict(path):
    found = _known(jsonio.read, path)
    return found if isinstance(found, dict) else {}


def _rows(path):
    """The JSON objects in a .jsonl file, as they come; a line that isn't one is passed over."""
    try:
        with open(path, "rb") as f:
            for raw in f:
                row = _known(json.loads, raw.decode("utf-8", "replace"))
                if isinstance(row, dict):
                    yield row
    except OSError:
        return


def _number(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _unix(iso):
    return datetime.fromisoformat(iso).timestamp()


def _file_times(path):
    """(made, changed) in unix seconds. A file made after its last change is a copy, which has lost when the game made it."""
    st = os.stat(path)
    return (st.st_birthtime if st.st_birthtime <= st.st_mtime + 0.001 else None), st.st_mtime


def _moments(run_dir, run):
    """{stage: seconds since the Steam command} for every moment the run's files tell."""
    sent = _known(_unix, run.get("created"))
    if sent is None:
        return {}
    guard, watched = _dict(run_dir / "guard.json"), {}
    for row in _rows(run_dir / "watch.jsonl"):
        watched.setdefault(str(row.get("kind")), row)
    ticks = _number(run.get("pidCreated"))
    started = ticks / 10_000_000 - FILETIME_EPOCH_S if ticks else _known(_unix, guard.get("processStart"))
    if started is None:
        return {}
    process = started - sent
    if process < 0:                        # the PC's clock was set back in between, so none of it can be told
        return {}
    claimed, finished = _known(_file_times, run_dir / "guard.json") or (None, None)
    hello = (_known(_file_times, run_dir / "hello.json") or (None, None))[0]
    if claimed is None or guard.get("finished") is not True:      # a copy, or a guard that never finished
        seconds = _number(_known(lambda: watched["guard_ok"]["data"]["seconds"]))
        finished = None if seconds is None else started + seconds
    if hello is None:
        hello = _known(lambda: _unix(watched["hello"]["t"]))
    at = {"process": process}
    for name, when in (("claim", claimed), ("guard", finished), ("hello", hello)):
        if when is not None:
            at[name] = when - sent
    at.update({name: process + t for name, t in _told(run_dir).items()})
    return {name: round(s, 2) for name, s in at.items() if s >= process - 0.01}


def _told(run_dir):
    """{stage: seconds since the process started} from the game's own events: the start's, and the first run.start's."""
    at = {}
    for row in _rows(run_dir / "events.jsonl"):
        t, data = _number(row.get("t")), row.get("data")
        if t is None:
            continue
        if row.get("kind") == "harness.ready":
            at.setdefault("ready", t)
        if row.get("kind") != "boot.mark" or not isinstance(data, dict):
            continue
        name = data.get("name")
        if name == "run":
            if "host" in at:
                break                      # the second run
            at["run"] = t                  # one refused before the host command started nothing
        elif name in MARKS:
            at.setdefault(name, t)
            if name == "player":
                break
    return at


def _gap(paths, run_dir, named_from):
    """The longest silence between two log lines before RunPilot was armed, and the line that ended it, redacted. What
    to redact takes a fifth of a second to read, so a silence shorter than named_from goes without its line."""
    last = worst = None
    for row in _rows(run_dir / "logs.jsonl"):
        t = _number(row.get("t"))
        if t is None or t <= 0 or row.get("startup"):       # lines from before RunPilot have no time
            continue
        if last is not None and (worst is None or t - last > worst[0]):
            worst = t - last, row
        last = t if last is None else max(last, t)
        text_line = str(row.get("text"))
        if text_line.startswith(ARMED) or (text_line.startswith("RunPilot (") and "): armed" in text_line):
            break
    if worst is None:
        return None
    s, text = round(worst[0], 2), (str(worst[1].get("text")).splitlines() or [""])[0]
    ctx = _known(redact.Context.load, paths) if s >= named_from else None
    line = redact.text("%s: %s" % (worst[1].get("source") or "unknown", text), ctx)[:LINE_CHARS] if ctx is not None else None
    return {"s": s, "next": line}


def _busy(run):
    """How much of the PC's processor time was in use since the Steam command, in percent."""
    then, now = run["boot"]["pc"], procs.pc_times()
    return round(100 * (1 - (now[0] - then[0]) / (now[1] - then[1])))


def _line(paths, run_dir, cpu=None, named_from=0.0):
    """The run's line. A value nothing can tell is None, and a moment nothing can tell isn't in `at`."""
    run, hello = _dict(run_dir / "run.json"), _dict(run_dir / "hello.json")
    version = _known(lambda: str(hello["plugin"]["version"]))
    build = _known(lambda: str(run["boot"]["build"]))
    text = lambda v: v if isinstance(v, str) else None
    plugins = hello.get("plugins")
    return {"run": run_dir.name, "profile": text(run.get("profile")), "created": text(run.get("created")),
            "build": "+".join(x for x in (version, build) if x) or None,
            "plugins": len(plugins) if isinstance(plugins, list) else None,
            "start": _known(lambda: choice(run["boot"].get("start"))),
            "missing": _known(lambda: [str(m["name"]) for m in hello["start"]["missing"]]),
            "at": _known(_moments, run_dir, run) or {},
            "gap": _known(_gap, paths, run_dir, named_from), "cpu": cpu}


# ---- the calls in the launcher ------------------------------------------------------------------------------

def _build(paths, profile):
    marker = _dict(paths.lab_root / "profiles" / profile / profiles.MARKER)
    return marker["runpilot"]["dll"][:8]


def at_start(paths, profile, start=None):
    """What only the moment before the Steam command can tell, for run.json: which build of RunPilot the profile holds,
    the start asked for, and the PC's processor times so far."""
    found = {"build": _known(_build, paths, profile), "start": start, "pc": _known(procs.pc_times)}
    return {k: v for k, v in found.items() if v is not None}


def at_ready(paths, run_dir, clock):
    """The lines rp launch ends with: how long the start took, then whatever was out of the ordinary. Empty when it
    can't be told. The processor load goes into boot.json, because only now tells it."""
    return _known(_at_ready, paths, run_dir, clock) or []


def _at_ready(paths, run_dir, clock):
    run = _dict(run_dir / "run.json")
    cpu = _known(_busy, run)
    if cpu is not None:
        config.assert_writable(paths, run_dir / "boot.json")
        jsonio.write_atomic(run_dir / "boot.json", {"cpu": cpu})
    until = clock.monotonic() + READY_WAIT_S
    while "ready" not in _told(run_dir) and clock.monotonic() < until:
        clock.sleep(0.05)
    line = _line(paths, run_dir, cpu, GAP_S)
    line["at"].setdefault("ready", round(clock.time() - _unix(run["created"]), 2))
    note = _known(start_note, _dict(run_dir / "hello.json"))
    return [plain(line["at"])] + ([note] if note else []) + _unusual(line, like(_launches(paths), line))


def record(paths, run_id):
    """Puts the run's line on file, once. A start that never got ready was still starting when it ended, so its
    processor load is measured now, unless it is collected long after that."""
    _known(_record, paths, run_id)


def _record(paths, run_id):
    path, run_dir = paths.lab_root / LEDGER, paths.lab_root / "runs" / run_id
    config.assert_writable(paths, path)
    if any(row.get("run") == run_id for row in _rows(path)):
        return
    line = _line(paths, run_dir, _number(_dict(run_dir / "boot.json").get("cpu")))
    began = _known(_unix, line["created"])
    if line["cpu"] is None and "ready" not in line["at"] and began is not None and time.time() - began < LATE_S:
        line["cpu"] = _known(_busy, _dict(run_dir / "run.json"))
    jsonio.append_jsonl(path, line)


# ---- saying it ----------------------------------------------------------------------------------------------

def plain(at):
    """One line for a start that got ready. Its parts are cut from whole seconds, so they add up to the total."""
    so_far, parts = 0, []
    for name, words in PLAIN:
        if name in at:
            now = max(so_far, int(at[name] + 0.5))
            parts.append("%d %s" % (now - so_far, words))
            so_far = now
    return "ready in %d s: %s" % (so_far, ", ".join(parts))


def took(at):
    """{stage: (the stage it counts from, seconds)}. The first stage counts from the Steam command, named None; the
    moments of run.start count from run.start."""
    found = {}
    for stages, since, begin in ((START, None, 0.0), (RUN[1:], "run", _number(at.get("run")))):
        for name, _ in stages:
            when = _number(at.get(name))
            if when is None or begin is None:
                continue
            found[name] = since, round(max(0.0, when - begin), 2)      # one that was over earlier took no time of its own
            since, begin = name, max(begin, when)
    return found


def _launches(paths, profile=None, start=ANY):
    """The launches on file, oldest first, each once."""
    rows = {r["run"]: r for r in _rows(paths.lab_root / LEDGER) if isinstance(r.get("run"), str) and isinstance(r.get("at"), dict)}
    return [r for r in rows.values() if profile in (None, r.get("profile")) and (start is ANY or r.get("start") == start)]


def like(launches, line, last=LAST):
    """The launches a line can be held against: the newest ones of its profile that started the same way."""
    return [r for r in launches if (r.get("profile"), r.get("start")) == (line.get("profile"), line.get("start"))][-last:]


def _unusual(line, earlier):
    said = []
    usual = [took(r["at"]) for r in earlier]
    for name, (since, seconds) in took(line["at"]).items():
        times = [t[name][1] for t in usual if name in t and t[name][0] == since]
        if len(times) >= USUAL_FROM and seconds > round(SLOW_TIMES * median(times) + SLOW_MORE_S, 2):
            said.append("slower than usual: %.1f s to %s, where %.1f s is the median of %d launches"
                        % (seconds, NAMES[name], median(times), len(times)))
    gap = line["gap"] or {"s": 0}
    if gap["s"] > GAP_S:
        said.append("the log stood still for %.1f s before RunPilot was armed; the line after it: %s"
                    % (gap["s"], gap["next"] or "(not shown)"))
    if line["cpu"] is not None and line["cpu"] > BUSY_PERCENT:
        said.append("the PC was busy: %d%% of its processor time was in use while the game started" % line["cpu"])
    return said


def _called(line):
    return _known(words, line.get("start")) or "an unknown start"


def table(paths, profile=None, last=LAST, start=ANY):
    """rp boots: what each stage took in the last launch, the median of the launches like it, and how many gave one.
    None when no such launch is on file."""
    launches = _launches(paths, profile, start)
    if not launches:
        return None
    newest = launches[-1]
    of = like(launches, newest, last)
    gone = _known(", ".join, newest.get("missing"))
    lines = ["%s%s: the last of %d launch%s was run %s (RunPilot %s, %s plugins%s)" % (
        newest.get("profile") or "unknown profile", ", " + _called(newest) if newest.get("start") else "",
        len(of), "" if len(of) == 1 else "es", newest["run"],
        newest.get("build") or "unknown", newest.get("plugins") if newest.get("plugins") is not None else "unknown",
        "; missing in this game build: " + gone if gone else "")]
    lines.append("%-44s %7s %7s %9s" % ("seconds to each stage", "last", "median", "launches"))

    def row(label, value, values):
        values = [v for v in map(_number, values) if v is not None]
        show = lambda v: "-" if v is None else "%.0f" % v if label.endswith("%") else "%.1f" % v
        lines.append("%-44s %7s %7s %9d" % (label, show(_number(value)), show(median(values) if values else None), len(values)))

    times, mine = [took(r["at"]) for r in of], took(newest["at"])
    for stages, total, (first, end) in ((START, "in all", (None, "ready")), (RUN[1:], "run.start in all", ("run", "player"))):
        before = first
        for name, label in stages:
            since = mine[name][0] if name in mine else before
            if since != before:
                label += ", since %s" % (NAMES[since] if since else "the Steam command")
            row(label, mine[name][1] if name in mine else None, [t[name][1] for t in times if name in t and t[name][0] == since])
            before = name
        whole = lambda r: _span(r["at"], first, end)
        row(total, whole(newest), [whole(r) for r in of])
    row("longest silence in the log before armed", _field(newest, "gap", "s"), [_field(r, "gap", "s") for r in of])
    row("PC busy, %", newest.get("cpu"), [r.get("cpu") for r in of])
    others = Counter(_called(r) for r in _launches(paths, newest.get("profile")) if r.get("start") != newest.get("start"))
    if others:
        lines.append("other starts on file: " + ", ".join("%s (%d)" % kv for kv in others.items()))
    return lines


def _span(at, first, end):
    a, b = 0.0 if first is None else _number(at.get(first)), _number(at.get(end))
    return None if a is None or b is None else b - a


def _field(row, *keys):
    return _known(lambda: row[keys[0]][keys[1]])


def of_run(paths, run_id):
    """The boot record for run_id: from boots.jsonl when filed, else read from its run folder. None when unavailable."""
    if not isinstance(run_id, str) or not run_id:
        return None
    for row in reversed(_launches(paths)):
        if row.get("run") == run_id:
            return row
    run_dir = paths.lab_root / "runs" / run_id
    if not os.path.isdir(run_dir):
        return None
    line = _known(_line, paths, run_dir, _number(_dict(run_dir / "boot.json").get("cpu")), GAP_S)
    return line if isinstance(line, dict) and (line.get("at") or line.get("created")) else None


def baseline_ready(paths, profile="smoke", start=None, last=LAST, exclude=None):
    """(median seconds to ready, launch count) for the last `last` ready launches of `profile` with `start`,
    excluding run id `exclude`. Returns (None, 0) when none are on file."""
    launches = [r for r in _launches(paths, profile, start) if r.get("run") != exclude]
    times = [_span(r["at"], None, "ready") for r in launches]
    times = [t for t in times if t is not None][-last:]
    return (round(median(times), 2), len(times)) if times else (None, 0)
