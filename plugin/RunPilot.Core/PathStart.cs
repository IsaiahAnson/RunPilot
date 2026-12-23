using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>Where a guarded walk joins its path when the path's own first point is behind a wall.
    ///
    /// The game starts a path at the node nearest the walker and hardly checks what stands between them. Beside a wall
    /// that node can be on the far side, and every new path starts there again. This picks a node the ground carries
    /// the walker to in a straight line, asks for the path from that node, and joins the path at the furthest point it
    /// can walk straight to.</summary>
    public sealed class PathStart
    {
        public enum Step { None, Going, Arrived, Failed }

        /// How far off a start may be, and how much higher or lower than the feet.
        public const double RangeM = 35, LevelM = 2;
        /// Nearer than this is where it already stands; this near counts as there.
        public const double UnderfootM = 2, ArrivedM = 1.5;
        /// Against a wall every line along it runs into it, so the looks are taken from this far back.
        /// Not a whole number of samples, or rounding could leave the last one out.
        public const double BackM = 1.6;
        /// A longer way than this isn't worth it.
        public const double MostM = 250;
        /// The time it gets for the walk: the slowest pace it should make, and some to spare.
        public const double SlowestMps = 3, SpareS = 2;
        /// How often the path's next point is looked at once a wall has been met, and how far it must have moved.
        public const double LookEveryS = 0.5, LookMovedM = 1;
        /// What one choice may cost, and how many choices one walk gets, found or not.
        public const int MostLooks = 40, MostPaths = 3, MostTries = 12;
        /// Of the looks, the ones kept for the points along the way.
        public const int JoinLooks = 10;

        const double SameM = 1;

        readonly List<V3> failed = new List<V3>();
        double until, nextLook;
        V3? looked;

        /// The point it is walking to; none when it follows the path itself.
        public V3? Target { get; private set; }
        public int Picks { get; private set; }
        public int Tries { get; private set; }
        public bool Spent => Tries >= MostTries;
        /// What the last choice had to go on, for the event.
        public int Nodes { get; private set; }
        public int Walkable { get; private set; }
        public double WalkM { get; private set; }
        public double PathM { get; private set; }

        /// Stuck, but no start is looked for: a jump comes next, or the path is at its end and only the goal is left.
        /// Without a route the walker heads for the goal too, and that can be the wall it is stuck at.
        public static bool WayAhead(bool routed, bool ended, bool jump) => jump || (routed && ended);

        /// A step back from what it is stuck at. The walk itself starts at the feet and slides along the wall.
        public static V3 Back(V3 foot, V3 blocked)
        {
            double flat = Flat(foot, blocked);
            if (flat < 0.1) return foot;
            return new V3(foot.X - (blocked.X - foot.X) * BackM / flat, foot.Y, foot.Z - (blocked.Z - foot.Z) * BackM / flat);
        }

        /// `walkable` says whether the ground carries it there in a straight line. `path` gives the points from a node
        /// to the goal, the goal last, or null when there is no way.
        public bool Choose(V3 foot, List<V3> nodes, Func<V3, bool> walkable, Func<V3, List<V3>> path, double now)
        {
            Target = null;
            Nodes = Walkable = 0;
            WalkM = PathM = 0;
            if (Spent) return false;
            Tries++;

            var near = new List<V3>();
            foreach (var node in nodes) if (CanJoin(foot, node)) near.Add(node);
            near.Sort((a, b) => Flat(foot, a).CompareTo(Flat(foot, b)));
            Nodes = near.Count;

            int looks = 0;
            double best = MostM;
            V3 from = foot;
            List<V3> way = null;
            for (int i = 0; i < near.Count && looks < MostLooks - JoinLooks && Walkable < MostPaths; i++)
            {
                looks++;
                if (!walkable(near[i])) continue;
                Walkable++;
                var points = path(near[i]);
                if (points == null || points.Count == 0) continue;
                double length = Flat(foot, near[i]) + Length(near[i], points);
                if (length >= best) continue;
                best = length;
                from = near[i];
                way = points;
            }
            if (way == null) return false;

            // The last point is the goal: that is the enemy, which moves.
            V3 to = from;
            for (int i = way.Count - 2; i >= 0 && looks < MostLooks; i--)
            {
                if (!CanJoin(foot, way[i])) continue;
                looks++;
                if (walkable(way[i])) { to = way[i]; break; }
            }

            Target = to;
            WalkM = Flat(foot, to);
            PathM = best;
            Picks++;
            looked = null;
            until = now + SpareS + WalkM / SlowestMps;
            return true;
        }

        /// Call it once a step while there is a target. Arriving and failing both end it.
        public Step Update(V3 foot, double now)
        {
            if (Target == null) return Step.None;
            V3 to = Target.Value;
            if (Flat(foot, to) <= ArrivedM && Math.Abs(to.Y - foot.Y) <= LevelM)
            {
                Target = null;
                return Step.Arrived;
            }
            if (now <= until) return Step.Going;
            Fail();
            return Step.Failed;
        }

        /// It made no ground towards the target: that point isn't tried again on this walk.
        public void Fail()
        {
            if (Target == null) return;
            failed.Add(Target.Value);
            Target = null;
        }

        /// Whether to check the ground to the path's next point now. Only a walk that has met a wall does.
        public bool Look(V3 next, double now)
        {
            if (Picks == 0 || Spent || now < nextLook) return false;
            if (looked != null && Apart(looked.Value, next) <= LookMovedM) return false;
            looked = next;
            nextLook = now + LookEveryS;
            return true;
        }

        public void Reset()
        {
            Target = null;
            looked = null;
            failed.Clear();
            Picks = Tries = Nodes = Walkable = 0;
            WalkM = PathM = until = nextLook = 0;
        }

        bool CanJoin(V3 foot, V3 at)
        {
            double flat = Flat(foot, at);
            if (flat <= UnderfootM || flat > RangeM || Math.Abs(at.Y - foot.Y) > LevelM) return false;
            foreach (var old in failed) if (Apart(old, at) <= SameM) return false;
            return true;
        }

        static double Length(V3 from, List<V3> points)
        {
            double sum = 0;
            foreach (var at in points)
            {
                sum += Apart(from, at);
                from = at;
            }
            return sum;
        }

        static double Flat(V3 a, V3 b)
        {
            double x = b.X - a.X, z = b.Z - a.Z;
            return Math.Sqrt(x * x + z * z);
        }

        static double Apart(V3 a, V3 b)
        {
            double x = b.X - a.X, y = b.Y - a.Y, z = b.Z - a.Z;
            return Math.Sqrt(x * x + y * y + z * z);
        }
    }
}
