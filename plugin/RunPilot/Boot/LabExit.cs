using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using BepInEx.Logging;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Every lab game ends here (PROTOCOL §1): flush, write exit.json, TerminateProcess. The game never
    /// runs Application.Quit. Codes: 0 for quit-requested, orphan and quit-intercepted, 1 for everything else.</summary>
    public static class LabExit
    {
        const int FlushWaitMs = 2000;

        static int exiting;
        static int exitingThread;
        static volatile string runDir;
        static volatile KeyValuePair<string, Action>[] flushers = new KeyValuePair<string, Action>[0];
        static readonly object addGate = new object();
        static readonly ManualResetEvent wake = new ManualResetEvent(false);
        static readonly ManualResetEvent flushed = new ManualResetEvent(false);
        static Thread flusherThread;
        static DiskLogListener diskLog;
        static byte[] buffer;

        public static bool Exiting { get { return Volatile.Read(ref exiting) != 0; } }

        /// <summary>Gets everything the exit needs ready while the game is healthy: binds the two kernel32 calls,
        /// allocates the exit.json buffer, parks the flusher thread and finds BepInEx's disk log.</summary>
        public static void Prepare(string dir)
        {
            runDir = dir;
            Marshal.Prelink(typeof(Native).GetMethod(nameof(Native.TerminateProcess)));
            Marshal.Prelink(typeof(Native).GetMethod(nameof(Native.GetCurrentProcess)));
            Marshal.Prelink(typeof(Native).GetMethod(nameof(Native.SetPriorityClass)));
            buffer = new byte[4096];
            diskLog = FindDiskLog();
            StartFlusher();
        }

        /// <summary>Adds a flush that runs, on the flusher thread, before exit.json is written.</summary>
        public static void AddFlusher(string name, Action flush)
        {
            if (flush == null) throw new ArgumentNullException(nameof(flush));
            lock (addGate)
            {
                var next = new KeyValuePair<string, Action>[flushers.Length + 1];
                flushers.CopyTo(next, 0);
                next[flushers.Length] = new KeyValuePair<string, Action>(name, flush);
                flushers = next;
            }
        }

        /// <summary>Ends the game. Callable from any thread; only the first call proceeds. A second call from
        /// another thread parks that thread until the process ends; one from the exiting thread returns.</summary>
        public static void Now(string reason, int code)
        {
            int me = Thread.CurrentThread.ManagedThreadId;
            if (Interlocked.CompareExchange(ref exiting, 1, 0) != 0)
            {
                if (Volatile.Read(ref exitingThread) == me) return;
                Thread.Sleep(Timeout.Infinite);
            }
            Volatile.Write(ref exitingThread, me);
            RunPilotState.Stage = "exiting";

            // Windows gives the game's memory back (over 4 GB) on the process's own last thread, at its priority.
            // On a full PC that thread waited behind every other one and the process stayed up to 177 s (issue 73).
            try { Native.SetPriorityClass(Native.GetCurrentProcess(), Native.HIGH_PRIORITY_CLASS); } catch (Exception) { }

            // A clip the game holds would outlive the process and leave his mouse stuck on one point.
            if (CursorShim.ReleaseStray() != null)
                try { RunPilotState.Log?.LogMessage("RunPilot: freed the cursor at exit"); } catch (Exception) { }

            try { RunPilotState.Log?.LogMessage("RunPilot: exiting (" + reason + ", code " + code + ")"); } catch (Exception) { }
            try
            {
                Events.Emit("harness.exit", w =>
                {
                    w.Name("reason"); w.Value(reason);
                    w.Name("code"); w.Value((long)code);
                });
            }
            catch (Exception) { }

            try
            {
                StartFlusher();
                wake.Set();
                flushed.WaitOne(FlushWaitMs);
            }
            catch (Exception) { }

            try { WriteExitJson(reason, code); } catch (Exception) { }

            Native.TerminateProcess(Native.GetCurrentProcess(), (uint)code);
            Thread.Sleep(Timeout.Infinite);
        }

        static void StartFlusher()
        {
            lock (addGate)
            {
                if (flusherThread != null) return;
                flusherThread = new Thread(FlushOnce) { IsBackground = true, Name = "RunPilot LabExit" };
                flusherThread.Start();
            }
        }

        /// <summary>The parked flusher: waits for the exit, runs every flusher, then flushes the BepInEx log.</summary>
        static void FlushOnce()
        {
            wake.WaitOne();
            foreach (var f in flushers)
            {
                try { f.Value(); }
                catch (Exception e)
                {
                    try { RunPilotState.Log?.LogWarning("RunPilot: flusher " + f.Key + " failed: " + e.GetType().Name); } catch (Exception) { }
                }
            }
            try { (diskLog ?? FindDiskLog())?.LogWriter?.Flush(); } catch (Exception) { }
            flushed.Set();
        }

        static DiskLogListener FindDiskLog()
        {
            try { return Logger.Listeners.OfType<DiskLogListener>().FirstOrDefault(); }
            catch (Exception) { return null; }
        }

        /// <summary>exit.json, flushed to disk: {reason, code, frame, utc}. Skipped when no run folder is known
        /// (a lab profile started without the guard's session).</summary>
        static void WriteExitJson(string reason, int code)
        {
            string dir = runDir;
            if (dir == null) return;
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("reason"); w.Value(reason);
            w.Name("code"); w.Value((long)code);
            w.Name("frame"); w.Value(Events.Frame);
            w.Name("utc"); w.Value(DateTime.UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture));
            w.EndObject();
            string text = w.ToString();

            byte[] bytes = buffer;
            int length;
            if (bytes != null && Encoding.UTF8.GetMaxByteCount(text.Length) <= bytes.Length)
                length = Encoding.UTF8.GetBytes(text, 0, text.Length, bytes, 0);
            else
            {
                bytes = Encoding.UTF8.GetBytes(text);
                length = bytes.Length;
            }
            using (var fs = new FileStream(Path.Combine(dir, "exit.json"), FileMode.Create, FileAccess.Write, FileShare.Read, 4096, FileOptions.WriteThrough))
            {
                fs.Write(bytes, 0, length);
                fs.Flush(true);
            }
        }
    }
}
