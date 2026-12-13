"""The issue watch: what the rounds on file say about the open issues that show only once in a while.

Some issues show in one round of ten or of twenty-six, so one good round proves nothing and ten rounds run for
one issue cost two hours. Every round leaves an events file, though, whatever it was run for. This module reads
it and keeps one row per round in <lab>\\issue-watch.jsonl, which outlives the lab's run folders (the lab keeps
the newest twenty).

- facts(run_id, events, logs) are the numbers one round gives.
- WATCHES says, per issue, which rounds say anything about it, what the issue looks like in a row, and how
  many clean rounds in a row its done-when asks for.
- record() and backfill() feed the ledger from finished runs; report() is what rp issues prints.

Nothing here posts, labels or closes anything: it says when a streak is long enough, and Mentalize decides.
"""

import json
from collections import namedtuple

from . import config, jsonio

LEDGER = "issue-watch.jsonl"
INTERACT = "needs the interact button"


def _gt(e):
    g = e.get("gt")
    return g if isinstance(g, (int, float)) and not isinstance(g, bool) else None


def _span(a, b):
    return None if a is None or b is None else round(b - a, 1)


def facts(run_id, events, logs=()):
    """One ledger row from a round's events (in file order) and log lines. A number the round can't give is None."""
    events = [e for e in events if isinstance(e, dict) and isinstance(e.get("kind"), str)]
    data = lambda e: e.get("data") if isinstance(e.get("data"), dict) else {}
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

    name = lambda v: v if isinstance(v, str) else None if v is None else json.dumps(v, sort_keys=True, default=str)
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
            "listenerRebuilds": rebuilds}


def _n(row, key):
    return row.get(key) or 0


def _two_stage(row):
    return bool(row.get("autopilot")) and _n(row, "stages") >= 3


Watch = namedtuple("Watch", "issue what counts shown need")

# One line per open issue that only shows now and then. Take the line out when the issue closes.
WATCHES = (
    Watch(49, "stage 2 charge of 120 s or more",
          lambda r: bool(r.get("autopilot")) and r.get("charge2S") is not None,
          lambda r: r["charge2S"] >= 120, 10),
    # Closed 2026-12-12 and kept as a guard: a long stage 2 is fine when it finds more to buy, a chest given
    # up on twice is not.
    Watch(46, "a chest given up on twice",
          lambda r: bool(r.get("autopilot")) and r.get("stage2S") is not None,
          lambda r: _n(r, "chestGiveUps") >= 2, 10),
    Watch(48, "an item given up on with a path to it, or more than two goal changes for one item",
          _two_stage,
          lambda r: _n(r, "pickupGiveUps") > 0 or _n(r, "pickupSwitches") > 2, 10),
    Watch(25, "the listener was rebuilt (the only time a request can get an empty answer)",
          lambda r: True,
          lambda r: _n(r, "listenerRebuilds") > 0, None),
)


def _times(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def report(rows):
    """The lines rp issues prints for these ledger rows, oldest first: the rounds on file, then one per watch."""
    if not rows:
        return ["issue watch: no round on file yet"]
    span = rows[0]["run"] if len(rows) == 1 else "%s to %s" % (rows[0]["run"], rows[-1]["run"])
    lines = ["issue watch: %s on file, %s" % (_times(len(rows), "round"), span)]
    for w in WATCHES:
        counted = [r for r in rows if w.counts(r)]
        shown = [r for r in counted if w.shown(r)]
        streak = 0
        for r in reversed(counted):
            if w.shown(r):
                break
            streak += 1
        line = "#%d %s: in %d of %d rounds%s; %d clean in a row" % (
            w.issue, w.what, len(shown), len(counted), ", last %s" % shown[-1]["run"] if shown else "", streak)
        if w.need is not None:
            line += ", %d asked%s" % (w.need, ": met" if streak >= w.need else "")
        if w.issue == 48:
            with_skips = [r for r in counted if _n(r, "pickupSkips")]
            line += "; left for the interact button %s" % _times(sum(_n(r, "pickupSkips") for r in with_skips), "time")
            if with_skips:
                line += " in %s" % _times(len(with_skips), "round")
        lines.append(line)
    return lines


def _lines(path):
    """The JSON objects in a .jsonl file; a line that isn't one (the cut last line of a killed game) is left out."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    out = []
    for line in raw.decode("utf-8-sig", "replace").splitlines():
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
    cuts = [i for i, e in enumerate(events) if e.get("kind") == "run.start"][1:]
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
    for row in rows:
        jsonio.append_jsonl(target, row)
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
