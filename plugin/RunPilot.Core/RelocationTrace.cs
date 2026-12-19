using System;

namespace RunPilot.Core
{
    /// <summary>Compare consecutive samples even when no fall is in progress.
    /// Only the player's MapZone callback confirms a map teleport.</summary>
    public sealed class RelocationTrace
    {
        public const double StepM = 15;
        bool sampled, grounded;
        int serial, teleports;
        double time;
        V3 previous;

        public int Last { get; private set; }
        public V3 From { get; private set; }
        public bool WasGrounded { get; private set; }
        public bool MapZone { get; private set; }
        public double Metres { get; private set; }
        public double Seconds { get; private set; }

        public void Reset()
        {
            sampled = false;
            Last = 0;
        }

        public bool Note(bool onGround, V3 foot, double now, int zoneTeleports)
        {
            From = previous;
            WasGrounded = grounded;
            Seconds = now - time;
            bool compare = sampled && Seconds >= 0;
            MapZone = compare && zoneTeleports != teleports;
            sampled = true;
            previous = foot;
            grounded = onGround;
            time = now;
            teleports = zoneTeleports;
            if (!compare) return false;
            double x = foot.X - From.X, y = foot.Y - From.Y, z = foot.Z - From.Z;
            double squared = x*x + y*y + z*z;
            if (!MapZone && (Seconds >= .5 || squared <= StepM * StepM)) return false;
            Metres = Math.Sqrt(squared);
            Last = ++serial;
            return true;
        }
    }
}
