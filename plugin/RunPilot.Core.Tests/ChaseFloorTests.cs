using System;

namespace RunPilot.Core.Tests
{
    /// <summary>Issue 120, seed 216367: the walk to a hidden boss paced for 40 s under a route on the floor
    /// overhead, 42 to 49 m from a boss that stood on its own floor. The numbers are from that walk.</summary>
    [Suite("core")]
    public static class ChaseFloorTests
    {
        const double Jump = 3.75, Slope = 70;
        static readonly V3 Start = new V3(82.1, -150.1, -257.8), Boss = new V3(38.1, -151, -278.4);
        // The nodes it was sent to, all overhead. Below there is none until close to the boss.
        static readonly V3[] Nodes =
        {
            new V3(76.2, -140.5, -253.9), new V3(78.2, -140.8, -262.1), new V3(77.4, -139.8, -247.9),
            new V3(75.8, -139.5, -241.4), new V3(68.4, -141.4, -253.3), new V3(44, -151, -276)
        };

        static bool Refuse(ref WaypointHeight h, V3 foot, V3 next, bool routed = true, bool grounded = true,
            bool jump = false, bool wayUp = false, double now = 0) =>
            h.RejectChase(routed, grounded, next.X - foot.X, next.Y - foot.Y, next.Z - foot.Z, jump, Jump, Slope, wayUp, now);

        static double Level(V3 a, V3 b) => Math.Sqrt((a.X - b.X) * (a.X - b.X) + (a.Z - b.Z) * (a.Z - b.Z));

        // As in the game: the path starts at the nearest node, the walker heads for it, and passes it within 2 m
        // in height too. A refused node is no route: straight on to the boss. lower: how much lower the floor
        // overhead hangs. frame: seconds a frame; with long ones it runs past a point and back.
        static double After(double seconds, double lower = 0, double frame = .02, double speed = 7)
        {
            V3 foot = Start;
            var height = new WaypointHeight();
            bool passed = false;
            for (double t = 0; t < seconds && Level(foot, Boss) > 3; t += frame)
            {
                V3 next = Boss;
                double best = double.PositiveInfinity;
                foreach (var mapped in Nodes)
                {
                    var node = new V3(mapped.X, mapped.Y > -145 ? mapped.Y - lower : mapped.Y, mapped.Z);
                    double level = Level(foot, node), rise = node.Y - foot.Y, d = level * level + rise * rise;
                    if (d < best) { best = d; next = node; }
                }
                passed |= Level(foot, next) <= 2 && Math.Abs(next.Y - foot.Y) <= 2;
                if (passed || Refuse(ref height, foot, next, now: t) || Level(foot, next) < .2) next = Boss;
                double left = Level(foot, next), step = speed * frame;
                foot = new V3(foot.X + (next.X - foot.X) / left * step, foot.Y, foot.Z + (next.Z - foot.Z) / left * step);
            }
            return Level(foot, Boss);
        }

