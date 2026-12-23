import io
import contextlib
"""The MCP server (plan Task 30): the tool list, the result rules (short, state first, next tools last, no token,
errors as kind: message), attaching to a run the CLI launched, and a real stdio session."""

import base64
import json
import logging
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path
from unittest import mock

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.memory import create_connected_server_and_client_session

from runpilot import client, jsonio, launcher, mcp_server, steps
from tests import fake_game, fixtures
from tests.fake_host import HostTestCase

logging.getLogger("mcp").setLevel(logging.WARNING)      # no "Processing request" line per call

TOKEN = "k" * 43
RUN = "20261209-101500-smoke"
NAMES = ["games", "status", "profile_create", "profile_toggle", "launch", "quit", "run_start", "setup", "act", "autopilot",
         "do", "observe", "events", "logs", "check", "scenario_run", "report"]


class Proc:
    def wait(self, ms):
        return False


class Handle:
    def __init__(self, run_dir, api, keeper):
        self.run_id, self.run_dir, self.pid = RUN, run_dir, 4242
        self.proc, self.client, self.keeper, self.expect = Proc(), api, keeper, None

    def close(self, release=True):
        if self.keeper is not None:
            self.keeper.stop(release=release)


class McpTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rp-mcp-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        env = fixtures.world_env(self.tmp)
        Path(env["TEMP"]).mkdir(parents=True, exist_ok=True)
        self.enterContext(mock.patch.dict(os.environ, env))
        self.P = fixtures.make_world(self.tmp)
        self.limits = fake_game.patient(self)
        self.game = fake_game.FakeGame(TOKEN)
        self.addCleanup(self.game.stop)
        self.attaches = []
        self.attach_error = None
        patcher = mock.patch.object(launcher, "attach", self.fake_attach)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = mcp_server.Server(self.P)
        self.addCleanup(self.server.close)
        self.app = mcp_server.build(self.server)

    def make_handle(self, lease=True):
        api = client.Client(self.game.port, TOKEN)
        keeper = None
        if lease:
            keeper = client.LeaseKeeper(api, "mcp")
            keeper.start()
        return Handle(self.tmp / "run", api, keeper)

    def fake_attach(self, paths, run_id=None, lease=True):
        self.attaches.append(lease)
        if self.attach_error:
            raise launcher.LaunchError(self.attach_error)
        return self.make_handle(lease)

    def calls(self, *requests):
        """Each (tool, args) through one in-memory session: [(is_error, text, content)]."""
        async def go():
            out = []
            async with create_connected_server_and_client_session(self.app._mcp_server) as session:
                for name, args in requests:
                    r = await session.call_tool(name, args)
                    text = "\n".join(c.text for c in r.content if c.type == "text")
                    out.append((bool(r.isError), text, r.content))
            return out
        return anyio.run(go)

    def call(self, name, args=None):
        return self.calls((name, args or {}))[0]


class MainTests(unittest.TestCase):
    def test_what_python_writes_by_itself_is_cleaned(self):
        """A crash and a warning go to stderr, and the client keeps that in a log of its own."""
        with mock.patch.object(sys, "excepthook"), mock.patch("threading.excepthook"), mock.patch("warnings.showwarning"), \
                mock.patch.object(mcp_server, "Server"), mock.patch.object(mcp_server, "build") as build, \
                mock.patch("atexit.register"), mock.patch.object(sys, "stderr", io.StringIO()) as stderr:
            self.assertEqual(mcp_server.main(), 0)
            build.return_value.run.assert_called_once_with()
            warnings.showwarning(UserWarning("something is odd"), UserWarning, "C:/a/path/x.py", 1)
            self.assertRegex(stderr.getvalue(), r"warning: something is odd\n$")
            self.assertNotIn("x.py", stderr.getvalue())


class ListTests(McpTestCase):
    def test_instructions_launch_only_for_a_task_mentalize_gave(self):
        self.assertIn("Launch only for a task Mentalize gave that needs an in-game check.", self.app.instructions)

    def test_the_sixteen_tools(self):
        async def go():
            async with create_connected_server_and_client_session(self.app._mcp_server) as session:
                return [t.name for t in (await session.list_tools()).tools]
        self.assertEqual(sorted(anyio.run(go)), sorted(NAMES))

    def test_games_tool_lists_registered_games(self):
        err, text, _ = self.call("games")
        self.assertFalse(err, text)
        self.assertIn("ror2:", text)
        self.assertIn("repo:", text)
        self.assertEqual(mcp_server.setup_deadline("level.set", {}), steps.STAGE_SET_S)


