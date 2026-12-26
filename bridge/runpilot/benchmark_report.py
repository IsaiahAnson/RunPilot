"""Measure benchmark results from the game evidence, keeping identifiers and logs out of drafts."""
from collections import Counter
import csv
from dataclasses import asdict
from html import escape
import math
from statistics import median

from . import benchmark_diagnosis, benchmark_fights, jsonio

SAFETY = {"saves_unchanged", "single_player", "pc_untouched"}


def events_of(events, kind, **match):
    return [e for e in events if e["kind"] == kind and
            all(e["data"].get(k) == v for k, v in match.items())]


class _StageEvents:
    """Index one stage in trace order. Mixed-kind analyses still use the ordered trace."""

    def __init__(self, events):
        self.ordered = events
        self.by_kind = {}
        for event in events:
            self.by_kind.setdefault(event["kind"], []).append(event)

    def of(self, kind, **match):
        rows = self.by_kind.get(kind, ())
        if not match:
            return rows
        return [e for e in rows if all(e["data"].get(k) == v for k, v in match.items())]

    def when(self, kind, **match):
        found = self.of(kind, **match)
        return found[0].get("gt") if found else None

    def through(self, kind, end):
        return [e for e in self.of(kind) if end is None or e["gt"] <= end]


def seconds(end, start):
    if end is not None and start is not None and end >= start:
        return round(end - start, 1)


def diagnostics(index, flags):
    # Breadcrumbs are about ten game seconds apart. Report observed spans, never extrapolate time in the zone.
    samples = [e for e in index.of("autopilot.where") if 0 < e["data"].get("charge", 0) < 1]
    zones = [e["data"]["zone"] for e in samples if "zone" in e["data"]]
    longest = None
    anchor = None
    for e in samples:
        if anchor is None or anchor["data"]["charge"] != e["data"]["charge"]:
            anchor = e
        elif e["gt"] >= anchor["gt"]:
            longest = max(longest or 0, e["gt"] - anchor["gt"])
    if longest is not None and longest >= 15:
        flags.add("charge stopped advancing")
    windows = index.of("autopilot.reward")
    pickups = [e["data"].get("seconds") for e in windows if e["data"].get("why") == "pickup"]
    if len(pickups) < len(windows):
        flags.add("unconfirmed chest reward")
    delays = [x for x in pickups if isinstance(x, (int, float)) and math.isfinite(x) and x >= 0]
    return dict(longest_charge_stall_s=round(longest, 1) if longest is not None else None,
                zone_samples=len(zones), outside_samples=sum(z > 1 for z in zones),
                reward_windows=len(windows), rewards_picked_up=len(pickups),
                reward_median_s=round(median(delays), 2) if delays else None)


def styles(index):
    """Keep observed transitions only. Older archives have no evidence of equipped reach."""
    history = []
    for event in index.of("autopilot.style"):
        info = event["data"]
        fields = ("style", "band", "source", "secondary", "special", "utility")
        if not all(isinstance(info.get(k), str) for k in fields):
            continue
        if not all(type(info.get(k)) in (int, float) for k in ("near", "far")) or not 0 < info["near"] < info["far"] <= 60:
            continue
        sample = {k: info[k] for k in (*fields, "near", "far")}
        if not history or history[-1] != sample:
            history.append(sample)
    return history


def preferred(sample):
    return "%s %g–%g m" % (sample["band"], sample["near"], sample["far"])


