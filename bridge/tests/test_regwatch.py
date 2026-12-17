import json
"""The registry watcher. Pure diff, check and restore planning here; real snapshots and restores on keys under
HKCU\\Software\\RunPilotTest, written only by reg.exe and read only by regwatch, both started through WMI so they
run outside the app's package and see the real hive. The Hopoo key is only ever read."""

import contextlib
import copy
import dataclasses
import io
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

import regwatch
from runpilot import baseline, config, jsonio, procs
from tests import fixtures

W = "Screenmanager Resolution Width_h182942802"
H = "Screenmanager Resolution Height_h2627697771"
F = "Screenmanager Fullscreen mode_h3630240806"
M = "UnitySelectMonitor_h17969598"
SNAP = {"key": regwatch.HOPOO_KEY, "exists": True, "lastWrite": 134095000000000000,
        "values": {W: {"type": "dword", "data": 2560}, H: {"type": "dword", "data": 1440},
                   F: {"type": "dword", "data": 1}, M: {"type": "dword", "data": 0}},
        "unityKey": True, "unityDeviceId": "ab" * 32}
REGWATCH = config.REPO_ROOT / "bridge" / "regwatch.py"
TEST_ROOT = "HKCU\\Software\\RunPilotTest\\"
POLL_S = 60


def with_value(snap, name, kind, data):
    out = copy.deepcopy(snap)
    out["values"][name] = {"type": kind, "data": data}
    return out


def without(snap, name):
    out = copy.deepcopy(snap)
    del out["values"][name]
    return out


def dead_process():
    """The pid and creation time of a process that has exited."""
    child = subprocess.Popen([sys.executable, "-B", "-I", "-c", "pass"])
    with procs.open_process(child.pid) as proc:
        created = proc.created()
        child.wait()
    return child.pid, created


def wait_pid(pid, ms=120_000):
    """Waits for a WMI child to exit; one that is already gone needs no wait."""
    proc = procs.open_process(pid)
    if proc is not None:
        with proc:
            if not proc.wait(ms):
                raise AssertionError("process %d still runs after %d ms" % (pid, ms))


def world(test):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    root = Path(tmp.name)
    paths = dataclasses.replace(fixtures.make_world(root), python_exe=Path(sys.executable), repo_root=config.REPO_ROOT)
    return root, paths


def new_run(paths, name):
    run = paths.lab_root / "runs" / name
    run.mkdir(parents=True)
    return run


