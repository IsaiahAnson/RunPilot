"""Reproducible autopilot trials. Only rounds.play may start a game."""
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
import random
import re
import uuid

import yaml

from . import (benchmark_compare, benchmark_fights, benchmark_report, config, jsonio, launcher, report, rounds,
               scenario)
from .benchmark_fights import Fight, need
from .fsutil import plain_dir, plain_file

DEFAULT_BODIES = ("CommandoBody", "HuntressBody", "MercBody")
SURVIVORS = {
    "commando": "CommandoBody", "huntress": "HuntressBody", "mercenary": "MercBody",
    "bandit": "Bandit2Body", "mul-t": "ToolbotBody", "engineer": "EngiBody", "artificer": "MageBody",
    "rex": "TreebotBody", "loader": "LoaderBody", "acrid": "CrocoBody", "captain": "CaptainBody",
    "railgunner": "RailgunnerBody", "void fiend": "VoidSurvivorBody", "chef": "ChefBody",
    "false son": "FalseSonBody", "seeker": "SeekerBody", "drifter": "DrifterBody",
    "operator": "DroneTechBody", "acolyte": "AcolyteBody", "enforcer": "Enforcer2Body",
}
DEFAULT_MAPS = ("golemplains", "blackbeach", "snowyforest")
MAX_TRIALS = 1000
BENCH_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}")


def arguments(parser):
    s = parser.add_parser("benchmark", help="play a seed and survivor matrix, then write a dashboard and issue drafts")
    seeds = s.add_mutually_exclusive_group()
    seeds.add_argument("--seeds", type=int, metavar="N", help="draw N distinct random seeds (default 1)")
    seeds.add_argument("--seed", type=int, action="append", help="exact seed, repeat for a list")
    s.add_argument("--survivors", nargs="+", help="default core = Commando, Huntress and Mercenary. "
                   "Use names or body IDs, e.g. core Bandit. Use all alone for the live catalog")
    s.add_argument("--maps", nargs="+", help="opening scenes, rotated across seeds")
    s.add_argument("--cross", action="store_true", help="try every map for each seed and survivor")
    s.add_argument("--stages", type=int, choices=range(1, 6), help="number of stages to clear (default 1)")
    s.add_argument("--speed", type=int, choices=(1, 2, 3), help="game speed (default 1)")
    source = s.add_mutually_exclusive_group()
    source.add_argument("--quick", action="store_true", help="four fixed one-stage development cases at 3x")
    source.add_argument("--resume", metavar="ID", help="recheck completed results and continue in a new lab folder")
    source.add_argument("--replay", type=Path, help="replay a saved plan.json, including its original speed")
    source.add_argument("--fights", nargs="+", metavar="ID",
                        help="start each trial at a boss fight that the recorded rounds of these benchmarks reached")
    source.add_argument("--list", action="store_true", help="list local benchmark IDs and progress without launching")
    source.add_argument("--report", metavar="ID", help="rebuild a dashboard from archived results without launching")
    source.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="compare two lab IDs offline")
    s.add_argument("--observe", metavar="autopilot.EVENT", help="require a sampled candidate action in matched trials")
    s.add_argument("--where", action="append", metavar="FIELD=VALUE", help="filter the observed action (repeatable)")
    s.add_argument("--repeat", type=int, metavar="N", help="repeat a newly generated matrix N times on the same seeds")
    s.add_argument("--reuse-after-loss", action="store_true",
                   help="try the next trial in the same game after a verified normal loss and return to title")
    s.add_argument("--limit", type=int, metavar="N", help="play at most N new trials and pause for --resume")
    s.add_argument("--dry-run", action="store_true", help="show the planned trials without launching")


