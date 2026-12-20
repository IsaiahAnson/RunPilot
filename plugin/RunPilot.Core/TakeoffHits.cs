using System;

namespace RunPilot.Core
{
    /// <summary>Damage reports just before leaving the ground. A reported force
    /// is a clue only. The game can apply a separate impulse or ignore a force.</summary>
    public sealed class TakeoffHits
    {
        public struct Hit
        {
            public double At, Damage;
            public string Attacker;
            public V3 Force;
        }

        readonly Hit[] recent = new Hit[16];
        int count, next;
        public void Clear() { count = next = 0; }

        static bool Finite(double n) => !double.IsNaN(n) && !double.IsInfinity(n);

        public void Note(double now, string attacker, double damage, V3 force)
        {
            if (!Finite(now) || !Finite(damage) || !Finite(force.X) || !Finite(force.Y) || !Finite(force.Z)) return;
            recent[next] = new Hit { At = now, Attacker = attacker, Damage = damage, Force = force };
            next = (next + 1) % recent.Length;
            if (count < recent.Length) count++;
        }

        // Newest first. Prefer upward force, retaining the latest report for ties
        // and when none of the hits have a positive vertical component.
        public Hit? At(double departure)
        {
            Hit? best = null;
            for (int i = 1; i <= count; i++)
            {
                var hit = recent[(next + recent.Length - i) % recent.Length];
                double age = departure - hit.At;
                if (age >= 0 && age <= .25 && (!best.HasValue || hit.Force.Y > Math.Max(0, best.Value.Force.Y)))
                    best = hit;
            }
            return best;
        }
    }
}
