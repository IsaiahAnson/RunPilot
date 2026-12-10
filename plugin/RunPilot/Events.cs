using System;
using System.Diagnostics;
using System.Globalization;
using System.Threading;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The event stream (PROTOCOL §5). Every module emits through Emit, from any thread. Each event goes
    /// to the ring and, once OpenFile has run (arming), to runs\&lt;id&gt;\events.jsonl in sequence order.</summary>
    public static class Events
    {
        public static readonly EventRing Ring = new EventRing(8192);

        static readonly object appendGate = new object();
        static JsonlWriter file;

        /// <summary>Starts appending every event to runDir\events.jsonl; its flusher runs during LabExit, after
        /// LabExit's own harness.exit event.</summary>
        internal static void OpenFile(string runDir)
        {
            lock (appendGate)
                if (file == null) file = new JsonlWriter(System.IO.Path.Combine(runDir, "events.jsonl"), "events.jsonl");
        }

        static readonly Stopwatch clock = Stopwatch.StartNew();
        static readonly double startOffset = SecondsSinceProcessStart();

        static long frame;
        static long gtBits = BitConverter.DoubleToInt64Bits(double.NaN);

        /// <summary>The frame counter Task 14's pump advances on the main thread.</summary>
        public static long Frame
        {
            get { return Interlocked.Read(ref frame); }
            set { Interlocked.Exchange(ref frame, value); }
        }

        /// <summary>The run stopwatch in seconds, or null outside a run. Task 14's pump keeps it current.</summary>
        public static double? GameTime
        {
            get
            {
                double gt = BitConverter.Int64BitsToDouble(Interlocked.Read(ref gtBits));
                return double.IsNaN(gt) ? (double?)null : gt;
            }
            set { Interlocked.Exchange(ref gtBits, BitConverter.DoubleToInt64Bits(value ?? double.NaN)); }
        }

        /// <summary>Realtime seconds since the game process started, readable from any thread.</summary>
        public static double T { get { return startOffset + clock.Elapsed.TotalSeconds; } }

        /// <summary>Appends one event. data writes the members of the event's data object; it runs at once, so it
        /// may capture only values the caller already copied out of the game's objects.</summary>
        public static void Emit(string kind, Action<JsonWriter> data)
        {
            Emit(kind, data, out _, out _, out _);
        }

        /// <summary>The same, reporting the event's seq, frame and t (harness.mark returns them).</summary>
        public static void Emit(string kind, Action<JsonWriter> data, out long seq, out long frame, out double t)
        {
            var w = new JsonWriter();
            w.BeginObject();
            data?.Invoke(w);
            w.EndObject();
            string wall = DateTimeOffset.Now.ToString("yyyy-MM-dd'T'HH:mm:ss.fffzzz", CultureInfo.InvariantCulture);
            var value = Json.Parse(w.ToString());
            t = T;
            lock (appendGate)
            {
                frame = Frame;
                double? g = GameTime;
                seq = Ring.Append(kind, value, t, frame, g, wall);
                if (file == null) return;
                var line = new JsonWriter();
                new EventRecord(seq, kind, value, t, frame, g, wall).Write(line);
                file.Append(line.ToString());
            }
        }

        static double SecondsSinceProcessStart()
        {
            try
            {
                using (var self = Process.GetCurrentProcess())
                    return Math.Max(0, (DateTime.Now - self.StartTime).TotalSeconds);
            }
            catch (Exception)
            {
                return 0;
            }
        }
    }
}
