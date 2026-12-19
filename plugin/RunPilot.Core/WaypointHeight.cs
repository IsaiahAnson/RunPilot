using System;

namespace RunPilot.Core
{
    /// <summary>A reachable graph can still point at another floor. Allow a full
    /// ramp plus the current jump limit. Descents get their own landing checks.</summary>
    public struct WaypointHeight
    {
        double nextRetry;
        bool rejected;
        int retries;
        public bool Repeated => retries >= 2;
        public bool NeedsRamp(double rise, double jumpLimit) => Repeated && rise > 2 * jumpLimit;

        public static bool Accept(double dx, double rise, double dz, double jumpLimit, double slopeDegrees)
        {
            if (rise <= jumpLimit) return true;
            double grade = Math.Tan(Math.Clamp(slopeDegrees, 0, 89) * Math.PI / 180);
            double climb = rise - jumpLimit;
            return climb * climb <= (dx * dx + dz * dz) * grade * grade + 1e-6;
        }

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
