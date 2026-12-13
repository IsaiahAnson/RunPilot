"""The bridge's API client and lease keeper, against the fake game (PROTOCOL sections 2-4 and 9)."""

import json
import re
import select
import shutil
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from unittest import mock

from runpilot import client
from tests import fake_game, fake_host

TOKEN = "t0k3n-" + "a" * 32


class ClientTestCase(unittest.TestCase):
    def setUp(self, **kw):
        self.limits = fake_game.patient(self)
        self.fake = self.make_fake(**kw)
        self.c = client.Client(self.fake.port, TOKEN)

    def make_fake(self, **kw):
        fake = fake_game.FakeGame(TOKEN, **kw)
        self.addCleanup(fake.stop)
        return fake

    def lease(self):
        return self.c.lease("acquire")["lease"]["id"]

    def calls_to(self, prefix):
        return [c for c in self.fake.calls if c["path"].startswith(prefix)]

    def raises(self, fn, kind, status):
        with self.assertRaises(client.RunPilotError) as cm:
            fn()
        self.assertEqual((cm.exception.kind, cm.exception.status), (kind, status))
        return cm.exception


class CallTests(ClientTestCase):
    def test_call_200_result(self):
        self.fake.on_call["game.status"] = lambda args: {"scene": "title", "args": args}
        self.assertEqual(self.c.call("game.status"), {"scene": "title", "args": {}})
        self.assertEqual(self.calls_to("/v1/call")[0]["body"],
                         {"command": "game.status", "args": {}, "timeoutMs": 30000, "waitMs": 20000,
                          "requestId": mock.ANY})
        self.assertEqual(self.c.call("game.status", {"x": 1}, timeout_ms=5000, wait_ms=1000)["args"], {"x": 1})
        self.assertEqual(self.calls_to("/v1/call")[1]["body"]["timeoutMs"], 5000)

    def test_call_202_follows_job(self):
        L = self.lease()
        self.fake.on_call["autopilot.start"] = lambda args: ("job", ["running", "running", "done"], {"kills": 3})
        self.assertEqual(self.c.call("autopilot.start", {}, lease_id=L), {"kills": 3})
        self.assertEqual(len(self.calls_to("/v1/jobs/")), 3)
        self.fake.on_call["act"] = lambda args: ("job", ["running", "failed"], None)
        self.raises(lambda: self.c.call("act", {"steps": []}, lease_id=L), "internal", 500)
        self.fake.on_call["state.sample"] = lambda args: ("job", ["running"], None)          # never ends
        t0 = time.monotonic()
        e = self.raises(lambda: self.c.call("state.sample", {}, wait_ms=100, overall_s=0.2), "timeout", None)
        self.assertLess(time.monotonic() - t0, 30)
        self.assertEqual(e.data["jobId"], "j3")

    def test_call_no_follow_returns_job_id(self):
        L = self.lease()
        self.fake.on_call["autopilot.start"] = lambda args: ("job", ["running", "done"], {"summary": "ok"})
        self.assertEqual(self.c.call("autopilot.start", {}, lease_id=L, follow=False), {"jobId": "j1"})
        self.assertEqual(self.calls_to("/v1/jobs/"), [])
        self.assertEqual(self.c.job("j1", wait_ms=0)["job"]["state"], "running")
        self.assertEqual(self.c.job("j1")["result"], {"summary": "ok"})
        self.assertEqual(self.calls_to("/v1/jobs/")[0]["query"]["waitMs"], "0")
        self.assertEqual(self.c.cancel("j1", L), {"cancelled": "j1"})
        self.raises(lambda: self.c.job("j1"), "cancelled", 200)
        self.raises(lambda: self.c.job("j99"), "not_found", 404)
        self.raises(lambda: self.c.cancel("j1", None), "conflict", 409)

    def test_error_envelope_raises_kind(self):
        L = self.lease()

        def refuse(args):
            raise fake_game.GameError("precondition_failed", 412, "no title screen", True, {"stage": "run"})

        self.fake.on_call["run.start"] = refuse
        with self.assertRaises(client.RunPilotError) as cm:
            self.c.call("run.start", {"survivor": "X"}, lease_id=L)
        e = cm.exception
        self.assertEqual((e.kind, e.status, e.message, e.retryable, e.data),
                         ("precondition_failed", 412, "no title screen", True, {"stage": "run"}))

    def test_mutation_without_lease_is_409(self):
        ran = []
        self.fake.on_call["money.set"] = lambda args: ran.append(args) or {"money": args["amount"]}
        for lease_id in (None, "L99"):
            with self.subTest(lease_id=lease_id):
                self.raises(lambda: self.c.call("money.set", {"amount": 5}, lease_id=lease_id), "conflict", 409)
        self.assertEqual(ran, [])
        self.assertEqual(self.c.call("money.set", {"amount": 5}, lease_id=self.lease()), {"money": 5})
        self.fake.on_call["state.get"] = lambda args: {"player": {}}
        self.assertEqual(self.c.call("state.get"), {"player": {}})          # read only: no lease needed

    def test_quit_is_202_with_lease(self):
        self.raises(lambda: self.c.quit(None), "conflict", 409)
        self.assertFalse(self.fake.quit_requested)
        self.assertEqual(self.c.quit(self.lease()), {})
        self.assertTrue(self.fake.quit_requested)
        self.assertEqual(self.calls_to("/v1/quit")[-1]["status"], 202)

    def test_unknown_command_is_not_found(self):
        self.raises(lambda: self.c.call("no.such.command"), "not_found", 404)
        self.assertEqual(self.calls_to("/v1/call")[-1]["body"]["command"], "no.such.command")

    def test_unauthorized_on_bad_token(self):
        bad = client.Client(self.fake.port, "wrong-token")
        for name, fn in (("hello", bad.hello), ("health", bad.health), ("call", lambda: bad.call("game.status")),
                         ("capture", bad.capture), ("events", bad.events)):
            with self.subTest(name=name):
                self.raises(fn, "unauthorized", 401)
        self.assertEqual(self.c.hello()["protocol"], 1)
        self.assertEqual(self.c.health()["frame"], 100)

    def test_unreachable_is_unavailable(self):
        with socket.socket() as held:             # nobody listens on its port, and no other program can take it
            held.bind(("127.0.0.1", 0))
            e = self.raises(client.Client(held.getsockname()[1], TOKEN).hello, "unavailable", None)
        self.assertTrue(e.retryable)


