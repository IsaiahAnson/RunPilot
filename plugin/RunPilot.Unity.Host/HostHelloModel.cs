using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using BepInEx;
using BepInEx.Bootstrap;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Protocol v1.1 /v1/hello and runs\&lt;id&gt;\hello.json for the universal Unity Mono host.
    /// Safe off the main thread: reads only RunPilotState, AppDomain data, HostRuntime.Adapter metadata, and
    /// Chainloader's plugin table.</summary>
    public static class HelloModel
    {
        static readonly string[] BaseCapabilities =
        {
            "guard.fail_dead", "save.isolated", "focus.shield", "logs.capture",
            "capture.frame", "peek", "calls.watch", "config.rw", "input.virtual"
        };

        public static void Write(JsonWriter w)
        {
            var s = RunPilotState.Session;
            var adapter = HostRuntime.Adapter;
            w.BeginObject();
            w.Name("protocol"); w.Value((long)CoreInfo.Protocol);
            w.Name("protocolMinor"); w.Value((long)CoreInfo.ProtocolMinor);
            w.Name("runId"); Str(w, s?.RunId);
            w.Name("pid"); w.Value((long)RunPilotState.Pid);
            w.Name("port"); w.Value((long)(RunPilotState.Port != 0 ? RunPilotState.Port : s?.Port ?? 0));

            w.Name("plugin");
            w.BeginObject();
            w.Name("guid"); w.Value(Plugin.Guid);
            w.Name("version"); w.Value(Plugin.Version);
            w.EndObject();

            w.Name("game");
            w.BeginObject();
            w.Name("version"); Str(w, RunPilotState.GameVersion);
            w.Name("unity"); Str(w, RunPilotState.UnityVersion);
            long build = RunPilotState.BuildId;
            w.Name("buildId"); Str(w, build >= 0 ? build.ToString(System.Globalization.CultureInfo.InvariantCulture) : null);
            w.EndObject();

            w.Name("ready"); w.Value(RunPilotState.Ready);
            w.Name("why"); Str(w, RunPilotState.Ready ? null : RunPilotState.Why);
            w.Name("stage"); Str(w, RunPilotState.Stage);
            w.Name("lobbyManager"); Str(w, RunPilotState.LobbyManager);

            w.Name("guard"); Guard(w);
            w.Name("armed"); w.Value(RunPilotState.Armed);

            w.Name("layers");
            w.BeginArray();
            lock (RunPilotState.Layers)
                foreach (var l in RunPilotState.Layers)
                {
                    w.BeginObject();
                    w.Name("name"); w.Value(l.Name);
                    w.Name("state"); w.Value(l.State);
                    w.Name("detail"); Str(w, l.Detail);
                    w.EndObject();
                }
            w.EndArray();

            w.Name("pins");
            w.BeginObject();
            lock (RunPilotState.Pins)
                foreach (var pin in RunPilotState.Pins)
                {
                    w.Name(pin.Key);
                    Str(w, pin.Value);
                }
            w.EndObject();

            w.Name("start"); RunPilotState.Start.Write(w);

            var win = RunPilotState.Window;
            w.Name("window");
            w.BeginObject();
            w.Name("cursorWritersPatched"); w.Value((long)win.CursorWritersPatched);
            w.Name("wasForeground"); w.Value(win.WasForeground);
            w.Name("demoted"); w.Value(win.Demoted);
            w.Name("monitor");
            if (win.Monitor < 0) w.Null(); else w.Value((long)win.Monitor);
            w.EndObject();

            w.Name("selftests");
            w.BeginArray();
            lock (RunPilotState.SelfTests)
                foreach (var t in RunPilotState.SelfTests)
                {
                    w.BeginObject();
                    w.Name("name"); w.Value(t.Name);
                    w.Name("ok"); w.Value(t.Ok);
                    w.Name("detail"); Str(w, t.Detail);
                    w.EndObject();
                }
            w.EndArray();

            w.Name("plugins"); Plugins(w);
            w.Name("testProfile"); w.Null();

            w.Name("connector");
            w.BeginObject();
            w.Name("id"); w.Value("unity-bepinex5");
            w.Name("version"); w.Value(Plugin.Version);
            w.EndObject();

            w.Name("adapter");
            w.BeginObject();
            w.Name("game"); w.Value(adapter?.GameId ?? s?.Game ?? "unknown");
            w.Name("version"); w.Value(adapter?.Version ?? Plugin.Version);
            w.Name("tier"); w.Value((long)(adapter?.Tier ?? 1));
            w.EndObject();

            w.Name("capabilities");
            w.BeginArray();
            var caps = new List<string>(BaseCapabilities);
            if (adapter?.Capabilities != null)
                foreach (var c in adapter.Capabilities)
                    if (!string.IsNullOrEmpty(c) && !caps.Contains(c, StringComparer.Ordinal)) caps.Add(c);
            foreach (var c in caps) w.Value(c);
            w.EndArray();

            w.Name("safety");
            w.BeginObject();
            w.Name("saveMode"); w.Value(adapter?.SaveMode ?? "persist-redirect");
            w.Name("registryBlocked"); w.Value(RegistrySlots() > 0);
            w.Name("persistRedirected"); w.Value(HostLayers.PersistRedirected);
            w.EndObject();

            w.EndObject();
        }

        static void Str(JsonWriter w, string value)
        {
            if (value == null) w.Null(); else w.Value(value);
        }

        static void Guard(JsonWriter w)
        {
            var report = AppDomain.CurrentDomain.GetData("RunPilot.GuardReport") as string;
            if (!(report != null && Json.Parse(report) is JsonObject o))
            {
                w.Null();
                return;
            }
            w.BeginObject();
            w.Name("version"); w.Value(o["version"] ?? JsonNull.Instance);
            w.Name("registrySlots"); w.Value(o["registrySlots"] ?? JsonNull.Instance);
            w.Name("blockedRegistryWrites"); w.Value(BlockedRegistryWrites());
            int llSlots = LocalLowSlots();
            if (llSlots > 0)
            {
                w.Name("localLowSlots"); w.Value((long)llSlots);
                w.Name("blockedLocalLowWrites"); w.Value(BlockedLocalLowWrites());
            }
            w.Name("membersChecked"); w.Value(o["membersChecked"] ?? JsonNull.Instance);
            w.Name("blocks"); w.Value(o["blocks"] ?? new JsonArray());
            w.EndObject();
        }

        static long RegistrySlots()
        {
            var report = AppDomain.CurrentDomain.GetData("RunPilot.GuardReport") as string;
            return report != null && Json.Parse(report) is JsonObject o ? o.Int("registrySlots") : 0;
        }

        static long BlockedRegistryWrites()
        {
            long total = 0;
            if (AppDomain.CurrentDomain.GetData("RunPilot.RegCounters") is long[] counters)
                foreach (var address in counters) total += Marshal.ReadInt64(new IntPtr(address));
            return total;
        }

        static int LocalLowSlots()
        {
            return AppDomain.CurrentDomain.GetData("RunPilot.LocalLowSlots") is int n ? n : 0;
        }

        static long BlockedLocalLowWrites()
        {
            long native = AppDomain.CurrentDomain.GetData("RunPilot.LocalLowCounter") is long addr && addr != 0
                ? Marshal.ReadInt64(new IntPtr(addr))
                : 0;
            return native + (AppDomain.CurrentDomain.GetData("RunPilot.ManagedFileDenials") is Func<int> count ? count() : 0);
        }

        static void Plugins(JsonWriter w)
        {
            PluginInfo[] infos = HelloSync.SafeCopy(() => Chainloader.PluginInfos.Values).Where(i => i.Metadata != null).ToArray();
            string root = Paths.BepInExRootPath.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar) + Path.DirectorySeparatorChar;
            w.BeginArray();
            foreach (var info in infos.OrderBy(i => i.Metadata.GUID, StringComparer.Ordinal))
            {
                w.BeginObject();
                w.Name("guid"); w.Value(info.Metadata.GUID);
                w.Name("name"); Str(w, info.Metadata.Name);
                w.Name("version"); Str(w, info.Metadata.Version?.ToString());
                string file = info.Location;
                if (file != null && file.StartsWith(root, StringComparison.OrdinalIgnoreCase)) file = file.Substring(root.Length);
                else if (file != null) file = Path.GetFileName(file);
                w.Name("file"); Str(w, file);
                w.EndObject();
            }
            w.EndArray();
        }
    }
}
