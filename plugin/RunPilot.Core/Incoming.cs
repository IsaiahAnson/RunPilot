namespace RunPilot.Core
{
    /// <summary>Whether something in flight is about to reach the survivor, and whether a jump would have been possible
    /// then (issue 148). The rules are the closed evasion experiment's, so its rounds and a round that only watches
    /// can be held against each other. Nothing here asks for the jump.</summary>
    public static class Incoming
    {
        /// <summary>The seconds before a crossing in which it is worth knowing: later is too late to leave the ground,
        /// earlier the prediction is a guess.</summary>
        public const double LeadMinS = .14, LeadMaxS = .5;

        /// <summary>The longest wait between two looks at a shot that still tells its way, and the oldest a look may be when
        /// the shot arrives to say the watch was there.</summary>
        public const double FreshS = .35;

        public static bool InTime(double lead) => lead >= LeadMinS && lead <= LeadMaxS;

        /// <summary>Seconds until the closest horizontal approach of something seen twice, dt seconds apart, or 0 when
        /// it isn't on its way to the survivor. prior and now are its offsets from the survivor, so they already hold
        /// the motion of both; travel is its own way through the world between the two looks.</summary>
        public static double Approach(V3 prior, V3 now, V3 travel, double dt)
        {
            if (!(dt > .01 && dt <= FreshS)) return 0;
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

        /// <summary>Whether something is on its way out, more than 2 m off: its pass is over, and if it turns back, that is
        /// another one. Its own way counts, as above: a survivor that outruns a shot for a moment ends no pass.</summary>
        public static bool Leaves(V3 now, V3 travel) =>
            now.X * now.X + now.Z * now.Z > 4 && now.X * travel.X + now.Z * travel.Z > 0;

        /// <summary>Whether a jump could have been asked for: in time, from the ground, away from a ledge, with nothing
        /// else on its way, no windup to run from, and long enough after the last jump.</summary>
        public static bool CanJump(double lead, bool grounded, bool edge, bool busy, Danger danger,
            double sinceJump) => InTime(lead) && grounded && !edge && !busy
                && danger == Danger.None && sinceJump >= FightMove.JumpEveryS;
    }
}
