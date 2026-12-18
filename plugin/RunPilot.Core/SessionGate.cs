using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;

// The guard compiles this file, Json.cs and Tokens.cs in as source (Task 13), so it uses nothing outside netstandard2.1.
namespace RunPilot.Core
{
    /// <summary>runs\&lt;id&gt;\session.json, the launch handshake of PROTOCOL section 1.</summary>
    public sealed class SessionFile
    {
        public int Protocol;
        public string Game, Connector;
        /// <summary>The adapter file next to the Unity host that this run loads ("RunPilot.Adapter.X.dll"), or "".</summary>
        public string Adapter;
        public string RunId, Nonce, Token, LabRoot, BepInExRoot, RunDir, CloudDir, PersistDir, TestProfileGuid;
        public int Port, LeaseTtlMs, Width, Height;
        public double OrphanExitMinutes;

        /// <summary>The window in front just before launch; 0 when absent or none.</summary>
        public long ReturnFocusHwnd;

        public DateTimeOffset Created;

        /// <summary>(guid, version) pairs.</summary>
        public List<KeyValuePair<string, string>> ExpectPlugins;

        /// <summary>Empty when absent.</summary>
        public string[] ConsoleAllow;

        /// <summary>False when absent.</summary>
        public bool SelfTest;

        // An ISO 8601 time with its offset (or Z); a time without one would be read in some unknown zone.
        static readonly string[] OffsetFormats = { "yyyy-MM-dd'T'HH:mm:sszzz", "yyyy-MM-dd'T'HH:mm:ss.FFFFFFFzzz" };
        static readonly string[] UtcFormats = { "yyyy-MM-dd'T'HH:mm:ss'Z'", "yyyy-MM-dd'T'HH:mm:ss.FFFFFFF'Z'" };

        /// <summary>Throws JsonException for text that isn't JSON, and FormatException for a missing or ill-typed
        /// field. consoleAllow, selftest and returnFocusHwnd are optional (null counts as absent); unknown keys are
        /// ignored.</summary>
        public static SessionFile Parse(string json)
        {
            if (!(Json.Parse(json) is JsonObject o)) throw new FormatException("the session isn't a JSON object");
            var s = new SessionFile
            {
                Protocol = (int)Int(o, "protocol", int.MinValue, int.MaxValue),
                Game = OptStr(o, "game", "ror2"),
                Connector = OptStr(o, "connector", "unity-bepinex5"),
                Adapter = OptStr(o, "adapter", ""),
                RunId = Str(o, "runId"),
                Created = Time(o, "created"),
                Nonce = Str(o, "nonce"),
                Token = Str(o, "token"),
                LabRoot = Str(o, "labRoot"),
                BepInExRoot = Str(o, "bepinexRoot"),
                RunDir = Str(o, "runDir"),
                CloudDir = Str(o, "cloudDir"),
                PersistDir = Str(o, "persistDir"),
                TestProfileGuid = Str(o, "testProfileGuid"),
                Port = (int)Int(o, "port", 1, 65535),
                LeaseTtlMs = (int)Int(o, "leaseTtlMs", 1, int.MaxValue),
                OrphanExitMinutes = Num(o, "orphanExitMinutes"),
            };
            if (!(o["window"] is JsonObject window)) throw Bad(o, "window", "an object {width, height}");
            if (s.Adapter.Length > 0 && !IsAdapterName(s.Adapter)) throw Bad(o, "adapter", "a RunPilot.Adapter.<name>.dll file name");
            // Another game's session states its adapter (null for none), so a missing field can't leave it without one.
            if (s.Game != "ror2" && !o.Has("adapter")) throw Bad(o, "adapter", "stated for game " + s.Game + " (null for none)");
            s.Width = (int)Int(window, "width", 1, int.MaxValue, "window.");
            s.Height = (int)Int(window, "height", 1, int.MaxValue, "window.");
            s.ExpectPlugins = Plugins(o);
            s.ConsoleAllow = Strings(o, "consoleAllow");
            s.SelfTest = o["selftest"] is JsonNull ? false : o["selftest"] is JsonBool b ? b.Value : throw Bad(o, "selftest", "true or false");
            s.ReturnFocusHwnd = o["returnFocusHwnd"] is JsonNull ? 0 : Int(o, "returnFocusHwnd", long.MinValue, long.MaxValue);
            return s;
        }

