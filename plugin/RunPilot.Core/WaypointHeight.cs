using System;

namespace RunPilot.Core
{
    /// <summary>A reachable graph can still point at another floor. Allow a full
    /// ramp plus the current jump limit. Descents get their own landing checks.</summary>
    public struct WaypointHeight
    {
        double nextRetry;
        bool rejected, under;
        int retries;
        double underSince, nextLook;
        public bool Repeated => retries >= 2;
        public bool NeedsRamp(double rise, double jumpLimit) => Repeated && rise > 2 * jumpLimit;

        public static bool Accept(double dx, double rise, double dz, double jumpLimit, double slopeDegrees)
        {
            if (rise <= jumpLimit) return true;
            double grade = Grade(slopeDegrees);
            double climb = rise - jumpLimit;
            return climb * climb <= (dx * dx + dz * dz) * grade * grade + 1e-6;
        }

        public static double Grade(double slopeDegrees) =>
            Math.Tan(Math.Clamp(slopeDegrees, 0, 89) * Math.PI / 180);

        // A fresh agent may briefly report no node. Keep the guarded fallback
        // until a grounded sample confirms a plausible replacement.
        public bool Reject(bool routed, bool grounded, double dx, double rise, double dz,
            double jumpLimit, double slopeDegrees, bool ramp = true)
        {
            if (routed && grounded)
            {
                rejected = !ramp || !Accept(dx, rise, dz, jumpLimit, slopeDegrees);
                if (!rejected) retries = 0;
            }
            return rejected;
        }

        /// <summary>The game's path follower passes a node only within this much height.</summary>
        public const double PassM = 2;
        /// <summary>A tight turn of a stair can have its next node overhead for a moment. Longer is standing under it.</summary>
        public const double UnderS = .5;

        /// <summary>While a route is refused: time to look again whether the ground leads up to its point?</summary>
        public bool Look(double now)
        {
            if (!rejected || now < nextLook) return false;
            nextLook = now + .2;
            return true;
        }

        // The path starts at the nearest node the game finds, and that can be on the floor overhead. Walking on
        // from under it flattens the angle until it would do for a ramp, and turning back for it is pacing. So
        // after a refusal only a point the follower can pass, a jump the path asks for, or ground that leads up
        // to it (wayUp) is a route again. Without a jump asked, a jump's height is no help for long either.
        public bool RejectChase(bool routed, bool grounded, double dx, double rise, double dz,
            bool jumpAsked, double jumpLimit, double slopeDegrees, bool wayUp, double now)
        {
            if (!routed || !grounded) return rejected;
            bool high = rise > PassM && !jumpAsked, steep = high && !Accept(dx, rise, dz, 0, slopeDegrees);
            if (steep && !under) underSince = now;
            // With few frames a second it runs past the spot and back, so near it is still under it.
            under = steep || under && high && dx * dx + dz * dz <= PassM * PassM;
            rejected = rise > (jumpAsked ? Math.Max(PassM, jumpLimit) : PassM) &&
                (rejected && !wayUp || !Accept(dx, rise, dz, jumpLimit, slopeDegrees) || under && now - underSince >= UnderS);
            return rejected;
        }

        // The follower can return the same bad node after rebinding. Keep
        // rejecting it, but request at most one new agent per stuck window.
        public bool Replan(double now)
        {
            if (now < nextRetry) return false;
            nextRetry = now + 1.5;
            ++retries;
            return true;
        }
    }
}
