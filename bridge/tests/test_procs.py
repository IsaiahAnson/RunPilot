import base64
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from runpilot import procs
from tests import fixtures

SLEEP = "import time; time.sleep(600)"
FILETIME_UNIX_EPOCH = 11644473600
SOON_MS = 60000          # for what follows at once; a busy PC can take seconds
# Waits for the process with this id, 2 minutes at most. A program started through WMI is no child of the test and not
# in its job, so ending the test file doesn't end it. It has to see for itself that the file is gone.
WAITS_FOR = ("import _winapi, sys; "
             "sys.exit(_winapi.WaitForSingleObject(_winapi.OpenProcess(0x100000, False, int(sys.argv[1])), 120000))")


class PowerShellTests(unittest.TestCase):
    def test_encoded_command_roundtrip(self):
        script = "Write-Output 'a''b'"
        self.assertEqual(base64.b64decode(procs._encode(script)).decode("utf-16-le"), script)

    def test_ps_quote_doubles_every_single_quote_kind(self):
        # PowerShell also ends a single-quoted string at the curly quotes U+2018..U+201B
        self.assertEqual(procs.ps_quote("it's"), "'it''s'")
        self.assertEqual(procs.ps_quote("a\u2018b\u2019c\u201ad\u201be"),
                         "'a\u2018\u2018b\u2019\u2019c\u201a\u201ad\u201b\u201be'")
        self.assertEqual(procs.ps_quote('$x `y "z"'), "'$x `y \"z\"'")
        for bad in ("a\x00b", None, 5):
            with self.assertRaises((ValueError, TypeError), msg=repr(bad)):
                procs.ps_quote(bad)

    def test_run_ps_round_trips_a_literal(self):
        # a single-quoted literal comes back unchanged: nothing expands, non-ASCII stays intact
        s = "caf\u00e9 $(1+1) $true `n it's \u2019 \u00fc"
        self.assertEqual(procs.run_ps("Write-Output " + procs.ps_quote(s)), s)

    def test_run_ps_error_raises(self):
        with self.assertRaises(procs.ProcError) as cm:
            procs.run_ps("throw 'nope'")
        self.assertIn("nope", str(cm.exception))
        with self.assertRaises(ValueError):
            procs.run_ps("Write-Output 'a\x00'")


class StayOpenTests(unittest.TestCase):
    """One PowerShell for the few short scripts of a launch."""

    def gone(self, pid):
        h = procs.open_process(int(pid))
        if h is None:
            return True
        with h:
            return h.wait(5000)

    def test_the_scripts_of_a_block_share_one_powershell_that_ends_with_it(self):
        s = "caf\u00e9 $(1+1) $true `n it's \u2019 \u00fc"
        with procs.stay_open():
            pid = procs._ask("$PID")
            with mock.patch.object(procs, "run_ps", side_effect=AssertionError("a PowerShell of its own")):
                self.assertEqual(procs._ask("$PID"), pid)
                self.assertEqual(procs._ask("Write-Output " + procs.ps_quote(s)), s)
                self.assertEqual(procs._ask("'a'; 'b'"), "a\nb")
                self.assertEqual(procs._ask("$null"), "")
                with procs.stay_open():                    # a block inside the block has nothing to open
                    self.assertEqual(procs._ask("$PID"), pid)
                self.assertEqual(procs._ask("$PID"), pid)
        self.assertTrue(self.gone(pid))
        with mock.patch.object(procs, "run_ps", return_value="its own") as run_ps:
            self.assertEqual(procs._ask("$PID"), "its own")
        run_ps.assert_called_once()

    def test_a_failing_script_raises_and_the_next_one_still_runs(self):
        with procs.stay_open():
            pid = procs._ask("$PID")
            with self.assertRaises(procs.ProcError) as cm:
                procs._ask("throw 'nope'")
            self.assertIn("nope", str(cm.exception))
            with self.assertRaises(procs.ProcError):
                procs._ask("Get-Item -LiteralPath 'C:\\no such folder\\x'")     # an error stops a script here too
            self.assertEqual(procs._ask("[Console]::WriteLine('not the answer'); 'ok'"), "ok")
            self.assertEqual(procs._ask("$PID"), pid)

    def test_a_script_that_takes_too_long_ends_the_powershell(self):
        with procs.stay_open():
            pid = procs._ask("$PID")
            with self.assertRaises(procs.ProcError) as cm:
                procs._ask("Start-Sleep 60", timeout=1)
            self.assertIn("longer than 1 s", str(cm.exception))
            self.assertTrue(self.gone(pid))
            with mock.patch.object(procs, "run_ps", return_value="its own"):
                self.assertEqual(procs._ask("$PID"), "its own")

    def test_a_script_that_may_have_run_is_never_sent_twice(self):
        # it may have started the game: a second try would start another
        folder = tempfile.mkdtemp(prefix="rp-ps-")
        self.addCleanup(shutil.rmtree, folder, True)
        ran = Path(folder) / "ran.txt"
        with procs.stay_open(), mock.patch.object(procs, "run_ps", side_effect=AssertionError("sent twice")):
            with self.assertRaises(procs.ProcError) as cm:
                procs._ask("Add-Content -LiteralPath %s -Value x; [Environment]::Exit(3)" % procs.ps_quote(str(ran)))
            self.assertIn("before it answered", str(cm.exception))
        self.assertEqual(ran.read_text().split(), ["x"])

    def test_a_powershell_that_is_gone_is_replaced(self):
        with procs.stay_open():
            h = procs.open_process(int(procs._ask("$PID")))
            with h:
                self.assertTrue(h.terminate(h.expect()))
                self.assertTrue(h.wait(5000))
            with mock.patch.object(procs, "run_ps", return_value="its own"):
                self.assertEqual(procs._ask("$PID"), "its own")

    def test_a_powershell_that_cant_start_costs_nothing(self):
        with mock.patch.object(procs.subprocess, "Popen", side_effect=OSError("no PowerShell")):
            with procs.stay_open(), mock.patch.object(procs, "run_ps", return_value="its own"):
                self.assertEqual(procs._ask("$PID"), "its own")


