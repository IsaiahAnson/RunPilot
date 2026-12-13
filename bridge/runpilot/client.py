"""The bridge's client for the plugin's HTTP API (docs/PROTOCOL.md sections 2-4 and 9), and the lease keeper.

Every request goes to 127.0.0.1 through an opener with no proxy, carries Host: 127.0.0.1:<port> and the bearer
token, and never an Origin or Sec-Fetch-* header. Every failure raises RunPilotError with the protocol's kind.
"""

import collections
import http.client
import json
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MAX_WAIT_MS = 25_000
MAX_TIMEOUT_MS = 3_600_000          # the longest timeoutMs the game takes (Router.MaxTimeoutMs); more is refused
LEASE_RETRY_S = 0.5


def new_request_id():
    """A requestId for one call (PROTOCOL section 4)."""
    return secrets.token_hex(8)


class RunPilotError(Exception):
    """An error envelope from the plugin, or a transport failure in the same shape."""

    def __init__(self, kind, status=None, message="", retryable=False, data=None):
        super().__init__("%s%s%s" % (kind, " (%s)" % status if status is not None else "",
                                     ": " + message if message else ""))
        self.kind, self.status, self.message, self.retryable, self.data = kind, status, message, retryable, data or {}


class Client:
    def __init__(self, port, token, host="127.0.0.1", timeout_s=30):
        if not isinstance(port, int) or not 0 < port < 65536:
            raise ValueError("not a port: %r" % (port,))
        self.port, self.host, self.timeout_s = port, host, timeout_s
        self._token = token
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def __repr__(self):
        return "Client(port=%d)" % self.port              # never the token

    # --- transport ---------------------------------------------------------------------------------------------

    def _request(self, method, path, query=None, body=None, timeout_s=None, raw=False, timeout_kind=None):
        """(status, envelope or bytes). Raises RunPilotError for an error envelope or a transport failure."""
        url = "http://%s:%d%s" % (self.host, self.port, path)
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Host", "127.0.0.1:%d" % self.port)
        req.add_header("Authorization", "Bearer " + self._token)
        if data is not None:
            req.add_header("Content-Type", "application/json; charset=utf-8")
        timeout = self.timeout_s if timeout_s is None else timeout_s
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                status, payload = resp.status, resp.read()
                _last.headers = resp.headers
        except urllib.error.HTTPError as e:
            with e:
                status, payload = e.code, e.read()
        except (TimeoutError, socket.timeout) as e:
            raise self._timeout(path, timeout, timeout_kind) from e
        except urllib.error.URLError as e:
            if isinstance(e.reason, (TimeoutError, socket.timeout)):
                raise self._timeout(path, timeout, timeout_kind) from e
            raise RunPilotError("unavailable", None, "the game's API doesn't answer: %s" % e.reason, True) from e
        except (ConnectionError, OSError) as e:
            raise RunPilotError("unavailable", None, "the game's API doesn't answer: %s" % e, True) from e
        except http.client.HTTPException as e:      # IncompleteRead: the game closed partway through an answer
            raise RunPilotError("unavailable", None, "the game's API answer was cut off (%s)" % type(e).__name__,
                                True) from e
        if raw and status == 200:
            if not payload:                # a frame is never empty: this is the rebuilding listener's 200 (below)
                raise RunPilotError("unavailable", status, "the game's API gave an empty answer; its listener was "
                                    "restarting", True)
            return status, payload
        try:
            env = json.loads(payload.decode("utf-8"))
        except ValueError:
            if status == 200:
                # The plugin's own answers are always JSON. While it rebuilds its listener, Mono closes every
                # request it holds with an empty 200: the ones still queued, which the router never saw, and
                # the ones the router is already working on. A read is safe to ask again. A call may have run:
                # ask again only with the same requestId, which a game that knows them answers with the first
                # call's job (steps.Runner.call does this).
                raise RunPilotError("unavailable", status, "the game's API gave %s; its listener was restarting"
                                    % ("an empty answer" if not payload.strip() else "an answer that isn't JSON"),
                                    True) from None
            raise RunPilotError("internal", status, "the answer isn't JSON") from None
        if not isinstance(env, dict) or "ok" not in env:
            raise RunPilotError("internal", status, "the answer isn't an envelope")
        if not env["ok"]:
            err = env.get("error") or {}
            raise RunPilotError(err.get("kind", "internal"), status, err.get("message", ""),
                                bool(err.get("retryable")), dict(err.get("data") or {}, **(
                                    {"jobId": env["job"]["id"]} if isinstance(env.get("job"), dict)
                                    and env["job"].get("id") else {})))
        return status, env

    def _timeout(self, path, timeout, kind):
        if kind == "capture":
            return RunPilotError("unavailable", 503, "no frame within %.1f s" % timeout, True)
        return RunPilotError("unavailable", None, "%s didn't answer within %.1f s" % (path, timeout), True)

    def _get(self, path, query=None, timeout_s=None):
        return self._request("GET", path, query, timeout_s=timeout_s)[1]

    def _post(self, path, body, timeout_s=None):
        return self._request("POST", path, body=body, timeout_s=timeout_s)

    def _wait_timeout(self, wait_ms):
        return max(self.timeout_s, wait_ms / 1000 + 5)

    # --- endpoints ------------------------------------------------------------------------------------------------

    def hello(self):
        return self._get("/v1/hello")["result"]

    def health(self):
        return self._get("/v1/health")["result"]

    def commands(self):
        return self._get("/v1/commands")["result"]

    def call(self, command, args=None, *, timeout_ms=30000, wait_ms=20000, lease_id=None, overall_s=None,
             follow=True, request_id=None):
        """Runs command. A 202 is followed through job() until the job ends (or overall_s passes, which raises
        timeout with data.jobId); with follow=False a 202 returns {jobId} at once. Every call carries a
        requestId; a caller that sends a call again gives the first one's, so the game runs it once. timeout_ms
        is cut to the longest the game takes."""
        started = time.monotonic()
        wait_ms = min(wait_ms, MAX_WAIT_MS)
        body = {"command": command, "args": args or {}, "timeoutMs": min(timeout_ms, MAX_TIMEOUT_MS), "waitMs": wait_ms,
                "requestId": request_id or new_request_id()}
        if lease_id is not None:
            body["leaseId"] = lease_id
        status, env = self._post("/v1/call", body, timeout_s=self._wait_timeout(wait_ms))
        if status != 202:
            return env.get("result")
        job_id = env["job"]["id"]
        if not follow:
            return {"jobId": job_id}
        while True:
            left_ms = wait_ms
            if overall_s is not None:
                left = overall_s - (time.monotonic() - started)
                if left <= 0:
                    raise RunPilotError("timeout", None, "job %s didn't finish in %.1f s" % (job_id, overall_s), True,
                                        {"jobId": job_id})
                left_ms = max(0, min(wait_ms, int(left * 1000)))
            env = self.job(job_id, wait_ms=left_ms)
            if (env.get("job") or {}).get("state", "done") == "done" and "result" in env:
                return env["result"]

    def job(self, job_id, wait_ms=20000):
        """The job's envelope; an ended job that failed, was cancelled or timed out raises."""
        wait_ms = min(wait_ms, MAX_WAIT_MS)
        return self._get("/v1/jobs/%s" % urllib.parse.quote(job_id, safe=""), {"waitMs": wait_ms},
                         timeout_s=self._wait_timeout(wait_ms))

    def cancel(self, job_id, lease_id):
        return self._post("/v1/jobs/%s/cancel" % urllib.parse.quote(job_id, safe=""), {"leaseId": lease_id})[1]["result"]

    def events(self, after=0, wait_ms=0, kinds=None, limit=500):
        """(events, next, dropped), waiting up to wait_ms for one after `after`."""
        wait_ms = min(wait_ms, MAX_WAIT_MS)
        query = {"after": after, "waitMs": wait_ms, "limit": limit}
        if kinds:
            query["kinds"] = ",".join(kinds)
        r = self._get("/v1/events", query, timeout_s=self._wait_timeout(wait_ms))["result"]
        return r["events"], r["next"], r["dropped"]

    def logs(self, after=0, min=None, sig=None, plugin=None, limit=500):
        """(logs, next, dropped, summary)."""
        query = {"after": after, "limit": limit}
        for name, value in (("min", min), ("sig", sig), ("plugin", plugin)):
            if value is not None:
                query[name] = value
        r = self._get("/v1/logs", query)["result"]
        return r["logs"], r["next"], r["dropped"], r["summary"]

    def lease(self, op, owner="rp", lease_id=None):
        body = {"op": op, "owner": owner}
        if lease_id is not None:
            body["leaseId"] = lease_id
        return self._post("/v1/lease", body)[1]["result"]

    def capture(self, size="m", q=80, hud=False, timeout_s=1.5):
        """JPEG bytes of the current frame; unavailable (503, retryable) when none comes within timeout_s."""
        return self.capture_frame(size, q, hud, timeout_s).data

    def capture_frame(self, size="m", q=80, hud=False, timeout_s=1.5):
        """capture() with what the answer's headers say about the picture: its frame number and game time, the
        capture path, its mean brightness (0 is black, 255 white), how much of the game's fade to black lies over
        it (0 is none, 1 and more is black), and how long the game's main thread worked on it. A header that is
        missing or unreadable gives None. It shows the frame as it is: only capture.save waits for the fade."""
        query = {"size": size, "q": q, "hud": "1" if hud else "0"}
        _last.headers = None
        data = self._request("GET", "/v1/capture", query, timeout_s=timeout_s, raw=True, timeout_kind="capture")[1]
        head = getattr(_last, "headers", None)
        return Capture(data, _number(head, "X-Frame", int), _number(head, "X-Game-Time", float),
                       (head.get("X-Capture-Path") if head is not None else None) or None,
                       _number(head, "X-Brightness", float), _number(head, "X-Fade", float),
                       _number(head, "X-Main-Ms", float))

    def quit(self, lease_id):
        status, env = self._post("/v1/quit", {"leaseId": lease_id})
        if status != 202:
            raise RunPilotError("internal", status, "quit answered %d, not 202" % status)
        return env.get("result")


