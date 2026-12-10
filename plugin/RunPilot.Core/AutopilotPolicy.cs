using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>What the autopilot is doing, in the design's priority order (section 9.10). Wait sends no input.</summary>
    public enum Goal { Wait, Retreat, Fight, Pickup, Loot, GoToTeleporter, StartTeleporter, HoldZone, Leave, Wander }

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
    }

    public static class AutopilotPolicy
    {
        /// <summary>Below this health, with an enemy in range, the autopilot backs off.</summary>
        public const double RetreatHp = 0.3;

        /// <summary>Within this many metres of an idle teleporter the autopilot starts it.</summary>
        public const double StartRangeM = 3;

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
            if (v.affordableChestDist > 0) return Goal.Loot;
            if (v.tpState == TpState.Idle && v.tpDist > 0) return v.tpDist <= StartRangeM ? Goal.StartTeleporter : Goal.GoToTeleporter;
            return Goal.Wander;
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

        public void Reset() { has = false; }

        public bool Update(double x, double y, double z, double now)
        {
            double dx = x - ax, dy = y - ay, dz = z - az;
            if (!has || dx * dx + dy * dy + dz * dz >= minMove * minMove)
            {
                has = true;
                ax = x; ay = y; az = z; at = now;
                return false;
            }
            if (now - at < windowS) return false;
            at = now;
            ax = x; ay = y; az = z;
            return true;
        }
    }

    /// <summary>Targets the autopilot gave up on for a while, so an unreachable one isn't chosen again at once.</summary>
    public sealed class SkipList
    {
        readonly double forS;
        readonly Dictionary<string, double> until = new Dictionary<string, double>(StringComparer.Ordinal);

        public SkipList(double forS = 20) { this.forS = forS; }

        public void Skip(string id, double now) { if (id != null) until[id] = now + forS; }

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
