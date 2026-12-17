using System;

namespace RunPilot.Core
{
    public enum SideReset
    {
        Start, Expired, Gap, Heading, Waypoint, Clear, Brake, Blocked, Unsafe, Route,
        Target, Warning, End, Jump, Airborne, Replan
    }

    /// <summary>One guarded pursuit (#170). Remember a side, never a world input.
    /// Every retained step still passes all drift and ground probes.</summary>
    public sealed class PursuitGuard
    {
        const double HoldS = 1.25, StallS = 1.5, GapS = .55, CooldownS = 5;
        V3 route, heading;
        int side, corrections;
        double until, since, last, nextCount, distance, retryAt;
        bool tracking, retried, reportedShift;
        public V3 Anchor => route;
        public bool WaypointChanged { get; private set; }
        public bool Continued { get; private set; }
        public V3 PreviousWaypoint { get; private set; }
        public double PreviousGain { get; private set; }
        double clearSince = -1;
        int previous;
        public bool PickedSide { get; private set; }
        public int Side => side;
        public SideReset Reason { get; private set; }
        public bool? PreviousSafe { get; private set; }

        // Preserve the first cause across intermediate resets until the next choice.
        // The old side is diagnostic only once released. It cannot drive movement.
        void Release(SideReset why)
        {
            if (side != 0)
            {
                previous = side;
                Reason = why;
            }
            side = 0;
            clearSince = -1;
        }

        public bool Replan { get; private set; }
        public bool KeptSide { get; private set; }
        public double Gain { get; private set; }

        // Losing the route while waiting for a new agent must not refill the retry budget.
        public void ResetRoute(SideReset why = SideReset.Route)
        {
            tracking = KeptSide = Replan = PickedSide = WaypointChanged = Continued = false;
            Release(why);
        }

        public void End(SideReset why = SideReset.End)
        {
            ResetRoute(why);
            retried = false;
        }

        static double Squared(V3 a, V3 b) =>
            (a.X - b.X) * (a.X - b.X) + (a.Z - b.Z) * (a.Z - b.Z);

        void StartWindow(double now, V3 foot, V3 waypoint)
        {
            tracking = true;
            reportedShift = false;
            route = waypoint;
            distance = Math.Sqrt(Squared(foot, route));
            Gain = 0;
            since = nextCount = now;
            corrections = 0;
        }

        // A moving enemy can drag the last waypoint along the same approach.
        // Compare with the fixed progress anchor so small shifts cannot accumulate.
        bool SameApproach(V3 foot, V3 waypoint)
        {
            if (Squared(route, waypoint) > 9 || Math.Abs(route.Y - waypoint.Y) > 1) return false;
            double before = Squared(foot, route), after = Squared(foot, waypoint);
            if (before < 4 || after < 4) return false;
            double dot = (route.X - foot.X) * (waypoint.X - foot.X) +
                         (route.Z - foot.Z) * (waypoint.Z - foot.Z);
            return dot >= .97 * Math.Sqrt(before * after);
        }

        public LedgeGuard Steer(double now, V3 foot, V3 waypoint, V3 move, V3 target, V3 velocity,
            Func<V3, double, bool> edge)
        {
            Replan = KeptSide = PickedSide = WaypointChanged = Continued = false;
            PreviousSafe = null;
            if (tracking && now - last > GapS) ResetRoute(SideReset.Gap);
            else if (tracking && (Squared(route, waypoint) > 1 || Math.Abs(route.Y - waypoint.Y) > 1))
            {
                bool same = SameApproach(foot, waypoint);
                if (!same || !reportedShift)
                {
                    PreviousWaypoint = route;
                    PreviousGain = distance - Math.Sqrt(Squared(foot, route));
                    if (!same) ResetRoute(SideReset.Waypoint);
                    WaypointChanged = true;
                    Continued = same;
                    reportedShift = true;
                }
            }
            if (now >= until) Release(SideReset.Expired);
            else if (heading.X * move.X + heading.Z * move.Z < .85) Release(SideReset.Heading);
            else if (clearSince >= 0 && now - clearSince >= .2) Release(SideReset.Clear);

            var plan = LedgeGuard.Steer(move, target, velocity, true, edge, side);
            if (plan.Action == EdgeAction.Clear)
            {
                // A single clear probe should not change the next turn. Never divert
                // a clear command and never extend the original preference deadline.
                if (side != 0 && clearSince < 0) clearSince = now;
                return plan;
            }
            clearSince = -1;
            if (plan.Side == 0) Release(plan.Action == EdgeAction.Brake ? SideReset.Brake : SideReset.Blocked);
            else if (plan.Side == side) KeptSide = true;
            else
            {
                if (side != 0) Release(SideReset.Unsafe);
                if (previous != 0) PreviousSafe = previous == plan.Side || plan.BothSidesClear;
                PickedSide = true;
                side = plan.Side;
                heading = move;
                until = now + HoldS;
            }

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