class PureTests(unittest.TestCase):
    def test_settle_reads_only_and_preserves_the_initial_snapshot(self):
        _, paths = world(self)
        run = new_run(paths, "unattached")
        pre = run / "registry.json"
        for before, status in ((None, "unverified"), (dict(SNAP, key="other"), "unverified"),
                               (dict(SNAP, lastWrite=0), "changed"), (dict(SNAP, unityDeviceId=None), "changed"),
                               (without(SNAP, H), "changed"), (SNAP, "match")):
            with self.subTest(status=status), mock.patch.object(regwatch, "snapshot", return_value=SNAP):
                if before is not None:
                    jsonio.write_atomic(pre, before)
                code = regwatch.main(["settle", str(run)])
                self.assertEqual(code, 0 if status == "match" else 1)
                self.assertEqual(jsonio.read(run / "registry-settle.json"), {"status": status})
                self.assertEqual(jsonio.read(pre), before)
                self.assertFalse((run / "registry-check.json").exists())
                self.assertFalse((paths.lab_root / "golden" / "registry.json").exists())

    def test_registry_diff_lists_values(self):
        d = regwatch.diff(SNAP, with_value(SNAP, "Screenmanager Resolution Width_h182942802", "dword", 1280))
        self.assertEqual(d["changed"], [{"name": "Screenmanager Resolution Width_h182942802", "type": "dword",
                                         "before": 2560, "after": 1280}])
        self.assertEqual((d["added"], d["removed"], d["lastWriteChanged"]), ([], [], False))
        d = regwatch.diff(SNAP, with_value(without(SNAP, M), "New_h1", "binary", "00ff"))
        self.assertEqual((d["changed"], d["added"], d["removed"]),
                         ([], [{"name": "New_h1", "type": "binary", "data": "00ff"}],
                          [{"name": M, "type": "dword", "data": 0}]))
        d = regwatch.diff(SNAP, with_value(SNAP, W, "qword", 2560))        # same number, new type
        self.assertEqual(d["changed"], [{"name": W, "type": "qword", "before": 2560, "after": 2560}])
        self.assertTrue(regwatch.diff(SNAP, dict(SNAP, lastWrite=SNAP["lastWrite"] + 1))["lastWriteChanged"])
        gone = dict(SNAP, exists=False, lastWrite=None, values={})
        d = regwatch.diff(SNAP, gone)
        self.assertEqual((len(d["removed"]), d["lastWriteChanged"]), (4, True))

    def test_every_string_value_restores_byte_for_byte(self):
        sz = regwatch.winreg.REG_SZ
        text = "caf\u00e9".encode("utf-16-le")
        cases = {"plain": text + b"\0\0", "odd length": text + b"\0\0\x41", "no terminator": text,
                 "text after the terminator": text + b"\0\0" + "x".encode("utf-16-le") + b"\0\0",
                 "empty": b"", "one byte": b"\x41", "hex-looking text": "00ff".encode("utf-16-le") + b"\0\0"}
        for name, raw in cases.items():
            stored = regwatch._encode_value(sz, raw)
            json.dumps(stored)                                     # it goes into a result file
            self.assertEqual(regwatch._decode_value(stored), (sz, raw), name)
        self.assertEqual(regwatch._encode_value(sz, cases["plain"]), {"type": "sz", "data": "caf\u00e9"})
        self.assertEqual(regwatch._encode_value(sz, cases["odd length"]),
                         {"type": "sz", "data": {"hex": cases["odd length"].hex()}})

    def test_check_diffs_against_prelaunch(self):
        changed = with_value(SNAP, W, "dword", 1280)
        c = regwatch.check(SNAP, changed, changed)            # written before the watcher's first look, kept to exit
        self.assertEqual(c["changed"], [{"name": W, "type": "dword", "before": 2560, "after": 1280}])
        self.assertEqual(c["early"]["changed"], c["changed"])
        self.assertEqual(regwatch.diff(changed, changed)["changed"], [])
        self.assertFalse(baseline.registry_unchanged(c))
        self.assertTrue(baseline.registry_unchanged(regwatch.check(SNAP, changed, SNAP)))   # early alone doesn't count
        self.assertTrue(baseline.registry_unchanged(fixtures.EMPTY_CHECK))
        self.assertEqual(regwatch.check(None, SNAP, SNAP), {"error": "no pre-launch snapshot"})
        self.assertFalse(baseline.registry_unchanged({"error": "no pre-launch snapshot"}))
        self.assertFalse(baseline.registry_unchanged(None))

    def test_device_id_reported_without_restore(self):
        pre = dict(SNAP, unityKey=False, unityDeviceId=None)
        post = dict(SNAP, unityKey=True, unityDeviceId="cd" * 32)
        c = regwatch.check(pre, pre, post)
        self.assertEqual((c["deviceId"], c["unityKeyAppeared"]), ("appeared", True))
        self.assertEqual((c["changed"], c["added"], c["removed"]), ([], [], []))
        self.assertFalse(baseline.registry_unchanged(c))
        self.assertEqual(regwatch.check(post, post, dict(post, unityDeviceId="ef" * 32))["deviceId"], "changed")
        self.assertFalse(baseline.registry_unchanged(regwatch.check(post, post, dict(post, unityDeviceId="ef" * 32))))
        self.assertEqual(regwatch.check(post, post, dict(post, unityDeviceId=None))["deviceId"], "removed")
        self.assertEqual(regwatch.check(post, post, post)["deviceId"], "unchanged")
        self.assertFalse(regwatch.check(post, post, post)["unityKeyAppeared"])
        text = baseline.describe(dict(fixtures.EMPTY_DIFF, registry=c), run="20261209-101500-x")
        self.assertIn("Unity's device id appeared", text)
        self.assertIn("Unity Technologies registry key appeared", text)
        self.assertNotIn("rp registry restore", text)

    def test_plan_restore_undoes_only_the_run(self):
        post = with_value(without(with_value(SNAP, W, "dword", 1280), M), "Added_h9", "dword", 5)
        c = regwatch.check(SNAP, post, post)
        current = with_value(post, H, "dword", 1080)            # changed since, by him; the run didn't touch it
        ops, skipped = regwatch.plan_restore(SNAP, c, current)
        self.assertEqual(ops, [("delete", "Added_h9", None, None), ("set", W, "dword", 2560),
                               ("set", M, "dword", 0)])        # deletes first, as names ignore case; then by name
        self.assertEqual(skipped, [])
        recased = regwatch.check(SNAP, SNAP, with_value(without(SNAP, M), M.lower(), "dword", 0))
        ops, _ = regwatch.plan_restore(SNAP, recased, with_value(without(SNAP, M), M.lower(), "dword", 0))
        self.assertEqual(ops, [("delete", M.lower(), None, None), ("set", M, "dword", 0)])   # though m sorts after M
        moved = with_value(with_value(without(current, "Added_h9"), W, "dword", 1920), M, "dword", 1)
        ops, skipped = regwatch.plan_restore(SNAP, c, moved)    # all three changed again since the run
        self.assertEqual((ops, sorted(skipped)), ([], sorted([W, M, "Added_h9"])))
        retyped = with_value(post, W, "qword", 1280)            # same number, other type: not what the run left
        ops, skipped = regwatch.plan_restore(SNAP, c, retyped)
        self.assertEqual((sorted(o[1] for o in ops), skipped), (sorted([M, "Added_h9"]), [W]))

    def test_regwatch_refuses_other_keys(self):
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))          # each refusal prints its reason
        root, paths = world(self)
        run = new_run(paths, "20261209-101500-x")
        pid, created = dead_process()
        for key in (regwatch.HOPOO_KEY, regwatch.HOPOO_KEY + "\\Sub", regwatch.UNITY_KEY, "HKCU\\Software\\RunPilotTest",
                    "HKCU\\Software\\RunPilotTest\\", "HKLM\\Software\\RunPilotTest\\x",
                    "HKCU\\Software\\RunPilotTestX\\y", "HKCU\\Software\\RunPilotTest\\..\\Other",
                    "HKCU\\Software\\RunPilotTest\\a\\..\\..\\Other", "HKCU\\Software\\RunPilotTest\\a/b",
                    "HKCU\\Software\\RunPilotTest\\a\\\\b", "HKCU\\Software\\RunPilotTest\\a\x00b"):
            for args in (["snapshot", str(run / "registry.json")], ["restore", str(run), "--yes"],
                         ["watch", str(pid), str(created), str(run)], ["settle", str(run)]):
                with self.subTest(key=key, cmd=args[0]):
                    self.assertEqual(regwatch.main(args + ["--key", key]), 2)
        self.assertEqual(sorted(p.name for p in run.iterdir()), [])
        outside = root / "elsewhere"
        outside.mkdir()
        for args in (["snapshot", str(outside / "registry.json")], ["watch", str(pid), str(created), str(outside)],
                     ["restore", str(outside), "--yes"], ["settle", str(outside)], ["settle", str(run), "--yes"],
                     ["snapshot", str(run / "missing" / "registry.json")],
                     ["nonsense"], [], ["watch", "x", "1", str(run)], ["watch", str(pid), "-1", str(run)]):
            with self.subTest(args=args):
                self.assertEqual(regwatch.main(args), 2)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), [])
        self.assertEqual(sorted(p.name for p in run.iterdir()), [])

    def test_regwatch_game_flag_uses_manifest_allowlist(self):
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        _, paths = world(self)
        run = new_run(paths, "20261217-010500-repo")
        repo_key = "HKCU\\Software\\semiwork\\Repo"
        self.assertEqual(regwatch.game_key("repo"), repo_key)
        self.assertEqual(regwatch.game_key("ror2"), regwatch.HOPOO_KEY)
        # --key still refuses real game keys; --game resolves only checked-in manifests.
        self.assertEqual(regwatch.main(["snapshot", str(run / "registry.json"), "--key", repo_key]), 2)
        self.assertEqual(regwatch.main(["snapshot", str(run / "registry.json"), "--game", "unknown"]), 2)
        self.assertEqual(regwatch.main(["snapshot", str(run / "registry.json"), "--game", "repo",
                                        "--key", TEST_ROOT + "x"]), 2)
        seen = []
        with mock.patch.object(regwatch, "snapshot", side_effect=lambda k: (seen.append(k), dict(SNAP, key=k))[1]):
            self.assertEqual(regwatch.main(["snapshot", str(run / "registry.json"), "--game", "repo"]), 0)
        self.assertEqual(seen, [repo_key])
        self.assertEqual(jsonio.read(run / "registry.json")["key"], repo_key)

    def test_no_winreg_outside_regwatch(self):
        bridge = config.REPO_ROOT / "bridge"
        sources = sorted((bridge / "runpilot").glob("*.py")) + sorted(p for p in bridge.glob("*.py")
                                                                      if p.name != "regwatch.py")
        self.assertIn("baseline.py", [p.name for p in sources])
        for path in sources:
            with self.subTest(module=path.name):
                self.assertNotRegex(path.read_text("utf-8"), r"(?m)^\s*(import|from)\s+_?winreg\b|['\"]_?winreg['\"]")


