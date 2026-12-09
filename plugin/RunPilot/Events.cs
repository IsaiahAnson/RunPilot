using System;
using System.Diagnostics;
using System.Globalization;
using System.Threading;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The event stream (PROTOCOL §5). Every module emits through Emit, from any thread. Task 13b keeps
    /// events in the ring only; Task 17 also appends them to runs\&lt;id&gt;\events.jsonl.</summary>
    public static class Events
    {
        public static readonly EventRing Ring = new EventRing(8192);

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
            var w = new JsonWriter();
            w.BeginObject();
            data?.Invoke(w);
            w.EndObject();
            string wall = DateTimeOffset.Now.ToString("yyyy-MM-dd'T'HH:mm:ss.fffzzz", CultureInfo.InvariantCulture);
            Ring.Append(kind, Json.Parse(w.ToString()), T, Frame, GameTime, wall);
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
