using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>What the autopilot is doing, in the design's priority order (section 9.10). Wait sends no input.</summary>
    public enum Goal { Wait, Retreat, Fight, Pickup, Loot, SaveUp, GoToTeleporter, StartTeleporter, HoldZone, Leave, Wander, Prepare, WaitForDrop }

    public enum TpState { Unknown, Idle, Charging, Charged, Finished }

    /// <summary>How much of a round goes into chests and dropped items (autopilot.start loot). Full is what it always
    /// did. Near takes only what lies close by or on the way and never saves up. None walks past everything.</summary>
    public enum LootMode { Full, Near, None }

    /// <summary>What the autopilot sees this tick. A distance of 0 means there is none.</summary>
    public struct WorldView
    {
        public bool noBody, recovering;
        public bool noGear, waitForDrop, preferDrop;
        public double hpFrac;
        public int enemiesInRange;
        public double nearestEnemyDist, pickupDist, tpDist;
        /// <summary>How far the chest is that it would buy now (ChestSurvey.Pick): metres of path, or the straight
        /// line when no path leads there.</summary>
        public double affordableChestDist;
        /// <summary>How many metres longer the way to the teleporter is through that chest. 0: not measured.</summary>
        public double chestDetourM;
        public bool carefulTrip, warned;
        public int bought;
        public TpState tpState;
        public bool inZone;
        /// <summary>While the teleporter charges: the distance to the middle of its zone over the zone's radius,
        /// in all three directions as the game measures it. 0: nobody measured.</summary>
        public double zoneFrac;
        /// <summary>It is on its way back to the middle of the zone (ZoneReturn).</summary>
        public bool returning;
        /// <summary>The meter is full and the teleporter waits only for its boss.</summary>
        public bool meterFull;
        public double money;
        /// <summary>The character's level, 1 at the start of a run.</summary>
        public double level;
        /// <summary>Game seconds since this stage started.</summary>
        public double stageSeconds;
        /// <summary>That chest is the one it was already going for.</summary>
        public bool looting;
        /// <summary>How far, in a straight line, the closed chest is that it would buy next and can't pay for yet
        /// (SaveUpChest.Pick).</summary>
        public double saveUpChestDist;
        /// <summary>The goal it is on now is SaveUp.</summary>
        public bool saving;
        /// <summary>What autopilot.start's loot said: how much of the round goes into chests and items.</summary>
        public LootMode loot;
    }

    /// <summary>What ends a teleporter's charge (director.set charge): the zone's own clock, or the death of the
    /// teleporter's own boss. Over 38 rounds the boss was dead after 18 s of a 90 s charge on stage 1 and after 35 s
    /// on stage 2; the rest was standing in the zone.</summary>
    public static class ChargeEnd
    {
        public const string Full = "full", AfterBoss = "after_boss";
        public static readonly string[] Modes = { Full, AfterBoss };

        /// <summary>A boss group was defeated: whether the harness fills a teleporter's zone now. onTeleporter: the
        /// group sits on the teleporter itself, which a shrine's or a stage event's group doesn't. charge: 0 to 1.</summary>
        public static bool FillsNow(string mode, bool server, bool onTeleporter, double charge)
        {
            return mode == AfterBoss && server && onTeleporter && charge < 1;
        }
    }

    /// <summary>Whether it is walking back to the middle of the charging teleporter's zone: from when it is outside
    /// the zone or past AutopilotPolicy.ZoneLeaveFrac of its radius, until it is inside ZoneBackFrac.</summary>
    public sealed class ZoneReturn
    {
        bool on;

        /// <summary>This look's reading; true while it walks back. zoneFrac 0: nobody measured.</summary>
        public bool Note(bool charging, bool inZone, double zoneFrac)
        {
            if (!charging) on = false;
            else if (!inZone || zoneFrac > AutopilotPolicy.ZoneLeaveFrac) on = true;
            else if (zoneFrac <= AutopilotPolicy.ZoneBackFrac) on = false;
            return on;
        }

        /// <summary>No way to the middle was found: it fights where it stands until it is outside or past the edge again.</summary>
        public void Drop() { on = false; }
    }

    /// <summary>Says once per time in the air that the body has dropped DropM below where it last stood: it went
    /// off a ledge. A hop or a step down a slope is not that.</summary>
    public sealed class LedgeFall
    {
        public const double DropM = 8;
        /// <summary>Where it last stood, and when it left the ground.</summary>
        public double FromX, FromY, FromZ, LeftAt;
        bool stood, inAir, told;
        double lastX, lastY, lastZ;
        public int Number { get; private set; }
        public bool InAir => inAir;
        public bool Landed { get; private set; }
        public bool Displaced { get; private set; }
        public int LastLanding { get; private set; }
        public int ActiveFall => told || Landed ? Number : 0;

        // Attribute the most recent tap in the same half-second window as "jumped".
        public static string JumpSource(double now, double fight, double walk, bool link)
        {
            double at = System.Math.Max(fight, walk);
            if (at < 0 || now - at >= .5) return "none";
            if (fight == walk) return "both";
            return fight > walk ? "fight" : link ? "link" : "recovery";
        }

        /// <summary>A new stage or a new body: where the old one stood says nothing about this one.</summary>
        public void Reset()
        {
            stood = inAir = told = Landed = Displaced = false;
            LastLanding = 0;
        }

        public bool Note(bool grounded, double x, double y, double z, double now)
        {
            Landed = grounded && told;
            if (Landed) LastLanding = Number;
            if (!inAir) Displaced = false;
            if (stood && (inAir || !grounded))
            {
                // Same one-step displacement as Navigator's relocation check. A large
                // discontinuity makes this contact unsafe to count as a normal landing.
                double dx = x - lastX, dy = y - lastY, dz = z - lastZ;
                if (dx * dx + dy * dy + dz * dz > RelocationTrace.StepM * RelocationTrace.StepM) Displaced = true;
            }
            lastX = x; lastY = y; lastZ = z;
            if (grounded)
            {
                FromX = x; FromY = y; FromZ = z;
                stood = true; inAir = false; told = false;
                return false;
            }
            if (!stood) return false;
            if (!inAir) { inAir = true; LeftAt = now; }
            if (told || y > FromY - DropM) return false;
            told = true;
            Number++;
            return true;
        }
    }

    public static class AutopilotPolicy
    {
        // A combat sample can outlive the body during a stage transition.
        // Drop it immediately on loss, respawn or a live body replacement.
        public static bool SenseDue(in WorldView previous, bool alive, bool changed, double now, double next) =>
            now >= next || (alive ? previous.noBody || changed : !previous.noBody);

        /// <summary>Below this health, with an enemy in range, the autopilot backs off.</summary>
        public const double RetreatHp = 0.40;

        /// <summary>Within this many metres of an idle teleporter the autopilot starts it.</summary>
        public const double StartRangeM = 3;

        /// <summary>This long into a stage the autopilot stops crossing the map for chests: with an idle
        /// teleporter to go to, only a chest within NearLootM is still bought. In round 4 of the two-stage run
        /// it chased chests for 20 minutes and never went to the teleporter. 240 s, not 300: the teleporter
        /// charge takes about 110 s more, and a round that used all of 300 s ended past 400 s (round 63).</summary>
        public const double LootBudgetS = 240, NearLootM = 30;

        /// <summary>A chest it is already on its way to is kept up to here, so the goal doesn't flip at NearLootM.</summary>
        public const double KeepLootM = 45;

        /// <summary>Inside the budget a chest is worth the walk when the way to the teleporter through it is at
        /// most this much longer than the way straight there. In rounds 6 and 8 it stood 50 m from the teleporter
        /// and walked 350 m back to the spawn for a chest. The metres are path: measured in straight lines a
        /// chest at the spawn looked 70 m out of the way that was 990 (round 38, issue 46).</summary>
        public const double DetourM = 100, KeepDetourM = 15;

        /// <summary>A chest this far out of the way is a last resort: it waits until no other chest counts, and once
        /// FewChests were bought on the stage it is left. Three is what the stage 1 fights of issue 44 went well
        /// with; with fewer the walk is still better than a boss too early. In 38 two-stage rounds such walks came
        /// to 480 m each, and in half of them a chest on the way had just been measured.</summary>
        public const double LongDetourM = 250;
        public const int FewChests = 3;

        /// <summary>The first two minutes of a stage it loots freely. With the detour rule from the first second it
        /// reached the first boss 73 s in with one item and died (rounds 13 and 15).</summary>
        public const double FreeLootS = 120;

        /// <summary>The free time is for chests it reaches within it, at WalkMps metres a second (walks to chests
        /// in rounds 47 to 50 made 6.7 to 7.2, fights on the way included). In round 49 it set out 83 s in for a
        /// chest 407 m away and 800 m out of the way, dropped it when the two minutes ended, and then had 732 m
        /// to the chest that was on the way. A chest it is on is kept KeepFreeS longer: a fight makes it late.</summary>
        public const double WalkMps = 7, KeepFreeS = 30;

        /// <summary>Below ReadyLevel, and for the first ReadyS of a stage at most, it doesn't start the teleporter
        /// while a chest it would buy is still closed for want of money: it waits by the chest and fights what
        /// comes. Seven rounds started the stage 1 boss by 83 s, at level 1 with one chest bought: the fight took
        /// 31 to 36 s and cost 115 to 189 of 110 health, and three died. The 14 rounds that started it after 136 s
        /// (level 2 or 3, three chests) fought 13 to 26 s and kept at least 49% (issue 44). Without the level
        /// it also waited on stage 2, at level 4 or 5, and that stage took twice as long (rounds 33 and 34).</summary>
        public const double ReadyS = 150, ReadyLevel = 3;

        /// <summary>While the teleporter charges it fights only inside ZoneLeaveFrac of the zone's radius, and once
        /// it walks back to the middle it walks until it is inside ZoneBackFrac. The zone is a ball: on Aphelian
        /// Sanctuary the ground 40 m under the teleporter's plateau is at its edge. There the goal changed
        /// between Fight and HoldZone about forty times in one charge, each change dropped the 150 to 260 m walk
        /// back up, and the charge took 156 s for 90 (issue 49).</summary>
        public const double ZoneLeaveFrac = 0.9, ZoneBackFrac = 0.5;

        /// <summary>A dropped item comes into question within this many metres in a straight line; ItemErrand then
        /// decides by path. 0: none does.</summary>
        public static double ItemRangeM(LootMode loot)
        {
            return loot == LootMode.Full ? 60 : loot == LootMode.Near ? NearLootM : 0;
        }

        /// <summary>Whether a chest is worth anything at this point of the stage: not while the teleporter charges or
        /// waits to be left, and not once it has finished, when the stage is over in seconds. 98 of 436 recorded
        /// walks to a chest began after that.</summary>
        public static bool ChestsCount(TpState teleporter)
        {
            return teleporter == TpState.Unknown || teleporter == TpState.Idle;
        }

        // A brief second chance for a funded chest after free exploration (#140).
        // Count the path to it and require a measured way back to the teleporter.
        public static bool ShortTrip(LootMode loot, int bought, double seconds, double path, double detour, bool careful) =>
            careful && loot == LootMode.Full && bought < FewChests && path > 0 && path <= 120 &&
            detour > 0 && detour <= 150 && seconds + path / WalkMps < LootBudgetS;

        public static Goal Choose(in WorldView v)
        {
            if (v.noBody) return Goal.Wait;
            bool enemies = v.enemiesInRange > 0;
            if (v.recovering || (enemies && v.hpFrac < RetreatHp)) return Goal.Retreat;
            // While the teleporter charges, only standing in its zone moves the run on.
            // A fight near the edge is left for the walk to the middle, and that walk is kept until well inside.
            // At a full meter only the boss is left, and the zone no longer holds a fight back (issue 120).
            if (v.tpState == TpState.Charging)
                return (Objectives.ZoneCounts(v) && (!v.inZone || v.zoneFrac > ZoneLeaveFrac || v.returning)) || !enemies
                    ? Goal.HoldZone : Goal.Fight;
            if (v.preferDrop && v.pickupDist > 0 && v.loot != LootMode.None) return Goal.Pickup;
            if (v.waitForDrop && v.loot != LootMode.None) return Goal.WaitForDrop;
            bool teleporterWaits = v.tpState == TpState.Idle && v.tpDist > 0;
            bool shortTrip = teleporterWaits && ShortTrip(v.loot, v.bought, v.stageSeconds,
                v.affordableChestDist, v.chestDetourM, v.carefulTrip);
            bool full = v.loot == LootMode.Full;
            if (enemies)
            {
                // A longer approach is fine on the way to the teleporter. Never
                // start a saving trip or a last-resort detour under fire.
                bool onWay = v.carefulTrip && v.affordableChestDist > 0 && v.chestDetourM > 0 &&
                    v.chestDetourM <= DetourM && v.stageSeconds + v.affordableChestDist / WalkMps < LootBudgetS;
                if (full && teleporterWaits && (shortTrip || onWay) && !v.warned && v.hpFrac >= .70 &&
                    v.nearestEnemyDist > 16 && (v.enemiesInRange <= 4 || v.nearestEnemyDist > 25)) return Goal.Loot;
                return Goal.Fight;
            }
            if (v.pickupDist > 0 && v.loot != LootMode.None) return Goal.Pickup;
            if (v.tpState == TpState.Charged) return Goal.Leave;
            bool anyChest = full && !teleporterWaits;
            if (v.affordableChestDist > 0 && ChestsCount(v.tpState) &&
                (anyChest || shortTrip || WorthTheWalk(v.stageSeconds, v.affordableChestDist, v.chestDetourM, v.looting, v.loot))) return Goal.Loot;
            // Not ready for the boss yet: the money for the next chest comes from what it fights by that chest.
            if (full && teleporterWaits && v.saveUpChestDist > 0 && v.level < ReadyLevel && v.stageSeconds < ReadyS && WorthTheWalkByLine(v, v.saveUpChestDist, v.saving)) return Goal.SaveUp;
            if (Objectives.Prepare(v)) return Goal.Prepare;
            if (teleporterWaits) return v.tpDist <= StartRangeM ? Goal.StartTeleporter : Goal.GoToTeleporter;
            return Goal.Wander;
        }

        /// <summary>With an idle teleporter to go to, is a chest still worth walking to? chestDist: metres to it.
        /// detour: how much longer the way to the teleporter is through it, 0 when nobody measured. onIt: it is
        /// already on its way there, which keeps it a little past each line so the goal doesn't flip. The free time
        /// at the start of a stage is for a round that loots in full.</summary>
        public static bool WorthTheWalk(double stageSeconds, double chestDist, double detour, bool onIt, LootMode loot = LootMode.Full)
        {
            if (loot == LootMode.None) return false;
            bool near = chestDist <= (onIt ? KeepLootM : NearLootM);
            bool early = loot == LootMode.Full && stageSeconds + chestDist / WalkMps < FreeLootS + (onIt ? KeepFreeS : 0);
            bool onTheWay = stageSeconds < LootBudgetS && detour > 0 && detour <= DetourM + (onIt ? KeepDetourM : 0);
            return near || early || onTheWay;
        }

        /// <summary>A chest so far out of the way that any other goes first (LongDetourM). One close by never is,
        /// and neither is one whose detour nobody measured.</summary>
        public static bool LastResort(double chestDist, double detour, bool onIt)
        {
            return chestDist > (onIt ? KeepLootM : NearLootM) && detour > LongDetourM + (onIt ? KeepDetourM : 0);
        }

        /// <summary>The same question for the chest it saves up for, which is still measured in straight lines:
        /// on the way is no further off than the teleporter plus DetourM. Saving up happens on stage 1 in
        /// practice, where the lines and the paths agree well enough.</summary>
        static bool WorthTheWalkByLine(in WorldView v, double chestDist, bool onIt)
        {
            bool near = chestDist <= (onIt ? KeepLootM : NearLootM);
            bool early = v.stageSeconds < FreeLootS;
            bool onTheWay = v.stageSeconds < LootBudgetS && chestDist <= v.tpDist + DetourM + (onIt ? KeepDetourM : 0);
            return near || early || onTheWay;
        }
    }

    /// <summary>Whether the autopilot is saving up for a chest. A fight, a retreat or an item on the way
    /// interrupts that without ending it, so WorldView.saving, which keeps the chest a little past each line,
    /// survives the interruption: saving up is interrupted by a fight almost by design. The chest it is buying
    /// is remembered by ChestSurvey.</summary>
    public sealed class ChestErrand
    {
        public bool Saving { get; private set; }

        /// <summary>Tell it the goal of every tick.</summary>
        public void Note(Goal goal)
        {
            if (goal == Goal.Fight || goal == Goal.Retreat || goal == Goal.Pickup) return;
            Saving = goal == Goal.SaveUp;
        }

        public void Reset() { Saving = false; }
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

    /// <summary>Says once per window that a body hasn't moved minMove metres in windowS seconds. The metres are
    /// level ground: a hop on the spot, which is what a stuck walker does, isn't moving on (issue 61).</summary>
    public sealed class StuckDetector
    {
        readonly double minMove, windowS;
        double ax, az, at;
        double measureFrom = double.NegativeInfinity;
        bool has;

        public StuckDetector(double minMove = 1.0, double windowS = 1.5)
        {
            this.minMove = minMove;
            this.windowS = windowS;
        }

        /// <summary>Stuck windows since the body last moved on or the detector was reset.</summary>
        public int InARow { get; private set; }

        // The Wetland body was still at spawn after 1.5 s. Navigation can plan and
        // walk immediately, but give it a full movement window after the arrival.
        public void BeginStage(double now)
        {
            Reset();
            measureFrom = now + 2;
        }

        public void Reset() { has = false; InARow = 0; }

        public bool Update(double x, double y, double z, double now)
        {
            if (now < measureFrom) return false;
            double dx = x - ax, dz = z - az;
            if (!has || dx * dx + dz * dz >= minMove * minMove)
            {
                has = true;
                InARow = 0;
                ax = x; az = z; at = now;
                return false;
            }
            if (now - at < windowS) return false;
            at = now;
            ax = x; az = z;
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
            => Spend(id, seconds, dist, out _);

        internal bool Spend(string id, double seconds, double dist, out bool advanced)
        {
            advanced = false;
            if (id == null) return false;
            double total, best;
            spent.TryGetValue(id, out total);
            if (!double.IsNaN(dist))
            {
                bool known = nearest.TryGetValue(id, out best);
                if (!known || dist <= best - CloserM)
                {
                    advanced = known;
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

    /// <summary>How long the autopilot has been after one chest without getting closer (issue 46). The distance
    /// comes from the chest survey and is read in one of three ways (a straight line, the careful path, the bold
    /// path) that differ in length, so each has its own nearest point and its own count, as in RouteProgress.
    /// A fight on the way interrupts the count without starting it over. When it leaves the chest for something
    /// else and comes back, it measures from where it is now and keeps the time it had spent: the old nearest
    /// point could take longer to beat than the patience lasts.</summary>
    public sealed class ChestPatience
    {
        const int Kinds = 3;
        readonly double maxS;
        Patience patience;
        string last;

        public ChestPatience(double maxS)
        {
            this.maxS = maxS;
            patience = new Patience(maxS);
        }

        static string Key(string id, int kind) { return id + "#" + kind; }

        /// <summary>Tell it every tick. id: the chest it is walking to, or null. interrupted: with no chest,
        /// whether that is a fight, a retreat or an item on the way and not a new errand. kind and dist: the
        /// survey's reading. True once a way of reading has gone the limit without getting a metre closer;
        /// the counts for that chest then start over.</summary>
        public bool Spend(string id, bool interrupted, double seconds, int kind, double dist)
        {
            if (id == null)
            {
                if (!interrupted) last = null;
                return false;
            }
            if (kind < 0 || kind >= Kinds) kind = RouteProgress.Line;
            if (id != last)
            {
                patience.Rebase(Key(id, kind), dist);
                for (int k = 0; k < Kinds; k++) if (k != kind) patience.Reset(Key(id, k));
                last = id;
            }
            if (!patience.Spend(Key(id, kind), seconds, dist)) return false;
            for (int k = 0; k < Kinds; k++) patience.Reset(Key(id, k));
            last = null;
            return true;
        }

        public void Reset()
        {
            patience = new Patience(maxS);
            last = null;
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

    /// <summary>The match of an act step's wait_for and of autopilot.start's until.</summary>
    public static class EventMatch
    {
        /// <summary>True when every member of match equals the event's member of that name (compared as JSON).</summary>
        public static bool Fields(JsonObject data, JsonObject match)
        {
            if (match == null) return true;
            if (data == null) return match.Count == 0;
            foreach (string key in match.Keys)
                if (!data.Has(key) || Json.Write(data[key]) != Json.Write(match[key])) return false;
            return true;
        }
    }

    /// <summary>When an autopilot job is done: after seconds of game time, at a stage number, or on an event kind,
    /// with a match only when the event's fields say so too. With none of the three it never ends by itself.</summary>
    public sealed class UntilClock
    {
        readonly double? seconds;
        readonly int? stage;
        readonly string eventKind;
        readonly JsonObject match;
        double? start;

        public UntilClock(double? seconds, int? stage, string eventKind, JsonObject match = null)
        {
            this.seconds = seconds;
            this.stage = stage;
            this.eventKind = eventKind;
            this.match = match;
        }

        /// <summary>It ends by itself after a number of seconds, whatever happens.</summary>
        public bool Timed { get { return seconds != null; } }

        /// <summary>data: the fields of lastEvent. Without them an event never meets a match.</summary>
        public bool Done(double gameTime, int stageIndex, string lastEvent, JsonValue data = null)
        {
            if (start == null) start = gameTime;
            if (seconds != null && gameTime - start.Value >= seconds.Value) return true;
            if (stage != null && stageIndex >= stage.Value) return true;
            return eventKind != null && string.Equals(eventKind, lastEvent, StringComparison.Ordinal) && EventMatch.Fields(data as JsonObject, match);
        }
    }
}
