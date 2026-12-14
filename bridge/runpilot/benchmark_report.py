"""Measure benchmark results from the game evidence, keeping identifiers and logs out of drafts."""
from collections import Counter
from html import escape
import math
from statistics import median

from . import jsonio

SAFETY = {"saves_unchanged", "single_player", "pc_untouched"}


def events_of(events, kind, **match):
    return [e for e in events if e["kind"] == kind and
            all(e["data"].get(k) == v for k, v in match.items())]


def when(events, kind, **match):
    found = events_of(events, kind, **match)
    return found[0].get("gt") if found else None


def seconds(end, start):
    if end is not None and start is not None and end >= start:
        return round(end - start, 1)


def stage(events, next_scene):
    """A charge and boss fight overlap. Never infer success from a rounded meter reading."""
    start = events[0]["gt"]
    scene = events[0]["data"].get("scene")
    charge = when(events, "teleporter.state", state="charging")
    charged = when(events, "teleporter.state", state="charged")
    bosses = events_of(events, "boss.defeated")
    boss = next((e["gt"] for e in bosses if charge is not None and e["gt"] >= charge), None)
    complete = when(events, "stage.complete", scene=scene)
    death = when(events, "character.death", player=True)
    end = death if death is not None else complete
    cleared = bool(next_scene and scene and death is None and None not in (charge, charged, boss, complete)
                   and start <= charge <= boss <= complete and charge <= charged <= complete)
    flags = set()
    goals = events_of(events, "autopilot.goal")
    if death is not None:
        flags.add("death during charge" if charge is not None and death >= charge else "death before charge")
        active = [g["data"]["goal"] for g in goals if g["gt"] <= death]
        if active and active[-1] == "Retreat":
            flags.add("death during retreat")
    if events_of(events, "autopilot.stuck"):
        flags.add("movement stalled")
    falls = events_of(events, "autopilot.fall")
    if any(f["data"].get("sawEdge") for f in falls):
        flags.add("fall after edge warning")
    impacts = events_of(events, "damage.player", attacker=None)
    if any(0 < hit["gt"] - fall["gt"] < 6 and hit["data"].get("fraction", 0) >= .2
           for fall in falls for hit in impacts):
        flags.add("large hit after fall")
    if (seconds(charged, charge) or 0) >= 120:
        flags.add("charge took at least 120s")
    samples = [e for e in events_of(events, "autopilot.where") if 0 < e["data"].get("charge", 0) < 1]
    if any(a["data"]["charge"] == b["data"]["charge"] and b["gt"] - a["gt"] >= 15
           for a, b in zip(samples, samples[2:])):
        flags.add("charge stopped advancing")
    for e in events_of(events, "autopilot.reward"):
        if e["data"].get("why") != "pickup":
            flags.add("unconfirmed chest reward")
    for i in range(6, len(goals)):
        if goals[i]["gt"] - goals[i-6]["gt"] <= 3 and len({g["data"]["goal"] for g in goals[i-6:i+1]}) == 2:
            flags.add("rapid goal switching")
    fight = 0
    if charge is not None:
        for i, e in enumerate(goals):
            if e["gt"] >= charge:
                break
            if e["data"].get("goal") == "Fight":
                until = goals[i+1]["gt"] if i+1 < len(goals) else charge
                fight += max(0, min(until, charge) - e["gt"])
    samples = events_of(events, "autopilot.combat")
    target = visible = 0
    if samples and end is not None:
        for i, e in enumerate(samples):
            until = samples[i+1]["gt"] if i+1 < len(samples) else end
            dt = max(0, min(until, charged if charged is not None else end) - e["gt"])
            if e["data"].get("bossVisible"):
                visible += dt
                if e["data"].get("bossTarget"):
                    target += dt
        if visible >= 20 and target < visible / 2:
            flags.add("boss seldom targeted")
    deaths = events_of(events, "character.death", player=True)
    return dict(scene=scene, cleared=cleared, died=death is not None, duration=seconds(end, start),
                fight_before_charge=round(fight, 1) if charge is not None else None,
                killer=deaths[0]["data"].get("killer") if deaths else None,
                to_charge=seconds(charge, start), charge=seconds(charged, charge), boss=seconds(boss, charge),
                boss_visible=round(visible, 1) if samples else None, boss_target=round(target, 1) if samples else None,
                pickups=len(events_of(events, "item.pickup", player=True)), falls=len(falls), flags=sorted(flags))


