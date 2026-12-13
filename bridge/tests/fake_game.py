"""A fake RunPilot plugin API for the bridge tests: PROTOCOL sections 2-4 and 9 on 127.0.0.1, in a thread.
Nothing here talks to the real game."""

import hmac
import json
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

JSON = "application/json; charset=utf-8"
MAX_BODY = 1_048_576
MAX_WAIT_MS = 25_000
MAX_TIMEOUT_MS = 3_600_000          # Router.MaxTimeoutMs: a longer timeoutMs is refused, as the game refuses it
LEVELS = ("debug", "info", "message", "warning", "error", "fatal")
# how a job that ends in each state answers; done answers 200 with its result
ENDINGS = {"failed": ("internal", 500, "the command threw"), "cancelled": ("cancelled", 200, "the job was cancelled"),
           "timeout": ("timeout", 504, "the job passed its deadline")}
DEFAULT_MUTATING = frozenset({
    "run.start", "run.end", "console.run", "input.set", "input.release", "look.at", "act", "items.give", "items.remove",
    "equipment.give", "money.set", "level.set", "spawn", "enemies.kill_all", "director.set", "player.god",
    "player.respawn", "player.teleport", "stage.set", "time.scale", "stopwatch.set", "config.set",
    "autopilot.start", "autopilot.stop", "debug.hang", "debug.app_quit"})
DRIVING = frozenset({"act", "autopilot.start"})           # their jobs end with the lease they were called under
ROUTES = {"/v1/hello": "GET", "/v1/health": "GET", "/v1/commands": "GET", "/v1/call": "POST", "/v1/events": "GET",
          "/v1/logs": "GET", "/v1/lease": "POST", "/v1/capture": "GET", "/v1/quit": "POST"}
CAPTURE_HEADERS = {"X-Frame": "100", "X-Game-Time": "41.3", "X-Capture-Path": "sync", "X-Brightness": "117.26",
                   "X-Fade": "0", "X-Main-Ms": "6.3"}
CAPTURE_SAVED = {"path": "x.jpg", "frame": 9, "gameTime": 1.0, "hud": False, "capturePath": "sync", "brightness": 117.26,
                 "fade": 0, "waitedS": 0, "mainMs": 6.3, "bytes": 180000}          # what capture.save answers


class GameError(Exception):
    """Raise it from an on_call function, and the fake answers with this error envelope."""

    def __init__(self, kind, status, message="", retryable=False, data=None):
        super().__init__(message)
        self.kind, self.status, self.message, self.retryable, self.data = kind, status, message, retryable, data or {}


def _error(kind, message="", retryable=False, data=None):
    return {"ok": False, "error": {"kind": kind, "message": message, "retryable": retryable, "data": data or {}}}


def _ok(result, status=200, **extra):
    return status, dict({"ok": True, "result": result}, **extra), JSON, {}


def _int(query, name, default):
    value = query.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        raise GameError("invalid_request", 400, "%s must be a number" % name) from None


def _route(path):
    """(route, job id, action) for a known path, else (None, None, None)."""
    if path in ROUTES:
        return path, None, None
    parts = path.split("/")
    if len(parts) in (4, 5) and parts[:3] == ["", "v1", "jobs"] and parts[3] and (len(parts) == 4 or parts[4] == "cancel"):
        return "/v1/jobs", urllib.parse.unquote(parts[3]), "cancel" if len(parts) == 5 else None
    return None, None, None


_open = urllib.request.OpenerDirector.open


def patient(test, s=60):
    """Until the test ends, every request may take s real seconds, however short the limit is that the bridge gives it.
    Some of those are 1.5 or 2 s, and on a busy PC a fake game's thread can need longer to get its turn. Returns a list
    that collects the bridge's own limits, one for each request."""
    limits = []

    def open_patiently(opener, request, data=None, timeout=None):
        limits.append(timeout)
        return _open(opener, request, data, max(timeout, s))
    patcher = mock.patch.object(urllib.request.OpenerDirector, "open", open_patiently)
    patcher.start()
    test.addCleanup(patcher.stop)
    return limits


