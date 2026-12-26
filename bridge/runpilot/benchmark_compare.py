"""Compare independent replays of the same planned cases using verified lab results."""
from collections import Counter
from dataclasses import asdict
from statistics import median

from . import jsonio
from .benchmark_diagnosis import WARNINGS
from .benchmark_report import arena, cell, cleaned, findings, header, mixed, table, warning_table, write_csv
from .scenario import ScenarioError


def indexed(cases, rows):
    # Count occurrences in the plan, including holes. Never pair repeat 2 with repeat 1.
    seen = Counter()
    scored = {}
    for case, row in zip(cases, rows):
        seen[case] += 1
        if row["status"] != "incomplete":
            scored[case, seen[case]] = row
    return scored


def clears(row):
    running_total = 0
    for s in row["stages"]:
        running_total += s["cleared"]
    return running_total


def pair(case, occurrence, before, after):
    difference = clears(after) - clears(before)
    change = "improved" if difference > 0 else "regressed" if difference < 0 else "unchanged"
    old, new = set(findings([before])), set(findings([after]))
    a, b = before["stages"][0], after["stages"][0]
    deltas = {}
    if a["cleared"] and b["cleared"]:
        for field in ("duration", "to_charge", "charge", "boss"):
            if a[field] is not None and b[field] is not None:
                deltas[field] = round(b[field] - a[field], 1)
    return dict(case=asdict(case), occurrence=occurrence, change=change, before=before, after=after,
                flags_added=sorted(new - old), flags_removed=sorted(old - new), first_clear_deltas=deltas)


def first_warning(row, kind):
    # The saved plan fixes the opening scene only. Count each side once.
    return next((w for w in row["stages"][0].get("warnings", []) if w["kind"] == kind), None)


def exposures(pairs, kind):
    counts = dict(both=0, before_only=0, after_only=0, neither=0,
                  known_pairs=0, survived_before=0, survived_after=0)
    for p in pairs:
        a, b = (first_warning(p[side], kind) for side in ("before", "after"))
        if a and b:
            counts["both"] += 1
            if None not in (a["survived_5s"], b["survived_5s"]):
                counts["known_pairs"] += 1
                counts["survived_before"] += a["survived_5s"]
                counts["survived_after"] += b["survived_5s"]
        elif a:
            counts["before_only"] += 1
        elif b:
            counts["after_only"] += 1
        else:
            counts["neither"] += 1
    return counts


def compare(ids, before, after):
    if mixed(before[1]) or mixed(after[1]):
        raise ScenarioError("a benchmark contains multiple builds, replay on one build before comparing")
    left, right = indexed(*before), indexed(*after)
    if {r["result"] for r in left.values()} & {r["result"] for r in right.values()}:
        raise ScenarioError("both benchmarks use the same evidence, use an independent replay")
    pairs = [pair(*key, row, right[key]) for key, row in left.items() if key in right]
    if not pairs:
        raise ScenarioError("no matching scored cases in these benchmarks")
    if pairs[0]["before"]["game"] != pairs[0]["after"]["game"]:
        raise ScenarioError("game builds differ, replay both plans on the same game version")
    counts = Counter(p["change"] for p in pairs)
    return dict(benchmarks=ids, pairs=pairs, counts=dict(counts),
                warning_pairs={kind: exposures(pairs, kind) for kind in WARNINGS},
                excluded=[len(cases) - len(pairs) for cases, _ in (before, after)])


def metrics(pairs, side):
    rows = [p[side] for p in pairs]
    return [side.capitalize(), sum(r["status"] == "pass" for r in rows),
            sum(r["stages"][0]["cleared"] for r in rows), sum(clears(r) for r in rows),
            sum(r["status"] == "loss" for r in rows)]


