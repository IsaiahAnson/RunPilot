using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using BepInEx;
using BepInEx.Bootstrap;
using BepInEx.Configuration;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Core Tier 0/1 commands registered by the universal Unity Mono connector:
    /// game.status, capture.save, harness.mark, state.get, state.peek, calls.watch, calls.read,
    /// config.get, config.set, time.scale, input.key, input.hold, input.release, input.axis.</summary>
    internal static class HostCommands
    {
        static ArgSpec A(string name, string type, bool required = false, string[] choices = null)
        {
            return new ArgSpec { Name = name, Type = type, Required = required, Enum = choices };
        }

        static void Add(string name, string summary, bool mutates, Needs needs, ArgSpec[] args, Func<ArgReader, IEnumerator> run, bool drivesInput = false)
        {
            CommandRegistry.Register(new CommandDescriptor { Name = name, Summary = summary, Mutates = mutates, Needs = needs, Args = args }, run, drivesInput);
        }

        public static void Register()
        {
            Add("game.status", "scene, stage, readiness, session, pause, time scale and input owner", false, Needs.None, new ArgSpec[0],
                args => Once(Status));

            Add("capture.save", "saves a picture of the game's frame as runs\\<id>\\frames\\<HHMMSS>-<name>.jpg; size s, m (default) or l", false, Needs.None,
                new[] { A("name", "string", true), A("size", "string"), A("hud", "boolean") },
                args =>
                {
                    var a = CaptureArgs.Parse(args);
                    args.Done();
                    string path = CaptureArgs.FramePath(RunPilotState.Session.RunDir, DateTime.Now.ToString("HHmmss", CultureInfo.InvariantCulture), a.Name);
                    return CaptureSave(a, path);
                });

            Add("harness.mark", "emits harness.mark {name} and returns its {seq, frame, t}; closes the open calls window under this name", true, Needs.None,
                new[] { A("name", "string", true) },
                args =>
                {
                    string name = NameRule.Check("name", args.Str("name", required: true));
                    args.Done();
                    return Mark(name);
                });

            Add("state.get", "a snapshot of the game: meta, scene, perf, logs and any adapter sections", false, Needs.None,
                new[] { A("sections", "string[]"), A("detail", "string") },
                args =>
                {
                    string[] sections = Snapshot.Check(args.List("sections"));
                    string detail = args.Str("detail", def: "brief");
                    if (detail != "brief" && detail != "full")
                        throw ArgReader.Invalid("detail", "brief or full");
                    args.Done();
                    return Once(() => Snapshot.Build(sections, detail == "full"));
                });

            Add("state.peek", "reads one field, public or private, of a static type, go:<Name>, or adapter target without side effects", false, Needs.None,
                new[] { A("of", "string", true), A("path", "string", true) },
                args =>
                {
                    string of = args.Str("of", required: true);
                    var path = PeekPath.Parse(args.Str("path", required: true));
                    args.Done();
                    return Once(() => Peek.Read(of, path));
                });

            Add("calls.watch", "counts calls of up to 16 methods of the game or a mod, each {as, type, method, params?}", true, Needs.None,
                new[] { A("methods", "object[]"), A("presets", "string[]") },
                args =>
                {
                    var spec = CallSpec.Parse(args.Arr("methods"), args.List("presets"));
                    args.Done();
                    return Once(() => CallWatch.Watch(spec));
                });

            Add("calls.read", "what calls.watch counted in the open window and closed windows still in memory", false, Needs.None, new ArgSpec[0],
                args => Once(CallWatch.Read));

            Add("config.get", "reads one BepInEx config entry of a loaded plugin", false, Needs.None,
                new[] { A("file", "string"), A("guid", "string"), A("section", "string", true), A("key", "string", true) },
                args => ConfigCall(args, false));

            Add("config.set", "writes one BepInEx config entry of a loaded plugin, then reads it back", true, Needs.None,
                new[] { A("file", "string"), A("guid", "string"), A("section", "string", true), A("key", "string", true), A("value", "string", true) },
                args => ConfigCall(args, true));

            Add("time.scale", "sets Unity Time.timeScale from 0 to 4 (0 pauses)", true, Needs.None,
                new[] { A("value", "number", true) },
                args =>
                {
                    double value = args.Num("value", required: true, min: 0, max: 4);
                    args.Done();
                    return Once(() =>
                    {
                        Time.timeScale = (float)value;
                        double applied = Math.Round(Time.timeScale, 3);
                        Events.Emit("time.scale", w => { w.Name("value"); w.Value(applied); });
                        return Obj(w => { w.Name("value"); w.Value(applied); });
                    });
                });

            // Reusable virtual input commands (inside-game Harmony injection, zero OS input).
            Add("input.key", "taps or holds a Unity KeyCode or button name via virtual input (no OS input)", true, Needs.None,
                new[] { A("key", "string"), A("button", "string"), A("for_s", "number") },
                args =>
                {
                    string keyName = args.Str("key");
                    string btnName = args.Str("button");
                    double forS = args.Num("for_s", def: 0, min: 0, max: 30);
                    args.Done();
                    if ((keyName == null) == (btnName == null))
                        throw ArgReader.Invalid("key", "key or button, exactly one of them");
                    KeyCode code = KeyCode.None;
                    if (keyName != null && !TryParseKey(keyName, out code))
                        throw ArgReader.Invalid("key", "a Unity KeyCode name (e.g. Space, F3, Escape, E)");
                    return InputPress(code, btnName, forS);
                }, drivesInput: true);

            Add("input.release", "releases one virtual key/button or all active virtual inputs", true, Needs.None,
                new[] { A("key", "string"), A("button", "string") },
                args =>
                {
                    string keyName = args.Str("key");
                    string btnName = args.Str("button");
                    args.Done();
                    KeyCode code = KeyCode.None;
                    if (keyName != null && !TryParseKey(keyName, out code))
                        throw ArgReader.Invalid("key", "a Unity KeyCode name");
                    return Once(() =>
                    {
                        if (keyName != null) HostRuntime.Input?.ReleaseKey(code);
                        else if (btnName != null) HostRuntime.Input?.ReleaseButton(btnName);
                        else HostRuntime.Input?.ReleaseAll();
                        return Obj(w => { w.Name("released"); w.Value(keyName ?? btnName ?? "all"); });
                    });
                }, drivesInput: true);

            Add("input.axis", "sets a Unity Legacy Input axis (-1 to 1) for for_s seconds", true, Needs.None,
                new[] { A("axis", "string", true), A("value", "number", true), A("for_s", "number") },
                args =>
                {
                    string axis = args.Str("axis", required: true);
                    double value = args.Num("value", required: true, min: -1, max: 1);
                    double forS = args.Num("for_s", def: 0.25, min: 0.01, max: 30);
                    args.Done();
                    return InputAxis(axis, (float)value, forS);
                }, drivesInput: true);
        }

        static IEnumerator Once(Func<JsonValue> work)
        {
            yield return work();
        }

        static JsonValue Obj(Action<JsonWriter> fill)
        {
            var w = new JsonWriter();
            w.BeginObject();
            fill(w);
            w.EndObject();
            return Json.Parse(w.ToString());
        }

        // --- status & mark ---

        static JsonValue Status()
        {
            var snap = FrameSnapshot.Current;
            var adapter = HostRuntime.Adapter;
            string bodyName = adapter?.PlayerBodyName();
            return Obj(w =>
            {
                w.Name("game"); w.Value(adapter?.GameId ?? RunPilotState.Session?.Game ?? "unknown");
                w.Name("scene"); w.Value(snap.Scene);
                w.Name("stage"); w.Value(RunPilotState.Stage ?? "boot");
                w.Name("ready"); w.Value(RunPilotState.Ready);
                w.Name("why"); if (RunPilotState.Ready) w.Null(); else w.Value(RunPilotState.Why);
                w.Name("run");
                var gt = Events.GameTime;
                if (gt == null) w.Null();
                else
                {
                    w.BeginObject();
                    w.Name("stopwatch"); w.Value(gt.Value);
                    w.EndObject();
                }
                w.Name("body");
                if (bodyName == null) w.Null();
                else
                {
                    w.BeginObject();
                    w.Name("name"); w.Value(bodyName);
                    w.EndObject();
                }
                w.Name("paused"); w.Value(snap.Paused);
                w.Name("timeScale"); w.Value((double)Time.timeScale);
                w.Name("singlePlayer"); w.Value(adapter == null || adapter.IsSinglePlayer());
                w.Name("owner"); w.Value(RunPilotState.Owner.ToString());
            });
        }

        static IEnumerator Mark(string name)
        {
            Events.Emit("harness.mark", w => { w.Name("name"); w.Value(name); }, out long seq, out long frame, out double t);
            CallWatch.Cut(name, t);
            yield return Obj(w =>
            {
                w.Name("seq"); w.Value(seq);
                w.Name("frame"); w.Value(frame);
                w.Name("t"); w.Value(t);
            });
        }

        // --- capture.save ---

        static IEnumerator CaptureSave(CaptureArgs a, string path)
        {
            var fade = new FadeWait(Clock.Ms);
            byte[] jpg = null;
            CaptureInfo info = null;
            do
            {
                while (!fade.Over(Capturer.Fade(), Clock.Ms)) yield return null;
                double waitedS = fade.WaitedS;
                Exception error = null;
                int done = 0;
                Capturer.Request(a.Size, a.Quality, a.Hud, (j, i, e) =>
                {
                    jpg = j; info = i; error = e;
                    System.Threading.Volatile.Write(ref done, 1);
                });
                while (System.Threading.Volatile.Read(ref done) == 0) yield return null;
                if (error is ApiException api) throw api;
                if (error != null) throw new ApiException(ErrorKind.Internal, "the capture failed: " + error.GetType().Name + ": " + error.Message);
                info.WaitedS = waitedS;
            }
            while (!fade.Over(info.Fade, Clock.Ms));
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            File.WriteAllBytes(path, jpg);
            yield return info.Result(path, jpg.Length);
        }

        // --- virtual input ---

        static IEnumerator InputPress(KeyCode key, string button, double forS)
        {
            ClaimInput();
            long holdMs = (long)Math.Round(forS * 1000.0);
            if (button != null) HostRuntime.Input?.PressButton(button, holdMs, Clock.Ms);
            else HostRuntime.Input?.PressKey(key, holdMs, Clock.Ms);
            if (forS > 0) yield return Wait.Real(forS);
            else yield return Wait.Frames(1);
            yield return Obj(w =>
            {
                if (button != null) { w.Name("button"); w.Value(button); }
                else { w.Name("key"); w.Value(key.ToString()); }
                w.Name("for_s"); w.Value(forS);
            });
        }

        static IEnumerator InputAxis(string axis, float value, double forS)
        {
            ClaimInput();
            long holdMs = (long)Math.Round(forS * 1000.0);
            HostRuntime.Input?.SetAxis(axis, value, holdMs, Clock.Ms);
            yield return Wait.Real(forS);
            yield return Obj(w =>
            {
                w.Name("axis"); w.Value(axis);
                w.Name("value"); w.Value((double)value);
                w.Name("for_s"); w.Value(forS);
            });
        }

        static void ClaimInput()
        {
            if (RunPilotState.Owner != InputOwner.Claude)
            {
                RunPilotState.Owner = InputOwner.Claude;
                Events.Emit("input.owner", w => { w.Name("owner"); w.Value("Claude"); });
            }
        }

        static bool TryParseKey(string name, out KeyCode code)
        {
            code = KeyCode.None;
            if (string.IsNullOrWhiteSpace(name)) return false;
            string trimmed = name.Trim();
            if (Enum.TryParse(trimmed, true, out code) && code != KeyCode.None) return true;
            if (trimmed.Length == 1)
            {
                char c = char.ToUpperInvariant(trimmed[0]);
                if (c >= 'A' && c <= 'Z') { code = (KeyCode)Enum.Parse(typeof(KeyCode), c.ToString()); return true; }
                if (c >= '0' && c <= '9') { code = (KeyCode)Enum.Parse(typeof(KeyCode), "Alpha" + c); return true; }
            }
            return false;
        }

        // --- config.get & config.set (identical safety model to RoR2 SetupCommands) ---

        static IEnumerator ConfigCall(ArgReader args, bool set)
        {
            string file = args.Str("file"), guid = args.Str("guid");
            string section = args.Str("section", required: true), key = args.Str("key", required: true);
            string value = set ? args.Str("value", required: true) : null;
            args.Done();
            if ((file == null) == (guid == null)) throw ArgReader.Invalid("file", "file or guid, exactly one of them");
            if (file != null) ConfigRules.File(Paths.ConfigPath, file);
            return Once(() => Config(file, guid, section, key, value, set));
        }

        static JsonValue Config(string file, string guid, string section, string key, string value, bool set)
        {
            ConfigFile cfg = guid != null ? ByGuid(guid) : ByFile(file);
            var definition = new ConfigDefinition(section, key);
            if (!cfg.ContainsKey(definition))
            {
                var keys = cfg.Keys.ToList();
                if (!keys.Any(d => d.Section == section)) throw NameMatch.Unknown("section", section, keys.Select(d => d.Section).Distinct());
                throw NameMatch.Unknown("key", key, keys.Where(d => d.Section == section).Select(d => d.Key));
            }
            var entry = cfg[definition];
            string appliesAt = null;
            if (set)
            {
                entry.SetSerializedValue(value);
                appliesAt = Listened(entry) || Listened(cfg) ? "now" : "restart";
            }
            string read = entry.GetSerializedValue();
            return Obj(w =>
            {
                w.Name("value"); w.Value(read);
                w.Name("type"); w.Value(entry.SettingType.Name);
                if (appliesAt != null) { w.Name("appliesAt"); w.Value(appliesAt); }
            });
        }

        static ConfigFile ByGuid(string guid)
        {
            ConfigRules.Guid(guid, Chainloader.PluginInfos.Keys.ToList());
            var config = Chainloader.PluginInfos[guid].Instance?.Config;
            if (config == null) throw new ApiException(ErrorKind.PreconditionFailed, "plugin " + guid + " has no config file");
            return config;
        }

        static ConfigFile ByFile(string file)
        {
            const string want = "a .cfg file inside this lab profile's BepInEx\\config folder that BepInEx or a loaded plugin owns";
            string lexical = ConfigRules.File(Paths.ConfigPath, file);
            string dir = FinalPath(Paths.ConfigPath) ?? throw ArgReader.Invalid("file", want, "the config folder can't be resolved");
            string final = FinalPath(lexical) ?? throw ArgReader.Invalid("file", want, "no such file");
            final = ConfigRules.File(dir, final);
            foreach (var config in Owners())
            {
                string owned = FinalPath(config.ConfigFilePath);
                if (owned != null && string.Equals(owned, final, StringComparison.OrdinalIgnoreCase)) return config;
            }
            throw ArgReader.Invalid("file", want, "neither BepInEx nor a loaded plugin owns it");
        }

        internal static IEnumerable<ConfigFile> Owners()
        {
            var core = typeof(ConfigFile).GetProperty("CoreConfig", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
            if (core?.GetValue(null) is ConfigFile coreConfig) yield return coreConfig;
            foreach (var info in Chainloader.PluginInfos.Values.ToArray())
            {
                var config = info.Instance?.Config;
                if (config != null) yield return config;
            }
        }

        static bool Listened(object o)
        {
            for (var t = o.GetType(); t != null; t = t.BaseType)
            {
                var f = t.GetField("SettingChanged", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.DeclaredOnly);
                if (f != null) return f.GetValue(o) is Delegate d && d.GetInvocationList().Length > 0;
            }
            return false;
        }

        const uint FileShareAll = 7, OpenExisting = 3, BackupSemantics = 0x02000000;

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr CreateFileW(string path, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern uint GetFinalPathNameByHandleW(IntPtr handle, StringBuilder path, uint capacity, uint flags);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool CloseHandle(IntPtr handle);

        internal static string FinalPath(string path)
        {
            var handle = CreateFileW(path, 0, FileShareAll, IntPtr.Zero, OpenExisting, BackupSemantics, IntPtr.Zero);
            if (handle == new IntPtr(-1)) return null;
            try
            {
                var sb = new StringBuilder(1024);
                uint n = GetFinalPathNameByHandleW(handle, sb, (uint)sb.Capacity, 0);
                if (n == 0 || n >= sb.Capacity) return null;
                string s = sb.ToString();
                if (s.StartsWith(@"\\?\UNC\", StringComparison.Ordinal)) return @"\\" + s.Substring(8);
                if (s.StartsWith(@"\\?\", StringComparison.Ordinal)) return s.Substring(4);
                return s;
            }
            finally { CloseHandle(handle); }
        }
    }
}
