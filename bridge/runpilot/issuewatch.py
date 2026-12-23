"""The issue watch: what the rounds on file say about the open issues that show only once in a while.

Some issues show in one round of ten or of twenty-six, so one good round proves nothing and ten rounds run for
one issue cost two hours. Every round leaves an events file, though, whatever it was run for. This module reads
it and keeps one row per round in <lab>\\issue-watch.jsonl, which outlives the lab's run folders (the lab keeps
the newest twenty).

- facts(run_id, events, logs) are the numbers one round gives.
- WATCHES says, per issue, which rounds say anything about it, what the issue looks like in a row, and how
  many clean rounds in a row its done-when asks for.
- record() and backfill() feed the ledger from finished runs. summary() adds the original #49 scenario
  results to the historical report. The ledger cannot distinguish builds or safety verdicts.

A round can take shortcuts: run faster than 1x, take less loot, end a charge with the boss, begin on stage 2 or at
the boss fight. Its row says so, and it doesn't count for an issue the shortcut could hide. A row from before they were
written down has none of them, and counts as it always did.

Nothing here posts, labels or closes anything: it says when a streak is long enough, and Mentalize decides.
"""

import hashlib
import itertools
import json
import re
import statistics
from collections import namedtuple

from . import config, jsonio

LEDGER = "issue-watch.jsonl"
INTERACT = "needs the interact button"
LOOT = ("none", "near", "full")          # autopilot.start's loot, the least first
PACE = ("toTeleporterS", "bossS", "afterBossS", "saveUpS", "lootS")
PACE_ROUNDS = 10
CHARGE_LIMIT_S = 120
CHARGE_ROUNDS = 10


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _name(v):
    return v if isinstance(v, str) else None if v is None else json.dumps(v, sort_keys=True, default=str)


def _gt(e):
    return _num(e.get("gt"))


def _data(e):
    return e.get("data") if isinstance(e.get("data"), dict) else {}


def _span(a, b):
    return None if a is None or b is None else round(b - a, 1)


def _from_fight(stage):
    """Whether the autopilot found the teleporter in use when it took over a stage, from that stage's events."""
    before = list(itertools.takewhile(lambda e: not e["kind"].startswith("autopilot."), stage))
    return len(before) < len(stage) and any(
        e["kind"] == "interact" and "Teleporter" in str(_data(e).get("object")) for e in before)


def _options(events):
    """How the autopilot was asked to play, from: the stage it began on, fight: whether it took one over at its boss
    fight, and speed: the fastest the game ran in the run, whoever set it and whoever played. Several starts in one run
    give the shortcuts of all of them. None is what the round doesn't say."""
    begun, speeds, filled, stage, first = [], [], False, 0, None
    for e in events:
        kind, d = e["kind"], _data(e)
        if kind == "stage.start":
            stage += 1
        elif kind.startswith("autopilot."):
            first = first or stage
        if kind == "autopilot.begin":
            begun.append(d)
            speeds.append(d.get("speed"))
        elif kind == "time.scale":
            speeds.append(d.get("value"))
        elif kind == "teleporter.filled":          # director.set can come after the autopilot's start
            filled = True
    charges = [d["charge"] for d in begun if isinstance(d.get("charge"), str)] + ["after_boss"] * filled
    starts = [i for i, e in enumerate(events) if e["kind"] == "stage.start"]
    return {"loot": min((d["loot"] for d in begun if d.get("loot") in LOOT), key=LOOT.index, default=None),
            "speed": max((v for v in speeds if _num(v)), default=None),         # 0 is a pause, not a speed
            "charge": min(charges, default=None),           # after_boss sorts before full
            "from": first or None,
            "fight": any(_from_fight(events[a:b]) for a, b in zip(starts, starts[1:] + [len(events)]))}


