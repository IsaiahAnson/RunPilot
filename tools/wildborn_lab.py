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
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LAB = Path(os.environ["USERPROFILE"]) / "RoR2TestLab"
TRACES = LAB / "profiles" / "wildborn" / "BepInEx" / "WildbornSpike"
OUT = LAB / "wildborn"
ROW = re.compile(r"\| (\d+) \| (.*?) \| \*\*(PASS|LOOK|FAIL|NO DATA)\*\* \| ?(.*?) ?\|$")
KINDS = ("PASS", "LOOK", "FAIL", "NO DATA")
SAVES_OK = "Your saves and settings didn't change"


def python(args, **kw):
    return subprocess.run([sys.executable, "-B", "-I"] + [str(a) for a in args], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def rows(report):
    return [m.groups() for m in map(ROW.match, report.read_text(encoding="utf-8").splitlines()) if m]


def files(folder, pattern):
    return set(folder.glob(pattern)) if folder.exists() else set()


def run_one(rp, watcher, scenario):
    n = 1
    while (OUT / ("%s-%d" % (scenario.stem, n))).exists():
        n += 1
    out = OUT / ("%s-%d" % (scenario.stem, n))
    out.mkdir(parents=True)
    traces, games = files(TRACES, "trace-*.jsonl"), files(LAB / "runs", "*")
    start = time.time()
    r = python(["bridge/rp.py", "scenario", "run", scenario], cwd=rp)
    (out / "rp.txt").write_text(r.stdout + "\n--- stderr\n" + r.stderr, encoding="utf-8")
    print("== %s: exit %d in %.0f s" % (out.name, r.returncode, time.time() - start))
    print("\n".join((r.stdout + r.stderr).strip().splitlines()[-12:]), flush=True)
    if SAVES_OK not in r.stdout:
        raise SystemExit("stopped: no clean save check after %s. Read %s before anything else" % (out.name, out / "rp.txt"))
    time.sleep(3)  # the run's log is copied as the game closes
    log = []
    for game in files(LAB / "runs", "*") - games:
        for found in game.rglob("LogOutput.log"):
            shutil.copy2(found, out / "LogOutput.log")
            log = ["--log", out / "LogOutput.log"]
    new = sorted(files(TRACES, "trace-*.jsonl") - traces)
    for trace in new:
        shutil.copy2(trace, out / trace.name)
        report = out / (trace.stem + ".report.md")
        graded = python([watcher, "report", out / trace.name, "--out", report] + log)
        if not report.exists():
            print("the watcher wrote no report: " + graded.stderr.strip()[-300:])
            return 1
        got = [x[2] for x in rows(report)]
        print(", ".join("%s %d" % (k, got.count(k)) for k in KINDS), flush=True)
    if not new:
        print("no trace: Wildborn didn't start a run")
        return 1
    return r.returncode


def table(prefixes):
    checks, names = {}, []
    for folder in sorted(OUT.iterdir(), key=lambda p: p.stat().st_mtime) if OUT.exists() else []:
        if prefixes and not folder.name.startswith(tuple(prefixes)):
            continue
        for report in sorted(folder.glob("*.report.md")):
            names.append(folder.name)
            for number, check, kind, why in rows(report):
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
    return 0 if names else 1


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
    if a.do == "table":
        return table(a.prefixes)
    watcher = (a.wildborn / "tools" / "wildborn_watch.py").resolve()
    scenarios = [s.resolve() for s in a.scenarios]
    for path in [watcher] + scenarios:
        if not path.is_file():
            p.error("no such file: %s" % path)
    return max(run_one(a.runpilot.resolve(), watcher, s) for s in scenarios for _ in range(a.times))


if __name__ == "__main__":
    sys.exit(main())
