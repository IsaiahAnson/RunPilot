"""The rp command line (plan Task 15): doctor, call's argument sources, and rp.py from any folder."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

from runpilot import baseline, cli, client, config, jsonio, launcher, profiles, ready
from tests import fake_game, fixtures, test_redact, test_scenario
from tests.fake_game import GameError
from tests.fake_host import HostTestCase, world_env

REPO = Path(__file__).resolve().parents[2]
ANY_TEXT = "\u52a0\u8f7d caf\u00e9 \U0001f600 \x81"         # a pipe's code page here has the second word only


def pipe():
    """What Python gives a command on a Western PC whose output goes into another program or a file."""
    return io.TextIOWrapper(io.BytesIO(), encoding="cp1252")


def piped(stream):
    return stream.buffer.getvalue().decode("cp1252").splitlines()


class DoctorTests(HostTestCase):
    def setUp(self):
        self.verify_profile = profiles.verify     # HostTestCase normally stubs out verification.
        super().setUp()

    def test_doctor_names_a_patch_added_after_a_mirror_was_built(self):
        src = fixtures.make_fake_default(self.P)
        build = fixtures.make_build_dir(self.root)
        profiles.create(self.P, "copy", "mirror", "Default", [], build_dir=build)
        patch = "BepInEx/plugins/Manual-Patch/Patch.dll"
        fixtures.put(src / patch, b"MZ patch")
        with mock.patch.object(profiles, "verify", lambda p, n: self.verify_profile(p, n, build_dir=build)):
            code, lines = self.run_cli("doctor", "copy")
        self.assertEqual(code, 1)
        self.assertTrue(any(line.endswith("source profile changed: %s (added)" % patch) for line in lines), lines)

    def run_cli(self, *argv, stdin=None):
        out = io.StringIO()
        with mock.patch.dict(os.environ, world_env(self.root)), mock.patch.object(cli, "hopoo_views", lambda paths: None):
            code = cli.main(list(argv), out=out, stdin=stdin)
        return code, out.getvalue().splitlines()

    def test_doctor_prints_ready(self):
        code, lines = self.run_cli("doctor", "smoke")
        self.assertEqual(code, 0)
        self.assertTrue(lines[-1].endswith("ready to launch"), lines)
        self.assertRegex(lines[-1], r"^\d{1,2}:\d{2}:\d{2} [AP]M ")

    def test_doctor_lists_problems(self):
        self.fake.steam = False
        code, lines = self.run_cli("doctor", "smoke")
        self.assertEqual(code, 1)
        self.assertTrue(any(line.endswith("Steam isn't running") for line in lines), lines)
        self.assertNotIn("ready to launch", lines[-1])

    def test_doctor_exits_3_when_a_held_run_is_in_the_way(self):
        """No repair helps then: Mentalize has to decide (#247)."""
        held = self.new_run()
        jsonio.write_atomic(held / "held.json", {"leaseId": "l1", "owner": "rp", "steamChanged": ["x"], "since": "t"})
        code, lines = self.run_cli("doctor", "smoke")
        self.assertEqual(code, 3)
        self.assertTrue(any(line.endswith(launcher.held_text(held.name)) for line in lines), lines)

    def test_doctor_warns_about_stale_registry_shadow(self):
        out = io.StringIO()
        views = {"inside": {"a": 1}, "outside": {"a": 2}}
        with mock.patch.dict(os.environ, world_env(self.root)), mock.patch.object(cli, "hopoo_views", lambda paths: views):
            cli.main(["doctor", "smoke"], out=out)
        self.assertIn("stale copy", out.getvalue())

    def test_hopoo_views_paths_pass_regwatch(self):          # review #15: regwatch's own argument check
        import regwatch
        checked = []

        def run(argv, **kw):
            regwatch._parse(argv[4:])
            checked.append("inside")
            jsonio.write_atomic(Path(argv[-1]), {"values": {"a": 1}})
            return subprocess.CompletedProcess(argv, 0)

        def outside(paths, run_dir, args, result, key):
            regwatch._parse(args)
            checked.append("outside")
            return {"values": {"a": 1}}

        with mock.patch.object(subprocess, "run", run), mock.patch.object(baseline, "_regwatch", outside):
            views = cli.hopoo_views(self.P)
        self.assertEqual(checked, ["inside", "outside"])
        self.assertEqual(views, {"inside": {"a": 1}, "outside": {"a": 1}})
        self.assertEqual([p.name for p in (self.P.lab_root / "tmp").iterdir()], [], "the doctor's folder is removed")


class CallTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        test = self

        class Client:
            def call(self, command, args=None, **kw):
                test.calls.append((command, args, kw.get("lease_id")))
                return {"ok": command}

        self.handle = mock.Mock(run_id="20261209-101500-smoke", client=Client())
        tmp = tempfile.mkdtemp(prefix="rp-cli-")
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        self.tmp = Path(tmp)
        patcher = mock.patch.object(launcher, "attach", lambda paths, run_id=None, lease=True: self.handle)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(config, "load", lambda env=None: None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_call_reads_json_file_and_stdin(self):
        args_file = self.tmp / "args.json"
        args_file.write_text('{"value": 0, "name": "caf\\u00e9"}', encoding="utf-8")
        out = io.StringIO()
        self.assertEqual(cli.main(["call", "time.scale", "--json-file", str(args_file)], out=out), 0)
        self.assertEqual(cli.main(["call", "time.scale", "--json-file", "-"], out=out,
                                  stdin=io.StringIO('{"value": 0, "name": "caf\\u00e9"}')), 0)
        self.assertEqual(cli.main(["call", "time.scale", '{"value": 0, "name": "caf\\u00e9"}'], out=out), 0)
        expected = ("time.scale", {"value": 0, "name": "café"}, None)
        self.assertEqual(self.calls, [expected] * 3)
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1]), {"ok": "time.scale"})

    def test_an_answer_stays_json_in_a_pipe_that_lacks_its_characters(self):
        self.handle.client.call = lambda *args, **kw: {"text": ANY_TEXT}
        out = pipe()
        self.assertEqual(cli.main(["call", "game.status"], out=out), 0)
        self.assertEqual(json.loads(piped(out)[-1]), {"text": ANY_TEXT})

    def test_call_refuses_bad_json(self):
        out = io.StringIO()
        self.assertEqual(cli.main(["call", "time.scale", "{value: 0}"], out=out), 2)
        self.assertEqual(self.calls, [])


