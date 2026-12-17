namespace RunPilot.Core
{
    public static class Incoming
    {
        // Two visible offsets from the survivor already include relative
        // motion. Predict closest horizontal approach, including height there.
        public static double Approach(V3 prior, V3 now, V3 travel, double dt)
        {
            if (!(dt > .01 && dt <= .35)) return 0;
            // A survivor can run toward a stationary hazard or overtake one moving
            // away. Require actual horizontal motion toward the current survivor too.
            double moved = travel.X * travel.X + travel.Z * travel.Z;
            if (!(moved >= dt * dt && moved < double.PositiveInfinity &&
                now.X * travel.X + now.Z * travel.Z < 0)) return 0;
            double x = (now.X - prior.X) / dt, z = (now.Z - prior.Z) / dt;
            double speed2 = x * x + z * z;
            if (!(speed2 >= 36)) return 0;
            double lead = -(now.X * x + now.Z * z) / speed2;
            if (!(lead > 0 && lead < 1)) return 0;
            double dx = now.X + x * lead, dz = now.Z + z * lead;
            double height = now.Y + (now.Y - prior.Y) * lead / dt;
            return dx * dx + dz * dz <= 2.25 && height >= -1.6 && height <= .7 ? lead : 0;
        }

        public static bool CanJump(double lead, bool grounded, bool edge, bool busy, Danger danger,
            double sinceJump) => lead >= .14 && lead <= .5 && grounded && !edge && !busy
                && danger == Danger.None && sinceJump >= FightMove.JumpEveryS;
    }

}
