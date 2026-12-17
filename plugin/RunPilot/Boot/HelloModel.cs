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
    /// <summary>The hello object (PROTOCOL §3), for GET /v1/hello and runs\&lt;id&gt;\hello.json. Safe off the main
    /// thread: it reads only RunPilotState, the AppDomain data and Chainloader's plugin table, never Unity.</summary>
    public static class HelloModel
    {
        public static void Write(JsonWriter w)
        {
            var s = RunPilotState.Session;
            w.BeginObject();
            w.Name("protocol"); w.Value((long)CoreInfo.Protocol);
            w.Name("protocolMinor"); w.Value((long)CoreInfo.ProtocolMinor);
            w.Name("runId"); Str(w, s?.RunId);
            w.Name("pid"); w.Value((long)RunPilotState.Pid);
            w.Name("port"); w.Value((long)(RunPilotState.Port != 0 ? RunPilotState.Port : s?.Port ?? 0));   // the port the server listens on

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
            w.Name("lobbyManager"); Str(w, RunPilotState.LobbyManager);   // the pump reads PlatformSystems.lobbyManager each second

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

            w.Name("testProfile");
            string fsKind = RunPilotState.TestProfileFileSystem;
            if (fsKind == null) w.Null();
            else
            {
                w.BeginObject();
                w.Name("name"); Str(w, RunPilotState.TestProfileName);
                w.Name("fileSystem"); w.Value(fsKind);
                w.EndObject();
            }

            w.Name("connector");
            w.BeginObject();
            w.Name("id"); w.Value("unity-bepinex5");
            w.Name("version"); w.Value(Plugin.Version);
            w.EndObject();

            w.Name("adapter");
            w.BeginObject();
            w.Name("game"); w.Value(s?.Game ?? "ror2");
            w.Name("version"); w.Value(Plugin.Version);
            w.Name("tier"); w.Value(3L);
            w.EndObject();

            w.Name("capabilities");
            w.BeginArray();
            foreach (var cap in Capabilities) w.Value(cap);
            w.EndArray();

            w.Name("safety");
            w.BeginObject();
            w.Name("saveMode"); w.Value("cloud-redirect");
            w.Name("registryBlocked"); w.Value(true);
            w.Name("persistRedirected"); w.Value(true);
            w.EndObject();
            w.EndObject();
        }

        static readonly string[] Capabilities =
        {
            "guard.fail_dead", "save.isolated", "focus.shield", "logs.capture",
            "capture.frame", "peek", "calls.watch", "config.rw",
            "input.virtual", "session.control", "autopilot"
        };

        static void Str(JsonWriter w, string value)
        {
            if (value == null) w.Null(); else w.Value(value);
        }

        /// <summary>The guard's report from Finish, with the registry stubs' live counters added.</summary>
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
            w.Name("membersChecked"); w.Value(o["membersChecked"] ?? JsonNull.Instance);
            w.Name("blocks"); w.Value(o["blocks"] ?? new JsonArray());
            w.EndObject();
        }

        static long BlockedRegistryWrites()
        {
            long total = 0;
            if (AppDomain.CurrentDomain.GetData("RunPilot.RegCounters") is long[] counters)
                foreach (var address in counters) total += Marshal.ReadInt64(new IntPtr(address));
            return total;
        }

        static void Plugins(JsonWriter w)
        {
            // The chainloader may be adding to the table on the main thread: a copy that fails in any way gives
            // none (the next hello has them), and half-added entries are left out.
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