def _pace(events):
    """{stage: its PACE numbers} for every stage the autopilot played. A clock that stands still (level L1 pins it)
    has nothing to say."""
    timed = [e for e in events if _gt(e) is not None]
    starts = [i for i, e in enumerate(timed) if e["kind"] == "stage.start"]
    out = {}
    for n, (a, b) in enumerate(zip(starts, starts[1:] + [len(timed)])):
        end = _gt(timed[min(b, len(timed) - 1)])
        if end > _gt(timed[a]) and any(e["kind"].startswith("autopilot.") for e in timed[a:b]):
            out[str(n + 1)] = _stage_pace(timed[a:b], end)
    return out


def _stage_pace(events, end):
    """Game seconds from the stage's start to the teleporter's, from there to its boss's death and on to the full
    charge, and those spent saving up for a chest and going for chests and items."""
    at, spent, goal, since = {}, {}, None, _gt(events[0])
    for e in events:
        kind, d, g = e["kind"], _data(e), _gt(e)
        if kind == "teleporter.state" and d.get("state") in ("charging", "charged"):
            at.setdefault(d["state"], g)
        elif kind == "boss.defeated" and "charging" in at:         # one that died before was a shrine's
            at.setdefault("boss", g)
        elif kind == "autopilot.goal" or (kind == "input.owner" and d.get("owner") != "Autopilot"):
            spent[goal] = spent.get(goal, 0) + g - since
            goal, since = _name(d.get("goal")), g
    spent[goal] = spent.get(goal, 0) + end - since
    begin = None if _from_fight(events) else _gt(events[0])        # nobody played the way to a fight it began at
    steps = [begin, at.get("charging"), at.get("boss"), at.get("charged")]
    took = [_span(a, b) for a, b in zip(steps, steps[1:])]
    took += [round(sum(spent.get(g, 0) for g in goals), 1) for goals in (("SaveUp",), ("Loot", "Pickup"))]
    return dict(zip(PACE, took))


def facts(run_id, events, logs=()):
    """One ledger row from a round's events (in file order) and log lines. A number the round can't give is None."""
    events = [e for e in events if isinstance(e, dict) and isinstance(e.get("kind"), str)]
    data, name = _data, _name
    starts = [_gt(e) for e in events if e["kind"] == "stage.start" and _gt(e) is not None]
    begin = starts[1] if len(starts) > 1 else None
    end = starts[2] if len(starts) > 2 else None

    charging = charged = None
    for e in events:
        g = _gt(e)
        if e["kind"] != "teleporter.state" or begin is None or g is None or g < begin or (end is not None and g >= end):
            continue
        state = data(e).get("state")
        if state == "charging" and charging is None:
            charging = g
        elif state == "charged" and charging is not None and charged is None:
            charged = g

    chests, stage, pickup_give_ups, skips = {}, 0, 0, set()
    periods, current, goal, last_item = [], None, None, None
    for e in events:
        kind, d = e["kind"], data(e)
        if kind == "stage.start":
            stage += 1
        elif kind == "autopilot.stuck":
            if d.get("goal") == "Loot":
                key = (stage, name(d.get("id") or d.get("target")))
                chests[key] = chests.get(key, 0) + 1
            elif d.get("goal") == "Pickup" and d.get("why") != "no path":
                pickup_give_ups += 1
        elif kind == "autopilot.skip" or (kind == "autopilot.drop" and d.get("why") == INTERACT):
            skips.add(name(d.get("target")))      # left and then dropped is still one pickup
        elif kind == "autopilot.goal":
            new = d.get("goal")
            if current is not None:
                current["next"], current = new, None
            if new == "Pickup":
                # The fetch event that names the item follows the goal; without one it is still the last item.
                current = {"prev": goal, "next": None, "item": None, "was": last_item}
                periods.append(current)
            goal = new
        elif kind == "autopilot.fetch":
            last_item = name(d.get("target"))
            if current is not None and current["item"] is None:
                current["item"] = last_item
            elif current is not None and current["item"] != last_item:
                current["next"] = "Pickup"
                current = {"prev": "Pickup", "next": None, "item": last_item, "was": last_item}
                periods.append(current)
    switches = {}
    for p in periods:
        item = p["item"] or p["was"]
        if item is None:                 # no fetch named it: it can't be said which item the changes were for
            continue
        switches[item] = switches.get(item, 0) + (p["prev"] == "GoToTeleporter") + (p["next"] == "GoToTeleporter")

    rebuilds = sum(1 for l in logs if isinstance(l, dict) and "listener" in str(l.get("text"))
                   and "rebuilding it" in str(l.get("text")))
    return {"run": run_id, "autopilot": any(e["kind"].startswith("autopilot.") for e in events),
            "stages": len(starts), "stage2S": _span(begin, end), "charge2S": _span(charging, charged),
            "chestGiveUps": max(chests.values(), default=0), "pickupGiveUps": pickup_give_ups,
            "pickupSwitches": max(switches.values(), default=0), "pickupSkips": len(skips),
            "listenerRebuilds": rebuilds, **_options(events), "pace": _pace(events)}


