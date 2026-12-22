"""tools/bridge_tests.py and tools/run_tests.ps1, on small test files and a stand-in for dotnet planted in a temp folder.

The copies of the two tools there take that folder for the repo, so nothing is ever planted in the repo's own tests."""

import contextlib
import ctypes
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from runpilot import fsutil, procs

REPO = Path(__file__).resolve().parents[2]
# A test that starts a program of its own, writes both their pids to pids.txt and waits for it: it never ends by itself.
HANGS = """
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
print("waiting for a program")
(ROOT / "pids.tmp").write_text("%d %d" % (os.getpid(), child.pid))
(ROOT / "pids.tmp").rename(ROOT / "pids.txt")
child.wait()
"""
# A class that skips itself. unittest counts that as one skip and no test.
NO_PAD = """
class Rest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raise unittest.SkipTest("no pad")

    def test_rest(self):
        pass
"""
# Two tests with this body pass only while both files run: each waits for the other one's mark.
MEETS = """
(ROOT / "{me}").touch()
until = time.monotonic() + 60
while not (ROOT / "{other}").exists():
    self.assertLess(time.monotonic(), until, "{other} isn't running")
    time.sleep(0.02)
"""


# Stands in for dotnet: each project built once, each suite run once. A build leaves a file with its arguments, named
# after the project. A suite waits until all the SUITES run, and then for the ones
# that are shown after it, so they end in the opposite order. The one named in LONG has 6 MB to say before that. The one
# named in STUCK begins one more line, and ends only when the cmd.exe it runs in is ended.
DOTNET = """
import _winapi, os, sys, time
from pathlib import Path
HERE = Path(__file__).parent
BUILD = sys.argv[1] == "build"
WHAT = "build " + Path(sys.argv[2]).stem if BUILD else sys.argv[sys.argv.index("--only") + 1]
SUITES = os.environ["SUITES"].split(",")


def wait_for(names):
    until = time.monotonic() + 60
    while not all((HERE / name).exists() for name in names):
        if time.monotonic() > until:
            sys.exit(WHAT + " waited for " + " and ".join(names))
        time.sleep(0.02)


with open(HERE / WHAT, "x") as mark:
    mark.write(" ".join(sys.argv[1:]) if BUILD else str(os.getpid()))
if not BUILD:
    wait_for(SUITES)
    wait_for([name + ".said" for name in SUITES[SUITES.index(WHAT) + 1:]])
    stuck, long = WHAT == os.environ["STUCK"], WHAT == os.environ["LONG"]
    sys.stdout.buffer.write(b"a line\\r\\n" * (800000 * long))
    sys.stdout.buffer.write(b"PASS \\x81\\xff\\r\\nRESULT " + WHAT.encode() + b"\\r\\n" + b"half a line" * stuck)
    sys.stdout.flush()
    sys.stderr.write("an error line of " + WHAT + "\\n")
    (HERE / (WHAT + ".said")).touch()
    if stuck:
        _winapi.WaitForSingleObject(_winapi.OpenProcess(0x100000, False, os.getppid()), 300000)
sys.exit(WHAT == os.environ["BROKEN"])
"""
HOST, TESTS = "build RunPilot.Unity.Host", "build RunPilot.Core.Tests"        # what it calls the two builds
# Runs a command in this process's own console, and presses Ctrl+C there once the file named first exists.
CTRL_C = """
import ctypes, subprocess, sys, time
from pathlib import Path
set_handler = ctypes.windll.kernel32.SetConsoleCtrlHandler
set_handler(None, False)                # whatever started the tests may be deaf to Ctrl+C, and that is inherited
command = subprocess.Popen(sys.argv[2:])
while command.poll() is None and not Path(sys.argv[1]).exists():
    time.sleep(0.05)
set_handler(None, True)
ctypes.windll.kernel32.GenerateConsoleCtrlEvent(0, 0)
command.wait()
"""


def planted(*bodies, top=""):
    """The text of a test file whose tests have these bodies."""
    lines = ["import os, subprocess, sys, time, unittest", "from pathlib import Path",
             "ROOT = Path(__file__).resolve().parents[2]", top, "class T(unittest.TestCase):"]
    for i, body in enumerate(bodies):
        lines += ["    def test_%d(self):" % i] + ["        " + line for line in body.strip().split("\n")]
    return "\n".join(lines) + "\n"


