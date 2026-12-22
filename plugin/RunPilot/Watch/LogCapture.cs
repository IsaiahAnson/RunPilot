using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using BepInEx.Logging;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Whole-entry log capture (PROTOCOL section 6). Unity's logMessageReceivedThreaded and a BepInEx
    /// listener only stamp and enqueue; one worker thread computes the signature, the plugin attribution and the
    /// detectors (log.new_error, log.error_loop, log.storm), then writes the LogStore and runs\&lt;id&gt;\logs.jsonl.
    /// BepInEx's own "Unity Log" source is skipped, so a Unity line is counted once.</summary>
    internal static class LogCapture
    {
        const int MaxQueued = 50000;
        const string UnitySourceName = "Unity Log";

        public static readonly LogStore Store = new LogStore(20000);

        static readonly ConcurrentQueue<LogRecord> queue = new ConcurrentQueue<LogRecord>();
        static readonly AutoResetEvent wake = new AutoResetEvent(false);
        static readonly object workGate = new object();
        static readonly RateDetector loops = new RateDetector(20, 5.0);
        static readonly RateDetector storm = new RateDetector(500, 5.0);
        static readonly HashSet<string> errorSigs = new HashSet<string>(StringComparer.Ordinal);
        static JsonlWriter file;
        static int queued, installed;
        static long dropped;                  // lines lost since the last TellLoss: the queue was full, or one couldn't be read

        public static void Install(string runDir)
        {
            if (Interlocked.Exchange(ref installed, 1) == 1) return;
            LabExit.AddFlusher("logs", Drain);    // before logs.jsonl's own flusher, so the drained lines are written
            file = new JsonlWriter(Path.Combine(runDir, "logs.jsonl"), "logs.jsonl");
            new Thread(Work) { IsBackground = true, Name = "RunPilot logs" }.Start();
            Application.logMessageReceivedThreaded += OnUnity;
            var listener = new Listener();
            BepInEx.Logging.Logger.Listeners.Add(listener);
            AsyncLoggersFlags(listener);
        }

        /// <summary>Adds the startup lines read back from LogOutput.log (flagged startup) ahead of what the worker
        /// has queued since.</summary>
        public static void AddStartup(IEnumerable<LogRecord> records)
        {
            lock (workGate)
                foreach (var r in records)
                    Process(r);
        }

        static void OnUnity(string condition, string stackTrace, LogType type)
        {
            try { Enqueue(LogLines.FromUnity(condition, stackTrace, (int)type)); }
            catch (Exception) { Interlocked.Increment(ref dropped); }
        }

        sealed class Listener : ILogListener
        {
            public void LogEvent(object sender, LogEventArgs e)
            {
                try
                {
                    string source = e.Source?.SourceName ?? "";
                    if (source == UnitySourceName) return;
                    Enqueue(LogLines.FromBepInEx(e.Level.ToString(), source, e.Data?.ToString()));
                }
                catch (Exception) { Interlocked.Increment(ref dropped); }
            }

            public void Dispose() { }
        }

        static void Enqueue(LogRecord r)
        {
            r.T = Events.T;
            r.Frame = Events.Frame;
            if (Interlocked.Increment(ref queued) > MaxQueued)
            {
                Interlocked.Decrement(ref queued);
                Interlocked.Increment(ref dropped);
                return;
            }
            queue.Enqueue(r);
            wake.Set();
        }

        /// <summary>The startup lines go first, so sequence numbers follow time; live lines wait in the queue.</summary>
        static void Work()
        {
            try { AddStartup(StartupLog.Collect()); }
            catch (Exception e) { RunPilotState.Log?.LogWarning("RunPilot: the startup log read-back failed: " + e.GetType().Name); }
            while (true)
            {
                wake.WaitOne(250);
                try { Drain(); }
                catch (Exception) { }
            }
        }

        /// <summary>Processes everything queued; LabExit's flusher calls it too.</summary>
        static void Drain()
        {
            lock (workGate)
            {
                int since = 0;
                while (queue.TryDequeue(out var r))
                {
                    Interlocked.Decrement(ref queued);
                    Process(r);
                    if (++since % 10000 == 0) TellLoss();      // a storm may never let the queue run empty
                }
                TellLoss();
            }
        }

        /// <summary>Lines that were lost get their numbers all the same, then a line that says so: a reader's dropped
        /// counts them, and a check that needs every line can't pass without them.</summary>
        static void TellLoss()
        {
            long lost = Interlocked.Exchange(ref dropped, 0);
            if (lost == 0) return;
            var notice = LogLines.Lost(lost);
            notice.T = Events.T;
            notice.Frame = Events.Frame;
            Process(notice, lost);
        }

        /// <summary>The run is over: an error the next run logs is new again, whatever this one logged.</summary>
        public static void ForgetErrors()
        {
            lock (workGate) errorSigs.Clear();
        }

        static void Process(LogRecord r, long lost = 0)
        {
            r.Sig = LogSignature.Compute(r.Level, r.Source, r.Text, r.Stack);
            if (r.Stack != null) r.Plugin = Attribution.Pick(Attribution.FrameTypes(r.Stack), GuidFor);
            var stored = Store.Add(r, lost);
            if (ReferenceEquals(stored, r))
            {
                var line = new JsonWriter();
                r.Write(line);
                file?.Append(line.ToString());
            }
            if (r.Startup) return;
            bool error = r.Level == "error" || r.Level == "fatal";
            if (error && errorSigs.Add(r.Sig))
            {
                string sig = r.Sig, plugin = r.Plugin, text = r.Text, level = r.Level;
                Events.Emit("log.new_error", w =>
                {
                    w.Name("sig"); w.Value(sig);
                    w.Name("level"); w.Value(level);
                    w.Name("plugin"); w.Value(plugin);
                    w.Name("text"); w.Value(text);
                });
            }
            if (error && loops.Hit(r.Sig, r.T))
            {
                string sig = r.Sig, plugin = r.Plugin, text = r.Text;
                Events.Emit("log.error_loop", w =>
                {
                    w.Name("sig"); w.Value(sig);
                    w.Name("plugin"); w.Value(plugin);
                    w.Name("text"); w.Value(text);
                    w.Name("count"); w.Value(20L);
                    w.Name("windowS"); w.Value(5.0);
                });
            }
            if (storm.Hit("all", r.T))
                Events.Emit("log.storm", w => { w.Name("lines"); w.Value(500L); w.Name("windowS"); w.Value(5.0); });
        }

        /// <summary>A stack frame's full type name to the GUID of the plugin whose DLL declares it, through Blame's
        /// location map (rebuilt as plugins load). The type's assembly is found once per name among the loaded
        /// assemblies; a name not found is looked up again once more assemblies have loaded.</summary>
        static string GuidFor(string type)
        {
            string location = LocationOf(type.Replace('/', '+'));
            return location != null && Blame.GuidByLocation().TryGetValue(location, out var guid) ? guid : null;
        }

        static readonly Dictionary<string, string> locationByType = new Dictionary<string, string>(StringComparer.Ordinal);
        static int assembliesSeen;

        static string LocationOf(string type)
        {
            var assemblies = AppDomain.CurrentDomain.GetAssemblies();
            if (assemblies.Length != assembliesSeen)
            {
                foreach (var key in locationByType.Where(kv => kv.Value == null).Select(kv => kv.Key).ToList())
                    locationByType.Remove(key);
                assembliesSeen = assemblies.Length;
            }
            if (locationByType.TryGetValue(type, out var known)) return known;
            string found = null;
            foreach (var asm in assemblies)
            {
                Type t;
                try { t = asm.GetType(type, false); }
                catch (Exception) { continue; }
                if (t == null) continue;
                found = Blame.Location(asm);
                break;
            }
            if (locationByType.Count > 20000) locationByType.Clear();
            locationByType[type] = found;
            return found;
        }

        /// <summary>AsyncLoggers (a preloader patcher in the lab profile) dispatches listeners on its own threads and
        /// filters sources by its LogLevels.cfg. Its public API marks this listener synchronous and unfiltered.</summary>
        static void AsyncLoggersFlags(ILogListener listener)
        {
            var api = AppDomain.CurrentDomain.GetAssemblies()
                .Select(a => a.GetType("AsyncLoggers.API.AsyncLoggersAPI", false)).FirstOrDefault(t => t != null);
            if (api == null) return;
            string detail;
            bool ok = false;
            try
            {
                var flagsType = api.GetNestedType("LogListenerFlags", BindingFlags.Public);
                var update = api.GetMethod("UpdateListenerFlags", BindingFlags.Public | BindingFlags.Static);
                if (flagsType == null || update == null)
                    detail = "AsyncLoggers is loaded without UpdateListenerFlags; its filters may hide lines";
                else
                {
                    long flags = Convert.ToInt64(Enum.Parse(flagsType, "SyncHandling")) | Convert.ToInt64(Enum.Parse(flagsType, "IgnoreFilters"));
                    update.Invoke(null, new[] { listener, Enum.ToObject(flagsType, flags) });
                    ok = true;
                    detail = "AsyncLoggers: listener synchronous and unfiltered";
                }
            }
            catch (Exception e)
            {
                detail = "AsyncLoggers flags failed: " + (e.InnerException ?? e).GetType().Name;
            }
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("log_capture", ok, detail));
        }
    }
}