def _n(row, key):
    return row.get(key) or 0


def _two_stage(row):
    return bool(row.get("autopilot")) and _n(row, "stages") >= 3 and row.get("from") in (None, 1)


def _all_loot(row):
    return row.get("loot") in (None, "full")


def _looted(row):
    """Whether it went for all the loot of its stages. A start at the boss fight leaves out what comes before."""
    return _all_loot(row) and not row.get("fight")


def _fast(row):
    return (row.get("speed") or 1) > 1


def _shortcuts(row):
    said = [] if _all_loot(row) else ["loot %s" % row["loot"]]
    if _fast(row):
        said.append("speed %g" % row["speed"])
    if row.get("charge") not in (None, "full"):
        said.append("charge %s" % row["charge"])
    if row.get("from") not in (None, 1):
        said.append("from stage %s" % row["from"])
    if row.get("fight"):
        said.append("from the boss fight")
    return said


Watch = namedtuple("Watch", "issue what counts shown need")

# One line per open issue that only shows now and then. Take the line out when the issue closes.
WATCHES = (
    Watch(49, "stage 2 charge of 120 s or more",
          lambda r: bool(r.get("autopilot")) and r.get("charge2S") is not None and r.get("charge") != "after_boss",
          lambda r: r["charge2S"] >= CHARGE_LIMIT_S, CHARGE_ROUNDS),
    # Closed 2026-12-12 and kept as a guard: a long stage 2 is fine when it finds more to buy, a chest given
    # up on twice is not.
    Watch(46, "a chest given up on twice",
          lambda r: bool(r.get("autopilot")) and r.get("stage2S") is not None and _looted(r),
          lambda r: _n(r, "chestGiveUps") >= 2, 10),
    Watch(48, "an item given up on with a path to it, or more than two goal changes for one item",
          lambda r: _two_stage(r) and _looted(r),
          lambda r: _n(r, "pickupGiveUps") > 0 or _n(r, "pickupSwitches") > 2, 10),
    Watch(25, "the listener was rebuilt (the only time a request can get an empty answer)",
          lambda r: True,
          lambda r: _n(r, "listenerRebuilds") > 0, None),
)


