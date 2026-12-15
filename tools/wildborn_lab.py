"""Runs Wildborn's scenarios in the lab and grades the mod's own trace with Wildborn's watcher.

    python -B -I tools/wildborn_lab.py run <wildborn worktree> <scenario.yaml> ... [--times N]
    python -B -I tools/wildborn_lab.py table [name prefix ...]

RunPilot's own checks only say that a scenario played and that nothing broke. The numbers (how far, how fast, which
skill) are in the trace Wildborn writes in the lab profile, which RunPilot doesn't collect. `run` copies each new trace
and the game's log to <lab>/wildborn/<scenario>-<n>/ and writes the watcher's report beside them. `table` merges those
reports: one line per check that any run failed or flagged, then the totals. A run without a clean save check ends the
whole series.
"""
import argparse
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "bridge"))
from runpilot import config, profiles, scenario as scenarios  # noqa: E402
ROW = re.compile(r"\| (\d+) \| (.*?) \| \*\*(PASS|LOOK|FAIL|NO DATA)\*\* \| ?(.*?) ?\|$")
KINDS = ("PASS", "LOOK", "FAIL", "NO DATA")
SAVES_OK = "Your saves and settings didn't change"
LATE_WAIT_S = 600
UNCLEAN = 3   # the exit code for it, so that a batch can tell it from a failed row


