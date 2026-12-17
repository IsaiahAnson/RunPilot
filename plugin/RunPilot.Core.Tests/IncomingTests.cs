using System;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class IncomingTests
    {
        public static void Run()
        {
            var prior = new V3(9, 0, 0);
            var now = new V3(6, 0, 0);
            var travel = new V3(-3, 0, 0);
            double Lead(V3 a, V3 b, V3 world) => Incoming.Approach(a, b, world, .15);
            T.Check("incoming_closest", Math.Abs(Lead(prior, now, travel) - .30) < .0001);
            T.Check("approach_static_object", Lead(prior, now, default) == 0);
            T.Check("overtaking_departing_object", Lead(prior, now, new V3(1, 0, 0)) == 0);
            T.Check("slow_world_drift", Lead(prior, now, new V3(-.01, 0, 0)) == 0);
            T.Check("shot_receding_relative", Lead(now, prior, travel) == 0);
            T.Check("ignore_parallel_motion", Lead(now, now, travel) == 0);
            T.Check("shot_outside_width", Lead(new V3(9, 0, 2), new V3(6, 0, 2), travel) == 0);
            T.Check("shot_above", Lead(new V3(9, 1, 0), new V3(6, 1, 0), travel) == 0);
            T.Check("shot_below", Lead(new V3(9, -2, 0), new V3(6, -2, 0), travel) == 0);
            T.Check("shot_descending", Lead(new V3(9, 3, 0), new V3(6, 2, 0), new V3(-3, -1, 0)) > 0);
            T.Check("shot_relative_crossing", Lead(new V3(9, 0, 3), new V3(6, 0, 2), travel) > 0);
            T.Check("shot_stale", Incoming.Approach(prior, now, travel, .4) == 0);
            T.Check("shot_one_frame", Incoming.Approach(prior, now, travel, 0) == 0);
            T.Check("shot_invalid", Lead(prior, now, new V3(double.NaN, 0, 0)) == 0);
            bool Allow(double lead = .25, bool ground = true, bool cliff = false, bool busy = false,
                Danger danger = Danger.None, double last = 2) =>
                Incoming.CanJump(lead, ground, cliff, busy, danger, last);
            T.Check("incoming_grounded", Allow());
            T.Check("incoming_too_early", !Allow(.6));
            T.Check("incoming_too_late", !Allow(.1));
            T.Check("incoming_airborne", !Allow(ground: false));
            T.Check("incoming_edge", !Allow(cliff: true));
            T.Check("incoming_windup", !Allow(danger: Danger.Nova) && !Allow(danger: Danger.Laser));
            T.Check("incoming_cover_or_utility", !Allow(busy: true));
            T.Check("incoming_cooldown", !Allow(last: 1));
        }
    }
}
