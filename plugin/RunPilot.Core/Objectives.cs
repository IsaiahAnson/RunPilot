namespace RunPilot.Core
{
    public static class Objectives
    {
        public static bool PreferBoss(bool charging, bool visible, double nearest, double hp, bool retreat)
        {
            return charging && visible && !retreat && nearest > (hp < 0.6 ? 10 : 5);
        }

        // This selects aim only. Keep moving away from the nearest pursuer.
        public static bool RecoveryTarget(bool recovering, bool visible, double nearest, Danger danger, bool canAnswer) =>
            recovering && visible && nearest > 10 && danger == Danger.None && canAnswer;

        public static bool WalkToZone(in WorldView v)
        {
            // Already charging here. A path to the center can leave the sphere for hundreds of metres.
            return !v.inZone || v.zoneFrac > 1;
        }

        // Keep the HoldZone goal. Under fire, use the local fight mover inside the
        // sphere instead of standing still or taking a long route to its center.
        public static bool EvadeInZone(in WorldView v)
        {
            return v.tpState == TpState.Charging && !WalkToZone(v) && v.enemiesInRange > 0;
        }

        public static bool Prepare(in WorldView v, bool inReach = false)
        {
            return v.loot == LootMode.Full && v.tpState == TpState.Idle &&
                (inReach || (v.tpDist > 0 && v.tpDist <= AutopilotPolicy.StartRangeM)) &&
                v.stageSeconds < AutopilotPolicy.ReadyS &&
                (v.hpFrac < 0.65 || (v.noGear && v.level < AutopilotPolicy.ReadyLevel));
        }
    }

    public enum SearchPoint { None, LastSight, Center }

    /// <summary>When a full meter is waiting for an unseen boss, try a short walk to
    /// the last known vantage point, alternating with the center. Never track through walls.</summary>
    public sealed class BossSearch
    {
        public const float LocalM = 60, DistantM = 100;

        // Consider distant targets only from inside a full zone. The game
        // search still filters by line of sight before squad membership.
        public static bool LookFar(double charge, bool alive, bool inside, bool melee) =>
            charge >= 1 && alive && inside && !melee;

        public static bool InRange(double distance, bool lookingFar, bool squadMember) =>
            distance <= LocalM || (lookingFar && squadMember && distance <= DistantM);

        double missingSince = -1;
        const double WaitS = 5, WalkS = 8;

        public SearchPoint Note(double now, double charge, bool bossAlive, bool visible, bool hasVantage)
        {
            if (!(charge >= 1) || !bossAlive || visible)
            {
                missingSince = -1;
                return SearchPoint.None;
            }
            if (missingSince < 0) missingSince = now;
            double elapsed = now - missingSince;
            if (elapsed % (WaitS + WalkS) < WaitS) return SearchPoint.None;
            bool first = (int)(elapsed / (WaitS + WalkS)) % 2 == 0;
            return first && hasVantage ? SearchPoint.LastSight : SearchPoint.Center;
        }
    }

    /// <summary>Leave time for a paid chest to open, then prefer a short fetch while firing.
    /// The deadline is absolute. Changing goals or losing the path never extends it.</summary>
    public sealed class Reward
    {
        double paidAt;
        public bool Pending { get; private set; }
        public string Expected { get; private set; }
        public void Paid(double now, string expected = null)
        {
            paidAt = now;
            Expected = expected;
            Pending = true;
        }
        public bool Accepts(string item) => Pending && (string.IsNullOrEmpty(Expected) || Expected == item);
        public void Close() { Pending = false; }
        public double Age(double now) { return now - paidAt; }
        public bool Expired(double now) { return Pending && Age(now) >= 14; }

        public void Update(ref WorldView v, double now)
        {
            v.waitForDrop = v.preferDrop = false;
            if (!Pending || Expired(now) || v.loot == LootMode.None || !AutopilotPolicy.ChestsCount(v.tpState)) return;
            // At half health with no threat, waiting for the drop is safer than
            // sprinting off a ledge and having to climb back (snowyforest).
            if (v.enemiesInRange > 0 && (v.hpFrac < 0.60 || v.nearestEnemyDist <= 6)) return;
            v.preferDrop = v.pickupDist > 0 && v.pickupDist <= 40;
            v.waitForDrop = v.pickupDist <= 0 && Age(now) < 4;
        }
    }
}
