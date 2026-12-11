using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.Globalization;
using System.Linq;
using System.Net;
using System.Text;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Answers each request (PROTOCOL sections 2-4 and 9) on its request thread. It never touches Unity:
    /// commands run as jobs on the main thread, and hello and health read RunPilotState and FrameSnapshot.</summary>
    public sealed class Router
    {
        const int MaxWaitMs = 25000;
        const long MaxTimeoutMs = 3600000;

        // The calls that carried a requestId, newest 64. One lock covers the lookup, the submit and the record, so
        // a repeat that arrives while the first is being submitted still finds it.
        static readonly RequestLog<Job> Requests = new RequestLog<Job>(64);
        static readonly object RequestGate = new object();
        static readonly UTF8Encoding StrictUtf8 = new UTF8Encoding(false, true);

        readonly string token;
        volatile RequestRules rules;

        public Router(string token)
        {
            this.token = token;
        }

        /// <summary>The server listens on port: requests must name it in Host.</summary>
        internal void Listening(int port)
        {
            rules = new RequestRules(port, token);
        }

        public void Handle(HttpListenerContext ctx)
        {
            int status;
            string body;
            try
            {
                body = Answer(ctx.Request, out status);
                if (body == null)
                {
                    SendCapture(ctx.Response, capture.Value);
                    return;
                }
            }
            catch (ApiException e)
            {
                status = ApiErrors.Status(e.Kind);
                body = ApiErrors.Envelope(e);
            }
            catch (Exception e)
            {
                status = 500;
                body = ApiErrors.Envelope(Internal(e));
            }
            Send(ctx.Response, status, body);
        }

        string Answer(HttpListenerRequest req, out int status)
        {
            status = 200;
            string raw = req.RawUrl ?? "/";
            int q = raw.IndexOf('?');
            var info = new RequestInfo
            {
                Method = req.HttpMethod,
                Path = q < 0 ? raw : raw.Substring(0, q),
                Query = q < 0 ? "" : raw.Substring(q + 1),
                Host = req.Headers["Host"],
                Authorization = req.Headers["Authorization"],
                ContentType = req.Headers["Content-Type"],
                Origin = req.Headers["Origin"],
                HasSecFetch = HasSecFetch(req.Headers),
                ContentLength = req.Headers["Content-Length"] == null ? -1 : req.ContentLength64,
            };
            var r = rules ?? throw new ApiException(ErrorKind.Unavailable, "the server is starting");
            var miss = r.Check(info, out var id, out var param);
            if (miss != null) throw new ApiException(miss.Value, Refusal(miss.Value));

            bool helloOrHealth = id == RouteId.Hello || id == RouteId.Health;
            if (!helloOrHealth) Watchdog.Authed();
            // PROTOCOL section 2: the body is checked (400) before stalled or quitting answers 503, so a request
            // that can never work isn't told to try again. Reading it needs no main thread.
            var body = info.Method == "POST" ? ReadBody(req, info.ContentLength) : null;
            if (LabExit.Exiting && !helloOrHealth) throw new ApiException(ErrorKind.Unavailable, "the game is quitting");
            if (Watchdog.Stalled && (id == RouteId.Call || id == RouteId.Capture))
                throw new ApiException(ErrorKind.Unavailable, "the game is stalled: no frame for over 3 s");
            var query = Query.Parse(info.Query);
            switch (id)
            {
                case RouteId.Hello: return Ok(HelloModel.Write);
                case RouteId.Health: return Ok(WriteHealth);
                case RouteId.Commands: return Ok(WriteCommands);
                case RouteId.Call: return Call(body, out status);
                case RouteId.Job: return JobAnswer(param, query, out status);
                case RouteId.JobCancel: return Cancel(param, body);
                case RouteId.Events: return EventsAnswer(query);
                case RouteId.Lease: return LeaseAnswer(body);
                case RouteId.Quit:
                    RequireLease(OptStr(body, "leaseId"));
                    Watchdog.RequestQuit();
                    status = 202;
                    return Ok(w => { w.BeginObject(); w.EndObject(); });
                case RouteId.Logs: return LogsAnswer(query);
                case RouteId.Capture:
                    capture.Value = CaptureAnswer(query);
                    return null;
                default: throw new ApiException(ErrorKind.NotFound, "no such endpoint");
            }
        }

        // --- commands and jobs ---

        static string Call(JsonObject body, out int status)
        {
            string command = OptStr(body, "command");
            if (string.IsNullOrEmpty(command)) throw new ApiException(ErrorKind.InvalidRequest, "a call needs a command");
            var argsValue = body["args"];
            var args = argsValue == null || argsValue is JsonNull ? new JsonObject()
                : argsValue as JsonObject ?? throw new ApiException(ErrorKind.InvalidRequest, "args must be an object");
            long timeoutMs = OptInt(body, "timeoutMs", 30000, 1, MaxTimeoutMs);
            int waitMs = (int)Math.Min(OptInt(body, "waitMs", 20000, 0, long.MaxValue), MaxWaitMs);
            string leaseId = OptStr(body, "leaseId");
            string requestId = OptStr(body, "requestId");
            if (requestId != null && !RequestId.Valid(requestId))
                throw new ApiException(ErrorKind.InvalidRequest, "requestId must be 1 to " + RequestId.MaxLength + " letters, digits, - or _");

            var entry = CommandRegistry.Get(command) ?? throw new ApiException(ErrorKind.NotFound, "unknown command: " + command);
            if (CommandRules.NeedsLease(RouteId.Call, entry.Descriptor)) RequireLease(leaseId);
            Job job;
            lock (RequestGate)
            {
                // A repeated requestId is a caller asking again because the first answer never reached it (the
                // listener was rebuilt under the request). It gets the first call's job; the command isn't run again.
                job = null;
                if (requestId != null)
                {
                    job = Requests.Find(requestId, command, out bool otherCommand);
                    if (otherCommand) throw new ApiException(ErrorKind.InvalidRequest, "requestId " + requestId + " was used for another command");
                }
                if (job == null)
                {
                    var reader = new ArgReader(args, command);
                    var run = entry.Factory(reader);   // reads and checks every argument before it returns
                    reader.Done();
                    job = JobRunner.Submit(entry, run, (int)timeoutMs, entry.Descriptor.Mutates ? leaseId : null);
                    if (requestId != null) Requests.Remember(requestId, command, job);
                }
            }
            job.Wait(waitMs);
            return JobEnvelope(job, out status);
        }

        static string JobAnswer(string id, Dictionary<string, string> query, out int status)
        {
            int waitMs = (int)Math.Min(QInt(query, "waitMs", 0, 0, long.MaxValue), MaxWaitMs);
            var job = RunPilotState.Jobs.Get(id) ?? throw new ApiException(ErrorKind.NotFound, "no such job: " + id);
            job.Wait(waitMs);
            return JobEnvelope(job, out status);
        }

        static string Cancel(string id, JsonObject body)
        {
            RequireLease(OptStr(body, "leaseId"));
            var job = RunPilotState.Jobs.Get(id) ?? throw new ApiException(ErrorKind.NotFound, "no such job: " + id);
            JobRunner.Cancel(job);
            return Ok(w =>
            {
                w.BeginObject();
                w.Name("cancelled"); w.Value(id);
                w.EndObject();
            });
        }

        /// <summary>200 with result once done; 202 with the job while it runs; otherwise the job's error envelope
        /// (cancelled answers 200, timeout 504, a failure its error's status).</summary>
        static string JobEnvelope(Job job, out int status)
        {
            var snap = job.Snapshot();                       // one read: the job may settle while this runs
            var jw = new JsonWriter();
            snap.WriteJson(jw);
            var jobJson = Json.Parse(jw.ToString());
            if (!snap.Finished)
            {
                status = 202;
                return Envelope(null, jobJson);
            }
            if (snap.State == JobState.Done)
            {
                status = 200;
                return Envelope(snap.Result ?? new JsonObject(), jobJson);
            }
            var e = snap.Error ?? new ApiException(snap.State == JobState.Cancelled ? ErrorKind.Cancelled
                : snap.State == JobState.Timeout ? ErrorKind.Timeout : ErrorKind.Internal, "the job ended " + Job.Wire(snap.State));
            status = ApiErrors.Status(e.Kind);
            return ApiErrors.Envelope(e, jobJson);
        }

        static string Envelope(JsonValue result, JsonValue job)
        {
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("ok"); w.Value(true);
            if (result != null)
            {
                w.Name("result"); w.Value(result);
            }
            w.Name("job"); w.Value(job);
            w.EndObject();
            return w.ToString();
        }

        // --- events and the lease ---

        static string EventsAnswer(Dictionary<string, string> query)
        {
            long after = QInt(query, "after", 0, 0, long.MaxValue);
            int waitMs = (int)Math.Min(QInt(query, "waitMs", 0, 0, long.MaxValue), MaxWaitMs);
            int limit = (int)QInt(query, "limit", 500, 0, 8192);
            ISet<string> kinds = null;
            if (query.TryGetValue("kinds", out var k) && k.Length > 0)
                kinds = new HashSet<string>(k.Split(',').Where(s => s.Length > 0), StringComparer.Ordinal);

            long deadline = Clock.Ms + waitMs;
            long cursor = after, dropped = 0;
            ReadResult<EventRecord> read;
            while (true)
            {
                read = Events.Ring.Read(cursor, kinds, limit);
                dropped += read.Dropped;
                long left = deadline - Clock.Ms;
                if (read.Items.Count > 0 || limit == 0 || left <= 0 || LabExit.Exiting) break;
                cursor = read.Next;   // skip what didn't match, then wait for anything newer
                Events.Ring.WaitAfter(cursor, (int)left);
            }
            var items = read.Items;
            long next = read.Next;
            return Ok(w =>
            {
                w.BeginObject();
                w.Name("events");
                w.BeginArray();
                foreach (var e in items) e.Write(w);
                w.EndArray();
                w.Name("next"); w.Value(next);
                w.Name("dropped"); w.Value(dropped);
                w.EndObject();
            });
        }

        /// <summary>/v1/logs (PROTOCOL section 6): records after the cursor plus the store's summary, on the request
        /// thread. It doesn't wait for new lines.</summary>
        static string LogsAnswer(Dictionary<string, string> query)
        {
            long after = QInt(query, "after", 0, 0, long.MaxValue);
            int limit = (int)QInt(query, "limit", 500, 0, 5000);
            query.TryGetValue("min", out var min);
            query.TryGetValue("sig", out var sig);
            query.TryGetValue("plugin", out var plugin);
            var read = LogCapture.Store.Read(after, string.IsNullOrEmpty(min) ? null : min,
                string.IsNullOrEmpty(sig) ? null : sig, string.IsNullOrEmpty(plugin) ? null : plugin, limit);
            return Ok(w =>
            {
                w.BeginObject();
                w.Name("logs");
                w.BeginArray();
                foreach (var r in read.Items) r.Write(w);
                w.EndArray();
                w.Name("next"); w.Value(read.Next);
                w.Name("dropped"); w.Value(read.Dropped);
                w.Name("summary"); LogCapture.Store.WriteSummary(w);
                w.EndObject();
            });
        }

        static string LeaseAnswer(JsonObject body)
        {
            string op = OptStr(body, "op"), owner = OptStr(body, "owner"), leaseId = OptStr(body, "leaseId");
            if (op != "acquire" && op != "renew" && op != "release")
                throw new ApiException(ErrorKind.InvalidRequest, "op must be acquire, renew or release");
            if (string.IsNullOrEmpty(owner)) throw new ApiException(ErrorKind.InvalidRequest, "a lease call needs an owner");
            var leases = RunPilotState.Leases;
            string id;
            long expiresIn;
            switch (op)
            {
                case "acquire":
                    Lease got;
                    try { got = leases.Acquire(owner); }
                    catch (ApiException e) when (e.Kind == ErrorKind.Conflict) { throw new ApiException(e.Kind, e.Message, true, e.Data); }
                    id = got.Id;
                    owner = got.Owner;
                    expiresIn = Math.Max(0, got.ExpiresMs - Clock.Ms);
                    break;
                case "renew":
                    var renewed = leases.Renew(leaseId);
                    id = renewed.Id;
                    owner = renewed.Owner;
                    expiresIn = Math.Max(0, renewed.ExpiresMs - Clock.Ms);
                    break;
                default:
                    leases.Release(leaseId);   // safe to repeat: a stale id changes nothing
                    id = leaseId ?? "";
                    expiresIn = 0;
                    break;
            }
            return Ok(w =>
            {
                w.BeginObject();
                w.Name("lease");
                w.BeginObject();
                w.Name("id"); w.Value(id);
                w.Name("owner"); w.Value(owner);
                w.Name("expiresInMs"); w.Value(expiresIn);
                w.EndObject();
                w.EndObject();
            });
        }

        static void RequireLease(string leaseId)
        {
            if (leaseId == null) throw new ApiException(ErrorKind.Conflict, "this call needs the session lease (leaseId)");
            if (!RunPilotState.Leases.IsValid(leaseId)) throw new ApiException(ErrorKind.Conflict, "lease " + leaseId + " isn't the live session lease");
        }

        // --- hello, health and commands ---

        static void WriteHealth(JsonWriter w)
        {
            var s = FrameSnapshot.Current;
            long now = Clock.Ms;
            w.BeginObject();
            w.Name("frame"); w.Value(Events.Frame);
            w.Name("frameAgeMs"); w.Value(Math.Max(0, now - FrameSnapshot.LastFrameMs));
            w.Name("fps"); w.Value((long)FrameSnapshot.Fps);
            w.Name("scene"); w.Value(s.Scene);
            w.Name("paused"); w.Value(s.Paused);
            w.Name("timeScale"); w.Value((double)s.TimeScale);
            w.Name("focused"); w.Value(s.Focused);
            w.Name("queue"); w.Value((long)(RunPilotState.Jobs?.Active ?? 0));
            w.Name("requestIds"); w.Value(true);   // /v1/call answers a repeated requestId with the first call's job
            w.Name("stalled"); w.Value(Watchdog.Stalled);
            w.Name("ready"); w.Value(RunPilotState.Ready);
            w.Name("owner"); w.Value(RunPilotState.Owner.ToString());
            w.EndObject();
        }

        static void WriteCommands(JsonWriter w)
        {
            w.BeginArray();
            foreach (var entry in CommandRegistry.All()) entry.Descriptor.WriteJson(w);
            w.EndArray();
        }

        static string Ok(Action<JsonWriter> result)
        {
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("ok"); w.Value(true);
            w.Name("result"); result(w);
            w.EndObject();
            return w.ToString();
        }

        // --- request parts ---

        static JsonObject ReadBody(HttpListenerRequest req, long length)
        {
            var buffer = new byte[length];
            int got = 0;
            var stream = req.InputStream;
            while (got < length)
            {
                int n = stream.Read(buffer, got, (int)(length - got));
                if (n <= 0) break;
                got += n;
            }
            if (got != length) throw new ApiException(ErrorKind.InvalidRequest, "the body is shorter than its Content-Length");
            string text;
            try { text = StrictUtf8.GetString(buffer); }
            catch (DecoderFallbackException) { throw new ApiException(ErrorKind.InvalidRequest, "the body isn't UTF-8"); }
            JsonValue value;
            try { value = Json.Parse(text); }
            catch (JsonException e) { throw new ApiException(ErrorKind.InvalidRequest, "the body isn't JSON: " + e.Message); }
            return value as JsonObject ?? throw new ApiException(ErrorKind.InvalidRequest, "the body must be a JSON object");
        }

        static string OptStr(JsonObject o, string key)
        {
            var v = o?[key];
            if (v == null || v is JsonNull) return null;
            return v is JsonString s ? s.Value : throw new ApiException(ErrorKind.InvalidRequest, key + " must be a string");
        }

        static long OptInt(JsonObject o, string key, long def, long min, long max)
        {
            var v = o?[key];
            if (v == null || v is JsonNull) return def;
            if (!(v is JsonNumber n) || n.Value != Math.Floor(n.Value) || n.Value < min || n.Value > max)
                throw new ApiException(ErrorKind.InvalidRequest, key + " must be a whole number from " + min + (max == long.MaxValue ? " up" : " to " + max));
            return (long)n.Value;
        }

        static long QInt(Dictionary<string, string> query, string key, long def, long min, long max)
        {
            if (!query.TryGetValue(key, out var text) || text.Length == 0) return def;
            if (!long.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out long v) || v < min || v > max)
                throw new ApiException(ErrorKind.InvalidRequest, key + " must be a whole number from " + min + (max == long.MaxValue ? " up" : " to " + max));
            return v;
        }

        static bool HasSecFetch(NameValueCollection headers)
        {
            foreach (string name in headers.AllKeys)
                if (name != null && name.StartsWith("Sec-Fetch-", StringComparison.OrdinalIgnoreCase)) return true;
            return false;
        }

        /// <summary>The message of a refused request; 401 carries no detail.</summary>
        static string Refusal(ErrorKind kind)
        {
            switch (kind)
            {
                case ErrorKind.InvalidRequest: return "the Host header must name this server";
                case ErrorKind.Forbidden: return "browser requests are refused";
                case ErrorKind.Unauthorized: return "unauthorized";
                case ErrorKind.NotFound: return "no such endpoint";
                case ErrorKind.MethodNotAllowed: return "method not allowed";
                case ErrorKind.UnsupportedMedia: return "a POST body must be application/json";
                case ErrorKind.LengthRequired: return "a POST needs a Content-Length";
                case ErrorKind.TooLarge: return "the body is over 1 MiB";
                default: return kind.ToString();
            }
        }

        internal static ApiException Internal(Exception e)
        {
            string message = e.Message ?? "";
            int nl = message.IndexOfAny(new[] { '\r', '\n' });
            return new ApiException(ErrorKind.Internal, e.GetType().Name + ": " + (nl < 0 ? message : message.Substring(0, nl)));
        }

        // --- capture ---

        const int CaptureWaitMs = 10000;

        sealed class Picture
        {
            public byte[] Jpg;
            public CaptureInfo Info;
        }

        /// <summary>The picture a request thread's Answer made, for its Handle.</summary>
        static readonly System.Threading.ThreadLocal<Picture> capture = new System.Threading.ThreadLocal<Picture>();

        static Picture CaptureAnswer(Dictionary<string, string> query)
        {
            var args = CaptureArgs.FromQuery(query);
            var gate = new System.Threading.ManualResetEventSlim(false);
            byte[] jpg = null;
            CaptureInfo info = null;
            Exception error = null;
            Capturer.Request(args.Size, args.Quality, args.Hud, (j, i, e) =>
            {
                jpg = j; info = i; error = e;
                gate.Set();
            });
            if (!gate.Wait(CaptureWaitMs)) throw new ApiException(ErrorKind.Timeout, "no picture within 10 s (is the game drawing frames?)", true);
            if (error is ApiException api) throw api;
            if (error != null) throw Internal(error);
            if (jpg == null || info == null) throw new ApiException(ErrorKind.Internal, "the capture made no picture");
            return new Picture { Jpg = jpg, Info = info };
        }

        static void SendCapture(HttpListenerResponse res, Picture p)
        {
            try
            {
                res.StatusCode = 200;
                res.ContentType = "image/jpeg";
                res.AddHeader("Cache-Control", "no-store");
                res.AddHeader("X-Content-Type-Options", "nosniff");
                res.AddHeader("X-Frame", p.Info.Frame.ToString(System.Globalization.CultureInfo.InvariantCulture));
                res.AddHeader("X-Game-Time", p.Info.GameTime.HasValue ? p.Info.GameTime.Value.ToString("0.###", System.Globalization.CultureInfo.InvariantCulture) : "");
                res.AddHeader("X-Capture-Path", p.Info.Path);
                res.ContentLength64 = p.Jpg.Length;
                res.OutputStream.Write(p.Jpg, 0, p.Jpg.Length);
            }
            catch (Exception)
            {
                // the client went away; nothing to tell it.
            }
            finally
            {
                try { res.Close(); }
                catch (Exception) { }
            }
        }

        static void Send(HttpListenerResponse res, int status, string body)
        {
            try
            {
                var bytes = Encoding.UTF8.GetBytes(body);
                res.StatusCode = status;
                res.ContentType = "application/json; charset=utf-8";
                res.AddHeader("Cache-Control", "no-store");
                res.AddHeader("X-Content-Type-Options", "nosniff");
                res.ContentLength64 = bytes.Length;
                res.OutputStream.Write(bytes, 0, bytes.Length);
            }
            catch (Exception)
            {
                // the client went away; nothing to tell it.
            }
            finally
            {
                try { res.Close(); }
                catch (Exception) { }
            }
        }
    }
}