        /// <summary>The same object, keys in the same order, without "token": what the plugin writes back once it
        /// has read the token.</summary>
        public static string WithoutToken(string json)
        {
            if (!(Json.Parse(json) is JsonObject o)) throw new FormatException("the session isn't a JSON object");
            var copy = new JsonObject();
            foreach (var key in o.Keys)
                if (key != "token") copy[key] = o[key];
            return Json.Write(copy);
        }

        static string Str(JsonObject o, string key)
        {
            if (o[key] is JsonString s) return s.Value;
            throw Bad(o, key, "a string");
        }

        static string OptStr(JsonObject o, string key, string def)
        {
            if (!o.Has(key) || o[key] is JsonNull) return def;
            if (o[key] is JsonString s && !string.IsNullOrWhiteSpace(s.Value)) return s.Value;
            throw Bad(o, key, "a non-empty string");
        }

        static long Int(JsonObject o, string key, long min, long max, string prefix = "")
        {
            if (o[key] is JsonNumber n && n.Value == Math.Floor(n.Value) && n.Value >= -9223372036854775808.0 && n.Value < 9223372036854775808.0)
            {
                long v = (long)n.Value;
                if (v >= min && v <= max) return v;
            }
            string want = min == long.MinValue ? "an integer" : "an integer from " + min.ToString(CultureInfo.InvariantCulture) + " to " + max.ToString(CultureInfo.InvariantCulture);
            throw Bad(o, key, want, prefix);
        }

        static double Num(JsonObject o, string key)
        {
            if (o[key] is JsonNumber n && n.Value > 0) return n.Value;
            throw Bad(o, key, "a number above 0");
        }

        static DateTimeOffset Time(JsonObject o, string key)
        {
            string text = Str(o, key);
            if (DateTimeOffset.TryParseExact(text, OffsetFormats, CultureInfo.InvariantCulture, DateTimeStyles.None, out var t)) return t;
            if (DateTimeOffset.TryParseExact(text, UtcFormats, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out t)) return t;
            throw Bad(o, key, "an ISO 8601 time with its offset, like 2026-12-08T23:15:02-05:00");
        }

        static List<KeyValuePair<string, string>> Plugins(JsonObject o)
        {
            const string want = "a list of {guid, version}";
            if (!(o["expectPlugins"] is JsonArray list)) throw Bad(o, "expectPlugins", want);
            var result = new List<KeyValuePair<string, string>>();
            foreach (var item in list)
            {
                if (item is JsonObject p && p["guid"] is JsonString guid && p["version"] is JsonString version)
                    result.Add(new KeyValuePair<string, string>(guid.Value, version.Value));
                else
                    throw Bad(o, "expectPlugins", want);
            }
            return result;
        }

        static string[] Strings(JsonObject o, string key)
        {
            if (o[key] is JsonNull) return new string[0];
            if (!(o[key] is JsonArray list)) throw Bad(o, key, "a list of strings");
            var result = new string[list.Count];
            for (int i = 0; i < list.Count; i++)
                result[i] = list[i] is JsonString s ? s.Value : throw Bad(o, key, "a list of strings");
            return result;
        }

        /// <summary>True for a plain "RunPilot.Adapter.&lt;name&gt;.dll" file name: letters, digits, '.', '_' and '-',
        /// no folder and no "..".</summary>
        public static bool IsAdapterName(string name)
        {
            const string Prefix = "RunPilot.Adapter.", Suffix = ".dll";
            if (name == null || name.Length <= Prefix.Length + Suffix.Length || name.Contains("..")
                || !name.StartsWith(Prefix, StringComparison.Ordinal) || !name.EndsWith(Suffix, StringComparison.OrdinalIgnoreCase))
                return false;
            foreach (char c in name)
                if (!(c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '.' || c == '_' || c == '-'))
                    return false;
            return true;
        }