class ResultRuleTests(McpTestCase):
    def test_every_result_is_short_with_state_first_and_next_last(self):
        for i in range(400):
            self.game.push_log({"level": "warning", "source": "Some Mod", "text": "a long line " * 20 + str(i)})
            self.game.push_event("kill", {"victim": "LemurianBody", "n": i, "pad": "x" * 80})
        self.game.on_call["state.get"] = lambda a: {"big": ["value %d" % i for i in range(2000)]}
        self.game.on_call["spawn"] = lambda a: [{"name": "LemurianBody", "netId": i} for i in range(900)]
        results = self.calls(("status", {}), ("logs", {}), ("events", {}), ("observe", {}),
                             ("setup", {"command": "spawn", "args": {"master": "LemurianMaster", "count": 900}}))
        for is_error, text, _ in results:
            self.assertFalse(is_error, text)
            self.assertLessEqual(len(text), 2000)
            self.assertIn(RUN, text.splitlines()[0])
            self.assertRegex(text.splitlines()[-1], r"^next: \w+(, \w+)*$")

    def test_a_cut_result_says_so(self):
        self.game.on_call["state.get"] = lambda a: {"big": ["value %d" % i for i in range(2000)]}
        _, text, _ = self.call("observe")
        self.assertIn("cut", text)

    def test_next_names_only_real_tools(self):
        _, text, _ = self.call("status")
        for name in text.splitlines()[-1][len("next: "):].split(", "):
            self.assertIn(name, NAMES)

    def test_attached_image_is_the_saved_frame(self):
        path = self.tmp / "run" / "frames" / "x.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        saved_bytes = b"\xff\xd8\xff\xe0saved frame seven\xff\xd9"
        path.write_bytes(saved_bytes)
        self.game.on_call["state.get"] = lambda args: {"scene": "golemplains"}
        self.game.on_call["capture.save"] = lambda args: {"path": str(path), "frame": 7}
        self.game.capture_headers["X-Frame"] = "100"
        error, text, content = self.call("observe", {"image": True})
        self.assertFalse(error, text)
        self.assertIn("x.jpg", text)
        self.assertIn("image: frame 7,", text)
        self.assertNotIn(1.5, self.limits, "a saved frame needs no live capture request")
        self.assertEqual(base64.b64decode(content[1].data), path.read_bytes(),
                         "The attachment is a second capture. " + text)

    def test_saved_frame_must_be_inside_this_run(self):
        other = self.tmp / "other.jpg"
        other.write_bytes(b"\xff\xd8private\xff\xd9")
        self.game.on_call["state.get"] = lambda args: {}
        self.game.on_call["capture.save"] = lambda args: {"path": str(other), "frame": 7}
        error, text, content = self.call("observe", {"image": True})
        self.assertFalse(error, text)
        self.assertIn("unsaved live capture", text)
        self.assertNotIn("frame saved", text)
        self.assertEqual(base64.b64decode(content[1].data), self.game.capture_bytes)

    def test_unreadable_save_falls_back_to_a_labelled_live_image(self):
        self.game.on_call["state.get"] = lambda a: {"scene": "golemplains"}
        self.game.on_call["capture.save"] = lambda a: {"path": str(self.tmp / "run" / "frames" / "x.jpg"), "frame": 7}
        plain, asked = self.calls(("observe", {}), ("observe", {"image": True}))
        self.assertEqual([c.type for c in plain[2]], ["text"])
        self.assertEqual([c.type for c in asked[2]], ["text", "image"])
        self.assertEqual(asked[2][1].mimeType, "image/jpeg")
        self.assertIn("unsaved live capture", asked[1])
        self.assertNotIn("frame saved", asked[1])
        self.assertEqual([s for s in self.limits if s < 30], [1.5], "the one for the image")

    def test_failed_save_names_the_live_frame_instead(self):
        def fail(args):
            raise fake_game.GameError("internal", 500, "save failed")

        self.game.on_call["state.get"] = lambda a: {"scene": "golemplains"}
        self.game.on_call["capture.save"] = fail
        _, text, _ = self.call("observe", {"image": True})
        self.assertIn("wasn't saved", text)
        self.assertIn("unsaved live capture", text)
        self.assertIn("image: frame 100, t=41.3", text)
        self.assertNotIn("black", text)

    def test_a_black_image_says_so(self):
        self.game.on_call["state.get"] = lambda a: {"scene": "golemplains"}
        path = self.tmp / "run" / "frames" / "black.jpg"
        path.parent.mkdir(parents=True)
        path.write_bytes(self.game.capture_bytes)
        self.game.on_call["capture.save"] = lambda a: {"path": str(path), "frame": 100, "gameTime": 41.3,
                                                       "brightness": 0.12, "fade": 1.4}
        _, text, _ = self.call("observe", {"image": True})
        self.assertIn("image: frame 100, t=41.3; the picture is black: brightness 0.12 of 255, fade 1.4 left", text)


class ErrorTests(McpTestCase):
    def test_a_game_error_reads_kind_then_message(self):
        def boom(args):
            raise fake_game.GameError("not_in_run", 409, "there is no run to spawn into")
        self.game.on_call["spawn"] = boom
        is_error, text, _ = self.call("setup", {"command": "spawn", "args": {}})
        self.assertTrue(is_error)
        self.assertEqual(text, "not_in_run: there is no run to spawn into")

    def test_an_unexpected_error_has_no_stack(self):
        with mock.patch.object(self.server, "state_line", side_effect=RuntimeError("something odd")):
            is_error, text, _ = self.call("status")
        self.assertTrue(is_error)
        self.assertRegex(text, r"^internal: RuntimeError: something odd$")
        self.assertNotIn("Traceback", text)
        self.assertNotIn("File ", text)

    def test_launch_without_a_reason_is_refused(self):
        with mock.patch.object(launcher, "launch") as launch:
            for args in ({"profile": "smoke"}, {"profile": "smoke", "reason": "  "}):
                is_error, text, _ = self.call("launch", args)
                self.assertTrue(is_error)
                self.assertRegex(text, r"^invalid_request: .*reason")
        launch.assert_not_called()

    def test_no_live_run_is_an_error_for_a_game_tool(self):
        self.attach_error = "no run is live"
        is_error, text, _ = self.call("observe")
        self.assertTrue(is_error)
        self.assertEqual(text, "launch: no run is live")

    def test_a_setup_command_outside_the_list_is_refused_before_the_game(self):
        for command in ("act", "console.run", "run.start", "autopilot.start"):
            is_error, text, _ = self.call("setup", {"command": command, "args": {}})
            self.assertTrue(is_error)
            self.assertRegex(text, r"^invalid_request: ")
        self.assertEqual([c for c in self.game.calls if c["path"] == "/v1/call"], [])


