"""Where a start's seconds go: the line each launch leaves in boots.jsonl, what rp launch says at the end, and the
rp boots table. The run folders here are made up, with numbers shaped like a real start's."""

import contextlib
import ctypes
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from runpilot import boots, cli, config, jsonio, lab, launcher
from tests import fixtures
from tests.fake_host import HostTestCase, filetime, world_env

REPO = Path(__file__).resolve().parents[2]
RUN = "20261209-101500-smoke"
CREATED = "2026-12-09T10:15:00.000-06:00"
SENT = datetime.fromisoformat(CREATED).timestamp()
STARTED = SENT + 1.9                        # when Windows made the game's process: every t counts from here
TOKEN = "tok-" + "Zz9" * 13

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE]
_k32.SetFileTime.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]


def stamp(path, made, changed):
    """Gives path the creation and change times of a file a game wrote."""
    handle = _k32.CreateFileW(str(path), 0x100, 7, None, 3, 0, None)          # FILE_WRITE_ATTRIBUTES, OPEN_EXISTING
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        times = [ctypes.c_uint64(filetime(when)) for when in (made, changed)]
        if not _k32.SetFileTime(handle, ctypes.byref(times[0]), None, ctypes.byref(times[1])):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _k32.CloseHandle(handle)


def mark(name, at):
    return event("boot.mark", at, name=name)


def event(kind, at, **data):
    """An event `at` seconds after the Steam command."""
    return {"seq": 1, "t": round(SENT + at - STARTED, 3), "frame": 0, "gt": None, "wall": "x", "kind": kind, "data": data}


def log(at, text, source="BepInEx", **more):
    return dict({"seq": 1, "t": round(SENT + at - STARTED, 3), "frame": 0, "level": "info", "source": source,
                 "text": text}, **more)


START_MARKS = (("loaded", 38.1), ("late-steps", 38.6), ("logbook", 38.7), ("title-asked", 38.7), ("title", 39.9),
               ("assets", 40.6))
RUN_MARKS = (("run", 60.0), ("host", 60.2), ("lobby", 63.6), ("pregame", 64.9), ("stage", 66.4), ("player", 68.0))
EVENTS = [mark(name, at) for name, at in START_MARKS] + [event("harness.ready", 41.2, stage="title")]
LOGS = [dict(log(0, "BepInEx 5.4.2122"), t=0, startup=True), log(15.0, "RunPilot: hooking"), log(15.4, "RunPilot: layer save ok"),
        log(16.2, "RunPilot: armed; listening on 127.0.0.1:17630"), log(25.0, "a long wait after it")]
AT = dict({"process": 1.9, "claim": 4.3, "guard": 9.8, "hello": 16.2, "ready": 41.2}, **dict(START_MARKS))


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="rp-boots-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.P = fixtures.make_world(self.root)
        self.ledger = self.P.lab_root / "boots.jsonl"
        (self.P.lab_root / "runs").mkdir(parents=True)

    def put_lines(self, path, rows):
        fixtures.put(path, "".join(json.dumps(r) + "\n" for r in rows).encode())

    def run_folder(self, run_id=RUN, events=EVENTS, logs=LOGS, run=None, hello_plugins=3):
        """A run folder as a game leaves it: the guard claimed at 4.3 s and finished at 9.8, hello came at 16.2."""
        folder = self.P.lab_root / "runs" / run_id
        folder.mkdir(parents=True)
        record = {"runId": run_id, "profile": "smoke", "created": CREATED, "token": TOKEN, "pid": 4321,
                  "pidCreated": filetime(STARTED), "boot": {"build": "1a2b3c4d"}}
        record.update(run or {})
        jsonio.write_atomic(folder / "run.json", record)
        jsonio.write_atomic(folder / "guard.json", {"pid": 4321, "processStart": "x", "finished": True})
        stamp(folder / "guard.json", SENT + 4.3, SENT + 9.8)
        jsonio.write_atomic(folder / "hello.json", {
            "protocol": 1, "plugin": {"guid": "g", "version": "0.2.0"}, "plugins": [{"guid": str(i)} for i in range(hello_plugins)]})
        stamp(folder / "hello.json", SENT + 16.2, SENT + 41.3)
        self.put_lines(folder / "watch.jsonl", [{"t": CREATED, "kind": "watching", "data": {}},
                                                {"t": CREATED, "kind": "guard_ok", "data": {"seconds": 8.3}}])
        self.put_lines(folder / "events.jsonl", events)
        self.put_lines(folder / "logs.jsonl", logs)
        return folder

    def line(self, run_id=RUN):
        boots.record(self.P, run_id)
        return [r for r in self.lines() if r["run"] == run_id][-1]

    def lines(self):
        return [json.loads(x) for x in self.ledger.read_text(encoding="utf-8").splitlines()]


