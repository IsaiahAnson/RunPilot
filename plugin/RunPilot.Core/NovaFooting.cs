using System;

namespace RunPilot.Core
{
    public enum NovaMove { Normal, Hold, Left, Right, Inward }

    /// <summary>Reserve ground in the direction a visible Vagrant charge can
    /// push the player. A real cover route takes precedence.</summary>
    public static class NovaFooting
    {
        // Roost replay: 11.17 m of travel after impact. The extra space out
        // to EdgeLookM lets a running body slow before using that margin.
        public const double PushM = 12, StepM = 1.5;

        // Roost has steep cross-slopes. Only follow one along its contour
        // toward equal or flatter ground, staying within the walkable slope.
        public static bool StepSupported(double currentY, double nextY, double rise) =>
            nextY >= .5 ? Math.Abs(rise) <= 1 :
            currentY >= .35 && nextY >= currentY && Math.Abs(rise) <= .5;

        /// <summary>Whether there is ground at every metre of the push from at, straight away from the charge. A point
        /// right below the charge, or a charge at an unknown place, has no known way: no.</summary>
        public static bool RoomToPush(V3 at, V3 origin, Func<V3, bool> ground)
        {
            double x = at.X - origin.X, z = at.Z - origin.Z, length = Math.Sqrt(x * x + z * z);
            if (!(length >= .1)) return false;
            for (int m = 1; m <= PushM; m++)
                if (!ground(new V3(at.X + x / length * m, at.Y, at.Z + z / length * m))) return false;
            return true;
        }

        public static NovaMove Pick(Danger danger, bool retreat, bool grounded, bool cover,
            double distance, Func<NovaMove, bool> supported)
        {
            if (danger != Danger.Nova || !retreat || !grounded || cover || distance < .1)
                return NovaMove.Normal;
            if (supported(NovaMove.Normal)) return NovaMove.Normal;
            if (supported(NovaMove.Hold)) return NovaMove.Hold;
            if (supported(NovaMove.Left)) return NovaMove.Left;
            if (supported(NovaMove.Right)) return NovaMove.Right;
            if (distance >= FightMove.FleeM + StepM && supported(NovaMove.Inward))
                return NovaMove.Inward;
            return NovaMove.Hold;
        }
    }
}
