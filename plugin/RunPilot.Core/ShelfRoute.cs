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

        // Keep traversing the same way around a wall as the contour bends.
        // Aiming directly uphill on the Wetland shelf runs into the wall.
        // Follow the contour and break equal grades in favor of a climb.
        // At a fork, move out from under the inaccessible waypoint.
        public static double Score(double forward, double toward, double rise, double underNode = 0) =>
            4 * forward + toward - Math.Abs(rise) + .1 * rise - 2 * underNode;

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
