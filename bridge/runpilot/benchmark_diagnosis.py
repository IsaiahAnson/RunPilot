"""Trace-backed follow-up suggestions. No model calls, network access or automatic issue edits."""
import math


def number(n):
    return type(n) in (int, float) and math.isfinite(n) and n >= 0


WARNINGS = ("Nova", "Laser")


def warning_windows(events, charge, charged, end, death):
    """Describe sampled telegraphs. A warning is neither a hit nor proof of shelter."""
    if charge is None or end is None:
        return []
    windows = []
    covering = False
    previous = None
    # Combat samples are heartbeats. Require a change before another sample
    # of the same warning, and keep its five-second windows disjoint.
    last = {}
    for i, e in enumerate(events):
        t, d = e["gt"], e["data"]
        if t > end or (charged is not None and t >= charged):
            break
        if e["kind"] == "autopilot.cover":
            covering = d.get("seeking") is True
        if e["kind"] != "autopilot.combat" or t < charge:
            continue
        kind = d.get("danger")
        if kind == previous:
            continue
        previous = kind
        if kind not in WARNINGS or (kind in last and t <= last[kind] + 5):
            continue
        last[kind] = t
        requested = covering
        samples = []
        for j in range(i + 1, len(events)):
            entry = events[j]
            dt = entry["gt"] - t
            if dt > 5 or entry["gt"] > end:
                break
            if entry["kind"] == "autopilot.cover" and entry["data"].get("seeking") is True:
                requested = True
            # Skip the first bucket, which can include damage from before the warning.
            if entry["kind"] == "damage.summary" and 1 < dt <= 4:
                samples.append(entry["data"])

        def total(key):
            if samples and all(number(s.get(key)) for s in samples):
                return round(sum(s[key] for s in samples), 2)

        survived = False if death is not None and death <= t + 5 else True if end >= t + 5 else None
        boss = d.get("bossHp") if d.get("bossVisible") is True else None
        windows.append(dict(kind=kind, at_s=round(t - events[0]["gt"], 2),
                            hp=d.get("hp") if number(d.get("hp")) else None,
                            boss_hp=boss if number(boss) else None, cover_requested=requested,
                            samples=len(samples), boss_damage=total("bossDealt"), taken=total("taken"),
                            survived_5s=survived))
    return windows


def nova_plans(plans, routes):
    """An old or partial record is unknown. An empty recorded list is evidence."""
    if not isinstance(plans, list) or len(plans) != routes:
        return None
    result = []
    for plan in plans:
        if not isinstance(plan, dict) or not {"metres", "samples", "arrivalS", "blockedS"} <= plan.keys():
            return None
        metres, samples = plan["metres"], plan["samples"]
        times = (plan["arrivalS"], plan["blockedS"])
        if type(metres) is not int or metres not in (4, 7, 10) or type(samples) is not int or samples < 0:
            return None
        if any(t is not None and (not samples or not number(t) or t > 1.2) for t in times):
            return None
        result.append(dict(metres=metres, samples=samples, arrivalS=times[0], blockedS=times[1]))
    return result