class LineTests(Case):
    def test_every_stage_in_seconds_from_the_steam_command(self):
        self.run_folder(events=EVENTS + [mark(name, at) for name, at in RUN_MARKS])
        line = self.line()
        self.assertEqual((line["run"], line["profile"], line["created"]), (RUN, "smoke", CREATED))
        self.assertEqual((line["build"], line["plugins"]), ("0.2.0+1a2b3c4d", 3))
        self.assertEqual(line["at"], dict(AT, **dict(RUN_MARKS)))

    def test_only_the_first_run_start_counts(self):
        refused = [mark("run", 50.0)]                       # a survivor's name was wrong: it never got to the host command
        second = [mark(name, at + 100) for name, at in RUN_MARKS]
        self.run_folder(events=EVENTS + refused + [mark(name, at) for name, at in RUN_MARKS] + second)
        self.assertEqual(self.line()["at"], dict(AT, **dict(RUN_MARKS)))

    def test_a_first_run_start_that_never_got_a_stage(self):
        again = [event("harness.ready", 85.0), mark("run", 90.0), mark("host", 91.0), mark("stage", 95.0)]
        self.run_folder(events=EVENTS + [mark(name, at) for name, at in RUN_MARKS[:3]] + again)
        self.assertEqual(self.line()["at"], dict(AT, **dict(RUN_MARKS[:3])), "ready is the first one, not the one back at the title")

    def test_the_longest_silence_before_armed_and_the_line_that_ended_it(self):
        self.run_folder()
        self.assertEqual(self.line()["gap"], {"s": 0.8, "next": "BepInEx: RunPilot: armed; listening on 127.0.0.1:17630"})

    def test_the_protocol_shows_a_line_as_it_is_written(self):
        said = (REPO / "docs" / "PROTOCOL.md").read_text(encoding="utf-8").split("### 5.1 ")[1].split("\n## ")[0]
        example = json.loads(said.split("```json")[1].split("```")[0])
        self.run_folder(logs=[log(15.4, "RunPilot: layer save ok"),
                              log(16.2, "RunPilot: armed; listening on 127.0.0.1:17630", source="RunPilot")])
        line = self.line()
        self.assertEqual((list(line), line["gap"]), (list(example), example["gap"]))
        self.assertIn("cut to %d characters" % boots.LINE_CHARS, said)
        self.run_folder("20261209-101600-smoke", logs=[log(15.0, "a"), log(16.0, "x" * 500)])
        self.assertEqual(len(self.line("20261209-101600-smoke")["gap"]["next"]), boots.LINE_CHARS)

    def test_a_run_is_on_file_once(self):
        self.run_folder()
        boots.record(self.P, RUN)
        boots.record(self.P, RUN)
        self.assertEqual(len(self.lines()), 1)

    def test_no_personal_value_gets_into_the_file(self):
        home = str(self.P.locallow.parents[3])
        said = "reading %s\\mods for %s with %s\nsecond line" % (home, fixtures.HIS_NAME, TOKEN)
        self.run_folder(logs=[log(15.0, "a"), log(15.9, said), log(16.0, "RunPilot: armed; listening on 127.0.0.1:1")])
        text = json.dumps(self.line())
        self.assertIn(r"reading %USERPROFILE%\\mods for <profile name> with <token>", text)
        for value in (TOKEN, fixtures.HIS_NAME, "second line", json.dumps(home)[1:-1]):
            self.assertNotIn(value, text)

    def test_a_silence_is_kept_without_its_line_when_nothing_can_redact_it(self):
        self.run_folder()
        with mock.patch.object(boots.redact.Context, "load", side_effect=OSError("Steam holds the file")):
            self.assertEqual(self.line()["gap"], {"s": 0.8, "next": None})

    def test_a_run_from_before_the_marks(self):
        self.run_folder(events=[event("harness.ready", 133.0, stage="title"), event("run.start", 140.0)], run={"boot": None})
        line = self.line()
        self.assertEqual(line["at"], {"process": 1.9, "claim": 4.3, "guard": 9.8, "hello": 16.2, "ready": 133.0})
        self.assertEqual((line["build"], line["cpu"]), ("0.2.0", None))

    def test_a_start_that_died_before_hello(self):
        folder = self.run_folder(events=[])
        for name in ("hello.json", "events.jsonl"):
            (folder / name).unlink()
        self.put_lines(folder / "logs.jsonl", [log(15.0, "RunPilot: hooking")])
        line = self.line()
        self.assertEqual(line["at"], {"process": 1.9, "claim": 4.3, "guard": 9.8})
        self.assertEqual((line["gap"], line["plugins"], line["build"]), (None, None, "1a2b3c4d"))

    def test_a_guard_that_never_finished(self):
        folder = self.run_folder()
        jsonio.write_atomic(folder / "guard.json", {"pid": 4321})
        stamp(folder / "guard.json", SENT + 4.3, SENT + 4.3)
        self.put_lines(folder / "watch.jsonl", [])
        self.assertNotIn("guard", self.line()["at"])

    def test_the_watchers_log_stands_in_for_file_times_a_copy_lost(self):
        folder = self.run_folder()
        for name in ("guard.json", "hello.json"):
            stamp(folder / name, SENT + 9000, SENT + 50)     # a copied file is made after its last change
        self.put_lines(folder / "watch.jsonl", [{"t": CREATED, "kind": "guard_ok", "data": {"seconds": 8.3}},
                                                {"t": "2026-12-09T10:15:16.600-06:00", "kind": "hello", "data": {}}])
        at = self.line()["at"]
        self.assertNotIn("claim", at)
        self.assertEqual((at["guard"], at["hello"]), (10.2, 16.6))

    def test_broken_files_leave_a_line_with_what_is_known(self):
        folder = self.run_folder()
        for name in ("hello.json", "guard.json"):
            (folder / name).write_bytes(b'{"plugins": [')
        with open(folder / "events.jsonl", "ab") as f:
            f.write(b'\xff\xfe\x00[[[\n{"t": "soon", "kind": "boot.mark", "data": 7}\n{"t": true, "kind": 3}\nnull\n{"t": 1')
        self.put_lines(folder / "logs.jsonl", [{"t": None}, {"text": 5, "t": 13.1}, {"t": 13.6, "source": None}, []])
        line = self.line()
        self.assertEqual({k: line["at"][k] for k in ("process", "loaded", "ready")}, {"process": 1.9, "loaded": 38.1, "ready": 41.2})
        self.assertEqual((line["plugins"], line["gap"]["s"]), (None, 0.5))

    def test_a_run_whose_record_is_gone_still_leaves_a_line(self):
        folder = self.run_folder()
        for text in (b"", b"[]", b'{"created": 5, "pidCreated": "x", "profile": ["smoke"], "boot": 1}'):
            (folder / "run.json").write_bytes(text)
            self.ledger.unlink(missing_ok=True)
            line = self.line()
            self.assertEqual((line["run"], line["profile"], line["at"]), (RUN, None, {}), text)

    def test_a_run_with_no_files_at_all(self):
        (self.P.lab_root / "runs" / RUN).mkdir(parents=True)
        line = self.line()
        self.assertEqual((line["at"], line["gap"], line["cpu"]), ({}, None, None))

    def test_a_ledger_that_cant_be_written_raises_nothing(self):
        self.run_folder()
        with mock.patch.object(jsonio, "append_jsonl", side_effect=OSError("disk full")):
            self.assertIsNone(boots.record(self.P, RUN))

    def test_which_start_it_was(self):
        """Only launches that started the same way can be held against each other."""
        self.run_folder()
        self.assertEqual((self.line()["start"], self.line()["missing"]), (None, None), "a build that can't tell")
        folder = self.run_folder("20261209-101600-smoke", run={"boot": {"build": "1a2b3c4d", "start": {"without": ["splash"]}}})
        jsonio.write_atomic(folder / "hello.json", {"start": {"mode": "lab", "on": ["title"], "leftOut": ["splash"],
                                                              "missing": [{"name": "assets", "why": "no property X"}]}})
        line = self.line("20261209-101600-smoke")
        self.assertEqual((line["start"], line["missing"]), ({"without": ["splash"]}, ["assets"]))
        self.run_folder("20261209-101700-smoke", run={"boot": {"start": "game"}})
        self.assertEqual(self.line("20261209-101700-smoke")["start"], "game")

    def test_a_start_that_never_got_ready_is_measured_until_it_ended(self):
        now = datetime.now().astimezone()
        # One collected the next time the lab is used says nothing, nor does the end of a run that got ready.
        for minutes, ready, cpu in ((2, {}, 70), (90, {}, None), (3, {"ready": 41.2}, None)):
            run_id, sent = RUN + str(minutes), now - timedelta(minutes=minutes)
            self.run_folder(run_id, events=[mark("loaded", 38.1)] + [event("harness.ready", at) for at in ready.values()], run={
                "created": sent.isoformat(), "pidCreated": filetime(sent.timestamp() + 1.9),
                "boot": {"build": "1a2b3c4d", "pc": [100.0, 400.0]}})
            with mock.patch.object(boots.procs, "pc_times", lambda: (130.0, 500.0)):
                line = self.line(run_id)
            self.assertEqual((line["cpu"], line["at"]), (cpu, dict({"process": 1.9, "loaded": 38.1}, **ready)), minutes)

    def test_a_clock_that_was_set_back_gives_no_times(self):
        self.run_folder(run={"pidCreated": filetime(SENT - 20)})
        self.assertEqual(self.line()["at"], {})


