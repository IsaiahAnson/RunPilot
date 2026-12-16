namespace RunPilot.Core
{
    // The camera and player can keep moving between selecting a shop face
    // and the game's next input tick. Only tap after a continuous hold.
    public sealed class ShopFocus
    {
        string target;
        double since;

        public bool Ready(string id, double now)
        {
            if (id != target || now < since) { target = id; since = now; }
            return id != null && now - since >= .20;
        }
    }

    // The game clears a sold terminal before the purchase callback. Hold one
    // visible offer for less than the interval between interact button taps.
    public sealed class ShopReceipt
    {
        int terminal;
        double at;
        string offer;

        public void Remember(int id, string item, double now)
        {
            terminal = id;
            offer = item;
            at = now;
        }

        public string Paid(int id, bool player, double now)
        {
            if (!player || terminal != id) return null;
            string item = now >= at && now - at <= .75 ? offer : null;
            offer = null;
            return item;
        }
    }

    public static class Objectives
    {
        public static bool ItemOffer(in Candidate offer, LootMode loot) =>
            offer.Kind == "purchase" && offer.Paid && (offer.Name?.IndexOf("Chest", System.StringComparison.OrdinalIgnoreCase) >= 0 ||
                (loot == LootMode.Full && offer.Name == "MultiShopTerminal"));

        // Only the ordinary coin-operated variants. A payment may yield nothing.
        public static bool ChanceName(string name) => name == "ShrineChance" ||
            name == "ShrineChanceSnowy Variant" || name == "ShrineChanceSandy Variant";

        public static bool ChanceOffer(in Candidate offer, LootMode loot) =>
            loot == LootMode.Full && offer.Kind == "purchase" && offer.Paid && ChanceName(offer.Name);

        public const int MaxAttempts = 4;
        public static bool SpareGold(double balance, double price, double reserve, int attempts) =>
            price > 0 && reserve >= 0 && balance >= price + reserve && attempts < MaxAttempts;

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
        double missingSince = -1;
        const double WaitS = 5, WalkS = 8;

        // The wider scan at a full meter is for visible squad members only.
        public static float Range(double charge, bool alive, float usual) =>
            charge >= 1 && alive ? System.Math.Max(usual, 100f) : usual;

        public static bool Walkable(double distance, double? path, bool bold) =>
            distance > 3 && !bold && path > 0 && path <= System.Math.Min(48, distance * 1.75 + 4);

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
        public bool Chance { get; private set; }
        public void Paid(double now, string expected = null, bool chance = false)
        {
            Chance = chance;
            paidAt = now;
            Expected = expected;
            Pending = true;
        }
        public bool Accepts(string item) => Pending && (Chance ? !string.IsNullOrEmpty(item) :
            string.IsNullOrEmpty(Expected) || Expected == item);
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