class FakeGame:
    """The plugin's HTTP API, faked, on a free port of 127.0.0.1.

    on_call[command] = fn(args) returns a result, or ("job", [states...], result) for a job: the call answers 202
    and each GET /v1/jobs/{id} takes the next state (the last one stays). fn may raise GameError. calls records
    every request, answered or not, as {method, path, query, headers, body, status}."""

    def __init__(self, token, lease_ttl_ms=60000, mutating=DEFAULT_MUTATING, clock=time):
        """A lease of the game lapses after 5 s. Here it lasts longer: on a busy PC a test's renewing thread can come
        that late, and a test about a lapsed lease says how long its leases last. clock is the game's time. Given a
        fake_host.FakeClock, the fake moves that on where it would wait."""
        self.clock = clock
        self.token = token
        self.lease_ttl_ms = lease_ttl_ms
        self.mutating = set(mutating)
        self.on_call = {}
        self.calls = []
        self.quit_requested = False
        self.hello = {"protocol": 1, "runId": "20261209-101500-fake", "ready": True, "why": None, "stage": "title"}
        self.health = {"frame": 100, "frameAgeMs": 16, "stalled": False, "ready": True, "owner": "Human",
                       "requestIds": True}
        self.capture_bytes = b"\xff\xd8\xff\xe0fake jpeg\xff\xd9"
        self.capture_delay_s = 0.0
        self.empty_200 = 0                # this many /v1/call requests get Mono's empty 200 and are not run
        self.empty_200_route = "/v1/call"  # the requests empty_200 counts: paths that start with this
        self.empty_200_after = 0          # this many /v1/call requests are run, and then get the empty 200
        self.empty_200_body = b""
        self.dedupe = True                # a repeated requestId gets the first call's answer (False: an older game)
        self.capture_headers = dict(CAPTURE_HEADERS)
        self.job_poll_ms = 20          # how long GET /v1/jobs/{id} holds a running job, at most its waitMs
        self.event_ring = 8192
        self.log_ring = 8192
        self._lock = threading.Condition()
        self._events, self._logs = [], []
        self._event_seq = self._log_seq = 0
        self._jobs = {}
        self._job_seq = 0
        self._requests = {}
        self._lease = None
        self._lease_seq = 0
        self._started = clock.monotonic()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), type("Handler", (_Handler,), {"game": self}))
        self._server.daemon_threads = True
        self._server.block_on_close = False
        self.port = self._server.server_address[1]
        # Its default is to look every 0.5 s whether it should stop, and each test that stops a game waits for that.
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.01,), name="fake-game", daemon=True)
        self._thread.start()

    def stop(self):
        self._server.shutdown()
        self._server.server_close()

    def lapse(self, to=None):
        """Ends the live lease as its TTL would: the holder was kept away for longer than that. With to, that owner has
        a new one before anybody else can ask; gives its id."""
        with self._lock:
            self._lease = None
            if to is not None:
                return self._lease_answer({"op": "acquire", "owner": to})[1]["result"]["lease"]["id"]

    def push_event(self, kind, data=None):
        with self._lock:
            self._event_seq += 1
            self._events.append({"seq": self._event_seq, "t": round(self.clock.monotonic() - self._started, 3),
                                 "wall": "2026-12-09T10:15:00.000-05:00", "frame": 100 + self._event_seq,
                                 "gt": None, "kind": kind, "data": data or {}})
            del self._events[:max(0, len(self._events) - self.event_ring)]
            self._lock.notify_all()

    def push_log(self, rec):
        """Stores one line as LogStore.Add does: the same line within 1 s of the last record counts up its repeat.
        The default sig is the same for every line, so what the real one is made from is compared too."""
        if rec.get("level", "info") not in LEVELS:
            raise ValueError("not a log level: %r" % (rec.get("level"),))
        with self._lock:
            entry = {"t": round(self.clock.monotonic() - self._started, 3), "frame": 101 + self._log_seq, "level": "info",
                     "source": "Fake", "plugin": None, "sig": "00000000", "text": "", "stack": None, "repeat": 1}
            entry.update(rec)
            last = self._logs[-1] if self._logs else None
            if last is not None and 0 <= entry["t"] - last["t"] <= 1.0 and all(
                    entry.get(k) == last.get(k) for k in ("sig", "level", "source", "text", "stack", "startup")):
                last["repeat"] += 1
                return
            self._log_seq += 1
            entry["seq"] = self._log_seq
            self._logs.append(entry)
            del self._logs[:max(0, len(self._logs) - self.log_ring)]
            self._lock.notify_all()

    def take_a_moment(self):
        """On a fake clock no time passes by itself, so each request takes a millisecond of it. Without that, a bridge
        that asks for the last half millisecond of its wait, as 0 ms, would ask for ever."""
        if self.clock is not time:
            self.clock.tick(0.001)

    def _wait(self, seconds):
        """Waits for something new, at most so long. The caller holds the lock."""
        if self.clock is time:
            self._lock.wait(seconds)
            return
        self._lock.release()                  # what comes due now may ask this game something
        try:
            self.clock.sleep(min(seconds, 0.25))
        finally:
            self._lock.acquire()

    # --- answers; each returns (status, payload, content type, extra headers) ---

    def _dispatch(self, route, job_id, action, query, body):
        if route == "/v1/hello":
            return _ok(self.hello)
        if route == "/v1/health":
            return _ok(self.health)
        if route == "/v1/commands":
            return _ok([{"name": n, "mutates": n in self.mutating} for n in sorted(self.on_call)])
        if route == "/v1/call":
            return self._call(body)
        if route == "/v1/jobs":
            return self._cancel(job_id, body) if action == "cancel" else self._job(job_id, query)
        if route == "/v1/events":
            return self._events_answer(query)
        if route == "/v1/logs":
            return self._logs_answer(query)
        if route == "/v1/lease":
            return self._lease_answer(body)
        if route == "/v1/capture":
            return self._capture(query)
        return self._quit(body)

    def _live_lease(self):
        if self._lease is not None and self.clock.monotonic() >= self._lease["expires"]:
            self._lease = None
        return self._lease

    def _need_lease(self, lease_id, command=None):
        if lease_id is None:
            raise GameError("conflict", 409, "this call needs the session lease (leaseId)",
                            data=dict({"needsLease": True}, **({"endsWithLease": True} if command in DRIVING else {})))
        lease = self._live_lease()
        if lease is None or lease_id != lease["id"]:
            raise GameError("conflict", 409, "lease %s isn't the live session lease" % lease_id)

    def _call(self, body):
        command, args = body.get("command"), body.get("args") or {}
        if not isinstance(command, str) or not command or not isinstance(args, dict):
            raise GameError("invalid_request", 400, "a call needs a command and args as an object")
        timeout_ms = body.get("timeoutMs", 30000)
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not 1 <= timeout_ms <= MAX_TIMEOUT_MS:
            raise GameError("invalid_request", 400, "timeoutMs must be 1 to %d" % MAX_TIMEOUT_MS)
        if command in self.mutating:
            with self._lock:
                self._need_lease(body.get("leaseId"), command)
        fn = self.on_call.get(command)
        if fn is None:
            raise GameError("not_found", 404, "unknown command: %s" % command)
        request_id = body.get("requestId") if self.dedupe else None
        with self._lock:
            if request_id in self._requests:        # asked again: the first call's job, and the command isn't run
                return self._requests[request_id]
        out = fn(args)
        with self._lock:
            self._job_seq += 1
            job_id = "j%d" % self._job_seq
            if isinstance(out, tuple) and len(out) == 3 and out[0] == "job":
                self._jobs[job_id] = {"states": list(out[1]) or ["done"], "result": out[2]}
                answer = 202, {"ok": True, "job": {"id": job_id, "state": "running", "progress": None}}, JSON, {}
            else:
                answer = _ok(out, job={"id": job_id, "state": "done", "ms": 1})
            if request_id is not None:
                self._requests[request_id] = answer
        return answer

    def _job(self, job_id, query):
        wait_ms = min(_int(query, "waitMs", 0), MAX_WAIT_MS)
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise GameError("not_found", 404, "no such job: %s" % job_id)
            state = job["states"].pop(0) if len(job["states"]) > 1 else job["states"][0]
        info = {"id": job_id, "state": state}
        if state == "done":
            return _ok(job["result"], job=info)
        if state in ENDINGS:
            kind, status, message = ENDINGS[state]
            return status, dict(_error(kind, message), job=info), JSON, {}
        self.clock.sleep(min(wait_ms, self.job_poll_ms) / 1000)
        return 202, {"ok": True, "job": dict(info, progress=None)}, JSON, {}

    def _cancel(self, job_id, body):
        with self._lock:
            self._need_lease(body.get("leaseId"))
            job = self._jobs.get(job_id)
            if job is None:
                raise GameError("not_found", 404, "no such job: %s" % job_id)
            job["states"] = ["cancelled"]
        return _ok({"cancelled": job_id})

    def _since(self, ring, seq, after):
        """(the records after `after`, how many of those the ring already dropped)."""
        first = ring[0]["seq"] if ring else seq + 1
        return [r for r in ring if r["seq"] > after], max(0, first - 1 - after)

    def _page(self, matching, after, seq, limit):
        out = matching[:max(0, limit)]
        if len(matching) > len(out):                  # cut by the limit: resume after the last one returned
            return out, out[-1]["seq"] if out else after
        return out, max(after, seq)

    def _events_answer(self, query):
        after, limit = _int(query, "after", 0), _int(query, "limit", 500)
        wait_ms = min(_int(query, "waitMs", 0), MAX_WAIT_MS)
        kinds = {k for k in query.get("kinds", "").split(",") if k} or None
        deadline = self.clock.monotonic() + wait_ms / 1000
        with self._lock:
            while True:
                newer, dropped = self._since(self._events, self._event_seq, after)
                matching = [e for e in newer if kinds is None or e["kind"] in kinds]
                left = deadline - self.clock.monotonic()
                if matching or left <= 0:
                    break
                self._wait(left)
            out, nxt = self._page(matching, after, self._event_seq, limit)
        return _ok({"events": out, "next": nxt, "dropped": dropped})

    def _logs_answer(self, query):
        after, limit = _int(query, "after", 0), _int(query, "limit", 500)
        floor = query.get("min")
        if floor is not None and floor not in LEVELS:
            raise GameError("invalid_request", 400, "min must be a log level")
        with self._lock:
            newer, dropped = self._since(self._logs, self._log_seq, after)
            matching = [r for r in newer if LEVELS.index(r["level"]) >= LEVELS.index(floor or "debug")
                        and query.get("sig") in (None, r["sig"]) and query.get("plugin") in (None, r["plugin"])]
            out, nxt = self._page(matching, after, self._log_seq, limit)
            by_sig, counts = {}, {}
            for r in self._logs:
                counts[r["level"]] = counts.get(r["level"], 0) + r["repeat"]
                s = by_sig.setdefault(r["sig"], {"sig": r["sig"], "level": r["level"], "plugin": r["plugin"],
                                                 "count": 0, "first": r["seq"], "last": r["seq"], "text": r["text"]})
                s["count"] += r["repeat"]
                s["last"] = r["seq"]
        summary = {"bySig": sorted(by_sig.values(), key=lambda s: (-s["count"], s["sig"])), "counts": counts}
        return _ok({"logs": out, "next": nxt, "dropped": dropped, "summary": summary})

    def _lease_answer(self, body):
        op, owner, lease_id = body.get("op"), body.get("owner"), body.get("leaseId")
        if op not in ("acquire", "renew", "release") or not isinstance(owner, str) or not owner:
            raise GameError("invalid_request", 400, "a lease call needs op and owner")
        with self._lock:
            lease = self._live_lease()
            if op == "acquire":
                if lease is not None:
                    raise GameError("conflict", 409, "the session lease is held by someone else", True)
                self._lease_seq += 1
                lease = self._lease = {"id": "L%d" % self._lease_seq, "owner": owner, "expires": 0.0}
            elif lease is None or lease_id != lease["id"]:
                raise GameError("conflict", 409, "that lease isn't live")
            if op == "release":
                self._lease = None
                return _ok({"lease": {"id": lease["id"], "owner": lease["owner"], "expiresInMs": 0}})
            lease["expires"] = self.clock.monotonic() + self.lease_ttl_ms / 1000
            return _ok({"lease": {"id": lease["id"], "owner": lease["owner"], "expiresInMs": self.lease_ttl_ms}})

    def _capture(self, query):
        size, q, hud = query.get("size", "m"), _int(query, "q", 80), query.get("hud", "0")
        if size not in ("s", "m", "l") or not 1 <= q <= 100 or hud not in ("0", "1"):
            raise GameError("invalid_request", 400, "size is s, m or l; q is 1..100; hud is 0 or 1")
        if self.capture_delay_s:
            self.clock.sleep(self.capture_delay_s)
        return 200, self.capture_bytes, "image/jpeg", self.capture_headers

    def _quit(self, body):
        with self._lock:
            self._need_lease(body.get("leaseId"))
            self.quit_requested = True
        return _ok({}, status=202)


