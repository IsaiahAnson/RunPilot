using RunPilot.Core;

namespace RunPilot.Core.Tests
{
    /// <summary>The teleporter walk's "no closer in 30 s" check, fed one reading a second.</summary>
    [Suite("core")]
    public static class RouteProgressTests
    {
        const int Line = RouteProgress.Line, Careful = RouteProgress.Careful, Bold = RouteProgress.Bold;

        static void PickupChecks()
        {
            PickupAction Walk(PickupRoute r, int t, int kind = Careful, double left = 30, string id = "item",
                bool fresh = true, bool walking = true, double line = 20)
                => r.Note(id, walking, fresh, t, 1, kind, left, line);

            var p = new PickupRoute();
            for (int i = 0; i < 10; i++) T.Check("pickup_watches_" + i, Walk(p, i) == PickupAction.None);
            T.Check("pickup_retry_route", Walk(p, 10) == PickupAction.Refresh);
            for (int i = 11; i <= 20; i++) Walk(p, i);
            T.Check("pickup_abandon_second_stall", Walk(p, 21) == PickupAction.Leave);

            p = new PickupRoute();
            bool detour = false;
            for (int i = 0; i < 32; i++)
                detour |= Walk(p, i, left: 90 - i * 2, line: 10 + i) != PickupAction.None;
            T.Check("pickup_measures_path_during_detour", !detour);

            p = new PickupRoute();
            for (int i = 0; i < 10; i++) Walk(p, i);
            T.Check("pickup_switch_kind", Walk(p, 10, Bold, 12) == PickupAction.None);
            T.Check("pickup_restore_kind", Walk(p, 11) == PickupAction.Refresh);

            p = new PickupRoute();
            for (int i = 0; i < 9; i++) Walk(p, i);
            bool paused = false;
            for (int i = 9; i < 14; i++) paused |= Walk(p, i, walking: false) != PickupAction.None;
            T.Check("pickup_pause_combat", !paused && Walk(p, 14, left: 46) == PickupAction.None);
            T.Check("pickup_paused_clock_kept", Walk(p, 15, left: 46) == PickupAction.Refresh);
            T.Check("pickup_closer_after_combat", Walk(p, 16, left: 44) == PickupAction.None);

            p = new PickupRoute();
            for (int i = 0; i < 10; i++) Walk(p, i);
            T.Check("pickup_skip_pending", Walk(p, 10, fresh: false) == PickupAction.None);
            T.Check("pickup_ignore_vanished", Walk(p, 11, id: null) == PickupAction.None);
            for (int i = 12; i < 22; i++) Walk(p, i);
            T.Check("pickup_fresh_after_vanished", Walk(p, 22) == PickupAction.Refresh);
            for (int i = 23; i < 33; i++) Walk(p, i, id: "second");
            T.Check("pickup_refresh_per_target", Walk(p, 33, id: "second") == PickupAction.Refresh);
            p = new PickupRoute();
            for (int i = 0; i < 10; i++) Walk(p, i, Line);
            T.Check("pickup_line_fallback", Walk(p, 10, Line) == PickupAction.Refresh);
        }

        public static void Run()
        {
            PickupChecks();
            // A steady walk never fires.
            var p = new RouteProgress(30);
            bool fired = false;
            double now = 0;
            for (int i = 0; i < 100; i++) { now += 1; fired |= p.Spend(now, 1, Careful, 900 - i * 7); }
            T.Check("route_steady_walk_is_not_stuck", !fired, "");

            // Standing still fires after the limit, and not before.
            p = new RouteProgress(30);
            now = 0; int at = -1;
            for (int i = 0; i < 40 && at < 0; i++) { now += 1; if (p.Spend(now, 1, Careful, 500)) at = i + 1; }
            T.Check("route_standing_still_fires_after_the_limit", at == 31, "at " + at);

            // Round 19: it leaves for chests and comes back 400 m further out, then walks on. No event.
            p = new RouteProgress(30);
            now = 0; fired = false;
            for (int i = 0; i < 20; i++) { now += 1; fired |= p.Spend(now, 1, Careful, 500 - i * 7); }
            now += 120;
            for (int i = 0; i < 60; i++) { now += 1; fired |= p.Spend(now, 1, Careful, 900 - i * 7); }
            T.Check("route_back_from_a_detour_is_not_stuck", !fired, "");

            // Rounds 9 and 10: the bold route is shorter than the careful one. Switching while walking on is no event.
            p = new RouteProgress(30);
            now = 0; fired = false;
            for (int i = 0; i < 120; i++) { now += 1; bool bold = (i / 10) % 2 == 1; fired |= p.Spend(now, 1, bold ? Bold : Careful, (bold ? 300 : 400) - i * 2); }
            T.Check("route_switching_kinds_while_walking_is_not_stuck", !fired, "");

            // A bold jump that fails forever: no path in the air, then back on the ledge and up to the link again.
            // Each lap gains metres on the way back to the link, and none on the whole.
            p = new RouteProgress(30);
            now = 0; fired = false;
            for (int lap = 0; lap < 30 && !fired; lap++)
            {
                for (int i = 0; i < 2; i++) { now += 1; fired |= p.Spend(now, 1, Line, 60); }
                for (int i = 0; i < 6; i++) { now += 1; fired |= p.Spend(now, 1, Bold, 230 - i * 5); }
            }
            T.Check("route_failing_jump_loop_is_stuck", fired, "");

            // After it fires the count starts over.
            T.Check("route_starts_over_after_it_fires", !p.Spend(now + 1, 1, Bold, 230), "");

            // A new stage clears it.
            p = new RouteProgress(30);
            now = 0;
            for (int i = 0; i < 25; i++) { now += 1; p.Spend(now, 1, Careful, 40); }
            p.Reset();
            fired = false;
            for (int i = 0; i < 25; i++) { now += 1; fired |= p.Spend(now, 1, Careful, 900); }
            T.Check("route_reset_clears_the_count", !fired, "");
        }
    }
}
