namespace RunPilot.Core
{
    /// <summary>Why the walker last threw its path away. OldPath: from before a pause, or from before something
    /// else moved the body.</summary>
    public enum PathReset { None, GoalMoved, OldPath, Stuck, GaveUp, WrongFloor, Bold, Other }

    /// <summary>When the walk to a boss out of sight gets an autopilot.walk row: the first step, then every EveryS,
    /// and at once when the walker's answer has changed since the last row. autopilot.where comes every 10 s,
    /// which was too seldom to tell a climb from a hop on three walks that led nowhere.</summary>
    public sealed class WalkTrace
    {
        public const double EveryS = .5;
        bool begun, reachable, wrongFloor, bold;
        int resets;
        double jumpAt, wroteAt;

        /// <summary>Not on such a walk: the next one starts with a row.</summary>
        public void Reset() { begun = false; }

        /// <summary>Once a step. True: write the row now. pathResets counts the paths thrown away, and jumpAt is
        /// the time of the walker's last jump.</summary>
        public bool Due(double now, bool reachable, bool wrongFloor, bool bold, int pathResets, double jumpAt)
        {
            if (begun && now - wroteAt < EveryS && reachable == this.reachable && wrongFloor == this.wrongFloor &&
                bold == this.bold && pathResets == resets && jumpAt == this.jumpAt) return false;
            begun = true;
            wroteAt = now;
            this.reachable = reachable;
            this.wrongFloor = wrongFloor;
            this.bold = bold;
            resets = pathResets;
            this.jumpAt = jumpAt;
            return true;
        }
    }
}