class Clock:
    """The real clock until begun() says the planted test is under way. From then on it is late by late_s, or
    sleep() raises, as it does when Ctrl+C is pressed."""

    def __init__(self, begun, late_s=0, raises=None):
        self.begun, self.late_s, self.raises = begun, late_s, raises

    def monotonic(self):
        return time.monotonic() + (self.late_s if self.begun() else 0)

    def sleep(self, seconds):
        if self.raises is not None and self.begun():
            raise self.raises
        time.sleep(seconds)


class ToolTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rp-tools-")
        self.addCleanup(fsutil.retrying, tmp.cleanup)
        self.root = Path(tmp.name)
        self.temp = self.root / "temp & more"
        self.temp.mkdir()
        self.tests = self.root / "bridge" / "tests"
        self.tests.mkdir(parents=True)
        (self.tests / "__init__.py").touch()
        (self.root / "tools").mkdir()
        for name in ("bridge_tests.py", "run_tests.ps1"):
            shutil.copyfile(REPO / "tools" / name, self.root / "tools" / name)
        self.times = self.root / "data" / "bridge-test-times.json"
        self.watched = []

    def plant(self, **files):
        for name, text in files.items():
            (self.tests / (name + ".py")).write_text(text, encoding="utf-8")

    def environment(self, **more):
        """What a tool here is started with, so that whatever it leaves in the temp folder goes away with the test's."""
        return dict(os.environ, TMP=str(self.temp), TEMP=str(self.temp), **more)

    def start(self, *argv):
        """The runner as its own process, the way run_tests.ps1 starts it."""
        return subprocess.Popen([sys.executable, "-B", "-I", str(self.root / "tools" / "bridge_tests.py"), *argv],
                                env=self.environment(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)

    def runner(self):
        """The runner's module, for a test that gives it another clock or reads one of its functions."""
        spec = importlib.util.spec_from_file_location("bridge_tests", self.root / "tools" / "bridge_tests.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def watch(self, pid):
        """Keeps a handle to a process, for assert_ended()."""
        process = procs.open_process(pid)
        self.addCleanup(process.close)
        self.watched.append(process)
        return process

    def assert_ended(self):
        """No watched process is left. One that has only just been ended may still hold its files and its folder."""
        self.assertEqual([process for process in self.watched if not process.wait(30000)], [])

    def line(self, out, name):
        """The one line that is about the file name."""
        found = [line for line in out.splitlines() if line.startswith(name + " ")]
        self.assertEqual(len(found), 1, out)
        return found[0]


class RunTests(ToolTestCase):
    def finish(self, process):
        out = process.communicate(timeout=300)[0]
        return process.returncode, out

    def test_a_line_for_each_file_and_the_totals(self):
        self.plant(test_one=planted("print('noise')", "pass"),
                   test_three=planted("pass", "self.skipTest('no pad')", "pass"))
        code, out = self.finish(self.start())
        self.assertEqual(code, 0, out)
        self.assertRegex(self.line(out, "test_one"), r"^test_one +2 tests +\d+\.\d s$")
        self.assertRegex(self.line(out, "test_three"), r"^test_three +3 tests +\d+\.\d s +1 skipped$")
        self.assertRegex(out.splitlines()[-1], r"^Ran 5 tests in 2 files in \d+\.\d s, \d at a time: OK, 1 skipped$")
        self.assertNotIn("noise", out)                           # a file that passes keeps its output to itself
        self.assertEqual(sorted(json.loads(self.times.read_text())), ["test_one", "test_three"])

    def test_every_broken_file_fails_the_run_and_shows_its_output(self):
        # Each is run alone with a file that passes, so nothing else can be the reason for the exit code.
        broken = {
            "test_fails": (planted("pass", "sys.stdout.buffer.write(b'\\x81\\xff')\nself.fail('planted')"),
                           "AssertionError: planted", "failures=1"),
            "test_unimportable": ("import nowhere_at_all\n", "No module named 'nowhere_at_all'", "errors=1"),
            "test_empty": ("import unittest\n", "NO TESTS RAN", "no test ran"),
            "test_skips_all": (planted("self.skipTest('no pad')"), "OK (skipped=1)", "no test ran"),
            "test_skips_class": (planted("self.skipTest('no pad')", top=NO_PAD), "OK (skipped=2)", "no test ran"),
            "test_dies": (planted("print('half way')\nos._exit(0)"), "half way", "no summary, exit code 0"),
            "test_dies_late": (planted("pass", top="import atexit; atexit.register(os._exit, 3)"), "OK", "exit code 3"),
        }
        self.plant(test_good=planted("pass"), **{name: text for name, (text, _, _) in broken.items()})
        started = {name: self.start(name, "test_good") for name in broken}
        for name, process in started.items():
            _, shown, why = broken[name]
            with self.subTest(name):
                code, out = self.finish(process)
                self.assertEqual(code, 1, out)
                self.assertIn("FAILED: " + why, self.line(out, name))
                self.assertIn(shown, out)
                self.assertNotIn("FAILED", self.line(out, "test_good"))
                self.assertEqual(out.splitlines()[-1], "Failed files: %s (%s)" % (name, why))

    def test_skips_that_are_no_tests_dont_hide_the_ones_that_ran(self):
        self.plant(test_class=planted("pass", top=NO_PAD), test_print=planted("print('noise')", top=NO_PAD),
                   test_known=planted("self.fail('planted')", top=NO_PAD + "@unittest.expectedFailure"),
                   test_subs=planted("for i in 1, 2:\n    with self.subTest(i=i):\n        self.skipTest('no pad')"))
        code, out = self.finish(self.start())
        self.assertEqual(code, 0, out)
        for name, skipped in ("test_class", 1), ("test_print", 1), ("test_known", 1), ("test_subs", 2):
            self.assertRegex(self.line(out, name), r" 1 test +\d+\.\d s +%d skipped$" % skipped)

    def test_files_run_at_the_same_time(self):
        self.plant(test_a=planted(MEETS.format(me="a", other="b")), test_b=planted(MEETS.format(me="b", other="a")))
        code, out = self.finish(self.start("--jobs", "2"))
        self.assertEqual(code, 0, out)

    def test_only_the_named_files_run_and_a_wrong_name_runs_nothing(self):
        self.plant(test_a=planted("pass"), test_b=planted("pass"), test_c=planted("pass"))
        code, out = self.finish(self.start("test_a", "test_c.py", "test_a"))
        self.assertEqual(code, 0, out)
        self.assertRegex(out.splitlines()[-1], "^Ran 2 tests in 2 files in ")
        self.assertNotIn("test_b", out)
        code, out = self.finish(self.start("test_a", "test_nowhere"))
        self.assertEqual(code, 1, out)
        self.assertEqual(out.strip(), "No bridge test file named test_nowhere. There are: test_a, test_b, test_c.")

    def test_no_test_file_is_left_out_unseen(self):
        code, out = self.finish(self.start())
        self.assertEqual((code, out.strip()), (1, "There are no test files in bridge\\tests."))
        self.plant(test_a=planted("pass"))
        (self.tests / "more").mkdir()
        (self.tests / "more" / "test_b.py").write_text(planted("pass"), encoding="utf-8")
        code, out = self.finish(self.start())
        self.assertEqual(code, 1, out)
        self.assertIn("more\\test_b.py", out)


class EndTests(ToolTestCase):
    """A file that has to be ended takes along the program it started."""

    def setUp(self):
        super().setUp()
        self.plant(test_hangs=planted(HANGS))

    def begun(self):
        if not self.watched and (self.root / "pids.txt").exists():
            for pid in (self.root / "pids.txt").read_text().split():
                self.watch(int(pid))
        return bool(self.watched)

    def run_with(self, clock):
        runner, out = self.runner(), io.StringIO()
        with mock.patch.object(runner, "time", clock), contextlib.redirect_stdout(out):
            code = runner.main([])
        self.assert_ended()
        return code, out.getvalue()

    def test_a_file_that_hangs_is_ended_at_the_limit(self):
        code, out = self.run_with(Clock(self.begun, late_s=600))
        self.assertEqual(code, 1, out)
        self.assertIn("test_0 (tests.test_hangs.T.test_0) ... waiting for a program", out)
        self.assertEqual(out.splitlines()[-1], "Failed files: test_hangs (ended after 600 s)")

    def test_ctrl_c_ends_the_files_and_shows_what_they_said(self):
        code, out = self.run_with(Clock(self.begun, raises=KeyboardInterrupt()))
        self.assertEqual(code, 1, out)
        self.assertIn("test_0 (tests.test_hangs.T.test_0) ... waiting for a program", out)
        self.assertEqual(out.splitlines()[-1], "Stopped. Ended: test_hangs.")

    def test_a_runner_that_is_ended_itself_leaves_nothing_behind(self):
        process = self.start()
        until = time.monotonic() + 120
        while not self.begun():
            self.assertLess(time.monotonic(), until, "the planted test never started")
            time.sleep(0.02)
        process.kill()
        process.communicate()
        self.assert_ended()
        self.assertEqual(list(self.temp.iterdir()), [])


class OrderTests(ToolTestCase):
    def test_the_slowest_of_the_last_runs_start_first(self):
        runner = self.runner()
        self.plant(test_a="", test_b="", test_c="", test_new="", test_newer="#" * 99)
        names = ["test_a", "test_b", "test_c", "test_new", "test_newer"]
        times = {"test_a": 1.5, "test_b": 9, "test_c": 4}
        # One that never ran may be slow, so it comes first; the longest of those is the best guess at the slowest.
        self.assertEqual(runner.slowest_first(names, times), ["test_newer", "test_new", "test_b", "test_c", "test_a"])

    def test_files_that_must_be_alone_go_one_at_a_time_next_to_the_others(self):
        runner, running, seen = self.runner(), [], []
        alone = 'ALONE = "there is one such registry key on a PC"\n'
        self.plant(test_a="import nowhere_at_all\n" + alone, test_b=alone, test_c="# ALONE = 'not a line of its own'\n",
                   test_d='"""Says\n  ALONE = "why"."""\n', test_e="", test_f="")

        class File:
            """Ends at the fourth look at it when it has to be alone, else at the first."""

            def __init__(self, name):
                self.name, self.looks = name, 4 if name in ("test_a", "test_b") else 1
                running.append(name)
                seen.append(set(running))

            def result(self):
                self.looks -= 1
                if self.looks:
                    return None
                running.remove(self.name)
                return runner.Result(self.name, 1, 0, 1.0, None, "")

        with mock.patch.object(runner, "TestFile", File), mock.patch.object(runner, "LOOK_S", 0), \
                contextlib.redirect_stdout(io.StringIO()):
            results = runner.play(["test_%s" % x for x in "abcdef"], 3)
        self.assertEqual(len(results), 6)
        self.assertEqual([s for s in seen if {"test_a", "test_b"} <= s], [])
        # Their queue starts first, since running more at once can't shorten it, and takes one place of the three.
        self.assertEqual(seen, [{"test_a"}, {"test_a", "test_c"}, {"test_a", "test_c", "test_d"},
                                {"test_a", "test_e"}, {"test_a", "test_e", "test_f"}, {"test_b"}])

    def test_the_times_are_kept_and_a_broken_list_is_no_reason_to_fail(self):
        runner = self.runner()
        self.assertEqual(runner.read_times(), {})
        runner.keep_times({"test_a": 2.0, "test_b": 3.0})
        runner.keep_times({"test_b": 1.0})
        self.assertEqual(runner.read_times(), {"test_a": 2.0, "test_b": 1.0})
        for broken in ("not json", "[1]", '{"test_a": "slow", "test_b": null}'):
            self.times.write_text(broken)
            self.assertEqual(runner.read_times(), {}, broken)
        with open(self.times):                                   # held by a reader, so it can't be replaced
            runner.keep_times({"test_a": 2.0})
        self.assertEqual([f.name for f in self.times.parent.iterdir()], [self.times.name])

    def test_half_the_processors_and_at_most_eight(self):
        runner = self.runner()
        self.assertEqual([runner.default_jobs(n) for n in (None, 1, 4, 16, 64)], [1, 1, 2, 8, 8])


class ScriptTests(ToolTestCase):
    def test_last_line_and_exit_code(self):
        """Other tools read both. Only a run of named files says so in the last line."""
        self.plant(test_good=planted("pass"), test_fine=planted("pass"), test_bad=planted("self.fail('planted')"))
        refused = "-Files names bridge test files, but -Only leaves the bridge out."
        cases = ((("-Only", "bridge"), 1, "FAILED: bridge", {"test_good", "test_fine", "test_bad"}),
                 (("-Files", "test_good,test_fine"), 0, "All suites passed: bridge (only test_good, test_fine)",
                  {"test_good", "test_fine"}),
                 (("-Only", "bridge", "-Files", "test_bad"), 1, "FAILED: bridge", {"test_bad"}),
                 (("-Files", "test_nowhere"), 1, "FAILED: bridge", set()),
                 (("-Files", "test_good,--help"), 1, "FAILED: bridge", set()),          # names, whatever they look like
                 (("-Files", "--jobs=1"), 1, "FAILED: bridge", set()),
                 (("-Files", "-h"), 1, "FAILED: bridge", set()),
                 (("-Files", ","), 1, "-Files names no bridge test file.", set()),
                 (("-Only", "core", "-Files", "test_good"), 1, refused, set()))
        env = self.environment(RUNPILOT_PYTHON=sys.executable)
        script = str(self.root / "tools" / "run_tests.ps1")
        started = [subprocess.Popen(["powershell", "-NoProfile", "-File", script, *args], env=env, text=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                   for args, _, _, _ in cases]
        for process, (args, code, last, ran) in zip(started, cases):
            out = process.communicate(timeout=300)[0]
            with self.subTest(args):
                self.assertEqual((process.returncode, out.splitlines()[-1]), (code, last), out)
                self.assertEqual(set(re.findall(r"^(test_\w+) +\d+ test", out, re.M)), ran)

    def test_the_whole_bridge_suite_ends_with_the_same_line_as_ever(self):
        self.plant(test_good=planted("pass"))
        result = subprocess.run(["powershell", "-NoProfile", "-File", str(self.root / "tools" / "run_tests.ps1"),
                                 "-Only", "bridge"], env=self.environment(RUNPILOT_PYTHON=sys.executable),
                                capture_output=True, text=True, timeout=300)
        self.assertEqual((result.returncode, result.stdout.splitlines()[-1]), (0, "All suites passed: bridge"),
                         result.stdout)


class CSharpTests(ToolTestCase):
    """The C# suites are built once and run at the same time. What they say comes out as if one ran after the other."""

    def setUp(self):
        super().setUp()
        (self.root / "dotnet.py").write_text(DOTNET, encoding="utf-8")
        # the interpreter itself, because a venv's python.exe only starts it, as one more process
        (self.root / "dotnet.cmd").write_text('@"%s" -B -I "%%~dp0dotnet.py" %%*\n' % sys._base_executable)

    def command(self, *suites):
        script = str(self.root / "tools" / "run_tests.ps1")
        return ["powershell", "-NoProfile", "-File", script, "-Only", ",".join(suites)]

    def environment(self, suites, broken="", stuck="", long=""):
        """One with the stand-in first in PATH."""
        return super().environment(SUITES=",".join(suites), BROKEN=broken, STUCK=stuck, LONG=long,
                                   PATH="%s;%s" % (self.root, os.environ["PATH"]))

    def start_suites(self, *suites, command=None, flags=0, **kw):
        """run_tests.ps1 as its own process. What it says goes to out.txt and err.txt."""
        with open(self.root / "out.txt", "wb") as out, open(self.root / "err.txt", "wb") as err:
            process = subprocess.Popen(command or self.command(*suites), env=self.environment(suites, **kw),
                                       stdin=subprocess.DEVNULL, stdout=out, stderr=err, creationflags=flags)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def said(self, name="out.txt"):
        return (self.root / name).read_bytes().splitlines()

    def end_of(self, process):
        """(exit code, the lines on stdout, those on stderr) of a run that has left nothing in its temp folder."""
        code = process.wait(300)
        self.assertEqual(list(self.temp.iterdir()), [])
        return code, self.said(), self.said("err.txt")

    def run_suites(self, *suites, **kw):
        return self.end_of(self.start_suites(*suites, **kw))

    def start_with_core_stuck(self, *suites, **kw):
        """The script once it has shown core's lines, but for the one core is stuck in. Core itself is watched."""
        process, until = self.start_suites("core", *suites, stuck="core", **kw), time.monotonic() + 120
        while (self.said(), self.said("err.txt")) != (self.rows("core"), self.errors("core")):
            self.assertIsNone(process.poll(), self.said())
            self.assertLess(time.monotonic(), until, "nothing shows what core has said: %s" % self.said())
            time.sleep(0.05)
        core = self.watch(int((self.root / "core").read_text()))
        self.watch(core.parent_pid())                                  # the cmd.exe it runs in
        self.addCleanup(core.terminate, core.expect())
        return process

    def rows(self, *suites):
        return [line for name in suites for line in (b"PASS \x81\xff", b"RESULT " + name.encode())]

    def errors(self, *suites):
        return [b"an error line of " + name.encode() for name in suites]

    def test_they_run_at_the_same_time_and_are_shown_in_order(self):
        code, out, err = self.run_suites("core", "members", "guard")
        self.assertEqual((code, out), (0, self.rows("core", "members", "guard")
                                       + [b"All suites passed: core, members, guard"]), err)
        self.assertEqual(err, self.errors("core", "members", "guard"))

    def test_one_that_fails_is_named_and_hides_no_other(self):
        code, out, err = self.run_suites("core", "members", "guard", broken="members")
        self.assertEqual((code, out), (1, self.rows("core", "members", "guard") + [b"FAILED: members"]), err)

    def test_one_that_hangs_is_shown_as_it_goes_and_ended_at_the_limit(self):
        script, late = self.root / "tools" / "run_tests.ps1", self.root / "late"
        text, watch = script.read_text(encoding="utf-8"), "[Diagnostics.Stopwatch]::StartNew()"
        clock = """(New-Object psobject | Add-Member -PassThru ScriptProperty Elapsed {
            New-TimeSpan -Seconds $(if (Test-Path -LiteralPath '%s') { 300 } else { 0 }) })""" % late
        script.write_text(text.replace(watch, clock), encoding="utf-8")
        process = self.start_with_core_stuck("members", "guard", broken="members")
        self.assertEqual(text.count(watch), 1)
        late.touch()
        code, out, err = self.end_of(process)
        ended = [b"half a line", b"core still ran after 300 s, so it was ended."]
        self.assertEqual((code, out), (1, self.rows("core") + ended + self.rows("members", "guard")
                                       + [b"FAILED: core, members"]), err)
        self.assertEqual(err, self.errors("core", "members", "guard"))
        self.assert_ended()

    def in_a_console(self, *suites):
        """Runs the script in a console of its own, in which Ctrl+C is pressed once there is a file named pressed."""
        command = [sys.executable, "-B", "-I", "-c", CTRL_C, str(self.root / "pressed"), *self.command(*suites)]
        return {"command": command, "flags": subprocess.CREATE_NO_WINDOW}

    def test_ctrl_c_ends_the_suites_and_shows_what_they_said(self):
        process = self.start_with_core_stuck("members", "guard", **self.in_a_console("core", "members", "guard"))
        (self.root / "pressed").touch()
        out = b"\n".join(self.end_of(process)[1])
        # Not whole lines: cmd.exe can ask whether to end its batch file, right in front of the next suite's first row.
        self.assertEqual(re.findall(b"PASS \x81\xff|RESULT \\w+", out), self.rows("core", "members", "guard"), out)
        self.assertNotIn(b"All suites passed", out)
        self.assert_ended()

    def test_ctrl_c_loses_nothing_of_what_is_being_shown(self):
        process = self.start_suites("core", "members", long="core", **self.in_a_console("core", "members"))
        until = time.monotonic() + 120
        while not (self.root / "out.txt").stat().st_size:
            self.assertLess(time.monotonic(), until, "nothing is shown")
            time.sleep(0.01)
        (self.root / "pressed").touch()
        self.assertEqual([line for line in self.end_of(process)[1] if line.startswith(b"RESULT")],
                         [b"RESULT core", b"RESULT members"])

    def test_a_script_that_is_ended_itself_leaves_no_file_behind(self):
        process, until = self.start_with_core_stuck("members"), time.monotonic() + 120
        process.kill()
        while left := list(self.temp.iterdir()):           # cmd.exe may be about to delete the lines it has just shown
            self.assertLess(time.monotonic(), until, left)
            time.sleep(0.05)
        core = self.watched[0]
        core.terminate(core.expect())                                  # the script isn't there any more to do it
        self.assert_ended()

    def test_two_environment_names_that_differ_only_in_case(self):
        """Git Bash can set http_proxy next to HTTP_PROXY. Popen would keep only one of the two."""
        names = dict(self.environment(["core"]), http_proxy="a", HTTP_PROXY="b")
        names = ctypes.create_unicode_buffer("".join("%s=%s\0" % pair for pair in names.items()))
        command = "cmd /d /c %s < nul > out.txt 2> err.txt" % subprocess.list2cmdline(self.command("core"))
        start, made = (ctypes.c_uint32 * 26)(104), (ctypes.c_void_p * 3)()         # STARTUPINFOW, PROCESS_INFORMATION
        self.assertTrue(ctypes.windll.kernel32.CreateProcessW(
            None, ctypes.create_unicode_buffer(command), None, None, False, 0x400,          # the names are in Unicode
            names, str(self.root), start, made))
        with procs.ProcHandle(made[2] & 0xFFFFFFFF, made[0]) as process, procs.ProcHandle(made[2] >> 32, made[1]):
            self.assertTrue(process.wait(300000))
            self.assertEqual((process.exit_code(), self.said()), (0, self.rows("core") + [b"All suites passed: core"]),
                             self.said("err.txt"))

    def test_only_the_suites_asked_for_run(self):
        code, out, err = self.run_suites("core", "guard", command=self.command("guard", "core"), broken="guard")
        self.assertEqual((code, out), (1, self.rows("core", "guard") + [b"FAILED: guard"]), err)
        self.assertFalse((self.root / "members").exists())

    def test_nothing_runs_after_a_failed_build(self):
        for project in (HOST, TESTS):
            with self.subTest(project):
                code, out, err = self.run_suites("core", "members", broken=project)
                self.assertEqual((code, out), (1, [b"The C# test build failed.", b"FAILED: core, members"]), err)
                self.assertFalse((self.root / "core").exists() or (self.root / "members").exists())
                for built in self.root.glob("build *"):
                    built.unlink()

    def test_the_host_is_built_before_the_core_suite_that_reads_its_dll(self):
        """Not built, its rows were left out and the suite passed all the same."""
        code, out, err = self.run_suites("core")
        self.assertEqual(code, 0, out + err)
        host, tests = self.root / HOST, self.root / TESTS
        self.assertLessEqual(host.stat().st_mtime_ns, tests.stat().st_mtime_ns)
        self.assertIn("-p:NoGame=false", tests.read_text())

    def test_the_other_suites_build_no_host(self):
        code, out, err = self.run_suites("members", "guard")
        self.assertEqual(code, 0, out + err)
        self.assertEqual([path.name for path in self.root.glob("build *")], [TESTS])

    def test_without_the_game_the_core_and_bridge_suites_run(self):
        self.plant(test_one=planted("pass"))
        command = self.command("core")[:-2] + ["-NoGame"]
        with mock.patch.dict(os.environ, RUNPILOT_PYTHON=sys.executable):
            code, out, err = self.run_suites("core", command=command)
        self.assertEqual((code, out[:2], out[-1]),
                         (0, self.rows("core"), b"All suites passed: core, bridge (not run without the game: members, guard)"),
                         out + err)
        self.assertEqual([path.name for path in self.root.glob("build *")], [TESTS], "the host needs the game")
        self.assertIn("-p:NoGame=true", (self.root / TESTS).read_text())


if __name__ == "__main__":
    unittest.main()