        static FormatException Bad(JsonObject o, string key, string want, string prefix = "")
        {
            return new FormatException(o.Has(key)
                ? "session field '" + prefix + key + "' must be " + want
                : "session field '" + prefix + key + "' is missing");
        }
    }

    /// <summary>What ForGuard decided. The paths it worked out before a failing check stay filled in, so the guard
    /// can still say where the run was.</summary>
    public sealed class GateResult
    {
        public bool Ok;
        public string Reason;
        public SessionFile Session;
        public string SessionPath, LabRoot, ProfileDir, BepInExRoot;
    }

    public enum PluginMode { Inert, Arm, Exit }

    public static class SessionGate
    {
        public const string Flag = "--runpilot";
        public static readonly TimeSpan MaxAge = TimeSpan.FromMinutes(5);
        public static readonly TimeSpan MaxAhead = TimeSpan.FromMinutes(1);

        /// <summary>The guard's checks, in PROTOCOL section 1 order; the first failure is the reason. Paths are
        /// compared after Path.GetFullPath (so '..' is resolved), without trailing separators, ignoring case.</summary>
        /// <param name="args">The process command line, the executable first.</param>
        public static GateResult ForGuard(string[] args, string guardDllPath, Func<string, bool> fileExists, Func<string, string> readFile, DateTimeOffset now)
        {
            var r = new GateResult();

            // 1. <lab>\profiles\<name>\BepInEx\patchers\RunPilot\RunPilot.Guard.dll, next to the profile's marker.
            if (!LabLayout(guardDllPath, out string lab, out string profileDir, out string bepinex)) return Fail(r, "the guard isn't in a lab profile");
            r.LabRoot = lab;
            r.ProfileDir = profileDir;
            r.BepInExRoot = bepinex;
            if (!Exists(fileExists, Path.Combine(profileDir, "runpilot.profile.json"))) return Fail(r, "the profile has no runpilot.profile.json");

            // 2. Exactly one --runpilot flag, followed by a path.
            int at = -1, count = 0;
            for (int i = 1; args != null && i < args.Length; i++)
            {
                if (args[i] != Flag) continue;
                count++;
                if (at < 0) at = i;
            }
            if (count == 0) return Fail(r, "no --runpilot flag");
            if (count > 1) return Fail(r, "more than one --runpilot flag");
            if (at + 1 >= args.Length || string.IsNullOrEmpty(args[at + 1])) return Fail(r, "no session path after --runpilot");

            // 3. The path is <lab>\runs\<id>\session.json.
            string sessionPath = Full(args[at + 1]);
            string runDir = sessionPath == null ? null : Path.GetDirectoryName(sessionPath);
            string runs = runDir == null ? null : Path.GetDirectoryName(runDir);
            if (runs == null || !Same(Path.GetFileName(sessionPath), "session.json") || !Same(runs, Path.Combine(lab, "runs")))
                return Fail(r, "the session isn't in the lab's runs folder");
            r.SessionPath = sessionPath;

            // 4. It reads and parses.
            string text;
            try { text = readFile(sessionPath); }
            catch (Exception) { return Fail(r, "the session file can't be read"); }
            SessionFile s;
            try { s = SessionFile.Parse(text); }
            catch (Exception e) when (e is JsonException || e is FormatException) { return Fail(r, "the session file is malformed: " + e.Message); }
            r.Session = s;

            // 5. Protocol 1, created at most 5 minutes ago and at most 1 minute ahead.
            if (s.Protocol != 1) return Fail(r, "session protocol " + s.Protocol.ToString(CultureInfo.InvariantCulture) + " isn't 1");
            if (now - s.Created > MaxAge) return Fail(r, "the session is older than 5 minutes");
            if (s.Created - now > MaxAhead) return Fail(r, "the session was created in the future");

            // 6. It names this lab, this profile's BepInEx root and its own folder.
            if (!Same(Full(s.LabRoot), lab)) return Fail(r, "the session names another lab");
            if (!Same(Full(s.BepInExRoot), bepinex)) return Fail(r, "the session names another BepInEx root");
            if (!Same(Full(s.RunDir), runDir)) return Fail(r, "the session names another run folder");

            // 7. The token and the nonce are well-formed base64url.
            if (!Tokens.IsWellFormed(s.Token, 43)) return Fail(r, "the session token is malformed");
            if (!Tokens.IsWellFormed(s.Nonce, 22)) return Fail(r, "the session nonce is malformed");

            r.Ok = true;
            return r;
        }

