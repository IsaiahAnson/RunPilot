"""Trace-backed follow-up suggestions. No model calls, network access or automatic issue edits."""
import math


def number(n):
    return type(n) in (int, float) and math.isfinite(n) and n >= 0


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


def activation(events, charge):
    if charge is None:
        return None
    taps = [e["data"] for e in events if e["kind"] == "autopilot.activate" and e["gt"] <= charge]
    if not taps:
        return None
    tap = taps[-1]
    if type(tap.get("noGear")) is bool and all(number(tap.get(k)) for k in ("hp", "level", "bought")):
        return {k: tap[k] for k in ("hp", "level", "noGear", "bought")}
    return None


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
        if k == "purchase" and d.get("player") and (
                "chest" in str(d.get("object")).lower() or d.get("object") == "MultiShopTerminal"):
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
        if (last == "HoldZone" and charge is not None and charged is None and
                any(e["kind"] == "autopilot.where" and e["gt"] >= charge and e["data"].get("charge") == 1
                    for e in before) and not any(e["kind"] == "boss.defeated" and e["gt"] >= charge for e in before)):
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
    return dict(activation=activation(before, charge), switch_bursts=bursts, last_goal=last, final_retreat_s=retreat, fall_near_death=recent, cover_attempts=cover,
                boss_fire_s=fire, boss_damage=damage, last_boss_hp=hp, paid_chests=paid,
                matched_rewards=matched, issues=list(suggestions), follow_up=advice)