class WmiTests(unittest.TestCase):
    def fake(self, reply):
        scripts = []

        def run_ps(script, timeout=60):
            scripts.append(script)
            return reply
        return scripts, run_ps

    def test_wmi_create_quotes_structured_args(self):
        argv = [r"C:\Program Files\Some App\app.exe", "it's here", 'say "hi"', "--flag", "\u2019"]
        scripts, run_ps = self.fake('{"ReturnValue":0,"ProcessId":4242}')
        with mock.patch.object(procs, "run_ps", run_ps):
            self.assertEqual(procs.wmi_create(argv, r"C:\Temp"), 4242)
        line = subprocess.list2cmdline(argv)
        self.assertEqual(scripts[0].count(procs.ps_quote(line)), 1)
        self.assertIn("it''s here", scripts[0])
        self.assertIn("\u2019\u2019", scripts[0])
        self.assertIn("CurrentDirectory = 'C:\\Temp'", scripts[0])

    def test_wmi_create_nonzero_raises(self):
        for reply in ('{"ReturnValue":9,"ProcessId":0}', '{"ReturnValue":2,"ProcessId":4242}',
                      '{"ReturnValue":0,"ProcessId":0}', "[]", "", "not json"):
            _, run_ps = self.fake(reply)
            with mock.patch.object(procs, "run_ps", run_ps):
                with self.assertRaises(procs.ProcError, msg=reply):
                    procs.wmi_create(["x.exe"], r"C:\Temp")

    def test_wmi_create_hides_window(self):
        scripts, run_ps = self.fake('{"ReturnValue":0,"ProcessId":1}')
        with mock.patch.object(procs, "run_ps", run_ps):
            procs.wmi_create(["x.exe"], r"C:\Temp")
            procs.wmi_create(["x.exe"], r"C:\Temp", hidden=False)
        self.assertIn("ShowWindow = [uint16]0", scripts[0])
        self.assertIn("ProcessStartupInformation = $si", scripts[0])
        self.assertNotIn("ShowWindow", scripts[1])
        self.assertNotIn("ProcessStartupInformation", scripts[1])

    def test_wmi_create_refuses_bad_args(self):
        cases = (([], r"C:\Temp"), ("x.exe", r"C:\Temp"), ([1], r"C:\Temp"), (["x.exe"], ""),
                 (["x.exe"], "relative"), (["a\x00b"], r"C:\Temp"))
        scripts, run_ps = self.fake('{"ReturnValue":0,"ProcessId":1}')
        with mock.patch.object(procs, "run_ps", run_ps):
            for argv, cwd in cases:
                with self.assertRaises((ValueError, TypeError), msg=repr((argv, cwd))):
                    procs.wmi_create(argv, cwd)
        self.assertEqual(scripts, [])   # refused before PowerShell runs

    def test_wmi_create_real_child(self):
        self.real_child()

    def test_wmi_create_goes_through_the_open_powershell(self):
        with procs.stay_open(), mock.patch.object(procs, "run_ps", side_effect=AssertionError("a PowerShell of its own")):
            self.real_child()
            with self.assertRaises(procs.ProcError) as cm:
                procs.wmi_create([r"C:\no such folder\x.exe"], tempfile.gettempdir())
            self.assertIn("returned 9", str(cm.exception))
            self.real_child()

    def real_child(self):
        # the real CIM call: a hidden python child, read and ended through its handle
        marker = "rp-wmi-" + os.urandom(4).hex()
        pid = procs.wmi_create([sys.executable, "-c", WAITS_FOR, str(os.getpid()), marker], tempfile.gettempdir())
        h = procs.open_process(pid)
        self.assertIsNotNone(h)
        with h:
            self.assertIn(marker, h.cmdline())
            self.assertTrue(h.terminate(h.expect(run_id=marker)))
            self.assertTrue(h.wait(SOON_MS))

    def test_a_real_child_ends_with_the_process_it_is_for(self):
        owner = subprocess.Popen([sys.executable, "-c", SLEEP])
        self.addCleanup(owner.wait, SOON_MS / 1000)
        self.addCleanup(owner.kill)
        pid = procs.wmi_create([sys.executable, "-c", WAITS_FOR, str(owner.pid)], tempfile.gettempdir())
        with procs.open_process(pid) as h:
            owner.kill()
            self.assertTrue(h.wait(SOON_MS), "it is still there")
            self.assertEqual(h.exit_code(), 0)


