"""Runs the bridge's test files side by side, each in a Python process of its own.

    python -B -I tools/bridge_tests.py [--jobs N] [test_rounds test_cli ...]

It runs every bridge/tests/test*.py, or only the ones named, N at a time: half the processors, at most 8, unless
--jobs says otherwise. The slowest of the last runs start first. Their times are kept in
data/bridge-test-times.json, which git ignores; without it the longest files go first.

A file whose tests need something there is only one of on the PC, or measure time, has a line of its own that says
so: ALONE = "why". Such files run one at a time, in a queue next to the others.

Each file gets a line when it ends: its name, tests and seconds. Its output is shown only when it fails, and then
all of it. A file fails when a test does, but also when it can't be imported, runs no test, ends without unittest's
summary or is still running after LIMIT_S. Exit 0 when every file passed, else 1. Ctrl+C ends the files that still
run and shows what they have said so far.
"""

import argparse
import collections
import contextlib
import ctypes
import json
import locale
import os
import re
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "bridge" / "tests"
TIMES = ROOT / "data" / "bridge-test-times.json"
MAX_JOBS = 8
LIMIT_S = 600          # the slowest file takes about a minute on a busy PC
LOOK_S = 0.05          # how often the running files are looked at

# unittest's last lines. The last match counts: a test may print the summary of a run of its own.
_SUMMARY = re.compile(r"^Ran (\d+) tests? in [\d.]+s\n\n(OK|FAILED|NO TESTS RAN)(?: \((.*)\))?$", re.M)
# What unittest -v writes once a test has run: that it passed, or, two spaces in, that one of its subtests was skipped.
_RAN = re.compile(r"^(?:.* \.\.\. )?(?:ok|expected failure)$|^  \w+ \(.* \.\.\. skipped ", re.M)
_ALONE = re.compile(r"^ALONE\s*=", re.M)

_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMITS = 9   # JobObjectExtendedLimitInformation

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateJobObjectW.restype = wintypes.HANDLE
_k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
_k32.SetInformationJobObject.restype = wintypes.BOOL
_k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_k32.AssignProcessToJobObject.restype = wintypes.BOOL
_k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_k32.CloseHandle.restype = wintypes.BOOL
_k32.CloseHandle.argtypes = [wintypes.HANDLE]


class _JobLimits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION; only flags is used."""
    _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("working_set", ctypes.c_size_t * 2),
                ("processes", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2),
                ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


Result = collections.namedtuple("Result", "name tests skipped seconds why output")     # why is None when it passed


class TestFile:
    """A test file's process, in a Windows job of its own. Closing the job ends whatever is in it: the file, the
    programs it started, and theirs. Windows closes it too when this runner goes away, however that happens.

    A program started through WMI is not in it, because Windows starts that one itself. A test that needs one gives
    it an end of its own."""

    def __init__(self, name):
        self.name, self.began = name, time.monotonic()
        self._job = _k32.CreateJobObjectW(None, None)
        limits = _JobLimits(flags=_KILL_ON_JOB_CLOSE)
        if not self._job or not _k32.SetInformationJobObject(self._job, _EXTENDED_LIMITS, ctypes.byref(limits),
                                                             ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        # -u, so that what a test printed is in the log, and in its place, even when the file has to be ended, and -v,
        # so that the log names the test it was in. A log file rather than a pipe, because a program that a test left
        # behind would keep a pipe open. Windows deletes it with its last handle, so it can't stay behind either.
        self._log = tempfile.TemporaryFile("w+", prefix="rp-tests-", encoding=locale.getencoding(), errors="replace")
        self._process = subprocess.Popen(
            [sys.executable, "-B", "-I", "-u", "-m", "unittest", "discover", "-v", "-s", "bridge/tests", "-t", "bridge",
             "-p", name + ".py"], cwd=ROOT, env=dict(os.environ, NO_COLOR="1"), stdin=subprocess.DEVNULL,
            stdout=self._log, stderr=subprocess.STDOUT)
        if not _k32.AssignProcessToJobObject(self._job, int(self._process._handle)):
            error = ctypes.WinError(ctypes.get_last_error())
            self._process.kill()
            raise error

    def result(self):
        """None while the file runs, else its Result. One that has run for LIMIT_S is ended."""
        code, seconds = self._process.poll(), time.monotonic() - self.began
        if code is None and seconds < LIMIT_S:
            return None
        output = self.end()
        tests, skipped, why = verdict(output, code)
        return Result(self.name, tests, skipped, seconds, why, output)

    def end(self):
        """Ends whatever still runs, and returns all that the file has said."""
        self._process.kill()               # nothing happens to one that has ended
        _k32.CloseHandle(self._job)
        self._process.wait()
        with self._log as log:
            log.seek(0)
            return log.read()


def verdict(output, code):
    """(tests, skipped, why it failed or None) from a file's output and exit code; no code means it was ended."""
    found = _SUMMARY.findall(output)
    count, word, notes = found[-1] if found else (0, "", "")
    skipped = re.search(r"skipped=(\d+)", notes)
    tests, skipped = int(count), int(skipped.group(1)) if skipped else 0
    if code is None:
        why = "ended after %d s" % LIMIT_S
    elif not found:
        why = "no summary, exit code %d" % code
    elif word == "FAILED":
        why = notes
    elif not tests or tests <= skipped and not _RAN.search(output):     # a class or a subtest is one more skip, no test
        why = "no test ran"
    else:
        why = "exit code %d" % code if code else None
    return tests, skipped, why