def dashboard(data):
    pairs, counts = data["pairs"], data["counts"]
    fights = "fight" in pairs[0]["case"]        # a plan holds only one kind, so its pairs do too
    scores = [metrics(pairs, side) for side in ("before", "after")]
    parts = [header("Comparison of %d matched trials" % len(pairs)),
             "<p><b>%d improved · %d regressed · %d unchanged</b> by %s.</p>" %
             (*(counts.get(label, 0) for label in ("improved", "regressed", "unchanged")),
              "whether the boss fight was won" if fights else "number of stages cleared"),
             "<p>%d earlier and %d later cases excluded because they were unmatched or unscored.</p>" %
             tuple(data["excluded"]),
             "<section><h2>Matched results</h2>",
             # a fight is one stage, so its clear is a full pass
             table(["Run", "Fights won", "Losses"], [[side, won, lost] for side, won, _, _, lost in scores]) if fights else
             table(["Run", "Full passes", "First clears", "All stages cleared", "Losses"], scores),
             "<p>Pairs share %s, game speed and repeat number. "
             "Results describe these runs only. Replay the plan to check whether a change holds up.%s</p>" %
             (("a recorded boss fight", " Then confirm it in whole rounds.") if fights else
              ("a survivor, seed, starting scene, stage goal", ""))]
    for side, ident in zip(("before", "after"), data["benchmarks"]):
        r = pairs[0][side]
        parts.append("<small>%s · %s · game %s · plugin %s · core %s</small><br>" %
                     (side.capitalize(), cell(ident), cell(r["game"]), cell(r["plugin"][:12]), cell(r["core"][:12])))
    observed = data.get("observation")
    if observed:
        selector = " ".join([observed["kind"]] + ["%s=%s" % item for item in observed["fields"].items()])
        parts.append("</section><section><h2>Observed action</h2><code>%s</code>" % cell(selector))
        parts.append("<p>Recorded in %d before and %d after out of %d matched trials.</p>" %
                     (observed["before_cases"], observed["after_cases"], len(pairs)))
        if not observed["after_cases"]:
            parts.append("<p><strong>No matching candidate event recorded.</strong> "
                         "Check exposure, filters and instrumentation.</p>")
        parts.append("<p>An observation confirms a recorded event only. Inspect the outcome separately.</p>")
        if observed["before_cases"] or observed["after_cases"]:
            parts.append('<a href="observed.json">Replay cases with a match on either side</a>')
    parts.append("</section><section><h2>%s timing</h2>" % ("Fight" if fights else "First-stage"))
    timings = [p["first_clear_deltas"] for p in pairs if p["first_clear_deltas"]]
    if timings:
        parts.append("<p>Median change in game seconds for %d pairs that both %s. "
                     "A negative number means less time. Boss and charge times overlap.</p>" %
                     (len(timings), "won the fight" if fights else "cleared stage one"))
        shown = {"duration": "Stage", "to_charge": "To charge", "charge": "Charge", "boss": "Boss"}
        if fights:          # they start at the charge
            shown = {"duration": "Fight", "charge": "Charge", "boss": "Boss"}
        parts.append(table(shown.values(), [[round(median(t[k] for t in timings), 1) for k in shown]]))
    else:
        parts.append("<p>No pair %s in both runs.</p>" % ("won the fight" if fights else "cleared stage one"))
    parts.append("</section><section><h2>" + ("Boss warnings" if fights else "First-stage boss warnings") + "</h2>"
                 "<p>First sampled warning of each kind per trial. Five-second survival counts only pairs "
                 "with the warning and a known outcome on both sides. Missing samples cannot establish "
                 "whether a response worked. Every scored trial keeps its original result.</p>")
    rows = []
    for kind, w in data["warning_pairs"].items():
        known = w["known_pairs"]
        rows.append([kind, w["both"], w["before_only"], w["after_only"], w["neither"], known,
                     w["survived_before"] if known else None, w["survived_after"] if known else None])
    parts.append(table(["Warning", "Both", "Before only", "After only", "Neither", "Known pairs",
                        "Survived before", "Survived after"], rows))
    for kind in WARNINGS:
        if data["warning_pairs"][kind]["neither"] < len(pairs):
            parts.append('<p><a href="%s.json">Replay cases with %s on either side</a></p>' % (kind.lower(), kind))
    parts.append("</section><section><h2>Cases</h2>")
    for p in pairs:
        c = p["case"]
        parts.append("<details open><summary><b>%s · %s</b> · %s · seed %d · %dx · %s · repeat %d</summary>" %
                     (cell(p["change"].capitalize()), cell(c["survivor"]), cell(arena(c)), c["seed"],
                      c["speed"], ("stage %d fight" if fights else "goal %d") % c["stages"], p["occurrence"]))
        rows = []
        for side in ("before", "after"):
            r = p[side]
            first = r["stages"][0]
            rows.append([side.capitalize(), r["status"], clears(r), first["duration"], first["charge"],
                         first["boss"], r["stages"][-1]["killer"], r["result"]])
        parts.append(table(["Run", "Result", "Clears", "Fight (s)" if fights else "Stage 1 (s)", "Charge (s)",
                            "Boss (s)", "Killer", "Result ID"], rows))
        parts.append(warning_table([("Before", p["before"]), ("After", p["after"])]))
        if observed:
            parts.append("<p>Matching events before %d · after %d</p>" %
                         (p["before"]["observed"], p["after"]["observed"]))
        for label, flags in (("New flags", p["flags_added"]), ("Flags no longer seen", p["flags_removed"])):
            if flags:
                parts.append("<p><b>%s</b> · %s</p>" % (label, cell(", ".join(flags))))
        parts.append("</details>")
    parts.append('</section><a href="comparison.csv">CSV</a> · <a href="comparison.json">Evidence summary</a>')
    if counts.get("regressed"):
        parts.append(' · <a href="regressions.json">Regression replay plan</a>')
    return "\n".join(parts) + "</body></html>"