class RunIdTests(unittest.TestCase):
    def test_run_id_matches_whole_segments(self):
        # run ids look like 20261209-060100-<profile>[-<label>], so one can be the start of another
        line = '"C:\\Steam\\steam.exe" -applaunch 632360 --runpilot "C:\\lab\\runs\\20261209-060100-lab1\\session.json"'
        self.assertTrue(procs._has_run_id(line, "20261209-060100-lab1"))
        self.assertFalse(procs._has_run_id(line, "20261209-060100-lab"))
        self.assertFalse(procs._has_run_id(line, "060100-lab1"))
        self.assertFalse(procs._has_run_id(line.replace("lab1", "lab1-x"), "20261209-060100-lab1"))
        self.assertTrue(procs._has_run_id("python.exe -c x rp-1", "rp-1"))


class HandleTests(unittest.TestCase):
    def setUp(self):
        self.marker = "rp-test-" + os.urandom(4).hex()
        self.child = subprocess.Popen([sys.executable, "-c", SLEEP, self.marker])
        self.addCleanup(self.stop_child)
        self.h = procs.open_process(self.child.pid)
        self.assertIsNotNone(self.h)
        self.addCleanup(self.h.close)

    def stop_child(self):
        if self.child.poll() is None:
            self.child.kill()
        self.child.wait(SOON_MS / 1000)

    def test_handle_ops_on_a_real_child(self):
        h = self.h
        self.assertEqual(h.pid, self.child.pid)
        self.assertEqual(os.path.normcase(h.image_path()), os.path.normcase(os.path.realpath(sys.executable)))
        self.assertTrue(h.image_path().lower().endswith("python.exe"))
        self.assertIn(self.marker, h.cmdline())
        self.assertEqual(h.parent_pid(), os.getpid())
        self.assertIsInstance(h.created(), int)
        self.assertLess(abs(h.created() / 1e7 - FILETIME_UNIX_EPOCH - time.time()), 120)
        self.assertFalse(h.wait(0))
        self.assertIsNone(h.exit_code())
        e = h.expect(run_id=self.marker, parent_pid=os.getpid())
        self.assertTrue(h.terminate(e, code=7))
        self.assertTrue(h.wait(SOON_MS))
        self.assertEqual(h.exit_code(), 7)
        self.assertFalse(h.terminate(e))      # already gone: nothing to end
        h.close()
        h.close()                             # closing twice is harmless
        with self.assertRaises(procs.ProcError):
            h.wait(0)

    def test_terminate_refuses_reused_pid(self):
        e = self.h.expect(run_id=self.marker)
        others = [
            procs.Expect(r"C:\Windows\System32\notepad.exe", e.created, run_id=self.marker),
            procs.Expect(e.image, e.created + 1, run_id=self.marker),
            procs.Expect(e.image, e.created, run_id="rp-another-run"),
            procs.Expect(e.image, e.created, run_id=self.marker[:-2]),   # the start of this run's id
            procs.Expect(e.image, e.created, parent_pid=os.getpid() + 4),
        ]
        for other in others:
            with self.assertRaises(procs.ProcError, msg=repr(other)):
                self.h.terminate(other)
            self.assertIsNone(self.child.poll(), repr(other))
        with self.assertRaises(procs.ProcError):
            self.h.expect(run_id="rp-another-run")
        with self.assertRaises(TypeError):
            self.h.terminate(None)
        for bad in (dict(image="", created=e.created), dict(image=e.image, created=0),
                    dict(image=e.image, created=e.created, run_id=""),
                    dict(image=e.image, created=e.created, parent_pid=0)):
            with self.assertRaises((ValueError, TypeError), msg=repr(bad)):
                procs.Expect(**bad)
        self.assertIsNone(self.child.poll())
        self.assertTrue(self.h.terminate(e))
        self.assertTrue(self.h.wait(SOON_MS))

    def test_terminate_of_an_exiting_process_is_already_gone(self):
        # A process being torn down can't be read for a moment while wait(0) still says it runs:
        # terminate reports it as already gone, not as a mismatch.
        e = self.h.expect(run_id=self.marker)

        def exiting(handle, expect):
            self.child.kill()
            raise procs.ProcError("can't read the image path of process %d (Windows error 5)" % handle.pid)
        with mock.patch.object(procs.ProcHandle, "_check", exiting):
            self.assertFalse(self.h.terminate(e))
        self.assertTrue(self.h.wait(0))

    def test_cmdline_falls_back_to_cim(self):
        scripts = []

        def run_ps(script, timeout=60):
            scripts.append(script)
            return '"a b" c'
        with mock.patch.object(procs, "_nt_cmdline", side_effect=OSError("no class 60")), \
                mock.patch.object(procs, "run_ps", run_ps):
            self.assertEqual(self.h.cmdline(), '"a b" c')
        self.assertEqual(len(scripts), 1)
        self.assertIn("'ProcessId = %d'" % self.child.pid, scripts[0])

    def test_snapshot_finds_child(self):
        mine = [p for p in procs.snapshot() if p.pid == self.child.pid]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0].ppid, os.getpid())
        self.assertEqual(mine[0].exe.lower(), os.path.basename(sys.executable).lower())

    def test_open_process_refuses_and_misses(self):
        self.assertIsNone(procs.open_process(0x7FFFFFF0))
        for bad in (0, -4, True, "12", 2 ** 32):
            with self.assertRaises(ValueError, msg=repr(bad)):
                procs.open_process(bad)

    def test_is_running_needs_only_query_rights(self):
        created = self.h.created()
        fixtures.restrict_to_query(self.child)          # how an elevated process looks from a normal one
        with fixtures.without_debug_privilege():
            self.assertIsNone(procs.open_process(self.child.pid), "the child can still be opened to end it")
            self.assertTrue(procs.is_running(self.child.pid, created))
            self.assertFalse(procs.is_running(self.child.pid, created + 1))   # its pid, another start: not it
            self.assertFalse(procs.is_running(0x7FFFFFF0, created))
            for pid, made in ((0, created), (True, created), (2 ** 32, created), (self.child.pid, 0),
                              (self.child.pid, True), (self.child.pid, "1")):
                with self.assertRaises(ValueError, msg=repr((pid, made))):
                    procs.is_running(pid, made)
            self.child.kill()
            self.child.wait(SOON_MS / 1000)
            self.assertFalse(procs.is_running(self.child.pid, created))   # exited, though self.h keeps its pid