class _Handler(BaseHTTPRequestHandler):
    game = None                    # the FakeGame, set on a subclass per game
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def do_PATCH(self):
        self._handle("PATCH")

    def do_OPTIONS(self):
        self._handle("OPTIONS")

    def _empty_200(self, record):
        record["status"], record["empty"] = 200, True
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.game.empty_200_body)))
        self.end_headers()
        self.wfile.write(self.game.empty_200_body)

    def _handle(self, method):
        url = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(url.query, keep_blank_values=True))
        record = {"method": method, "path": url.path, "query": query, "headers": dict(self.headers.items()),
                  "body": None, "status": None}
        with self.game._lock:
            self.game.calls.append(record)
        # The body is read before anything answers, as the game's listener does. http.client sends it after the
        # headers; an answer and a close on the headers alone would reset the connection under it.
        length = self.headers.get("Content-Length")
        self._raw = self.rfile.read(min(int(length), 4 * MAX_BODY)) if length and length.isdigit() else b""
        record["bodyRead"] = True
        self.game.take_a_moment()
        with self.game._lock:
            empty = url.path.startswith(self.game.empty_200_route) and self.game.empty_200 > 0
            if empty:
                self.game.empty_200 -= 1
            after = not empty and url.path == "/v1/call" and self.game.empty_200_after > 0
            if after:
                self.game.empty_200_after -= 1
        if empty:                  # a rebuilding listener: Mono's own 200 for a request the router never saw
            self._empty_200(record)
            return
        try:
            status, payload, ctype, extra = self._answer(method, url.path, query, record)
        except GameError as e:
            status, payload, ctype, extra = e.status, _error(e.kind, e.message, e.retryable, e.data), JSON, {}
        if after:                  # the listener closed under a request the router was already running
            self._empty_200(record)
            return
        record["status"] = status
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in extra.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass                   # the client stopped waiting, as a timed-out capture does

    def _answer(self, method, path, query, record):
        game = self.game
        if self.headers.get("Host") != "127.0.0.1:%d" % game.port:
            raise GameError("invalid_request", 400, "the Host header must be 127.0.0.1:%d" % game.port)
        if self.headers.get("Origin") is not None or any(k.lower().startswith("sec-fetch-") for k in self.headers.keys()):
            raise GameError("forbidden", 403, "browser requests are refused")
        given = (self.headers.get("Authorization") or "").encode("utf-8")
        if not hmac.compare_digest(given, ("Bearer " + game.token).encode("utf-8")):
            raise GameError("unauthorized", 401)
        route, job_id, action = _route(path)
        if route is None:
            raise GameError("not_found", 404, "no such path")
        want = "POST" if action == "cancel" else "GET" if job_id is not None else ROUTES[route]
        if method != want:
            raise GameError("method_not_allowed", 405, "use %s" % want)
        if route in ("/v1/call", "/v1/capture") and game.health.get("stalled"):
            raise GameError("unavailable", 503, "the game is stalled: no frame for 3 s", True)
        body = None
        if method == "POST":
            length, raw = self.headers.get("Content-Length"), self._raw
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                raise GameError("unsupported_media", 415, "send JSON")
            if length is None:
                raise GameError("too_large", 411, "no Content-Length")
            if not length.isdigit() or int(length) > MAX_BODY:
                raise GameError("too_large", 413, "the body is over 1 MiB")
            try:
                body = json.loads(raw.decode("utf-8"))
            except ValueError:
                raise GameError("invalid_request", 400, "the body isn't UTF-8 JSON") from None
            if not isinstance(body, dict):
                raise GameError("invalid_request", 400, "the body isn't a JSON object")
            record["body"] = body
        return game._dispatch(route, job_id, action, query, body)