class StartTests(ClientTestCase):
    def test_start_gives_the_jobs_id_whether_it_is_over_or_not(self):
        self.fake.on_call["state.wait"] = lambda args: ("job", ["running", "done"], {"met": True})
        self.assertEqual(self.c.start("state.wait", {"for_s": 1}), "j1")
        self.fake.on_call["state.get"] = lambda args: {}
        self.assertEqual(self.c.start("state.get"), "j2")
        self.assertEqual([c["body"]["waitMs"] for c in self.fake.calls if c["path"] == "/v1/call"], [0, 0])


class CallLogTests(ClientTestCase):
    """calls.jsonl: what was asked of the game, by whom, and how it went."""

    def setUp(self):
        super().setUp()
        self.folder = Path(tempfile.mkdtemp(prefix="rp-calls-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.path = self.folder / "calls.jsonl"
        self.c = client.Client(self.fake.port, TOKEN, log=client.CallLog(self.path))
        self.fake.on_call["state.get"] = lambda args: {"player": {}}

    def lines(self):
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]

    def short(self):
        """Every line without what differs each time."""
        return [{k: v for k, v in line.items() if k not in ("wall", "ms", "by")} for line in self.lines()]

    def test_each_call_is_one_line(self):
        self.fake.on_call["config.set"] = self.refuse
        self.c.call("state.get", {"sections": ["player"], "detail": "brief"})
        self.c.who = "demo/mod-on/throw/3"
        with self.assertRaises(client.RunPilotError):
            self.c.call("config.set", {"plugin": "com.Some.Mod", "key": "Secret Key", "value": "hunter2"}, lease_id=self.lease())
        one, two = self.lines()
        self.assertEqual((one["command"], one["args"], one["ok"], one["by"]), ("state.get", ["sections", "detail"], True, "rp"))
        self.assertEqual((two["command"], two["args"], two["error"], two["by"]),
                         ("config.set", ["plugin", "key", "value"], "precondition_failed", "demo/mod-on/throw/3"))
        self.assertNotIn("ok", two)
        for line in (one, two):
            self.assertLess(abs(datetime.now().astimezone() - datetime.fromisoformat(line["wall"])).total_seconds(), 30)
            self.assertIsInstance(line["ms"], int)
        text = self.path.read_text(encoding="utf-8")
        for kept_out in (TOKEN, "hunter2", "Secret", "com.Some.Mod", "brief", "no title"):
            self.assertNotIn(kept_out, text)

    def refuse(self, args):
        raise fake_game.GameError("precondition_failed", 412, "no title screen", True)

    def test_what_is_not_spelled_like_a_name_is_not_written(self):
        """A person can type anything as a command, a path or a token too."""
        for command, args in (("C:/Users/Fakeuser/x", {"Fake User": 1, "ok_1": 2}), (TOKEN, {TOKEN: 1}), ("", {}),
                              ("state.get; rm", {"a.b": 1})):
            with self.assertRaises(client.RunPilotError):
                self.c.call(command, args)
        self.assertEqual([(line["command"], line["args"]) for line in self.lines()],
                         [("?", ["?", "ok_1"]), ("?", ["?"]), ("?", []), ("?", ["?"])])
        line, _ = client.CallLog().begin(7, ["ok_1", 7, None], "rp")
        self.assertEqual((line["command"], line["args"]), ("?", ["ok_1", "?", "?"]), "and what isn't text costs no call")

    def test_a_job_is_one_line_once_it_is_over(self):
        self.fake.on_call["state.sample"] = lambda args: ("job", ["running", "running", "done"], {"points": 3})
        self.fake.job_poll_ms = 60
        self.c.call("state.sample", {"forS": 1})
        self.assertEqual(self.short(), [{"command": "state.sample", "args": ["forS"], "ok": True}])
        self.assertGreaterEqual(self.lines()[0]["ms"], 100)
        self.c.call("state.sample", {}, follow=False)
        self.c.job("j2")
        self.assertEqual(len(self.lines()), 1, "it still runs")
        self.c.job("j2")
        self.c.job("j2")
        self.c.job("j2")
        self.assertEqual(self.short()[1:], [{"command": "state.sample", "args": [], "ok": True}])
        self.assertGreaterEqual(self.lines()[1]["ms"], 100)
        self.fake.on_call["state.sample"] = lambda args: ("job", ["timeout"], None)
        self.c.call("state.sample", {}, follow=False)
        self.raises(lambda: self.c.job("j9"), "not_found", 404)
        self.raises(lambda: self.c.job("j3"), "timeout", 504)
        self.assertEqual(self.short()[2:], [{"command": "state.sample", "args": [], "error": "timeout"}])

    def test_a_question_about_a_job_without_an_answer_is_not_its_end(self):
        self.fake.on_call["state.sample"] = lambda args: ("job", ["running", "done"], {"points": 3})
        self.c.call("state.sample", {}, follow=False)
        with mock.patch.object(self.c, "_get", side_effect=client.RunPilotError("unavailable", None, "", True)), \
                self.assertRaises(client.RunPilotError):
            self.c.job("j1")
        self.assertEqual(self.lines(), [], "the job goes on")
        for _ in range(2):
            self.c.job("j1")
        self.assertEqual(self.short(), [{"command": "state.sample", "args": [], "ok": True}])

    def test_a_call_refused_for_good_is_written_at_once(self):
        """Only one that may be sent again waits for that."""
        def refuse(args):
            raise fake_game.GameError("invalid_args", 400, "no such section")
        self.fake.on_call["state.get"] = refuse
        self.raises(lambda: self.c.call("state.get", {}, request_id="r1"), "invalid_args", 400)
        self.assertEqual(self.short(), [{"command": "state.get", "args": [], "error": "invalid_args"}])

    def test_a_job_nobody_waited_for_says_which_one(self):
        self.fake.on_call["state.sample"] = lambda args: ("job", ["running"], None)
        self.c.call("state.sample", {}, follow=False)
        self.raises(lambda: self.c.call("state.sample", {}, wait_ms=50, overall_s=0.1), "timeout", None)
        self.assertEqual(self.short(), [{"command": "state.sample", "args": [], "error": "timeout"}])
        self.c = None                                     # whoever could have asked for the job is gone
        self.assertEqual(self.short()[1:], [{"command": "state.sample", "args": [], "job": "j1"}])

    def test_a_call_sent_again_is_one_line(self):
        self.fake.empty_200 = 2
        for _ in range(2):
            self.raises(lambda: self.c.call("state.get", {}, request_id="r1"), "unavailable", 200)
        self.assertEqual(self.lines(), [], "it may be sent again")
        self.c.call("state.get", {}, request_id="r1")
        self.assertEqual(self.short(), [{"command": "state.get", "args": [], "tries": 3, "ok": True}])
        self.fake.empty_200 = 2
        self.raises(lambda: self.c.call("state.get", {}), "unavailable", 200)
        self.raises(lambda: self.c.call("state.get", {}, request_id="r2"), "unavailable", 200)
        self.assertEqual(self.short()[1:], [{"command": "state.get", "args": [], "error": "unavailable"}])
        self.c = None                                     # it never was
        self.assertEqual(self.short()[2:], [{"command": "state.get", "args": [], "error": "unavailable"}])

    def test_a_call_sent_again_with_the_lease_is_one_line(self):
        self.fake.on_call["money.set"] = lambda args: {}
        with self.assertRaises(client.RunPilotError) as cm:
            self.c.call("money.set", {"amount": 5}, request_id="r1")
        self.assertIs(cm.exception.data["needsLease"], True)
        lease = self.c.lease("acquire")["lease"]["id"]
        self.c.call("money.set", {"amount": 5}, request_id="r1", lease_id=lease)
        self.assertEqual(self.short(), [{"command": "money.set", "args": ["amount"], "ok": True, "tries": 2}])

    def test_a_call_that_was_interrupted_is_logged_too(self):
        with mock.patch.object(self.c, "_post", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.c.call("state.get", {}, request_id="r1")
        self.assertEqual(self.short(), [{"command": "state.get", "args": [], "error": "KeyboardInterrupt"}])

    def test_a_log_that_cannot_be_written_fails_no_call(self):
        self.path.mkdir()
        self.assertEqual(self.c.call("state.get"), {"player": {}})
        shutil.rmtree(self.folder)
        self.assertEqual(self.c.call("state.get"), {"player": {}})
        self.assertFalse(self.folder.exists())


class StreamTests(ClientTestCase):
    def test_events_longpoll_cursor(self):
        self.fake.push_event("stage.start", {"scene": "golemplains"})
        self.fake.push_event("character.death", {"victim": "Beetle"})
        events, nxt, dropped = self.c.events()
        self.assertEqual(([e["kind"] for e in events], nxt, dropped), (["stage.start", "character.death"], 2, 0))
        timer = threading.Timer(0.3, self.fake.push_event, ("item.pickup", {"item": "Syringe"}))
        timer.start()
        self.addCleanup(timer.cancel)
        t0 = time.monotonic()
        events, nxt, _ = self.c.events(after=nxt, wait_ms=20000)
        self.assertLess(time.monotonic() - t0, 15)
        self.assertEqual(([e["kind"] for e in events], nxt), (["item.pickup"], 3))
        t0 = time.monotonic()
        self.assertEqual(self.c.events(after=nxt, wait_ms=200), ([], 3, 0))
        self.assertGreaterEqual(time.monotonic() - t0, 0.15)
        self.assertEqual([e["seq"] for e in self.c.events(kinds=["item.pickup", "stage.start"])[0]], [1, 3])
        self.assertEqual(self.c.events(limit=1)[1], 1)
        self.fake.event_ring = 2
        self.fake.push_event("run.end")
        events, nxt, dropped = self.c.events()
        self.assertEqual(([e["seq"] for e in events], nxt, dropped), ([3, 4], 4, 2))

    def test_logs_filters_and_summary(self):
        for rec in ({"level": "info", "text": "loaded", "sig": "11111111"},
                    {"level": "error", "text": "NullReferenceException", "plugin": "com.x.mod", "sig": "9f2c1a07",
                     "stack": "X.Y.Z()"},
                    {"level": "error", "text": "NullReferenceException", "plugin": "com.x.mod", "sig": "9f2c1a07"},
                    {"level": "warning", "text": "slow", "plugin": "com.y.mod", "sig": "22222222"}):
            self.fake.push_log(rec)
        logs, nxt, dropped, summary = self.c.logs()
        self.assertEqual(([r["seq"] for r in logs], nxt, dropped), ([1, 2, 3, 4], 4, 0))
        self.assertEqual(logs[1]["stack"], "X.Y.Z()")
        self.assertEqual([r["seq"] for r in self.c.logs(min="error")[0]], [2, 3])
        self.assertEqual([r["seq"] for r in self.c.logs(min="warning")[0]], [2, 3, 4])
        self.assertEqual([r["seq"] for r in self.c.logs(after=2, sig="9f2c1a07")[0]], [3])
        self.assertEqual([r["seq"] for r in self.c.logs(plugin="com.y.mod")[0]], [4])
        self.assertEqual(summary["counts"], {"info": 1, "error": 2, "warning": 1})
        self.assertEqual((summary["bySig"][0]["sig"], summary["bySig"][0]["count"]), ("9f2c1a07", 2))
        self.assertEqual(self.calls_to("/v1/logs")[1]["query"]["min"], "error")

    def test_capture_bytes(self):
        self.fake.capture_bytes = b"\xff\xd8 a frame \xff\xd9"
        self.assertEqual(self.c.capture(), b"\xff\xd8 a frame \xff\xd9")
        self.assertEqual(self.c.capture(size="s", q=50, hud=True), b"\xff\xd8 a frame \xff\xd9")
        self.assertEqual([c["query"] for c in self.calls_to("/v1/capture")],
                         [{"size": "m", "q": "80", "hud": "0"}, {"size": "s", "q": "50", "hud": "1"}])
        self.raises(lambda: self.c.capture(size="xl"), "invalid_request", 400)

    def test_capture_frame_reads_the_headers(self):
        self.fake.capture_bytes = b"jpeg"
        cap = self.c.capture_frame()
        self.assertEqual((cap.data, cap.frame, cap.game_time, cap.path), (b"jpeg", 100, 41.3, "sync"))
        self.assertEqual((cap.brightness, cap.fade, cap.main_ms), (117.26, 0.0, 6.3))

    def test_the_fake_answers_with_the_games_headers(self):
        source = (Path(__file__).resolve().parents[2] / "plugin" / "RunPilot.Core" / "CaptureArgs.cs").read_text(
            encoding="utf-8")
        self.assertEqual(re.findall(r'Header\("(X-[\w-]+)"', source), list(fake_game.CAPTURE_HEADERS))
        self.assertEqual(re.findall(r'\br\["(\w+)"\] = ', source), list(fake_game.CAPTURE_SAVED), "capture.save's answer")

    def test_capture_frame_without_headers_gives_none(self):
        self.fake.capture_headers = {"X-Frame": "soon"}
        cap = self.c.capture_frame()
        self.assertEqual((cap.frame, cap.game_time, cap.path, cap.brightness, cap.fade, cap.main_ms), (None,) * 6)
        self.assertEqual(cap.data, self.fake.capture_bytes)

    def test_capture_times_out_unavailable(self):
        self.fake.capture_delay_s = 60
        fake_game.patient(self, 0)                   # here the limit has to pass
        t0 = time.monotonic()
        e = self.raises(lambda: self.c.capture(timeout_s=0.5), "unavailable", 503)
        self.assertLess(time.monotonic() - t0, 30)
        self.assertTrue(e.retryable)

    def test_a_fake_game_that_gets_its_turn_late_fails_no_test(self):
        self.fake.capture_delay_s = 0.5
        self.assertEqual(self.c.capture(timeout_s=0.1), self.fake.capture_bytes)
        self.assertEqual(self.limits, [0.1])

    def test_no_browser_headers_sent(self):
        L = self.lease()
        self.fake.on_call["game.status"] = lambda args: {}
        self.c.hello(), self.c.health(), self.c.commands(), self.c.call("game.status"), self.c.events()
        self.c.logs(), self.c.capture(), self.c.quit(L)
        self.assertEqual(len(self.fake.calls), 9)
        for rec in self.fake.calls:
            headers = {k.lower(): v for k, v in rec["headers"].items()}
            with self.subTest(path=rec["path"]):
                self.assertEqual(headers["host"], "127.0.0.1:%d" % self.fake.port)
                self.assertEqual(headers["authorization"], "Bearer " + TOKEN)
                self.assertNotIn("origin", headers)
                self.assertEqual([k for k in headers if k.startswith("sec-fetch-")], [])
                if rec["method"] == "POST":
                    self.assertTrue(headers["content-type"].startswith("application/json"))
                self.assertLess(rec["status"], 300)

    def raw(self, method, path, headers=None, body=None, token=TOKEN, host=None):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.fake.port, path), data=body, method=method)
        req.add_header("Host", host or "127.0.0.1:%d" % self.fake.port)
        if token:
            req.add_header("Authorization", "Bearer " + token)
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=60) as r:
                return r.status, json.loads(r.read()), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read()), e.headers

    def test_fake_enforces_transport_rules(self):
        port = self.fake.port
        as_json = {"Content-Type": "application/json"}
        cases = (("GET", "/v1/hello", {"host": "localhost:%d" % port}, 400, "invalid_request"),
                 ("GET", "/v1/hello", {"headers": {"Origin": "http://example.com"}}, 403, "forbidden"),
                 ("GET", "/v1/hello", {"headers": {"Sec-Fetch-Site": "cross-site"}}, 403, "forbidden"),
                 ("GET", "/v1/hello", {"token": "wrong"}, 401, "unauthorized"),
                 ("GET", "/v1/nope", {}, 404, "not_found"),
                 ("POST", "/v1/hello", {"headers": as_json, "body": b"{}"}, 405, "method_not_allowed"),
                 ("OPTIONS", "/v1/hello", {}, 405, "method_not_allowed"),
                 ("POST", "/v1/call", {"headers": {"Content-Type": "text/plain"}, "body": b"{}"}, 415,
                  "unsupported_media"),
                 ("POST", "/v1/call", {"headers": as_json, "body": b"{"}, 400, "invalid_request"),
                 ("POST", "/v1/call", {"headers": as_json, "body": b" " * (1_048_577)}, 413, "too_large"))
        for method, path, kw, status, kind in cases:
            with self.subTest(method=method, path=path, kind=kind):
                got, env, headers = self.raw(method, path, **kw)
                self.assertEqual((got, env["ok"], env["error"]["kind"]), (status, False, kind))
                self.assertEqual((headers["Cache-Control"], headers["X-Content-Type-Options"]), ("no-store", "nosniff"))
        self.assertEqual(self.raw("GET", "/v1/hello")[0], 200)
        self.assertEqual(len(self.fake.calls), len(cases) + 1)      # refused requests are recorded too
        self.fake.health["stalled"] = True                           # a hang: main-thread endpoints refuse, quit still works
        self.fake.on_call["game.status"] = lambda args: {}
        e = self.raises(lambda: self.c.call("game.status"), "unavailable", 503)
        self.assertTrue(e.retryable)
        self.raises(self.c.capture, "unavailable", 503)
        self.assertEqual(self.c.quit(self.lease()), {})


