using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading;

namespace RunPilot.Core
{
    /// <summary>One page of a sequence read. Next is the cursor for the following read: the newest seq the read
    /// looked at (matched or not), or the caller's own cursor when there was nothing newer. Dropped counts records
    /// after the caller's cursor that the ring overwrote before this read.</summary>
    public sealed class ReadResult<T>
    {
        public ReadResult(List<T> items, long next, long dropped)
        {
            Items = items;
            Next = next;
            Dropped = dropped;
        }

        public List<T> Items { get; }
        public long Next { get; }
        public long Dropped { get; }
    }

    /// <summary>One event, as PROTOCOL section 5 writes it.</summary>
    public sealed class EventRecord
    {
        public EventRecord(long seq, string kind, JsonValue data, double t, long frame, double? gt, string wall)
        {
            Seq = seq;
            Kind = kind;
            Data = data;
            T = t;
            Frame = frame;
            Gt = gt;
            Wall = wall;
        }

        public long Seq { get; }
        public string Kind { get; }
        public JsonValue Data { get; }

        /// <summary>Realtime seconds since the game started.</summary>
        public double T { get; }

        public long Frame { get; }

        /// <summary>The run stopwatch, null outside a run.</summary>
        public double? Gt { get; }

        public string Wall { get; }

        public void Write(JsonWriter w)
        {
            w.BeginObject();
            w.Name("seq"); w.Value(Seq);
            w.Name("t"); w.Value(T);
            w.Name("wall"); w.Value(Wall);
            w.Name("frame"); w.Value(Frame);
            w.Name("gt");
            if (Gt.HasValue) w.Value(Gt.Value);
            else w.Null();
            w.Name("kind"); w.Value(Kind);
            w.Name("data");
            if (Data == null || Data is JsonNull)
            {
                w.BeginObject();
                w.EndObject();
            }
            else w.Value(Data);
            w.EndObject();
        }
    }

    /// <summary>The newest events, numbered from 1. Readers page through it with a cursor; long-pollers wait on
    /// WaitAfter. One lock guards it, and every append wakes the waiters.</summary>
    public sealed class EventRing
    {
        readonly object gate = new object();
        readonly EventRecord[] slots;
        long lastSeq;

        public EventRing(int capacity = 8192)
        {
            if (capacity < 1) throw new ArgumentOutOfRangeException(nameof(capacity), "a ring holds at least one event");
            slots = new EventRecord[capacity];
        }

        public long LastSeq { get { lock (gate) return lastSeq; } }

        public long Append(string kind, JsonValue data, double t, long frame, double? gt, string wall)
        {
            if (kind == null) throw new ArgumentNullException(nameof(kind));
            lock (gate)
            {
                long seq = ++lastSeq;
                slots[(int)((seq - 1) % slots.Length)] = new EventRecord(seq, kind, data, t, frame, gt, wall);
                Monitor.PulseAll(gate);
                return seq;
            }
        }

        /// <summary>Events after the cursor, oldest first, at most limit of them. kinds null or empty means every kind.</summary>
        public ReadResult<EventRecord> Read(long after, ISet<string> kinds, int limit)
        {
            if (limit < 0) throw new ArgumentOutOfRangeException(nameof(limit), "limit can't be negative");
            if (after < 0) after = 0;
            var items = new List<EventRecord>();
            lock (gate)
            {
                long oldest = Math.Max(1, lastSeq - slots.Length + 1);
                long dropped = Math.Max(0, oldest - 1 - after);
                long next = after;
                for (long seq = Math.Max(after + 1, oldest); seq <= lastSeq && items.Count < limit; seq++)
                {
                    var e = slots[(int)((seq - 1) % slots.Length)];
                    next = seq;
                    if (kinds == null || kinds.Count == 0 || kinds.Contains(e.Kind)) items.Add(e);
                }
                return new ReadResult<EventRecord>(items, next, dropped);
            }
        }

        /// <summary>True as soon as an event newer than the cursor exists; false when ms pass first. A negative
        /// ms counts as 0.</summary>
        public bool WaitAfter(long after, int ms)
        {
            var clock = Stopwatch.StartNew();
            lock (gate)
            {
                while (lastSeq <= after)
                {
                    long remaining = ms - clock.ElapsedMilliseconds;
                    if (remaining <= 0) return false;
                    Monitor.Wait(gate, (int)remaining);
                }
                return true;
            }
        }
    }
}
