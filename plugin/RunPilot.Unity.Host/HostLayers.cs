using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using BepInEx;
using BepInEx.Bootstrap;
using HarmonyLib;
using RunPilot.Adapter;
using RunPilot.Core;
using RunPilot.Input;
using UnityEngine;
using UnityEngine.LowLevel;

namespace RunPilot
{
    /// <summary>A layer that can't be applied; its message is the layer's detail in hello.</summary>
    public sealed class LayerFailed : Exception
    {
        public LayerFailed(string message) : base(message) { }
    }

    /// <summary>Shared plugin attribution helpers used by LogCapture and HostLayers.</summary>
    internal static class Blame
    {
        static readonly object gate = new object();
        static Dictionary<string, string> guidByLocation;
        static int seen = -1;

        public static string FirstPlugin()
        {
            try
            {
                var frames = new StackTrace(2, false).GetFrames();
                if (frames == null) return null;
                var names = new List<string>();
                var locations = new Dictionary<string, string>();
                foreach (var frame in frames)
                {
                    var type = frame.GetMethod()?.DeclaringType;
                    if (type == null) continue;
                    string name = type.FullName ?? type.Name;
                    names.Add(name);
                    if (!locations.ContainsKey(name)) locations[name] = Location(type.Assembly);
                }
                var map = GuidByLocation();
                return Attribution.Pick(names, n => locations.TryGetValue(n, out var loc) && loc != null && map.TryGetValue(loc, out var guid) ? guid : null);
            }
            catch (Exception)
            {
                return null;
            }
        }

        internal static Dictionary<string, string> GuidByLocation()
        {
            var infos = Chainloader.PluginInfos;
            lock (gate)
            {
                if (guidByLocation != null && seen == infos.Count) return guidByLocation;
                var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var info in infos.Values.ToArray())
                    if (!string.IsNullOrEmpty(info.Location) && !map.ContainsKey(info.Location)) map[info.Location] = info.Metadata.GUID;
                guidByLocation = map;
                seen = infos.Count;
                return map;
            }
        }