class LeaseTests(ClientTestCase):
    def renewals(self, fake):
        """The bodies of the renewals fake has answered."""
        return [c["body"] for c in list(fake.calls) if c["path"] == "/v1/lease" and c["status"]
                and c["body"]["op"] == "renew"]

    def wait_for_renewals(self, fake, more):
        """Waits until fake has answered so many more renewals. All but the first of them began after this call."""
        want, until = len(self.renewals(fake)) + more, time.monotonic() + 60
        while len(self.renewals(fake)) < want:
            self.assertLess(time.monotonic(), until, "nobody renews the lease")
            time.sleep(0.005)

    def test_lease_keeper_renews_and_releases(self):
        keeper = client.LeaseKeeper(self.c, "rp", period_s=0.05)
        with mock.patch.object(keeper._stop, "wait", wraps=keeper._stop.wait) as waits:
            lease_id = keeper.start()
            self.assertEqual(keeper.lease_id, lease_id)
            self.wait_for_renewals(self.fake, 3)
            self.assertEqual({call.args for call in waits.call_args_list}, {(0.05,)})      # its period, every time
        self.assertEqual({(b["owner"], b["leaseId"]) for b in self.renewals(self.fake)}, {("rp", lease_id)})
        keeper.stop()
        self.assertEqual(self.calls_to("/v1/lease")[-1]["body"], {"op": "release", "owner": "rp", "leaseId": lease_id})
        count = len(self.calls_to("/v1/lease"))
        time.sleep(0.5)
        self.assertEqual(len(self.calls_to("/v1/lease")), count)      # nothing renews after stop
        self.assertIsNone(keeper.error)
        held = client.LeaseKeeper(self.c, "rp", period_s=0.2)
        held_id = held.start()
        held.stop(release=False)
        self.assertEqual([c["body"]["op"] for c in self.calls_to("/v1/lease") if c["body"].get("leaseId") == held_id
                          and c["body"]["op"] == "release"], [])
        self.raises(lambda: self.c.lease("acquire"), "conflict", 409)  # the held lease is still live

    def test_lapsed_lease_can_be_taken_over(self):
        clock = fake_host.fake_time(self, client)                # 300 ms pass only where somebody waits for them
        fake = self.make_fake(lease_ttl_ms=300, clock=clock)
        c = client.Client(fake.port, TOKEN)
        a = client.LeaseKeeper(c, "rp", period_s=60)
        a.start()
        a.stop(release=False)                    # its holder died: the lease lapses 300 ms after the last renew
        b = client.LeaseKeeper(c, "mcp", period_s=0.01)
        self.addCleanup(b.stop)
        self.raises(lambda: b.start(wait_s=0), "conflict", 409)
        t0 = clock.monotonic()
        b_id = b.start(wait_s=2)
        self.assertLess(clock.monotonic() - t0, 1.5)
        self.assertNotEqual(b_id, a.lease_id)
        d = client.LeaseKeeper(c, "cli", period_s=60)
        t0 = clock.monotonic()
        renewing = lambda: self.wait_for_renewals(fake, 2)        # b gets to renew after each 250 ms of d's wait
        clock.add(renewing)
        self.raises(lambda: d.start(wait_s=1), "conflict", 409)   # b renews, so its lease never lapses
        self.assertGreaterEqual(clock.monotonic() - t0, 0.9)
        self.assertIsNone(b.error)
        self.assertEqual(clock.errors, [])
        clock.remove(renewing)
        b.stop()
        self.assertTrue(d.start(wait_s=1))
        d.stop()

    def until(self, what, seconds=5):
        deadline = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), deadline, "it never came to that")
            time.sleep(0.01)

    def test_a_keeper_takes_its_lapsed_lease_again_once_it_is_free(self):
        keeper = client.LeaseKeeper(self.c, "mcp", period_s=0.05)
        first = keeper.start()
        self.assertTrue(keeper.live())
        other = self.fake.lapse(to="rp")                             # the PC was busy, and somebody else was faster
        self.until(lambda: not keeper.live())
        time.sleep(0.2)
        self.assertEqual(self.fake._live_lease()["id"], other, "a lease somebody has is left alone")
        self.c.lease("release", "rp", other)
        self.until(keeper.live)
        self.assertNotIn(keeper.lease_id, (first, other))
        self.assertEqual((self.fake._live_lease()["id"], keeper.error), (keeper.lease_id, None))
        keeper.stop()
        self.assertEqual((self.fake._live_lease(), keeper.live()), (None, False))

    def answering(self, answer):
        """A keeper whose renewals get this answer, and the list of what it asks for."""
        keeper, asked, real = client.LeaseKeeper(self.c, "rp", period_s=0.05), [], self.c.lease

        def lease(op, owner, lease_id=None):
            asked.append(op)
            return answer(lambda: real(op, owner, lease_id)) if op == "renew" else real(op, owner, lease_id)
        self.assertFalse(keeper.live(), "nothing is asked for yet")
        keeper.start()
        patcher = mock.patch.object(self.c, "lease", lease)
        patcher.start()
        self.addCleanup(patcher.stop)
        return keeper, asked

    def test_a_renewal_without_an_answer_is_tried_again(self):
        """The game's listener restarts, or a frame takes long. The lease lives on meanwhile, and nobody takes another."""
        down = [client.RunPilotError("unavailable", None, "", True)]

        def answer(ask):
            if down:
                raise down[0]
            return ask()
        keeper, asked = self.answering(answer)
        self.until(lambda: len(asked) > 3)
        self.assertEqual((set(asked), keeper.live(), keeper.error), ({"renew"}, True, down[0]))
        down.clear()
        self.until(lambda: keeper.error is None)
        keeper.stop()

    def test_a_refusal_that_stays_ends_the_renewing(self):
        def answer(ask):
            raise client.RunPilotError("unauthorized", 401, "no token")
        keeper, asked = self.answering(answer)
        self.until(lambda: asked)
        time.sleep(0.3)
        self.assertEqual((asked, keeper.error.kind), (["renew"], "unauthorized"))
        keeper.stop()

    def test_a_keeper_that_stops_during_a_renewal_leaves_no_lease(self):
        """The renewal would find the lease gone, take a new one, and nobody would give that back."""
        going, go = threading.Event(), threading.Event()

        def answer(ask):
            going.set()
            go.wait(5)
            return ask()
        keeper, asked = self.answering(answer)
        self.assertTrue(going.wait(5))
        threading.Timer(0.3, go.set).start()
        keeper.stop()
        time.sleep(0.5)
        self.assertEqual((self.fake._live_lease(), asked), (None, ["renew", "release"]))

    def test_a_keeper_takes_nothing_again_where_it_may_not(self):
        keeper = client.LeaseKeeper(self.c, "rp", period_s=0.05, may_take=lambda: False)
        keeper.start()
        self.fake.lapse()
        self.until(lambda: not keeper.live())
        time.sleep(0.2)
        self.assertIsNone(self.fake._live_lease())
        keeper.stop()


