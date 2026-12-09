using System;
using System.Collections.Generic;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class LeaseLapseTests
    {
        public static void Run()
        {
            long now = 0;
            var leases = new LeaseManager(5000, () => now);
            var calls = new List<string>();
            Lease emitted = null;
            Func<bool> run = () => LeaseLapse.Run(leases,
                () => calls.Add("input"), () => calls.Add("autopilot"), () => calls.Add("owner"),
                l => { calls.Add("event"); emitted = l; });

            var held = leases.Acquire("rp");
            T.Check("lease_lapse_live_quiet", !run() && calls.Count == 0);

            // past the TTL: one pass releases input, stops the autopilot, sets the owner Human, then emits once.
            now = 5001;
            bool first = run();
            T.Check("lease_lapse_handler", first && string.Join(",", calls) == "input,autopilot,owner,event" && emitted?.Id == held.Id,
                first + " " + string.Join(",", calls) + " " + emitted?.Id);
            calls.Clear();
            T.Check("lease_lapse_once", !run() && calls.Count == 0);

            // a released lease never lapses.
            var released = leases.Acquire("rp");
            leases.Release(released.Id);
            now += 60000;
            T.Check("lease_lapse_released_quiet", !run() && calls.Count == 0);

            // one action that throws doesn't stop the others; the first error surfaces after all of them ran.
            var lapsing = leases.Acquire("rp");
            now += 60000;
            var order = new List<string>();
            bool threwFirst = Throws<InvalidOperationException>(() => LeaseLapse.Run(leases,
                () => { order.Add("input"); throw new InvalidOperationException("input broke"); },
                () => order.Add("autopilot"),
                () => { order.Add("owner"); throw new ArgumentException("owner broke"); },
                l => order.Add("event:" + l.Id)), e => e.Message == "input broke");
            T.Check("lease_lapse_action_throws", threwFirst && string.Join(",", order) == "input,autopilot,owner,event:" + lapsing.Id,
                string.Join(",", order));
            T.Check("lease_lapse_throw_consumed", !run());

            T.Check("lease_lapse_null_leases", Throws<ArgumentNullException>(() => LeaseLapse.Run(null, null, null, null, null)));
        }
    }
}