        internal static string Location(Assembly a)
        {
            try { return a.IsDynamic ? null : a.Location; }
            catch (Exception) { return null; }
        }
    }

    /// <summary>Reads runpilot.profile.json's outsideWriters whose package still has a live DLL in the profile.</summary>
    internal static class OutsideWriters
    {
        public sealed class Writer
        {
            public string Package, Why;
            public List<string> Guids = new List<string>();
        }

        static readonly string[] Roots = { "plugins", "patchers", "monomod", "core" };

        public static List<Writer> StillOn(string bepinexRoot)
        {
            string profileDir = Path.GetDirectoryName(bepinexRoot.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
            var marker = Json.Parse(File.ReadAllText(Path.Combine(profileDir, "runpilot.profile.json"))) as JsonObject;
            if (marker == null) throw new LayerFailed("runpilot.profile.json isn't a JSON object");
            var on = new List<Writer>();
            var entries = marker.Arr("outsideWriters");
            if (entries == null) return on;
            foreach (var entry in entries.OfType<JsonObject>())
            {
                var writer = new Writer { Package = entry.Str("package"), Why = entry.Str("why") };
                if (string.IsNullOrEmpty(writer.Package)) throw new LayerFailed("an outsideWriters entry has no package");
                var guids = entry.Arr("guids");
                if (guids != null)
                    foreach (var g in guids.OfType<JsonString>()) writer.Guids.Add(g.Value);
                if (HasLiveDll(bepinexRoot, writer.Package)) on.Add(writer);
            }
            return on;
        }

        static bool HasLiveDll(string bepinexRoot, string package)
        {
            foreach (var root in Roots)
            {
                string dir = Path.Combine(bepinexRoot, root, package);
                if (!Directory.Exists(dir)) continue;
                foreach (var file in Directory.EnumerateFiles(dir, "*", SearchOption.AllDirectories))
                    if (file.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)) return true;
            }
            return false;
        }
    }

    /// <summary>Generic Unity Mono safety layers applied during Arming: PlayerPrefs block, persistentDataPath
    /// redirect, cursor lock guard, Unity Legacy Input virtualization, and any adapter-specific layers.</summary>
    public static class HostLayers
    {
        static Harmony harmony;
        static SessionFile session;
        static string persistDir;
        public static volatile bool PersistRedirected;

        public static List<LayerStatus> Apply(Harmony h, SessionFile s, IGameAdapter adapter)
        {
            harmony = h;
            session = s;
            var list = new List<LayerStatus>();
            Run(list, "prefs_block", PrefsBlock);
            Run(list, "persist_redirect", PersistRedirect);
            Run(list, "telemetry_disable", TelemetryDisable);
            Run(list, "cursor", CursorLayer);
            Run(list, "legacy_input", () => LegacyInputBackend.Install(new Harmony(Plugin.Guid + ".input")));
            if (adapter != null)
            {
                try
                {
                    var extra = adapter.ApplyLayers(h, s);
                    if (extra != null) list.AddRange(extra);
                }
                catch (Exception e)
                {
                    list.Add(new LayerStatus("adapter_layers", "failed", e.GetType().Name + ": " + e.Message));
                }
            }
            return list;
        }

        static void Run(List<LayerStatus> list, string name, Func<string> apply)
        {
            try
            {
                list.Add(new LayerStatus(name, "ok", apply()));
            }
            catch (LayerFailed e)
            {
                list.Add(new LayerStatus(name, "failed", e.Message));
            }
            catch (Exception e)
            {
                list.Add(new LayerStatus(name, "failed", e.GetType().Name + ": " + e.Message));
            }
        }

        static HarmonyMethod First(string method)
        {
            return new HarmonyMethod(typeof(HostLayers), method) { priority = Priority.First };
        }

        internal static void GuardBlocked(string what, string key, string firstPlugin)
        {
            Events.Emit("harness.guard_blocked", w =>
            {
                w.Name("what"); w.Value(what);
                if (key != null) { w.Name("key"); w.Value(key); }
                w.Name("firstPlugin");
                if (firstPlugin == null) w.Null(); else w.Value(firstPlugin);
            });
        }

        // ---- prefs_block ------------------------------------------------------------------------------------

        static string PrefsBlock()
        {
            var t = typeof(PlayerPrefs);
            harmony.Patch(ReqMethod(t, "SetInt", typeof(string), typeof(int)), prefix: First(nameof(SkipSetInt)));
            harmony.Patch(ReqMethod(t, "SetFloat", typeof(string), typeof(float)), prefix: First(nameof(SkipSetFloat)));
            harmony.Patch(ReqMethod(t, "SetString", typeof(string), typeof(string)), prefix: First(nameof(SkipSetString)));
            return "SetInt, SetFloat and SetString skipped; guard registry IAT covers PlayerPrefs.Save/Delete*";
        }

        static bool SkipSetInt(string key) { GuardBlocked("PlayerPrefs.SetInt", key ?? "", Blame.FirstPlugin()); return false; }
        static bool SkipSetFloat(string key) { GuardBlocked("PlayerPrefs.SetFloat", key ?? "", Blame.FirstPlugin()); return false; }
        static bool SkipSetString(string key) { GuardBlocked("PlayerPrefs.SetString", key ?? "", Blame.FirstPlugin()); return false; }

        // ---- persist_redirect -------------------------------------------------------------------------------

        static string PersistRedirect()
        {
            persistDir = session.PersistDir;
            Directory.CreateDirectory(persistDir);
            var writers = OutsideWriters.StillOn(Paths.BepInExRootPath);

            foreach (var writer in writers)
                foreach (var guid in writer.Guids)
                    if (Chainloader.PluginInfos.ContainsKey(guid))
                        throw new LayerFailed(guid + " (" + writer.Package + ") loaded before RunPilot and may have cached the real persistent path");

            var getter = typeof(Application).GetProperty("persistentDataPath", BindingFlags.Public | BindingFlags.Static)?.GetGetMethod();
            if (getter == null) throw new LayerFailed("Application.get_persistentDataPath not found");

            // Prefix only (never postfix on a Unity icall).
            harmony.Patch(getter, prefix: First(nameof(PersistPrefix)));
            if (!string.Equals(Application.persistentDataPath, persistDir, StringComparison.OrdinalIgnoreCase))
                throw new LayerFailed("Application.persistentDataPath still answers another folder");

            PersistRedirected = true;
            return "persistentDataPath redirected to the run's persist folder";
        }

        static bool PersistPrefix(ref string __result)
        {
            __result = persistDir;
            return false;
        }

        // ---- telemetry_disable ------------------------------------------------------------------------------

        static readonly HashSet<string> BlockedLoopTypes = new HashSet<string>(StringComparer.Ordinal)
        {
            "InsightsUpdate",
            "AnalyticsCoreStatsUpdate",
            "PerformanceAnalyticsUpdate",
        };

        /// <summary>Disables Unity Analytics and strips Unity 6 native Insights/Analytics PlayerLoop systems so the
        /// engine never writes ArchivedEvents/Insights telemetry files into real AppData\LocalLow.</summary>
        static string TelemetryDisable()
        {
            int props = 0;
            var analyticsType = Type.GetType("UnityEngine.Analytics.Analytics, UnityEngine.UnityAnalyticsModule");
            if (analyticsType != null)
            {
                if (TrySetStaticProp(analyticsType, "initializeOnStartup", false)) props++;
                if (TrySetStaticProp(analyticsType, "enabled", false)) props++;
                if (TrySetStaticProp(analyticsType, "deviceStatsEnabled", false)) props++;
                if (TrySetStaticProp(analyticsType, "limitUserTracking", true)) props++;
            }

            int removed = 0;
            try
            {
                var root = PlayerLoop.GetCurrentPlayerLoop();
                removed = StripLoopSystems(ref root);
                if (removed > 0) PlayerLoop.SetPlayerLoop(root);
            }
            catch (Exception)
            {
                // Older/stripped runtimes without PlayerLoop remain covered by the Analytics flags.
            }

            return "analytics flags=" + props + ", loop systems removed=" + removed;
        }

        static bool TrySetStaticProp(Type type, string name, object value)
        {
            try
            {
                var prop = type.GetProperty(name, BindingFlags.Public | BindingFlags.Static);
                if (prop == null || !prop.CanWrite) return false;
                prop.SetValue(null, value, null);
                return true;
            }
            catch (Exception)
            {
                return false;
            }
        }

        static int StripLoopSystems(ref PlayerLoopSystem system)
        {
            if (system.subSystemList == null || system.subSystemList.Length == 0) return 0;
            int removed = 0;
            var kept = new List<PlayerLoopSystem>(system.subSystemList.Length);
            for (int i = 0; i < system.subSystemList.Length; i++)
            {
                var sub = system.subSystemList[i];
                if (sub.type != null && BlockedLoopTypes.Contains(sub.type.Name))
                {
                    removed++;
                    continue;
                }
                removed += StripLoopSystems(ref sub);
                kept.Add(sub);
            }
            if (removed > 0) system.subSystemList = kept.ToArray();
            return removed;
        }

        // ---- cursor -----------------------------------------------------------------------------------------

        static string CursorLayer()
        {
            var setter = typeof(Cursor).GetProperty("lockState", BindingFlags.Public | BindingFlags.Static)?.GetSetMethod();
            if (setter == null)
                return "CursorShim Win32 clip guard active";
            try
            {
                harmony.Patch(setter, prefix: First(nameof(CursorLockPrefix)));
                RunPilotState.Window.CursorWritersPatched = 1;
                return "Cursor.set_lockState guarded via CursorRules";
            }
            catch (Exception e)
            {
                // Some Unity runtimes disallow NativeDetour on set_lockState; CursorShim.Tick + LabExit still free Win32 clips.
                return "CursorShim Win32 clip guard active (" + e.GetType().Name + ")";
            }
        }

        static bool CursorLockPrefix(ref CursorLockMode value)
        {
            value = (CursorLockMode)CursorRules.Mode((int)value, RunPilotState.Owner == InputOwner.Human, WindowKeeper.ByUser);
            return true;
        }

        static MethodInfo ReqMethod(Type t, string name, params Type[] parms)
        {
            var m = t.GetMethod(name, BindingFlags.Public | BindingFlags.Static, null, parms, null);
            if (m == null) throw new LayerFailed("no method " + t.FullName + "." + name);
            return m;
        }
    }
}
