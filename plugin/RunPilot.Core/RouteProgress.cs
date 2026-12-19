namespace RunPilot.Core
{
    public enum PickupAction { None, Refresh, Leave }

    /// <summary>One retry for a stalled pickup. Two ten-second windows fit inside
    /// ItemErrand's cumulative 45 seconds, even after a short approach.</summary>
    public sealed class PickupRoute
    {
        const double StallS = 10;
        readonly RouteProgress progress = new RouteProgress(StallS);
        string current;
        bool refreshed;
        public double? LastProgressAt { get; private set; }

        public PickupAction Note(string item, bool walking, bool fresh, double now, double seconds,
            int kind, double left, double line)
        {
            if (current != item)
            {
                current = item;
                refreshed = false;
                LastProgressAt = null;
                progress.Reset();
            }
            if (item == null || !walking || !fresh) return PickupAction.None;
            bool stalled = progress.Spend(now, seconds, kind, kind == RouteProgress.Line ? line : left, out var at);
            LastProgressAt = at;
            if (!stalled) return PickupAction.None;
            if (refreshed) return PickupAction.Leave;
            refreshed = true;
            return PickupAction.Refresh;
        }
    }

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
        readonly double?[] advancedAt = new double?[Keys.Length];
        double lastAt = double.NegativeInfinity;

        public RouteProgress(double maxS) { patience = new Patience(maxS); }

        /// <summary>One reading: seconds since the last one, which way the distance was read, metres left. True
        /// once a way of reading has gone the limit without getting a metre closer; the counts then start over.</summary>
        public bool Spend(double now, double seconds, int kind, double left)
            => Spend(now, seconds, kind, left, out _);

        // Capture the last real gain on this measure before a stall resets the clocks.
        internal bool Spend(double now, double seconds, int kind, double left, out double? at)
        {
            if (kind < 0 || kind >= Keys.Length) kind = Line;
            if (now - lastAt > GapS)
            {
                patience.Rebase(Keys[kind], left);
                for (int i = 0; i < Keys.Length; i++) if (i != kind) Forget(i);
            }
            lastAt = now;
            bool stalled = patience.Spend(Keys[kind], seconds, left, out bool advanced);
            if (advanced) advancedAt[kind] = now;
            at = advancedAt[kind];
            if (!stalled) return false;
            Reset();
            return true;
        }

        void Forget(int kind)
        {
            patience.Reset(Keys[kind]);
            advancedAt[kind] = null;
        }

        public void Reset()
        {
            for (int i = 0; i < Keys.Length; i++) Forget(i);
            lastAt = double.NegativeInfinity;
        }
    }
}
