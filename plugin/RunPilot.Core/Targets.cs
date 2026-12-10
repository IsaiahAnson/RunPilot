using System;
using System.Collections.Generic;
using System.Globalization;

namespace RunPilot.Core
{
    /// <summary>One thing in the scene that act can walk to or use.</summary>
    public struct Candidate
    {
        /// <summary>Unique in the scene, for the skip list.</summary>
        public string Id;

        /// <summary>The object's name without Unity's "(Clone)".</summary>
        public string Name;

        /// <summary>purchase, pickup, teleporter or other.</summary>
        public string Kind;

        public double Dist;

        /// <summary>A purchase the player can pay for and that is still available; true for the other kinds.</summary>
        public bool Usable;

        /// <summary>A purchase that costs money. nearest_chest wants one: free "chests" (a DLC plant) drop no item.</summary>
        public bool Paid;
    }

    /// <summary>Resolves an act target's name (PROTOCOL 4.1): nearest_chest, nearest_pickup, teleporter, or an
    /// object's name.</summary>
    public static class Targets
    {
        public const double NearM = 50;
        const int ListMax = 10;

        public static Candidate? Pick(string target, IList<Candidate> all, out string why)
        {
            why = null;
            Candidate? best = null;
            foreach (var c in all)
            {
                if (!Fits(target, c)) continue;
                if (best == null || c.Dist < best.Value.Dist) best = c;
            }
            if (best != null) return best;

            var near = new List<Candidate>();
            foreach (var c in all) if (c.Dist <= NearM) near.Add(c);
            near.Sort((a, b) => a.Dist.CompareTo(b.Dist));
            var names = new List<string>();
            foreach (var c in near)
            {
                if (names.Count == ListMax) break;
                names.Add(c.Name + " (" + Math.Round(c.Dist).ToString(CultureInfo.InvariantCulture) + " m)");
            }
            why = "no target " + target + " to use here; within " + NearM.ToString(CultureInfo.InvariantCulture) + " m: "
                + (names.Count == 0 ? "nothing" : string.Join(", ", names));
            return null;
        }

        static bool Fits(string target, Candidate c)
        {
            switch (target)
            {
                case "nearest_chest":
                    return c.Kind == "purchase" && c.Usable && c.Paid && c.Name != null && c.Name.IndexOf("Chest", StringComparison.OrdinalIgnoreCase) >= 0;
                case "nearest_pickup": return c.Kind == "pickup";
                case "teleporter": return c.Kind == "teleporter";
                default: return string.Equals(c.Name, target, StringComparison.OrdinalIgnoreCase);
            }
        }
    }
}