def measure(case, rs):
    """Missing or unreliable evidence is incomplete, never a win or a player loss."""
    row = dict(case, result=rs.get("set_id"), status="incomplete", stages_requested=case["stages"], stages=[])
    if not rs.get("variants") or rs.get("held") or rs.get("ended_early") or rs.get("comparable") is False:
        return row
    v = rs["variants"][0]
    m = v.get("manifest") or {}
    game = m.get("game") or {}
    build = (v.get("build") or {}).get("runpilot") or {}
    row.update(game=game.get("buildId"), plugin=build.get("RunPilot.dll"), core=build.get("RunPilot.Core.dll"))
    checks = (rs.get("rows") or {}).get("default") or []
    passed = {c["kind"] for c in checks if c.get("status") == "PASS"}
    expected = dict(seed=case["seed"], runSeedRead=case["seed"], survivor=case["survivor"], stage=case["scene"],
                    difficulty="Easy", level="L0", god="off", pod=False)
    if (v.get("pending") or v.get("error") or v.get("events_dropped") != 0 or not SAFETY <= passed
            or not all((row["game"], row["plugin"], row["core"])) or not m.get("applied")
            or not all(a.get("ok") for a in m["applied"]) or any(m.get(k) != x for k, x in expected.items())):
        return row
    events = v.get("events") or []
    if (not events_of(events, "input.owner", owner="Autopilot") or events_of(events, "teleporter.filled")
            or len(events_of(events, "autopilot.begin")) != 1
            or not events_of(events, "autopilot.begin", speed=case["speed"], charge="full", loot="full",
                             until={"stage": case["stages"] + 1})):
        return row
    starts = [i for i, e in enumerate(events) if e["kind"] == "stage.start"]
    if not starts or events[starts[0]]["data"].get("scene") != case["scene"]:
        return row
    for i, a in enumerate(starts[:case["stages"]]):
        entered = i+1 < len(starts)
        chunk = events[a:starts[i+1] if entered else len(events)]
        timed = [e for e in chunk if isinstance(e.get("gt"), (float, int)) and math.isfinite(e["gt"])]
        if not timed or timed[0] is not chunk[0]:
            return row
        row["stages"].append(stage(timed, entered))
    verdict = (rs.get("verdicts") or {}).get("default")
    if (len(starts) == case["stages"] + 1 and len(row["stages"]) == case["stages"] and all(s["cleared"] for s in row["stages"])
            and not events_of(events, "run.gameover") and verdict == "PASS"):
        row["status"] = "pass"
    elif (verdict == "FAIL" and events_of(events, "run.gameover") and row["stages"][-1]["died"]
          and all(s["cleared"] for s in row["stages"][:-1])):
        row["status"] = "loss"
    return row


def findings(rows):
    counts = Counter()
    for row in rows:
        if row["status"] != "incomplete":
            counts.update({flag for s in row["stages"] for flag in s["flags"]})
    return counts


def mixed(rows):
    return len({(r["game"], r["plugin"], r["core"]) for r in rows if r["status"] != "incomplete"}) > 1


