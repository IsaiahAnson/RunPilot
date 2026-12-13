using System;

namespace RunPilot.Core
{
    /// <summary>The speed of something whose own velocity says nothing, measured from the places it was at. The game sets
    /// a rider's velocity to zero in every physics step, however fast the vehicle goes.</summary>
    public sealed class MeasuredSpeed
    {
        /// <summary>The time between two measures. Physics moves things less often than the screen is drawn, so from one
        /// frame to the next most things seem to stand still.</summary>
        public const double EveryS = 0.1;

        double? fromS, speed;
        double fromX, fromY, fromZ;

        /// <summary>Call once a frame with the time in seconds and the place in metres. The speed in m/s of the last
        /// measure, or null before the first.</summary>
        public double? At(double nowS, double x, double y, double z)
        {
            if (fromS != null && nowS - fromS.Value < EveryS) return speed;
            if (fromS != null)
            {
                double dx = x - fromX, dy = y - fromY, dz = z - fromZ;
                speed = Math.Sqrt(dx * dx + dy * dy + dz * dz) / (nowS - fromS.Value);
            }
            fromS = nowS;
            fromX = x;
            fromY = y;
            fromZ = z;
            return speed;
        }
    }
}