def nova_impacts(events, goals, end):
    """Detonations can be lethal or unseen. Keep them independent of sampled warning windows."""
    impacts = []
    for e in events:
        if e["kind"] != "autopilot.novaImpact":
            continue
        t, d = e["gt"], e["data"]

        def count(key):
            n = d.get(key)
            return n if type(n) is int and n >= 0 else None

        def value(key):
            n = d.get(key)
            return n if number(n) else None

        def flag(key):
            v = d.get(key)
            return v if type(v) is bool else None

        # Time spent in the same Retreat goal after detonation, bounded by death or stage end.
        goal = next((g["data"].get("goal") for g in reversed(goals) if g["gt"] <= t), None)
        retreat = None
        if goal == "Retreat":
            stop = next((g["gt"] for g in goals if g["gt"] > t and g["data"].get("goal") != goal), end)
            if stop is not None:
                retreat = round(stop - t, 2)
        elif goal:
            retreat = 0

        tracked = flag("tracked")
        searches = count("searches") if tracked else None
        routes = count("routes")
        if searches is None or routes is None or routes > searches:
            routes = None
        # A charge can be tracked without a visible warning, and old
        # recordings have no terrain survey. Keep missing data distinct from zero.
        keys = ("probes", "probeCells", "passing", "shelterCells", "shortCells",
                "tenCells", "withinWalk", "beforeImpact", "unknownSpeed")
        coverage = {key: count(key) for key in keys}
        if (searches is None or None in coverage.values() or
                not (coverage["probeCells"] <= coverage["probes"] and
                     coverage["beforeImpact"] <= coverage["withinWalk"] <= coverage["shelterCells"] <=
                     coverage["passing"] <= coverage["probes"] and
                     max(coverage["shortCells"], coverage["tenCells"]) <= coverage["shelterCells"] <=
                     coverage["shortCells"] + coverage["tenCells"] <= coverage["passing"] and
                     coverage["unknownSpeed"] <= coverage["passing"])):
            coverage = None
        # This Vagrant only, from first sight to the start of detonation.
        # No sighting or an older build cannot establish zero outgoing damage.
        contact = None
        lead = value("leadS") if tracked else None
        primary, outgoing, amount = flag("primaryRequested"), count("outgoingReports"), value("outgoingDamage")
        if (lead is not None and primary is not None and outgoing is not None and amount is not None
                and (outgoing or amount == 0)):
            contact = dict(primary=primary, reports=outgoing, damage=amount)
        blasts, reports = count("blasts"), count("reports")
        impacts.append(dict(at_s=round(t - events[0]["gt"], 2), distance=value("distance"), radius=value("radius"),
                            core_blocked=flag("coreBlocked"), surface_blocked=flag("surfaceBlocked"),
                            planned_blocked=flag("plannedBlocked"), tracked=tracked,
                            lead_s=lead, contact=contact, searches=searches,
                            routes=routes, plans=nova_plans(d.get("plans"), routes),
                            coverage=coverage, blasts=blasts, hit=flag("hit") if blasts == 1 else None, reports=reports,
                            damage=value("damage") if reports else None, retreat_s=retreat))
    return impacts


def boss_search(events, charge, charged):
    """Count requests separately from later visibility. A search can stop
    before sight returns, and several requests can precede one sighting."""
    full = defeated = first = sight = None
    attempts = returns = 0
    pending = observed = False
    for e in events:
        t, d = e["gt"], e["data"]
        if charge is None or (charged is not None and t > charged):
            break
        if t < charge:
            continue
        kind = e["kind"]
        if kind == "boss.defeated":
            defeated = t
            break
        if t == charged:
            continue
        if kind == "autopilot.where" and full is None and number(d.get("charge")) and d["charge"] == 1:
            full = t
        # Search requests require a full meter in the game. The ten-second
        # position samples can miss the entire search. Boss: the walk along the route to it (issue 120).
        if kind == "autopilot.search" and d.get("point") in ("Center", "LastSight", "Boss"):
            attempts += 1
            pending = True
            if first is None:
                first = t
        if kind == "autopilot.combat" and pending and type(d.get("bossVisible")) is bool:
            observed = True
            if d["bossVisible"]:
                pending = False
                returns += 1
                if sight is None:
                    sight = t
    return dict(boss_searches=attempts or None, boss_reacquisitions=returns if observed else None,
                first_search_to_sight_s=round(sight - first, 2) if sight is not None else None,
                full_to_boss_s=round(defeated - full, 2) if full is not None and defeated is not None else None)


