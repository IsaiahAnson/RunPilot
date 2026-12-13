using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using BepInEx;
using HarmonyLib;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>The plugin's start (design §9.3), called from Awake: mode, session, exits, layers, window, arm,
    /// sign-in check, server. In a profile without runpilot.profile.json it does nothing. In a lab profile any
    /// failure ends the game through LabExit, so a lab game never plays unarmed.</summary>
    public static class Arming
    {
        static string step = "mode";
        static MethodBase firstLocalUser;
        static PropertyInfo userProfile;
        static FieldInfo profileFileSystem, profileName;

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
                // Without the marker check there's no knowing this is a lab; the guard still ends an unarmed lab
                // game before it loads a profile.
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
            // 2. Session: the token stays in memory; the file loses it.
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

            // 3. Exits.
            step = "exits";
            LabExit.Prepare(runDir);
            Application.wantsToQuit += OnWantsToQuit;

            // 3b. Logs and events: capture starts before the layers, so their lines and events reach the run folder.
            step = "logs";
            Events.OpenFile(runDir);
            LogCapture.Install(runDir);

            // 4. Layers: all of them are tried, then the whole list is checked.
            step = "layers";
            var layers = Layers.Apply(new Harmony(Plugin.Guid), session);
            lock (RunPilotState.Layers) RunPilotState.Layers.AddRange(layers);
            foreach (var l in layers)
                p.Log.LogInfo("RunPilot: layer " + l.Name + " " + l.State + (l.Detail != null ? " (" + l.Detail + ")" : ""));
            var failed = layers.FirstOrDefault(l => l.State != "ok");
            if (failed != null)
            {
                LabExit.Now("arming:" + failed.Name, 1);
                return;
            }

            // 5. Window.
            step = "window";
            WindowKeeper.Start();
            Application.runInBackground = true;

            // 6. Arm: the guard's Save and LoadUserProfiles checks now pass for the lab file system.
            step = "arm";
            domain.SetData("RunPilot.Armed", nonce);
            RunPilotState.Armed = true;

            // 7. Sign-in check.
            step = "signin";
            SubscribeSignIn();

            // 8. Server: the game reads, the jobs and the lease, the commands, the pump, the listener, the watchdog.
            step = "server";
            GameReads.Bind();
            EventHooks.Install();
            WatchSets.Install(new Harmony(Plugin.Guid));
            Sampler.Install(runDir);
            SetupHooks.Install(new Harmony(Plugin.Guid));
            var input = new Harmony(Plugin.Guid + ".input");   // its own id: a half-applied shim is undone by id
            InputPatches.Install(input);
            LookController.Install(input);
            RunPilotState.Jobs = new JobTable(32, 256, Clock.Read);
            RunPilotState.Leases = new LeaseManager(session.LeaseTtlMs > 0 ? session.LeaseTtlMs : 5000, Clock.Read);
            GameCommands.Register();
            HarnessCommands.Register();
            StateCommands.Register();
            SightCommands.Register();
            RunStart.Register();
            RunEnd.Register();
            SetupCommands.Register();
            InputCommands.Register();
            AutopilotCommands.Register();
            if (session.SelfTest) DebugCommands.Register();
            Pump.Create();
            RunPilotState.Port = HttpServer.Start(session.Port, new Router(session.Token));
            Watchdog.Start(session.OrphanExitMinutes);
            RunPilotState.WriteHello();
            p.Log.LogInfo("RunPilot: armed; listening on 127.0.0.1:" + RunPilotState.Port);
        }

        static bool OnWantsToQuit()
        {
            LabExit.Now("quit-intercepted", 0);
            return false;
        }

        static void SubscribeSignIn()
        {
            var signIn = Bind.Event(PluginRows.UserSignIn);
            firstLocalUser = Bind.Method(PluginRows.FirstLocalUser);
            userProfile = Bind.Property(PluginRows.LocalUserProfile);
            profileFileSystem = Bind.Field(GameMembers.UserProfileFileSystem);
            profileName = Bind.Field(PluginRows.UserProfileName);
            // OnSignIn takes object, so the delegate binds without naming RoR2.LocalUser here.
            var handler = Delegate.CreateDelegate(signIn.EventHandlerType, typeof(Arming).GetMethod(nameof(OnSignIn), BindingFlags.NonPublic | BindingFlags.Static));
            signIn.AddEventHandler(null, handler);
        }

        /// <summary>The first local user's profile must live on the lab file system, the same object the cloud
        /// redirect installed.</summary>
        static void OnSignIn(object user)
        {
            try
            {
                object first = firstLocalUser.Invoke(null, null);
                object profile = first == null ? null : userProfile.GetValue(first);
                object fs = profile == null ? null : profileFileSystem.GetValue(profile);
                object lab = AppDomain.CurrentDomain.GetData("RunPilot.LabFs");
                if (fs == null || lab == null || !ReferenceEquals(fs, lab))
                {
                    RunPilotState.TestProfileFileSystem = "other";
                    LabExit.Now("signin-not-lab", 1);
                    return;
                }
                RunPilotState.TestProfileName = profileName.GetValue(profile) as string;
                RunPilotState.TestProfileFileSystem = "lab";
            }
            catch (Exception)
            {
                LabExit.Now("signin-not-lab", 1);
            }
        }

        static bool SamePath(string a, string b)
        {
            if (a == null || b == null) return false;
            string Norm(string x) => Path.GetFullPath(x).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
            return string.Equals(Norm(a), Norm(b), StringComparison.OrdinalIgnoreCase);
        }
    }
}