class WmiWaitTests(unittest.TestCase):
    def test_short_wmi_child_already_gone(self):
        root, paths = world(self)
        run = new_run(paths, "20261209-101500-x")
        key = TEST_ROOT + "gone"
        seen = []

        def fake_wmi(argv, cwd, hidden=True):
            seen.append((list(argv), cwd))
            jsonio.write_atomic(Path(argv[argv.index("snapshot") + 1]), dict(SNAP, key=key))
            return 4242

        with mock.patch.object(procs, "wmi_create", fake_wmi), \
                mock.patch.object(procs, "open_process", lambda pid: None):
            self.assertEqual(baseline.registry_snapshot(paths, run, key=key), dict(SNAP, key=key))
        argv, cwd = seen[0]
        self.assertEqual(argv, [str(paths.python_exe), "-B", "-I", str(REGWATCH), "snapshot",
                                str(run / "registry.json"), "--key", key])
        self.assertEqual(cwd, str(run))
        self.assertFalse((paths.lab_root / "golden" / "registry.json").exists())     # a test key is never golden
        with mock.patch.object(procs, "wmi_create", lambda *a, **k: 4242), \
                mock.patch.object(procs, "open_process", lambda pid: None):
            with self.assertRaisesRegex(baseline.BaselineError, "registry.json"):
                baseline.registry_snapshot(paths, run, key=key)        # the old file was deleted first
            with self.assertRaisesRegex(baseline.BaselineError, "registry-restore.json"):
                baseline.registry_restore(paths, run, key=key)


    def test_wmi_child_exiting_when_checked(self):
        # The child can be mid-exit when its image path is read: wait for it and read its result.
        root, paths = world(self)
        run = new_run(paths, "20261209-101600-x")
        key = TEST_ROOT + "exiting"
        waits = []

        class Exiting:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def image_path(self):
                raise procs.ProcError("can't read the image path of process 4242 (Windows error 5)")

            def wait(self, ms):
                waits.append(ms)
                return True

        def fake_wmi(argv, cwd, hidden=True):
            jsonio.write_atomic(Path(argv[argv.index("snapshot") + 1]), dict(SNAP, key=key))
            return 4242

        with mock.patch.object(procs, "wmi_create", fake_wmi), \
                mock.patch.object(procs, "open_process", lambda pid: Exiting()):
            self.assertEqual(baseline.registry_snapshot(paths, run, key=key), dict(SNAP, key=key))
        self.assertEqual(len(waits), 1)


