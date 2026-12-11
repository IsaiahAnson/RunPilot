using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>Remembers what hello.json last recorded, so the file is rewritten when ready, why, stage or the lobby
    /// manager changes. The record changes only after the write returned: a write that throws is tried again on
    /// the next second.</summary>
    public sealed class HelloSync
    {
        string written;

        /// <summary>One string for the four values; null and "" give different keys.</summary>
        public static string Key(bool ready, string why, string stage, string lobbyManager)
        {
            return (ready ? "1" : "0") + Part(why) + Part(stage) + Part(lobbyManager);
        }

        static string Part(string s)
        {
            return s == null ? "|-" : "|" + s.Length + ":" + s;
        }

        /// <summary>Calls write when key differs from what the file holds. True when it wrote; an exception from
        /// write passes through and leaves the record as it was.</summary>
        public bool Write(string key, Action write)
        {
            if (key == written) return false;
            write();
            written = key;
            return true;
        }

        /// <summary>A copy of a collection another thread may be changing: any failure of the copy gives an empty
        /// array, and null entries are dropped.</summary>
        public static T[] SafeCopy<T>(Func<IEnumerable<T>> source) where T : class
        {
            try
            {
                var items = source();
                return items == null ? new T[0] : items.ToArray().Where(i => i != null).ToArray();
            }
            catch (Exception)
            {
                return new T[0];
            }
        }
    }
}