def stage(events, next_scene, stage_number=1, from_charge=False):
    """A charge and boss fight overlap. Never infer success from a rounded meter reading."""
    index = _StageEvents(events)
    start = events[0]["gt"]
    scene = events[0]["data"].get("scene")
    charge = index.when("teleporter.state", state="charging")
    if from_charge:         # a trial that starts at the boss fight had its clock set, not played, up to here
        start = charge
    charged = index.when("teleporter.state", state="charged")
    bosses = index.of("boss.defeated")
    boss = next((e["gt"] for e in bosses if charge is not None and e["gt"] >= charge), None)
    complete = index.when("stage.complete", scene=scene)
    death = index.when("character.death", player=True)
    timeout = index.when("autopilot.hopeless")
    end = death if death is not None else complete if complete is not None else timeout
    cleared = bool(next_scene and scene and death is None and None not in (charge, charged, boss, complete)
                   and start <= charge <= boss <= complete and charge <= charged <= complete)
    flags = set()
    if timeout is not None:
        flags.add("no progress timeout")
    goals = index.of("autopilot.goal")
    if death is not None:
        flags.add("death during charge" if charge is not None and death >= charge else "death before charge")
        active = [g["data"]["goal"] for g in goals if g["gt"] <= death]
        if active and active[-1] == "Retreat":
            flags.add("death during retreat")
    if index.of("autopilot.stuck"):
        flags.add("movement stalled")
    falls = index.of("autopilot.fall")
    if any(f["data"].get("sawEdge") for f in falls):
        flags.add("fall after edge warning")
    impacts = index.of("damage.player", attacker=None)
    if any(0 < hit["gt"] - fall["gt"] < 6 and hit["data"].get("fraction", 0) >= .2
           for fall in falls for hit in impacts):
        flags.add("large hit after fall")
    if (seconds(charged, charge) or 0) >= 120:
        flags.add("charge took at least 120s")
    details = diagnostics(index, flags)
    fight = 0
    if charge is not None:
        for i, e in enumerate(goals):
            if e["gt"] >= charge:
                break
            if e["data"].get("goal") == "Fight":
                until = goals[i+1]["gt"] if i+1 < len(goals) else charge
                fight += max(0, min(until, charge) - e["gt"])
    samples = index.of("autopilot.combat")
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
    deaths = index.of("character.death", player=True)
    details.update(benchmark_diagnosis.explain(index, stage_number, start, charge, charged, end, death, flags))
    return dict(scene=scene, cleared=cleared, died=death is not None, duration=seconds(end, start), styles=styles(index),
                fight_before_charge=round(fight, 1) if charge is not None and not from_charge else None,
                killer=deaths[0]["data"].get("killer") if deaths else None,
                to_charge=None if from_charge else seconds(charge, start),
                charge=seconds(charged, charge), boss=seconds(boss, charge),
                boss_visible=round(visible, 1) if samples else None, boss_target=round(target, 1) if samples else None,
                pickups=len(index.of("item.pickup", player=True)), falls=len(falls), flags=sorted(flags), **details)


def confirmed_stall(variant, events, starts, requested, from_charge=False):
    """The in-game progress guard ended play. Generic timeouts remain incomplete."""
    stalled = events_of(events, "autopilot.hopeless")
    if len(stalled) != 1 or not 1 <= len(starts) <= requested or variant.get("exit") != {"reason": "quit-requested", "code": 0}:
        return False
    if events_of(events, "run.gameover") or events_of(events, "character.death", player=True):
        return False
    current = events[starts[-1]:]
    if stalled[0] not in current or events_of(current, "stage.complete"):
        return False
    # A fight's clock is set far ahead, so its five minutes count from where the pilot took over.
    start = _StageEvents(current).when("autopilot.begin") if from_charge else current[0].get("gt")
    stamp = stalled[0].get("gt")
    if not all(benchmark_diagnosis.number(x) for x in (stamp, start)) or stamp-start < 300:
        return False
    why = ("nothing moved forward for 300 game seconds: no chest, item, level, boss or charge, "
           "and no shorter way to the teleporter")
    data = stalled[0]["data"]
    goal = data.get("goal")
    expected = ("phase play step 3 (autopilot): autopilot.start failed: timeout (504): "
                "the round got nowhere any more (%s on stage %d): %s" % (goal, len(starts), why))
    return bool(goal and data.get("stage") == len(starts) and data.get("why") == why and variant.get("error") == expected)


def session_timing(variant):
    """Only measured wall times. A new process and a new run are different events."""
    game, times = variant.get("game"), variant.get("times")
    slot = game.get("nth") if isinstance(game, dict) else None
    if type(slot) is not int or slot < 1:
        return None

    def elapsed(key):
        value = times.get(key) if isinstance(times, dict) else None
        if type(value) in (int, float) and 0 <= value < math.inf:
            return value

    return dict(slot=slot, after_loss=slot > 1 and game.get("afterLoss") is True,
                launch_s=elapsed("launch") if slot == 1 else None, start_s=elapsed("start"), return_s=elapsed("back"))


def session_summary(rows):
    sessions = [r["session"] for r in rows if r.get("session")]
    if not sessions:
        return ""

    reused = [s for s in sessions if s["slot"] > 1]
    loss = [s for s in reused if s["after_loss"]]
    stats = []
    for name, group in (("Cold launches", [s for s in sessions if s["slot"] == 1]),
                        ("Same game", reused), ("After loss", loss)):
        if group:
            starts = [s["start_s"] for s in group if s["start_s"] is not None]
            stats.append([name, len(group), round(median(starts), 2) if starts else None])
    durations = []
    for name, key in (("Launch to title", "launch_s"), ("Return attempt", "return_s")):
        values = [s[key] for s in sessions if s[key] is not None]
        if values:
            durations.append([name, len(values), round(median(values), 2)])
    return ("<section><h2>Game starts (wall seconds)</h2>"
            + table(["Start", "Trials", "Median title to play"], stats)
            + (table(["Transition", "Samples", "Median seconds"], durations) if durations else "")
            + "<small>After loss is a subset of same-game starts. Medians use recorded times only. "
              "Return attempts include failed resets and belong to the preceding trial.</small></section>")


