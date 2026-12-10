using System;
using System.Diagnostics;
using System.Threading;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The plugin's monotonic clock in milliseconds, readable from any thread: the jobs, the lease, the
    /// frame times and the watchdog all count on it.</summary>
    internal static class Clock
    {
        static readonly Stopwatch Watch = Stopwatch.StartNew();

        public static long Ms { get { return Watch.ElapsedMilliseconds; } }

        public static readonly Func<long> Read = () => Watch.ElapsedMilliseconds;
    }

    /// <summary>A background thread every 250 ms: job deadlines, the stall mark, /v1/quit and the orphan exit, and
    /// the listener self-probe. It never touches Unity, so it works while the main thread hangs.</summary>
    public static class Watchdog
    {
        const int PeriodMs = 250;
        const long StallMs = 3000;
        const long ProbeEveryMs = 10000;

        static Thread thread;
        static long orphanMs;
        static long lastAuthedMs;
        static long nextProbeMs;
        static int probeFailures;
        static volatile bool quitRequested;
        static volatile bool stalled;

        /// <summary>True while no frame has come for 3 s; /v1/call and /v1/capture then answer 503.</summary>
        public static bool Stalled { get { return stalled; } }

        /// <summary>Set by POST /v1/quit; the next tick runs LabExit("quit-requested", 0).</summary>
        public static void RequestQuit() { quitRequested = true; }

        /// <summary>An authenticated request other than GET hello or health: it holds off the orphan exit.</summary>
        public static void Authed() { Interlocked.Exchange(ref lastAuthedMs, Clock.Ms); }

        public static void Start(double orphanExitMinutes)
        {
            if (thread != null) throw new InvalidOperationException("the watchdog already runs");
            orphanMs = orphanExitMinutes > 0 ? (long)(orphanExitMinutes * 60000) : 0;
            Interlocked.Exchange(ref lastAuthedMs, Clock.Ms);
            nextProbeMs = Clock.Ms + ProbeEveryMs;
            thread = new Thread(Loop) { IsBackground = true, Name = "RunPilot watchdog" };
            thread.Start();
        }

        static void Loop()
        {
            long lastErrorMs = -60000;
            while (true)
            {
                try
                {
                    Tick();
                }
                catch (Exception e)
                {
                    long now = Clock.Ms;
                    if (now - lastErrorMs >= 60000)
                    {
                        lastErrorMs = now;
                        RunPilotState.Log?.LogError("RunPilot: watchdog tick failed: " + e.GetType().Name + ": " + e.Message);
                    }
                }
                Thread.Sleep(PeriodMs);
            }
        }

        static void Tick()
        {
            if (quitRequested) LabExit.Now("quit-requested", 0);
            RunPilotState.Jobs?.ExpireDeadlines();

            long now = Clock.Ms;
            if (Events.Frame > 0)
            {
                long age = now - FrameSnapshot.LastFrameMs;
                if (age > StallMs && !stalled)
                {
                    stalled = true;
                    RunPilotState.Log?.LogWarning("RunPilot: no frame for " + age + " ms; calls answer 503 until frames resume");
                    Events.Emit("harness.stall", w => { w.Name("frameAgeMs"); w.Value(age); });
                }
                else if (age <= StallMs && stalled)
                {
                    stalled = false;
                    RunPilotState.Log?.LogInfo("RunPilot: frames resumed");
                }
            }

            if (orphanMs > 0 && now - Interlocked.Read(ref lastAuthedMs) > orphanMs)
            {
                RunPilotState.Log?.LogWarning("RunPilot: no request for " + (orphanMs / 60000.0) + " min; ending the orphaned game");
                LabExit.Now("orphan", 0);
            }

            if (now >= nextProbeMs)
            {
                nextProbeMs = now + ProbeEveryMs;
                if (HttpServer.Probe()) probeFailures = 0;
                else if (++probeFailures >= 2)
                {
                    probeFailures = 0;
                    RunPilotState.Log?.LogWarning("RunPilot: the listener failed two self-probes; rebuilding it");
                    HttpServer.Rebuild();
                }
            }
        }
    }
}