def dashboard(rows, total, stopped):
    def cell(value):
        return escape(str(value if value is not None else "—"))

    def table(labels, data):
        head = "".join("<th>%s</th>" % cell(x) for x in labels)
        body = "".join("<tr>" + "".join("<td>%s</td>" % cell(x) for x in row) + "</tr>" for row in data)
        return '<div><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, body)

    counts = Counter(r["status"] for r in rows)
    scored = [r for r in rows if r["status"] != "incomplete"]
    clears = sum(r["stages"][0]["cleared"] for r in scored)
    title = "%d of %d requested trials passed" % (counts["pass"], total)
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">',
             "<title>RunPilot benchmark</title><style>body{font:16px/1.5 system-ui;color:#173e40;background:#f5faf9;"
             "max-width:1040px;margin:3em auto;padding:0 1em}section{background:white;border-radius:12px;padding:1em;"
             "margin:1em 0}div{overflow:auto}table{width:100%;border-collapse:collapse}td,th{padding:8px;"
             "border-bottom:1px solid #dbe7e5;text-align:left}th{background:#d8f5eb}small{overflow-wrap:anywhere}"
             "summary{cursor:pointer;padding:.75em .4em}summary:hover{background:#ecf6f4}"
             "details{border-bottom:1px solid #dde6e5}details[open]{padding-bottom:1em}"
             ".loss{color:#933515}.pass{color:#05614a}.incomplete{color:#715400}"
             "h1,h2{line-height:1.15;letter-spacing:-.03em}small{color:#395453}meter{width:100%;height:1.3em}"
             "body{font-variant-numeric:tabular-nums}section{box-shadow:0 1px 6px #143f3610}"
             "</style><body><b>RunPilot · Autopilot benchmark</b><h1>" + title + "</h1>",
             '<meter value="%d" min="0" max="%d" aria-label="Full passes"></meter>' % (counts["pass"], total),
             "<p><b>%d of %d scored trials cleared stage one.</b> Easy · full loot · full charge</p>" % (clears, len(scored)),
             "<p>%d gameplay losses · %d incomplete · %d outstanding · %s</p>" %
             (counts["loss"], counts["incomplete"], total-len(rows), cell(stopped or ("finished" if len(rows)==total else "running")))]
    if mixed(rows):
        parts.append("<strong>Builds changed during this benchmark. Treat the combined scores as inconclusive.</strong>")
    parts.append("<section><h2>By survivor</h2>")
    stats = []
    for name in sorted({r["survivor"] for r in rows}):
        group = [r for r in rows if r["survivor"] == name and r["status"] != "incomplete"]
        times = [r["stages"][0]["duration"] for r in group if r["stages"][0]["cleared"]]
        stats.append([name, len(group), len(times), sum(r["status"]=="pass" for r in group),
                      round(median(times), 1) if times else None])
    parts.append(table(["Survivor", "Scored", "Stage 1 clears", "Full passes", "Median first clear (s)"], stats))
    parts.append("<h2>By starting map</h2>")
    by_map = []
    for name in sorted({r["scene"] for r in scored}):
        group = [r for r in scored if r["scene"] == name]
        by_map.append([name, len(group), sum(r["stages"][0]["cleared"] for r in group),
                       sum(r["status"] == "pass" for r in group)])
    parts.append(table(["Scene", "Scored", "Stage 1 clears", "Full passes"], by_map))
    parts.append("</section><section><h2>Patterns to investigate</h2>")
    flags = findings(rows)
    parts.append(table(["Observation", "Trials"], sorted(flags.items(), key=lambda pair: (-pair[1], pair[0])))
                 if flags else "<p>No flags in scored trials.</p>")
    parts.append("<p>Repeated flags have local issue drafts. No issues were posted.</p></section>"
                 "<section><h2>Trials</h2><p>Times are game seconds. Boss time overlaps charging. "
                 "Boss target time estimates selection while visible, not damage dealt.</p>")
    for i, r in enumerate(rows, 1):
        parts.append('<details><summary class="%s">%d · <b>%s</b> · %s · seed %d · %dx · %d stage(s) · %s</summary>' %
                     (cell(r["status"]), i, cell(r["status"]).upper(), cell(r["survivor"]), r["seed"], r["speed"],
                      r["stages_requested"], cell(r["scene"])))
        parts.append(table(["Scene", "Cleared", "Time", "To charge", "Fight before charge", "Charge", "Boss", "Target / visible", "Items", "Killer", "Flags"],
                           [[s["scene"], s["cleared"], s["duration"], s["to_charge"], s["fight_before_charge"], s["charge"], s["boss"],
                             ("%s / %s" % (s["boss_target"], s["boss_visible"])) if s["boss_target"] is not None else None,
                             s["pickups"], s["killer"], ", ".join(s["flags"])] for s in r["stages"]]))
        parts.append("<small>Lab result %s · game %s · plugin %s · core %s</small></details>" %
                     tuple(cell(r.get(k)) for k in ("result", "game", "plugin", "core")))
    return "\n".join(parts) + "</section></body></html>"


def write(dest, cases, rows, stopped, clean):
    """Only the fixed, cleaned evidence fields leave the runner. Drafts are local text."""
    def safe(value):
        if isinstance(value, list):
            return [safe(v) for v in value]
        if isinstance(value, dict):
            return {k: safe(v) for k, v in value.items()}
        return clean(value) if isinstance(value, str) else value

    data = safe(rows)
    jsonio.write_atomic(dest / "results.json", dict(trials=data, requested=len(cases), stopped=stopped, mixed_builds=mixed(data)))
    (dest / "index.html").write_text(dashboard(data, len(cases), stopped), encoding="utf-8")
    for flag, count in findings(data).items():
        if count < 2:
            continue
        lines = ["# Autopilot — " + flag, "", "Seen in %d scored trials." % count, "",
                 "Replay with the saved benchmark plan. Use Easy, L0, full loot and full charge.", "",
                 "## Cases", ""]
        for i, r in enumerate(data, 1):
            if r["status"] == "incomplete":
                continue
            for n, s in enumerate(r["stages"], 1):
                if flag in s["flags"]:
                    lines.append("- Trial %d, %s, seed %s, start %s, %dx, stage %d (%s), result %s" %
                                 (i, r["survivor"], r["seed"], r["scene"], r["speed"], n, s["scene"], r["result"]))
                    lines.append("  - Game %s, plugin %s, core %s. Stage time %s s, charge %s s, falls %d, killer %s." %
                                 (r["game"], r["plugin"][:10], r["core"][:10], s["duration"],
                                  s["charge"] if s["charge"] is not None else "unconfirmed", s["falls"], s["killer"] or "none recorded"))
                    lines.append("  - `rp benchmark --seed %d --survivors %s --maps %s --stages %d --speed %d`" %
                                 (r["seed"], r["survivor"], r["scene"], r["stages_requested"], r["speed"]))
        path = dest / ("draft-" + flag.replace(" ", "-") + ".md")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