class AttachTests(McpTestCase):
    def test_setup_takes_every_setup_command_of_the_game(self):
        source = (Path(__file__).resolve().parents[2] / "plugin" / "RunPilot" / "Cmd" / "SetupCommands.cs").read_text(
            encoding="utf-8")
        in_game = re.findall(r'^\s+Add\("([a-z_.]+)"', source, re.M)
        self.assertGreater(len(in_game), 15)
        self.assertEqual([c for c in in_game if c not in mcp_server.SETUP], [])
        self.assertIn("stopwatch.set", in_game)

    def test_status_attaches_to_cli_run(self):
        is_error, text, _ = self.call("status")
        self.assertFalse(is_error, text)
        self.assertIn(RUN, text)
        self.assertEqual(self.attaches, [True])
        self.assertIsNotNone(self.server.handle)
        self.assertEqual(self.game._live_lease()["owner"], "mcp")
        self.assertEqual(self.game._live_lease()["id"], self.server.handle.keeper.lease_id)
        self.assertEqual(self.server.handle.client.who, "mcp", "the run's log of calls says who asks")

    def test_one_attach_serves_later_tools(self):
        self.game.on_call["state.get"] = lambda a: {"scene": "title"}
        self.calls(("status", {}), ("observe", {}), ("events", {}), ("status", {}))
        self.assertEqual(self.attaches, [True])

    def test_mutating_tools_send_the_lease(self):
        self.game.on_call["spawn"] = lambda a: []
        self.call("setup", {"command": "spawn", "args": {"master": "LemurianMaster"}})
        body = next(c["body"] for c in self.game.calls if c["path"] == "/v1/call")
        self.assertEqual(body["leaseId"], self.server.handle.keeper.lease_id)

    def test_a_held_run_is_reported_without_the_lease(self):
        def attach(paths, run_id=None, lease=True):
            self.attaches.append(lease)
            if lease:
                raise launcher.LaunchError("run %s is held for your decision; rp stop %s --yes ends it" % (RUN, RUN))
            return self.make_handle(lease)
        with mock.patch.object(launcher, "attach", attach):
            status, setup, quit_ = self.calls(("status", {}), ("setup", {"command": "spawn", "args": {}}),
                                              ("quit", {}))
        self.assertFalse(status[0], status[1])
        self.assertIn("held", status[1].splitlines()[0])
        self.assertEqual(self.attaches, [True, False])
        self.assertIsNone(self.game._live_lease())
        for is_error, text, _ in (setup, quit_):
            self.assertTrue(is_error)
            self.assertRegex(text, r"^held: .*rp stop %s --yes" % RUN)
        self.assertEqual([c for c in self.game.calls if c["path"] in ("/v1/call", "/v1/quit")], [])

    def test_close_releases_the_lease(self):
        self.call("status")
        self.assertIsNotNone(self.game._live_lease())
        self.server.close()
        self.assertIsNone(self.game._live_lease())

    def until(self, what):
        deadline = time.monotonic() + 8
        while not what():
            self.assertLess(time.monotonic(), deadline, "it never came to that")
            time.sleep(0.02)

    def test_a_lapsed_lease_is_taken_again_and_not_called_held_meanwhile(self):
        self.game.on_call["spawn"] = lambda a: []
        self.call("status")
        keeper = self.server.handle.keeper
        keeper.period_s = 0.05
        other = self.game.lapse(to="somebody")
        self.until(lambda: not keeper.live())
        _, text, _ = self.call("status")
        self.assertIn("lapsed", text.splitlines()[0])
        self.assertNotIn("lease held", text)
        client.Client(self.game.port, TOKEN).lease("release", "somebody", other)
        self.until(keeper.live)
        status, setup = self.calls(("status", {}), ("setup", {"command": "spawn", "args": {"master": "LemurianMaster"}}))
        self.assertIn("lease held", status[1].splitlines()[0])
        self.assertFalse(setup[0], setup[1])

    def test_a_run_that_was_held_meanwhile_is_reported_as_held(self):
        held = self.tmp / "run" / "held.json"
        held.parent.mkdir()

        def attach(paths, run_id=None, lease=True):
            self.attaches.append(lease)
            if lease and held.exists():
                raise launcher.LaunchError("run %s is held for your decision; rp stop %s --yes ends it" % (RUN, RUN))
            return self.make_handle(lease)
        with mock.patch.object(launcher, "attach", attach):
            self.call("status")
            self.game.lapse()                                    # and rp stop took it, and found a changed cloud file
            jsonio.write_atomic(held, {"leaseId": "L7"})
            status, setup = self.calls(("status", {}), ("setup", {"command": "spawn", "args": {}}))
        self.assertIn("held for your decision", status[1].splitlines()[0])
        self.assertRegex(setup[1], r"^held: ")
        self.assertEqual(self.attaches, [True, True, False])
        self.assertIsNone(self.game._live_lease())

    def test_a_run_that_ended_is_dropped(self):
        self.call("status")
        self.server.handle.proc.wait = lambda ms: True
        self.attach_error = "no run is live"
        is_error, text, _ = self.call("status")
        self.assertFalse(is_error, text)
        self.assertIn("no run is live", text.splitlines()[0])
        self.assertIsNone(self.server.handle)


class TokenTests(McpTestCase):
    def test_results_never_contain_token(self):
        def echo(args):
            raise fake_game.GameError("invalid_request", 400, "bad header X-RunPilot-Token: %s" % TOKEN)
        self.game.on_call["spawn"] = echo
        self.game.on_call["state.get"] = lambda a: {"note": "token %s here" % TOKEN}
        self.game.push_log({"level": "error", "source": "Some Mod", "text": "leaked %s in a log line" % TOKEN})
        self.game.push_event("chat", {"text": "say %s" % TOKEN})
        results = self.calls(("status", {}), ("setup", {"command": "spawn", "args": {}}), ("observe", {}),
                             ("logs", {}), ("events", {}), ("logs", {"min": "error"}))
        self.assertTrue(results[1][0])
        for _, text, _ in results:
            self.assertNotIn(TOKEN, text)
        self.assertIn("<token>", results[1][1])
        self.assertIn("<token>", results[3][1])


