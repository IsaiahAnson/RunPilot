namespace RunPilot.Core
{
    /// <summary>One Vagrant charge. The hit list and the damage reports are independent observations.</summary>
    public sealed class NovaSample
    {
        public double? SeenAt { get; private set; }
        public int Searches { get; private set; }
        public int Routes { get; private set; }
        public int Blasts { get; private set; }
        public int Reports { get; private set; }
        public double? Damage { get; private set; }
        bool hit;
        public bool? Hit => Blasts == 1 ? hit : (bool?)null;

        public void See(double now) { SeenAt ??= now; }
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