class FakeTimeTests(ClientTestCase):
    """A fake game on a fake clock: a wait costs no real time, and what is due meanwhile happens."""

    def setUp(self):
        self.clock = fake_host.FakeClock()
        super().setUp(clock=self.clock)
        self.t0, self.real = self.clock.monotonic(), time.monotonic()

    def passed(self):
        return self.clock.monotonic() - self.t0

    def test_a_long_poll_moves_the_time_on_instead_of_waiting(self):
        self.assertEqual(self.c.events(wait_ms=20000)[0], [])
        self.assertAlmostEqual(self.passed(), 20, delta=0.1)
        self.assertLess(time.monotonic() - self.real, 15)

    def test_a_long_poll_ends_when_an_event_comes_due(self):
        self.clock.after(0.4, lambda: self.fake.push_event("item.pickup"))
        self.assertEqual([e["kind"] for e in self.c.events(wait_ms=20000)[0]], ["item.pickup"])
        self.assertAlmostEqual(self.passed(), 0.5, delta=0.1)          # the clock steps in quarters of a second
        self.clock.sleep(1)
        self.assertEqual(len(self.c.events()[0]), 1, "it comes due once")

    def test_what_comes_due_may_ask_the_game_itself(self):
        self.clock.after(0.4, lambda: self.fake.push_event("frame", self.c.health()))
        self.assertEqual(self.c.events(wait_ms=20000)[0][0]["data"]["frame"], 100)

    def test_every_request_takes_a_moment(self):
        """Or a bridge that asks for the last half millisecond of its wait, as 0 ms, would ask for ever."""
        self.c.events(wait_ms=0)
        self.assertGreater(self.passed(), 0)

    def test_a_running_job_and_a_slow_capture_take_the_clocks_time(self):
        self.fake.on_call["act"] = lambda args: ("job", ["running", "done"], {"steps": 1})
        self.fake.job_poll_ms, self.fake.capture_delay_s = 4000, 30
        self.assertEqual(self.c.call("act", lease_id=self.lease()), {"steps": 1})
        self.assertAlmostEqual(self.passed(), 4, delta=0.1)
        self.c.capture()
        self.assertAlmostEqual(self.passed(), 34, delta=0.1)
        self.assertLess(time.monotonic() - self.real, 15)


