using System;

namespace RunPilot.Core
{
    public enum BallistaDecision { Clear, Moving, Turning, Drop }

    public static class BallistaLanding
    {
        // The stationary Wetland casts moved 10.5 m horizontally before contact.
        // Check a small area behind the view, independent of the strafe vector.
        static bool Supported(V3 back, Func<V3, bool> ground)
        {
            V3 Point(double metres, double side = 0) =>
                new V3(back.X * metres - back.Z * side, 0, back.Z * metres + back.X * side);
            return ground(Point(10.5)) && ground(Point(9)) && ground(Point(12))
                && ground(Point(10.5, 1.5)) && ground(Point(10.5, -1.5));
        }

        static V3 Back(V3 v)
        {
            double length = Math.Sqrt(v.X * v.X + v.Z * v.Z);
            return length >= .01 ? new V3(-v.X / length, 0, -v.Z / length) : default;
        }

        public static BallistaDecision Check(bool grounded, bool movingSkill, V3 aim, V3 target, Func<V3, bool> ground)
        {
            if (!grounded || movingSkill) return BallistaDecision.Moving;
            V3 current = Back(aim), intended = Back(target);
            // The camera can still be catching up to a new target. Defer turns
            // over 15 degrees and check both ends of a smaller turn.
            if (!(current.X * intended.X + current.Z * intended.Z >= .966)) return BallistaDecision.Turning;
            return Supported(current, ground) && Supported(intended, ground)
                ? BallistaDecision.Clear : BallistaDecision.Drop;
        }
    }
}
