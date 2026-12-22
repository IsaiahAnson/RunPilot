using System;
using System.Collections.Generic;
using System.Globalization;

namespace RunPilot.Core
{
    /// <summary>One log entry, as PROTOCOL section 6 writes it: the first line in Text, the rest in Stack.
    /// T is when the entry first appeared; Repeat counts the identical lines merged into it.</summary>
    public sealed class LogRecord
    {
        public long Seq;
        public double T;
        public long Frame;
        public string Level, Source, Plugin, Sig, Text, Stack;
        public bool Exception, Startup;
        public int Repeat;

        public void Write(JsonWriter w)
        {
            w.BeginObject();
            w.Name("seq"); w.Value(Seq);
            w.Name("t"); w.Value(T);
            w.Name("frame"); w.Value(Frame);
            w.Name("level"); w.Value(Level);
            w.Name("source"); w.Value(Source);
            w.Name("plugin"); w.Value(Plugin);
            w.Name("sig"); w.Value(Sig);
            w.Name("text"); w.Value(Text);
            w.Name("stack"); w.Value(Stack);
            w.Name("repeat"); w.Value((long)Repeat);
            if (Exception) { w.Name("exception"); w.Value(true); }
            if (Startup) { w.Name("startup"); w.Value(true); }
            w.EndObject();
        }
    }

    /// <summary>The newest log records, numbered from 1, plus counts that cover every line since the store began.
    /// One lock guards it.</summary>
    public sealed class LogStore
    {
        /// <summary>Wire levels, most severe first.</summary>
        static readonly string[] Levels = { "fatal", "error", "warning", "message", "info", "debug" };

        sealed class SigStats
        {
            public string Sig, Level, Plugin, Text;
            public long Count;
            public double First, Last;
        }

        readonly object gate = new object();
        readonly LogRecord[] slots;
        readonly Dictionary<string, SigStats> bySig = new Dictionary<string, SigStats>(StringComparer.Ordinal);
        readonly Dictionary<string, long> counts = new Dictionary<string, long>(StringComparer.Ordinal);
        long lastSeq;
        LogRecord last;

        public LogStore(int capacity = 20000)
        {
            if (capacity < 1) throw new ArgumentOutOfRangeException(nameof(capacity), "a store holds at least one record");
            slots = new LogRecord[capacity];
        }

        /// <summary>Stores r and returns it with its Seq set. A line with the last record's signature and text, at most
        /// 1 s after that record began, is merged instead: the last record's Repeat goes up and it is returned. A line
        /// that differs only in a number has the same signature, but its text would be lost, so it stays a record of
        /// its own. A startup line never merges into a live one, nor a line stamped before the record it would join.
        /// lost is how many lines before r never got here: their numbers stay empty, Read counts them as dropped, and
        /// so does whoever reads logs.jsonl.</summary>
        public LogRecord Add(LogRecord r, long lost = 0)
        {
            if (r == null) throw new ArgumentNullException(nameof(r));
            if (lost < 0) throw new ArgumentOutOfRangeException(nameof(lost), "a loss can't be negative");
            lock (gate)
            {
                Count(r);
                if (lost > 0)
                {
                    last = null;
                    for (long seq = lastSeq + lost, stop = Math.Max(lastSeq, seq - slots.Length); seq > stop; seq--)
                        slots[(int)((seq - 1) % slots.Length)] = null;
                    lastSeq += lost;
                }
                if (last != null && r.Sig != null && r.Sig == last.Sig && r.Text == last.Text && r.Startup == last.Startup
                    && r.T >= last.T && r.T - last.T <= 1.0)
                {
                    last.Repeat++;
                    return last;
                }
                r.Seq = ++lastSeq;
                if (r.Repeat < 1) r.Repeat = 1;
                slots[(int)((r.Seq - 1) % slots.Length)] = r;
                last = r;
                return r;
            }
        }

        /// <summary>Records after the cursor, oldest first. minLevel keeps that level and the more severe ones (null
        /// keeps all; an unknown level is an InvalidRequest); sig and plugin match exactly when given.</summary>
        public ReadResult<LogRecord> Read(long after, string minLevel, string sig, string plugin, int limit)
        {
            if (limit < 0) throw new ArgumentOutOfRangeException(nameof(limit), "limit can't be negative");
            int maxRank = Levels.Length - 1;
            if (!string.IsNullOrEmpty(minLevel))
            {
                maxRank = Rank(minLevel.ToLowerInvariant());
                if (maxRank >= Levels.Length)
                {
                    var data = new JsonObject();
                    data["arg"] = new JsonString("min");
                    data["want"] = new JsonString(string.Join("|", Levels));
                    throw new ApiException(ErrorKind.InvalidRequest, "unknown log level '" + minLevel + "'", data: data);
                }
            }
            if (after < 0) after = 0;
            var items = new List<LogRecord>();
            lock (gate)
            {
                long oldest = Math.Max(1, lastSeq - slots.Length + 1);
                long dropped = Math.Max(0, oldest - 1 - after);
                long next = after;
                for (long seq = Math.Max(after + 1, oldest); seq <= lastSeq && items.Count < limit; seq++)
                {
                    var r = slots[(int)((seq - 1) % slots.Length)];
                    next = seq;
                    if (r == null)
                    {
                        dropped++;
                        continue;
                    }
                    if (Rank(r.Level) <= maxRank && (sig == null || r.Sig == sig) && (plugin == null || r.Plugin == plugin)) items.Add(r);
                }
                return new ReadResult<LogRecord>(items, next, dropped);
            }
        }