@dataclass(frozen=True)
class Case:
    survivor: str
    seed: int
    scene: str
    stages: int
    speed: int

    def __post_init__(self):
        for value in (self.survivor, self.scene):
            need(isinstance(value, str) and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,95}", value),
                 "use an in-game body name or scene name")
        need(type(self.seed) is int and 1 <= self.seed <= 2**31 - 1, "seed must be 1 to 2147483647")
        need(type(self.stages) is int and 1 <= self.stages <= 5, "stages must be 1 to 5")
        need(type(self.speed) is int and 1 <= self.speed <= 3, "speed must be 1 to 3")

    @property
    def played(self):
        """How many stages the pilot plays itself."""
        return self.stages

    @property
    def label(self):
        return "%s on %s seed %d, clear %d at %dx" % (self.survivor, self.scene, self.seed, self.stages, self.speed)

    def pilot(self):
        return {"autopilot": {"until": {"stage": self.stages + 1}, "timeout_s": 850 * self.played,
                              "speed": self.speed, "loot": "full"}}

    def phases(self):
        return {"play": [{"wait": {"seconds": 2}}, {"mark": "start"}, self.pilot()]}

    def spec(self, name):
        # Use the normal scenario reader, profile preparation, launch guards and checks.
        goal = self.stages + 1
        checks = [{"saves_unchanged": {}}, {"single_player": {}}, {"pc_untouched": {}},
                  {"event": {"kind": "input.owner", "match": {"owner": "Autopilot"}, "min": 1}},
                  {"event": {"kind": "autopilot.style", "min": 1}},
                  {"event": {"kind": "stage.start", "min": goal}},
                  {"event": {"kind": "stage.complete", "min": self.stages}},
                  {"event": {"kind": "boss.defeated", "min": self.played}},
                  {"event": {"kind": "run.gameover", "max": 0}}]
        return {"name": name, "profile": {"name": "smoke", "kind": "minimal", "source": "Default", "packages": []},
                "run": {"survivor": self.survivor, "stage": self.scene, "seed": self.seed, "pod": False,
                        "difficulty": "Easy", "level": "L0"},
                "phases": self.phases(), "checks": {"all": checks}}


@dataclass(frozen=True)
class FightCase(Case):
    """A trial that starts at a recorded boss fight. stages is the number of the stage it belongs to."""
    fight: Fight

    def __post_init__(self):
        super().__post_init__()
        if isinstance(self.fight, dict):
            object.__setattr__(self, "fight", Fight(**self.fight))
        need(isinstance(self.fight, Fight) and len(self.fight.scenes) == self.stages - 1,
             "a fight needs its start and the stages on the way to it")

    @property
    def played(self):
        return 1

    @property
    def label(self):
        count = sum(n for _, n in self.fight.items)
        return "%s on %s seed %d, stage %d boss fight at level %d with %d item%s, %dx" % (
            self.survivor, benchmark_report.arena(asdict(self)), self.seed, self.stages, self.fight.level,
            count, "" if count == 1 else "s", self.speed)

    def phases(self):
        # The autopilot reads a teleporter that was just used as charging, so it goes straight to the fight.
        press = {"act": [{"interact": {"target": "teleporter"}, "timeout_s": 10}]}
        return {"setup": self.fight.setup(), "play": [{"mark": "start"}, press, self.pilot()]}


def generating(ns):
    return ns.cross or any(x is not None for x in (ns.seed, ns.seeds, ns.maps, ns.stages,
                                                    ns.survivors, ns.speed, ns.repeat))


def saved_plan(path):
    try:
        data = jsonio.read(path)
        need(isinstance(data, list) and 1 <= len(data) <= MAX_TRIALS, "expected a nonempty benchmark plan")
        cases = [(FightCase if "fight" in row else Case)(**row) for row in data]
    except (TypeError, ValueError, OSError) as e:
        raise scenario.ScenarioError("cannot read the benchmark plan") from e
    need(len({type(c) for c in cases}) == 1, "a plan holds whole rounds or boss fights, not both")
    return cases


def repeats(ns):
    repeat = ns.repeat if ns.repeat is not None else 1
    need(1 <= repeat <= MAX_TRIALS, "choose 1 to %d repeats" % MAX_TRIALS)
    return repeat


def plan(ns):
    if ns.replay:
        need(not generating(ns), "a replay already includes all the settings")
        return saved_plan(ns.replay), False
    if ns.quick:
        need(not generating(ns), "--quick has fixed survivors, maps, seeds, speed and stage count")
        return [Case("MercBody", 370983, "snowyforest", 1, 3),
                Case("HuntressBody", 708035, "snowyforest", 1, 3),
                Case("CommandoBody", 464825, "golemplains", 1, 3),
                Case("MercBody", 708035, "blackbeach", 1, 3)], False
    if ns.seed:
        seeds = ns.seed
    else:
        count = ns.seeds if ns.seeds is not None else 1
        need(1 <= count <= MAX_TRIALS, "choose 1 to %d seeds" % MAX_TRIALS)
        seeds = random.SystemRandom().sample(range(10000, 1000000), count)
    maps = ns.maps or DEFAULT_MAPS
    bodies = []
    for name in ns.survivors or ["core"]:
        key = name.casefold()
        if key == "core":
            bodies.extend(DEFAULT_BODIES)
        else:
            bodies.append("all" if key == "all" else SURVIVORS.get(key, name))
    # Repetition is explicit with --repeat. Adding a core survivor to core shouldn't weight it twice.
    bodies = list(dict.fromkeys(bodies))
    discover = bodies == ["all"]
    need(discover or "all" not in bodies, "use all on its own")
    if discover:
        bodies = ["CommandoBody"]
    repeat = repeats(ns)
    need(len(seeds) * len(bodies) * (len(maps) if ns.cross else 1) * repeat <= MAX_TRIALS,
         "at most %d trials per benchmark" % MAX_TRIALS)
    return [Case(body, seed, scene, ns.stages or 1, ns.speed or 1)
            for i, seed in enumerate(seeds)
            for scene in (maps if ns.cross else [maps[i % len(maps)]])
            for body in bodies] * repeat, discover


