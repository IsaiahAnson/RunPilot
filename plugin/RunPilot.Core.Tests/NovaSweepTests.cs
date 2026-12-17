using System.Collections.Generic;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class NovaSweepTests
    {
        public static void Run()
        {
            var sweep = new NovaSweep();
            Check("nova_initial_search", !sweep.Offset);
            var headings = new HashSet<float>();
            for (int i = 0; i < 8; i++) headings.Add(sweep.Angle(i, 4));
            Equal("nova_unique_first_directions", 8, headings.Count);
            Equal("nova_first_away", 0f, sweep.Angle(0, 4));
            Equal("nova_left_next", -45f, sweep.Angle(1, 7));
            sweep.Finish(false);
            Check("nova_new_headings_after_failed_search", sweep.Offset);
            for (int i = 0; i < 8; i++) headings.Add(sweep.Angle(i, 7));
            Equal("nova_sixteen_spokes_in_two_attempts", 16, headings.Count);
            Equal("nova_original_fallback_starts_away", 0f, sweep.Angle(0, 10));
            Equal("nova_original_fallback_keeps_left", -45f, sweep.Angle(1, 10));
            Equal("nova_fallback_all_angles", 16, sweep.Count(10));
            Equal("nova_nearby_probe_budget", 8, sweep.Count(4));
            sweep.Finish(false);
            Check("nova_return_to_regular_angles", !sweep.Offset);
            sweep.Finish(false);
            sweep.Finish(true);
            Check("nova_route_resets_search", !sweep.Offset);
            Check("nova_keeps_unexpired_route_on_lost_sight", NovaSweep.FinishRoute(true, true, Danger.Nova, .93));
            Check("nova_zone_return_after_timeout", !NovaSweep.FinishRoute(true, true, Danger.Nova, 0));
            Check("nova_no_transfer_between_bodies", !NovaSweep.FinishRoute(false, true, Danger.Nova, .3));
            Check("nova_no_delay_without_route", !NovaSweep.FinishRoute(true, false, Danger.Nova, .3));
            Check("nova_no_change_to_laser_route", !NovaSweep.FinishRoute(true, true, Danger.Laser, .3));
            Check("nova_reject_wall", !NovaSweep.Walkable(0, .1f));
            Check("nova_reject_high_step", !NovaSweep.Walkable(2.9f, 1));
            Check("nova_reject_low_floor", !NovaSweep.Walkable(-5, 1));
            Check("nova_project_gentle_floor", NovaSweep.Walkable(-1, .95f));
        }
    }
}
