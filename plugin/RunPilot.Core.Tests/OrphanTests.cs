using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>When a game counts as left alone (PROTOCOL section 9): nobody had the session lease for the whole time.</summary>
    [Suite("core")]
    public static class OrphanTests
    {
        const long Limit = 30000;

        public static void Run()
        {
            long now = 1000;
            var leases = new LeaseManager(5000, () => now);
            T.Check("orphan_fresh_game", !leases.FreeFor(Limit));
            now += Limit;
            T.Check("orphan_at_the_limit", !leases.FreeFor(Limit));
            now++;
            T.Check("orphan_never_held", leases.FreeFor(Limit));

            // a lease that lives holds it off, and its release starts the time anew.
            var held = leases.Acquire("rp");
            T.Check("orphan_lease_taken", !leases.FreeFor(Limit));
            for (int i = 0; i < 60; i++)
            {
                now += 2000;
                leases.Renew(held.Id);
            }
            T.Check("orphan_lease_renewed", !leases.FreeFor(Limit));
            now += 1000;
            leases.Release(held.Id);
            now += Limit;
            bool early = leases.FreeFor(Limit);
            now++;
            T.Check("orphan_after_release", !early && leases.FreeFor(Limit));

            // a holder that died: the time runs from the end of its lease, also when the lapse was reported or released late.
            foreach (bool late in new[] { false, true })
            {
                held = leases.Acquire("rp");
                now += 5000 + Limit;
                leases.CheckExpired(out _);
                if (late) leases.Release(held.Id);
                early = leases.FreeFor(Limit);
                now++;
                T.Check(late ? "orphan_after_late_release" : "orphan_after_lapse", !early && leases.FreeFor(Limit));
            }

            // a reader that asks for ever: no lease id, an old one or a made-up one is nobody.
            held = leases.Acquire("rp");
            leases.Release(held.Id);
            int reads = 0;
            while (!leases.FreeFor(Limit) && reads < 1000)
            {
                now += 100;
                reads++;
                leases.IsValid(null);
                leases.IsValid(held.Id);
                leases.IsValid("L99");
                leases.Release(held.Id);
                Throws<ApiException>(() => leases.Renew(held.Id));
            }
            T.Equal("orphan_looping_reader", 301, reads);
        }
    }
}