def python(args, **kw):
    return subprocess.run([sys.executable, "-B", "-I"] + [str(a) for a in args], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def rows(report):
    return [m.groups() for m in map(ROW.match, report.read_text(encoding="utf-8").splitlines()) if m]


def usable(report, exit_code):
    # A scenario exercises only some checks in the full watcher catalog.
    # It must still produce at least one observation, and no failed checks.
    if exit_code:
        return False
    try:
        seen = {row[2] for row in rows(report)}
    except (OSError, UnicodeError):
        return False
    return "FAIL" not in seen and bool(seen & {"PASS", "LOOK"})


def lab_path(paths, *parts):
    target = config.assert_writable(paths, paths.lab_root.joinpath(*parts))
    if not target.is_relative_to(paths.lab_root.resolve()):
        raise config.UnsafePathError("Wildborn output must stay in the lab")
    return target


def files(folder, pattern):
    return set(folder.glob(pattern)) if folder.exists() else set()


def saves_clean(rp, run):
    """Whether this run's saves are unchanged, by `rp status <run>`: the check at its end and, after a crash, the later one
    when Steam has settled. A game can close slowly, so a check that is still to come is waited for (IsaiahAnson/RunPilot#73).
    Anything but a plain yes is a no."""
    deadline = time.time() + LATE_WAIT_S
    while True:
        result = python(["bridge/rp.py", "status", run], cwd=rp)
        if result.returncode:
            return False
        said = [x.split("M ", 1)[-1] for x in result.stdout.splitlines()]
        ended = next((i for i, x in enumerate(said) if x.startswith("run %s ended" % run)), None)
        waiting = (ended is None or any("is still to come" in x or "registry check is missing" in x for x in said)
                   or any(x.startswith("the lab is locked by run %s " % run) for x in said))
        if not waiting:
            break
        if time.time() >= deadline:
            return False
        time.sleep(5)
    rest = said[ended + 1:] if ended is not None else []
    return (ended is not None and said[ended].endswith(SAVES_OK)
            and all(x == "After Steam settled: still nothing changed." for x in rest))


def run_one(rp, watcher, scenario, paths):
    profile = scenarios.Scenario.load(scenario).profile["name"]
    profiles.check_name(profile)
    n = 1
    root = lab_path(paths, "wildborn")
    while (root / ("%s-%d" % (scenario.stem, n))).exists():
        n += 1
    out = root / ("%s-%d" % (scenario.stem, n))
    out.mkdir(parents=True)
    pending = out / "incomplete"
    pending.write_text("No verified result yet.", encoding="utf-8")
    folder = lab_path(paths, "profiles", profile, "BepInEx", "WildbornSpike")
    runs = lab_path(paths, "runs")
    traces, games = files(folder, "trace-*.jsonl"), files(runs, "*")
    start = time.time()
    settings = ("profiles", profile, "BepInEx", "config", "com.Mentalize.WildbornSpike.cfg")
    cfg = lab_path(paths, *settings)
    before = cfg.read_bytes() if cfg.exists() else None
    r = python(["bridge/rp.py", "scenario", "run", scenario], cwd=rp)
    (out / "rp.txt").write_text(r.stdout + "\n--- stderr\n" + r.stderr, encoding="utf-8")
    print("== %s: exit %d in %.0f s" % (out.name, r.returncode, time.time() - start))
    print("\n".join((r.stdout + r.stderr).strip().splitlines()[-12:]), flush=True)
    # every launch made a folder, also one the scenario replaced with a second attempt: 20261212-223627-wildborn-default
    played = sorted(x for x in files(runs, "*") - games if "-%s-" % profile in x.name)
    unclean = [x.name for x in played if not saves_clean(rp, x.name)]
    if unclean or not played:
        print("stopped: no clean save check after %s (%s). Read %s before anything else"
              % (out.name, ", ".join(unclean) or "nothing was launched", out / "rp.txt"), flush=True)
        raise SystemExit(UNCLEAN)
    # Do not touch a config while a game is held or its checks are pending.
    if before is not None:
        lab_path(paths, *settings).write_bytes(before)
    if SAVES_OK not in r.stdout:
        print("the save check came late and is clean, so RunPilot counts this run as failed (RunPilot#73)")
    time.sleep(3)  # the run's log is copied as the game closes
    logs = []
    for game in played:   # one per variant
        for found in game.rglob("LogOutput.log"):
            logs.append(out / ("LogOutput-%s.log" % game.name.split("-", 3)[-1]))
            shutil.copy2(found, logs[-1])
    new, failed = sorted(files(folder, "trace-*.jsonl") - traces), 0
    for trace in new:
        shutil.copy2(trace, out / trace.name)
        report = out / (trace.stem + ".report.md")
        log = [x for x in logs if trace.name in x.read_text(encoding="utf-8", errors="replace")]   # its "Trace: ..." line
        graded = python([watcher, "report", out / trace.name, "--out", report] + (["--log", log[0]] if log else []))
        if not usable(report, graded.returncode):
            print("the watcher failed or gave no usable result for " + trace.name)
            failed = 1
        try:
            got = rows(report)
        except (OSError, UnicodeError):
            return 1
        print(", ".join("%s %d" % (k, [x[2] for x in got].count(k)) for k in KINDS), flush=True)
        for number, check, kind, why in got:
            if kind == "FAIL":
                print("  FAIL %s %s: %s" % (number, check, why[:200]), flush=True)
                failed = 1
    if not new:
        print("no trace: Wildborn didn't start a run")
        return 1
    if r.returncode == 0 and not failed:
        pending.unlink()
    return 1 if r.returncode or failed else 0


def table(root, prefixes):
    checks, names = {}, []
    failed = False
    for folder in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime) if root.exists() else []:
        if prefixes and not folder.name.startswith(tuple(prefixes)):
            continue
        if not folder.is_dir():
            continue
        reports = sorted(folder.glob("*.report.md"))
        if not reports or (folder / "incomplete").exists():
            print("Unverified run: " + folder.name)
            failed = True
        for report in reports:
            names.append(folder.name)
            if not usable(report, 0):
                failed = True
            try:
                got = rows(report)
            except (OSError, UnicodeError):
                continue
            for number, check, kind, why in got:
                checks.setdefault((int(number), check), []).append((folder.name, kind, why))
    totals: dict[str, int] = dict.fromkeys(KINDS, 0)
    for (number, check), got in sorted(checks.items()):
        seen = {kind for _, kind, _ in got}
        worst = next((k for k in ("FAIL", "LOOK", "PASS") if k in seen), "NO DATA")
        totals[worst] += 1
        if worst in ("FAIL", "LOOK"):
            print("%s %d %s" % (worst, number, check))
            for name, kind, why in got:
                if kind != "NO DATA":
                    print("    %-26s %-5s %s" % (name, kind, why[:330]))
    print("runs: " + (", ".join(names) or "none"))
    print("checks, by their worst run: " + ", ".join("%s %d" % (k, totals[k]) for k in KINDS))
    return 0 if names and not failed else 1


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Run Wildborn's scenarios in the lab and grade its trace.")
    sub = p.add_subparsers(dest="do", required=True)
    r = sub.add_parser("run")
    r.add_argument("wildborn", type=Path, help="the Wildborn worktree the lab's build came from")
    r.add_argument("scenarios", type=Path, nargs="+")
    r.add_argument("--times", type=int, default=1)
    r.add_argument("--runpilot", type=Path, default=REPO, help="the RunPilot checkout whose build is in the lab profile")
    t = sub.add_parser("table")
    t.add_argument("prefixes", nargs="*")
    a = p.parse_args()
    paths = config.load()
    if a.do == "table":
        return table(lab_path(paths, "wildborn"), a.prefixes)
    if a.times < 1:
        p.error("--times must be positive")
    watcher = (a.wildborn / "tools" / "wildborn_watch.py").resolve()
    scenarios = [s.resolve() for s in a.scenarios]
    for path in [watcher] + scenarios:
        if not path.is_file():
            p.error("no such file: %s" % path)
    return max(run_one(a.runpilot.resolve(), watcher, s, paths) for s in scenarios for _ in range(a.times))


if __name__ == "__main__":
    sys.exit(main())