def switch_sample(window):
    samples = [e["data"] for e in window]

    def delta(key):
        values = [s.get(key) for s in samples]
        if all(type(x) is int and x >= 0 for x in values) and values == sorted(values):
            return values[-1] - values[0]
        return None

    visible = [s.get("visible") for s in samples]
    flips = None
    if all(type(x) is bool for x in visible):
        flips = sum(a != b for a, b in zip(visible, visible[1:]))
    positions = [s.get("pos") for s in samples]
    movement = net = None
    if all(isinstance(p, list) and len(p) == 3 and
           all(type(v) in (float, int) and math.isfinite(v) for v in p) for p in positions):
        movement = round(sum(math.dist(a, b) for a, b in zip(positions, positions[1:])), 2)
        net = round(math.dist(positions[0], positions[-1]), 2)
    return dict(start=round(window[0]["gt"], 2), end=round(window[-1]["gt"], 2), samples=len(window),
                goals=sorted({s["goal"] for s in samples}), movement_m=movement, net_m=net,
                visibility_changes=flips, aim_changes=delta("aimChanges"),
                walk_stops=delta("walkStops"), path_resets=delta("pathResets"))


def switch_bursts(goals):
    """Merge overlapping seven-sample windows with the same two goals."""
    intervals = []
    for end in range(6, len(goals)):
        start = end - 6
        if goals[end]["gt"] - goals[start]["gt"] > 3:
            continue
        pair = {e["data"]["goal"] for e in goals[start:end+1]}
        if len(pair) != 2:
            continue
        if intervals and intervals[-1][2] == pair and intervals[-1][1] >= start:
            start = intervals.pop()[0]
        intervals.append((start, end, pair))
    return [switch_sample(goals[start:end+1]) for start, end, _ in intervals]


def engagement(events, start, end):
    if start is None or end is None or end < start:
        return None, None, None
    firing = damage = hp = None
    held_since = None
    for e in events:
        t, d = e["gt"], e["data"]
        if not start <= t <= end:
            continue
        if e["kind"] == "autopilot.combat" and d.get("bossVisible") and number(d.get("bossHp")):
            hp = d["bossHp"]
        if e["kind"] == "damage.summary" and number(d.get("bossDealt")):
            damage = (damage or 0) + d["bossDealt"]
        if e["kind"] == "autopilot.bossFire" and type(d.get("held")) is bool:
            if firing is None:
                firing = 0
            if held_since is not None:
                firing += max(0, t - held_since)
            held_since = t if d["held"] else None
    if held_since is not None:
        firing += end - held_since
    return (round(firing, 2) if firing is not None else None,
            round(damage, 2) if damage is not None else None, hp)


def rewards(events):
    # Count every payment, even a window cut short by death. Require both
    # the expected item name and an intervening player pickup to match it.
    paid = matched = 0
    expected = None
    collected = False
    for e in events:
        k, d = e["kind"], e["data"]
        if k == "purchase" and d.get("player") and "chest" in str(d.get("object")).lower():
            paid += 1
            expected = d.get("reward")
            collected = False
        elif k == "item.pickup" and d.get("player") and expected and expected == d.get("item"):
            collected = True
        elif k == "autopilot.reward":
            # A new purchase can cause the *previous* reward to close in the same frame.
            if d.get("why") == "next purchase":
                continue
            if collected and expected and expected == d.get("expected") and d.get("why") == "pickup":
                matched += 1
            expected = None
            collected = False
    return paid, matched


