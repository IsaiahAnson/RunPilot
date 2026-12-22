using System;
using System.Reflection;
using System.Threading;
using RunPilot.Core;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RunPilot
{
    /// <summary>The main-thread heartbeat on its own GameObject("RunPilot"). First of all, once a second: the lobby
    /// check, on its own, so that nothing else that throws can keep it from running. Each frame: the frame counter and
    /// times, the FrameSnapshot swap (only on a change), the run stopwatch, the lease-lapse check, the window keeper
    /// every 0.5 s, then the jobs within 2 ms. It also runs virtual input's dead-man timer, and its tick handler
    /// moves the virtual buttons on. Each second: readiness and the job sweep. The tick
    /// clock counts RoR2Application.onFixedUpdate. Nothing here allocates while idle.</summary>
    public sealed class Pump : MonoBehaviour
    {
        static long tick;
        static volatile bool inLobby;
        static string scene = "";
        static Type lobbyType;
        static string lobbyName;

        static readonly Action ReleaseInput = () =>
        {
            VirtualInput.ReleaseAll();
            GameSpeed.Abandoned();
        };
        static readonly Action StopAutopilot = () => AutopilotRun.RequestStop();
        static readonly Action SetOwnerHuman = () => VirtualInput.Owner = InputOwner.Human;   // emits input.owner
        static readonly Action<Lease> EmitExpired = l =>
        {
            Events.Emit("harness.lease_expired", w =>
            {
                w.Name("leaseId"); w.Value(l.Id);
                w.Name("owner"); w.Value(l.Owner);
            });
            CallWatch.Off("the lease lapsed");
        };

        long windowMs, secondMs, lastErrorMs = -60000;
        int frames;

        /// <summary>Fixed-update ticks since the pump started.</summary>
        public static long Tick { get { return Interlocked.Read(ref tick); } }

        /// <summary>The lobby manager reported a lobby at the latest 1 s check.</summary>
        public static bool InLobby { get { return inLobby; } }

        public static Pump Create()
        {
            scene = SceneManager.GetActiveScene().name ?? "";
            SceneManager.activeSceneChanged += OnSceneChanged;
            var fixedUpdate = GameReads.FixedUpdate;
            var onFixed = typeof(Pump).GetMethod(nameof(OnFixedUpdate), BindingFlags.NonPublic | BindingFlags.Static);
            fixedUpdate.AddEventHandler(null, Delegate.CreateDelegate(fixedUpdate.EventHandlerType, onFixed));
            FrameSnapshot.LastFrameMs = Clock.Ms;

            var go = new GameObject("RunPilot");
            DontDestroyOnLoad(go);
            go.hideFlags = HideFlags.HideAndDontSave;
            Capturer.Create(go);
            return go.AddComponent<Pump>();
        }

        static void OnFixedUpdate()
        {
            try
            {
                VirtualInput.Tick(Interlocked.Increment(ref tick));
            }
            catch (Exception)
            {
                // never let the tick clock break the game's fixed update.
            }
        }

        static void OnSceneChanged(Scene from, Scene to)
        {
            scene = to.name ?? "";
        }

        readonly HostWatchdog watchdog = new HostWatchdog();

        /// <summary>No lobby and no networked run. A state that can't be read isn't known to be single player, and
        /// HostWatchdog ends the game over it as well; the log line says which it was.</summary>
        static readonly Func<bool> SessionSafe = () =>
        {
            try
            {
                object manager = GameReads.LobbyManager();
                bool lobby = Readiness.Alive(manager) && GameReads.IsInLobby(manager);
                inLobby = lobby;
                if (!LobbyRules.ShouldExit(lobby, Readiness.Alive(GameReads.RunInstance()), GameReads.ClientActive(), GameReads.SinglePlayer()))
                    return true;
                RunPilotState.Log?.LogWarning("RunPilot: a lobby or multiplayer session started; ending the lab game");
                return false;
            }
            catch (Exception e)
            {
                RunPilotState.Log?.LogError("RunPilot: the lobby state couldn't be read (" + e.GetType().Name + ": " + e.Message + "); ending the lab game");
                throw;
            }
        };

        void Update()
        {
            // Apart from the frame, whose errors are caught and skipped.
            if (LabExit.Exiting) return;
            if (!watchdog.AllowsFrame(Clock.Ms, SessionSafe))
            {
                LabExit.Now("lobby", 1);
                return;
            }

            try
            {
                Frame();
            }
            catch (Exception e)
            {
                long now = Clock.Ms;
                if (now - lastErrorMs < 60000) return;
                lastErrorMs = now;
                RunPilotState.Log?.LogError("RunPilot: the pump failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        void Frame()
        {
            long now = Clock.Ms;
            WindowKeeper.Frame();
            Shortcuts.Frame();
            BootMarks.Frame();
            Events.Frame = Events.Frame + 1;
            FrameSnapshot.LastFrameMs = now;
            frames++;

            bool paused = GameReads.Paused();
            float timeScale = Time.timeScale;
            bool focused = Application.isFocused;
            if (!FrameSnapshot.Current.Same(scene, paused, timeScale, focused))
                FrameSnapshot.Current = new FrameSnapshot(scene, paused, timeScale, focused);

            object run = GameReads.RunInstance();
            Events.GameTime = Readiness.Alive(run) ? GameReads.RunStopwatch(run) : (double?)null;

            if (RunPilotState.Leases != null)
                LeaseLapse.Run(RunPilotState.Leases, ReleaseInput, StopAutopilot, SetOwnerHuman, EmitExpired);
            VirtualInput.Frame(now);

            if (now - windowMs >= 500)
            {
                windowMs = now;
                WindowKeeper.Tick();
                InputShield.Tick();
                CursorShim.Tick();
            }

            if (now - secondMs >= 1000)
            {
                FrameSnapshot.Fps = frames;
                frames = 0;
                secondMs = now;
                Second();
            }

            JobRunner.Step();
        }

        static void Second()
        {
            JobRunner.Sweep();
            if (LabExit.Exiting) return;
            EventHooks.Second();

            object manager = GameReads.LobbyManager();
            string managerName = Readiness.Alive(manager) ? LobbyName(manager.GetType()) : null;

            bool ready = Readiness.Evaluate(out string stage, out string why);
            bool turnedReady = ready && !RunPilotState.Ready;
            RunPilotState.Ready = ready;
            RunPilotState.Why = why;
            RunPilotState.Stage = stage;
            RunPilotState.LobbyManager = managerName;
            if (turnedReady) Events.Emit("harness.ready", w => { w.Name("stage"); w.Value(stage); });
            // A write that throws leaves helloSync's record as it was, so the next second writes again.
            helloSync.Write(HelloSync.Key(ready, why, stage, managerName), RunPilotState.WriteHello);
        }

        static readonly HelloSync helloSync = new HelloSync();

        /// <summary>hello.lobbyManager: steam, eos, or the type's full name; cached per type.</summary>
        static string LobbyName(Type t)
        {
            if (t == lobbyType) return lobbyName;
            lobbyType = t;
            lobbyName = t.Name == "SteamworksLobbyManager" ? "steam" : t.Name == "EOSLobbyManager" ? "eos" : t.FullName;
            return lobbyName;
        }
    }
}
