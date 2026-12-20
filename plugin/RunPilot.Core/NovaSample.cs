namespace RunPilot.Core
{
    /// <summary>Only return pistol fire on a visible, exposed retreat. Budget
    /// the entire windup plus four metres even on a late sighting.</summary>
    public struct NovaPistol
    {
        public bool Primary, Sprint, Outward, Exposed, OtherWarning, Edge, Evading;
        public double Distance, Radius, Duration, SprintSpeed;

        public bool CanFire => Primary && Sprint && Outward && Exposed && !OtherWarning && !Edge && !Evading &&
            Distance > 0 && Duration > 0 && SprintSpeed > 0 && Radius < double.PositiveInfinity &&
            Distance + Duration * SprintSpeed + 4 < Radius;
    }

    /// <summary>One Vagrant charge. The hit list and the damage reports are independent observations.</summary>
    public sealed class NovaSample
    {
        public double? SeenAt { get; private set; }
        public int Searches { get; private set; }
        public int Routes { get; private set; }
        public int Blasts { get; private set; }
        public int Reports { get; private set; }
        public double? Damage { get; private set; }
        public bool PrimaryRequested { get; private set; }
        public int OutgoingReports { get; private set; }
        public double OutgoingDamage { get; private set; }
        bool hit;
        public bool? Hit => Blasts == 1 ? hit : (bool?)null;

        public void See(double now) { SeenAt ??= now; }
        // Only the adapter knows which charge owns a target. A held button and a
        // positive damage report are independent, including shots already in flight.
        public void RequestPrimary()
        {
            if (SeenAt.HasValue) PrimaryRequested = true;
        }

        public void Outgoing(double damage)
        {
            if (!SeenAt.HasValue || !(damage > 0) || double.IsInfinity(damage)) return;
            OutgoingReports++;
            OutgoingDamage += damage;
        }

        public void Search(bool found)
        {
            Searches++;
            if (found) Routes++;
        }

        public void Blast(bool playerListed)
        {
            Blasts++;
            hit = playerListed;
        }

        public void Report(double damage)
        {
            Reports++;
            Damage = (Damage ?? 0) + damage;
        }
    }
}
