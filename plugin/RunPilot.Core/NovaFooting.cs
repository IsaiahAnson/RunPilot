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

        /// <summary>The two heights above the floor at which the way is looked along. Down rays start at HeadM.</summary>
        public const double KneeM = 1, HeadM = 3;

        // Roost has steep cross-slopes. Only follow one along its contour
        // toward equal or flatter ground, staying within the walkable slope.
        public static bool StepSupported(double currentY, double nextY, double rise) =>
            nextY >= .5 ? Math.Abs(rise) <= 1 :
            currentY >= .35 && nextY >= currentY && Math.Abs(rise) <= .5;

        /// <summary>Whether the push from the floor at at, straight away from the charge, stays on the ground: there is
        /// some at every metre, up to a wall or ground that rises past head height. That stops the body too, and a down
        /// ray that starts inside it finds no ground. Something low on the way does not stop the look: a drop can lie
        /// behind it. blocked says whether terrain cuts the line between two points. A point right below the charge, or
        /// a charge at an unknown place, has no known way: no.</summary>
        public static bool RoomToPush(V3 at, V3 origin, Func<V3, bool> ground, Func<V3, V3, bool> blocked)
        {
            double x = at.X - origin.X, z = at.Z - origin.Z, length = Math.Sqrt(x * x + z * z);
            if (!(length >= .1)) return false;
            V3 Along(int m, double up) => new V3(at.X + x / length * m, at.Y + up, at.Z + z / length * m);
            for (int m = 1; m <= PushM; m++)
            {
                if (blocked(Along(0, KneeM), Along(m, KneeM)) && blocked(Along(0, HeadM), Along(m, HeadM))) return true;
                if (!ground(Along(m, 0))) return false;
            }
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
