"""Reproducible autopilot trials. Only rounds.play may start a game."""
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
import random
import re
import uuid

import yaml

from . import benchmark_report, config, jsonio, report, rounds, scenario
from .fsutil import plain_dir

DEFAULT_BODIES = ("CommandoBody", "HuntressBody", "MercBody")
DEFAULT_MAPS = ("golemplains", "blackbeach", "snowyforest")
MAX_TRIALS = 1000


def arguments(parser):
    s = parser.add_parser("benchmark", help="play a seed and survivor matrix, then write a dashboard and issue drafts")
    seeds = s.add_mutually_exclusive_group()
    seeds.add_argument("--seeds", type=int, metavar="N", help="draw N distinct random seeds (default 1)")
    seeds.add_argument("--seed", type=int, action="append", help="exact seed, repeat for a list")
    s.add_argument("--survivors", nargs="+", help="body names or all for the live survivor catalog")
    s.add_argument("--maps", nargs="+", help="opening scenes, rotated across seeds")
    s.add_argument("--cross", action="store_true", help="try every map for each seed and survivor")
    s.add_argument("--stages", type=int, choices=range(1, 6), help="number of stages to clear (default 1)")
    s.add_argument("--speed", type=int, choices=(1, 2, 3), help="game speed (default 1)")
    source = s.add_mutually_exclusive_group()
    source.add_argument("--resume", metavar="ID", help="recheck completed results and continue in a new lab folder")
    source.add_argument("--replay", type=Path, help="replay a saved plan.json, including its original speed")
    s.add_argument("--dry-run", action="store_true", help="show the planned trials without launching")


def need(ok, why):
    if not ok:
        raise scenario.ScenarioError(why)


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

    def spec(self, name):
        # Use the normal scenario reader, profile preparation, launch guards and checks.
        goal = self.stages + 1
        checks = [{"saves_unchanged": {}}, {"single_player": {}}, {"pc_untouched": {}},
                  {"event": {"kind": "input.owner", "match": {"owner": "Autopilot"}, "min": 1}},
                  {"event": {"kind": "stage.start", "min": goal}},
                  {"event": {"kind": "stage.complete", "min": self.stages}},
                  {"event": {"kind": "boss.defeated", "min": self.stages}},
                  {"event": {"kind": "run.gameover", "max": 0}}]
        play = [{"wait": {"seconds": 2}}, {"mark": "start"},
                {"autopilot": {"until": {"stage": goal}, "timeout_s": 850 * self.stages,
                               "speed": self.speed, "loot": "full"}}]
        return {"name": name, "profile": {"name": "smoke", "kind": "minimal", "source": "Default", "packages": []},
                "run": {"survivor": self.survivor, "stage": self.scene, "seed": self.seed, "pod": False,
                        "difficulty": "Easy", "level": "L0"},
                "phases": {"play": play}, "checks": {"all": checks}}


def plan(ns, saved=None):
    if ns.replay or saved:
        need(not any(x is not None for x in (ns.seed, ns.seeds, ns.maps, ns.stages, ns.survivors, ns.speed))
             and not ns.cross, "a replay already includes all the settings")
        try:
            data = jsonio.read(saved or ns.replay)
            need(isinstance(data, list) and 1 <= len(data) <= MAX_TRIALS, "expected a nonempty benchmark plan")
            return [Case(**row) for row in data], False
        except (TypeError, ValueError, OSError) as e:
            raise scenario.ScenarioError("cannot read the benchmark plan") from e
    if ns.seed:
        seeds = ns.seed
    else:
        count = ns.seeds if ns.seeds is not None else 1
        need(1 <= count <= MAX_TRIALS, "choose 1 to %d seeds" % MAX_TRIALS)
        seeds = random.SystemRandom().sample(range(10000, 1000000), count)
    maps = ns.maps or DEFAULT_MAPS
    bodies = ns.survivors or DEFAULT_BODIES
    discover = bodies == ["all"]
    need(discover or "all" not in bodies, "use all on its own")
    if discover:
        bodies = ["CommandoBody"]
    need(len(seeds) * len(bodies) * (len(maps) if ns.cross else 1) <= MAX_TRIALS,
         "at most %d trials per benchmark" % MAX_TRIALS)
    return [Case(body, seed, scene, ns.stages or 1, ns.speed or 1)
            for i, seed in enumerate(seeds)
            for scene in (maps if ns.cross else [maps[i % len(maps)]])
            for body in bodies], discover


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


