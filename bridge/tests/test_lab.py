import _winapi
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import warnings
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from runpilot import config, fsutil, lab, procs
from tests import fake_host, fixtures

RID = "20261209-061500-base"
OTHER_RID = "20261209-061501-other"
GONE_RID = "20261209-061502-gone"
NO_SUCH_PID = 0xFFFFFFFC   # a multiple of 4 far above any real process id
UUID4 = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"


def created_of(pid):
    h = procs.open_process(pid)
    assert h is not None
    with h:
        return h.created()


def read_json(path):
    return json.loads(Path(path).read_text("utf-8"))


class LabTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.P = fixtures.make_world(self.root)
        self.lab = self.P.lab_root
        self.tdir = self.lab / "cloud-template"
        self.ups = self.tdir / "UserProfiles"
        self.enterContext(warnings.catch_warnings())
        warnings.simplefilter("error", lab.LabWarning)      # a warning no test expects fails it

    def sleeper(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"], stdin=subprocess.DEVNULL)

        def end():
            if child.poll() is None:
                child.kill()
            child.wait()
        self.addCleanup(end)
        return child

    def junction(self, target, link):
        _winapi.CreateJunction(str(target), str(link))

        def unlink():
            if os.path.lexists(link):
                os.rmdir(link)       # removes the junction itself, never its target
        self.addCleanup(unlink)


class InitTests(LabTestCase):
    def test_init_builds_template_without_his_guid(self):
        info = lab.init(self.P)
        self.assertTrue(info["built"])
        for name in ("profiles", "runs", "results", "golden"):
            self.assertTrue((self.lab / name).is_dir(), name)
        xmls = sorted(self.ups.glob("*.xml"))
        self.assertEqual(len(xmls), 1)
        guid = xmls[0].stem
        self.assertRegex(guid, UUID4)
        self.assertEqual(info["testGuid"], guid)
        raw = xmls[0].read_bytes()
        self.assertIn(b"<name>RunPilot Test</name>", raw)
        self.assertEqual(fixtures.strip_name(raw), fixtures.strip_name(fixtures.HIS_XML))   # every other byte
        cfg = (self.ups / "config.cfg").read_bytes()
        self.assertFalse(cfg.startswith(b"\xef\xbb\xbf"))
        self.assertTrue(cfg.endswith(b"resolution 1280x720x60;\r\n"))      # his file's line ends
        lines = cfg.decode("utf-8").splitlines()
        self.assertEqual(lines[:-8], fixtures.CLOUD_KEPT)                   # his lines minus his profile line
        self.assertEqual(lines[-8:], [line.replace("<testguid>", guid) for line in fixtures.TEMPLATE_LINES])
        record = read_json(self.tdir / "template.json")
        self.assertEqual(set(record), {"testGuid", "sourceSha256", "created"})
        self.assertEqual(record["testGuid"], guid)
        self.assertEqual(record["sourceSha256"], hashlib.sha256(fixtures.HIS_XML).hexdigest())
        self.assertIsNotNone(datetime.fromisoformat(record["created"]).tzinfo)
        text = fixtures.all_text_under(self.lab)
        for secret in (fixtures.HIS_GUID, fixtures.OTHER_GUID, fixtures.HIS_NAME.lower()):
            self.assertNotIn(secret, text)

    def test_init_takes_the_last_main_profile_line(self):
        (self.P.game_config_dir / "config.cfg").write_bytes(
            b"user_profile_main " + fixtures.OTHER_GUID.encode() + b";\r\n"
            b'user_profile_main "' + fixtures.HIS_GUID.upper().encode() + b'";\r\n')
        info = lab.init(self.P)
        raw = (self.ups / (info["testGuid"] + ".xml")).read_bytes()
        self.assertEqual(fixtures.strip_name(raw), fixtures.strip_name(fixtures.HIS_XML))
        self.assertEqual(info["sourceSha256"], hashlib.sha256(fixtures.HIS_XML).hexdigest())
        self.assertNotIn(fixtures.HIS_GUID, fixtures.all_text_under(self.lab))

    def test_init_is_read_only_on_sources(self):
        before = fixtures.tree_state(self.P.steam_dir, self.P.tmm_data)
        lab.init(self.P)
        lab.init(self.P, refresh=True)
        lab.new_run(self.P, "base")
        self.assertEqual(fixtures.tree_state(self.P.steam_dir, self.P.tmm_data), before)

    def test_init_builds_once_and_refresh_rebuilds(self):
        first = lab.init(self.P)
        xml = self.ups / (first["testGuid"] + ".xml")
        os.utime(xml, ns=(10 ** 9, 10 ** 9))
        again = lab.init(self.P)
        self.assertFalse(again["built"])
        self.assertEqual(again["testGuid"], first["testGuid"])
        self.assertEqual(xml.stat().st_mtime_ns, 10 ** 9)
        his = self.P.remote_dir / "UserProfiles" / (fixtures.HIS_GUID + ".xml")
        his.write_bytes(fixtures.HIS_XML.replace(b"4242", b"5000"))
        self.assertFalse(lab.init(self.P)["built"])           # his profile changed: nothing until a refresh
        self.assertIn(b"<coins>4242</coins>", xml.read_bytes())
        fresh = lab.init(self.P, refresh=True)
        self.assertTrue(fresh["built"])
        self.assertEqual(fresh["testGuid"], first["testGuid"])    # the test profile keeps its GUID
        self.assertIn(b"<coins>5000</coins>", xml.read_bytes())
        self.assertNotEqual(fresh["sourceSha256"], first["sourceSha256"])
        # a refresh that can't read his profile leaves the template as it was
        kept = fixtures.tree_state(self.tdir)
        his.unlink()
        with self.assertRaises(lab.LabError):
            lab.init(self.P, refresh=True)
        self.assertEqual(fixtures.tree_state(self.tdir), kept)
        his.write_bytes(fixtures.HIS_XML)
        # a template that lost its record is built again under a new GUID, and the old file goes
        (self.tdir / "template.json").unlink()
        rebuilt = lab.init(self.P)
        self.assertTrue(rebuilt["built"])
        self.assertNotEqual(rebuilt["testGuid"], first["testGuid"])
        self.assertEqual(sorted(p.name for p in self.ups.iterdir()),
                         sorted([rebuilt["testGuid"] + ".xml", "config.cfg"]))
        (self.ups / "config.cfg").unlink()                  # a template missing a file is built again
        self.assertTrue(lab.init(self.P)["built"])
        self.assertTrue((self.ups / "config.cfg").is_file())

    def test_init_refuses_bad_sources(self):
        def game_cfg(P, data):
            (P.game_config_dir / "config.cfg").write_bytes(data)

        def his_xml(P, data):
            (P.remote_dir / "UserProfiles" / (fixtures.HIS_GUID + ".xml")).write_bytes(data)

        guid = fixtures.HIS_GUID.encode()
        cases = {
            "no main profile line": lambda P: game_cfg(P, b"volume_master 1;\r\n"),
            "a main profile that climbs out of its folder": lambda P: (
                game_cfg(P, b"user_profile_main ..\\x;\r\n"), fixtures.put(P.remote_dir / "x.xml", fixtures.HIS_XML)),
            "no game config": lambda P: (P.game_config_dir / "config.cfg").unlink(),
            "no profile file": lambda P: (P.remote_dir / "UserProfiles" / (fixtures.HIS_GUID + ".xml")).unlink(),
            "no name element": lambda P: his_xml(P, fixtures.HIS_XML.replace(b"<name>Fake Player</name>", b"")),
            "his GUID inside the XML": lambda P: his_xml(P, fixtures.HIS_XML.replace(
                b"<stats>", b"<id>" + guid.upper() + b"</id><stats>")),
            "his GUID in another cloud config line": lambda P: (P.remote_dir / "UserProfiles" / "config.cfg")
            .write_bytes(b'bind x "user_profile_main ' + guid + b'";\r\n'),
        }
        for i, (why, breakit) in enumerate(cases.items()):
            with self.subTest(why):
                P = fixtures.make_world(self.root / ("w%d" % i))
                breakit(P)
                with self.assertRaises(lab.LabError):
                    lab.init(P)
                ups = P.lab_root / "cloud-template" / "UserProfiles"
                self.assertEqual(list(ups.iterdir()) if ups.exists() else [], [])
                self.assertFalse((P.lab_root / "cloud-template" / "template.json").exists())

    def test_init_refuses_a_lab_inside_his_folders(self):
        for i, inside in enumerate((self.P.game_dir / "lab", self.P.tmm_data / "lab", self.P.remote_dir / "lab")):
            with self.subTest(i):
                P = config.load(fixtures.world_env(self.root, RUNPILOT_LAB=str(inside)))
                with self.assertRaises(config.UnsafePathError):
                    lab.init(P)
                self.assertFalse(inside.exists())


class RunTests(LabTestCase):
    def test_new_run_has_userprofiles_persist_frames(self):
        with self.assertRaises(lab.LabError):
            lab.new_run(self.P, "base")                  # no template yet
        info = lab.init(self.P)
        run = lab.new_run(self.P, "base", "smoke")
        self.assertEqual(run.parent, self.lab / "runs")
        self.assertRegex(run.name, r"^\d{8}-\d{6}-base-smoke$")
        stamp = datetime.strptime(run.name[:15], "%Y%m%d-%H%M%S")
        self.assertLess(abs((datetime.now() - stamp).total_seconds()), 120)
        self.assertEqual(sorted(p.name for p in run.iterdir()), ["cloud", "frames", "persist"])
        self.assertEqual(list((run / "persist").iterdir()) + list((run / "frames").iterdir()), [])
        ups = run / "cloud" / "UserProfiles"
        names = sorted([info["testGuid"] + ".xml", "config.cfg"])
        self.assertEqual(sorted(p.name for p in ups.iterdir()), names)
        for name in names:
            self.assertEqual((ups / name).read_bytes(), (self.ups / name).read_bytes())
        self.assertRegex(lab.new_run(self.P, "base").name, r"^\d{8}-\d{6}-base$")

    def test_new_run_refuses_bad_names(self):
        lab.init(self.P)
        bad = [("Base", ""), ("-base", ""), ("b" * 33, ""), ("ba se", ""), ("", ""), ("..", ""),
               ("base", "Smoke"), ("base", "x" * 25), ("base", "a/b"), ("base", "a_b"), (7, ""), ("base", None)]
        for profile, label in bad:
            with self.subTest(profile=profile, label=label):
                with self.assertRaises(lab.LabError):
                    lab.new_run(self.P, profile, label)
        self.assertEqual(list((self.lab / "runs").iterdir()), [])
        self.assertRegex(lab.new_run(self.P, "b" * 32, "x" * 24).name, r"^\d{8}-\d{6}-b{32}-x{24}$")

    def test_new_run_ids_differ_within_a_second(self):
        lab.init(self.P)
        clock = fake_host.fake_time(self, lab)               # the second a run starts in lasts until somebody waits
        self.enterContext(mock.patch.object(lab, "datetime", clock.datetimes()))
        a = lab.new_run(self.P, "base", "same")
        b = lab.new_run(self.P, "base", "same")
        self.assertNotEqual(a.name, b.name)
        self.assertTrue(a.is_dir() and b.is_dir())
        # this second and the next are taken, so the run has to wait for a free one
        start = lab.datetime.now()
        taken = {fixtures.run_id_at(start + timedelta(seconds=s), "base", "busy") for s in (0, 1)}
        for name in taken:
            (self.lab / "runs" / name).mkdir()
        c = lab.new_run(self.P, "base", "busy")
        self.assertNotIn(c.name, taken)
        self.assertRegex(c.name, r"^\d{8}-\d{6}-base-busy$")
        when = lab.datetime.now()
        lab.new_run(self.P, "fixed", now=when)
        with self.assertRaises(lab.LabError):
            lab.new_run(self.P, "fixed", now=when)        # a fixed clock can't wait for the next second

    def test_new_run_acl_owner_only(self):
        lab.init(self.P)
        run = lab.new_run(self.P, "base")
        me = fixtures.sddl_trustee(fixtures.user_sid())
        flags, aces = fixtures.dacl(run)
        self.assertIn("P", flags, "the run folder still inherits its parent's access")
        self.assertTrue(aces, "the run folder has no access entries")
        self.assertTrue(all(a[0] == "A" and a[2] == "FA" and a[5] == me for a in aces),
                        "the run folder's access list names someone besides the current user")
        self.assertTrue(any("OI" in a[1] and "CI" in a[1] for a in aces),
                        "the entry isn't inherited by the files and folders inside")
        for inside in (run / "cloud" / "UserProfiles" / "config.cfg", run / "frames"):
            flags, aces = fixtures.dacl(inside)
            self.assertTrue(aces and all(a[5] == me for a in aces),
                            "something in the run folder is open to someone else")

    def test_owner_only_drops_preexisting_explicit_aces(self):
        # An elevated creator under a parent with CREATOR OWNER gets an explicit Administrators ACE on mkdir;
        # _owner_only must replace the whole DACL rather than keeping explicit ACEs for other principals.
        folder = self.root / "with-explicit"
        folder.mkdir()
        icacls = Path(os.environ.get("SystemRoot") or r"C:\Windows") / "System32" / "icacls.exe"
        subprocess.run([str(icacls), str(folder), "/grant", "*S-1-1-0:(OI)(CI)R"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        _, before = fixtures.dacl(folder)
        self.assertTrue(any(a[5] == "WD" for a in before), "precondition: Everyone ACE wasn't added")
        lab._owner_only(folder)
        me = fixtures.sddl_trustee(fixtures.user_sid())
        flags, aces = fixtures.dacl(folder)
        self.assertIn("P", flags)
        self.assertTrue(aces and all(a[0] == "A" and a[2] == "FA" and a[5] == me for a in aces))


class LockTests(LabTestCase):
    def setUp(self):
        super().setUp()
        lab.init(self.P)
        self.lockf = self.lab / "lock"

    def write_lock(self, pid, created, run_id=GONE_RID):
        self.lockf.write_text(json.dumps({"pid": pid, "pidCreated": created, "runId": run_id,
                                          "created": "2026-12-09T06:15:02-05:00"}), encoding="utf-8")

    def end(self, child):
        h = procs.open_process(child.pid)
        assert h is not None
        with h:
            self.assertTrue(h.terminate(h.expect()))
        child.wait()

    def test_lock_exclusive_and_stale_needs_pid_and_creation_time(self):
        with self.assertRaises(lab.LabError):
            lab.Lock(self.P, "base")                     # not a run id
        me = created_of(os.getpid())
        with lab.Lock(self.P, RID) as held:
            record = read_json(self.lockf)
            self.assertEqual(set(record), {"pid", "pidCreated", "runId", "created"})
            self.assertEqual((record["pid"], record["pidCreated"], record["runId"]), (os.getpid(), me, RID))
            self.assertIsNotNone(datetime.fromisoformat(record["created"]).tzinfo)
            self.assertIsNone(held.warning)
            with self.assertRaises(lab.LabLocked) as cm:
                lab.Lock(self.P, OTHER_RID).acquire()
            self.assertEqual(cm.exception.run_id, RID)
            self.assertEqual(str(cm.exception), "the lab is locked by run " + RID)
            info = lab.lock_info(self.P)
            self.assertTrue(info["alive"])
            self.assertEqual(info["runId"], RID)
        self.assertFalse(self.lockf.exists())
        self.assertIsNone(lab.lock_info(self.P))

        # stale: no process has that pid, or the process with that pid started at another time
        for pid, created in ((NO_SUCH_PID, me), (os.getpid(), me + 1)):
            with self.subTest(pid=pid, created=created):
                self.write_lock(pid, created)
                self.assertFalse(lab.lock_info(self.P)["alive"])
                with self.assertWarns(lab.LabWarning):
                    with lab.Lock(self.P, RID) as lk:
                        self.assertIn(GONE_RID, lk.warning)
                        self.assertEqual(read_json(self.lockf)["pid"], os.getpid())
                self.assertFalse(self.lockf.exists())

        # held: a running process with that creation time, whatever it is
        child = self.sleeper()
        self.write_lock(child.pid, created_of(child.pid))
        with self.assertRaises(lab.LabLocked):
            lab.Lock(self.P, RID).acquire()
        self.assertTrue(lab.lock_info(self.P)["alive"])
        # once it has exited it holds nothing, even while a handle to it is still open
        self.end(child)
        self.assertFalse(lab.lock_info(self.P)["alive"])
        with self.assertWarns(lab.LabWarning):
            self.assertTrue(lab.Lock(self.P, RID).acquire().release())

        # unreadable: being written for a moment, stale after that
        self.lockf.write_bytes(b"")
        with self.assertRaises(lab.LabError) as cm:
            lab.Lock(self.P, RID).acquire()
        self.assertNotIsInstance(cm.exception, lab.LabLocked)
        self.assertTrue(lab.lock_info(self.P)["alive"])
        old = time.time() - 60
        os.utime(self.lockf, (old, old))
        self.assertFalse(lab.lock_info(self.P)["alive"])
        with self.assertWarns(lab.LabWarning):
            with lab.Lock(self.P, RID):
                pass
        self.assertFalse(self.lockf.exists())

    def test_lock_reclaim_race_leaves_one_holder(self):
        # Two launches find the same stale lock. The one that deletes it second must not delete the fresh
        # lock the other wrote meanwhile: only one of them may end up holding the lab.
        self.write_lock(NO_SUCH_PID, created_of(os.getpid()))
        a, b = lab.Lock(self.P, OTHER_RID), lab.Lock(self.P, RID)
        real_unlink = lab._unlink
        inner = {}

        def unlink(path):
            if Path(path) == self.lockf and "a" not in inner:
                inner["a"] = None             # b is about to delete the stale lock: a gets there first
                try:
                    a.acquire()
                    inner["a"] = "held"
                except lab.LabError as e:
                    inner["a"] = e
            return real_unlink(path)

        fake_host.fake_time(self, lab)                           # a waits for b's guard to go, and gives up
        with mock.patch.object(lab, "_unlink", unlink), warnings.catch_warnings():
            warnings.simplefilter("ignore", lab.LabWarning)
            b.acquire()
        self.assertIsInstance(inner["a"], lab.LabError)
        self.assertEqual(read_json(self.lockf)["runId"], RID)
        self.assertTrue(b.release())

    def test_lock_reclaim_guard_left_by_a_crash_goes_stale(self):
        self.write_lock(NO_SUCH_PID, created_of(os.getpid()))
        guard = self.lab / "lock.reclaim"
        guard.write_bytes(b"")
        clock = fake_host.fake_time(self, lab)
        started = clock.monotonic()
        with self.assertRaises(lab.LabError) as cm:            # another launch is reclaiming: wait, then give up
            lab.Lock(self.P, RID).acquire()
        self.assertNotIsInstance(cm.exception, lab.LabLocked)
        self.assertAlmostEqual(clock.monotonic() - started, lab.RECLAIM_WAIT_S, delta=0.1)
        old = time.time() - 60
        os.utime(guard, (old, old))                              # left by a launch that died mid-reclaim
        with self.assertWarns(lab.LabWarning):
            with lab.Lock(self.P, RID):
                self.assertEqual(read_json(self.lockf)["runId"], RID)
        self.assertFalse(guard.exists())
        self.assertFalse(self.lockf.exists())

    def test_lock_handover_and_adopt(self):
        child = self.sleeper()
        c_created = created_of(child.pid)
        with lab.Lock(self.P, RID) as lk:
            stamp = read_json(self.lockf)["created"]
            for pid, created in ((0, c_created), (True, c_created), (child.pid, 0)):
                with self.assertRaises(ValueError):
                    lk.handover(pid, created)
            with self.assertRaises(lab.LabError):
                lk.handover(child.pid, c_created + 1)    # no process has that pid with that creation time
            self.assertEqual(read_json(self.lockf)["pid"], os.getpid())
            lk.handover(child.pid, c_created)
            self.assertEqual(read_json(self.lockf),
                             {"pid": child.pid, "pidCreated": c_created, "runId": RID, "created": stamp})
            with self.assertRaises(lab.LabError):
                lk.handover(child.pid, c_created)        # not ours to hand on any more
        self.assertTrue(self.lockf.exists())             # leaving the block didn't release a handed-over lock
        with self.assertRaises(lab.LabLocked):
            lab.Lock(self.P, OTHER_RID).acquire()
        with self.assertRaises(lab.LabError):
            lab.Lock.adopt(self.P, RID)                  # handed to the child, not to this process

        self.end(child)
        with self.assertWarns(lab.LabWarning):
            lk = lab.Lock(self.P, RID).acquire()         # the child is gone, so its lock is stale
        lk.handover(os.getpid(), created_of(os.getpid()))   # the way the watcher receives it
        with self.assertRaises(lab.LabError):
            lab.Lock.adopt(self.P, OTHER_RID)
        adopted = lab.Lock.adopt(self.P, RID)
        self.assertTrue(adopted.release())
        self.assertFalse(self.lockf.exists())
        self.assertFalse(adopted.release())

        # a lock someone else replaced is left alone on release
        with self.assertWarns(lab.LabWarning):
            with lab.Lock(self.P, RID):
                self.write_lock(NO_SUCH_PID, 5)
        self.assertEqual(read_json(self.lockf)["pid"], NO_SUCH_PID)

    def test_lock_holder_this_process_can_only_query(self):
        # a watcher started elevated: this process may wait on it and read its start time, but not end it
        child = self.sleeper()
        created = created_of(child.pid)
        fixtures.restrict_to_query(child)
        with fixtures.without_debug_privilege():
            with lab.Lock(self.P, RID) as lk:
                lk.handover(child.pid, created)
            self.assertTrue(lab.lock_info(self.P)["alive"])
            with self.assertRaises(lab.LabLocked):
                lab.Lock(self.P, OTHER_RID).acquire()
            self.assertEqual(read_json(self.lockf)["pid"], child.pid)


class RetentionTests(LabTestCase):
    def setUp(self):
        super().setUp()
        lab.init(self.P)
        self.runs = self.lab / "runs"
        self.now = datetime.now().replace(microsecond=0)

    def ago(self, days):
        return self.now - timedelta(days=days)

    def test_retention_keeps_marked_and_refuses_outside_runs(self):
        kept = fixtures.make_run(self.P, self.ago(8), "kept", keep=True)
        plain = fixtures.make_run(self.P, self.ago(8), "plain")
        fresh = fixtures.make_run(self.P, self.ago(1), "fresh")
        outside = self.root / "outside"
        fixtures.put(outside / "frames" / "f-0001.png", b"png")
        fixtures.put(outside / "data.bin", b"precious")
        link = self.runs / fixtures.run_id_at(self.ago(9), "linked")
        self.junction(outside, link)
        (self.runs / "notes").mkdir()                    # not a run id: never touched
        before = fixtures.tree_state(outside)
        with self.assertWarns(lab.LabWarning):
            report = lab.retention(self.P, now=self.now)
        self.assertEqual(report, {"removed": [], "framesRemoved": [plain.name], "refused": [link.name], "failed": []})
        self.assertTrue((kept / "frames" / "f-0001.png").exists())
        self.assertFalse((plain / "frames").exists())
        self.assertTrue((plain / "events.jsonl").exists())
        self.assertTrue((fresh / "frames" / "f-0001.png").exists())
        self.assertTrue(os.path.lexists(link))
        self.assertEqual(fixtures.tree_state(outside), before)
        with self.assertWarns(lab.LabWarning):
            report = lab.retention(self.P, max_runs=1, now=self.now)
        self.assertEqual(report, {"removed": [plain.name], "framesRemoved": [], "refused": [link.name], "failed": []})
        self.assertEqual(sorted(p.name for p in self.runs.iterdir()),
                         sorted([kept.name, fresh.name, link.name, "notes"]))
        self.assertEqual(fixtures.tree_state(outside), before)

    def test_retention_refuses_links_and_hard_links_inside(self):
        precious = self.root / "precious.bin"
        precious.write_bytes(b"precious")
        hard = fixtures.make_run(self.P, self.ago(30), "hardlink")
        os.link(precious, hard / "cloud" / "UserProfiles" / "second-name.bin")
        target = self.root / "target"
        fixtures.put(target / "x.txt", b"keep me")
        junction = fixtures.make_run(self.P, self.ago(31), "junction")
        self.junction(target, junction / "persist" / "j")
        frames_link = fixtures.make_run(self.P, self.ago(10), "frameslink", frames=False)
        target2 = self.root / "target2"
        fixtures.put(target2 / "f-0001.png", b"png")
        self.junction(target2, frames_link / "frames")
        before = fixtures.tree_state(target, target2)
        with self.assertWarns(lab.LabWarning):
            report = lab.retention(self.P, max_runs=1, now=self.now)
        self.assertEqual(report["removed"], [])
        self.assertEqual(report["framesRemoved"], [])
        self.assertEqual(sorted(report["refused"]), sorted([hard.name, junction.name, frames_link.name]))
        for run in (hard, junction, frames_link):
            self.assertTrue((run / "events.jsonl").exists(), "a refused run lost files")
        self.assertEqual(precious.read_bytes(), b"precious")
        self.assertEqual(os.stat(precious).st_nlink, 2)
        self.assertEqual(fixtures.tree_state(target, target2), before)

    def test_retention_checks_its_arguments_and_tolerates_no_runs(self):
        for bad in (-1, True, 2.5, "20"):
            with self.subTest(bad=bad):
                with self.assertRaises((TypeError, ValueError)):
                    lab.retention(self.P, max_runs=bad)
        os.rmdir(self.runs)
        self.assertEqual(lab.retention(self.P), {"removed": [], "framesRemoved": [], "refused": [], "failed": []})

    def test_retention_spares_the_run_the_lock_names(self):
        locked = fixtures.make_run(self.P, self.ago(30), "locked")
        plain = fixtures.make_run(self.P, self.ago(20), "plain")
        # live holder or not: the run stays until the lock goes, since its game may still write there
        (self.lab / "lock").write_text(json.dumps({"pid": NO_SUCH_PID, "pidCreated": 5, "runId": locked.name,
                                                   "created": "2026-12-09T06:15:02-05:00"}), encoding="utf-8")
        report = lab.retention(self.P, max_runs=0, now=self.now)
        self.assertEqual(report, {"removed": [plain.name], "framesRemoved": [], "refused": [], "failed": []})
        self.assertTrue((locked / "frames" / "f-0001.png").exists())

    def test_new_run_spares_itself_when_the_clock_went_back(self):
        for i in range(20):
            fixtures.make_run(self.P, self.now + timedelta(minutes=i + 1), "later")
        new = lab.new_run(self.P, "base", now=self.now)     # older than the 20 newest by its id
        self.assertTrue((new / "cloud" / "UserProfiles" / "config.cfg").is_file())
        self.assertEqual(len(list(self.runs.iterdir())), 21)

    def test_retention_reports_a_run_it_could_not_finish_and_goes_on(self):
        stuck = fixtures.make_run(self.P, self.ago(20), "stuck")
        plain = fixtures.make_run(self.P, self.ago(30), "plain")
        held = open(stuck / "events.jsonl", "rb")             # Windows won't delete a file held open
        self.addCleanup(held.close)
        fake_host.fake_time(self, fsutil)
        with self.assertWarns(lab.LabWarning):
            report = lab.retention(self.P, max_runs=0, now=self.now)
        self.assertEqual(report, {"removed": [plain.name], "framesRemoved": [], "refused": [],
                                  "failed": [stuck.name]})
        self.assertTrue((stuck / "events.jsonl").exists())
        held.close()
        self.assertEqual(lab.retention(self.P, max_runs=0, now=self.now)["removed"], [stuck.name])
        self.assertFalse(os.path.lexists(stuck))

    def test_new_run_applies_retention(self):
        olds = [fixtures.make_run(self.P, self.ago(40 - i)) for i in range(21)]
        (olds[0] / "keep").write_bytes(b"")
        new = lab.new_run(self.P, "base")
        expect = {o.name for o in olds} - {olds[1].name} | {new.name}
        self.assertEqual({p.name for p in self.runs.iterdir()}, expect)
        self.assertTrue((olds[0] / "frames").exists())
        self.assertFalse((olds[2] / "frames").exists())


if __name__ == "__main__":
    unittest.main()
