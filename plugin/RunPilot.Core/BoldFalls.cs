using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>How often a bold jump toward a goal fell short, per goal. Goals within about 10 m of each other
    /// count as one. The count stays while the walker goes elsewhere in between: reset on every new goal, a fall
    /// toward the teleporter, a fight, and a fall again could repeat for ever (the round 2 ledge loop).</summary>
    public sealed class BoldFalls
    {
        public const int MaxFalls = 2;
        const double CellM = 20;
        readonly Dictionary<string, int> falls = new Dictionary<string, int>();

        static string Key(double x, double y, double z)
        {
            return Math.Round(x / CellM) + "," + Math.Round(y / CellM) + "," + Math.Round(z / CellM);
        }

        /// <summary>Whether a bold plan toward this goal may still be tried.</summary>
        public bool Allowed(double x, double y, double z)
        {
            int n;
            return !falls.TryGetValue(Key(x, y, z), out n) || n < MaxFalls;
        }

        public void Fell(double x, double y, double z)
        {
            string k = Key(x, y, z);
            int n;
            falls.TryGetValue(k, out n);
            falls[k] = n + 1;
        }

        /// <summary>A new stage: every goal starts over.</summary>
        public void Clear() { falls.Clear(); }
    }
}