class SaidTests(Case):
    """What rp launch says at the end."""

    def said(self, folder, now=41.4, pc=(250.0, 600.0)):
        clock = mock.Mock(**{"time.return_value": SENT + now, "monotonic.side_effect": iter(range(1000)).__next__})
        with mock.patch.object(boots.procs, "pc_times", lambda: pc):
            return boots.at_ready(self.P, folder, clock)

    def history(self, n=3, **changes):
        for i in range(n):
            at = dict(AT, **changes)
            jsonio.append_jsonl(self.ledger, {"run": "old-%d" % i, "profile": "smoke", "at": at, "gap": {"s": 0.4, "next": "x"}, "cpu": 30})

    PC = {"boot": {"build": "1a2b3c4d", "pc": [100.0, 400.0]}}          # 150 s idle of 200 since then: 25% busy

    def test_one_plain_line(self):
        self.history()
        self.assertEqual(self.said(self.run_folder(run=self.PC)),
                         ["ready in 41 s: 2 to the process, 14 to patch, 22 to load, 3 to the title"])

    def test_the_parts_add_up_to_the_whole(self):
        for shift in (0.0, 0.13, 0.31, 0.49, 0.55, 0.77, 0.9):
            at = {"process": 1.45 + shift, "hello": 16.4 + shift * 2, "loaded": 38.45 + shift * 3, "ready": 41.4 + shift * 4}
            text = boots.plain(at)
            numbers = [int(n) for n in re.findall(r"\d+", text)]
            self.assertEqual(numbers[0], sum(numbers[1:]), text)

    def test_a_game_without_the_marks_still_gets_its_line(self):
        self.assertEqual(self.said(self.run_folder(events=[event("harness.ready", 133.0)])),
                         ["ready in 133 s: 2 to the process, 14 to patch, 117 to the title"])

    def test_the_bridges_own_clock_when_the_ready_event_isnt_on_disk(self):
        self.assertEqual(self.said(self.run_folder(events=[]), now=42.0),
                         ["ready in 42 s: 2 to the process, 14 to patch, 26 to the title"])

    def test_a_stage_that_took_much_longer_than_usual(self):
        self.history(loaded=26.2, **{"late-steps": 26.7, "logbook": 26.8, "title-asked": 26.8, "title": 28.0, "assets": 28.7, "ready": 29.3})
        said = self.said(self.run_folder(run=self.PC))
        self.assertEqual(said[1:], ["slower than usual: 21.9 s to loading finished, where 10.0 s is the median of 3 launches"])

    def test_a_stage_within_the_usual_says_nothing(self):
        # 21.9 s against a median of 12.6: 1.5 times that and 3 s more is exactly 21.9.
        later = {k: AT[k] - 9.3 for k in ("loaded", "late-steps", "logbook", "title-asked", "title", "assets", "ready")}
        self.history(**later)
        self.assertEqual(len(self.said(self.run_folder(run=self.PC))), 1)

    def test_a_stage_that_counts_from_another_one_isnt_called_slower(self):
        """Without the loaded mark the last steps count from hello, so all of the loading is in their number."""
        self.history(n=4)
        events = [e for e in EVENTS if e["data"].get("name") != "loaded"]
        self.assertEqual(self.said(self.run_folder(events=events, run=self.PC)),
                         ["ready in 41 s: 2 to the process, 14 to patch, 25 to the title"])

    def test_two_launches_on_file_are_no_usual(self):
        self.history(n=2, loaded=17.0)
        self.assertEqual(len(self.said(self.run_folder(run=self.PC))), 1)

    def test_another_profiles_launches_say_nothing_about_this_one(self):
        self.history(loaded=17.0)
        rows = [dict(r, profile="wildborn") for r in self.lines()]
        self.put_lines(self.ledger, rows)
        self.assertEqual(len(self.said(self.run_folder(run=self.PC))), 1)

    def test_another_starts_launches_say_nothing_about_this_one(self):
        self.history(loaded=17.0)
        rows = [dict(r, start="game") for r in self.lines()]
        self.put_lines(self.ledger, rows)
        self.assertEqual(len(self.said(self.run_folder(run=self.PC))), 1)

    def test_a_start_that_wasnt_the_usual_one_says_so(self):
        folder = self.run_folder(run=self.PC)
        jsonio.write_atomic(folder / "hello.json", {"start": {"mode": "lab", "on": [], "leftOut": ["splash", "assets"], "missing": []}})
        self.assertEqual(self.said(folder)[1:], ["The lab's start without splash, assets"])

    def test_a_long_silence_before_armed_names_the_next_line(self):
        logs = [log(12.0, "RunPilot: hooking"), log(15.1, "layer lobby ok", source="RunPilot"), log(16.2, "RunPilot: armed; x")]
        said = self.said(self.run_folder(logs=logs, run=self.PC))
        self.assertEqual(said[1:], ["the log stood still for 3.1 s before RunPilot was armed; the line after it: RunPilot: layer lobby ok"])

    def test_three_seconds_of_silence_say_nothing(self):
        logs = [log(12.0, "RunPilot: hooking"), log(15.0, "layer lobby ok"), log(13.0, "another thread's, a little late"),
                log(16.2, "RunPilot: armed; x")]
        self.assertEqual(len(self.said(self.run_folder(logs=logs, run=self.PC))), 1)

    def test_a_launch_waits_for_no_redaction_it_has_no_use_for(self):
        """What to redact is in a megabyte of the game's text. Only a silence that gets said needs it."""
        with mock.patch.object(boots.redact.Context, "load") as load:
            self.assertEqual(len(self.said(self.run_folder(run=self.PC))), 1)
        load.assert_not_called()

    def test_a_busy_pc(self):
        folder = self.run_folder(run=self.PC)
        self.assertEqual(self.said(folder, pc=(128.0, 600.0))[1:],
                         ["the PC was busy: 86% of its processor time was in use while the game started"])
        self.assertEqual(self.said(folder, pc=(130.0, 600.0))[1:], [])
        self.assertEqual(self.line()["cpu"], 85, "collect runs later, and keeps what launch measured")

    def test_nothing_here_can_fail_a_launch(self):
        folder = self.run_folder()
        with mock.patch.object(boots, "_line", side_effect=RuntimeError("a bug")):
            self.assertEqual(self.said(folder), [])
        self.assertEqual(self.said(self.P.lab_root / "runs" / "gone"), [])