def expand(cases, events):
    # The first Commando run is a scored trial, not an extra catalog-only launch.
    bodies = next((e["data"].get("bodies") for e in events if e["kind"] == "autopilot.roster"), None)
    need(isinstance(bodies, list) and "CommandoBody" in bodies and all(isinstance(b, str) for b in bodies),
         "the game did not supply its survivor catalog, rebuild the plugin before using all")
    order = list(dict.fromkeys(["CommandoBody"] + bodies))
    need(len(cases) * len(order) <= MAX_TRIALS, "too many trials after expanding all, use fewer seeds or maps")
    return [Case(body, sc.seed, sc.scene, sc.stages, sc.speed) for sc in cases for body in order]


def folder(paths):
    base = paths.lab_root / "benchmarks"
    config.assert_writable(paths, base)
    base.mkdir(parents=True, exist_ok=True)
    need(plain_dir(base), "benchmarks must be a plain lab folder")
    dest = base / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8])
    config.assert_writable(paths, dest)
    dest.mkdir()
    return dest


def listing(paths, out):
    base = paths.lab_root / "benchmarks"
    found = False
    if plain_dir(base):
        for folder in sorted(base.iterdir(), reverse=True):
            if not BENCH_ID.fullmatch(folder.name) or not plain_dir(folder) or not plain_file(folder / "results.json"):
                continue
            found = True
            try:
                batch = jsonio.read(folder / "results.json")
                count = sum(r["status"] in ("pass", "loss") for r in batch["trials"])
                total = batch["requested"]
                state = batch.get("stopped") or ("finished" if count == total else "unfinished")
                out.say("%s  %d/%d scored  %s" % (folder.name, count, total, state))
            except (ValueError, TypeError, KeyError, OSError, AttributeError):
                out.say("%s  unreadable" % folder.name)
    if not found:
        out.say("no saved benchmarks")
    return 0


def observation(ns):
    if ns.observe is None and not ns.where:
        return None
    need(ns.compare and ns.observe and re.fullmatch(r"autopilot\.[A-Za-z][A-Za-z0-9_]{0,63}", ns.observe),
         "use --compare BEFORE AFTER --observe autopilot.EVENT")
    fields = {}
    for term in ns.where or []:
        name, _, value = term.partition("=")
        need(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name) and name not in fields and value.strip(),
             "use --where FIELD=VALUE once per field")
        fields[name] = value
    return dict(kind=ns.observe, fields=fields)


def field_text(value):
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) in (str, int, float):
        return str(value)


def observations(events, query, stages):
    """Count exact field text in gameplay only. Stop at the terminal event, even if logging continues."""
    count = 0
    playing = False
    completed = 0
    for e in events:
        kind, data = e["kind"], e.get("data") or {}
        if kind == "autopilot.begin":
            playing = True
        if not playing:
            continue
        if kind == "stage.complete":
            completed += 1
            if completed == stages:
                break
        if kind == query["kind"] and all(field_text(data.get(k)) == v for k, v in query["fields"].items()):
            count += 1
        if kind in ("run.gameover", "autopilot.hopeless") or (kind == "character.death" and data.get("player") is True):
            break
    return count


