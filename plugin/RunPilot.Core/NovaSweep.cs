namespace RunPilot.Core
{
    /// <summary>Look between the previous directions after a miss. Each attempt keeps all eight
    /// distinct directions on the original 10 m ring. Alternate attempts cost 24 and 32 probes.</summary>
    public sealed class NovaSweep
    {
        public bool Offset { get; private set; }

        public void Finish(bool found) => Offset = !found && !Offset;
        public void Reset() => Offset = false;

        public int Count(int metres) => Offset && metres == 10 ? 16 : 8;

        public float Angle(int index, int metres)
        {
            if (Offset && (metres != 10 || index >= 8))
            {
                int i = index % 8;
                return (i / 2 * 45 + 22.5f) * (i % 2 == 0 ? -1 : 1);
            }
            return ((index + 1) / 2) * (index % 2 == 0 ? 45 : -45);
        }

        // A zone rejoin can arrive the moment the rock hides the boss. Never extend the old deadline.
        public static bool FinishRoute(bool sameBody, bool hasRoute, Danger planned, double secondsLeft) =>
            sameBody && hasRoute && planned == Danger.Nova && secondsLeft > 0;

        // Reject a cliff or the roof of a rock even when the flat endpoint looked sheltered.
        public static bool Walkable(float heightChange, float normalY) =>
            heightChange >= -2.5f && heightChange <= 2.5f && normalY >= .7f;
    }
}