class LiveCallTests(HostTestCase):
    """rp call and rp job against a live game. The launch's handle holds the lease, as a scenario that plays does."""

    def setUp(self):
        super().setUp()
        self._patch(launcher, "LEASE_WAIT_S", 0)
        self.handle = self.launch()
        self.ran = []
        for name in ("state.get", "state.sample", "game.status", "capture.save", "money.set"):
            self.api.on_call[name] = lambda args, name=name: self.ran.append(name) or {"did": name}

    def rp(self, *argv):
        out = io.StringIO()
        with mock.patch.dict(os.environ, world_env(self.root)):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue().splitlines()

    def sent(self):
        return [(c["body"]["command"], c["body"].get("leaseId"), c["body"]["requestId"], c["status"])
                for c in self.api.calls if c["path"] == "/v1/call"]

    def job(self, *states, result=None):
        self.api.on_call["run.start"] = lambda args: ("job", list(states), result)

    def test_a_reader_looks_into_a_game_somebody_else_drives(self):
        for name in ("state.get", "state.sample", "game.status", "capture.save"):
            code, lines = self.rp("call", name)
            self.assertEqual((code, json.loads(lines[-1])), (0, {"did": name}), lines)
        self.assertEqual([lease for _, lease, _, _ in self.sent()], [None] * 4)
        self.assertEqual(self.api._live_lease()["id"], self.handle.keeper.lease_id, "the driver still has its lease")

    def test_a_changing_call_takes_the_lease_and_is_sent_again(self):
        self.handle.close()
        code, lines = self.rp("call", "money.set", '{"amount": 5}')
        self.assertEqual((code, json.loads(lines[-1])), (0, {"did": "money.set"}), lines)
        (_, no_lease, first, refused), (_, lease, second, ok) = self.sent()
        self.assertEqual((no_lease, refused, ok, first), (None, 409, 200, second))
        self.assertIsNotNone(lease)
        self.assertEqual(self.ran, ["money.set"])
        self.assertIsNone(self.api._live_lease(), "and gives it back")

    def test_a_changing_call_is_refused_while_somebody_else_drives(self):
        code, lines = self.rp("call", "money.set", '{"amount": 5}')
        self.assertEqual(code, 1)
        self.assertRegex(lines[-1], r"failed: couldn't take run %s's lease" % self.handle.run_id)
        self.assertEqual(self.ran, [])
        self.assertEqual(self.api._live_lease()["id"], self.handle.keeper.lease_id)

    def test_another_conflict_is_the_answer(self):
        def busy(args):
            raise GameError("conflict", 409, "this call needs the session lease, it says")
        self.api.on_call["state.get"] = busy
        self.handle.close()
        code, lines = self.rp("call", "state.get")
        self.assertEqual((code, len(self.sent())), (1, 1), lines)
        self.assertIn("failed: conflict (409)", lines[-1])

    def test_a_held_run_can_be_read_and_not_changed(self):
        self.handle.close()
        jsonio.write_atomic(self.handle.run_dir / "held.json", {"runId": self.handle.run_id})
        self.assertEqual(self.rp("call", "state.get")[0], 0)
        code, lines = self.rp("call", "money.set", '{"amount": 5}')
        self.assertEqual(code, 3)
        self.assertIn("held for your decision", lines[-1])
        self.assertEqual(self.ran, ["state.get"])

    def test_no_wait_prints_the_jobs_id_and_rp_job_follows_it(self):
        self.handle.close()
        self.job("running", "running", "done", result={"ready": True})
        self.assertEqual(self.rp("call", "run.start", "--no-wait"), (0, ["j1"]))
        self.assertEqual([c["body"]["waitMs"] for c in self.api.calls if c["path"] == "/v1/call"], [0, 0])
        code, lines = self.rp("job", "j1")
        self.assertEqual((code, len(lines), json.loads(lines[0])["state"]), (0, 1, "running"))
        code, lines = self.rp("job", "j1", "--wait", "5")
        self.assertEqual((code, json.loads(lines[-1])), (0, {"id": "j1", "state": "done", "result": {"ready": True}}))

    def test_a_job_that_goes_on_after_the_wait_is_exit_code_1(self):
        self.handle.close()
        self.job("running")
        self.rp("call", "run.start", "--no-wait")
        code, lines = self.rp("job", "j1", "--wait", "0.1")
        self.assertEqual((code, json.loads(lines[-1])["state"]), (1, "running"))

    def test_a_failed_job_says_why(self):
        self.handle.close()
        self.job("failed")
        self.rp("call", "run.start", "--no-wait")
        code, lines = self.rp("job", "j1")
        self.assertEqual(code, 1)
        self.assertIn("failed: internal (500): the command threw", lines[-1])
        code, lines = self.rp("job", "j7")
        self.assertEqual(code, 1)
        self.assertIn("failed: not_found (404): no such job: j7", lines[-1])

    def test_a_job_is_cancelled_under_the_lease(self):
        self.job("running")
        lease = self.handle.keeper.lease_id
        self.handle.client.start("run.start", {}, lease_id=lease)
        code, lines = self.rp("job", "j1", "--cancel")
        self.assertEqual(code, 1, "somebody else drives the game")
        self.assertIn("lease", lines[-1])
        self.handle.close()
        code, lines = self.rp("job", "j1", "--cancel")
        self.assertEqual((code, json.loads(lines[-1])), (0, {"id": "j1", "state": "cancelled"}))
        self.assertIsNone(self.api._live_lease())

    def test_a_job_that_ends_with_the_lease_is_not_left_alone(self):
        self.handle.close()
        self.api.on_call["act"] = lambda args: self.ran.append("act") or ("job", ["running"], None)
        code, lines = self.rp("call", "act", '{"steps": []}', "--no-wait")
        self.assertEqual(code, 2)
        self.assertIn("failed: act goes on only while rp holds the lease", lines[-1])
        self.assertEqual(self.ran, [])