def archive(paths, ident, query=None, fights=False):
    # Regrade original finalized evidence. Never deserialize jobs or commands from a previous report.
    need(BENCH_ID.fullmatch(ident), "expected a benchmark folder ID")
    source = paths.lab_root / "benchmarks" / ident
    need(plain_dir(source.parent) and plain_dir(source) and plain_file(source / "plan.json")
         and plain_file(source / "results.json"), "no such benchmark")
    cases = saved_plan(source / "plan.json")
    need(not fights or type(cases[0]) is Case, "%s starts at the boss fight already, use --replay with its plan" % ident)
    try:
        record = jsonio.read(source / "results.json")
        need(isinstance(record, dict) and isinstance(record.get("trials"), list)
             and len(record["trials"]) <= len(cases) and record.get("requested", len(cases)) == len(cases),
             "no finished batch, use --replay with the saved plan")
        need(record.get("stopped") != "catalog unavailable", "the original roster was incomplete, start a new benchmark")
        rows = []
        seen = set()
        for case, trial in zip(cases, record["trials"]):
            key = trial.get("result")
            missing = trial.get("status") == "incomplete"
            if missing and key is None:
                rows.append(benchmark_report.measure(asdict(case), {}))
                continue
            need(isinstance(key, str) and key not in seen, "expected distinct archived results")
            seen.add(key)
            result = report.load(paths, key)
            row = benchmark_report.measure(asdict(case), result)
            need((missing or row["status"] != "incomplete") and row["result"] == key, "archived result no longer matches plan")
            if query and row["status"] != "incomplete":
                row["observed"] = observations(result["variants"][0]["events"], query, case.played)
            if fights and row["status"] != "incomplete":
                row["fights"] = benchmark_fights.read(result["variants"][0]["events"], key)
            rows.append(row)
        return cases, rows
    except (ValueError, OSError, TypeError, AttributeError, KeyError) as e:
        raise scenario.ScenarioError("cannot verify saved benchmark evidence") from e


def gather(paths, ns, out):
    """The boss fights that the recorded rounds of these benchmarks reached, each as a trial of its own."""
    need(not (ns.cross or any(x is not None for x in (ns.seed, ns.seeds, ns.maps, ns.stages, ns.survivors))),
         "a recorded fight brings its own survivor, seed, map and stage, so leave those settings out")
    repeat = repeats(ns)
    reached, trials = {}, {}        # a continued study holds the results of the one before it again
    for ident in ns.fights:
        for case, row in zip(*archive(paths, ident, fights=True)):
            if row["status"] == "incomplete":
                continue
            reached[row["result"]] = bool(row["fights"])
            for stage, fight in row["fights"]:
                trials[FightCase(case.survivor, case.seed, case.scene, stage, ns.speed or case.speed, fight)] = None
    without = sum(not some for some in reached.values())
    out.say("recorded rounds %d, boss fights %d%s" % (
        len(reached), len(trials), ", rounds without a usable one %d" % without if without else ""))
    need(trials, "none of these rounds gives a boss fight to start at")
    need(len(trials) * repeat <= MAX_TRIALS, "at most %d trials per benchmark" % MAX_TRIALS)
    return list(trials) * repeat


def compare(paths, ns, out, clean, query):
    before, after = ns.compare
    need(before != after, "use two different benchmark IDs")
    result = benchmark_compare.compare(ns.compare, archive(paths, before, query), archive(paths, after, query))
    missing = False
    if query:
        pairs = result["pairs"]
        a, b = (sum(p[side]["observed"] > 0 for p in pairs) for side in ("before", "after"))
        result["observation"] = dict(query, before_cases=a, after_cases=b)
        out.say("Matching events in %d before and %d after out of %d matched trials" % (a, b, len(pairs)))
        missing = not b
        if missing:
            out.say("No matching candidate event recorded. Check exposure, filters and instrumentation.")
    dest = folder(paths)
    benchmark_compare.write(dest, result, clean)
    counts = result["counts"]
    out.say("%d matched, %d improved, %d regressed, %d unchanged" %
            (len(result["pairs"]), counts.get("improved", 0), counts.get("regressed", 0), counts.get("unchanged", 0)))
    out.say("excluded %d before and %d after" % tuple(result["excluded"]))
    where = "Boss fight" if "fight" in result["pairs"][0]["case"] else "Stage 1"
    for kind, w in result["warning_pairs"].items():
        out.say("%s %s samples on both sides %d, before only %d, after only %d, neither %d" %
                (where, kind, w["both"], w["before_only"], w["after_only"], w["neither"]))
    out.say("comparison: lab/benchmarks/%s/index.html" % dest.name)
    return int(missing or bool(counts.get("regressed")))


def refresh(paths, ns, out, clean):
    cases, rows = archive(paths, ns.report)
    dest = folder(paths)
    scored = sum(r["status"] != "incomplete" for r in rows)
    jsonio.write_atomic(dest / "plan.json", [asdict(c) for c in cases])
    benchmark_report.write(dest, cases, rows, "paused" if scored < len(cases) else None, clean)
    out.say("verified %d of %d trials. Dashboard: lab/benchmarks/%s/index.html" % (scored, len(cases), dest.name))
    return 0


