using System;
using System.Collections.Generic;
using System.Reflection;

namespace RunPilot.Core
{
    /// <summary>Which counter calls.watch has put on which method. A counter is a prefix, on one method at a time (the two for
    /// sounds go on several). One that may still be on a method isn't used for another: it would add the first one's calls
    /// to the second's.</summary>
    public sealed class CounterSet
    {
        readonly Action<MethodBase, MethodInfo> patch, unpatch;
        readonly Func<MethodBase, MethodInfo, bool> listed;
        readonly Action<MethodBase, Exception> warn;
        readonly List<KeyValuePair<MethodBase, MethodInfo>> on = new List<KeyValuePair<MethodBase, MethodInfo>>();
        readonly HashSet<MethodInfo> stuck = new HashSet<MethodInfo>();

        /// <summary>listed says whether Harmony's books still have the prefix for the method, and warn hears of a counter that
        /// wouldn't come off.</summary>
        public CounterSet(Action<MethodBase, MethodInfo> patch, Action<MethodBase, MethodInfo> unpatch, Func<MethodBase, MethodInfo, bool> listed,
            Action<MethodBase, Exception> warn)
        {
            this.patch = patch;
            this.unpatch = unpatch;
            this.listed = listed;
            this.warn = warn;
        }

        /// <summary>How many methods have a counter.</summary>
        public int Count { get { return on.Count; } }

        /// <summary>True when the counter may still be on a method it couldn't be taken off.</summary>
        public bool Stuck(MethodInfo counter) { return stuck.Contains(counter); }

        /// <summary>Puts the counter on the method, or throws what Harmony threw. A patch that failed isn't on the method:
        /// Harmony writes it into its books and then builds the method anew, and the building failed. But it has to leave
        /// the books, or it would come with the next patch that anyone puts on that method.</summary>
        public void Put(MethodBase method, MethodInfo counter)
        {
            try { patch(method, counter); }
            catch (Exception)
            {
                try { unpatch(method, counter); }
                catch (Exception) { }                         // it can't be built without the counter either
                if (listed(method, counter)) stuck.Add(counter);
                throw;
            }
            on.Add(new KeyValuePair<MethodBase, MethodInfo>(method, counter));
        }

        /// <summary>Takes the counters off, from the given place in their order on. One that won't come off isn't used again.</summary>
        public void TakeOff(int from)
        {
            for (int i = on.Count - 1; i >= from; i--)
            {
                var p = on[i];
                on.RemoveAt(i);
                try { unpatch(p.Key, p.Value); }
                catch (Exception e)
                {
                    stuck.Add(p.Value);
                    warn(p.Key, e);
                }
            }
        }
    }
}