def explain(events, stage_number, charge, charged, end, death, flags):
    """Limit advice to the observed stage, and stop at death even if the run keeps logging."""
    before = [e for e in events if end is None or e["gt"] <= end]
    goals = [e for e in before if e["kind"] == "autopilot.goal"]
    last = goals[-1]["data"].get("goal") if goals else None
    retreat = round(end - goals[-1]["gt"], 1) if last == "Retreat" and end is not None else None
    recent = death is not None and any(e["kind"] == "autopilot.fall" and 0 <= death-e["gt"] <= 6 for e in before)
    cover = sum(e["kind"] == "autopilot.cover" and e["data"].get("seeking") is True for e in before)
    fire, damage, hp = engagement(before, charge, charged if charged is not None else end)
    paid, matched = rewards(before)
    suggestions = {}

    if "no progress timeout" in flags:
        full = next((e["gt"] for e in before if e["kind"] == "autopilot.where" and charge is not None and
                     e["gt"] >= charge and e["data"].get("charge") == 1), None)
        # At a full meter it fights outside the zone too, so the last goal can be Fight (#120). A boss it saw and
        # couldn't beat is another matter: the rows since the meter was full have to end with 10 s out of sight.
        since = row = None
        for e in before:
            if e["kind"] == "autopilot.combat" and full is not None and e["gt"] >= full:
                row = e["gt"]
                if e["data"].get("bossVisible") is not False:
                    since = None
                elif since is None:
                    since = row
        unseen = last == "HoldZone" or (last == "Fight" and since is not None and row-since >= 10)
        if (unseen and full is not None and charged is None and
                not any(e["kind"] == "boss.defeated" and e["gt"] >= charge for e in before)):
            suggestions[120] = "The meter read full without a boss defeat. Check the last sighting and position."
    if recent or "fall after edge warning" in flags or "large hit after fall" in flags:
        suggestions[106] = "Review the fall against the commanded direction, velocity and preceding hits."
    if retreat is not None and death is not None:
        suggestions[110] = "Check the retreat destination, incoming hits and whether cover was reached."
    bursts = switch_bursts(goals)
    if bursts:
        flags.add("rapid goal switching")
    for burst in bursts:
        if burst["goals"] == ["HoldZone", "Retreat"]:
            suggestions[110] = "Inspect repeated retreat and zone changes against health and visibility."
        elif "Fight" in burst["goals"]:
            suggestions[123] = "Compare position changes, visibility, aim and path resets before adjusting priorities."
    if "boss seldom targeted" in flags:
        suggestions[111] = "Compare visible boss time, nearby threats, primary fire and boss damage."
    if charge is not None and any(g["gt"] <= charge and g["data"].get("goal") == "StartTeleporter" and
                                  g["data"].get("noGear") and number(g["data"].get("level")) and
                                  g["data"]["level"] < 3 for g in goals):
        suggestions[107] = "Check the preparation deadline and the last available chest route."
    if "unconfirmed chest reward" in flags or paid > sum(e["kind"] == "autopilot.reward" for e in before):
        suggestions[109] = "Check delayed drops, path availability and interrupted pickups."
    slow = "charge took at least 120s" in flags
    flat = "charge stopped advancing" in flags
    # The game can report a full meter long before the boss dies. A late
    # charged event alone does not show the pilot left the radius (#108).
    waiting = (slow and charged is not None and charge is not None and
               any(e["kind"] == "autopilot.where" and e["data"].get("charge") == 1
                   and charge <= e["gt"] < charge + 120 for e in before) and
               any(e["kind"] == "boss.defeated" and abs(charged - e["gt"]) <= 1 for e in before))
    if stage_number == 2 and (flat or slow):
        suggestions[49] = "Compare zone exits and return paths with boss defeat time."
    elif stage_number == 1 and (flat or (slow and not waiting)):
        suggestions[108] = "Check the return path and the time spent outside the charging radius."
    advice = " ".join(suggestions.values())
    if waiting:
        advice = (advice + " The meter read full before the boss fell. Check engagement time.").strip()
    if not advice and "no progress timeout" in flags:
        advice = "Check the last goal and progress samples before the in-game timeout."
    if not advice and death is not None:
        advice = "Inspect the damage and movement before death. The trace does not isolate a cause."
    return dict(switch_bursts=bursts, last_goal=last, final_retreat_s=retreat, fall_near_death=recent, cover_attempts=cover,
                boss_fire_s=fire, boss_damage=damage, last_boss_hp=hp, paid_chests=paid,
                matched_rewards=matched, issues=list(suggestions), follow_up=advice,
                warnings=warning_windows(before, charge, charged, end, death),
                nova_impacts=nova_impacts(before, goals, end), **boss_search(before, charge, charged))
