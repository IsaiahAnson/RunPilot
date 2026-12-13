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
OUT = LAB / "wildborn"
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


def files(folder, pattern):
    return set(folder.glob(pattern)) if folder.exists() else set()


def saves_clean(rp, run):
    """Whether this run's saves are unchanged, by `rp status <run>`: the check at its end and, after a crash, the later one
    when Steam has settled. A game can close slowly, so a check that is still to come is waited for (IsaiahAnson/RunPilot#73).
    Anything but a plain yes is a no."""
    deadline = time.time() + LATE_WAIT_S
    while True:
        said = [x.split("M ", 1)[-1] for x in python(["bridge/rp.py", "status", run], cwd=rp).stdout.splitlines()]
        ended = next((i for i, x in enumerate(said) if x.startswith("run %s ended" % run)), None)
        waiting = (ended is None or any("is still to come" in x or "registry check is missing" in x for x in said)
                   or any(x.startswith("the lab is locked by run %s " % run) for x in said))
        if not waiting or time.time() > deadline:
            break
        time.sleep(5)
    rest = said[ended + 1:] if ended is not None else []
    return (ended is not None and said[ended].endswith(SAVES_OK)
            and all(x == "After Steam settled: still nothing changed." for x in rest))


def run_one(rp, watcher, scenario):
    n = 1
    while (OUT / ("%s-%d" % (scenario.stem, n))).exists():
        n += 1
    out = OUT / ("%s-%d" % (scenario.stem, n))
    out.mkdir(parents=True)
    profile = re.search(r"^profile:\n  name: (\S+)", scenario.read_text(encoding="utf-8"), re.M)[1]
    folder = LAB / "profiles" / profile / "BepInEx" / "WildbornSpike"
    traces, games = files(folder, "trace-*.jsonl"), files(LAB / "runs", "*")
    start = time.time()
    config = folder.parent / "config" / "com.Mentalize.WildbornSpike.cfg"
    before = config.read_bytes() if config.exists() else None
    try:
        r = python(["bridge/rp.py", "scenario", "run", scenario], cwd=rp)
    finally:   # wildborn_* commands save to it, and a scenario that stops halfway never puts them back
        if before is not None:
            config.write_bytes(before)
    (out / "rp.txt").write_text(r.stdout + "\n--- stderr\n" + r.stderr, encoding="utf-8")
    print("== %s: exit %d in %.0f s" % (out.name, r.returncode, time.time() - start))
    print("\n".join((r.stdout + r.stderr).strip().splitlines()[-12:]), flush=True)
    # every launch made a folder, also one the scenario replaced with a second attempt: 20261212-223627-wildborn-default
    played = sorted(x for x in files(LAB / "runs", "*") - games if "-%s-" % profile in x.name)
    unclean = [x.name for x in played if not saves_clean(rp, x.name)]
    if unclean or not played:
        print("stopped: no clean save check after %s (%s). Read %s before anything else"
              % (out.name, ", ".join(unclean) or "nothing was launched", out / "rp.txt"), flush=True)
        raise SystemExit(UNCLEAN)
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
        if not report.exists():
            print("the watcher wrote no report: " + graded.stderr.strip()[-300:])
            return 1
        got = rows(report)
        print(", ".join("%s %d" % (k, [x[2] for x in got].count(k)) for k in KINDS), flush=True)
        for number, check, kind, why in got:
            if kind == "FAIL":
                print("  FAIL %s %s: %s" % (number, check, why[:200]), flush=True)
                failed = 1
    if not new:
        print("no trace: Wildborn didn't start a run")
        return 1
    return max(r.returncode, failed)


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