def measure(case, rs):
    """Missing or unreliable evidence is incomplete, never a win or a player loss."""
    row = dict(case, result=rs.get("set_id"), status="incomplete", stages_requested=case["stages"], stages=[])
    if (not isinstance(row["result"], str) or not row["result"] or len(rs.get("variants") or []) != 1
            or rs.get("held") or rs.get("ended_early") or rs.get("comparable") is False):
        return row
    v = rs["variants"][0]
    session = session_timing(v)
    if session:
        row["session"] = session
    m = v.get("manifest") or {}
    game = m.get("game") or {}
    build = (v.get("build") or {}).get("runpilot") or {}
    row.update(game=game.get("buildId"), plugin=build.get("RunPilot.dll"), core=build.get("RunPilot.Core.dll"))
    checks = (rs.get("rows") or {}).get("default") or []
    passed = {c["kind"] for c in checks if c.get("status") == "PASS"}
    expected = dict(seed=case["seed"], runSeedRead=case["seed"], survivor=case["survivor"], stage=case["scene"],
                    difficulty="Easy", level="L0", god="off", pod=False)
    if (v.get("pending") or v.get("events_dropped") != 0 or not SAFETY <= passed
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
    fight = "fight" in case
    if fight and not benchmark_fights.confirmed(case, v, events, starts):
        return row
    stall = confirmed_stall(v, events, starts, case["stages"], from_charge=fight)
    if (v.get("error") or events_of(events, "autopilot.hopeless")) and not stall:
        return row
    first = case["stages"] - 1 if fight else 0          # the stages before a fight are only the way to it
    for i, a in list(enumerate(starts[:case["stages"]]))[first:]:
        entered = i+1 < len(starts)
        chunk = events[a:starts[i+1] if entered else len(events)]
        timed = [e for e in chunk if isinstance(e.get("gt"), (float, int)) and math.isfinite(e["gt"])]
        if not timed or timed[0] is not chunk[0]:
            return row
        row["stages"].append(stage(timed, entered, stage_number=i+1, from_charge=fight))
    # Old benchmark plans did not ask for skill evidence. For new ones a missing
    # or malformed observation is an instrumentation failure even if the player died.
    if any(c.get("name") == "event: autopilot.style" for c in checks) and not row["stages"][0]["styles"]:
        return row
    verdict = (rs.get("verdicts") or {}).get("default")
    if (len(starts) == case["stages"] + 1 and len(row["stages"]) == case["stages"] - first
            and all(s["cleared"] for s in row["stages"])
            and not events_of(events, "run.gameover") and verdict == "PASS"):
        row["status"] = "pass"
    elif (verdict == "FAIL" and (stall or (events_of(events, "run.gameover") and row["stages"][-1]["died"]))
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


def scorecard(rows):
    """Only the complete, same-build ten-seed comparison gets milestone totals."""
    from .benchmark import DEFAULT_BODIES
    if len(rows) != 30 or any(r["status"] not in ("pass", "loss") or r["speed"] != 1
                              or r["stages_requested"] != 2 or "fight" in r for r in rows):
        return None
    if mixed(rows) or len({r["result"] for r in rows}) != len(rows):
        return None
    openings = {(r["seed"], r["scene"]) for r in rows}
    if len(openings) != 10 or len({r["seed"] for r in rows}) != 10:
        return None
    if {(r["seed"], r["survivor"]) for r in rows} != {(seed, b) for seed, _ in openings for b in DEFAULT_BODIES}:
        return None
    streak = paid = matched = 0
    for row in rows:
        stages = row["stages"]
        duration = stages[1]["charge"] if len(stages) == 2 else None
        streak = streak + 1 if duration is not None and 0 < duration < 120 else 0
        paid += sum(s["paid_chests"] for s in stages)
        matched += sum(s["matched_rewards"] for s in stages)
    return dict(first=sum(r["stages"][0]["cleared"] for r in rows),
                both=sum(r["status"] == "pass" for r in rows),
                charge_streak=streak, paid=paid, matched=matched)


def arena(case):
    """The map of the first stage a trial's pilot plays, from its plan or its row."""
    return case["fight"]["scenes"][-1] if "fight" in case and case["fight"]["scenes"] else case["scene"]


def numbered(row):
    """(stage number, its grades). A fight has one stage, the last of those that its plan names."""
    return enumerate(row["stages"], row["stages_requested"] if "fight" in row else 1)


def cleaned(value, clean):
    if isinstance(value, (list, tuple)):
        return [cleaned(v, clean) for v in value]
    if isinstance(value, dict):
        return {k: cleaned(v, clean) for k, v in value.items()}
    return clean(value) if isinstance(value, str) else value


def write_csv(path, labels, records):
    def field(v):
        # Quoting alone doesn't keep spreadsheet programs from evaluating a mod's text as a formula.
        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + v
        return v

    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(labels)
        writer.writerows([field(v) for v in row] for row in records)


def cell(value):
    return escape(str(value if value is not None else "—"))


def table(labels, data):
    head = "".join("<th scope=\"col\">%s</th>" % cell(x) for x in labels)
    body = "".join("<tr>" + "".join("<td>%s</td>" % cell(x) for x in row) + "</tr>" for row in data)
    return '<div><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, body)


def header(title):
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
             '<title>RunPilot benchmark</title><link rel="icon" href="data:,">'
             "<style>body{font:16px/1.5 system-ui;color:#173e40;background:#f5faf9;"
             "max-width:1040px;margin:3em auto;padding:0 1em}section{background:white;border-radius:12px;padding:1em;"
             "margin:1em 0}div{overflow:auto}table{width:100%;border-collapse:collapse}td,th{padding:8px;"
             "border-bottom:1px solid #dbe7e5;text-align:left}th{background:#d8f5eb}small{overflow-wrap:anywhere}"
             "summary{cursor:pointer;padding:.75em .4em}summary:hover{background:#ecf6f4}"
             "details{border-bottom:1px solid #dde6e5}details[open]{padding-bottom:1em}"
             ".loss{color:#933515}.pass{color:#05614a}.incomplete{color:#715400}"
             "h1,h2{line-height:1.15;letter-spacing:-.03em}small{color:#395453}meter{width:100%;height:1.3em}"
             "body{font-variant-numeric:tabular-nums}section{box-shadow:0 1px 6px #143f3610}"
             "a{color:#006451}code{overflow-wrap:anywhere}strong{color:#923c1d}"
             "form{display:flex;gap:1em;align-items:center;flex-wrap:wrap;margin:1em 0}"
             "input,select{padding:.45em;font:inherit;color:inherit;border:1px solid #799995;border-radius:6px;max-width:100%}"
             "form label{display:grid;gap:.3em;min-width:0}form label:first-child{flex:1 1 14em}"
             "form[hidden],details[hidden]{display:none}"
             "@media(max-width:600px){body{margin:1.4em auto;padding:0 .6em}section{padding:.8em}h1{font-size:1.7em}}"
             "</style><body><b>RunPilot · Autopilot benchmark</b><h1>" + cell(title) + "</h1>")


def replay_case(row):
    case = dict(survivor=row["survivor"], seed=row["seed"], scene=row["scene"],
                stages=row["stages_requested"], speed=row["speed"])
    return dict(case, fight=row["fight"]) if "fight" in row else case


def subsets(data):
    scored = [r for r in data if r["status"] != "incomplete"]
    return {"losses": [replay_case(r) for r in scored if r["status"] == "loss"],
            "flagged": [replay_case(r) for r in scored if any(s["flags"] for s in r["stages"])]}


def export_stages(dest, data):
    fields = ["scene", "cleared", "duration", "to_charge", "fight_before_charge", "charge", "boss",
              "boss_target", "boss_visible", "zone_samples", "outside_samples", "longest_charge_stall_s",
              "pickups", "reward_windows", "rewards_picked_up", "reward_median_s", "falls", "killer",
              "last_goal", "final_retreat_s", "cover_attempts", "fall_near_death", "boss_fire_s",
              "boss_damage", "last_boss_hp", "paid_chests", "matched_rewards", "issues", "follow_up",
              "boss_searches", "boss_reacquisitions", "first_search_to_sight_s", "full_to_boss_s"]
    labels = ["trial", "survivor", "seed", "start", "goal", "speed", "status", "stage", *fields,
              "preferred_range", "range_source", "flags", "result"]
    write_csv(dest / "stages.csv", labels,
              ([i, r["survivor"], r["seed"], r["scene"], r["stages_requested"], r["speed"], r["status"],
                n, *(s[k] for k in fields), " → ".join(preferred(p) for p in s["styles"]),
                " → ".join(p["source"] for p in s["styles"]), ", ".join(s["flags"]), r["result"]]
               for i, r in enumerate(data, 1) if r["status"] != "incomplete"
               for n, s in numbered(r)))


# The report also works as plain HTML. No settings, paths or game values go into the script.
FILTERS = """<form hidden role="search" id="filter">
<label>Find a trial<input type="search" placeholder="Survivor, scene, seed or flag"></label>
<label>Outcome<select><option value="">All outcomes</option><option value="pass">Passed</option>
<option value="loss">Lost</option><option value="incomplete">Incomplete</option>
<option value="flagged">Flagged</option></select></label>
<output aria-live="polite"></output></form>"""
FILTER_SCRIPT = r"""<script>
const form = document.querySelector('#filter');
const trials = Array.from(document.querySelectorAll('details'), node => ({
  node, text: node.textContent.toLowerCase(), tags: node.dataset.tags.split(' ')
}));
function filterTrials() {
  const terms = form.querySelector('input').value.toLowerCase().trim().split(/\s+/);
  const outcome = form.querySelector('select').value;
  let shown = 0;
  for (const {node, text, tags} of trials) {
    node.hidden = !terms.every(word => text.includes(word)) || !!outcome && !tags.includes(outcome);
    if (!node.hidden) shown++;
  }
  form.querySelector('output').textContent = shown + ' of ' + trials.length + ' shown';
}
form.addEventListener('submit', event => event.preventDefault());
form.addEventListener('input', filterTrials);
form.addEventListener('change', filterTrials);
form.hidden = false;
filterTrials();
</script>"""


def clock(rows):
    """What the times of these runs count from: the start of the stage, or of a fight's charge."""
    return "Fight s" if any("fight" in row for _, row in rows) else "Stage s"


def shelter_table(rows):
    counts = []
    for name, row in rows:
        for stage in row["stages"]:
            for impact in stage.get("nova_impacts", []):
                c = impact.get("coverage")
                if c:
                    counts.append([name, stage["scene"], impact["at_s"], c["probes"], c["probeCells"],
                                   c["passing"], c["shelterCells"], c["shortCells"], c["tenCells"],
                                   c["withinWalk"], c["beforeImpact"], c["unknownSpeed"], impact["hit"]])
    if not counts:
        return ""
    return ("<h3>Nova shelter options</h3>" +
            table(["Run", "Scene", clock(rows), "Probes", "Cells checked", "Passed", "Shelter cells",
                   "4 or 7 m", "10 m", "Within 1.2 s", "Also before blast", "Speed unknown", "Blast hit"], counts) +
            "<small>One-metre cells per detonation. The short and long rings can share cells. "
            "Timing estimates use horizontal distance and current speed. They cannot establish arrival or protection. "
            "Only impacts with recorded surveys appear here.</small>")


def impact_table(rows):
    impacts = [[name, s["scene"], i["at_s"], i["lead_s"], i["searches"], i["routes"], i["distance"],
                i["radius"], i["planned_blocked"], i["core_blocked"], i["surface_blocked"], i["hit"],
                i["damage"], i["retreat_s"], contact.get("primary"), contact.get("reports"), contact.get("damage")]
               for name, row in rows for s in row["stages"] for i in s.get("nova_impacts", [])
               for contact in [i.get("contact") or {}]]
    if not impacts:
        return ""
    return ("<h3>Nova impacts</h3>" +
            table(["Run", "Scene", clock(rows), "Warning lead (s)", "Searches", "Routes", "Distance (m)",
                   "Radius (m)", "Plan blocked", "Core blocked", "Surface blocked", "Blast hit",
                   "Blast damage", "Retreat after (s)", "Requested primary", "Outgoing reports", "Damage to Vagrant"], impacts) +
            "<small>Lines use the last selected origin, the live origin to the player centre and the live origin "
            "to the main hurt box. The game reports blast contact separately. A dash means unknown. "
            "Retreat ends at a goal change, death or stage end. Outgoing damage counts positive player reports on "
            "this Vagrant from first sight of its charge until detonation. Earlier shots can land during this "
            "interval. A primary request alone cannot establish a hit.</small>")


def cover_plan_table(rows):
    plans = [[name, stage["scene"], impact["at_s"], order, plan["metres"], plan["samples"],
              plan["arrivalS"], plan["blockedS"], impact["core_blocked"], impact["surface_blocked"], impact["hit"]]
             for name, row in rows for stage in row["stages"] for impact in stage.get("nova_impacts", [])
             for order, plan in enumerate(impact.get("plans") or (), 1)]
    if not plans:
        return ""
    return ("<h3>Selected Nova cover routes</h3>" +
            table(["Run", "Scene", "Blast " + clock(rows).lower(), "Route", "Ring (m)", "Samples",
                   "Arrival (s)", "First obstruction (s)", "Core blocked at blast",
                   "Surface blocked at blast", "Blast hit"], plans) +
            "<small>Arrival and obstruction are seconds since the route was selected. "
            "The last three columns describe the shared detonation for each route in the same warning. "
            "A dash means the event did not establish a value.</small>")


def warning_table(rows):
    impacts = impact_table(rows) + shelter_table(rows) + cover_plan_table(rows)
    samples = [[name, s["scene"], w["kind"], w["at_s"], w["hp"], w["boss_hp"], w["cover_requested"],
                w["samples"], w["boss_damage"], w["taken"], w["survived_5s"]]
               for name, row in rows for s in row["stages"] for w in s.get("warnings", [])]
    if not samples:
        return impacts
    return (table(["Run", "Scene", "Warning", clock(rows), "HP fraction", "Boss HP fraction", "Sought cover",
                   "Samples", "Boss damage", "Taken", "Survived 5 s"], samples)
            + "<small>Damage summaries end more than 1 and up to 4 game seconds after the sample. "
              "A dash means unknown. Seeking cover does not confirm shelter.</small>" + impacts)


FIGHT_NOTE = ("<p>Each trial starts at the teleporter, with the level, items and clock a recorded round had there. "
              "A fight's time counts from the start of its charge. Enemies that were on the map before it aren't copied, "
              "and nothing here tests the way to the teleporter. Confirm a change in whole rounds.</p>")


def fight_start(fight):
    """One line on what a trial's player began the fight with."""
    kit = ["%s %d" % tuple(pair) for pair in fight["items"]] + [fight["equipment"]] * bool(fight["equipment"])
    return "<p>Starts at level %d after %.0f s with %s. Recorded in %s.</p>" % (
        fight["level"], fight["at"], cell(", ".join(kit) or "no items"), cell(fight["source"]))


def dashboard(rows, total, stopped, plans, cases):
    fights = any(c["fight"] for c in cases)
    counts = Counter(r["status"] for r in rows)
    scored = [r for r in rows if r["status"] != "incomplete"]
    clears = sum(r["stages"][0]["cleared"] for r in scored)
    title = "%d of %d scored trials passed" % (counts["pass"], len(scored)) if scored else "No scored trials yet"
    parts = [header(title),
             '<p>%d of %d planned trials scored</p>' % (len(scored), total),
             '<meter value="%d" min="0" max="%d" aria-label="Trials scored"></meter>' % (len(scored), total),
             ("<p><b>%d of %d scored fights were won.</b> Easy · full charge</p>" + FIGHT_NOTE if fights else
              "<p><b>%d of %d scored trials cleared stage one.</b> Easy · full loot · full charge</p>") % (clears, len(scored)),
             "<p>%d gameplay losses · %d incomplete · %d outstanding · %s</p>" %
             (counts["loss"], counts["incomplete"], total-len(rows), cell(stopped or ("finished" if len(rows)==total else "running")))]
    if mixed(rows):
        parts.append("<strong>Builds changed during this benchmark. Treat the combined scores as inconclusive.</strong>")
    parts.append('<p><a href="stages.csv">Stage data</a> · <a href="results.json">Results</a> · '
                 '<a href="plan.json">Full plan</a>')
    for name, plan in plans.items():
        if plan:
            parts.append(' · <a href="%s.json">Replay %s (%d)</a>' % (name, name, len(plan)))
    parts.append("</p>")
    parts.append(session_summary(rows))
    parts.append("<section><h2>By survivor</h2>")
    stats = []
    wanted = Counter(c["survivor"] for c in cases)
    for name in sorted(wanted):
        group = [r for r in scored if r["survivor"] == name]
        times = [r["stages"][0]["duration"] for r in group if r["stages"][0]["cleared"]]
        bands = dict.fromkeys(preferred(p) for r in group for stage in r["stages"] for p in stage["styles"])
        stats.append([name, ", ".join(bands) or None, "%d / %d" % (len(group), wanted[name]), len(times) if group else None,
                      sum(r["status"]=="pass" for r in group) if group else None, round(median(times), 1) if times else None])
    if fights:      # one stage each, so a clear is a full pass
        parts.append(table(["Survivor", "Preferred range", "Scored / planned", "Fights won", "Median fight (s)"],
                           [row[:4] + row[5:] for row in stats]))
    else:
        parts.append(table(["Survivor", "Preferred range", "Scored / planned", "Stage 1 clears", "Full passes",
                            "Median first clear (s)"], stats))
    parts.append("<small>Ranges show the distance the pilot tries to keep. Open a trial to see what informed its choice. "
                 "Older results may lack range data.</small>")
    score = scorecard(rows) if total == 30 and not stopped else None
    if score:
        parts.append("<h2>Reliability targets</h2>")
        parts.append(table(["Measure", "Observed", "Target"], [
            ["First stage cleared", score["first"], "27 of 30"],
            ["Both stages cleared", score["both"], "24 of 30"],
            ["Current stage-two streak under 120 s", score["charge_streak"], "10 consecutive trials"],
            ["Confirmed matches / all paid chests", "%d / %d" % (score["matched"], score["paid"])
             if score["paid"] else None, "Verify 95% of reachable rewards"]]))
        parts.append("<p>Review unmatched rewards for reachability. Check ledge deaths separately in the "
                     "nine regression trials. These totals alone cannot certify a release.</p>")
    parts.append("<h2>By map</h2>" if fights else "<h2>By starting map</h2>")
    by_map = []
    maps = Counter(c["scene"] for c in cases)
    for name in sorted(maps):
        group = [r for r in scored if arena(r) == name]
        by_map.append([name, "%d / %d" % (len(group), maps[name]),
                       sum(r["stages"][0]["cleared"] for r in group) if group else None,
                       sum(r["status"] == "pass" for r in group) if group else None])
    parts.append(table(["Scene", "Scored / planned", "Fights won"], [row[:3] for row in by_map]) if fights else
                 table(["Scene", "Scored / planned", "Stage 1 clears", "Full passes"], by_map))
    parts.append("</section><section><h2>Patterns to investigate</h2>")
    flags = findings(rows)
    parts.append(table(["Observation", "Trials"], sorted(flags.items(), key=lambda pair: (-pair[1], pair[0])))
                 if flags else "<p>No flags in scored trials.</p>")
    parts.append("<p>Repeated flags have local issue drafts. No issues were posted.</p></section>"
                 "<section><h2>Trials</h2><p>Times are game seconds. Boss time overlaps charging. "
                 "Boss target time estimates selection while visible. Zone observations are sampled about every ten "
                 "game seconds. Matched rewards require the expected item and a player pickup. An unknown item stays unverified.</p>")
    parts.append(FILTERS)
    for i, r in enumerate(rows, 1):
        tags = r["status"] + (" flagged" if findings([r]) else "")
        goal = ("stage %d fight" if "fight" in r else "%d stage(s)") % r["stages_requested"]
        parts.append('<details data-tags="%s"><summary class="%s">%d · <b>%s</b> · %s · seed %d · %dx · %s · %s</summary>' %
                     (cell(tags), cell(r["status"]), i, cell(r["status"]).upper(), cell(r["survivor"]), r["seed"], r["speed"],
                      goal, cell(arena(r))))
        if "fight" in r:
            parts.append(fight_start(r["fight"]))
        decisions = [[s["scene"], preferred(p), p["source"], p["secondary"], p["special"], p["utility"]]
                     for s in r["stages"] for p in s["styles"]]
        if decisions:
            parts.append(table(["Scene", "Preferred range", "Based on", "Secondary", "Special", "Utility"], decisions))
        parts.append(table(["Scene", "Cleared", "Time", "To charge", "Fight before charge", "Charge", "Boss", "Target / visible", "Items", "Killer", "Flags"],
                           [[s["scene"], s["cleared"], s["duration"], s["to_charge"], s["fight_before_charge"], s["charge"], s["boss"],
                             ("%s / %s" % (s["boss_target"], s["boss_visible"])) if s["boss_target"] is not None else None,
                             s["pickups"], s["killer"], ", ".join(s["flags"])] for s in r["stages"]]))
        parts.append(table(["Scene", "Outside / zone samples", "Longest flat charge (s)", "Pickups / windows", "Median wait (s)"],
                           [[s["scene"], "%d / %d" % (s["outside_samples"], s["zone_samples"]) if s["zone_samples"] else None,
                             s["longest_charge_stall_s"], "%d / %d" % (s["rewards_picked_up"], s["reward_windows"])
                             if s["reward_windows"] else None, s["reward_median_s"]] for s in r["stages"]]))
        if r["status"] != "incomplete":
            parts.append(warning_table([(i, r)]))
            if any(s["boss_searches"] or s["full_to_boss_s"] is not None for s in r["stages"]):
                parts.append(table(["Scene", "Search requests", "Sight regained", "First search to sight (s)",
                                    "Full meter to boss defeat (s)"],
                                   [[s["scene"], s["boss_searches"], s["boss_reacquisitions"],
                                     s["first_search_to_sight_s"], s["full_to_boss_s"]] for s in r["stages"]]))
            parts.append(table(["Scene", "Last goal", "Final retreat (s)", "Cover attempts", "Boss fire (s)",
                                "Boss damage", "Last visible boss HP", "Matched / paid"],
                               [[s["scene"], s["last_goal"], s["final_retreat_s"], s["cover_attempts"],
                                 s["boss_fire_s"], s["boss_damage"],
                                 "%.1f%%" % (100*s["last_boss_hp"]) if s["last_boss_hp"] is not None else None,
                                 "%d / %d" % (s["matched_rewards"], s["paid_chests"]) if s["paid_chests"] else None]
                                for s in r["stages"]]))
            switches = [[s["scene"], " / ".join(b["goals"]), b["start"], b["end"], b["movement_m"],
                         b["net_m"], b["visibility_changes"], b["aim_changes"], b["walk_stops"], b["path_resets"]]
                        for s in r["stages"] for b in s.get("switch_bursts", [])]
            if switches:
                parts.append(table(["Scene", "Goals", "From (s)", "To (s)", "Sampled m", "Net m",
                                    "Sight changes", "Aim changes", "Walk stops", "Path resets"], switches))
            for s in r["stages"]:
                if s["follow_up"]:
                    refs = " ".join("#%d" % n for n in s["issues"])
                    parts.append("<p><b>%s %s</b> %s</p>" % (cell(s["scene"]), cell(refs), cell(s["follow_up"])))
        parts.append("<small>Lab result %s · game %s · plugin %s · core %s</small></details>" %
                     tuple(cell(r.get(k)) for k in ("result", "game", "plugin", "core")))
    return "\n".join(parts) + "</section>" + FILTER_SCRIPT + "</body></html>"


def write(dest, cases, rows, stopped, clean):
    """Only the fixed, cleaned evidence fields leave the runner. Drafts are local text."""
    data = cleaned(rows, clean)
    score = scorecard(data) if len(cases) == 30 and not stopped else None
    jsonio.write_atomic(dest / "results.json", dict(trials=data, requested=len(cases), stopped=stopped,
                                                   mixed_builds=mixed(data), reliability=score))
    plans = subsets(data)
    for name, plan in plans.items():
        if plan:
            jsonio.write_atomic(dest / (name + ".json"), plan)
    export_stages(dest, data)
    planned = [{"survivor": clean(c.survivor), "scene": clean(arena(asdict(c))), "fight": hasattr(c, "fight")} for c in cases]
    (dest / "index.html").write_text(dashboard(data, len(cases), stopped, plans, planned), encoding="utf-8")
    for flag, count in findings(data).items():
        if count < 2:
            continue
        lines = ["# Autopilot — " + flag, "", "Seen in %d scored trials." % count, "",
                 "Replay with the saved benchmark plan. Use Easy, L0, full loot and full charge.", "",
                 "## Cases", ""]
        for i, r in enumerate(data, 1):
            if r["status"] == "incomplete":
                continue
            for n, s in numbered(r):
                if flag in s["flags"]:
                    lines.append("- Trial %d, %s, seed %s, start %s, %dx, stage %d (%s), result %s" %
                                 (i, r["survivor"], r["seed"], r["scene"], r["speed"], n, s["scene"], r["result"]))
                    lines.append("  - Game %s, plugin %s, core %s. Stage time %s s, charge %s s, falls %d, killer %s." %
                                 (r["game"], r["plugin"][:10], r["core"][:10], s["duration"],
                                  s["charge"] if s["charge"] is not None else "unconfirmed", s["falls"], s["killer"] or "none recorded"))
                    if s["follow_up"]:
                        refs = " ".join("#%d" % n for n in s["issues"])
                        lines.append("  - Investigate %s. %s" % (refs or "the trace", s["follow_up"]))
                    if "fight" in r:        # its seed alone would play a whole round
                        lines.append("  - Starts at the boss fight recorded in %s. Repeat it with `rp benchmark --replay` "
                                     "and this folder's flagged.json." % r["fight"]["source"])
                    else:
                        lines.append("  - `rp benchmark --seed %d --survivors %s --maps %s --stages %d --speed %d`" %
                                     (r["seed"], r["survivor"], r["scene"], r["stages_requested"], r["speed"]))
        path = dest / ("draft-" + flag.replace(" ", "-") + ".md")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
