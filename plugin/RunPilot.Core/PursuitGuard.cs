using System;

namespace RunPilot.Core
{
    /// <summary>One guarded pursuit (#170). Remember a side, never a world input.
    /// Every retained step still passes all drift and ground probes.</summary>
    public sealed class PursuitGuard
    {
        const double HoldS = 1.25, StallS = 1.5, GapS = .55, CooldownS = 5;
        V3 route, heading;
        int side, corrections;
        double until, since, last, nextCount, distance, retryAt;
        bool tracking, retried;

        public bool Replan { get; private set; }
        public bool KeptSide { get; private set; }
        public double Gain { get; private set; }

        // Losing the route while waiting for a new agent must not refill the retry budget.
        public void ResetRoute()
        {
            tracking = KeptSide = Replan = false;
            side = 0;
        }

        public void End()
        {
            ResetRoute();
            retried = false;
        }

        static double Squared(V3 a, V3 b) =>
            (a.X - b.X) * (a.X - b.X) + (a.Z - b.Z) * (a.Z - b.Z);

        void StartWindow(double now, V3 foot, V3 waypoint)
        {
            tracking = true;
            route = waypoint;
            distance = Math.Sqrt(Squared(foot, route));
            Gain = 0;
            since = nextCount = now;
            corrections = 0;
        }

        public LedgeGuard Steer(double now, V3 foot, V3 waypoint, V3 move, V3 target, V3 velocity,
            Func<V3, double, bool> edge)
        {
            Replan = KeptSide = false;
            if (tracking && (now - last > GapS || Squared(route, waypoint) > 1 ||
                Math.Abs(route.Y - waypoint.Y) > 1)) ResetRoute();
            if (now >= until || heading.X * move.X + heading.Z * move.Z < .85) side = 0;
            var plan = LedgeGuard.Steer(move, target, velocity, true, edge, side);
            if (plan.Side == 0) side = 0;
            else if (plan.Side == side) KeptSide = true;
            else
            {
                side = plan.Side;
                heading = move;
                until = now + HoldS;
            }
            if (plan.Action == EdgeAction.Clear) return plan;

            // Measure horizontal approach to a fixed waypoint, not distance travelled or
            // movement of the target. Sample corrections independently of frame rate.
            if (!tracking) StartWindow(now, foot, waypoint);
            last = now;
            Gain = distance - Math.Sqrt(Squared(foot, route));
            if (Gain >= 1) StartWindow(now, foot, waypoint);
            if (now >= nextCount) { corrections++; nextCount = now + .25; }
            if (!retried && now >= retryAt && now - since >= StallS && corrections >= 3)
            {
                retried = Replan = true;
                retryAt = now + CooldownS;
            }
            return plan;
        }
    }
}
