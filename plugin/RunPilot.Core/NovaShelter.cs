using System;

namespace RunPilot.Core
{
    /// <summary>What to do about the chosen cover: nothing (drop it), go on to it, or stand still behind it.</summary>
    public enum CoverMove { None, Walk, Stay }

    /// <summary>The step behind cover during a Nova charge: which point, and when to stand still there. The adapter
    /// does the ray casts.</summary>
    public static class NovaShelter
    {
        /// <summary>This close to the point counts as there. A running body needs about this much to stop.</summary>
        public const double ArriveM = 1.5;

        /// <summary>No blast this long after the first sighting means the charge was broken off. The longest of 104
        /// recorded charges went off after 4.01 s.</summary>
        public const double ChargeS = 4.5;

        public static bool Arrived(double metres) => metres >= 0 && metres <= ArriveM;

        /// <summary>Degrees to turn from the straight retreat for look i of count: none, then one step to either side,
        /// then two. A point near the retreat costs the least turning, and lies away from the charge.</summary>
        public static double Turn(int i, int count) => (i + 1) / 2 * (i % 2 == 0 ? 1 : -1) * 360.0 / count;

        /// <summary>The first safe short step, or null: the nearest ring first, and on each ring the point nearest the
        /// retreat. passes says whether the point at (metres, degrees) is safe and sheltered, and is asked for every
        /// point, so the survey's counts don't depend on the pick. roomToPush is asked only for a step that would
        /// be taken. metres stays 10 without a pick, for the standard search that follows.</summary>
        public static T? Choose<T>(double speed, Func<int, double, T?> passes, Func<T, bool> roomToPush,
            out int metres) where T : struct
        {
            T? chosen = null;
            metres = 10;
            for (int ring = 4; ring <= 10; ring += 3)
            {
                int count = NovaCoverage.Samples(ring);
                for (int i = 0; i < count; i++)
                {
                    T? point = passes(ring, Turn(i, count));
                    if (chosen.HasValue || !point.HasValue || !NovaCoverage.ShortWalk(ring, speed) ||
                        !roomToPush(point.Value)) continue;
                    chosen = point;
                    metres = ring;
                }
            }
            return chosen;
        }

        /// <summary>Stay needs all of it: at the point, on the ground, terrain between it and the charge, a charge that was
        /// seen and can still go off, and no other warning. Otherwise walk on until the plan's window ends, also
        /// when close but still in the open: in 13 of 32 recorded arrivals the terrain came between them up to
        /// 0.2 s later.</summary>
        public static CoverMove Follow(double planAge, double fromCover, double? sinceSeen, bool grounded,
            bool otherWarning, bool blocked)
        {
            if (Arrived(fromCover) && blocked && grounded && !otherWarning && sinceSeen >= 0 && sinceSeen < ChargeS)
                return CoverMove.Stay;
            return planAge >= 0 && planAge < NovaCoverage.WalkSeconds ? CoverMove.Walk : CoverMove.None;
        }
    }
}