def run(ns, out, clean):
    query = observation(ns)
    if ns.list or ns.compare or ns.report is not None:
        need(not generating(ns) and ns.limit is None and not ns.dry_run and not ns.reuse_after_loss,
             "offline benchmark reports cannot take run settings")
        paths = config.load()
        if ns.list:
            return listing(paths, out)
        if ns.report is not None:
            return refresh(paths, ns, out, clean)
        return compare(paths, ns, out, clean, query)
    need(ns.limit is None or 1 <= ns.limit <= MAX_TRIALS, "choose a limit from 1 to %d" % MAX_TRIALS)
    if ns.resume is not None:
        need(not generating(ns), "a saved study already includes all the settings")
        cases, rows = archive(config.load(), ns.resume)
        discover = False
        out.say("verified %d of %d saved trials" % (sum(r["status"] != "incomplete" for r in rows), len(cases)))
    elif ns.fights:
        cases, rows, discover = gather(config.load(), ns, out), [], False
    else:
        cases, discover = plan(ns)
        rows = []
    todo = [i for i in range(len(cases)) if i >= len(rows) or rows[i]["status"] == "incomplete"]
    if ns.quick:
        out.say("Accelerated development checks at 3x. Confirm changes at 1x before release.")
    if ns.dry_run:
        if discover:
            out.say("Commando shown first. The live game will supply the rest of the survivor catalog.")
        if ns.limit:
            out.say("limited to %d new trials" % ns.limit)
        for i in todo[:ns.limit]:
            out.say(cases[i].label)
        return 0
    paths = config.load()
    dest = folder(paths)
    out.say("benchmark: lab/benchmarks/%s" % dest.name)
    stopped = None
    held = False
    jsonio.write_atomic(dest / "plan.json", [asdict(x) for x in cases])
    if rows:
        benchmark_report.write(dest, cases, rows, stopped, clean)
    # Bound memory even when a benchmark takes hundreds of rounds.
    remaining = ns.limit or MAX_TRIALS
    while todo:
        group = todo[:min(1 if discover else rounds.RUNS_PER_GAME, remaining)]
        todo = todo[len(group):]
        remaining -= len(group)
        jobs = []
        for i in group:
            case = cases[i]
            name = "bench-%s-%04d" % (dest.name[-8:], i + 1)
            path = dest / (name + ".yaml")
            with path.open("x", encoding="utf-8") as f:
                yaml.safe_dump(case.spec(name), f, sort_keys=False)
            jobs.append(rounds.Job(scenario.Scenario.load(path), reuse_after_loss=ns.reuse_after_loss))
        _, over = rounds.play(paths, jobs, say=out.progress)
        for job, i in zip(jobs, group):
            case = cases[i]
            rs = job.rs or {}
            if rs.get("held"):
                held = True
                out.say("run %s is held for your decision" % rs["held"]["run_id"])
            if job.refused:
                out.say("refused: %s" % job.refused)
            row = benchmark_report.measure(asdict(case), rs)
            rows[i:i+1] = [row]
            position = "roster trial" if discover else "%d/%d" % (i + 1, len(cases))
            what = case.label if "fight" in row else "%s %s seed %s" % (case.survivor, case.scene, case.seed)
            out.say("%s %s: %s" % (position, what, row["status"]))
        if held or over or any(rows[i]["status"] == "incomplete" for i in group):
            other = None if held else launcher.held_run(paths)     # it kept a game from starting, so no trial shows it
            if other is not None:
                held = True
                out.say(launcher.held_text(other))
            stopped = "held" if held else "incomplete"
            if over:
                out.say(over)
        if discover and not stopped:
            try:
                cases = expand(cases, jobs[0].rs["variants"][0]["events"])
                todo = list(range(1, len(cases)))
                out.say("expanded the survivor catalog to %d planned trials" % len(cases))
                jsonio.write_atomic(dest / "plan.json", [asdict(x) for x in cases])
                discover = False
            except scenario.ScenarioError as e:
                out.say(str(e))
                stopped = "catalog unavailable"
        if discover and stopped:
            # A Commando-only placeholder cannot stand in for the missing roster on resume.
            stopped = "catalog unavailable"
        if not stopped and todo and not remaining:
            stopped = "paused"
        benchmark_report.write(dest, cases, rows, stopped, clean)
        if stopped:
            break
    scored = sum(row["status"] != "incomplete" for row in rows)
    out.say("%d passed, %d lost, %d of %d scored. Dashboard: lab/benchmarks/%s/index.html" %
            (sum(r["status"] == "pass" for r in rows), sum(r["status"] == "loss" for r in rows),
             scored, len(cases), dest.name))
    if held:
        return 3
    if stopped == "paused":
        out.say("paused with %d left. Continue with rp benchmark --resume %s --limit %d" %
                (len(todo), dest.name, ns.limit))
        return 4
    return int(bool(stopped) or benchmark_report.mixed(rows) or any(row["status"] != "pass" for row in rows))
