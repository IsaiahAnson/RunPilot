using System;

namespace RunPilot.Core
{
    /// <summary>A plain 3-vector, so Core needs no UnityEngine. Unity's axes: x right (east), y up, z forward (north).</summary>
    public struct V3
    {
        public double X, Y, Z;

        public V3(double x, double y, double z)
        {
            X = x;
            Y = y;
            Z = z;
        }
    }

    /// <summary>Angles for aiming, in Unity's euler degrees.</summary>
    public static class AimMath
    {
        public const double MaxPitch = 85;

        const double Deg = 180.0 / Math.PI;

        /// <summary>The camera yaw and pitch that look from one point at another. Yaw is 0 along +z and 90 along +x,
        /// in [0, 360); pitch is negative upward, as Unity's x rotation is.</summary>
        public static (double yaw, double pitch) YawPitch(V3 from, V3 to)
        {
            double dx = to.X - from.X, dy = to.Y - from.Y, dz = to.Z - from.Z;
            double yaw = Normalize(Math.Atan2(dx, dz) * Deg);
            double pitch = -Math.Atan2(dy, Math.Sqrt(dx * dx + dz * dz)) * Deg;
            return (yaw, pitch);
        }

        /// <summary>Where delta lies from forward, clockwise seen from above, in [0, 360): 90 is to the right
        /// and 270 to the left. Height is ignored.</summary>
        public static double Bearing(V3 forward, V3 delta)
        {
            return Normalize((Math.Atan2(delta.X, delta.Z) - Math.Atan2(forward.X, forward.Z)) * Deg);
        }

        /// <summary>The angle between two vectors in degrees, 0 to 180; 0 when either is zero.</summary>
        public static double Angle(V3 a, V3 b)
        {
            double cx = a.Y * b.Z - a.Z * b.Y, cy = a.Z * b.X - a.X * b.Z, cz = a.X * b.Y - a.Y * b.X;
            double dot = a.X * b.X + a.Y * b.Y + a.Z * b.Z;
            return Math.Atan2(Math.Sqrt(cx * cx + cy * cy + cz * cz), dot) * Deg;
        }

        /// <summary>Keeps a pitch inside [-85, 85]; NaN becomes 0 (level).</summary>
        public static double ClampPitch(double p)
        {
            if (double.IsNaN(p)) return 0;
            return p < -MaxPitch ? -MaxPitch : p > MaxPitch ? MaxPitch : p;
        }

        /// <summary>The shortest turn from one angle to another, in (-180, 180].</summary>
        public static double Delta(double from, double to)
        {
            double d = Normalize(to - from);
            return d > 180 ? d - 360 : d;
        }

        /// <summary>Maps an angle into [0, 360). The last % turns a sum that rounds up to exactly 360 into 0.</summary>
        public static double Normalize(double degrees)
        {
            return ((degrees % 360) + 360) % 360;
        }
    }
}