class LaunchTests(HostTestCase):
    """The two calls in the launcher, on the fake host."""

    def setUp(self):
        super().setUp()
        readings = iter((1000.0 * i, 4000.0 * i) for i in range(1, 100))          # a quarter idle, whatever this PC does
        patch = mock.patch.object(boots.procs, "pc_times", lambda: next(readings), create=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_launch_says_it_and_collect_files_it(self):
        marker = self.P.lab_root / "profiles" / "smoke" / "runpilot.profile.json"
        jsonio.write_atomic(marker, dict(jsonio.read(marker) or {}, runpilot={"dll": "abcdef01" + "0" * 56}))
        handle = self.launch()
        self.assertRegex(handle.boot[0], r"^ready in \d+ s: ")
        boot = jsonio.read(handle.run_dir / "run.json")["boot"]
        self.assertEqual((boot["build"], len(boot["pc"])), ("abcdef01", 2))
        self.assertFalse((self.P.lab_root / "boots.jsonl").exists())
        self.launcher.stop(self.P, handle)
        [line] = [json.loads(x) for x in (self.P.lab_root / "boots.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((line["run"], line["profile"], line["cpu"]), (handle.run_id, "smoke", 75))
        self.assertRegex(line["build"], r"(^|\+)abcdef01$")

    def filed(self):
        return [json.loads(x) for x in (self.P.lab_root / "boots.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_the_lab_is_free_before_the_line_is_made(self):
        """stop returns at stop.json, and a set starts its next game at once. It mustn't find the lab still locked."""
        handle, locked, line = self.launch(), [], boots._line
        with mock.patch.object(boots, "_line", lambda *a: locked.append(lab.lock_info(self.P)) or line(*a)):
            self.launcher.stop(self.P, handle)
        self.assertEqual(locked, [None])
        self.assertEqual([r["run"] for r in self.filed()], [handle.run_id])

    def test_a_start_that_failed_is_on_file_at_once(self):
        """Its lab stays locked until Steam has settled, minutes later, when the processor load would say nothing."""
        self.script.hello_at = None
        with self.assertRaises(launcher.LaunchError):
            self.launch()
        self.assertTrue(lab.lock_info(self.P)["alive"])
        [line] = self.filed()
        self.assertEqual((line["cpu"], "ready" in line["at"]), (75, False))

    def test_a_broken_stopwatch_changes_nothing(self):
        with contextlib.ExitStack() as stack:
            for name in ("_line", "_rows", "_build"):
                stack.enter_context(mock.patch.object(boots, name, side_effect=RuntimeError("a bug")))
            handle = self.launch()
            stop = self.launcher.stop(self.P, handle)
        self.assertEqual((handle.boot, stop["exit"]), ([], {"reason": "quit-requested", "code": 0}))
        self.assertEqual((stop["diff"]["changed"], stop["diff"]["added"], stop["diff"]["removed"]), ([], [], []))

    def test_rp_launch_ends_with_the_line(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, world_env(self.root)):
            self.assertEqual(cli.main(["launch", "smoke", "--reason", "test"], out=out), 0)
        self.assertRegex(out.getvalue().splitlines()[-1], r"^\d{1,2}:\d\d:\d\d [AP]M ready in \d+ s: ")


class TableTests(Case):
    def boots(self, *argv):
        out = io.StringIO()
        with mock.patch.dict(os.environ, fixtures.world_env(self.root)):
            code = cli.main(["boots"] + list(argv), out=out)
        return code, out.getvalue()

    def add(self, run_id, profile="smoke", cpu=30, gap=0.4, start=None, missing=None, **changes):
        at = {k: v for k, v in dict(AT, **changes).items() if v is not None}
        jsonio.append_jsonl(self.ledger, {"run": run_id, "profile": profile, "created": CREATED, "build": "0.2.0+1a2b3c4d",
                                          "plugins": 3, "start": start, "missing": missing, "at": at,
                                          "gap": {"s": gap, "next": "x"}, "cpu": cpu})

    def row(self, text, name):
        [line] = [x for x in text.splitlines() if x.startswith(name + " ")]
        return line[len(name):].split()

    def test_the_last_launch_the_median_and_how_many(self):
        self.add("a", hello=14.2, cpu=20)
        self.add("b", hello=15.2, cpu=40, gap=0.9)
        self.add("c", **dict(RUN_MARKS))
        code, text = self.boots()
        self.assertEqual(code, 0)
        self.assertIn("smoke: the last of 3 launches was run c", text)
        self.assertEqual(self.row(text, "hello"), ["6.4", "5.4", "3"])
        self.assertEqual(self.row(text, "loading finished"), ["21.9", "22.9", "3"])
        self.assertEqual(self.row(text, "in all"), ["41.2", "41.2", "3"])
        self.assertEqual(self.row(text, "the lobby"), ["3.4", "3.4", "1"])
        self.assertEqual(self.row(text, "PC busy, %"), ["30", "30", "3"])
        self.assertEqual(self.row(text, "longest silence in the log before armed"), ["0.4", "0.4", "3"])

    def test_last_n_and_profile(self):
        for i in range(4):
            self.add("a%d" % i, loaded=20.0 + i, **{"late-steps": 38.6})
        self.add("w", profile="wildborn", loaded=30.0)
        _, text = self.boots()
        self.assertIn("wildborn: the last of 1 launch was run w", text, "the newest launch's profile")
        code, text = self.boots("--profile", "smoke", "--last", "2")
        self.assertIn("smoke: the last of 2 launches was run a3", text)
        self.assertEqual(self.row(text, "loading finished"), ["6.8", "6.3", "2"])

    def test_one_table_is_one_way_to_start(self):
        """This is how a shortcut is timed: some launches with it, some without, and a table of each."""
        self.add("a", hello=14.2)
        self.add("b", hello=15.2, start={"without": ["splash"]})
        self.add("c", hello=16.2, start="game", missing=["assets"])
        self.add("d", hello=13.2, start={"without": ["splash"]})
        _, text = self.boots()
        self.assertIn("smoke, without splash: the last of 2 launches was run d", text, "the newest launch's start")
        self.assertEqual(self.row(text, "hello"), ["3.4", "4.4", "2"])
        self.assertIn("other starts on file: the usual one (1), the game's own start (1)", text)
        _, text = self.boots("--start", "lab")
        self.assertIn("smoke: the last of 1 launch was run a", text)
        _, text = self.boots("--start", "game")
        self.assertIn("smoke, the game's own start: the last of 1 launch was run c", text)
        self.assertIn("missing in this game build: assets", text)
        _, text = self.boots("--without", "splash")
        self.assertIn("was run d", text)
        code, text = self.boots("--without", "assets")
        self.assertEqual(code, 1)
        self.assertIn("no launch without assets is on file", text)

    def test_a_stage_nobody_timed_is_a_dash_and_the_next_says_since_when(self):
        self.add("a")
        self.add("old", loaded=None, **{"late-steps": None, "logbook": None, "title-asked": None, "title": None, "assets": None})
        _, text = self.boots()
        self.assertEqual(self.row(text, "loading finished"), ["-", "21.9", "1"])
        self.assertEqual(self.row(text, "ready, since hello"), ["25.0", "25.0", "1"], "not mixed with ready's own 0.6 s")
        self.assertEqual(self.row(text, "in all"), ["41.2", "41.2", "2"])

    def test_stages_in_another_order_take_no_time_twice(self):
        self.add("a", **{"logbook": 38.3, "late-steps": 38.6})
        _, text = self.boots()
        self.assertEqual(self.row(text, "the logbook"), ["0.0", "0.0", "1"])
        self.assertEqual(self.row(text, "the title asked for"), ["0.1", "0.1", "1"])

    def test_a_launch_filed_twice_counts_once(self):
        self.add("a", hello=14.2)
        self.add("b")
        self.add("b")
        self.assertEqual(self.row(self.boots()[1], "hello"), ["6.4", "5.4", "2"])

    def test_nothing_on_file(self):
        self.assertEqual(self.boots()[0], 1)
        self.add("a")
        code, text = self.boots("--profile", "typo")
        self.assertEqual(code, 1)
        self.assertIn("no launch of profile typo is on file", text)

    def test_a_broken_ledger_line_is_passed_over(self):
        self.add("a")
        with open(self.ledger, "ab") as f:
            f.write(b'{"run": "b", "profile": "smoke", "at": {"hello": "soon"}, "gap": 3, "cpu": "x"}\nnot json\n{"profile": "smoke"}\n')
        code, text = self.boots("--profile", "smoke")
        self.assertEqual(code, 0)
        self.assertEqual(self.row(text, "hello"), ["-", "6.4", "1"])
        self.add("c", start=5, missing=5)
        code, text = self.boots()
        self.assertEqual(code, 0)
        self.assertIn("smoke, an unknown start: the last of 1 launch was run c", text)
        self.add("d")
        self.assertIn("other starts on file: an unknown start (1)", self.boots()[1])

    def test_baseline_ready_and_of_run(self):
        self.assertEqual(boots.baseline_ready(self.P), (None, 0))
        self.add("s1", ready=30.0)
        self.add("s2", ready=40.0)
        self.add("s3", ready=50.0)
        self.add("s4", ready=90.0, start="game")      # different start mode is ignored
        self.add("s5", ready=None)                    # launch without ready is ignored
        self.assertEqual(boots.baseline_ready(self.P, "smoke"), (40.0, 3))
        self.assertEqual(boots.baseline_ready(self.P, "smoke", exclude="s3"), (35.0, 2))
        self.assertEqual(boots.of_run(self.P, "s2")["at"]["ready"], 40.0)
        self.assertIsNone(boots.of_run(self.P, "missing-run"))


class ChoiceTests(unittest.TestCase):
    """start: which of the lab's shortcuts a game goes without."""

    def test_a_choice_has_one_form(self):
        """Two runs that ask for the same start in other words share a game and are timed together."""
        self.assertIsNone(boots.choice(None))
        self.assertIsNone(boots.choice({"without": []}))
        self.assertEqual(boots.choice("game"), "game")
        self.assertEqual(boots.choice({"without": ["assets", "splash", "assets"]}), {"without": ["splash", "assets"]})

    def test_anything_else_is_refused_with_the_names_there_are(self):
        for bad in ("fast", 5, True, [], ["splash"], {}, {"with": ["splash"]}, {"without": "splash"}, {"without": [5]},
                    {"without": ["splash", "nitro"]}, {"without": ["splash"], "more": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as cm:
                boots.choice(bad)
            self.assertIn("late-steps", str(cm.exception))
            self.assertIn("nitro" if "nitro" in str(bad) else "start is", str(cm.exception))

    def test_what_hello_says_in_a_few_words(self):
        block = lambda **kw: {"start": dict({"mode": "lab", "on": [], "leftOut": [], "missing": []}, **kw)}
        gone = [{"name": "assets", "why": "no property X"}]
        for hello, said in ((None, None), ({}, None), ({"start": 5}, None), (block(), None),
                            (block(mode="game", leftOut=["splash"]), "The game's own start, with none of RunPilot's shortcuts"),
                            (block(leftOut=["splash", "intro"]), "The lab's start without splash, intro"),
                            (block(missing=gone), "The lab's start, where this game build has no place for assets (no property X)"),
                            (block(leftOut=["splash"], missing=gone),
                             "The lab's start without splash, where this game build has no place for assets (no property X)")):
            with self.subTest(hello=hello):
                self.assertEqual(boots.start_note(hello), said)

    def test_whether_the_game_did_as_it_was_asked(self):
        hello = {"start": {"mode": "lab", "on": [], "leftOut": ["title", "intro", "splash"], "missing": []}}
        self.assertTrue(boots.taken({"without": ["title"]}, hello), "what a shortcut needs goes along with it")
        self.assertFalse(boots.taken({"without": ["title", "assets"]}, hello))
        self.assertFalse(boots.taken("game", hello))
        self.assertTrue(boots.taken("game", {"start": {"mode": "game"}}))
        for old in ({}, {"start": None}):
            self.assertTrue(boots.taken(None, old), "the usual start is all a build from before the choice has")
            self.assertFalse(boots.taken("game", old))
            self.assertFalse(boots.taken({"without": ["splash"]}, old))


def plugin_code(name):
    """A source file of the plugin without its comments."""
    return re.sub(r"//[^\n]*", "", (REPO / "plugin" / "RunPilot" / name).read_text(encoding="utf-8"))


class NamesTests(unittest.TestCase):
    def test_the_shortcuts_are_the_plugins_own(self):
        text = (REPO / "plugin" / "RunPilot.Core" / "StartParts.cs").read_text(encoding="utf-8")
        consts = dict(re.findall(r'(\w+) = "([a-z-]+)"', text))
        [names] = re.findall(r"string\[\] Names = \{([^}]+)\}", text)
        self.assertEqual(tuple(consts[n.strip()] for n in names.split(",")), boots.SHORTCUTS)
        self.assertLessEqual({"survivors", "loads", "scans"}, set(boots.SHORTCUTS))
        applied = re.findall(r"\bPart\(StartParts\.(\w+),", plugin_code("Boot/Shortcuts.cs"))
        self.assertEqual(tuple(consts[n] for n in applied), boots.SHORTCUTS, "each is applied, and after what it needs")

    def test_the_protocol_explains_every_shortcut(self):
        text = (REPO / "docs" / "PROTOCOL.md").read_text(encoding="utf-8")
        listed = text.split("The shortcuts, by name:")[1].split("\n\n")[0]
        self.assertEqual(tuple(re.findall(r"^- `([a-z-]+)`:", listed, re.M)), boots.SHORTCUTS)

    def test_the_plugin_tells_every_stage_this_side_knows(self):
        text = (REPO / "plugin" / "RunPilot.Core" / "BootMoments.cs").read_text(encoding="utf-8")
        names = dict(re.findall(r'(\w+) = "([a-z-]+)"', text))
        self.assertEqual(set(names.values()), {name for name, _ in START_MARKS + RUN_MARKS})
        code = "".join(plugin_code(path) for path in (REPO / "plugin" / "RunPilot").rglob("*.cs"))
        told = re.findall(r"\b(?:moments\.Once|BootMarks\.Now)\(BootMoments\.(\w+)", code)
        self.assertEqual(sorted(names[n] for n in told), sorted(boots.MARKS), "each is told, and in one place")
        self.assertEqual(code.count("BootMarks.Frame();"), 1, "the pump asks for the start's own every frame")

    def test_the_last_start_up_steps_are_told_only_when_every_one_ran(self):
        """The game goes on when one of them throws, without the ones after it."""
        [shown] = re.findall(r"lateSteps = \(\) => Shortcuts\.(\w+)", plugin_code("Boot/BootMarks.cs"))
        code = plugin_code("Boot/Shortcuts.cs")
        [flag] = re.findall(r"bool %s \{ get \{ return (\w+); \} \}" % shown, code)
        self.assertRegex(code, r"while \(steps\.MoveNext\(\)\) [^;]+;\s+%s = true;" % flag)
        self.assertEqual(code.count(flag + " = true"), 1, "nor where a step that threw gets to as well")

    def test_the_assets_are_told_only_when_they_are_in(self):
        """The title waits 2 s for them at most and goes on; the mark may not."""
        [shown] = re.findall(r"\bassets = \(\) => Shortcuts\.(\w+)", plugin_code("Boot/BootMarks.cs"))
        [rule] = re.findall(r"bool %s \{ get \{ return ([^;]+); \} \}" % shown, plugin_code("Boot/Shortcuts.cs"))
        self.assertIn("title.AssetsLoaded", rule)
        self.assertNotIn("title.AssetsIn", rule)

    def test_a_splash_left_to_its_own_clock_does_not_load_the_title(self):
        """RunPilot loads the title; a splash that does it too loads it twice."""
        code = plugin_code("Boot/Shortcuts.cs")
        self.assertRegex(code, r"if \(parts\.Has\(StartParts\.Title\) && !parts\.Has\(StartParts\.Splash\)\)\s+"
                               r"Quietly\(\(\) => harmony\.Patch\(Bind\.Method\(PluginRows\.SplashFinish\), "
                               r"prefix: First\(nameof\(SplashLeaves\)\)\)\);")
        [intro] = re.findall(r"Part\(StartParts\.Intro, \(\) =>\s+\{(.+?)\}\);", code, re.S)
        self.assertRegex(intro, r"(?s)PluginRows\.SplashStart.*PluginRows\.SplashFinish.*harmony\.Patch",
                         "a splash that can't be held leaves the intro alone too")

    def test_the_player_is_told_only_when_ready(self):
        """run.start waits 20 s for a player that can act, and answers without one too."""
        self.assertRegex(plugin_code("Cmd/RunStart.cs"),
                         r'if \(manifest\["ready"\] == JsonBool\.True\) BootMarks\.Now\(BootMoments\.Player\);')


if __name__ == "__main__":
    unittest.main()
