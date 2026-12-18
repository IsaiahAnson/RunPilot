using System;
using System.Globalization;
using System.IO;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class SessionGateTests
    {
        const string Dll = @"C:\lab\profiles\smoke\BepInEx\patchers\RunPilot\RunPilot.Guard.dll";
        const string SessionPath = @"C:\lab\runs\r1\session.json";
        const string Marker = @"C:\lab\profiles\smoke\runpilot.profile.json";
        static readonly string Tok = new string('t', 43);
        static readonly string Nonce = new string('n', 22);
        static readonly DateTimeOffset Now = new DateTimeOffset(2026, 12, 9, 4, 30, 0, TimeSpan.FromHours(-5));

        public static void Run()
        {
            // The plan's rows.
            T.Check("gate_ok", Eval().Ok, Eval().Reason);
            T.Equal("gate_not_lab_path", "the guard isn't in a lab profile", Eval(dll: @"C:\x\BepInEx\patchers\RunPilot\RunPilot.Guard.dll").Reason);
            T.Equal("gate_wrong_folder", "the guard isn't in a lab profile", Eval(dll: @"C:\lab\profiles\smoke\BepInEx\patchers\Other\RunPilot.Guard.dll").Reason);
            T.Equal("gate_no_marker", "the profile has no runpilot.profile.json", Eval(marker: false).Reason);
            T.Equal("gate_no_flag", "no --runpilot flag", Eval(args: new[] { "x.exe" }).Reason);
            T.Equal("gate_two_flags", "more than one --runpilot flag", Eval(args: new[] { "x.exe", "--runpilot", @"C:\lab\runs\r1\session.json", "--runpilot", @"C:\lab\runs\r2\session.json" }).Reason);
            T.Equal("gate_no_path", "no session path after --runpilot", Eval(args: new[] { "x.exe", "--runpilot" }).Reason);
            T.Equal("gate_outside_runs", "the session isn't in the lab's runs folder", Eval(args: new[] { "x.exe", "--runpilot", @"C:\lab\profiles\smoke\session.json" }).Reason);
            T.Equal("gate_dotdot", "the session isn't in the lab's runs folder", Eval(args: new[] { "x.exe", "--runpilot", @"C:\lab\runs\..\..\x\r1\session.json" }).Reason);
            T.Equal("gate_unreadable", "the session file can't be read", Eval(readThrows: true).Reason);
            T.Equal("gate_protocol", "session protocol 2 isn't 1", Eval(protocol: 2).Reason);
            T.Equal("gate_stale", "the session is older than 5 minutes", Eval(createdAgo: TimeSpan.FromMinutes(6)).Reason);
            T.Check("gate_fresh", Eval(createdAgo: TimeSpan.FromMinutes(4)).Ok);
            T.Equal("gate_future", "the session was created in the future", Eval(createdAgo: TimeSpan.FromMinutes(-2)).Reason);
            T.Equal("gate_root_mismatch", "the session names another BepInEx root", Eval(sessionRoot: @"C:\lab\profiles\other\BepInEx").Reason);
            T.Equal("gate_lab_mismatch", "the session names another lab", Eval(sessionLab: @"D:\lab").Reason);
            T.Equal("gate_token", "the session token is malformed", Eval(token: "short").Reason);
            T.Equal("gate_nonce", "the session nonce is malformed", Eval(nonce: "x").Reason);
            T.Check("gate_case_paths", Eval(dll: @"c:\LAB\profiles\smoke\BepInEx\patchers\RunPilot\RunPilot.Guard.dll").Ok);
            T.Check("scrub_drops_token", ScrubKeepsOthers());
            T.Check("session_optional_fields", OptionalFieldsOk());
            T.Equal("plugin_inert", PluginMode.Inert, SessionGate.ForPlugin(false, null, null).mode);
            T.Equal("plugin_exit_unguarded", PluginMode.Exit, SessionGate.ForPlugin(true, null, null).mode);
            T.Equal("plugin_arm", PluginMode.Arm, SessionGate.ForPlugin(true, new string('n', 22), @"C:\lab\runs\r1").mode);

            // Boundaries: exactly 5 minutes old and exactly 1 minute ahead still pass.
            T.Check("gate_age_boundary", Eval(createdAgo: TimeSpan.FromMinutes(5)).Ok && Eval(createdAgo: TimeSpan.FromMinutes(-1)).Ok);
            T.Equal("gate_age_past_boundary", "the session is older than 5 minutes|the session was created in the future",
                Eval(createdAgo: TimeSpan.FromSeconds(301)).Reason + "|" + Eval(createdAgo: TimeSpan.FromSeconds(-61)).Reason);

            // The guard's place: his own profiles (named like "Default") are never lab profiles.
            T.Equal("gate_profile_name", "the guard isn't in a lab profile", Eval(dll: @"C:\lab\profiles\Default\BepInEx\patchers\RunPilot\RunPilot.Guard.dll").Reason);
            T.Equal("gate_profile_name_long", "the guard isn't in a lab profile", Eval(dll: @"C:\lab\profiles\" + new string('a', 33) + @"\BepInEx\patchers\RunPilot\RunPilot.Guard.dll").Reason);
            T.Equal("gate_profile_name_dash_first", "the guard isn't in a lab profile", Eval(dll: @"C:\lab\profiles\-smoke\BepInEx\patchers\RunPilot\RunPilot.Guard.dll").Reason);
            T.Equal("gate_lab_at_root", "the guard isn't in a lab profile", Eval(dll: @"C:\profiles\smoke\BepInEx\patchers\RunPilot\RunPilot.Guard.dll").Reason);
            T.Equal("gate_dll_name", "the guard isn't in a lab profile", Eval(dll: @"C:\lab\profiles\smoke\BepInEx\patchers\RunPilot\Other.dll").Reason);
            T.Equal("gate_dll_null", "the guard isn't in a lab profile", Eval(dll: null).Reason);
            var ok = Eval();
            T.Equal("gate_result_paths", @"C:\lab|C:\lab\profiles\smoke|C:\lab\profiles\smoke\BepInEx|C:\lab\runs\r1\session.json|r1",
                ok.LabRoot + "|" + ok.ProfileDir + "|" + ok.BepInExRoot + "|" + ok.SessionPath + "|" + ok.Session?.RunId);
            T.Check("gate_failure_keeps_known_paths", Eval(protocol: 2).SessionPath == SessionPath && Eval(marker: false).LabRoot == @"C:\lab");

            // The flag and the session path.
            T.Equal("gate_empty_path", "no session path after --runpilot", Eval(args: new[] { "x.exe", "--runpilot", "" }).Reason);
            T.Equal("gate_session_name", "the session isn't in the lab's runs folder", Eval(args: new[] { "x.exe", "--runpilot", @"C:\lab\runs\r1\other.json" }).Reason);
            T.Equal("gate_runs_no_id", "the session isn't in the lab's runs folder", Eval(args: new[] { "x.exe", "--runpilot", @"C:\lab\runs\session.json" }).Reason);
            T.Equal("gate_runs_nested", "the session isn't in the lab's runs folder", Eval(args: new[] { "x.exe", "--runpilot", @"C:\lab\runs\r1\x\session.json" }).Reason);
            T.Check("gate_flag_anywhere", Eval(args: new[] { "x.exe", "-screen-width", "1280", "--runpilot", SessionPath, "-popupwindow" }).Ok);
            T.Equal("gate_no_args", "no --runpilot flag", Eval(args: new string[0]).Reason);

            // Fields the session must agree on, and malformed files.
            T.Equal("gate_rundir_mismatch", "the session names another run folder", Eval(sessionRunDir: @"C:\lab\runs\r2").Reason);
            T.Check("gate_trailing_separators", Eval(sessionLab: @"C:\lab\", sessionRoot: @"C:\lab\profiles\smoke\BepInEx\", sessionRunDir: @"C:\lab\runs\r1\").Ok);
            T.Check("gate_malformed_json", (Eval(raw: "{not json").Reason ?? "").StartsWith("the session file is malformed", StringComparison.Ordinal));
            T.Check("gate_malformed_field", (Eval(raw: SessionJson(skip: "port")).Reason ?? "").StartsWith("the session file is malformed", StringComparison.Ordinal));
            T.Check("gate_empty_file", (Eval(raw: "").Reason ?? "").StartsWith("the session file is malformed", StringComparison.Ordinal));

            // SessionFile.Parse: every field, required fields, types and timestamps.
            var s = SessionFile.Parse(SessionJson().Replace("\"consoleAllow\":[]", "\"consoleAllow\":[\"a\",\"b\"]").Replace("\"selftest\":false", "\"selftest\":true"));
            T.Equal("session_fields",
                "1|r1|" + Nonce + "|" + Tok + @"|C:\lab|C:\lab\profiles\smoke\BepInEx|C:\lab\runs\r1|C:\lab\runs\r1\cloud|C:\lab\runs\r1\persist|0f8fad5b-d9cb-469f-a165-70867728950e|17630|5000|1280|720|10|657442|com.Mentalize.RunPilot=0.2.0|2|True",
                string.Join("|", s.Protocol, s.RunId, s.Nonce, s.Token, s.LabRoot, s.BepInExRoot, s.RunDir, s.CloudDir, s.PersistDir, s.TestProfileGuid,
                    s.Port, s.LeaseTtlMs, s.Width, s.Height, s.OrphanExitMinutes.ToString(CultureInfo.InvariantCulture), s.ReturnFocusHwnd,
                    string.Join(",", s.ExpectPlugins.Select(kv => kv.Key + "=" + kv.Value)), s.ConsoleAllow.Length, s.SelfTest));
            T.Check("session_created", s.Created == Now - TimeSpan.FromMinutes(1));
            T.Check("session_created_utc_z", SessionFile.Parse(SessionJson(created: "2026-12-09T09:29:00Z")).Created == Now - TimeSpan.FromMinutes(1));
            T.Check("session_created_no_fraction", SessionFile.Parse(SessionJson(created: "2026-12-09T04:29:00-05:00")).Created == Now - TimeSpan.FromMinutes(1));
            T.Check("session_created_needs_offset", Throws<FormatException>(() => SessionFile.Parse(SessionJson(created: "2026-12-09T04:29:00"))));
            T.Check("session_missing_field", Throws<FormatException>(() => SessionFile.Parse(SessionJson(skip: "testProfileGuid")), e => e.Message.Contains("testProfileGuid")));
            T.Check("session_wrong_type", Throws<FormatException>(() => SessionFile.Parse(SessionJson().Replace("\"port\":17630", "\"port\":\"17630\"")), e => e.Message.Contains("port")));
            T.Check("session_port_range", Throws<FormatException>(() => SessionFile.Parse(SessionJson().Replace("\"port\":17630", "\"port\":70000"))));
            T.Check("session_not_object", Throws<FormatException>(() => SessionFile.Parse("[1]")));
            T.Check("session_bad_json", Throws<JsonException>(() => SessionFile.Parse("{")));
            T.Check("session_console_allow", SessionFile.Parse(SessionJson().Replace("\"consoleAllow\":[]", "\"consoleAllow\":[\"mod_cmd\"]")).ConsoleAllow.SequenceEqual(new[] { "mod_cmd" }));
            T.Check("session_console_allow_type", Throws<FormatException>(() => SessionFile.Parse(SessionJson().Replace("\"consoleAllow\":[]", "\"consoleAllow\":[1]"))));
            T.Check("session_unknown_keys_ignored", SessionFile.Parse(SessionJson().Replace("\"protocol\":1,", "\"protocol\":1,\"later\":{\"x\":1},")).Port == 17630);
            T.Check("session_null_optional", SessionFile.Parse(SessionJson().Replace("\"returnFocusHwnd\":657442", "\"returnFocusHwnd\":null")).ReturnFocusHwnd == 0);
            T.Equal("session_defaults_game_connector", "ror2|unity-bepinex5", s.Game + "|" + s.Connector);
            var repoSess = SessionFile.Parse(SessionJson()
                .Replace("\"protocol\":1,", "\"protocol\":1,\"game\":\"repo\",\"connector\":\"unity-bepinex5\",\"adapter\":null,")
                .Replace("\"testProfileGuid\":\"0f8fad5b-d9cb-469f-a165-70867728950e\"", "\"testProfileGuid\":\"\""));
            // A session for another game states its adapter, null for none: a bridge that leaves it out must not
            // give the game no lobby checks without a word.
            T.Check("session_game_without_adapter_refused", Throws<FormatException>(() => SessionFile.Parse(SessionJson()
                .Replace("\"protocol\":1,", "\"protocol\":1,\"game\":\"repo\",\"connector\":\"unity-bepinex5\",")
                .Replace("\"testProfileGuid\":\"0f8fad5b-d9cb-469f-a165-70867728950e\"", "\"testProfileGuid\":\"\""))));
            T.Equal("session_multigame_fields", "repo|unity-bepinex5|", repoSess.Game + "|" + repoSess.Connector + "|" + repoSess.TestProfileGuid);
            // As on main: a session without the test profile's GUID is refused, so RoR2 never starts on a real profile.
            T.Check("session_null_test_profile_refused", Throws<FormatException>(() => SessionFile.Parse(SessionJson()
                .Replace("\"testProfileGuid\":\"0f8fad5b-d9cb-469f-a165-70867728950e\"", "\"testProfileGuid\":null"))));
            // The adapter is the one file the session names, or none.
            T.Equal("session_adapter_default", "", s.Adapter);
            T.Equal("session_adapter_null", "", SessionFile.Parse(SessionJson().Replace("\"protocol\":1,", "\"protocol\":1,\"adapter\":null,")).Adapter);
            T.Equal("session_adapter_named", "RunPilot.Adapter.REPO.dll",
                SessionFile.Parse(SessionJson().Replace("\"protocol\":1,", "\"protocol\":1,\"adapter\":\"RunPilot.Adapter.REPO.dll\",")).Adapter);
            string[] badAdapters = { "..\\\\RunPilot.Adapter.X.dll", "Other.dll", "RunPilot.Adapter.X.exe", "RunPilot.Adapter..dll", "sub/RunPilot.Adapter.X.dll", "" };
            for (int i = 0; i < badAdapters.Length; i++)
            {
                string bad = badAdapters[i];
                T.Check("session_adapter_bad_" + i, Throws<FormatException>(() => SessionFile.Parse(SessionJson()
                    .Replace("\"protocol\":1,", "\"protocol\":1,\"adapter\":\"" + bad + "\","))));
            }
            T.Check("session_bad_game_type", Throws<FormatException>(() => SessionFile.Parse(SessionJson().Replace("\"protocol\":1,", "\"protocol\":1,\"game\":123,"))));

            // Plugin decision edge cases: the guard's AppDomain data must be complete.
            T.Equal("plugin_exit_bad_nonce", PluginMode.Exit, SessionGate.ForPlugin(true, "x", @"C:\lab\runs\r1").mode);
            T.Equal("plugin_exit_no_rundir", PluginMode.Exit, SessionGate.ForPlugin(true, new string('n', 22), "").mode);
            T.Check("plugin_reasons", SessionGate.ForPlugin(true, null, null).reason != null && SessionGate.ForPlugin(true, Nonce, @"C:\lab\runs\r1").reason == null);
        }

        static GateResult Eval(string dll = Dll, bool marker = true, string[] args = null, bool readThrows = false, int protocol = 1,
            TimeSpan? createdAgo = null, string sessionRoot = @"C:\lab\profiles\smoke\BepInEx", string sessionLab = @"C:\lab",
            string sessionRunDir = @"C:\lab\runs\r1", string token = null, string nonce = null, string raw = null)
        {
            string json = raw ?? SessionJson(protocol, Created(createdAgo ?? TimeSpan.FromMinutes(1)), sessionLab, sessionRoot, sessionRunDir, token ?? Tok, nonce ?? Nonce);
            return SessionGate.ForGuard(args ?? new[] { "Risk of Rain 2.exe", "--runpilot", SessionPath }, dll,
                path => marker && string.Equals(path, Marker, StringComparison.OrdinalIgnoreCase),
                path =>
                {
                    if (readThrows) throw new IOException("the file is locked");
                    if (!string.Equals(path, SessionPath, StringComparison.OrdinalIgnoreCase)) throw new FileNotFoundException(path);
                    return json;
                },
                Now);
        }

        static string Created(TimeSpan ago) => (Now - ago).ToString("yyyy-MM-dd'T'HH:mm:ss.fffzzz", CultureInfo.InvariantCulture);

        /// <summary>A protocol-1 session like the bridge writes; skip leaves one key out.</summary>
        static string SessionJson(int protocol = 1, string created = null, string lab = @"C:\lab", string root = @"C:\lab\profiles\smoke\BepInEx",
            string runDir = @"C:\lab\runs\r1", string token = null, string nonce = null, bool optional = true, double orphan = 10, long hwnd = 657442, string skip = null)
        {
            var w = new JsonWriter();
            void Str(string key, string value) { if (key == skip) return; w.Name(key); w.Value(value); }
            void Int(string key, long value) { if (key == skip) return; w.Name(key); w.Value(value); }
            w.BeginObject();
            Int("protocol", protocol);
            Str("runId", "r1");
            Str("created", created ?? Created(TimeSpan.FromMinutes(1)));
            Str("nonce", nonce ?? Nonce);
            Str("token", token ?? Tok);
            Str("labRoot", lab);
            Str("bepinexRoot", root);
            Str("runDir", runDir);
            Str("cloudDir", @"C:\lab\runs\r1\cloud");
            Str("persistDir", @"C:\lab\runs\r1\persist");
            Str("testProfileGuid", "0f8fad5b-d9cb-469f-a165-70867728950e");
            Int("port", 17630);
            Int("leaseTtlMs", 5000);
            if (skip != "orphanExitMinutes") { w.Name("orphanExitMinutes"); w.Value(orphan); }
            if (optional)
            {
                w.Name("consoleAllow"); w.BeginArray(); w.EndArray();
                w.Name("selftest"); w.Value(false);
            }
            w.Name("window"); w.BeginObject(); w.Name("width"); w.Value(1280L); w.Name("height"); w.Value(720L); w.EndObject();
            if (optional) Int("returnFocusHwnd", hwnd);
            w.Name("expectPlugins"); w.BeginArray();
            w.BeginObject(); w.Name("guid"); w.Value("com.Mentalize.RunPilot"); w.Name("version"); w.Value("0.2.0"); w.EndObject();
            w.EndArray();
            w.EndObject();
            return w.ToString();
        }

        /// <summary>WithoutToken parses, has no "token", and keeps every other key, in order, with the same value.</summary>
        static bool ScrubKeepsOthers()
        {
            var before = (JsonObject)Json.Parse(SessionJson());
            var after = (JsonObject)Json.Parse(SessionFile.WithoutToken(SessionJson()));
            return before.Has("token") && !after.Has("token")
                && after.Keys.SequenceEqual(before.Keys.Where(k => k != "token"))
                && after.Keys.All(k => Json.Write(after[k]) == Json.Write(before[k]));
        }

        /// <summary>No consoleAllow, selftest or returnFocusHwnd: empty, false and 0; orphanExitMinutes 0.25 and a
        /// returnFocusHwnd past int range parse exactly.</summary>
        static bool OptionalFieldsOk()
        {
            var bare = SessionFile.Parse(SessionJson(optional: false));
            var odd = SessionFile.Parse(SessionJson(orphan: 0.25, hwnd: 2147483648L));
            return bare.ConsoleAllow != null && bare.ConsoleAllow.Length == 0 && !bare.SelfTest && bare.ReturnFocusHwnd == 0
                && odd.OrphanExitMinutes == 0.25 && odd.ReturnFocusHwnd == 2147483648L;
        }
    }
}
