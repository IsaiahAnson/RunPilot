using System;

namespace RunPilot.Core
{
    public static class ShelfRoute
    {
        // A cross-slope can be steep even when the walk along it is level.
        // Each sample is one horizontal metre from the previous one.
        public static bool Supports(double normalY, double rise, double slopeDegrees) =>
            normalY >= Math.Cos(Math.Clamp(slopeDegrees, 0, 89) * Math.PI / 180)
            && Math.Abs(rise) <= .8;

        /// <summary>WayUp takes a sample every so many metres.</summary>
        public const double SampleM = .5;

        /// <summary>The most height from one sample to the next on a slope the body can walk. Never so much that a
        /// low platform overhead would look like the next step.</summary>
        public static double SampleRise(double slopeDegrees) =>
            Math.Min(1.5, SampleM * WaypointHeight.Grade(slopeDegrees));

        // Does the ground climb in a straight line to a point so many metres off and so much higher? ground gives
        // the height at each sample, from the height at the one before, or null where there is no going on. Under
        // a floor overhead it stays below, and the samples end as soon as they can't get there any more.
        public static bool WayUp(double metres, double rise, double slopeDegrees, Func<int, double, double?> ground)
        {
            double up = 0, most = SampleRise(slopeDegrees);
            int samples = (int)(metres / SampleM);
            for (int i = 1; i <= samples && rise - up <= (samples - i + 1) * most + WaypointHeight.PassM; i++)
            {
                double? height = ground(i, up);
                if (!height.HasValue || Math.Abs(height.Value - up) > most + 1e-6) return false;
                up = height.Value;
            }
            return Math.Abs(rise - up) <= WaypointHeight.PassM;
        }

        // Keep traversing the same way around a wall as the contour bends.
        // Aiming directly uphill on the Wetland shelf runs into the wall.
        // Follow the contour and break equal grades in favor of a climb.
        // At a fork, move out from under the inaccessible waypoint.
        public static double Score(double forward, double toward, double rise, double underNode = 0) =>
            4 * forward + toward - Math.Abs(rise) + .1 * rise - 2 * underNode;

        // No graph node can also mean there is no waypoint to reject.
        // Give the agent time to answer and leave ordinary links alone.
        public static bool SeekClimb(double gap, double jump, double waiting, bool mapped) =>
            !mapped && waiting >= 1.5 && gap > 2 * jump;

        public static bool Climbing(double rise) => rise >= .75;
        public static bool Resume(double rise, int retries) => retries < 2 && Climbing(rise);

        // Only compare four-metre runs that passed every one-metre ground,
        // slope and obstruction check. Give a real gain precedence over a
        // level contour while preserving the direction around a wall.
        public static double ClimbScore(double forward, double toward, double rise, double underNode) =>
            Score(forward, toward, rise, underNode) + (Climbing(rise) ? 3 + 2 * rise : 0);

        // Hand off before a four-metre plan starts down the next bank.
        // The fallback can still replan across the slope or climb it.
        // On a retry the walker already made the minimum traverse, even
        // when the path now curves back close to the starting position.
        public static bool Downturn(double metres, double rise, int retries = 0) =>
            (metres >= FightMove.EdgeLookM || retries > 0) && rise < -1;

        public static bool LosingGround(EdgeAction action, double rise) =>
            action != EdgeAction.Brake && rise < -.8;

        // Let the guarded walker try again from new ground instead of
        // walking back down the same contour at a dead end.
        public static bool Finished(double metres, double forward) =>
            metres >= FightMove.EdgeLookM && forward < -.5;

        // A guard turn can walk the entire shelf back to the bad node.
        // Ignore small corrections and bound the cost of a failed escape.
        public static bool Retry(double atHandoff, double now, int retries) =>
            retries < 2 && atHandoff - now >= FightMove.EdgeLookM;

        public static bool BrakeHandoff(double metres, EdgeAction action) =>
            metres >= FightMove.EdgeLookM && (action == EdgeAction.Brake || action == EdgeAction.Stop);

        public static bool Retracing(double atHandoff, double distance, int retries, double forward, EdgeAction action) =>
            retries >= 2 && atHandoff - distance >= FightMove.EdgeLookM && forward < -.5 && action != EdgeAction.Brake;
    }
}
