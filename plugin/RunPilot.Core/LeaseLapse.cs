using System;

namespace RunPilot.Core
{
    /// <summary>What the pump does when the session lease lapses (PROTOCOL section 9).</summary>
    public static class LeaseLapse
    {
        /// <summary>Once per lapse (LeaseManager.CheckExpired): releases all input, stops the autopilot, sets the input
        /// owner to Human and emits harness.lease_expired with the lapsed lease, in that order. True when a lapse was
        /// handled. Every action runs even when an earlier one throws; the first error is rethrown afterwards. A null
        /// action is skipped.</summary>
        public static bool Run(LeaseManager leases, Action releaseInput, Action stopAutopilot, Action setOwnerHuman, Action<Lease> emitExpired)
        {
            if (leases == null) throw new ArgumentNullException(nameof(leases));
            if (!leases.CheckExpired(out var lapsed)) return false;
            Exception first = null;
            Do(releaseInput, ref first);
            Do(stopAutopilot, ref first);
            Do(setOwnerHuman, ref first);
            if (emitExpired != null)
            {
                try { emitExpired(lapsed); }
                catch (Exception e) { first = first ?? e; }
            }
            if (first != null) throw first;
            return true;
        }

        static void Do(Action action, ref Exception first)
        {
            if (action == null) return;
            try { action(); }
            catch (Exception e) { first = first ?? e; }
        }
    }
}
