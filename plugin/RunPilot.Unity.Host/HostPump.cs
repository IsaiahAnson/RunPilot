using System;
using System.Threading;
using RunPilot.Core;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RunPilot
{
    /// <summary>Universal Unity Mono main-thread heartbeat on GameObject("RunPilot"). Drives FrameSnapshot,
    /// FixedUpdate tick clock, lease-lapse release, window/cursor keepers, lobby/multiplayer watchdog, adapter
    /// callbacks, readiness, hello.json sync, and JobRunner stepping within a 2 ms frame budget.</summary>
    public sealed class Pump : MonoBehaviour
    {
        static long tick;
        static volatile bool inLobby;
        static string scene = "";
        static readonly HelloSync helloSync = new HelloSync();

        static readonly Action ReleaseInput = () =>
        {
            HostRuntime.Input?.ReleaseAll();
            HostRuntime.Adapter?.OnLeaseExpired();
        };
        static readonly Action StopAutopilot = () => { };
        static readonly Action SetOwnerHuman = () =>
        {
            if (RunPilotState.Owner != InputOwner.Human)
            {
                RunPilotState.Owner = InputOwner.Human;
                Events.Emit("input.owner", w => { w.Name("owner"); w.Value("Human"); });
            }
        };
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

        public static long Tick { get { return Interlocked.Read(ref tick); } }
        public static bool InLobby { get { return inLobby; } }

        public static Pump Create()
        {
            scene = SceneManager.GetActiveScene().name ?? "";
            SceneManager.activeSceneChanged += OnSceneChanged;
            FrameSnapshot.LastFrameMs = Clock.Ms;

            var go = new GameObject("RunPilot");
            DontDestroyOnLoad(go);
            go.hideFlags = HideFlags.HideAndDontSave;
            Capturer.Create(go);
            return go.AddComponent<Pump>();
        }

        static void OnSceneChanged(Scene from, Scene to)
        {
            scene = to.name ?? "";
            Events.Emit("scene.changed", w =>
            {
                w.Name("scene"); w.Value(scene);
                w.Name("previous"); w.Value(from.name ?? "");
            });
        }

        void FixedUpdate()
        {
            try
            {
                long t = Interlocked.Increment(ref tick);
                HostRuntime.Adapter?.OnFixedTick(t);
                CallWatch.Tick();
            }
            catch (Exception)
            {
                // never let a tick hook break the game's physics loop.
            }
        }

        readonly HostWatchdog watchdog = new HostWatchdog();
        static readonly Func<bool> SessionSafe = () =>
        {
            var adapter = HostRuntime.Adapter;
            inLobby = adapter != null && adapter.IsInLobby();
            return !LobbyRules.HostShouldExit(inLobby, adapter == null || adapter.IsSinglePlayer());
        };

        void Update()
        {
            // Independent of the frame, the once-a-second jobs and their error throttle.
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
            var adapter = HostRuntime.Adapter;
            WindowKeeper.Frame();
            Events.Frame = Events.Frame + 1;
            FrameSnapshot.LastFrameMs = now;
            frames++;

            bool paused = adapter != null ? adapter.IsPaused() : Time.timeScale == 0f;
            float timeScale = Time.timeScale;
            bool focused = Application.isFocused;
            if (!FrameSnapshot.Current.Same(scene, paused, timeScale, focused))
                FrameSnapshot.Current = new FrameSnapshot(scene, paused, timeScale, focused);

            Events.GameTime = adapter?.SessionTime();

            if (RunPilotState.Leases != null)
                LeaseLapse.Run(RunPilotState.Leases, ReleaseInput, StopAutopilot, SetOwnerHuman, EmitExpired);

            HostRuntime.Input?.OnFrame(now);
            adapter?.OnFrame(now);

            if (now - windowMs >= 500)
            {
                windowMs = now;
                WindowKeeper.Tick();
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

            var adapter = HostRuntime.Adapter;
            adapter?.OnSecond();

            string managerName = adapter?.LobbyManagerName();

            bool ready = adapter != null
                ? adapter.EvaluateReadiness(out string stage, out string why)
                : FallbackReadiness(out stage, out why);
            bool turnedReady = ready && !RunPilotState.Ready;
            RunPilotState.Ready = ready;
            RunPilotState.Why = why;
            RunPilotState.Stage = stage;
            RunPilotState.LobbyManager = managerName;
            if (turnedReady) Events.Emit("harness.ready", w => { w.Name("stage"); w.Value(stage); });
            helloSync.Write(HelloSync.Key(ready, why, stage, managerName), RunPilotState.WriteHello);
        }

        static bool FallbackReadiness(out string stage, out string why)
        {
            if (Events.Frame <= 0)
            {
                stage = "boot";
                why = "waiting for first frame";
                return false;
            }
            stage = string.IsNullOrEmpty(scene) ? "boot" : "title";
            why = null;
            return !string.IsNullOrEmpty(scene);
        }
    }
}
