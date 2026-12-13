using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>How often each watched method ran and each sound was asked for, with the first time and the last. A call can
    /// come from any thread, so every change is made under Gate. Once a sound's name has been seen, a call allocates
    /// nothing.</summary>
    public sealed class CallCounts
    {
        /// <summary>The sounds with a row of their own; later ones go to a last row, "other".</summary>
        public const int MaxSounds = 300;

        struct Tally
        {
            long count;
            double firstT, lastT, firstGt, lastGt;

            public bool Any { get { return count > 0; } }

            public void Add(double t, double gt)
            {
                if (count++ == 0)
                {
                    firstT = t;
                    firstGt = gt;
                }
                lastT = t;
                lastGt = gt;
            }

            public void Write(JsonWriter w)
            {
                w.Name("count"); w.Value(count);
                w.Name("firstT"); Time(w, firstT);
                w.Name("lastT"); Time(w, lastT);
                w.Name("firstGt"); Time(w, firstGt);
                w.Name("lastGt"); Time(w, lastGt);
            }

            void Time(JsonWriter w, double t) { w.Value(Any ? Math.Round(t, 3) : double.NaN); }     // NaN is written as null
        }

        /// <summary>Hold it to write the counts and clear them with no call in between.</summary>
        public readonly object Gate = new object();

        readonly Tally[] calls = new Tally[CallSpec.MaxMethods];
        readonly Dictionary<string, int> rowOfName = new Dictionary<string, int>(StringComparer.Ordinal);
        readonly Dictionary<uint, int> rowOfId = new Dictionary<uint, int>();
        readonly string[] names = new string[MaxSounds];
        readonly uint[] ids = new uint[MaxSounds];
        readonly Tally[] sounds = new Tally[MaxSounds];
        Tally other;

        /// <summary>More than MaxSounds sounds came, so some are only in the "other" row.</summary>
        public bool Truncated { get { lock (Gate) return other.Any; } }

        /// <summary>The method in this slot ran. gt is the run's stopwatch, NaN outside a run.</summary>
        public void Call(int slot, double t, double gt)
        {
            lock (Gate) calls[slot].Add(t, gt);
        }

        /// <summary>A sound was asked for by name.</summary>
        public void Sound(string name, double t, double gt)
        {
            lock (Gate)
            {
                if (!rowOfName.TryGetValue(name, out int row))
                {
                    row = Row(SoundId(name));
                    if (row >= 0)
                    {
                        rowOfName[name] = row;
                        names[row] = names[row] ?? name;
                    }
                }
                Add(row, t, gt);
            }
        }

        /// <summary>A sound was asked for by the engine's id. It's the same sound as the name with that id.</summary>
        public void Sound(uint id, double t, double gt)
        {
            lock (Gate) Add(Row(id), t, gt);
        }

        void Add(int row, double t, double gt)
        {
            if (row >= 0) sounds[row].Add(t, gt);
            else other.Add(t, gt);
        }

        int Row(uint id)
        {
            if (rowOfId.TryGetValue(id, out int row)) return row;
            if (rowOfId.Count >= MaxSounds) return -1;
            row = rowOfId.Count;
            ids[row] = id;
            rowOfId[id] = row;
            return row;
        }

        public void Clear()
        {
            lock (Gate)
            {
                Array.Clear(calls, 0, calls.Length);
                Array.Clear(sounds, 0, sounds.Length);
                Array.Clear(names, 0, names.Length);
                rowOfName.Clear();
                rowOfId.Clear();
                other = default;
            }
        }

        /// <summary>Writes a slot's count and times as members of the object that is open.</summary>
        public void WriteCall(JsonWriter w, int slot)
        {
            lock (Gate) calls[slot].Write(w);
        }

        /// <summary>The sounds as one JSON array, in the order they first came. nameOf names an id that came without a
        /// name, or answers null.</summary>
        public void WriteSounds(JsonWriter w, Func<uint, string> nameOf)
        {
            lock (Gate)
            {
                w.BeginArray();
                for (int i = 0; i < rowOfId.Count; i++)
                {
                    w.BeginObject();
                    w.Name("name"); w.Value(names[i] ?? nameOf(ids[i]));
                    w.Name("id"); w.Value((long)ids[i]);
                    sounds[i].Write(w);
                    w.EndObject();
                }
                if (other.Any)
                {
                    w.BeginObject();
                    w.Name("other"); w.Value(true);
                    other.Write(w);
                    w.EndObject();
                }
                w.EndArray();
            }
        }

        /// <summary>The sound engine's id for an event name: the 32-bit FNV-1 hash of its lowercase letters. Asking the
        /// engine itself would be a native call for each new name.</summary>
        public static uint SoundId(string name)
        {
            uint hash = 2166136261;
            foreach (char c in name)
            {
                hash = unchecked(hash * 16777619);
                hash ^= (byte)(c >= 'A' && c <= 'Z' ? c + 32 : c);
            }
            return hash;
        }
    }
}
