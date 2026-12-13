using System;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class RequestRulesTests
    {
        const string tok = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";   // 43 chars

        public static void Run()
        {
            T.Equal("token_fixture_length", 43, tok.Length);
            var rules = new RequestRules(17630, tok);
            RouteId id = default;
            string p = null;
            ErrorKind? K(string m, string path, string host = "127.0.0.1:17630", string auth = "Bearer " + tok, string origin = null, bool sec = false, string ct = null, long len = 0)
                => rules.Check(new RequestInfo { Method = m, Path = path, Host = host, Authorization = auth, Origin = origin, HasSecFetch = sec, ContentType = ct, ContentLength = len }, out id, out p);

            // The plan's rows.
            T.Equal("host_localhost_400", ErrorKind.InvalidRequest, K("GET", "/v1/hello", host: "localhost:17630"));
            T.Equal("host_wrong_port_400", ErrorKind.InvalidRequest, K("GET", "/v1/hello", host: "127.0.0.1:17631"));
            T.Equal("origin_403_before_auth", ErrorKind.Forbidden, K("GET", "/v1/hello", auth: "Bearer nope", origin: "http://evil.test"));
            T.Equal("secfetch_403", ErrorKind.Forbidden, K("GET", "/v1/hello", sec: true));
            T.Equal("auth_missing_401", ErrorKind.Unauthorized, K("GET", "/v1/hello", auth: null));
            T.Equal("auth_basic_401", ErrorKind.Unauthorized, K("GET", "/v1/hello", auth: "Basic " + tok));
            T.Equal("auth_scheme_case_ok", null, K("GET", "/v1/hello", auth: "bearer " + tok));
            T.Equal("unknown_path_401_without_auth", ErrorKind.Unauthorized, K("GET", "/v2/x", auth: null));
            T.Equal("unknown_404", ErrorKind.NotFound, K("GET", "/v2/x"));
            T.Equal("call_get_405", ErrorKind.MethodNotAllowed, K("GET", "/v1/call"));
            T.Equal("options_405", ErrorKind.MethodNotAllowed, K("OPTIONS", "/v1/hello"));
            T.Equal("post_text_415", ErrorKind.UnsupportedMedia, K("POST", "/v1/call", ct: "text/plain", len: 2));
            T.Equal("post_no_len_411", ErrorKind.LengthRequired, K("POST", "/v1/call", ct: "application/json", len: -1));
            T.Equal("post_big_413", ErrorKind.TooLarge, K("POST", "/v1/call", ct: "application/json; charset=utf-8", len: 1048577));
            T.Equal("post_max_ok", null, K("POST", "/v1/call", ct: "application/json", len: 1048576));
            T.Check("job_route_param", K("GET", "/v1/jobs/j17") == null && id == RouteId.Job && p == "j17");
            T.Check("fixed_time", Tokens.FixedTimeEquals(tok, tok) && !Tokens.FixedTimeEquals(tok, tok.Substring(1) + "b") && !Tokens.FixedTimeEquals(tok, "a") && !Tokens.FixedTimeEquals(null, tok));

            // Every ErrorKind's HTTP status and wire name (PROTOCOL section 2).
            var kinds = Enum.GetValues(typeof(ErrorKind)).Cast<ErrorKind>().ToList();
            T.Equal("status_map", "400,401,403,404,405,409,411,413,412,415,429,500,503,504,200", string.Join(",", kinds.Select(ApiErrors.Status)));
            T.Equal("wire_map", "invalid_request,unauthorized,forbidden,not_found,method_not_allowed,conflict,too_large,too_large,precondition_failed,unsupported_media,busy,internal,unavailable,timeout,cancelled",
                string.Join(",", kinds.Select(ApiErrors.Wire)));

            // The checks run in PROTOCOL order: a request that fails all of them gets the Host answer.
            T.Equal("order_host_first", ErrorKind.InvalidRequest, K("OPTIONS", "/v2/x", host: "evil.test", auth: null, origin: "http://evil.test", sec: true));
            T.Equal("order_origin_before_auth_and_route", ErrorKind.Forbidden, K("OPTIONS", "/v2/x", auth: null, origin: "null"));
            T.Equal("auth_extra_space_401", ErrorKind.Unauthorized, K("GET", "/v1/hello", auth: "Bearer  " + tok));
            T.Equal("auth_no_token_rules_401", ErrorKind.Unauthorized,
                new RequestRules(17630, null).Check(new RequestInfo { Method = "GET", Path = "/v1/hello", Host = "127.0.0.1:17630", Authorization = "Bearer " }, out id, out p));
            T.Equal("auth_empty_token_rules_401", ErrorKind.Unauthorized,
                new RequestRules(17630, "").Check(new RequestInfo { Method = "GET", Path = "/v1/hello", Host = "127.0.0.1:17630", Authorization = "Bearer " }, out id, out p));
            T.Equal("host_missing_400", ErrorKind.InvalidRequest, K("GET", "/v1/hello", host: null));

            // Every route, with its method and parameter.
            var routes = new[]
            {
                ("GET", "/v1/hello", RouteId.Hello, (string)null), ("GET", "/v1/health", RouteId.Health, null),
                ("GET", "/v1/commands", RouteId.Commands, null), ("POST", "/v1/call", RouteId.Call, null),
                ("GET", "/v1/jobs/j3", RouteId.Job, "j3"), ("POST", "/v1/jobs/j3/cancel", RouteId.JobCancel, "j3"),
                ("GET", "/v1/events", RouteId.Events, null), ("GET", "/v1/logs", RouteId.Logs, null),
                ("POST", "/v1/lease", RouteId.Lease, null), ("GET", "/v1/capture", RouteId.Capture, null),
                ("POST", "/v1/quit", RouteId.Quit, null),
            };
            T.Check("routes_all", routes.All(r => Routes.Match(r.Item1, r.Item2, out var rid, out var rp) == null && rid == r.Item3 && rp == r.Item4),
                string.Join("; ", routes.Where(r => !(Routes.Match(r.Item1, r.Item2, out var rid, out var rp) == null && rid == r.Item3 && rp == r.Item4)).Select(r => r.Item1 + " " + r.Item2)));
            T.Equal("route_misses", "405,405,404,404,404,404,404,405,405",
                string.Join(",", new[]
                {
                    Routes.Match("POST", "/v1/hello", out id, out p), Routes.Match("GET", "/v1/jobs/j1/cancel", out id, out p),
                    Routes.Match("GET", "/v1/jobs/", out id, out p), Routes.Match("GET", "/v1/jobs/j1/x", out id, out p),
                    Routes.Match("GET", "/v1/hello/", out id, out p), Routes.Match("GET", "/V1/hello", out id, out p),
                    Routes.Match("GET", "/v1/jobs/a b", out id, out p), Routes.Match("get", "/v1/hello", out id, out p),
                    Routes.Match("OPTIONS", "/v2/x", out id, out p),
                }.Select(k => ApiErrors.Status(k.Value))));
            T.Equal("post_media_type_case", null, K("POST", "/v1/call", ct: "Application/JSON", len: 2));
            T.Equal("post_media_type_prefix_415", ErrorKind.UnsupportedMedia, K("POST", "/v1/call", ct: "application/jsonp", len: 2));
            T.Equal("post_no_media_type_415", ErrorKind.UnsupportedMedia, K("POST", "/v1/call", ct: null, len: 2));
            T.Equal("get_ignores_body_rules", null, K("GET", "/v1/events", ct: null, len: -1));

            // Query strings: '+' is a space, %XX is decoded, a bare key is an empty value.
            var q = Query.Parse("?after=5&kinds=a%2Cb&x=&y&z=c+d&&after=6");
            T.Equal("query_parse", "6|a,b||c d|4", q["after"] + "|" + q["kinds"] + "|" + q["x"] + q["y"] + "|" + q["z"] + "|" + (q.Count - 1));
            T.Equal("query_empty", 0, Query.Parse(null).Count + Query.Parse("").Count + Query.Parse("?").Count);

            // Tokens: 43 base64url characters (a 22-character nonce with the length argument).
            T.Check("token_well_formed",
                Tokens.IsWellFormed("abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123-_Q")
                && !Tokens.IsWellFormed(tok.Substring(1)) && !Tokens.IsWellFormed(tok + "a") && !Tokens.IsWellFormed(null)
                && !Tokens.IsWellFormed(tok.Substring(1) + "=") && !Tokens.IsWellFormed(tok.Substring(1) + "+") && !Tokens.IsWellFormed(tok.Substring(1) + "/")
                && Tokens.IsWellFormed(new string('n', 22), 22) && !Tokens.IsWellFormed(new string('n', 21), 22));

            // The error envelope.
            T.Equal("envelope_with_job", "{\"ok\":false,\"error\":{\"kind\":\"precondition_failed\",\"message\":\"no player body\",\"retryable\":true,\"data\":{}},\"job\":{\"id\":\"j17\",\"state\":\"failed\"}}",
                ApiErrors.Envelope(new ApiException(ErrorKind.PreconditionFailed, "no player body", retryable: true), Json.Parse("{\"id\":\"j17\",\"state\":\"failed\"}")));
            T.Equal("envelope_without_job", "{\"ok\":false,\"error\":{\"kind\":\"too_large\",\"message\":\"no Content-Length\",\"retryable\":false,\"data\":{\"max\":1048576}}}",
                ApiErrors.Envelope(new ApiException(ErrorKind.LengthRequired, "no Content-Length", data: Json.Parse("{\"max\":1048576}"))));
            T.Check("retryable_defaults", new ApiException(ErrorKind.Busy, "queue full").Retryable && new ApiException(ErrorKind.Unavailable, "stalled").Retryable
                && !new ApiException(ErrorKind.InvalidRequest, "bad").Retryable && !new ApiException(ErrorKind.Busy, "x", retryable: false).Retryable);

            // ArgReader: every bad value is InvalidRequest with data {arg, want}.
            T.Check("args_int_range", Throws<ApiException>(() => Args("{\"count\":0}").Int("count", min: 1, max: 50),
                e => e.Kind == ErrorKind.InvalidRequest && ((JsonObject)e.Data).Str("arg") == "count" && ((JsonObject)e.Data).Has("want")));
            T.Check("args_unknown", Throws<ApiException>(() => { var r = Args("{\"cuont\":3}"); r.Int("count", def: 1); r.Done(); },
                e => e.Kind == ErrorKind.InvalidRequest && e.Message.Contains("cuont") && ((JsonObject)e.Data).Str("arg") == "cuont"));
            var ok = Args("{\"master\":\"Lemurian\",\"count\":3,\"god\":true,\"spread\":2.5,\"team\":\"Monster\",\"at\":[1,2.5,-3],\"tags\":[\"a\",\"b\"]}");
            T.Check("args_values",
                ok.Str("master", required: true) == "Lemurian" && ok.Int("count", min: 1, max: 50) == 3 && ok.Bool("god")
                && ok.Num("spread", min: 0, max: 10) == 2.5 && ok.Enum("team", new[] { "Monster", "Player", "Neutral" }, "Monster") == "Monster"
                && ok.Vec3("at").SequenceEqual(new[] { 1, 2.5, -3 }) && ok.List("tags").SequenceEqual(new[] { "a", "b" }));
            T.Check("args_all_read_done_ok", !Throws<Exception>(() => ok.Done()));
            var empty = Args(null);
            T.Check("args_defaults",
                empty.Str("master", def: "x") == "x" && empty.Int("count", def: 4) == 4 && !empty.Bool("god") && empty.Num("spread", def: 1.5) == 1.5
                && empty.Enum("team", new[] { "Monster" }, "Monster") == "Monster" && empty.Vec3("at") == null && empty.List("tags") == null
                && !Throws<Exception>(() => empty.Done()));
            var bad = new Func<ArgReader, object>[]
            {
                r => r.Str("frac"), r => r.Int("frac"), r => r.Int("s"), r => r.Bool("s"), r => r.Num("s"),
                r => r.Enum("s", new[] { "a", "b" }, "a"), r => r.Vec3("two"), r => r.Vec3("s"), r => r.List("mixed"), r => r.Num("big", max: 10),
            };
            var accepted = Enumerable.Range(0, bad.Length).Where(i => !Throws<ApiException>(
                () => bad[i](Args("{\"s\":\"x\",\"frac\":1.5,\"two\":[1,2],\"mixed\":[\"a\",1],\"big\":11}")),
                e => e.Kind == ErrorKind.InvalidRequest && ((JsonObject)e.Data).Has("arg") && ((JsonObject)e.Data).Has("want"))).ToList();
            T.Check("args_bad_values", accepted.Count == 0, "accepted bad value #" + string.Join(", #", accepted));
            // The echoed value is cut at 60 UTF-16 units; the cut must not split a surrogate pair.
            foreach (int lead in new[] { 57, 58, 59 })
            {
                string value = new string('a', lead) + "\ud83d\ude00" + new string('b', 20);
                var args = new JsonObject();
                args["s"] = new JsonString(value);
                string message = null;
                Throws<ApiException>(() => new ArgReader(args, "spawn").Int("s"), e => { message = e.Message; return true; });
                bool whole = message != null && Enumerable.Range(0, message.Length).All(i =>
                    char.IsHighSurrogate(message[i]) ? i + 1 < message.Length && char.IsLowSurrogate(message[i + 1])
                    : !char.IsLowSurrogate(message[i]) || (i > 0 && char.IsHighSurrogate(message[i - 1])));
                T.Check("args_bad_value_cut_keeps_pairs_whole_" + lead, whole && message.EndsWith("..."), message);
            }
            T.Check("args_required_missing", Throws<ApiException>(() => Args("{}").Str("master", required: true), e => ((JsonObject)e.Data).Str("arg") == "master"));
            T.Check("args_null_is_missing", Args("{\"count\":null}").Int("count", def: 9) == 9);

            // Object, array and either-type args: act's steps, run.start's loadout and rules, spawn's around.
            var nested = Args("{\"steps\":[{\"tap\":\"jump\"},{\"wait\":0.5}],\"loadout\":{\"skin\":1},\"around\":\"player\"}");
            T.Check("args_obj_arr_raw",
                nested.Arr("steps", required: true).Count == 2 && ((JsonObject)nested.Arr("steps")[0]).Str("tap") == "jump"
                && nested.Obj("loadout").Has("skin") && nested.Raw("around") is JsonString
                && !Throws<Exception>(() => nested.Done()));
            var none = Args(null);
            T.Check("args_obj_arr_raw_absent", none.Obj("rules") == null && none.Arr("steps") == null && none.Raw("around") == null
                && !Throws<Exception>(() => none.Done()));
            T.Check("args_obj_arr_wrong_type",
                Throws<ApiException>(() => Args("{\"steps\":{\"tap\":\"jump\"}}").Arr("steps"), e => ((JsonObject)e.Data).Str("arg") == "steps")
                && Throws<ApiException>(() => Args("{\"rules\":[1]}").Obj("rules"), e => ((JsonObject)e.Data).Str("arg") == "rules")
                && Throws<ApiException>(() => Args("{}").Raw("around", required: true), e => ((JsonObject)e.Data).Str("arg") == "around"));

            // A command whose own parser checks every name takes the whole object, so Done refuses none of them.
            var taken = Args("{\"vulnerable\":true,\"for_s\":0.5}");
            T.Check("args_taken_whole_are_known", taken.TakeAll().Has("vulnerable") && !Throws<Exception>(() => taken.Done()));
            T.Check("args_nobody_read_are_refused",
                Throws<ApiException>(() => Args("{\"x\":1}").Done(), e => e.Message == "unknown arg 'x' for spawn; it takes no args"));
        }

        static ArgReader Args(string json) => new ArgReader(json == null ? null : (JsonObject)Json.Parse(json), "spawn");
    }
}