def records(pairs, times):
    for p in pairs:
        c, a, b = p["case"], p["before"], p["after"]
        yield [c["survivor"], c["seed"], arena(c), c["stages"], c["speed"], p["occurrence"],
               p["change"], a["status"], b["status"], clears(a), clears(b),
               *(p["first_clear_deltas"].get(k) for k in times),
               ", ".join(p["flags_added"]), ", ".join(p["flags_removed"]), a["result"], b["result"]]


def write(dest, result, clean):
    data = cleaned(result, clean)
    jsonio.write_atomic(dest / "comparison.json", data)
    fights = "fight" in data["pairs"][0]["case"]
    write_csv(dest / "comparison.csv",
              ["survivor", "seed", "scene", "fight_stage" if fights else "stages", "speed", "repeat", "change", "before",
               "after", "clears_before", "clears_after", *(["fight_delta_s"] if fights else
                                                           ["first_stage_delta_s", "to_charge_delta_s"]),
               "charge_delta_s", "boss_delta_s", "flags_added", "flags_removed", "result_before", "result_after"],
              records(data["pairs"], ("duration", *(() if fights else ("to_charge",)), "charge", "boss")))
    regressions = [p["case"] for p in data["pairs"] if p["change"] == "regressed"]
    if regressions:
        jsonio.write_atomic(dest / "regressions.json", regressions)
    if "observation" in data:
        hits = [p["case"] for p in data["pairs"] if p["before"]["observed"] or p["after"]["observed"]]
        if hits:
            jsonio.write_atomic(dest / "observed.json", hits)
    for kind in WARNINGS:
        cases = [p["case"] for p in data["pairs"] if first_warning(p["before"], kind) or first_warning(p["after"], kind)]
        if cases:
            jsonio.write_atomic(dest / (kind.lower() + ".json"), cases)
    (dest / "index.html").write_text(dashboard(data), encoding="utf-8")
