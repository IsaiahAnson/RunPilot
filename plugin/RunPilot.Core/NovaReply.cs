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

        // Require an actual classified equipped skill, never a preferred spacing or an AI range hint.
        public static bool MercenaryMelee(string body, AttackRange primary) =>
            body == "MercBody" && primary == AttackRange.Melee;

        static bool Ranged(AttackRange range) => range == AttackRange.Ranged || range == AttackRange.Long;

        public double SprintReach => SprintSpeed * Duration;

        public NovaSlot Choose() => Choose(out _);

        // Report the first failed eligibility check without repeating the decision in the adapter.
        public NovaSlot Choose(out string reason)
        {
            if (Danger != Danger.Nova || !Visible || !Retreat) reason = "not visible retreat";
            else if (Cover) reason = "cover";
            else if (Edge) reason = "ledge";
            else if (OtherWarning) reason = "another warning";
            else if (!SearchFailed) reason = "search pending";
            else if (!Outward) reason = "not moving away";
            else if (Evasive) reason = "evasion";
            else if (!(Distance > 0 && Duration > 0 && SprintSpeed > 0 && Radius < double.PositiveInfinity))
                reason = "missing escape estimate";
            // Allow another four metres for the body, a moving origin and uncertainty in the sample.
            else if (!(Distance + SprintReach + 4 < Radius)) reason = "sprint escape";
            else
            {
                reason = "attack";
                if (Pistol || (Sword && Contact >= 0 && Contact <= 3)) return NovaSlot.Primary;
                if (Sword && SecondaryReady && Ranged(Secondary)) return NovaSlot.Secondary;
                if (Sword && SpecialReady && Ranged(Special)) return NovaSlot.Special;
                if (!Sword) reason = "unsupported primary";
                else if (!Contact.HasValue) reason = "no melee measurement";
                else if (!Ranged(Secondary) && !Ranged(Special)) reason = "no ranged skill";
                else reason = "ranged skill unavailable";
            }
            return NovaSlot.None;
        }
    }
}