_last = threading.local()        # the calling thread's last answer headers (the keeper renews on its own thread)
Capture = collections.namedtuple("Capture", "data frame game_time path brightness fade main_ms")


def _number(headers, name, kind):
    try:
        return kind(headers.get(name))
    except (AttributeError, TypeError, ValueError):
        return None


class LeaseKeeper:
    """Holds the session lease for owner, renewing it every period_s on a daemon thread.

    A holder that stops cleanly releases its lease; one that dies lets it lapse, after which another keeper's
    start(wait_s) can take it. stop(release=False) stops renewing but keeps the lease for a watcher to renew."""

    def __init__(self, client, owner, period_s=2.0):
        self.client, self.owner, self.period_s = client, owner, period_s
        self.lease_id = None
        self.error = None
        self._stop = threading.Event()
        self._thread = None

    def start(self, wait_s=0):
        """Acquires the lease, retrying a 409 every 0.5 s for up to wait_s, and starts renewing it."""
        if self._thread is not None:
            raise RuntimeError("this lease keeper already runs")
        deadline = time.monotonic() + wait_s
        while True:
            try:
                lease = self.client.lease("acquire", self.owner)["lease"]
                break
            except RunPilotError as e:
                now = time.monotonic()
                if e.kind != "conflict" or now >= deadline:
                    raise
                time.sleep(min(LEASE_RETRY_S, deadline - now))
        self.lease_id, self.error = lease["id"], None
        self._stop.clear()
        self._thread = threading.Thread(target=self._renew, name="lease-%s" % self.owner, daemon=True)
        self._thread.start()
        return self.lease_id

    def _renew(self):
        while not self._stop.wait(self.period_s):
            try:
                self.client.lease("renew", self.owner, self.lease_id)
                self.error = None
            except RunPilotError as e:
                self.error = e
                if not e.retryable:                      # the lease is gone: renewing it again can't help
                    return
            except Exception as e:                       # anything else: keep it where callers look, and stop
                self.error = RunPilotError("internal", None, "renewing the lease failed: %s: %s"
                                           % (type(e).__name__, e), False)
                return

    def stop(self, release=True):
        """Stops renewing; releases the lease unless release is False. A failed release is kept in error."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        if release and self.lease_id is not None:
            try:
                self.client.lease("release", self.owner, self.lease_id)
            except RunPilotError as e:
                self.error = e