class JobTests(McpTestCase):
    def test_launch_keeps_the_handle_it_gets(self):
        self.attach_error = "no run is live"
        handle = self.make_handle()
        seen = {}

        def launch(paths, profile, label="", reason="", say=None):
            seen.update(profile=profile, label=label, reason=reason)
            return handle
        with mock.patch.object(launcher, "launch", launch):
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "check the flower", "label": "x"})
        self.assertFalse(is_error, text)
        self.assertEqual(seen, {"profile": "smoke", "label": "x", "reason": "check the flower"})
        self.assertIs(self.server.handle, handle)
        self.assertIn(RUN, text)

    def test_launch_is_refused_while_a_run_is_attached(self):
        self.call("status")
        with mock.patch.object(launcher, "launch") as launch:
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "again"})
        self.assertTrue(is_error)
        self.assertRegex(text, r"^busy: ")
        launch.assert_not_called()

    def test_a_refused_launch_of_another_game_leaves_the_server_on_its_game(self):
        self.call("status")
        attached = self.server.handle
        with mock.patch.object(launcher, "launch") as launch:
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "again", "game": "repo"})
        self.assertTrue(is_error)
        self.assertRegex(text, r"^busy: ")
        launch.assert_not_called()
        self.assertEqual(self.server.paths.game, self.P.game)
        self.assertIs(self.server.handle, attached)

    def test_a_launch_of_another_game_refused_in_its_job_leaves_the_server_on_its_game(self):
        self.attach_error = "no run is live"
        with mock.patch.object(launcher, "launch", side_effect=launcher.LaunchError("game repo is experimental")):
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "try", "game": "repo", "wait_s": 10})
        self.assertTrue(is_error)
        self.assertEqual(text, "launch: game repo is experimental")
        self.assertEqual(self.server.paths.game, self.P.game)

    def test_launch_hands_on_what_changed_after_the_last_crash(self):
        """Once the launch has its new baseline nobody can tell any more, so one that then fails says it as well."""
        self.attach_error = "no run is live"
        late, fail, handle = "%sX ended. Changed: a" % launcher.LAST_RUN, True, self.make_handle()

        def launch(paths, profile, say=None, **kw):
            say(late)
            if fail:
                raise launcher.LaunchError("Steam isn't running")
            return handle
        with mock.patch.object(launcher, "launch", launch):
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "x", "wait_s": 10})
            self.assertEqual((is_error, text), (True, "launch: %s. Steam isn't running" % late))
            fail = False
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "x", "wait_s": 10})
            self.assertFalse(is_error, text)
            self.assertIn(late, text)

    def test_a_launch_that_a_held_run_refuses_is_a_held_error(self):
        """The kind that means "STOP and tell Mentalize", as for the other tools (#247)."""
        self.attach_error = "no run is live"
        with mock.patch.object(launcher, "launch", side_effect=launcher.HeldRun(launcher.held_text(RUN))):
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "x", "wait_s": 10})
        self.assertEqual((is_error, text), (True, "held: " + launcher.held_text(RUN)))

    def test_nothing_launches_while_a_held_game_is_open(self):
        """"Quit it first" is no way out of a hold (#247)."""
        def attach(paths, run_id=None, lease=True):
            if lease:
                raise launcher.HeldRun(launcher.held_text(RUN))
            return self.make_handle(lease)
        with mock.patch.object(launcher, "attach", attach), mock.patch.object(launcher, "launch") as launch, \
                mock.patch.object(self.server, "cli") as cli_:
            for name, args in (("launch", {"profile": "smoke", "reason": "x"}), ("scenario_run", {"file": "x.yaml"})):
                with self.subTest(name=name):
                    is_error, text, _ = self.call(name, args)
                    self.assertTrue(is_error)
                    self.assertRegex(text, r"^held: .*rp stop %s --yes" % RUN)
        launch.assert_not_called()
        cli_.assert_not_called()

    def test_launch_hands_it_on_whatever_ends_the_launch(self):
        self.attach_error = "no run is live"
        late = "%sX ended. Changed: a" % launcher.LAST_RUN

        def launch(paths, profile, say=None, **kw):
            say(late)
            raise PermissionError(13, "Permission denied")
        with mock.patch.object(launcher, "launch", launch):
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "x", "wait_s": 10})
        self.assertTrue(is_error)
        self.assertEqual(text, "internal: %s. PermissionError: [Errno 13] Permission denied" % late)

    def test_long_work_returns_a_job_id_and_status_polls_it(self):
        gate = threading.Event()
        self.attach_error = "no run is live"

        def launch(paths, profile, **kw):
            gate.wait(60)
            raise launcher.LaunchError("Steam isn't running")
        with mock.patch.object(launcher, "launch", launch):
            first = self.call("launch", {"profile": "smoke", "reason": "slow", "wait_s": 0})
            self.assertFalse(first[0], first[1])
            job = re.search(r"job (j\d+)", first[1]).group(1)
            self.assertRegex(first[1].splitlines()[-1], r"^next: status$")
            still = self.call("status", {"job": job, "wait_s": 0})
            self.assertIn("running", still[1])
            gate.set()
            done = self.call("status", {"job": job, "wait_s": 10})
        self.assertTrue(done[0])
        self.assertEqual(done[1], "launch: Steam isn't running")

    def test_a_second_long_job_is_refused_while_one_runs(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.attach_error = "no run is live"
        with mock.patch.object(launcher, "launch", lambda paths, profile, **kw: gate.wait(60) and None):
            self.call("launch", {"profile": "smoke", "reason": "slow", "wait_s": 0})
            is_error, text, _ = self.call("launch", {"profile": "smoke", "reason": "again", "wait_s": 0})
        self.assertTrue(is_error)
        self.assertRegex(text, r"^busy: job j1")

    def test_autopilot_start_is_a_job_that_keeps_other_work_out(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.game.on_call["autopilot.start"] = lambda a: gate.wait(60) and {"ended": "done", "stage": 2}
        first = self.call("autopilot", {"action": "start", "options": {"until": {"stage": 2}}, "wait_s": 0})
        self.assertFalse(first[0], first[1])
        job = re.search(r"job (j\d+) \(autopilot\)", first[1]).group(1)
        busy = self.call("act", {"steps": [{"tap": "jump"}]})
        self.assertTrue(busy[0])
        self.assertRegex(busy[1], r"^busy: job %s \(autopilot\)" % job)
        gate.set()
        done = self.call("status", {"job": job, "wait_s": 10})
        self.assertFalse(done[0], done[1])
        self.assertIn('"stage":2', done[1].replace(" ", ""))

    def test_a_list_of_steps_is_a_job(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.game.on_call["state.get"] = lambda a: {"hp": 110}
        self.game.on_call["act"] = lambda a: gate.wait(10) and {"ticks": 3}
        first = self.call("do", {"steps": [{"call": {"command": "state.get"}}, {"tap": "jump"}], "wait_s": 1})
        self.assertFalse(first[0], first[1])
        job = re.search(r"job (j\d+) \(do\)", first[1]).group(1)
        self.assertIn('1 call state.get: ', first[1], "status shows how far it is")
        self.assertRegex(self.call("setup", {"command": "spawn"})[1], r"^not_found: ", "other tools still work")
        gate.set()
        done = self.call("status", {"job": job, "wait_s": 10})
        self.assertFalse(done[0], done[1])
        self.assertRegex(done[1], r'1 call state\.get: \d\.\d\d s, \{"hp": 110\}\n2 tap jump: \d\.\d\d s, \{"ticks": 3\}\n')
        self.assertIsNotNone(self.game._live_lease(), "the server keeps its lease, and so the game")

    def test_a_list_that_fails_leads_with_the_step(self):
        def refuse(args):
            raise fake_game.GameError("not_in_run", 409, "no run is going")
        self.game.on_call["act"], self.game.on_call["spawn"] = lambda a: {"ticks": 3}, refuse
        is_error, text, _ = self.call("do", {"steps": [{"tap": "jump"}, {"spawn": {"master": "BeetleMaster"}}, {"tap": "jump"}],
                                             "wait_s": 10})
        self.assertTrue(is_error)
        self.assertRegex(text, r"^not_in_run: step 2 of 3 \(spawn\): spawn failed: .*no run is going; "
                               r"played before it: 1 tap jump: \d\.\d\d s, \{\"ticks\": 3\}$")

    def test_a_list_that_fails_at_once_has_played_nothing(self):
        is_error, text, _ = self.call("do", {"steps": [{"spawn": {"master": "BeetleMaster"}}, {"tap": "jump"}], "wait_s": 10})
        self.assertTrue(is_error)
        self.assertNotIn("played before it", text)

    def test_a_list_says_that_the_game_ended(self):
        def crash(args):
            self.server.handle.proc.wait = lambda ms: True
            raise fake_game.GameError("unavailable", 503, "gone")
        self.game.on_call["act"], self.game.on_call["spawn"] = lambda a: {"ticks": 3}, crash
        is_error, text, _ = self.call("do", {"steps": [{"tap": "jump"}, {"spawn": {"master": "BeetleMaster"}}], "wait_s": 10})
        self.assertTrue(is_error)
        self.assertRegex(text, r"^game_ended: step 2 of 2 \(spawn\): the game ended; played before it: 1 tap jump: ")

    def test_a_wrong_list_starts_nothing(self):
        is_error, text, _ = self.call("do", {"steps": [{"tap": "jump"}, {"tpa": "jump"}]})
        self.assertTrue(is_error)
        self.assertRegex(text, r"^step: step 2: unknown step 'tpa'")
        self.assertEqual((self.server.jobs, self.attaches), ({}, []))

    def test_every_steps_answer_gets_its_share_of_the_reply(self):
        self.game.on_call["state.get"] = lambda a: {"pad": "x" * 5000}
        _, text, _ = self.call("do", {"steps": [{"call": {"command": "state.get"}}] * 6, "wait_s": 10})
        self.assertLessEqual(len(text), 2000)
        self.assertEqual(re.findall(r"(?m)^(\d) call state\.get: ", text), list("123456"))

    def act_deadline_ms(self, steps_):
        self.game.on_call["act"] = lambda a: {}
        is_error, text, _ = self.call("act", {"steps": steps_, "wait_s": 10})
        self.assertFalse(is_error, text)
        return [c["body"]["timeoutMs"] for c in self.game.calls if c["path"] == "/v1/call" and c.get("body")
                and c["body"].get("command") == "act"][-1]

    def test_act_adds_its_walk_timeouts_to_the_deadline(self):
        self.assertEqual(self.act_deadline_ms([{"tap": "jump"}]), mcp_server.ACT_S * 1000)
        walks = [{"move_to": {"target": "teleporter"}, "timeout_s": 400}, {"interact": {"target": "teleporter"}}]
        self.assertEqual(self.act_deadline_ms(walks), (mcp_server.ACT_S + 400 + steps.WALK_TIMEOUT_S) * 1000)

    def test_act_adds_its_waits_to_the_deadline(self):
        waits = [{"wait": {"s": 300}}, {"wait_for": {"buff": "X", "timeout_s": 20}}, {"hold": "primary", "for_s": 10}]
        self.assertEqual(self.act_deadline_ms(waits), (mcp_server.ACT_S + 3 * 310 + 20) * 1000)

    def test_act_with_many_walks_keeps_to_the_games_longest_deadline(self):
        # 26 walks at the 120 s default add up to more than the hour the game accepts.
        walks = [{"move_to": {"target": "teleporter"}}] * 26
        self.assertEqual(self.act_deadline_ms(walks), client.MAX_TIMEOUT_MS)

    def test_the_walk_default_is_the_games(self):
        source = (Path(__file__).resolve().parents[2] / "plugin" / "RunPilot.Core" / "ActSteps.cs").read_text(
            encoding="utf-8")
        found = re.search(r"DefaultWalkTimeoutS\s*=\s*(\d+)", source)
        self.assertIsNotNone(found, "ActSteps.cs has no DefaultWalkTimeoutS")
        self.assertEqual(int(found.group(1)), steps.WALK_TIMEOUT_S)

    def test_autopilot_refuses_a_timeout_that_isnt_a_number(self):
        ran = []
        self.game.on_call["autopilot.start"] = lambda a: ran.append(a) or {"ended": "done"}
        for bad in ("600", True, None, -5, 0, [600]):
            is_error, text, _ = self.call("autopilot", {"action": "start", "options": {"timeout_s": bad}, "wait_s": 5})
            self.assertTrue(is_error, "%r was accepted: %s" % (bad, text))
            self.assertIn("timeout_s", text)
        self.assertEqual(ran, [])

    def test_a_wait_is_capped_at_ninety_seconds(self):
        self.assertEqual(mcp_server.wait_cap(600), 90)
        self.assertEqual(mcp_server.wait_cap(-5), 0)
        self.assertEqual(mcp_server.wait_cap(12), 12)

    def test_quit_reports_the_save_check_and_lets_go(self):
        self.call("status")
        stop = {"exit": {"reason": "quit-requested", "code": 0},
                "diff": {"changed": [], "added": [], "removed": [], "steam": [], "guard": [], "registry": None}}
        with mock.patch.object(launcher, "stop", return_value=stop) as stopper, \
                mock.patch.object(launcher, "failure_text",
                                  return_value="run is collected. Your saves and settings didn't change"):
            is_error, text, _ = self.call("quit")
        self.assertFalse(is_error, text)
        self.assertFalse(stopper.call_args.kwargs.get("yes", False))
        self.assertEqual(len(stopper.call_args.args), 2, "yes is never passed by position either")
        self.assertTrue(callable(stopper.call_args.kwargs.get("say")), "status would show no progress for minutes")
        self.assertIn("quit-requested", text)
        self.assertIn("didn't change", text)
        self.assertIsNone(self.server.handle)

    def test_quit_says_the_save_check_is_still_to_come(self):
        self.call("status")
        with mock.patch.object(launcher, "stop", return_value={"closing": True, "diff": None, "exit": {"reason": "quit-requested"}}):
            is_error, text, _ = self.call("quit")
        self.assertFalse(is_error, text)
        self.assertIn("not known yet", text)
        self.assertNotIn("STOP", text)

    def test_quit_on_a_steam_change_holds_and_says_whose_call_it_is(self):
        self.call("status")
        with mock.patch.object(launcher, "stop", return_value={"held": True, "paused": True, "steam_changed": ["a.xml"]}):
            is_error, text, _ = self.call("quit")
        self.assertFalse(is_error, text)
        self.assertIn("held", text.splitlines()[0])
        self.assertIn("rp stop %s --yes" % RUN, text)
        with mock.patch.object(launcher, "stop") as stopper:
            again = self.call("quit")
        self.assertTrue(again[0])
        stopper.assert_not_called()


class ClosingGameTests(HostTestCase):
    """quit and status on a game whose process outlives the stop, with the real launcher on a fake host."""

    def test_nothing_reads_as_over_while_the_game_is_still_there(self):
        before = self.new_run()
        jsonio.write_atomic(before / "stop.json", {
            "runId": before.name, "exit": {"reason": "quit-requested", "code": 0},
            "diff": {"changed": [], "added": [], "removed": [], "steam": [], "guard": [],
                     "registry": {"added": [], "changed": [], "removed": [], "deviceId": "unchanged"}}})
        server = mcp_server.Server(self.P)
        for refuses in (False, True):
            with self.subTest(refuses=refuses):
                if refuses:                                      # it ignores quit, and Windows won't end it
                    self.script.quit_exit_s = 10_000
                else:
                    self.script.close_s = launcher.CLOSE_WAIT_S + 60
                handle = self.launch()
                self.fake.table[handle.pid].closing = refuses
                server.keep(handle)
                quit_ = server.quit(wait_s=60).content[0].text
                self.fake.listener.clear()
                status = server.status().content[0].text
                for text in (quit_, status):
                    self.assertIn("run %s isn't over yet" % handle.run_id, text.splitlines()[0])
                    for wrong in ("is collected", "didn't change", "no run is live", "another program", before.name):
                        self.assertNotIn(wrong, text)
                    self.assertEqual(text.splitlines()[-1], "next: status")
                self.assertIn("still running" if refuses else "still closing", quit_)
                self.assertEqual("STOP and tell Mentalize" in quit_, refuses)
                if not refuses:
                    self.assertIn("still closing", status)
                    self.clock.advance(120)                      # the watcher collects it
                    self.assertIn("run %s ended: quit-requested" % handle.run_id, server.status().content[0].text)
                    self.script.close_s = 0
                    self.script.done, self.script.quit_at, self.script.gone_at = set(), None, None
                    self.api.quit_requested = False


class ScenarioRunTests(McpTestCase):
    def setUp(self):
        super().setUp()
        self.attach_error = "no live run"
        self.file = self.tmp / "demo.yaml"
        self.file.write_text("name: demo\nprofile: {name: demo, kind: minimal, source: Default, packages: [A-B]}\n"
                             "variants: {mod-off: {toggle: {a: off}}, mod-on: {toggle: {a: on}}}\nrun: {survivor: CommandoBody, seed: 1, stage: golemplains}\n"
                             "phases:\n  grab:\n    - tap: jump\n  throw:\n    - tap: jump\n", encoding="utf-8")
        self.argv, self.go, self.said = None, threading.Event(), threading.Event()
        self.more, self.code, self.late, self.raises = "", 0, None, None
        self.addCleanup(self.go.set)

        def main(argv, out=None, progress=None, **kw):
            self.argv = argv
            progress("starting a game for demo mod-on")
            progress("phase main (1 steps)")
            if self.late:
                progress(self.late)
            self.said.set()
            self.go.wait(60)
            if self.raises:
                raise self.raises
            out.write("1:02:03 AM result set X\n" + self.more)
            return self.code
        patcher = mock.patch.object(mcp_server.cli, "main", main)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_rounds_options_reach_the_command(self):
        self.go.set()
        _, text, _ = self.call("scenario_run", {"file": [str(self.file)] * 2, "variants": ["mod-on"], "phases": ["throw"],
                                                "times": 3, "fresh": True, "wait_s": 10})
        self.assertEqual(self.argv, ["scenario", "run", str(self.file), str(self.file), "--times", "3", "--variant", "mod-on",
                                     "--phase", "throw", "--fresh"])
        self.assertIn("result set X", text)
        self.assertNotIn("phase main", text, "the result has room for the outcome only")

    def test_a_held_run_is_said_first_however_much_there_is_to_read(self):
        self.go.set()
        self.code, self.more = 3, "1:02:04 AM one more line about a set\n" * 100
        _, text, _ = self.call("scenario_run", {"file": str(self.file), "wait_s": 10})
        self.assertIn("... cut:", text)
        self.assertTrue(text.splitlines()[1].startswith("STOP and tell Mentalize: a run is held"), text[:300])

    def test_a_command_that_failed_on_a_held_run_is_a_held_error(self):
        self.go.set()
        self.code, self.more = 3, "1:02:04 AM failed: %s\n" % launcher.held_text(RUN)
        is_error, text, _ = self.call("scenario_run", {"file": str(self.file), "wait_s": 10})
        self.assertEqual((is_error, text), (True, "held: " + launcher.held_text(RUN)))

    def test_what_changed_after_the_last_crash_settled_is_in_the_result(self):
        """The command says it on its way, and the lines about that aren't in the result."""
        self.go.set()
        self.late = "%sX ended. Changed: a" % launcher.LAST_RUN
        _, text, _ = self.call("scenario_run", {"file": str(self.file), "wait_s": 10})
        self.assertEqual(text.splitlines()[1], self.late)
        self.assertIn("result set X", text)
        self.assertNotIn("phase main", text)
        self.more = "1:02:04 AM failed: no such profile\n"
        is_error, text, _ = self.call("scenario_run", {"file": str(self.file), "wait_s": 10})
        self.assertTrue(is_error)
        self.assertIn("failed: %s" % self.late, text)
        self.assertIn("no such profile", text)
        self.raises = PermissionError(13, "Permission denied")
        is_error, text, _ = self.call("scenario_run", {"file": str(self.file), "wait_s": 10})
        self.assertTrue(is_error)
        self.assertIn("internal: %s" % self.late, text)
        self.assertIn("Permission denied", text)

    def test_one_file_is_enough(self):
        self.go.set()
        self.call("scenario_run", {"file": str(self.file), "wait_s": 10})
        self.assertEqual(self.argv, ["scenario", "run", str(self.file)])

    def test_a_wrong_name_fails_before_anything_starts(self):
        for args in ({"variants": ["mod-in"]}, {"phases": ["trow"]}):
            is_error, text, _ = self.call("scenario_run", dict(args, file=str(self.file)))
            self.assertTrue(is_error, text)
            self.assertIn("the scenario has", text)
        self.assertIsNone(self.argv)

    def test_status_says_where_a_running_scenario_is(self):
        _, first, _ = self.call("scenario_run", {"file": str(self.file), "wait_s": 0})
        self.assertTrue(self.said.wait(60))
        _, text, _ = self.call("status", {"job": "j1"})
        self.assertRegex(text, r"\d+ s: starting a game for demo mod-on\n\d+ s: phase main \(1 steps\)")
        self.go.set()


class ReviewFixTests(McpTestCase):
    def test_a_held_run_keeps_its_lease_when_the_server_closes(self):
        self.call("status")

        def stop(paths, handle, **kw):
            handle.keeper.stop(release=False)
            return {"held": True, "paused": True, "steam_changed": ["a.xml"]}
        with mock.patch.object(launcher, "stop", stop):
            self.call("quit")
        self.server.close()
        self.assertIsNotNone(self.game._live_lease())

    def test_quit_says_when_nothing_keeps_the_hold(self):
        self.call("status")
        held = {"held": True, "paused": True, "steam_changed": ["a.xml"], "unwatched": True}
        with mock.patch.object(launcher, "stop", return_value=held):
            is_error, text, _ = self.call("quit")
        self.assertFalse(is_error, text)
        self.assertIn("watcher is gone", text)
        self.assertIn("Decide now", text)

    def test_setup_gives_slow_commands_their_own_deadline(self):
        seen = {}

        def call(runner, command, args=None, timeout_s=None, **kw):
            seen[command] = timeout_s
            return {}
        with mock.patch.object(mcp_server.steps.Runner, "call", call):
            self.calls(("setup", {"command": "events.watch", "args": {"states": ["A"]}}),
                       ("setup", {"command": "state.sample", "args": {"targets": ["player"], "fields": ["hp"], "forS": 40}}),
                       ("setup", {"command": "skills.ready", "args": {"skill": "special", "wait_s": 45}}),
                       ("setup", {"command": "spawn", "args": {}}))
        self.assertEqual(seen["events.watch"], mcp_server.scenario.WATCH_S)
        self.assertEqual(seen["state.sample"], 3 * 40 + mcp_server.steps.CALL_S)
        self.assertEqual(seen["skills.ready"], 45 + mcp_server.steps.CALL_S)
        self.assertEqual(seen["spawn"], mcp_server.steps.CALL_S)

    def test_stage_set_may_take_as_long_as_the_game_gives_it(self):
        """The game waits up to 120 s for the stage, 60 s for the new body and 20 s until it can act."""
        seen = []

        def call(runner, command, args=None, timeout_s=None, **kw):
            seen.append(timeout_s)
            return {}
        with mock.patch.object(mcp_server.steps.Runner, "call", call):
            self.call("setup", {"command": "stage.set", "args": {"scene": "ancientloft"}})
            runner = steps.Runner.__new__(steps.Runner)
            runner.results = {}
            for given in ({}, {"timeout_s": 7}):
                runner._call(dict(given, command="stage.set", args={"scene": "ancientloft"}), {"id": "stage"})
            runner._call({"command": "money.set"}, {"id": "money"})
        self.assertEqual(seen, [230, 230, 7, steps.CALL_S])

    def run_start(self, **manifest):
        self.game.on_call["run.start"] = lambda a: dict({"mods": ["Some-Mod-%d-1.0.0" % i * 3 for i in range(70)]}, **manifest)
        with mock.patch.object(steps, "SETTLE_STEADY_S", 0.05):
            is_error, text, _ = self.call("run_start", {"survivor": "CommandoBody", "wait_s": 20})
        self.assertFalse(is_error, text)
        return text.splitlines()[1]

    def test_run_start_says_whether_the_player_can_act(self):
        self.assertEqual(self.run_start(ready=True), "the run started and the player can act")
        self.assertEqual(self.run_start(ready=False, notReady="no player body"),
                         "the run started, but the player can't act yet: no player body")
        self.assertEqual(self.run_start(), "the run started, but the game didn't say whether the player can act")

    def test_tools_leave_the_game_alone_while_a_launch_job_runs(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.attach_error = "no run is live"
        with mock.patch.object(launcher, "launch", lambda paths, profile, **kw: gate.wait(60) and None):
            self.call("launch", {"profile": "smoke", "reason": "slow", "wait_s": 0})
            before = len(self.attaches)
            status, observe, events = self.calls(("status", {}), ("observe", {}), ("events", {}))
        self.assertEqual(len(self.attaches), before)
        self.assertFalse(status[0], status[1])
        self.assertIn("job j1 (launch) is running", status[1])
        for is_error, text, _ in (observe, events):
            self.assertTrue(is_error)
            self.assertTrue(text.startswith("busy: job j1"), text)

    def test_a_listing_is_redacted_before_it_is_cut(self):
        self.call("status")
        self.game.push_event("chat.message", {"text": "a" * 136 + TOKEN})
        self.game.push_log({"level": "error", "source": "s", "text": "b" * 190 + TOKEN, "sig": "x"})
        for is_error, text, _ in self.calls(("events", {}), ("logs", {})):
            self.assertFalse(is_error, text)
            self.assertNotIn("kkkk", text)


    def test_redaction_that_makes_rows_longer_keeps_the_cursor_line(self):
        self.call("status")
        for i in range(300):
            self.game.push_event("zz", {})
            self.game.push_log({"level": "error", "source": "zz", "text": "t%d" % (i % 10), "sig": "x"})
        real = mcp_server.redact.text
        with mock.patch.object(mcp_server.redact, "text", lambda s, ctx: real(s, ctx).replace("zz", "<profile name>")):
            results = self.calls(("events", {}), ("logs", {}))
        for is_error, text, _ in results:
            self.assertFalse(is_error, text)
            self.assertLessEqual(len(text), mcp_server.MAX_CHARS)
            self.assertNotIn("... cut:", text)
            self.assertRegex(text, r"(?m)^showed \d+ of \d+; ask again with after=\d+$")
            shown = len(re.findall(r"(?m)^\d+ ", text))
            self.assertIn("showed %d of" % shown, text)


class CliBackedTests(McpTestCase):
    def test_check_reports_a_broken_scenario_file(self):
        f = self.tmp / "s.yaml"
        f.write_text("name: [broken", encoding="utf-8")
        is_error, text, _ = self.call("check", {"file": str(f)})
        self.assertTrue(is_error)
        self.assertRegex(text, r"^scenario: ")

    def test_check_names_a_reference_picture_that_isnt_there(self):
        f = self.tmp / "s.yaml"
        f.write_text("name: s\nprofile: {name: s, kind: minimal, source: Default}\nrun: {survivor: CommandoBody, seed: 1, stage: golemplains}\nsteps:\n"
                     "  - capture: {name: after}\nchecks:\n  all:\n"
                     "    - screen: {frame: after, matches: view.jpg, max_changed: 0.1}\n", encoding="utf-8")
        is_error, text, _ = self.call("check", {"file": str(f)})
        self.assertFalse(is_error, text)
        self.assertIn("valid: 1 variants, 1 phases, 1 checks", text)
        self.assertRegex(text, r"there is no reference picture at .*view\.jpg yet")

    def test_check_names_the_frames_a_person_has_to_judge(self):
        row = {"name": "screen: after", "kind": "screen", "status": "LOOK", "expect": "a reviewer looks at the frame",
               "evidence": ["frame C:\\lab\\after.jpg", "game time 41.3"], "data": {}}
        rs = {"set_id": "20261209-101500-s", "scenario": "s", "variants": [], "comparable": None, "held": None,
              "rows": {"default": [row], "other": [dict(row, status="PASS")]}, "verdicts": {"default": "PASS", "other": "PASS"}}
        fixtures.put(self.P.lab_root / "results" / rs["set_id"] / "results.json", json.dumps(rs).encode())
        is_error, text, _ = self.call("check", {"set_id": rs["set_id"]})
        self.assertFalse(is_error, text)
        self.assertIn("default LOOK, a person has to judge: screen: after: frame C:\\lab\\after.jpg\n", text)
        self.assertEqual(text.count("LOOK"), 1)

    def test_check_leads_with_what_broke_the_start(self):
        row = {"expect": "", "data": {}, "status": "FAIL"}
        rs = {"set_id": "20261209-101500-demo", "scenario": "demo", "verdicts": {"off": "FAIL", "on": "FAIL"}, "variants": [],
              "rows": {"off": [dict(row, name="log: the axe", kind="log", evidence=["0 matching lines"]),
                               dict(row, name="saves unchanged", kind="saves_unchanged", status="PASS", evidence=["same"])],
                       "on": [dict(row, name="log: the axe", kind="log", evidence=["0 matching lines"]),
                              dict(row, name="the mods started without errors", kind="startup_threw",
                                   evidence=["Some Mod 1.0 threw in SomePlugin.Start"])]}}
        folder = self.P.lab_root / "results" / rs["set_id"]
        folder.mkdir(parents=True)
        jsonio.write_atomic(folder / "results.json", rs)
        is_error, text, _ = self.call("check", {"set_id": rs["set_id"]})
        self.assertFalse(is_error, text)
        self.assertLess(text.index("Some Mod 1.0 threw"), text.index("the axe"))
        self.assertNotIn("saves unchanged", text, "what passed isn't listed")

    def test_check_needs_a_file_or_a_set(self):
        is_error, text, _ = self.call("check")
        self.assertTrue(is_error)
        self.assertRegex(text, r"^invalid_request: ")

    def test_report_of_a_missing_set_fails_cleanly(self):
        is_error, text, _ = self.call("report", {"set_id": "20261209-000000-none"})
        self.assertTrue(is_error)
        self.assertRegex(text, r"^failed: ")

    def test_a_value_that_starts_with_a_dash_is_refused_and_nothing_reaches_stdout(self):
        # stdout is the MCP channel: argparse's help or usage text on it would break the session.
        requests = (("report", {"set_id": "-h"}), ("report", {"set_id": "20261209-000000-none", "title": "--help"}),
                    ("profile_toggle", {"name": "-h", "file": "plugins/X/X.dll", "on": True}),
                    ("profile_toggle", {"name": "smoke", "file": "--on", "on": False}),
                    ("profile_create", {"name": "x", "packages": ["--replace"]}),
                    ("profile_create", {"name": "x", "sideloads": ["-h"]}))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(mcp_server.cli.profiles, "toggle") as toggle, \
                mock.patch.object(mcp_server.cli.profiles, "create") as create, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            results = self.calls(*requests)
        for (name, args), (is_error, text, _) in zip(requests, results):
            self.assertTrue(is_error, (name, args, text))
            self.assertRegex(text, r"^invalid_request: .*dash", (name, args))
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))
        toggle.assert_not_called()
        create.assert_not_called()

    def test_overlapping_cli_calls_leave_the_process_streams_alone(self):
        # A background job's command and a direct one can overlap and end in either order.
        entered = {"first": threading.Event(), "second": threading.Event()}
        go = {"first": threading.Event(), "second": threading.Event()}

        def main(argv, **kwargs):
            entered[argv[0]].set()
            go[argv[0]].wait(60)
            return 0
        before = (sys.stdout, sys.stderr)
        with mock.patch.object(mcp_server.cli, "main", main):
            threads = [threading.Thread(target=self.server.cli, args=([name],)) for name in ("first", "second")]
            for name, thread in zip(("first", "second"), threads):
                thread.start()
                self.assertTrue(entered[name].wait(60))
            for name, thread in zip(("first", "second"), threads):      # the first to start is the first to end
                go[name].set()
                thread.join(60)
        self.assertEqual((sys.stdout, sys.stderr), before)

    def test_arguments_argparse_refuses_print_nothing(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(mcp_server.ToolFail) as raised:
                self.server.cli(["nosuchcommand"])
        self.assertEqual(raised.exception.kind, "invalid_request")
        self.assertEqual((out.getvalue(), err.getvalue()), ("", ""))

    def test_profile_toggle_goes_through_the_profile_code(self):
        with mock.patch.object(mcp_server.cli.profiles, "toggle") as toggle:
            is_error, text, _ = self.call("profile_toggle", {"name": "smoke", "file": "plugins/X/X.dll", "on": False})
        self.assertFalse(is_error, text)
        self.assertEqual(toggle.call_args.args[1:], ("smoke", "plugins/X/X.dll", False))
        self.assertIn("off", text)


class StdioTests(unittest.TestCase):
    def test_status_through_a_fresh_stdio_session(self):
        """From a temp folder, with -I: proves the entry script finds its own package."""
        tmp = Path(tempfile.mkdtemp(prefix="rp-mcp-stdio-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        fixtures.make_world(tmp)
        env = dict(os.environ)
        env.update({k: str(v) for k, v in fixtures.world_env(tmp).items()})
        entry = Path(__file__).resolve().parents[1] / "rp_mcp.py"
        params = StdioServerParameters(command=sys.executable, args=["-B", "-I", str(entry)], env=env, cwd=str(tmp))

        async def go():
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    names = [t.name for t in (await session.list_tools()).tools]
                    r = await session.call_tool("status", {})
                    return names, bool(r.isError), r.content[0].text
        names, is_error, text = anyio.run(go)
        self.assertEqual(sorted(names), sorted(NAMES))
        self.assertFalse(is_error, text)
        self.assertIn("no run is live", text.splitlines()[0])
        self.assertRegex(text.splitlines()[-1], r"^next: ")
        json.dumps(text)


if __name__ == "__main__":
    unittest.main()