class SystemTests(unittest.TestCase):
    def test_listener_pid_is_own_process(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            self.assertIsNone(procs.listener_pid(port))      # taken, so no other program can listen there
            s.listen(1)
            self.assertEqual(procs.listener_pid(port), os.getpid())
        for bad in (0, 65536, "80", True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                procs.listener_pid(bad)

    def test_listener_matches_only_loopback(self):
        rows = [("0.0.0.0", 17630, 11), ("127.0.0.2", 17630, 22), ("127.0.0.1", 17631, 33), ("127.0.0.1", 17630, 44)]
        self.assertEqual(procs._pick_listener(rows, 17630), 44)
        self.assertIsNone(procs._pick_listener(rows[:3], 17630))

    def test_running_checks_use_the_snapshot(self):
        rows = [procs.ProcEntry(10, 4, "steam.exe"), procs.ProcEntry(11, 10, "Risk of Rain 2.exe")]
        with mock.patch.object(procs, "snapshot", return_value=rows):
            self.assertTrue(procs.steam_running())
            self.assertTrue(procs.game_running())
        with mock.patch.object(procs, "snapshot", return_value=[procs.ProcEntry(12, 4, "STEAM.EXE")]):
            self.assertTrue(procs.steam_running())
            self.assertFalse(procs.game_running())
        with mock.patch.object(procs, "snapshot", return_value=[procs.ProcEntry(13, 4, "steamwebhelper.exe")]):
            self.assertFalse(procs.steam_running())

    def test_desktop_queries(self):
        self.assertGreaterEqual(procs.foreground_pid(), 0)
        vl, vt, vr, vb = procs.virtual_screen()
        self.assertTrue(vl < vr and vt < vb)
        cl, ct, cr, cb = procs.clip_rect()
        self.assertTrue(vl <= cl <= cr <= vr and vt <= ct <= cb <= vb, (procs.clip_rect(), procs.virtual_screen()))
        self.assertGreaterEqual(procs.idle_ms(), 0)

    def test_memory_numbers(self):
        """In MB: what this process alone holds, and what the PC has free."""
        with procs.open_process(os.getpid()) as me:
            before = me.private_mb()
            held = bytearray(b"x" * (64 << 20))
            self.assertGreater(me.private_mb(), before + 32)
            del held
        self.assertTrue(0 < before < 4096, before)
        self.assertTrue(0 < procs.free_mb() < 4 << 20, procs.free_mb())
        with self.assertRaises(procs.ProcError):
            me.private_mb()

    def test_processor_times(self):
        idle, every = procs.pc_times()
        self.assertTrue(0 < idle <= every, (idle, every))
        later = procs.pc_times()
        self.assertTrue(later[0] >= idle and later[1] >= every, (idle, every, later))

    def test_current_user_sid_matches_whoami(self):
        # an ACL names the user by SID, so no user name goes on a command line; never printed here
        sid = procs.current_user_sid()
        self.assertTrue(re.fullmatch(r"S-1-\d+(-\d+)+", sid), "not a SID string")
        self.assertTrue(sid == fixtures.user_sid(), "current_user_sid() isn't the SID whoami reports")

    def test_only_procs_reaches_powershell_or_kills(self):
        # the brief's single doors: PowerShell, command lines and process ends go through procs alone
        bridge = Path(procs.__file__).resolve().parents[1]
        sources = sorted(set((bridge / "runpilot").rglob("*.py")) | set(bridge.glob("*.py")))
        everywhere = [r"\bos\.kill\b", r"taskkill", r"stop-process"]
        outside = [r"['\"]powershell(\.exe)?['\"]", r"list2cmdline", r"terminateprocess", r"win32_process"]
        found = []
        for f in sources:
            text = f.read_text(encoding="utf-8").lower()
            for pattern in everywhere + ([] if f.name == "procs.py" else outside):
                if re.search(pattern, text):
                    found.append((f.name, pattern))
        self.assertEqual(found, [])
        own = Path(procs.__file__).read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"\bTerminateProcess\(", own)), 1)


if __name__ == "__main__":
    unittest.main()