        /// <summary>{bySig:[{sig, level, plugin, count, first, last, text}], counts:{level:n}}. Counts include
        /// repeats and records the ring has dropped. bySig is most frequent first, then earliest; a signature's
        /// level, plugin and text come from its first line. counts lists the six wire levels, then any others.</summary>
        public void WriteSummary(JsonWriter w)
        {
            var sigs = new List<SigStats>();
            var levelCounts = new Dictionary<string, long>(StringComparer.Ordinal);
            lock (gate)
            {
                foreach (var s in bySig.Values)
                    sigs.Add(new SigStats { Sig = s.Sig, Level = s.Level, Plugin = s.Plugin, Text = s.Text, Count = s.Count, First = s.First, Last = s.Last });
                foreach (var pair in counts) levelCounts[pair.Key] = pair.Value;
            }
            sigs.Sort((a, b) =>
                a.Count != b.Count ? b.Count.CompareTo(a.Count)
                : a.First != b.First ? a.First.CompareTo(b.First)
                : string.CompareOrdinal(a.Sig, b.Sig));

            w.BeginObject();
            w.Name("bySig");
            w.BeginArray();
            foreach (var s in sigs)
            {
                w.BeginObject();
                w.Name("sig"); w.Value(s.Sig);
                w.Name("level"); w.Value(s.Level);
                w.Name("plugin"); w.Value(s.Plugin);
                w.Name("count"); w.Value(s.Count);
                w.Name("first"); w.Value(s.First);
                w.Name("last"); w.Value(s.Last);
                w.Name("text"); w.Value(s.Text);
                w.EndObject();
            }
            w.EndArray();
            w.Name("counts");
            w.BeginObject();
            foreach (var level in Levels)
            {
                w.Name(level);
                w.Value(levelCounts.TryGetValue(level, out long n) ? n : 0);
            }
            var others = new List<string>();
            foreach (var key in levelCounts.Keys)
                if (Array.IndexOf(Levels, key) < 0) others.Add(key);
            others.Sort(StringComparer.Ordinal);
            foreach (var key in others)
            {
                w.Name(key);
                w.Value(levelCounts[key]);
            }
            w.EndObject();
            w.EndObject();
        }

        void Count(LogRecord r)
        {
            if (r.Level != null) counts[r.Level] = (counts.TryGetValue(r.Level, out long n) ? n : 0) + 1;
            if (r.Sig == null) return;
            if (!bySig.TryGetValue(r.Sig, out var s))
            {
                bySig[r.Sig] = new SigStats { Sig = r.Sig, Level = r.Level, Plugin = r.Plugin, Text = r.Text, Count = 1, First = r.T, Last = r.T };
                return;
            }
            s.Count++;
            if (r.T < s.First) s.First = r.T;
            if (r.T > s.Last) s.Last = r.T;
        }

        /// <summary>0 for fatal up to 5 for debug; anything else ranks after debug.</summary>
        static int Rank(string level)
        {
            int i = level == null ? -1 : Array.IndexOf(Levels, level);
            return i < 0 ? Levels.Length : i;
        }
    }

    /// <summary>Flags bursts: Hit is true exactly when a key's hits within the last windowS seconds reach the
    /// threshold, then false for that key until it has been quiet for a whole window. A hit stamped earlier than the
    /// key's newest one counts at the newest time. Quiet keys are forgotten every 1024 hits. One lock guards it.</summary>
    public sealed class RateDetector
    {
        sealed class KeyState
        {
            public readonly double[] Times;
            public int Count, Next;
            public double LastT;
            public bool Fired;

            public KeyState(int threshold) { Times = new double[threshold]; }

            public void Reset()
            {
                Count = 0;
                Next = 0;
                Fired = false;
            }
        }

        const int SweepEvery = 1024;
        readonly object gate = new object();
        readonly int threshold;
        readonly double windowS;
        readonly Dictionary<string, KeyState> keys = new Dictionary<string, KeyState>(StringComparer.Ordinal);
        int sinceSweep;

        public RateDetector(int threshold, double windowS)
        {
            if (threshold < 1) throw new ArgumentOutOfRangeException(nameof(threshold), "the threshold is at least 1");
            if (!(windowS > 0)) throw new ArgumentOutOfRangeException(nameof(windowS), "the window must be positive");
            this.threshold = threshold;
            this.windowS = windowS;
        }

        /// <summary>The keys currently remembered.</summary>
        public int KeyCount { get { lock (gate) return keys.Count; } }

        public bool Hit(string key, double t)
        {
            lock (gate)
            {
                if (!keys.TryGetValue(key, out var s))
                {
                    s = new KeyState(threshold);
                    keys[key] = s;
                }
                else
                {
                    if (t < s.LastT) t = s.LastT;
                    if (t - s.LastT >= windowS) s.Reset();
                }
                s.LastT = t;
                s.Times[s.Next] = t;
                s.Next = (s.Next + 1) % threshold;
                if (s.Count < threshold) s.Count++;
                if (++sinceSweep >= SweepEvery) Sweep(t);
                if (s.Fired || s.Count < threshold) return false;
                // Times[Next] is now the oldest of the newest `threshold` hits.
                if (t - s.Times[s.Next] >= windowS) return false;
                s.Fired = true;
                return true;
            }
        }

        void Sweep(double now)
        {
            sinceSweep = 0;
            var quiet = new List<string>();
            foreach (var pair in keys)
                if (now - pair.Value.LastT >= windowS) quiet.Add(pair.Key);
            foreach (var key in quiet) keys.Remove(key);
        }
    }
}