def resume(paths, ns):
    # Regrade original finalized evidence. Never deserialize jobs or commands from a previous report.
    need(re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{8}", ns.resume), "expected a benchmark folder ID")
    source = paths.lab_root / "benchmarks" / ns.resume
    need(plain_dir(source) and plain_dir(source.parent), "no such benchmark")
    cases, _ = plan(ns, source / "plan.json")
    try:
        record = jsonio.read(source / "results.json")
        need(isinstance(record, dict) and isinstance(record.get("trials"), list),
             "no finished batch, use --replay with the saved plan")
        need(record.get("stopped") != "catalog unavailable", "the original roster was incomplete, start a new benchmark")
        rows = []
        seen = set()
        for case, trial in zip(cases, record["trials"]):
            if trial.get("status") == "incomplete":
                break
            key = trial.get("result")
            need(isinstance(key, str) and key not in seen, "expected distinct archived results")
            seen.add(key)
            result = report.load(paths, key)
            row = benchmark_report.measure(asdict(case), result)
            need(row["status"] != "incomplete" and row["result"] == key, "archived result no longer matches plan")
            rows.append(row)
        return cases, rows
    except (ValueError, OSError, TypeError, AttributeError, KeyError) as e:
        raise scenario.ScenarioError("cannot verify saved benchmark evidence") from e


def run(ns, out, clean):
    if ns.resume:
        cases, rows = resume(config.load(), ns)
        discover = False
        out.say("verified %d of %d saved trials" % (len(rows), len(cases)))
    else:
        cases, discover = plan(ns)
        rows = []
    if ns.dry_run:
        if discover:
            out.say("Commando shown first. The live game will supply the rest of the survivor catalog.")
        for sc in cases[len(rows):]:
            out.say("%s on %s seed %d, clear %d at %dx" % (sc.survivor, sc.scene, sc.seed, sc.stages, sc.speed))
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
    while len(rows) < len(cases):
        offset = len(rows)
        group = cases[offset:offset + (1 if discover else 4)]
        jobs = []
        for n, case in enumerate(group, offset + 1):
            name = "bench-%s-%04d" % (dest.name[-8:], n)
            path = dest / (name + ".yaml")
            with path.open("x", encoding="utf-8") as f:
                yaml.safe_dump(case.spec(name), f, sort_keys=False)
            jobs.append(rounds.Job(scenario.Scenario.load(path)))
        _, over = rounds.play(paths, jobs, say=out.progress)
        for job, case in zip(jobs, group):
            rs = job.rs or {}
            if rs.get("held"):
                held = True
                out.say("run %s is held for your decision" % rs["held"]["run_id"])
            if job.refused:
                out.say("refused: %s" % job.refused)
            row = benchmark_report.measure(asdict(case), rs)
            rows.append(row)
            out.say("%d/%d %s %s seed %s: %s" % (len(rows), len(cases), case.survivor,
                                                 case.scene, case.seed, row["status"]))
        if held or over or any(r["status"] == "incomplete" for r in rows[offset:]):
            stopped = "held" if held else "incomplete"
            if over:
                out.say(over)
        if discover and not stopped:
            try:
                cases = expand(cases, jobs[0].rs["variants"][0]["events"])
                jsonio.write_atomic(dest / "plan.json", [asdict(x) for x in cases])
                discover = False
            except scenario.ScenarioError as e:
                out.say(str(e))
                stopped = "catalog unavailable"
        benchmark_report.write(dest, cases, rows, stopped, clean)
        if stopped:
            break
    out.say("%d/%d trials passed. Dashboard: lab/benchmarks/%s/index.html" %
            (sum(row["status"] == "pass" for row in rows), len(cases), dest.name))
    if held:
        return 3
    return int(bool(stopped) or benchmark_report.mixed(rows) or any(row["status"] != "pass" for row in rows))
