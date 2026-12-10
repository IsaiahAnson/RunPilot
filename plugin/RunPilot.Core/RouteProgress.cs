namespace RunPilot.Core
{
    /// <summary>Says when a long walk hasn't come closer for a while. The distance left is read in one of three
    /// ways (the straight line when there is no path, the careful route, the bold route), and they differ in
    /// length, so each has its own nearest point and its own count: a switch between them is neither a step back
    /// nor a step forward. When the walk resumes after something else, the reading it resumes with starts from
    /// where the body is now, with the time it had spent kept.</summary>
    public sealed class RouteProgress
    {
        public const int Line = 0, Careful = 1, Bold = 2;

        /// <summary>This long without a reading is "something else happened in between".</summary>
        public const double GapS = 1.5;

        static readonly string[] Keys = { "line", "careful", "bold" };
        readonly Patience patience;
        double lastAt = double.NegativeInfinity;

        public RouteProgress(double maxS) { patience = new Patience(maxS); }

        /// <summary>One reading: seconds since the last one, which way the distance was read, metres left. True
        /// once a way of reading has gone the limit without getting a metre closer; the counts then start over.</summary>
        public bool Spend(double now, double seconds, int kind, double left)
        {
            if (kind < 0 || kind >= Keys.Length) kind = Line;
            if (now - lastAt > GapS)
            {
                patience.Rebase(Keys[kind], left);
                for (int i = 0; i < Keys.Length; i++) if (i != kind) patience.Reset(Keys[i]);
            }
            lastAt = now;
            if (!patience.Spend(Keys[kind], seconds, left)) return false;
            Reset();
            return true;
        }

        public void Reset()
        {
            for (int i = 0; i < Keys.Length; i++) patience.Reset(Keys[i]);
            lastAt = double.NegativeInfinity;
        }
    }
}
