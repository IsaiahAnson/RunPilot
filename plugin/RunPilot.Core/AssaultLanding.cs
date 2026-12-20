using System;

namespace RunPilot.Core
{
    public enum AssaultDecision { Clear, Turning, Gap, Rise, Drop }

    public static class AssaultLanding
    {
        // Focused Assault moved more than 35 m on Distant Roost. Stopping
        // the walk probe at a wall left the ground beyond it unexamined.
        // Offsets are horizontal. A missing or steep floor returns null.
        public static AssaultDecision Check(V3 aim, V3 target, Func<V3, double?> height)
        {
            V3 Flat(V3 v)
            {
                double length = Math.Sqrt(v.X * v.X + v.Z * v.Z);
                return length >= .01 ? new V3(v.X / length, 0, v.Z / length) : default;
            }
            V3 current = Flat(aim), intended = Flat(target);
            double dot = current.X * intended.X + current.Z * intended.Z;
            if (!(dot >= .966)) return AssaultDecision.Turning;
            var result = CheckPath(current, height);
            // At 44 m these bearings are within 0.63 m of each other.
            return result != AssaultDecision.Clear || dot >= .9999
                ? result : CheckPath(intended, height);
        }

        static AssaultDecision CheckPath(V3 forward, Func<V3, double?> height)
        {
            for (int lane = 0; lane < 3; lane++)
            {
                double side = lane == 0 ? 0 : lane == 1 ? 1.5 : -1.5;
                double previous = 0;
                for (int d = 2; d <= 44; d += 2)
                {
                    var offset = new V3(d * forward.X - side * forward.Z, 0, d * forward.Z + side * forward.X);
                    double? y = height(offset);
                    if (!y.HasValue || double.IsNaN(y.Value) || double.IsInfinity(y.Value)) return AssaultDecision.Gap;
                    if (y > FightMove.EdgeDropM || y - previous > FightMove.EdgeDropM) return AssaultDecision.Rise;
                    if (y < -FightMove.EdgeDropM || previous - y > FightMove.EdgeDropM) return AssaultDecision.Drop;
                    previous = y.Value;
                }
            }
            return AssaultDecision.Clear;
        }
    }
}