class OutputTests(unittest.TestCase):
    """What rp prints: no personal values, only the part that was asked for, and the exit codes as they were."""

    def setUp(self):
        _, self.home, self.env, self.P = test_redact.make(self)
        self.api = fake_game.FakeGame(test_redact.TOKEN)
        self.addCleanup(self.api.stop)
        handle = mock.Mock(run_id="20261209-101500-demo", client=client.Client(self.api.port, test_redact.TOKEN))
        for target, name, value in ((os, "environ", self.env),
                                    (launcher, "attach", lambda paths, run_id=None, lease=True: handle)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.api.on_call["state.get"] = lambda args: {
            "player": {"hp": 110, "name": "Night Owl", "items": [{"item": "Hoof", "count": 2}, {"item": "Syringe", "count": 1}],
                       "pos": [1.5, 2, 3]},
            "note": "line one\nFake Player said\nsomeone@example.com hi", "dir": str(self.home) + "\\x",
            "id": int(test_redact.ID64), "enemies": {"count": 0, "nearest": []}}

    def rp(self, *argv):
        out, messages = io.StringIO(), io.StringIO()
        code = cli.main(list(argv), out=out, stdin=io.StringIO(), messages=messages)
        self.messages = messages.getvalue()
        return code, out.getvalue()

    def assert_clean(self, text):
        for gone in (str(self.home), test_redact.USER, test_redact.ID3, test_redact.TOKEN, "Night Owl", "Fake Player",
                     "example.com"):
            self.assertNotIn(gone.casefold(), text.casefold())

    def test_a_name_in_an_error_is_masked(self):
        path = self.home / "broken.yaml"
        path.write_text("Night Owl: 1\n'%s': 2\n" % self.home, encoding="utf-8")
        code, text = self.rp("scenario", "check", str(path))
        self.assertEqual(code, 1)
        self.assertIn("failed: ", text)
        self.assertIn("<steam name>", text)
        self.assert_clean(text)
        code, text = self.rp("scenario", "check", str(path), "--raw")
        self.assertEqual(code, 1)
        self.assertIn("Night Owl", text)

    def test_a_refused_argument_is_masked(self):
        code, text = self.rp("status", "--%s" % self.home)
        self.assertEqual((code, text), (2, ""))
        self.assertIn("unrecognized arguments: --%USERPROFILE%", self.messages)
        self.assert_clean(self.messages)
        self.rp("--raw", "status", "--%s" % self.home)
        self.assertIn(str(self.home), self.messages)

    def test_a_refused_argument_is_masked_on_stderr(self):
        with mock.patch.object(sys, "stderr", io.StringIO()) as err:
            self.assertEqual(cli.main(["status", "--%s" % self.home], out=io.StringIO()), 2)
        self.assertIn("%USERPROFILE%", err.getvalue())
        self.assert_clean(err.getvalue())

    def test_a_command_that_prints_nothing_reads_nothing_for_it(self):     # the watcher, which nothing may hold up
        with mock.patch.object(config, "load", side_effect=AssertionError("read")), \
                mock.patch("runpilot.watch.run", return_value=0) as run:
            self.assertEqual(self.rp("watch", "--run-dir", "C:/x"), (0, ""))
        run.assert_called_once_with("C:/x")

    def test_the_watcher_needs_no_streams(self):
        """It is started through WMI, and nobody reads what it says."""
        with mock.patch("runpilot.watch.run", return_value=0), mock.patch.object(sys, "excepthook"), \
                mock.patch("threading.excepthook"), mock.patch("warnings.showwarning"), \
                mock.patch.multiple(sys, argv=["rp", "watch", "--run-dir", "C:/x"], stdin=None, stdout=None, stderr=None):
            self.assertEqual(cli.entry(), 0)
            sys.excepthook(RuntimeError, RuntimeError("nobody reads this"), None)        # and it doesn't crash itself
            warnings.showwarning(UserWarning("nor this"), UserWarning, "x.py", 1)

    def test_a_call_prints_clean_json(self):
        code, text = self.rp("call", "state.get")
        self.assertEqual(code, 0)
        self.assert_clean(text)
        got = json.loads(text.splitlines()[-1])
        self.assertEqual((got["note"], got["dir"], got["id"]), ("line one\n<profile name> said\n hi", "%USERPROFILE%\\x", None))
        raw = json.loads(self.rp("call", "state.get", "--raw")[1])
        self.assertEqual(raw["player"]["name"], "Night Owl")
        self.assertEqual(json.loads(self.rp("--raw", "call", "state.get")[1]), raw, "before the command too")

    def test_events_and_logs_are_masked(self):
        self.api.push_event("chat", {"text": "Night Owl: %s" % test_redact.TOKEN})
        self.api.push_log({"text": "at %s\nFake Player" % self.home})
        for name in ("events", "logs"):
            code, text = self.rp(name)
            self.assertEqual(code, 0)
            self.assertEqual(len(text.splitlines()), 2, text)
            self.assertIn("<", text)
            self.assert_clean(text)
        raw = self.rp("events", "--raw")[1]
        self.assertIn("Night Owl: <token>", raw, "a run token isn't shown to anybody")
        self.assertEqual(json.loads(raw.splitlines()[0])["data"], {"text": "Night Owl: <token>"})

    def test_fields_keep_the_shape(self):
        code, text = self.rp("call", "state.get", "--fields", "player.hp,player.items.item")
        self.assertEqual((code, json.loads(text)), (0, {"player": {"hp": 110, "items": [{"item": "Hoof"}, {"item": "Syringe"}]}}))
        self.assertEqual(json.loads(self.rp("call", "state.get", "--fields", "enemies.nearest.body")[1]),
                         {"enemies": {"nearest": []}})

    def test_a_list_keeps_the_entries_that_lack_the_field(self):
        self.api.on_call["state.get"] = lambda args: {"enemies": {"count": 2, "nearest": [{"body": "LemurianBody", "hp": 80}, {"hp": 35}]}}
        self.assertEqual(json.loads(self.rp("call", "state.get", "--fields", "enemies.nearest.body")[1]),
                         {"enemies": {"nearest": [{"body": "LemurianBody"}, {}]}}, "two enemies are still two")

    def test_a_field_that_is_not_there_is_said(self):
        code, text = self.rp("call", "state.get", "--fields", "player.hp, playr.hp")
        said, answer = text.splitlines()
        self.assertEqual((code, json.loads(answer)), (0, {"player": {"hp": 110}}))
        self.assertRegex(said, r"[AP]M no field playr\.hp; there is player, note, dir, id, enemies$")
        self.assertEqual(self.rp("call", "state.get", "--fields", ",")[0], 2)
        said, answer = self.rp("call", "state.get", "--fields", "player.none")[1].splitlines()
        self.assertEqual((json.loads(answer), "no field player.none" in said), ({}, True), "and no empty player")

    def test_a_field_and_a_part_of_it_is_the_whole_field(self):
        whole = json.loads(self.rp("call", "state.get", "--fields", "player")[1])
        self.assertGreater(len(whole["player"]), 1)
        for names in ("player,player.hp", "player.hp,player"):
            self.assertEqual(json.loads(self.rp("call", "state.get", "--fields", names)[1]), whole)

    def test_tail_of_an_answer_is_the_end_of_each_list(self):
        code, text = self.rp("call", "state.get", "--tail", "1", "--fields", "player.items.item,player.pos,enemies")
        self.assertEqual((code, json.loads(text)), (0, {"player": {"items": [{"item": "Syringe"}], "pos": [1.5, 2, 3]},
                                                        "enemies": {"count": 0, "nearest": []}}), "a position isn't cut")

    def test_an_answer_that_has_no_fields_is_printed_whole(self):
        self.api.on_call["state.get"] = lambda args: "golemplains"
        code, text = self.rp("call", "state.get", "--fields", "scene")
        said, answer = text.splitlines()
        self.assertEqual((code, json.loads(answer)), (0, "golemplains"))
        self.assertRegex(said, r"[AP]M no field scene$")

    def test_fields_of_a_jobs_result(self):
        self.api.on_call["state.wait"] = lambda args: ("job", ["running", "done"], {"met": True, "took": 3})
        self.rp("call", "state.wait", "--no-wait")
        code, text = self.rp("job", "j1", "--wait", "5", "--fields", "state,result.took")
        self.assertEqual((code, json.loads(text)), (0, {"state": "done", "result": {"took": 3}}))

    def test_tail_gives_the_newest_records_and_the_cursor(self):
        for i in range(7):
            self.api.push_event("kill" if i % 2 else "spawn", {"n": i})
            self.api.push_log({"text": "line %d" % i, "level": "error" if i % 2 else "info"})
        with mock.patch.object(cli, "PAGE", 3):
            code, text = self.rp("events", "--tail", "2", "--fields", "kind,data.n")
            *records, said = text.splitlines()
            self.assertEqual((code, [json.loads(r) for r in records]),
                             (0, [{"kind": "kill", "data": {"n": 5}}, {"kind": "spawn", "data": {"n": 6}}]))
            self.assertRegex(said, r"next 7$")
            code, text = self.rp("logs", "--min", "error", "--tail", "1")
            *records, said = text.splitlines()
            self.assertEqual([json.loads(r)["text"] for r in records], ["line 5"])
            self.assertRegex(said, r"next 7$")

    def test_events_waits_once_and_says_what_was_dropped(self):
        asked = []

        def events(after=0, wait_ms=0, kinds=None, limit=500):
            asked.append((after, wait_ms))
            return [{"seq": after + 1}, {"seq": after + 2}][:limit if after < 4 else 1], after + 2, 3 if after == 0 else 0
        with mock.patch.object(client.Client, "events", lambda self, **kw: events(**kw)), mock.patch.object(cli, "PAGE", 2):
            _, text = self.rp("events", "--wait", "700", "--tail", "1")
            self.assertEqual(asked, [(0, 700), (2, 0), (4, 0)], "the wait is for the first page only")
            self.assertRegex(text.splitlines()[-1], r"next 6, 3 dropped$")
            del asked[:]
            self.rp("events", "--wait", "700")
        self.assertEqual(asked, [(0, 700)])

    def test_records_without_the_fields_are_counted_not_printed(self):
        self.api.push_event("kill", {"victim": "Lemurian"})
        self.api.push_event("stage.start", {"scene": "golemplains"})
        code, text = self.rp("events", "--fields", "data.victim")
        self.assertEqual(json.loads(text.splitlines()[0]), {"data": {"victim": "Lemurian"}})
        self.assertRegex(text.splitlines()[1], r"next 2, 1 without these fields$")

    def test_tail_of_any_other_command_is_its_last_lines(self):
        files = []
        for name in ("a", "b", "c"):
            path = Path(tempfile.mkdtemp(prefix="rp-tail-")) / ("%s.yaml" % name)
            self.addCleanup(__import__("shutil").rmtree, path.parent, True)
            path.write_text(test_scenario.ONE_PHASE.replace("name: demo", "name: %s" % name), encoding="utf-8")
            files.append(str(path))
        code, text = self.rp("scenario", "check", "--tail", "2", *files)
        self.assertEqual((code, [line.split(" ", 2)[2] for line in text.splitlines()]),
                         (0, ["b: valid: 2 variants, 1 phases, 2 checks", "c: valid: 2 variants, 1 phases, 2 checks"]))
        code, text = self.rp("scenario", "check", files[0], str(self.home / "none.yaml"), "--tail", "1")
        self.assertEqual((code, len(text.splitlines())), (1, 1), "the reason is the last line, and the code stays")
        self.assertIn("failed: ", text)


class MembersTests(unittest.TestCase):
    """rp doctor --members runs the member suite against the game's files."""

    def members(self, **ps):
        said, recorded = [], []
        with mock.patch.object(ready.procs, "run_ps", **ps), \
                mock.patch.object(launcher, "app_state", lambda paths: {"buildid": "27247517"}), \
                mock.patch.object(launcher, "record_members_checked", lambda paths, build: recorded.append(build)):
            build = ready.check_members(mock.Mock(repo_root=Path("C:/repo")), said.append)
        return build, "\n".join(said), recorded

    def test_a_missing_shortcut_is_said_and_stops_nothing(self):
        build, text, recorded = self.members(return_value="PASS method RoR2.A\nNOTE field RoR2.B.C: no field C on RoR2.B\n"
                                                          "RESULT members pass=1 fail=0\nAll suites passed: members")
        self.assertEqual((build, recorded), ("27247517", ["27247517"]))
        self.assertIn("the game changed something RunPilot starts faster with: field RoR2.B.C: no field C on RoR2.B", text)
        self.assertNotIn("PASS", text)

    def test_a_missing_member_stops_the_lab(self):
        build, text, recorded = self.members(side_effect=ready.procs.ProcError("FAIL method RoR2.A: no method A"))
        self.assertEqual((build, recorded), (None, []))
        self.assertIn("FAIL method RoR2.A: no method A", text)


class StopTests(unittest.TestCase):
    def setUp(self):
        self.P = test_redact.make(self)[-1]
        for name, value in (("load", lambda env=None: None),):
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.handle = mock.Mock(run_id="20261209-101500-smoke")

    def stop_with(self, result=None, attach_error=None, orphaned=False, collected=None, report=None, argv=None):
        calls = {}

        def ended_report(paths, run_id=None):
            calls["report"] = run_id
            return report

        def attach(paths, run_id=None, lease=True):
            if attach_error:
                raise launcher.LaunchError(attach_error)
            return self.handle

        def collect(paths, run_id, terminated=False, failure=None):
            calls["collect"] = (run_id, failure)
            return collected

        out = io.StringIO()
        with mock.patch.object(launcher, "attach", attach), \
                mock.patch.object(launcher, "stop", lambda paths, handle, yes=False, say=None: result), \
                mock.patch.object(launcher, "orphaned_run", lambda paths, run_id: orphaned), \
                mock.patch.object(launcher, "live_run", lambda paths: None), \
                mock.patch.object(launcher, "ended_report", ended_report), \
                mock.patch.object(launcher, "collect", collect):
            code = cli.main(argv or ["stop", "20261209-101500-smoke"], out=out)
        return code, out.getvalue(), calls

    # M2 review (saves-files-2): a run that ended by itself was collected with nobody reading the output.
    def test_stop_on_a_run_that_ended_by_itself_prints_its_save_check(self):
        code, text, calls = self.stop_with(attach_error="run 20261209-101500-smoke's game isn't running",
                                           report=("run 20261209-101500-smoke ended: orphan. Your saves and "
                                                   "settings didn't change", True))
        self.assertEqual(code, 0)
        self.assertEqual(calls["report"], "20261209-101500-smoke")
        self.assertIn("ended: orphan. Your saves and settings didn't change", text)
        self.assertNotIn("isn't running", text)

    def test_stop_on_an_ended_run_whose_saves_changed_exits_1(self):
        code, text, _ = self.stop_with(attach_error="run 20261209-101500-smoke's game isn't running",
                                       report=("run 20261209-101500-smoke ended: gone. Your saves and settings "
                                               "changed:\n- Changed: x", False))
        self.assertEqual(code, 1)
        self.assertIn("- Changed: x", text)

    def status_of_a_live_run(self, held, attach_error=None):
        """rp status for a live run whose folder holds held.json (or not), in a temp lab."""
        run_id = "20261209-101500-smoke"
        run_dir = self.P.lab_root / "runs" / run_id
        run_dir.mkdir(parents=True)
        if held is not None:
            (run_dir / "held.json").write_text(json.dumps(held), encoding="utf-8")
        self.handle.pid = 4242
        self.handle.client.health.return_value = {"frame": 9, "owner": "Autopilot", "ready": True}

        def attach(paths, run_id=None, lease=True):
            if attach_error:
                raise launcher.LaunchError(attach_error)
            return self.handle

        out = io.StringIO()
        with mock.patch.object(config, "load", lambda env=None: self.P), \
                mock.patch.object(cli.lab, "lock_info", lambda paths: {"runId": run_id, "alive": True}), \
                mock.patch.object(launcher, "live_run", lambda paths: run_id), \
                mock.patch.object(launcher, "ended_report", lambda paths, run_id=None: None), \
                mock.patch.object(launcher, "attach", attach):
            code = cli.main(["status"], out=out)
        return code, out.getvalue()

    def test_status_names_a_held_run_and_the_lease_owner(self):
        held = {"leaseId": "L" * 20, "owner": "cli", "steamChanged": ["remote/a"], "since": "2026-12-09T23:42:07-05:00"}
        code, text = self.status_of_a_live_run(held)
        self.assertEqual(code, 0)
        self.assertIn("run 20261209-101500-smoke is held for your decision since 11:42 PM (lease owner cli); "
                      "rp stop 20261209-101500-smoke --yes ends it", text)
        self.assertIn("input owner Autopilot", text)                # health's owner is who drives the input
        self.assertNotIn("lease owner Autopilot", text)
        self.assertNotIn("L" * 20, text)

    def test_status_names_a_held_run_whose_game_does_not_answer(self):
        code, text = self.status_of_a_live_run({"leaseId": None, "owner": None, "since": "x"},
                                               attach_error="run 20261209-101500-smoke's game isn't running")
        self.assertIn("is held for your decision; rp stop 20261209-101500-smoke --yes ends it", text)

    def test_status_of_a_run_that_is_not_held_says_nothing_about_a_hold(self):
        code, text = self.status_of_a_live_run(None)
        self.assertNotIn("held", text)
        self.assertIn("input owner Autopilot", text)

    def test_status_shows_the_newest_ended_runs_checks_when_nothing_is_live(self):     # saves-files-3
        out = io.StringIO()
        report = ("run 20261209-101500-smoke ended: gone (the guard didn't run). Your saves and settings didn't "
                  "change\nAfter Steam settled: Your saves and settings changed:\n- Changed: remote/a", False)
        with mock.patch.object(cli.lab, "lock_info", lambda paths: None), \
                mock.patch.object(launcher, "live_run", lambda paths: None), \
                mock.patch.object(launcher, "ended_report", lambda paths, run_id=None: report):
            code = cli.main(["status"], out=out)
        self.assertEqual(code, 0)
        self.assertIn("no run is live", out.getvalue())
        self.assertIn("After Steam settled: Your saves and settings changed:", out.getvalue())
        self.assertIn("- Changed: remote/a", out.getvalue())

    def test_launch_says_first_what_changed_after_the_last_run_settled(self):
        out = io.StringIO()
        handle = mock.Mock(run_id="20261209-111500-smoke", pid=77, boot=["ready in 41 s: 2 to the process"])

        def launch(paths, profile, **kw):
            kw["say"]("after run X ended and Steam settled: Your saves and settings changed:\n- Changed: remote/a")
            return handle
        with mock.patch.object(launcher, "launch", launch):
            code = cli.main(["launch", "smoke", "--reason", "test"], out=out)
        lines = out.getvalue().splitlines()
        self.assertEqual(code, 0)
        self.assertIn("after run X ended and Steam settled", lines[1])
        self.assertIn("- Changed: remote/a", lines[2])
        self.assertTrue(lines[-1].endswith("ready in 41 s: 2 to the process"), lines)

    def test_launch_ends_well_whatever_a_mod_logs(self):
        """The game is up by then, and the line after a long silence can be any mod's."""
        out = pipe()
        handle = mock.Mock(run_id="20261209-111500-smoke", pid=77,
                           boot=["the line after it: " + ANY_TEXT, "the PC was busy: 97%"])
        with mock.patch.object(launcher, "launch", lambda paths, profile, **kw: handle):
            self.assertEqual(cli.main(["launch", "smoke", "--reason", "test"], out=out), 0)
        gap, busy = piped(out)[-2:]
        self.assertTrue(gap.endswith(" the line after it: \\u52a0\\u8f7d caf\u00e9 \\ud83d\\ude00 \\u0081"), gap)
        self.assertTrue(busy.endswith(" the PC was busy: 97%"), busy)

    def launch_with(self, *argv):
        asked, err = [], io.StringIO()
        handle = mock.Mock(run_id="20261209-111500-smoke", pid=77, boot=[])
        with mock.patch.object(launcher, "launch", lambda paths, profile, **kw: asked.append(kw["scenario"]) or handle):
            code = cli.main(["launch", "smoke", "--reason", "test"] + list(argv), out=io.StringIO(), messages=err)
        return code, asked, err.getvalue()

    def test_launch_hands_on_the_start_it_is_asked_for(self):
        self.assertEqual(self.launch_with(), (0, [{"start": None}], ""))
        self.assertEqual(self.launch_with("--start", "game"), (0, [{"start": "game"}], ""))
        self.assertEqual(self.launch_with("--without", "assets, splash"), (0, [{"start": {"without": ["splash", "assets"]}}], ""))

    def test_launch_refuses_a_start_there_isnt(self):
        for argv, why in ((("--without", "nitro"), "late-steps"), (("--start", "fast"), "game"),
                          (("--start", "game", "--without", "splash"), "not allowed with")):
            code, asked, err = self.launch_with(*argv)
            self.assertEqual((code, asked), (2, []))
            self.assertIn(why, err)

    def test_stop_of_a_run_whose_collecting_failed_is_no_success(self):
        clean = {"changed": [], "added": [], "removed": [], "steam": [], "guard": [],
                 "registry": {"changed": [], "added": [], "removed": [], "deviceId": "unchanged"}}
        code, text, _ = self.stop_with(result={"exit": "gone", "diff": clean, "collectError": "RuntimeError"})
        self.assertEqual(code, 1, text)
        self.assertIn("Collecting the run failed: RuntimeError", text)
        self.assertEqual(self.stop_with(result={"exit": "gone", "diff": clean})[0], 0)

    def test_stop_without_a_run_reports_the_newest_ended_run(self):
        code, text, calls = self.stop_with(attach_error="no run is live", argv=["stop"],
                                           report=("run 20261209-101500-smoke ended: quit-intercepted. ok", True))
        self.assertEqual(code, 0)
        self.assertIsNone(calls["report"])
        self.assertIn("ended: quit-intercepted", text)

    def test_held_by_a_failed_steam_check_says_so(self):
        code, text, _ = self.stop_with({"held": True, "paused": False, "steam_changed": [],
                                        "steam_error": "PermissionError: remotecache.vdf"})
        self.assertEqual(code, 3)
        self.assertIn("the Steam check failed", text)
        self.assertIn("PermissionError: remotecache.vdf", text)
        self.assertIn("rp stop 20261209-101500-smoke --yes", text)

    def test_a_command_that_a_held_run_refuses_exits_3(self):
        """As the command that found the change does: whoever reads the code has to stop there too (#247)."""
        text = launcher.held_text("20261209-101500-smoke")
        for argv in (["launch", "smoke", "--reason", "test"], ["stop"], ["stop", "20261209-101500-smoke"]):
            out = io.StringIO()
            with self.subTest(argv=argv), mock.patch.object(launcher, "launch", side_effect=launcher.HeldRun(text)), \
                    mock.patch.object(launcher, "attach", side_effect=launcher.HeldRun(text)), \
                    mock.patch.object(launcher, "live_run", lambda paths: "20261209-101500-smoke"), \
                    mock.patch.object(launcher, "orphaned_run", lambda paths, run_id: False), \
                    mock.patch.object(launcher, "ended_report", lambda paths, run_id=None: None):
                self.assertEqual(cli.main(argv, out=out), 3, out.getvalue())
                self.assertIn("failed: " + text, out.getvalue())

    def test_an_unwatched_hold_warns_that_it_wont_last(self):          # M2 review: protocol-seams-2
        code, text, _ = self.stop_with({"held": True, "paused": True, "steam_changed": ["a"], "unwatched": True})
        self.assertEqual(code, 3)
        self.assertIn("its watcher is gone", text)
        code, text, _ = self.stop_with({"held": True, "paused": True, "steam_changed": ["a"], "unwatched": False})
        self.assertNotIn("its watcher is gone", text)

    def test_stop_collects_a_run_whose_watcher_and_game_are_gone(self):     # review #17
        clean = {"exit": "gone", "failure": "the watcher and the game were gone",
                 "diff": {"changed": [], "added": [], "removed": [], "registry": {"ok": True}}}
        with mock.patch.object(launcher, "unchanged", lambda diff: True), \
                mock.patch.object(launcher, "failure_text", lambda reason, stop, run_id: reason + ". collected"):
            code, text, calls = self.stop_with(attach_error="run 20261209-101500-smoke's game isn't running",
                                               orphaned=True, collected=clean)
        self.assertEqual(calls["collect"], ("20261209-101500-smoke", "the watcher and the game were gone"))
        self.assertEqual(code, 0)
        self.assertIn("collected", text)

    def test_stop_collecting_an_orphaned_run_says_why_the_game_ended(self):
        # The guard's early exit record is found by this collect: the reason belongs in what stop prints.
        collected = {"exit": {"reason": "guard:the session file is missing", "code": 1, "early": True},
                     "failure": "the watcher and the game were gone", "diff": None}
        with mock.patch.object(launcher, "unchanged", lambda diff: True):
            code, text, _ = self.stop_with(attach_error="run 20261209-101500-smoke's game isn't running",
                                           orphaned=True, collected=collected)
        self.assertIn("the game ended: guard:the session file is missing", text)
        self.assertEqual(code, 0)

    def test_stop_still_fails_when_the_run_is_not_orphaned(self):
        code, text, calls = self.stop_with(attach_error="run 20261209-101500-smoke's game hasn't said hello")
        self.assertEqual(code, 1)
        self.assertNotIn("collect", calls)
        self.assertIn("hasn't said hello", text)


class TestRunnerTests(unittest.TestCase):
    def test_a_python_that_cannot_start_fails_the_run_with_a_clear_line(self):
        env = dict(os.environ, RUNPILOT_PYTHON=r"C:\nowhere\python.exe")
        result = subprocess.run(["powershell", "-NoProfile", "-File", str(REPO / "tools" / "run_tests.ps1"),
                                 "-Only", "bridge"], env=env, capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("Python couldn't start", result.stdout)
        self.assertIn("FAILED: bridge", result.stdout)
        self.assertNotIn("All suites passed", result.stdout)


    def test_a_suite_that_needs_the_game_is_refused_without_it(self):
        """It would have no rows there, and no rows is no failure."""
        result = subprocess.run(["powershell", "-NoProfile", "-File", str(REPO / "tools" / "run_tests.ps1"),
                                 "-Only", "core,guard", "-NoGame"], capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("Needs the game, so -NoGame can't run it: guard.", result.stdout)
        self.assertNotIn("RESULT", result.stdout)


class ScenarioExitTests(test_scenario.ScenarioTestCase):
    """rp scenario run exits 0 only when every variant it was asked to run was checked and passed."""

    UNCHECKED = test_scenario.ONE_PHASE.replace("  all:\n    - saves_unchanged: {}\n", "")

    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(cli.config, "load", lambda env=None: self.P):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_a_variant_that_ran_with_no_checks_is_not_a_pass(self):
        self.assertNotIn("saves_unchanged", self.UNCHECKED)
        code, text = self.run_cli("scenario", "run", str(self.write(self.UNCHECKED)), "--variant", "mod-off")
        self.assertIn("mod-off: SKIP (0 of 0 rows pass)", text)
        self.assertIn("nothing was checked for mod-off, so this set is not a pass", text)
        self.assertEqual(code, 1, text)

    def test_a_play_that_ended_for_a_safety_reason_is_not_a_success(self):
        """Every row can pass and the play still end early: a setting that wouldn't go back, say."""
        real, why = cli.rounds.play, "Some.cfg [A] leash may still be as the run set it"

        def play(*args, **kw):
            return real(*args, **kw)[0], why
        with mock.patch.object(cli.rounds, "play", play):
            code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("mod-off: PASS", text)
        self.assertIn(why, text)
        self.assertEqual(code, 1, text)

    def test_a_variant_left_out_on_purpose_does_not_fail_the_set(self):
        code, text = self.run_cli("scenario", "run", str(self.write(test_scenario.ONE_PHASE)), "--variant", "mod-off")
        self.assertIn("mod-on: SKIP", text)
        self.assertNotIn("nothing was checked", text)
        self.assertEqual(code, 0, text)


class EntryTests(unittest.TestCase):
    BRIDGE = str(REPO / "bridge")

    def program(self, code, env, stdin=b""):
        return subprocess.run([sys.executable, "-B", "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (self.BRIDGE, code)],
                              input=stdin, capture_output=True, timeout=60, env=dict(os.environ, **env))

    def test_a_crash_shows_no_names_either(self):
        _, home, env, _ = test_redact.make(self)
        code = ("from runpilot import cli\n"
                "def crash(*a, **k): raise RuntimeError('Night Owl broke ' + %r)\n"
                "cli.main = crash\nsys.exit(cli.entry())" % str(home))
        result = self.program(code, env)
        said = result.stderr.decode("utf-8")
        self.assertEqual(result.returncode, 1, said)
        self.assertIn("RuntimeError: <steam name> broke %USERPROFILE%", said)
        self.assertIn("Traceback", said)
        self.assertNotIn(test_redact.USER, said)
        blind = self.program(code.replace("cli.main = crash", "cli.main = cli.cleaner = crash"), env)
        self.assertEqual((blind.returncode, blind.stderr.decode("utf-8").split()),
                         (1, "RuntimeError: rp can't clean this error's text, so it isn't shown".split()))

    def test_nor_does_a_crash_in_a_thread(self):
        _, home, env, _ = test_redact.make(self)
        result = self.program("import threading\nfrom runpilot import cli\n"
                              "def crash(): raise RuntimeError('Night Owl broke ' + %r)\n"
                              "def main():\n    t = threading.Thread(target=crash); t.start(); t.join(); return 0\n"
                              "cli.main = main\nsys.exit(cli.entry())" % str(home), env)
        said = result.stderr.decode("utf-8")
        self.assertEqual(result.returncode, 0, said)
        self.assertIn("RuntimeError: <steam name> broke %USERPROFILE%", said)
        self.assertNotIn(test_redact.USER, said)

    def test_nor_does_a_warning(self):
        """The lab says so when it can't finish something, and Python puts the source file's full path before it."""
        _, home, env, _ = test_redact.make(self)
        code = ("from runpilot import cli, lab\nsys.argv = ['rp', 'lab', 'init']\n"
                "def main(): lab._warn('Night Owl has a file open in ' + %r); return 0\n"
                "cli.main = main\nsys.exit(cli.entry())" % str(home))
        result = self.program(code, env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stderr.decode("utf-8"),
                         r"^\d+:\d\d:\d\d [AP]M warning: <steam name> has a file open in %USERPROFILE%\r?\n$")
        raw = self.program(code.replace("'init'", "'init', '--raw'"), env)
        self.assertIn("warning: Night Owl has a file open in " + str(home), raw.stderr.decode("utf-8"))

    def test_the_mcp_server_shows_no_names_on_stderr_either(self):
        _, home, env, _ = test_redact.make(self)
        result = self.program("from runpilot import lab, mcp_server\n"
                              "class App:\n"
                              "    def run(self):\n"
                              "        lab._warn('Night Owl has a file open in ' + %r)\n"
                              "        raise RuntimeError('Night Owl broke ' + %r)\n"
                              "mcp_server.build = lambda server: App()\n"
                              "sys.exit(mcp_server.main())" % (str(home), str(home)), env)
        said = result.stderr.decode("utf-8")
        self.assertEqual(result.returncode, 1, said)
        self.assertIn("warning: <steam name> has a file open in %USERPROFILE%", said)
        self.assertIn("RuntimeError: <steam name> broke %USERPROFILE%", said)
        self.assertNotIn(test_redact.USER, said)

    def test_a_thread_that_ends_itself_says_nothing(self):
        _, _, env, _ = test_redact.make(self)
        result = self.program("import threading\nfrom runpilot import cli\n"
                              "def main():\n    t = threading.Thread(target=sys.exit); t.start(); t.join(); return 0\n"
                              "cli.main = main\nsys.exit(cli.entry())", env)
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_stdin_is_read_as_utf8(self):
        _, _, env, _ = test_redact.make(self)
        result = self.program("from runpilot import cli\nsys.argv = ['rp', 'do', '-']\nsys.exit(cli.entry())", env,
                              stdin=b"\xef\xbb\xbf" + "- {\u4e2d: 1}\n".encode("utf-8"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("step 1: unknown step '\u4e2d'", result.stdout.decode("utf-8"))

    def test_output_is_utf8_whatever_reads_it(self):
        tmp, _, env, _ = test_redact.make(self)
        path = tmp / "odd.yaml"
        path.write_text("\u4e2d: 1\n", encoding="utf-8")
        result = self.program("from runpilot import cli\nsys.argv = ['rp', 'scenario', 'check', %r]\n"
                              "sys.exit(cli.entry())" % str(path), env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("\u4e2d", result.stdout.decode("utf-8"), result.stderr)
        self.assertEqual(result.stderr, b"")

    def test_rp_runs_from_another_folder(self):
        with tempfile.TemporaryDirectory() as other:
            result = subprocess.run([sys.executable, "-B", "-I", str(REPO / "bridge" / "rp.py"), "--help"], cwd=other,
                                    capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        for word in ("launch", "stop", "status", "doctor", "call", "selftest", "registry"):
            self.assertIn(word, result.stdout)


if __name__ == "__main__":
    unittest.main()