class FakeGameTests(unittest.TestCase):
    """The fake reads a request's body before it answers, as the game's listener does. http.client sends the
    headers and the body separately; a fake that answered and closed on the headers alone reset the connection
    under the body, and the client got WinError 10053 instead of the answer. That made the stall tests fail now
    and then."""

    def answer_to_a_slow_body(self, setup, headers=""):
        import socket
        game = fake_game.FakeGame(TOKEN)
        self.addCleanup(game.stop)
        setup(game)
        body = json.dumps({"command": "state.get", "args": {"pad": "x" * 20000}}).encode("utf-8")
        head = ("POST /v1/call HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nContent-Type: application/json\r\n%s"
                "Content-Length: %d\r\n\r\n" % (game.port, headers, len(body))).encode("ascii")
        with socket.create_connection(("127.0.0.1", game.port), timeout=60) as sock:
            sock.sendall(head)
            self.assertEqual(select.select([sock], [], [], 0.2)[0], [], "it answered the headers alone")
            sock.sendall(body)
            got = b""
            while True:
                part = sock.recv(65536)
                if not part:
                    break
                got += part
        record = [c for c in game.calls if c["path"] == "/v1/call"][-1]
        self.assertTrue(record.get("bodyRead"), "the fake answered before it had read the body")
        return got

    def test_a_stalled_answer_waits_for_the_body(self):
        got = self.answer_to_a_slow_body(lambda game: game.health.update(stalled=True),
                                    "Authorization: Bearer %s\r\n" % TOKEN)
        self.assertTrue(got.startswith(b"HTTP/1.0 503"), got[:40])
        self.assertIn(b'"unavailable"', got)

    def test_a_refused_answer_waits_for_the_body(self):
        got = self.answer_to_a_slow_body(lambda game: None, "Authorization: Bearer wrong\r\n")
        self.assertTrue(got.startswith(b"HTTP/1.0 401"), got[:40])


