namespace RunPilot.Core
{
    /// <summary>Samples between leaving known footing and first contact. Measure actual
    /// skill states separately from the grounded input and the later drop threshold.</summary>
    public struct HuntressFlight
    {
        bool sampled;
        public V3 From, Peak, BallistaFrom, BallistaLast;
        public V3? Aim;
        public double? BallistaAt, BlinkAt;
        public bool Tracked => BallistaAt.HasValue || BlinkAt.HasValue;

        public void Sample(LedgeFall ledge, V3 foot, double now, bool ballista, bool blink, V3? aim)
        {
            if (!sampled)
            {
                sampled = true;
                From = new V3(ledge.FromX, ledge.FromY, ledge.FromZ);
                Peak = foot;
            }
            if (foot.Y > Peak.Y) Peak = foot;
            if (blink && !BlinkAt.HasValue) BlinkAt = now - ledge.LeftAt;
            if (!ballista) return;
            if (!BallistaAt.HasValue)
            {
                BallistaAt = now - ledge.LeftAt;
                BallistaFrom = foot;
                Aim = aim;
            }
            BallistaLast = foot;
        }
    }
}