class RegistryTests(unittest.TestCase):
    """reg.exe and regwatch on keys of their own under HKCU\\Software\\RunPilotTest, all through WMI."""

    def setUp(self):
        self.root, self.P = world(self)
        self.run = new_run(self.P, "20261209-101500-x")
        self.poll_run = new_run(self.P, "poll")

    def make_key(self, name):
        # A fresh name each time, so a key an interrupted run left behind can't pass or fail this one
        key = TEST_ROOT + "%s-%s" % (name, uuid.uuid4().hex[:8])
        self.addCleanup(self.reg, "delete", key, "/f")
        return key

    def reg(self, *args):
        """reg.exe started through WMI, so its write lands in the real hive; waited on, so its working folder
        is free again before the temp folder is cleaned up."""
        wait_pid(procs.wmi_create(["reg.exe", *args], str(self.root)))

    def reg_import(self, key, values):
        """Writes values ({name: .reg data}) under key with one reg.exe import."""
        lines = ["Windows Registry Editor Version 5.00", "", "[HKEY_CURRENT_USER%s]" % key[len("HKCU"):]]
        lines += ['"%s"=%s' % (name, data) for name, data in values.items()]
        path = self.root / ("%s.reg" % uuid.uuid4().hex[:8])
        path.write_bytes(b"\xff\xfe" + ("\r\n".join(lines) + "\r\n").encode("utf-16-le"))
        self.reg("import", str(path))

    def poll(self, key, until):
        """WMI snapshots of key until until(snapshot) holds, for up to POLL_S seconds."""
        deadline = time.monotonic() + POLL_S
        while True:
            snap = baseline.registry_snapshot(self.P, self.poll_run, key=key)
            if until(snap):
                return snap
            if time.monotonic() > deadline:
                self.fail("the registry didn't reach the expected state in %d s: %r" % (POLL_S, snap))
            time.sleep(0.3)

    def wait_file(self, path, timeout=120):
        deadline = time.monotonic() + timeout
        while not path.exists():
            if time.monotonic() > deadline:
                self.fail("%s wasn't written in %d s" % (path.name, timeout))
            time.sleep(0.2)
        return jsonio.read(path)

    def hopoo(self):
        """A WMI snapshot of the Hopoo key, read only, in a run folder of its own."""
        return baseline.registry_snapshot(self.P, new_run(self.P, "hopoo-" + uuid.uuid4().hex[:8]))

    def test_regwatch_snapshot_test_key(self):
        key = self.make_key("snap")
        self.reg_import(key, {"Dword": "dword:00000064", "Qword": "hex(b):00,01,02,03,04,05,06,07",
                              "Sz": '"hello"', "Expand": "hex(2):25,00,54,00,45,00,4d,00,50,00,25,00,00,00",
                              "Multi": "hex(7):61,00,00,00,62,00,00,00,00,00", "Binary": "hex:de,ad,be,ef"})
        snap = self.poll(key, lambda s: len(s["values"]) == 6)
        self.assertEqual(snap["values"], {
            "Dword": {"type": "dword", "data": 100},
            "Qword": {"type": "qword", "data": 0x0706050403020100},
            "Sz": {"type": "sz", "data": "hello"},
            "Expand": {"type": "expand_sz", "data": "%TEMP%\0".encode("utf-16-le").hex()},
            "Multi": {"type": "multi_sz", "data": "a\0b\0\0".encode("utf-16-le").hex()},
            "Binary": {"type": "binary", "data": "deadbeef"}})
        self.assertEqual((snap["key"], snap["exists"]), (key, True))
        self.assertIsInstance(snap["lastWrite"], int)
        self.assertEqual(baseline.registry_after_settle(self.P, self.poll_run, key=key), "match")
        self.assertFalse((self.poll_run / "registry-check.json").exists())
        missing = self.poll(key + "-missing", lambda s: True)
        self.assertEqual((missing["exists"], missing["values"], missing["lastWrite"]), (False, {}, None))
        self.assertFalse((self.P.lab_root / "golden" / "registry.json").exists())

    def test_regwatch_restore_test_key(self):
        game_was_running = procs.game_running()
        hopoo_before = self.hopoo()
        self.assertEqual(jsonio.read(self.P.lab_root / "golden" / "registry.json"), hopoo_before)
        key = self.make_key("restore")
        self.reg_import(key, {"Width": "dword:00000a00", "Mode": "dword:00000001", "Name": '"lab"'})
        self.poll(key, lambda s: len(s["values"]) == 3)
        pre = baseline.registry_snapshot(self.P, self.run, key=key)
        self.assertEqual((jsonio.read(self.run / "registry.json"), len(pre["values"])), (pre, 3))
        self.reg_import(key, {"Width": "dword:00000500", "Added": "hex:01,02"})
        self.poll(key, lambda s: s["values"].get("Width", {}).get("data") == 0x500 and "Added" in s["values"])
        child = subprocess.Popen([sys.executable, "-B", "-I", "-c", "import time; time.sleep(1)"])
        self.addCleanup(child.wait)
        with procs.open_process(child.pid) as proc:
            created = proc.created()
        watcher = procs.wmi_create([sys.executable, "-B", "-I", str(REGWATCH), "watch", str(child.pid), str(created),
                                    str(self.run), "--key", key], str(self.run))
        check = self.wait_file(self.run / "registry-check.json")
        wait_pid(watcher)
        self.assertEqual(check["changed"], [{"name": "Width", "type": "dword", "before": 0xa00, "after": 0x500}])
        self.assertEqual((check["added"], check["removed"]), ([{"name": "Added", "type": "binary", "data": "0102"}], []))
        self.assertTrue(check["lastWriteChanged"])
        dry = baseline.registry_restore(self.P, self.run, dry_run=True, key=key)
        self.assertEqual((dry["applied"], sorted(dry["remaining"])), (False, ["Added", "Width"]))
        self.assertEqual(self.poll(key, lambda s: True)["values"]["Width"]["data"], 0x500)     # the dry run wrote nothing
        done = baseline.registry_restore(self.P, self.run, key=key)
        self.assertEqual(sorted(done["ops"], key=lambda o: o["name"]),
                         [{"op": "delete", "name": "Added"}, {"op": "set", "name": "Width"}])
        self.assertEqual((done["applied"], done["skipped"], done["remaining"]), (True, [], []))
        self.assertEqual(self.poll(key, lambda s: s["values"] == pre["values"])["values"], pre["values"])
        hopoo_after = self.hopoo()
        if not (game_was_running or procs.game_running()):     # the running game rewrites it when its window moves
            self.assertEqual((hopoo_after["values"], hopoo_after["lastWrite"]),
                             (hopoo_before["values"], hopoo_before["lastWrite"]))

    def test_regwatch_restore_refuses_mismatch(self):
        key = self.make_key("mismatch")
        check = regwatch.check(SNAP, SNAP, with_value(SNAP, W, "dword", 1280))
        cases = (("is for another key", SNAP, check),                           # registry.json names the Hopoo key
                 ("holds an error", dict(SNAP, key=key), {"error": "no pre-launch snapshot"}),
                 ("no registry-check.json", dict(SNAP, key=key), None))
        for why, pre, chk in cases:
            with self.subTest(why=why):
                jsonio.write_atomic(self.run / "registry.json", pre)
                if chk is None:
                    (self.run / "registry-check.json").unlink(missing_ok=True)
                else:
                    jsonio.write_atomic(self.run / "registry-check.json", chk)
                result = baseline.registry_restore(self.P, self.run, key=key)
                self.assertFalse(result["applied"])
                self.assertEqual((result["ops"], result["remaining"]), ([], []))
                self.assertIn(why, result["error"])
        self.assertFalse(self.poll(key, lambda s: True)["exists"])          # nothing was written


if __name__ == "__main__":
    unittest.main()