if __name__ == "__main__":
    unittest.main()


def cut_off_server(test):
    """A server that answers 200 with a Content-Length it never sends, then closes: the game ending mid-answer."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    test.addCleanup(srv.close)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                head, _, body = data.partition(b"\r\n\r\n")
                m = re.search(rb"(?i)content-length:\s*(\d+)", head)
                while m and len(body) < int(m.group(1)):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    body += chunk
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100000\r\n\r\n{\"ok\":")
                conn.shutdown(socket.SHUT_WR)      # a clean close (FIN), not a reset

    threading.Thread(target=serve, daemon=True).start()
    return srv.getsockname()[1]


class EmptyAnswerTests(ClientTestCase):
    """While the plugin rebuilds its HTTP listener, Mono answers the requests it had queued with an empty 200.
    The router never saw them, so they are safe to send again."""

    def setUp(self):
        super().setUp()
        self.fake.on_call["state.get"] = lambda args: {}

    def test_an_empty_200_is_unavailable_and_retryable(self):
        self.fake.empty_200 = 1
        with self.assertRaises(client.RunPilotError) as cm:
            self.c.call("state.get", {})
        e = cm.exception
        self.assertEqual((e.kind, e.status, e.retryable), ("unavailable", 200, True))
        self.assertIn("empty answer", e.message)
        self.assertEqual(self.c.call("state.get", {}), {})         # the next one is answered

    def test_an_empty_capture_is_unavailable_and_retryable(self):
        self.fake.empty_200, self.fake.empty_200_route = 1, "/v1/capture"
        with self.assertRaises(client.RunPilotError) as cm:
            self.c.capture()
        e = cm.exception
        self.assertEqual((e.kind, e.status, e.retryable), ("unavailable", 200, True))
        self.assertEqual(self.c.capture(), self.fake.capture_bytes)        # the next one is the frame

    def test_a_call_carries_a_request_id(self):
        self.c.call("state.get", {})
        self.c.call("state.get", {})
        self.c.call("state.get", {}, request_id="given-1")
        ids = [c["body"].get("requestId") for c in self.fake.calls if c["path"] == "/v1/call"]
        self.assertRegex(ids[0], r"^[0-9a-f]{16}$")
        self.assertRegex(ids[1], r"^[0-9a-f]{16}$")
        self.assertNotEqual(ids[0], ids[1])
        self.assertEqual(ids[2], "given-1")

    def test_a_call_deadline_is_capped_at_the_games_limit(self):
        self.assertEqual(self.c.call("state.get", {}, timeout_ms=3_720_000), {})
        sent = [c["body"]["timeoutMs"] for c in self.fake.calls if c["path"] == "/v1/call"]
        self.assertEqual(sent, [3_600_000])
        self.assertEqual(client.MAX_TIMEOUT_MS, fake_game.MAX_TIMEOUT_MS)

    def test_a_200_that_isnt_json_is_unavailable_and_retryable(self):
        self.fake.empty_200, self.fake.empty_200_body = 1, b"<html>ok</html>"
        with self.assertRaises(client.RunPilotError) as cm:
            self.c.call("state.get", {})
        self.assertEqual((cm.exception.kind, cm.exception.status, cm.exception.retryable), ("unavailable", 200, True))

    def test_an_error_status_that_isnt_json_stays_internal(self):
        with self.assertRaises(client.RunPilotError) as cm:
            client.Client(self.fake.port, TOKEN)._request("GET", "/v1/nowhere-html")
        self.assertFalse(cm.exception.kind == "unavailable" and cm.exception.status == 200)


class CutOffTests(unittest.TestCase):
    def test_cut_off_answer_is_unavailable(self):
        # The game can end partway through an answer: that is "unavailable", like a refused connection.
        c = client.Client(cut_off_server(self), TOKEN, timeout_s=60)
        with self.assertRaises(client.RunPilotError) as cm:
            c.lease("acquire")
        self.assertEqual((cm.exception.kind, cm.exception.retryable), ("unavailable", True))

    def test_lease_keeper_keeps_an_unexpected_renew_failure(self):
        class Odd:
            def lease(self, op, owner="rp", lease_id=None):
                if op == "renew":
                    raise ValueError("not an envelope")
                return {"lease": {"id": "L1"}}

        keeper = client.LeaseKeeper(Odd(), "rp", period_s=0.05)
        keeper.start()
        deadline = time.monotonic() + 60
        while keeper.error is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertIsInstance(keeper.error, client.RunPilotError)
        self.assertEqual(keeper.error.kind, "internal")
        self.assertIn("ValueError", str(keeper.error))
        keeper.stop()