        public static void Run()
        {
            T.Check("chase_floor_reaches_the_boss", After(12) <= 3);
            // 3 m up is within a jump, but the path asks for none, and walking under the node never passes it.
            T.Check("chase_floor_low_platform_too", After(14, lower: 6.6) <= 3);
            T.Check("chase_floor_with_slow_frames", After(14, lower: 7, frame: .083, speed: 10.2) <= 3 &&
                After(14, lower: 6.6, frame: .15, speed: 10.2) <= 3);

            var h = new WaypointHeight();
            V3 under = new V3(76.4, -150.1, -254);
            T.Check("chase_floor_refuses_overhead", Refuse(ref h, under, Nodes[0]));
            // Ten metres on, the angle to the same node would do for a ramp. It is the same floor all the same.
            T.Check("chase_floor_angle_is_no_way_up", WaypointHeight.Accept(10, 9.6, 0, Jump, Slope) &&
                Refuse(ref h, new V3(66.4, -150.1, -254), Nodes[0]) && Refuse(ref h, new V3(66.4, -150.1, -254), Nodes[4]));
            T.Check("chase_floor_no_answer_yet", Refuse(ref h, under, Boss, routed: false));
            T.Check("chase_floor_flight_changes_nothing", Refuse(ref h, under, new V3(80, -150, -254), grounded: false));
            // A route that starts on its own floor counts again, and so does the ramp it leads to.
            T.Check("chase_floor_own_floor_counts", !Refuse(ref h, under, new V3(80, -149.5, -254)));
            T.Check("chase_floor_then_the_ramp", !Refuse(ref h, under, new V3(82.4, -144.1, -254)));

            // The route found after a refusal can start part of the way up a real ramp. Ground that leads up to the
            // node tells it from the floor overhead, but never makes a way of one straight up.
            V3 onRamp = new V3(84.4, -145.1, -254);
            T.Check("chase_floor_refused_again", !h.Look(1) && Refuse(ref h, under, Nodes[0]) && Refuse(ref h, under, onRamp));
            T.Check("chase_floor_looks_now_and_then", h.Look(1) && !h.Look(1.1) && h.Look(1.3));
            T.Check("chase_floor_no_way_straight_up", Refuse(ref h, under, Nodes[0], wayUp: true));
            T.Check("chase_floor_ramp_after_refusal", !Refuse(ref h, under, onRamp, wayUp: true) && !h.Look(9) && !Refuse(ref h, under, onRamp));
            // Round a tight turn of a stair the next node is overhead for a moment. Under a platform it stays there.
            V3 above = new V3(76.4, -146.6, -253.5);
            T.Check("chase_floor_stair_turn", !Refuse(ref h, under, above, now: 20) && !Refuse(ref h, under, above, now: 20.3) &&
                !Refuse(ref h, new V3(76.4, -149, -256), above, now: 20.6) && !Refuse(ref h, under, above, now: 21));
            T.Check("chase_floor_stays_under", Refuse(ref h, under, above, now: 21.5));

            // What tells them apart: the ground on the straight line to the point, by metres from the foot.
            int asked = 0;
            bool Leads(double rise, double metres, Func<double, double?> ground)
            {
                asked = 0;
                return ShelfRoute.WayUp(metres, rise, Slope, (i, up) => { asked++; return ground(i * ShelfRoute.SampleM); });
            }
            T.Check("chase_floor_ground_climbs", Leads(5, 8, m => m * .625) && Leads(5, 5, m => m) && Leads(6, 3, m => m * 2));
            T.Check("chase_floor_ground_stairs", Leads(5, 5, m => Math.Floor(m / .6) * .6));
            T.Check("chase_floor_ground_stays_below", !Leads(9.6, 10, m => 0) && asked < 20);
            T.Check("chase_floor_ground_bump_is_no_ramp", !Leads(3, 8, m => m == 4 ? 1.2 : 0));
            T.Check("chase_floor_ground_wall", !Leads(3, 8, m => m < 4 ? 0 : 3) && !Leads(9.6, 10, m => m < 4 ? 0 : 9.6));
            T.Check("chase_floor_ground_gap", !Leads(5, 8, m => m == 5 ? (double?)null : m * .625) && asked == 10);

            // Real ways up, from the first step: a 45 degree ramp node by node, a jump link, and the way down.
            h = new WaypointHeight();
            bool climbs = true;
            for (int i = 0; i < 6; i++)
                climbs &= !Refuse(ref h, new V3(i * 6, i * 6, 0), new V3(i * 6 + 6, i * 6 + 6, 0));
            T.Check("chase_floor_climbs_a_ramp", climbs);
            V3 link = new V3(76.5, -146.4, -254);
            T.Check("chase_floor_takes_a_jump_link", !Refuse(ref h, under, link, jump: true, now: 30) && !Refuse(ref h, under, link, jump: true, now: 32));
            V3 high = new V3(76.9, -145.6, -254);
            T.Check("chase_floor_waits_under_a_jump_link", !Refuse(ref h, under, high, jump: true, now: 32) && !Refuse(ref h, under, high, jump: true, now: 33));
            T.Check("chase_floor_jump_link_after_refusal", Refuse(ref h, under, Nodes[0], now: 33) && !Refuse(ref h, under, link, jump: true, now: 34));
            T.Check("chase_floor_goes_down", !Refuse(ref h, under, new V3(77.4, -170, -254)));
        }
    }
}