def _times(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _pace_text(pace):
    """stage 1 181/18/72/60/34, stage 2 ...; a dash is what the stage didn't get to."""
    return ", ".join("stage %s %s" % (n, "/".join("-" if pace[n].get(k) is None else "%.0f" % pace[n][k] for k in PACE))
                     for n in sorted(pace))


def _median_pace(rows):
    out = {}
    for n in {n for r in rows for n in r["pace"]}:
        numbers = {k: [r["pace"][n][k] for r in rows if r["pace"].get(n, {}).get(k) is not None] for k in PACE}
        out[n] = {k: statistics.median(v) if v else None for k, v in numbers.items()}
    return out


def _pace_line(rows):
    """How long the parts of a stage take: in the last ten rounds that played both stages without a shortcut, and in
    the last round."""
    rows = [r for r in rows if r.get("pace")]
    if not rows:
        return "pace: no round on file says it yet"
    plain = [r for r in rows if _two_stage(r) and not _shortcuts(r)][-PACE_ROUNDS:]
    last, how = rows[-1], ", ".join(_shortcuts(rows[-1]))
    return "pace in game seconds (to the teleporter/boss/after it/saving up/looting): %s; last round %s%s %s" % (
        "median of the last %s %s" % (_times(len(plain), "plain round"), _pace_text(_median_pace(plain))) if plain
        else "no plain round yet", last["run"], " (%s)" % how if how else "", _pace_text(last["pace"]))


def report(rows):
    """The historical report for these ledger rows, oldest first."""
    if not rows:
        return ["issue watch: no round on file yet"]
    span = rows[0]["run"] if len(rows) == 1 else "%s to %s" % (rows[0]["run"], rows[-1]["run"])
    lines = ["issue watch: %s on file, %s" % (_times(len(rows), "round"), span)]
    fast = sum(1 for r in rows if _fast(r))
    if fast:
        lines[0] += "; %d ran faster than 1x and %s for no issue" % (fast, "counts" if fast == 1 else "count")
    for w in WATCHES:
        counted = [r for r in rows if not _fast(r) and w.counts(r)]
        shown = [r for r in counted if w.shown(r)]
        streak = 0
        for r in reversed(counted):
            if w.shown(r):
                break
            streak += 1
        line = "#%d %s: in %d of %d rounds%s; %d clean in a row" % (
            w.issue, w.what, len(shown), len(counted), ", last %s" % shown[-1]["run"] if shown else "", streak)
        if w.issue == 49:
            line += " among completed charges only"
        elif w.need is not None:
            line += ", %d asked%s" % (w.need, ": met" if streak >= w.need else "")
        if w.issue == 48:
            with_skips = [r for r in counted if _n(r, "pickupSkips")]
            line += "; left for the interact button %s" % _times(sum(_n(r, "pickupSkips") for r in with_skips), "time")
            if with_skips:
                line += " in %s" % _times(len(with_skips), "round")
        lines.append(line)
    return lines + [_pace_line(rows)]


def _charge_attempt(folder, digest):
    """One original #49 result. Return build and round identities only for a complete pass."""
    result = jsonio.read(folder / "results.json")
    if (not result or result["set_id"] != folder.name or result["scenario"] != "autopilot-stage2" or
            result["scenario_file"]["sha256"] != digest or result["verdicts"] != {"default": "PASS"}):
        return None
    v, = result["variants"]
    checks = result["rows"]["default"]
    safety = {"single_player", "saves_unchanged", "pc_untouched"}
    if (v["variant"] != "default" or v["events_dropped"] != 0 or v["logs_dropped"] != 0 or
            any(c["status"] != "PASS" for c in checks) or not safety.issubset(c["kind"] for c in checks)):
        return None
    m = v["manifest"]
    expected = dict(seed=7, runSeedRead=7, survivor="CommandoBody", stage="golemplains",
                    difficulty="Easy", level="L0", god="off")
    if any(m[k] != value for k, value in expected.items()):
        return None
    events = v["events"]
    run, = [e for e in events if e["kind"] == "run.start"]
    ap, = [_data(e) for e in events if e["kind"] == "autopilot.begin"]
    if (ap["until"] != {"stage": 3} or ap["stage"] != 1 or ap["speed"] != 1 or
            ap["loot"] != "full" or ap["charge"] != "full" or _shortcuts(_options(events)) or
            any(e["kind"] == "run.gameover" for e in events)):
        return None
    # Use the raw interval. The historical ledger rounds to tenths and has no build or verdict.
    _, second, third = [i for i, e in enumerate(events) if e["kind"] == "stage.start"]
    zone = [e for e in events[second:third] if e["kind"] == "teleporter.state"
            and _data(e).get("state") in ("charging", "charged")]
    if ([_data(e)["state"] for e in zone] != ["charging", "charged"] or
            not 0 < _gt(zone[1]) - _gt(zone[0]) < CHARGE_LIMIT_S):
        return None
    dlls = v["build"]["runpilot"]
    build = tuple(dlls[name] for name in ("RunPilot.dll", "RunPilot.Core.dll", "RunPilot.Guard.dll"))
    game = m["game"]["buildId"]
    if (not game or any(not re.fullmatch("[0-9a-fA-F]{64}", h) for h in build) or
            not v["run_id"] or _num(run["t"]) is None):
        return None
    return (build, game), (v["run_id"], run["t"])


def charge_series(paths):
    """Latest consecutive original scenarios, independent of the broad historical duration watch."""
    root = paths.lab_root / "results"
    pattern = re.compile(r"(\d{8}-\d{6})-autopilot-stage2(?:-(\d+))?")
    try:
        folders = [(match[1], int(match[2] or 0), p) for p in root.iterdir()
                   if (match := pattern.fullmatch(p.name))]
        if not folders:
            return None
        source = config.REPO_ROOT / "scenarios" / "autopilot-stage2.yaml"
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None
    except OSError:
        return "#49 original scenario results unavailable"
    seen, build = set(), None
    for _, _, folder in sorted(folders, reverse=True)[:CHARGE_ROUNDS]:
        try:
            attempt = _charge_attempt(folder, digest)
            if not attempt:
                break
            key, identity = attempt
            if (build and key != build) or identity in seen:
                break
            seen.add(identity)
            build = key
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            break  # An unreadable or incomplete attempt breaks the series.
    return "#49 autopilot-stage2 seed 7 at 1x, same build, under %d s: %d/%d consecutive passes%s" % (
        CHARGE_LIMIT_S, len(seen), CHARGE_ROUNDS, " (met)" if len(seen) == CHARGE_ROUNDS else "")


def summary(paths, rows):
    lines = report(rows)
    series = charge_series(paths)
    if series:
        lines.append(series)
    return lines


def _lines(path):
    """The JSON objects in a .jsonl file; a line that isn't one (the cut last line of a killed game) is left out."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    out = []
    # not splitlines(): that also cuts at U+0085, which the game leaves in a text as it is
    for line in raw.decode("utf-8-sig", "replace").split("\n"):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def ledger(paths):
    return paths.lab_root / LEDGER


def rounds(paths):
    """The ledger's rows, oldest first, one per run."""
    by_run = {}
    for r in _lines(ledger(paths)):
        if isinstance(r.get("run"), str):
            by_run.setdefault(r["run"], r)
    return [by_run[k] for k in sorted(by_run)]


def _runs(events, logs):
    """A game's records cut at each run.start, as (events, logs) per run it played. The run clock begins again with
    each run, so one row over several would make no sense. What came before the first run belongs to it."""
    cuts = [i for i, e in enumerate(events) if e.get("kind") in ("run.start", "session.start")][1:]
    number = lambda rec: rec["t"] if isinstance(rec.get("t"), (int, float)) else 0
    for n, (a, b) in enumerate(zip([0] + cuts, cuts + [len(events)])):
        lo = number(events[a]) if n else float("-inf")
        hi = number(events[b]) if b < len(events) else float("inf")
        yield events[a:b], [l for l in logs if lo <= number(l) < hi]


def record(paths, run_id, known=None):
    """Adds a finished game's rows to the ledger, one per run it played (<run id>, then <run id>#02 and so on), and
    returns the first; None when it is on file already, still live (no stop.json) or left no events."""
    known = {r["run"] for r in rounds(paths)} if known is None else known
    run_dir = paths.lab_root / "runs" / run_id
    if run_id in known or not (run_dir / "stop.json").is_file():
        return None
    events = _lines(run_dir / "events.jsonl")
    if not events:
        return None
    rows = [facts(run_id if n == 1 else "%s#%02d" % (run_id, n), mine, logs)
            for n, (mine, logs) in enumerate(_runs(events, _lines(run_dir / "logs.jsonl")), 1)]
    target = config.assert_writable(paths, ledger(paths))
    jsonio.append_jsonl(target, *rows)          # all or none: with its first row there, the game counts as on file
    return rows[0]


def backfill(paths):
    """Records every finished game's folder that isn't on file yet; returns how many."""
    runs = paths.lab_root / "runs"
    if not runs.is_dir():
        return 0
    known = {r["run"] for r in rounds(paths)}
    added = 0
    for folder in sorted(p for p in runs.iterdir() if p.is_dir()):
        if record(paths, folder.name, known) is not None:
            known.add(folder.name)
            added += 1
    return added
