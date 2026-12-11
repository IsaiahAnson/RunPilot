using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>What the autopilot is doing, in the design's priority order (section 9.10). Wait sends no input.</summary>
    public enum Goal { Wait, Retreat, Fight, Pickup, Loot, SaveUp, GoToTeleporter, StartTeleporter, HoldZone, Leave, Wander }

    public enum TpState { Unknown, Idle, Charging, Charged, Finished }

    /// <summary>What the autopilot sees this tick. A distance of 0 means there is none.</summary>
    public struct WorldView
    {
        public bool noBody;
        public double hpFrac;
        public int enemiesInRange;
        public double nearestEnemyDist, affordableChestDist, pickupDist, tpDist;
        public TpState tpState;
        public bool inZone;
        public double money;
        /// <summary>The character's level, 1 at the start of a run.</summary>
        public double level;
        /// <summary>Game seconds since this stage started.</summary>
        public double stageSeconds;
        /// <summary>The goal it is on now is Loot.</summary>
        public bool looting;
        /// <summary>How far the closed chest is that it would buy next and can't pay for yet (SaveUpChest.Pick).</summary>
        public double saveUpChestDist;
        /// <summary>The goal it is on now is SaveUp.</summary>
        public bool saving;
    }

    public static class AutopilotPolicy
    {
        /// <summary>Below this health, with an enemy in range, the autopilot backs off.</summary>
        public const double RetreatHp = 0.3;

        /// <summary>Within this many metres of an idle teleporter the autopilot starts it.</summary>
        public const double StartRangeM = 3;

        /// <summary>This long into a stage the autopilot stops crossing the map for chests: with an idle
        /// teleporter to go to, only a chest within NearLootM is still bought. In round 4 of the two-stage run
        /// it chased chests for 20 minutes and never went to the teleporter.</summary>
        public const double LootBudgetS = 300, NearLootM = 30;

        /// <summary>A chest it is already on its way to is kept up to here, so the goal doesn't flip at NearLootM.</summary>
        public const double KeepLootM = 45;

        /// <summary>Inside the budget a chest is worth this much more walking than the teleporter is away. In
        /// rounds 6 and 8 it stood 50 m from the teleporter and walked 350 m back to the spawn for a chest.</summary>
        public const double DetourM = 100, KeepDetourM = 15;

        /// <summary>The first two minutes of a stage it loots freely. With the detour rule from the first second it
        /// reached the first boss 73 s in with one item and died (rounds 13 and 15).</summary>
        public const double FreeLootS = 120;

        /// <summary>Below ReadyLevel, and for the first ReadyS of a stage at most, it doesn't start the teleporter
        /// while a chest it would buy is still closed for want of money: it waits by the chest and fights what
        /// comes. Seven rounds started the stage 1 boss by 83 s, at level 1 with one chest bought: the fight took
        /// 31 to 36 s and cost 115 to 189 of 110 health, and three died. The 14 rounds that started it after 136 s
        /// (level 2 or 3, three chests) fought 13 to 26 s and kept at least 49% (issue 44). Without the level
        /// it also waited on stage 2, at level 4 or 5, and that stage took twice as long (rounds 33 and 34).</summary>
        public const double ReadyS = 150, ReadyLevel = 3;

        public static Goal Choose(in WorldView v)
        {
            if (v.noBody) return Goal.Wait;
            bool enemies = v.enemiesInRange > 0;
            if (enemies && v.hpFrac < RetreatHp) return Goal.Retreat;
            // While the teleporter charges, only standing in its zone moves the run on.
            if (v.tpState == TpState.Charging) return !v.inZone ? Goal.HoldZone : enemies ? Goal.Fight : Goal.HoldZone;
            if (enemies) return Goal.Fight;
            if (v.pickupDist > 0) return Goal.Pickup;
            if (v.tpState == TpState.Charged) return Goal.Leave;
            bool teleporterWaits = v.tpState == TpState.Idle && v.tpDist > 0;
            if (v.affordableChestDist > 0 && (!teleporterWaits || WorthTheWalk(v, v.affordableChestDist, v.looting))) return Goal.Loot;
            // Not ready for the boss yet: the money for the next chest comes from what it fights by that chest.
            if (teleporterWaits && v.saveUpChestDist > 0 && v.level < ReadyLevel && v.stageSeconds < ReadyS && WorthTheWalk(v, v.saveUpChestDist, v.saving)) return Goal.SaveUp;
            if (teleporterWaits) return v.tpDist <= StartRangeM ? Goal.StartTeleporter : Goal.GoToTeleporter;
            return Goal.Wander;
        }

        /// <summary>With an idle teleporter to go to, is a chest this far off still worth walking to? onIt: it is
        /// already on its way there, which keeps it a little past each line so the goal doesn't flip.</summary>
        static bool WorthTheWalk(in WorldView v, double chestDist, bool onIt)
        {
            bool near = chestDist <= (onIt ? KeepLootM : NearLootM);
            bool early = v.stageSeconds < FreeLootS;
            bool onTheWay = v.stageSeconds < LootBudgetS && chestDist <= v.tpDist + DetourM + (onIt ? KeepDetourM : 0);
            return near || early || onTheWay;
        }
    }

    /// <summary>Which chest errand the autopilot is on: looting or saving up. A fight, a retreat or an item on the
    /// way interrupts the errand without ending it, so WorldView.looting and saving, which keep a chest a little
    /// past each line, survive the interruption. Saving up is interrupted by a fight almost by design.</summary>
    public sealed class ChestErrand
    {
        public bool Looting { get; private set; }
        public bool Saving { get; private set; }

        /// <summary>Tell it the goal of every tick.</summary>
        public void Note(Goal goal)
        {
            if (goal == Goal.Fight || goal == Goal.Retreat || goal == Goal.Pickup) return;
            Looting = goal == Goal.Loot;
            Saving = goal == Goal.SaveUp;
        }

        public void Reset() { Looting = Saving = false; }
    }

    /// <summary>Which closed chest the autopilot saves up for (issue 44): of the ones it can't pay for yet, the
    /// nearest that costs at most a quarter more than the cheapest. A large chest next to it is not worth
    /// twice the wait.</summary>
    public static class SaveUpChest
    {
        public const double DearerBy = 1.25;

        /// <summary>The chest it is already saving up for is kept until another is this much nearer: the distance
        /// is a straight line read four times a second, and two chests about as far would swap back and forth.</summary>
        public const double KeepM = 15;

        /// <summary>The index of the chest to wait by, or -1. costs and dists run side by side. current is the
        /// index of the chest it is saving up for now, or -1.</summary>
        public static int Pick(IReadOnlyList<double> costs, IReadOnlyList<double> dists, double money, int current = -1)
        {
            if (costs == null || dists == null || costs.Count != dists.Count) return -1;
            double cheapest = double.PositiveInfinity;
            for (int i = 0; i < costs.Count; i++)
                if (costs[i] > money && costs[i] > 0 && costs[i] < cheapest) cheapest = costs[i];
            int pick = -1;
            for (int i = 0; i < costs.Count; i++)
            {
                if (costs[i] <= money || costs[i] <= 0 || costs[i] > cheapest * DearerBy) continue;
                if (pick < 0 || dists[i] < dists[pick]) pick = i;
            }
            bool currentCounts = current >= 0 && current < costs.Count && costs[current] > money && costs[current] <= cheapest * DearerBy;
            if (currentCounts && dists[pick] >= dists[current] - KeepM) return current;
            return pick;
        }
    }

    /// <summary>Says once per window that a body hasn't moved minMove metres in windowS seconds.</summary>
    public sealed class StuckDetector
    {
        readonly double minMove, windowS;
        double ax, ay, az, at;
        bool has;

        public StuckDetector(double minMove = 1.0, double windowS = 1.5)
        {
            this.minMove = minMove;
            this.windowS = windowS;
        }

        /// <summary>Stuck windows since the body last moved on or the detector was reset.</summary>
        public int InARow { get; private set; }

        public void Reset() { has = false; InARow = 0; }

        public bool Update(double x, double y, double z, double now)
        {
            double dx = x - ax, dy = y - ay, dz = z - az;
            if (!has || dx * dx + dy * dy + dz * dz >= minMove * minMove)
            {
                has = true;
                InARow = 0;
                ax = x; ay = y; az = z; at = now;
                return false;
            }
            if (now - at < windowS) return false;
            at = now;
            ax = x; ay = y; az = z;
            InARow++;
            return true;
        }
    }

    /// <summary>How long the autopilot has been after each target, added up across interruptions, so one it walks
    /// at but never gets is dropped even when it never stands still.</summary>
    public sealed class Patience
    {
        readonly double maxS;
        readonly Dictionary<string, double> spent = new Dictionary<string, double>(StringComparer.Ordinal);
        readonly Dictionary<string, double> nearest = new Dictionary<string, double>(StringComparer.Ordinal);
        public const double CloserM = 1;

        public Patience(double maxS) { this.maxS = maxS; }

        /// <summary>Adds seconds spent on a target. True once the total passes the limit.</summary>
        public bool Spend(string id, double seconds) { return Spend(id, seconds, double.NaN); }

        /// <summary>The same, knowing how far the target is: getting at least a metre closer than ever before
        /// starts the count over, so a long walk to a far chest isn't waiting.</summary>
        public bool Spend(string id, double seconds, double dist)
        {
            if (id == null) return false;
            double total, best;
            spent.TryGetValue(id, out total);
            if (!double.IsNaN(dist))
            {
                if (!nearest.TryGetValue(id, out best) || dist <= best - CloserM)
                {
                    nearest[id] = dist;
                    total = 0;
                }
            }
            total += seconds;
            spent[id] = total;
            return total > maxS;
        }

        public void Reset(string id) { if (id != null) { spent.Remove(id); nearest.Remove(id); } }

        /// <summary>Measures a known target from here on and keeps the time spent: for coming back to it from
        /// further away, or with a different measure. The old nearest point would never be beaten in time.</summary>
        public void Rebase(string id, double dist)
        {
            if (id != null && nearest.ContainsKey(id) && !double.IsNaN(dist)) nearest[id] = dist;
        }
    }

    /// <summary>Targets the autopilot gave up on for a while, so an unreachable one isn't chosen again at once. Each
    /// new failure on the same target doubles the wait, up to ten minutes.</summary>
    public sealed class SkipList
    {
        readonly double forS;
        readonly Dictionary<string, double> until = new Dictionary<string, double>(StringComparer.Ordinal);

        public SkipList(double forS = 20) { this.forS = forS; }

        public const double MaxS = 600;
        readonly Dictionary<string, int> times = new Dictionary<string, int>(StringComparer.Ordinal);

        public void Skip(string id, double now)
        {
            if (id == null) return;
            int n;
            times.TryGetValue(id, out n);
            times[id] = n + 1;
            until[id] = now + Math.Min(MaxS, forS * Math.Pow(2, Math.Min(n, 30)));
        }

        public bool IsSkipped(string id, double now)
        {
            double end;
            if (id == null || !until.TryGetValue(id, out end)) return false;
            if (now < end) return true;
            until.Remove(id);
            return false;
        }
    }

    /// <summary>When an autopilot job is done: after seconds of game time, at a stage number, or on an event kind.
    /// With none of the three it never ends by itself.</summary>
    public sealed class UntilClock
    {
        readonly double? seconds;
        readonly int? stage;
        readonly string eventKind;
        double? start;

        public UntilClock(double? seconds, int? stage, string eventKind)
        {
            this.seconds = seconds;
            this.stage = stage;
            this.eventKind = eventKind;
        }

        public bool Done(double gameTime, int stageIndex, string lastEvent)
        {
            if (start == null) start = gameTime;
            if (seconds != null && gameTime - start.Value >= seconds.Value) return true;
            if (stage != null && stageIndex >= stage.Value) return true;
            return eventKind != null && string.Equals(eventKind, lastEvent, StringComparison.Ordinal);
        }
    }
}
