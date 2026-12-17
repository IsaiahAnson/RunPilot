namespace RunPilot.Core
{
    public enum NovaSlot { None, Primary, Secondary, Special }

    /// <summary>Only replace a sprint toward open ground. Never change the retreat vector.
    /// Use a full windup even on a late sighting, so a possible escape keeps priority.</summary>
    public struct NovaReply
    {
        public Danger Danger;
        public bool Visible, Retreat, Outward, Evasive, Cover, Edge, SearchFailed, OtherWarning;
        public bool Pistol, Sword, SecondaryReady, SpecialReady;
        public AttackRange Secondary, Special;
        public double Distance, SprintSpeed, Radius, Duration;
        public double? Contact;

        static bool Ranged(AttackRange range) => range == AttackRange.Ranged || range == AttackRange.Long;

        public double SprintReach => SprintSpeed * Duration;

        public NovaSlot Choose()
        {
            if (Danger != Danger.Nova || !Visible || !Retreat
                || !Outward || Evasive || Cover || Edge || !SearchFailed || OtherWarning)
                return NovaSlot.None;
            // Allow another four metres for the body, a moving origin and uncertainty in the sample.
            if (!(Distance > 0 && Duration > 0 && SprintSpeed > 0 && Radius < double.PositiveInfinity &&
                  Distance + SprintReach + 4 < Radius)) return NovaSlot.None;
            if (Pistol || (Sword && Contact >= 0 && Contact <= 3)) return NovaSlot.Primary;
            if (Sword && SecondaryReady && Ranged(Secondary)) return NovaSlot.Secondary;
            if (Sword && SpecialReady && Ranged(Special)) return NovaSlot.Special;
            return NovaSlot.None;
        }
    }
}