def default_jobs(processors):
    return max(1, min(MAX_JOBS, (processors or 1) // 2))


def read_times():
    """{file: seconds} of the last runs, empty when there is no readable list."""
    try:
        times = json.loads(TIMES.read_text(encoding="utf-8"))
        return {name: float(seconds) for name, seconds in times.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def keep_times(new):
    """Adds the new times to the list. They only make the next run faster, so a list that can't be written is let go."""
    tmp = TIMES.with_name("%s.%d.tmp" % (TIMES.name, os.getpid()))
    with contextlib.suppress(OSError):
        TIMES.parent.mkdir(exist_ok=True)
        tmp.write_text(json.dumps(dict(read_times(), **new), indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, TIMES)
    with contextlib.suppress(OSError):
        tmp.unlink()


def slowest_first(names, times):
    """Files without a time come first, the longest of them at the front: any of them may be slow."""
    return sorted(names, key=lambda n: (n in times, -times.get(n, (TESTS / (n + ".py")).stat().st_size)))


def alone_files(names):
    """The ones among names with an ALONE = "why" line. It is read from the text: importing a test file here could
    do anything."""
    return {n for n in names if _ALONE.search((TESTS / (n + ".py")).read_text(encoding="utf-8", errors="replace"))}


def next_file(waiting, running, alone):
    """The file to start now, or None when the ones left have to wait for the one of alone that is running. The queue
    of those goes first: running more files at once can't make it shorter."""
    if any(file.name in alone for file in running):
        waiting = [name for name in waiting if name not in alone]
    return next((name for name in waiting if name in alone), waiting[0] if waiting else None)


def play(names, jobs):
    """Runs the files, at most jobs at a time. Returns their Results, or None after Ctrl+C. Whatever ends this ends
    the files that still run."""
    waiting, running, results, alone = slowest_first(names, read_times()), [], [], alone_files(names)
    try:
        while waiting or running:
            while len(running) < jobs and (name := next_file(waiting, running, alone)):
                waiting.remove(name)
                running.append(TestFile(name))
            time.sleep(LOOK_S)
            for file in list(running):
                result = file.result()
                if result is not None:
                    running.remove(file)
                    results.append(result)
                    show(result, max(map(len, names)))
    except KeyboardInterrupt:
        results = None
    finally:
        said = [(file.name, file.end()) for file in running]
    if results is None:
        for name, output in said:
            show_output(name, output)
        print("Stopped. Ended: %s." % ", ".join(name for name, _ in said))
    return results


def show(r, width):
    print("%-*s %4d test%s %6.1f s%s%s" % (width, r.name, r.tests, " " if r.tests == 1 else "s", r.seconds,
                                           "  %d skipped" % r.skipped if r.skipped else "",
                                           "  FAILED: %s" % r.why if r.why else ""))
    if r.why:
        show_output(r.name, r.output)


def show_output(name, output):
    print("---- the output of %s ----\n%s\n---- end of %s ----" % (name, output.rstrip("\n"), name))


def pick(asked):
    """(the files to run, None), or (None, why nothing runs)."""
    found = sorted(TESTS.rglob("test*.py"))
    known = [f.stem for f in found if f.parent == TESTS]
    deeper = [str(f.relative_to(TESTS)) for f in found if f.parent != TESTS]
    if not known:
        return None, "There are no test files in %s." % TESTS.relative_to(ROOT)
    if deeper:
        return None, "Test files belong in %s itself; these would be left out: %s." % (TESTS.relative_to(ROOT),
                                                                                      ", ".join(deeper))
    names = list(dict.fromkeys(name.removesuffix(".py") for name in asked)) or known
    unknown = [name for name in names if name not in known]
    if unknown:
        return None, "No bridge test file named %s. There are: %s." % (", ".join(unknown), ", ".join(known))
    return names, None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bridge_tests", description="Runs the bridge's test files side by side.")
    ap.add_argument("names", nargs="*", metavar="test_x", help="only these files")
    ap.add_argument("--jobs", type=int, default=default_jobs(os.cpu_count()),
                    help="how many run at a time (%(default)s)")
    args = ap.parse_args(argv)
    names, problem = pick(args.names)
    if problem:
        print(problem)
        return 1
    jobs, began = max(1, args.jobs), time.monotonic()
    results = play(names, jobs)
    if results is None:
        return 1
    keep_times({r.name: round(r.seconds, 1) for r in results if r.why is None})
    failed, skipped = [r for r in results if r.why], sum(r.skipped for r in results)
    print("Ran %d tests in %d file%s in %.1f s, %d at a time: %s%s" % (
        sum(r.tests for r in results), len(results), "" if len(results) == 1 else "s", time.monotonic() - began, jobs,
        "%d failed" % len(failed) if failed else "OK", ", %d skipped" % skipped if skipped else ""))
    if failed:
        print("Failed files: " + ", ".join("%s (%s)" % (r.name, r.why) for r in failed))
    return 1 if failed else 0


if __name__ == "__main__":
    # A test's output can hold characters this console can't show; they must not stop the run.
    sys.stdout.reconfigure(errors="backslashreplace", line_buffering=True)
    sys.exit(main())
