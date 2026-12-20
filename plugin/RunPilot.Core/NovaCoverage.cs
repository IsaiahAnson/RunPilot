using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>One Nova warning. Count metre cells separately from repeated
    /// samples. Travel times use the current speed, without credit for skills.</summary>
    public sealed class NovaCoverage
    {
        readonly HashSet<(int, int, int)> seen = new HashSet<(int, int, int)>();
        readonly Dictionary<(int, int, int), double> earliest = new Dictionary<(int, int, int), double>();
        readonly HashSet<(int, int, int)> near = new HashSet<(int, int, int)>();
        readonly HashSet<(int, int, int)> far = new HashSet<(int, int, int)>();
        public int ShortCells => near.Count;
        public int TenCells => far.Count;
        public const double WalkSeconds = 1.2;
        public int Probes { get; private set; }
        public int Passing { get; private set; }
        public int Cells => seen.Count;
        public int Sheltered => earliest.Count;
        public int UnknownSpeed { get; private set; }
        public int WithinWalk => BeforeImpact(double.MaxValue);

        static (int, int, int) Cell(double x, double y, double z) =>
            ((int)Math.Floor(x), (int)Math.Floor(y), (int)Math.Floor(z));

        public void Probe(double x, double y, double z)
        {
            Probes++;
            seen.Add(Cell(x, y, z));
        }

        public void Pass(double x, double y, double z, double now, double speed, double metres)
        {
            Passing++;
            var cell = Cell(x, y, z);
            double travel = speed > 0 ? metres / speed : double.PositiveInfinity;
            if (!(speed > 0)) UnknownSpeed++;
            double arrival = travel <= WalkSeconds ? now + travel : double.PositiveInfinity;
            if (!earliest.TryGetValue(cell, out double old) || arrival < old) earliest[cell] = arrival;
            if (metres < 10) near.Add(cell); else far.Add(cell);
        }

        public int BeforeImpact(double time)
        {
            int count = 0;
            foreach (double arrival in earliest.Values)
                if (arrival <= time) count++;
            return count;
        }

        // Both sets of eight directions considered by the short-route
        // experiment, in the same frame, with no repeated 180-degree spoke.
        public static int Samples(int metres) => metres == 4 || metres == 7 || metres == 10 ? 16 : 0;
        // Visit the rings in ascending order and keep the first safe short
        // walk that fits in the mover's existing window. The original 10 m
        // search stays responsible for the fallback.
        public static bool ShortWalk(int metres, double speed) =>
            (metres == 4 || metres == 7) && speed > 0 && metres / speed <= WalkSeconds;
        public static bool Walkable(double rise, double normalY) =>
            rise >= -2.5 && rise <= 2.5 && normalY >= .7;
    }
}