        /// <summary>The plugin's start-up decision. No marker: Inert (RunPilot does nothing in a normal profile).
        /// A marker without the guard's AppDomain data (a 22-character nonce and a run folder): Exit, because a
        /// lab profile never plays unguarded. Otherwise Arm.</summary>
        public static (PluginMode mode, string reason) ForPlugin(bool profileHasMarker, string guardNonce, string guardRunDir)
        {
            if (!profileHasMarker) return (PluginMode.Inert, "the profile has no runpilot.profile.json");
            if (!Tokens.IsWellFormed(guardNonce, 22) || string.IsNullOrEmpty(guardRunDir))
                return (PluginMode.Exit, "a lab profile started without the guard's session");
            return (PluginMode.Arm, null);
        }

        static bool LabLayout(string guardDllPath, out string lab, out string profileDir, out string bepinex)
        {
            lab = profileDir = bepinex = null;
            string dll = Full(guardDllPath);
            if (dll == null || !Same(Path.GetFileName(dll), "RunPilot.Guard.dll")) return false;
            string patcherDir = Path.GetDirectoryName(dll);
            if (patcherDir == null || !Same(Path.GetFileName(patcherDir), "RunPilot")) return false;
            string patchers = Path.GetDirectoryName(patcherDir);
            if (patchers == null || !Same(Path.GetFileName(patchers), "patchers")) return false;
            string root = Path.GetDirectoryName(patchers);
            if (root == null || !Same(Path.GetFileName(root), "BepInEx")) return false;
            string profile = Path.GetDirectoryName(root);
            if (profile == null || !IsProfileName(Path.GetFileName(profile))) return false;
            string profiles = Path.GetDirectoryName(profile);
            if (profiles == null || !Same(Path.GetFileName(profiles), "profiles")) return false;
            string labDir = Path.GetDirectoryName(profiles);
            if (labDir == null || Same(Path.GetPathRoot(labDir), labDir)) return false;   // a lab at a drive root isn't supported
            lab = labDir;
            profileDir = profile;
            bepinex = root;
            return true;
        }

        /// <summary>^[a-z0-9][a-z0-9-]{0,31}$, so his own profiles (such as "Default") never qualify.</summary>
        static bool IsProfileName(string name)
        {
            if (string.IsNullOrEmpty(name) || name.Length > 32) return false;
            for (int i = 0; i < name.Length; i++)
            {
                char c = name[i];
                bool ok = (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || (i > 0 && c == '-');
                if (!ok) return false;
            }
            return true;
        }

        static bool Exists(Func<string, bool> fileExists, string path)
        {
            try { return fileExists(path); }
            catch (Exception) { return false; }
        }

        /// <summary>The full path without trailing separators, or null when the path is empty or invalid.</summary>
        static string Full(string path)
        {
            if (string.IsNullOrEmpty(path)) return null;
            try { return Path.GetFullPath(path).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar); }
            catch (Exception) { return null; }
        }

        static bool Same(string a, string b)
        {
            return a != null && b != null && string.Equals(a, b, StringComparison.OrdinalIgnoreCase);
        }

        static GateResult Fail(GateResult r, string reason)
        {
            r.Ok = false;
            r.Reason = reason;
            return r;
        }
    }
}
