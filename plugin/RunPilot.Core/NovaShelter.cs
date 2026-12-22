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

        /// <summary>How long the walk to a point this far off may take: the standard window, or the whole way at 7 m/s
        /// when that is longer. The 8.5 m of a 10 m route up to its arrival edge take 1.21 s without a sprint.</summary>
        public static double WalkS(int metres) => Math.Max(NovaCoverage.WalkSeconds, metres / 7.0);

        /// <summary>A knock farther from the point than the longest short step leaves no way back: a cover switches the
        /// footing check off, and that walk would lead through the open. Before the player was covered there it counts from
        /// the closest it came to the point.</summary>
        public const double BackM = 7;

        /// <summary>The height of a cover point: the body's centre when it stands on the floor there. Arrival is a 3D
        /// distance, so a point left at the pilot's own height is never reached on a slope. Without a floor: that
        /// height.</summary>
        public static double StandY(double core, double foot, double? floor) => floor.HasValue ? floor.Value + core - foot : core;

        /// <summary>The danger to move by. A tracked charge that went out of sight on the way to its cover still goes
        /// off, so that walk stays a sprint without shooting. Only for the step: what is seen and reported stays
        /// seen.</summary>
        public static Danger Felt(Danger seen, CoverMove follow, bool tracked) =>
            seen == Danger.None && tracked && follow == CoverMove.Walk ? Danger.Nova : seen;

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

        /// <summary>The 10 m search, for a Nova without a safe short step and for a laser: the first of eight ways, from the
        /// retreat outward, whose point is hidden and whose way crosses no edge. standing gives the point as the pilot
        /// will stand there (none: null), and that very point is the one that has to be hidden. roomToPush is null
        /// unless a tracked Nova is the danger. It costs the most rays, so it is asked last.</summary>
        public static T? Fallback<T>(Func<double, T?> standing, Func<T, bool> hidden, Func<double, bool> edge,
            Func<T, bool> roomToPush) where T : struct
        {
            for (int i = 0; i < 9; i++)
            {
                double degrees = Turn(i, 8);
                T? point = standing(degrees);
                if (point.HasValue && hidden(point.Value) && !edge(degrees) &&
                    (roomToPush == null || roomToPush(point.Value))) return point;
            }
            return null;
        }

        /// <summary>Whether no blast can come from a charge any more: it went off, it was broken off, or its state machine
        /// is gone. A Vagrant that is taken out of the game enters no other state first.</summary>
        public static bool Over(bool detonated, bool brokenOff, bool machine) => detonated || brokenOff || !machine;

        /// <summary>Stay needs all of it: at the point, on the ground, terrain between it and the charge, a charge that was
        /// seen and can still go off, and no other warning. When only the ground is missing, as after a knock, keep the
        /// cover at any time: walk to the point until the landing. Otherwise walk on until the plan's window ends, also
        /// when close but still in the open: in 13 of 32 recorded arrivals the terrain came between them up to
        /// 0.2 s later. After that window only a knock away from the point leaves something to walk for: wayBack says
        /// whether there is still time for it, and it needs the same live charge as a stay. A charge that is over ends
        /// it all at once.</summary>
        public static CoverMove Follow(double planAge, int metres, double fromCover, bool wayBack, double? sinceSeen, bool over,
            bool grounded, bool otherWarning, bool blocked)
        {
            if (over) return CoverMove.None;
            bool live = !otherWarning && sinceSeen >= 0 && sinceSeen < ChargeS;
            if (Arrived(fromCover) && blocked && live) return grounded ? CoverMove.Stay : CoverMove.Walk;
            return planAge >= 0 && planAge < WalkS(metres) || wayBack && live ? CoverMove.Walk : CoverMove.None;
        }
    }
}
