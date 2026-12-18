using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using BepInEx;
using HarmonyLib;
using RunPilot.Adapter;
using RunPilot.Core;
using RunPilot.Input;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Holds the active game adapter and virtual input backend for the universal Unity host.</summary>
    public static class HostRuntime
    {
        public static IGameAdapter Adapter { get; internal set; } = new NullGameAdapter("unknown");
        public static IInputBackend Input { get; internal set; } = new LegacyInputBackend();
        public static long NowMs { get { return Clock.Ms; } }
    }

    /// <summary>Universal Unity Mono arming sequence: enforces the exact same fail-dead lab invariants as RoR2's
    /// Arming (inert outside lab, LabExit if unguarded, session validation + token scrub, safety layers, window
    /// keeper, HTTP listener on 127.0.0.1, watchdog, and hello.json).</summary>
    public static class Arming
    {
        static string step = "mode";

        public static void Run(Plugin p)
        {
            RunPilotState.Log = p.Log;
            PluginMode mode;
            try
            {
                string profileDir = Path.GetDirectoryName(Paths.BepInExRootPath.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
                bool marker = File.Exists(Path.Combine(profileDir, "runpilot.profile.json"));
                var domain = AppDomain.CurrentDomain;
                mode = SessionGate.ForPlugin(marker, domain.GetData("RunPilot.Nonce") as string, domain.GetData("RunPilot.RunDir") as string).mode;
            }
            catch (Exception e)
            {
                p.Log.LogError("RunPilot: the lab check failed (" + e.GetType().Name + "); staying inactive");
                return;
            }
            RunPilotState.Mode = mode;
            if (mode == PluginMode.Inert)
            {
                p.Log.LogInfo("RunPilot: inactive (not a lab profile)");
                return;
            }
            if (mode == PluginMode.Exit)
            {
                LabExit.Now("arming:unguarded", 1);
                return;
            }
            try
            {
                Arm(p);
            }
            catch (Exception e)
            {
                p.Log.LogError("RunPilot: arming failed at " + step + ": " + e.GetType().Name + ": " + e.Message);
                LabExit.Now("arming:" + step, 1);
            }
        }

        static void Arm(Plugin p)
        {
            // 2. Session: validate against guard AppDomain data and scrub token from disk.
            step = "session";
            var domain = AppDomain.CurrentDomain;
            string nonce = (string)domain.GetData("RunPilot.Nonce");
            string runDir = (string)domain.GetData("RunPilot.RunDir");
            string path = Path.Combine(runDir, "session.json");
            string json = File.ReadAllText(path);
            var session = SessionFile.Parse(json);
            if (session.Nonce != nonce || !SamePath(session.RunDir, runDir))
                throw new InvalidOperationException("session.json doesn't match the guard's session");
            RunPilotState.Session = session;
            RunPilotState.Start = StartParts.Parse(json);
            RunPilotState.WriteAtomic(path, SessionFile.WithoutToken(json));
            using (var self = Process.GetCurrentProcess()) RunPilotState.Pid = self.Id;
            RunPilotState.GameVersion = Application.version;
            RunPilotState.UnityVersion = Application.unityVersion;

            // 3. Exits, events, logs.
            step = "exits";
            LabExit.Prepare(runDir);
            Application.wantsToQuit += OnWantsToQuit;

            step = "logs";
            Events.OpenFile(runDir);
            LogCapture.Install(runDir);

            // 4. Adapter discovery + safety layers.
            step = "adapter";
            var adapter = AdapterLoader.Load(session.Game, session.Adapter, typeof(Plugin).Assembly.Location, p.Log);
            HostRuntime.Adapter = adapter;
            var defaultInput = new LegacyInputBackend();
            HostRuntime.Input = adapter.InputBackend ?? defaultInput;

            step = "layers";
            var harmony = new Harmony(Plugin.Guid);
            var layers = HostLayers.Apply(harmony, session, adapter);
            lock (RunPilotState.Layers) RunPilotState.Layers.AddRange(layers);
            foreach (var l in layers)
                p.Log.LogInfo("RunPilot: layer " + l.Name + " " + l.State + (l.Detail != null ? " (" + l.Detail + ")" : ""));
            var failed = layers.FirstOrDefault(l => l.State != "ok");
            if (failed != null)
            {
                LabExit.Now("arming:" + failed.Name, 1);
                return;
            }

            // 5. Window + background rendering + audio mute.
            step = "window";
            WindowKeeper.Start();
            Application.runInBackground = true;
            QualitySettings.vSyncCount = 0;
            try
            {
                AudioListener.volume = 0f;
                lock (RunPilotState.Pins)
                {
                    RunPilotState.Pins["audio_volume"] = "0";
                    RunPilotState.Pins["vsync_count"] = "0";
                }
            }
            catch (Exception)
            {
                // Some headless/stripped builds have no AudioListener; non-fatal.
            }

            // 6. Arm.
            step = "arm";
            domain.SetData("RunPilot.Armed", nonce);
            RunPilotState.Armed = true;

            // 7. Server, jobs, lease, commands, adapter init, pump, watchdog.
            step = "server";
            RunPilotState.Jobs = new JobTable(32, 256, Clock.Read);
            RunPilotState.Leases = new LeaseManager(session.LeaseTtlMs > 0 ? session.LeaseTtlMs : 5000, Clock.Read);
            HostCommands.Register();
            if (session.SelfTest) DebugCommands.Register();
            adapter.Initialize(new AdapterContext(session, harmony, p.Log, HostRuntime.Input));
            Pump.Create();
            RunPilotState.Port = HttpServer.Start(session.Port, new Router(session.Token));
            Watchdog.Start(session.OrphanExitMinutes);
            RunPilotState.WriteHello();
            p.Log.LogInfo("RunPilot (unity-bepinex5): armed for " + adapter.GameId + " (tier " + adapter.Tier + "); listening on 127.0.0.1:" + RunPilotState.Port);
        }

        static bool OnWantsToQuit()
        {
            LabExit.Now("quit-intercepted", 0);
            return false;
        }

        static bool SamePath(string a, string b)
        {
            if (a == null || b == null) return false;
            string Norm(string x) => Path.GetFullPath(x).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            return string.Equals(Norm(a), Norm(b), StringComparison.OrdinalIgnoreCase);
        }
    }
}
