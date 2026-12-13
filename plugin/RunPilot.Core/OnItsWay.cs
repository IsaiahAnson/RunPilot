namespace RunPilot.Core
{
    /// <summary>Something that was asked for and can't be called back, such as the game's lobby: it is on its way until it
    /// is there or its time is up. What comes after that is another one.</summary>
    public sealed class OnItsWay
    {
        readonly long limitMs;
        long askedAt = -1;

        public OnItsWay(double limitS) { limitMs = (long)(limitS * 1000); }

        public void Asked(long nowMs) { askedAt = nowMs; }

        public bool Still(long nowMs, bool there)
        {
            if (there || nowMs - askedAt > limitMs) askedAt = -1;
            return askedAt >= 0;
        }
    }
}
