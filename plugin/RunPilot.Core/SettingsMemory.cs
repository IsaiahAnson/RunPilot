using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>Every setting as it was when a run started, and the way back. A step or a mod's own command may change
    /// settings while the run lasts; the next run in the same game has to start from the same place.</summary>
    public sealed class SettingsMemory<TEntry> where TEntry : class
    {
        /// <summary>A mod may react to one setting by writing another, so one pass isn't always enough.</summary>
        const int Passes = 3;

        readonly List<KeyValuePair<TEntry, string>> was = new List<KeyValuePair<TEntry, string>>();
        readonly Func<TEntry, string> read;
        readonly Action<TEntry, string> write;

        /// <summary>Remembers every entry that can be read now.</summary>
        public SettingsMemory(IEnumerable<TEntry> entries, Func<TEntry, string> read, Action<TEntry, string> write)
        {
            this.read = read;
            this.write = write;
            foreach (var entry in entries)
                if (Read(entry, out string value)) was.Add(new KeyValuePair<TEntry, string>(entry, value));
        }

        public int Count { get { return was.Count; } }

        /// <summary>Writes back each setting that holds another value now and returns those it put back; stuck gets the
        /// ones that still differ afterwards.</summary>
        public List<TEntry> PutBack(out List<TEntry> stuck)
        {
            var changed = new List<TEntry>();
            for (int pass = 0; pass < Passes; pass++)
            {
                bool any = false;
                foreach (var pair in was)
                {
                    if (!Differs(pair)) continue;
                    any = true;
                    if (!changed.Contains(pair.Key)) changed.Add(pair.Key);
                    try { write(pair.Key, pair.Value); }
                    catch (Exception) { }              // still different below, so it is named
                }
                if (!any) break;
            }
            var left = new List<TEntry>();
            foreach (var pair in was)
                if (Differs(pair)) left.Add(pair.Key);
            stuck = left;
            changed.RemoveAll(left.Contains);
            return changed;
        }

        bool Differs(KeyValuePair<TEntry, string> pair)
        {
            return Read(pair.Key, out string now) && !string.Equals(now, pair.Value, StringComparison.Ordinal);
        }

        bool Read(TEntry entry, out string value)
        {
            try
            {
                value = read(entry);
                return value != null;
            }
            catch (Exception)
            {
                value = null;
                return false;
            }
        }
    }
}
