namespace RunPilot.Core
{
    /// <summary>What the walker does at a jump link. Some links ask for more than the body's jump: on Aphelian
    /// Sanctuary one gap is 11.6 m, and Commando's sprint jump covers about 10. The utility skill in the air
    /// carries it across, so the walker waits at the edge for that skill rather than jump short. In round 5 of
    /// the two-stage run it jumped that gap twice with the skill on cooldown and fell to the level below.</summary>
    /// <summary>When the walker may step off a ledge. With no path it walks the straight line and turns back at
    /// every cliff edge, which is right far from the goal (round 2 walked off the same ledge 25 times) and wrong
    /// on a ledge just above it: in round 23 it paced 33 m over the charged teleporter for 16 minutes.</summary>
    public static class DropDown
    {
        // The Golem Plains shelf is 26 to 33 m above the lower road. Only consider a long
        // teleporter walk, after normal routing failed. The usual nearby drop rule is separate.
        public const double MaxLandingDropM = 36;
        public static bool CheckLanding(bool idleTeleporter, bool grounded, double health, double levelDist,
            double secondsWithoutPath, double speed) => idleTeleporter && grounded && health >= .9 && levelDist > WithinM
                && secondsWithoutPath >= AfterS && speed > 0 && speed <= 12;

        public static bool Landing(double dropM, double normalY, double heightSpreadM, double? pathM)
            => dropM >= MinM && dropM <= MaxLandingDropM && normalY >= .8 && heightSpreadM <= 3
                && pathM > 0 && pathM < double.PositiveInfinity;

        /// <summary>The goal stays where it is (falls are counted per place, so a moving one would get a new
        /// count each time), it is at least MinM lower, no further than WithinM on the level, and the path
        /// finder has had AfterS seconds to find a way.</summary>
        public const double MinM = 4, WithinM = 80, AfterS = 5;

        public static bool Allowed(bool fixedGoal, double goalHeightGap, double levelDist, double unreachableS)
        {
            return Awaited(fixedGoal, goalHeightGap, levelDist) && unreachableS >= AfterS;
        }

        /// <summary>The place is one it may step down to once the time is up. Standing at the ledge until then
        /// is waiting, not being stuck: the walker doesn't give up while this holds and no path is found.</summary>
        public static bool Awaited(bool fixedGoal, double goalHeightGap, double levelDist)
        {
            return fixedGoal && goalHeightGap <= -MinM && levelDist <= WithinM;
        }
    }

    public static class JumpLink
    {
        /// <summary>A link needs the boost when it asks for this much more than the body's jump speed.</summary>
        public const double BoostOver = 1.05;

        /// <summary>The longest it stands at the edge for the utility skill.</summary>
        public const double MaxWaitS = 6;

        public static bool NeedsBoost(double wantedJumpSpeed, double jumpPower)
        {
            return wantedJumpSpeed > 0 && wantedJumpSpeed > jumpPower * BoostOver;
        }

        /// <summary>True while it should stand and wait instead of jumping.</summary>
        public static bool Wait(bool needsBoost, bool hasUtility, bool utilityReady, double waitedS)
        {
            return needsBoost && hasUtility && !utilityReady && waitedS < MaxWaitS;
        }
    }
}
