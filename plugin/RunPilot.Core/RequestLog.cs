using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>The requestId a /v1/call may carry: 1 to 64 ASCII letters, digits, '-' or '_'.</summary>
    public static class RequestId
    {
        public const int MaxLength = 64;

        public static bool Valid(string id)
        {
            if (string.IsNullOrEmpty(id) || id.Length > MaxLength) return false;
            foreach (char c in id)
            {
                bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_';
                if (!ok) return false;
            }
            return true;
        }
    }

    /// <summary>The newest calls that carried a requestId, and the job each one started. A caller whose answer was
    /// lost (the listener was rebuilt under it) repeats the call with the same id and gets that job, so the command
    /// runs once. Not thread-safe: the router holds one lock around Find, the submit and Remember.</summary>
    public sealed class RequestLog<T> where T : class
    {
        readonly int capacity;
        readonly Dictionary<string, KeyValuePair<string, T>> byId = new Dictionary<string, KeyValuePair<string, T>>(StringComparer.Ordinal);
        readonly Queue<string> order = new Queue<string>();

        public RequestLog(int capacity)
        {
            if (capacity < 1) throw new ArgumentOutOfRangeException(nameof(capacity));
            this.capacity = capacity;
        }

        /// <summary>The job the call with this id started, or null. otherCommand is true when the id is known but
        /// was used for a different command: that is a caller's mistake, not a repeat.</summary>
        public T Find(string id, string command, out bool otherCommand)
        {
            otherCommand = false;
            if (!byId.TryGetValue(id, out var known)) return null;
            if (!string.Equals(known.Key, command, StringComparison.Ordinal))
            {
                otherCommand = true;
                return null;
            }
            return known.Value;
        }

        /// <summary>Records the job a call started. An id that is already known keeps its first job.</summary>
        public void Remember(string id, string command, T job)
        {
            if (byId.ContainsKey(id)) return;
            byId[id] = new KeyValuePair<string, T>(command, job);
            order.Enqueue(id);
            while (order.Count > capacity) byId.Remove(order.Dequeue());
        }
    }
}
