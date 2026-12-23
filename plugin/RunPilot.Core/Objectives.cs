using System;
using System.Collections.Generic;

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

        /// <summary>Standing in the zone moves the run on: it is charging and the meter is not full yet.</summary>
        public static bool ZoneCounts(in WorldView v) { return v.tpState == TpState.Charging && !v.meterFull; }

        public static bool WalkToZone(in WorldView v)
        {
            // Already charging here. A path to the center can leave the sphere for hundreds of metres.
            // At a full meter the charge holds outside the zone, and only the boss is left (issue 120).
            return !v.meterFull && (!v.inZone || v.zoneFrac > 1);
        }

        /// <summary>Far off, walk the ground graph toward the enemy. In reach, and all through a charge, the fight
        /// mover moves the body. That holds at a full meter too: nothing limits the length of this walk, so a boss
        /// seen across a ravine would start a detour of hundreds of metres, away from the sight of it (issue 108).</summary>
        public static bool ChaseEnemy(Goal goal, in WorldView v, double reach)
        {
            return goal == Goal.Fight && v.tpState != TpState.Charging && v.nearestEnemyDist > reach;
        }

        /// <summary>A chase at a full meter checks the ground once its path has run out.</summary>
        public static bool GuardChase(bool chasing, in WorldView v) { return chasing && v.meterFull; }

        /// <summary>Every walk of a search wants a path from where the body is now. The way back to the zone too,
        /// though it is no chase: the agent may still have the path to the boss, and that can end at a rim.</summary>
        public static bool FreshPath(Goal goal, SearchPoint walking, in WorldView v)
        {
            return goal == Goal.HoldZone && walking != SearchPoint.None && v.meterFull;
        }

        /// <summary>Remember where it stands as a place the boss can be seen from. At a full meter the zone no
        /// longer matters, so a sighting outside it counts too.</summary>
        public static bool RecordVantage(in WorldView v, bool bossVisible, bool grounded)
        {
            return bossVisible && grounded && (v.inZone || v.meterFull);
        }

        /// <summary>A fight, recovery or low health comes before looking for the boss.</summary>
        public static bool SearchPaused(in WorldView v)
        {
            return v.enemiesInRange > 0 || v.recovering || v.hpFrac < .60;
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

    public enum SearchPoint { None, LastSight, Center, Boss }

    /// <summary>One member of the boss squad, as far as the walk to it is concerned.</summary>
    public readonly struct BossMember
    {
        public readonly int Id;
        public readonly bool Alive;
        public readonly double Metres;
        public BossMember(int id, bool alive, double metres) { Id = id; Alive = alive; Metres = metres; }
    }

    /// <summary>When a full meter is waiting for an unseen boss, walk the route to the boss and stop once it is in
    /// sight; otherwise a short walk to the last known vantage point, alternating with the center. The game's
    /// marker shows a player the boss through walls, and only the boss is left (issue 120: a Titan 31 to 44 m
    /// away behind terrain kept it standing in the zone for 100 to 300 s).</summary>
    public sealed class BossSearch
    {
        const double WaitS = 5, WalkS = 8;
        /// <summary>So long a walk may outlast its time to land. A body that never reads as grounded ends too.</summary>
        const double AirS = 4;
        /// <summary>A longer route is not taken. A walk to the boss ends after BossWalkS of walking, and any
        /// walk MaxOpenS after it began, pauses included.</summary>
        public const double BossRouteM = 250, BossWalkS = 40, MaxOpenS = 120;
        /// <summary>So many walks to the boss without seeing it. More of them would only go round in a circle.</summary>
        public const int MaxBossWalks = 3;
        /// <summary>So many seconds off the path may bring a walk to the boss no metre nearer (NoNearer).</summary>
        public const double NoNearerS = 10;
        /// <summary>So long on the path is a way of its own, and may lead away from the boss first.</summary>
        public const double DetourS = 5;
        readonly Patience offPath = new Patience(NoNearerS);
        double onPathS;
        double waitFrom = -1, last, left, openUntil;
        int bossWalks;
        SearchPoint walk;
        bool bossWalked, centerNext, paused, backToZone, sightSpent;
        int? candidate, member;
        readonly HashSet<int> refused = new HashSet<int>();

        /// <summary>Where to walk now: None while the walk is paused.</summary>
        public SearchPoint Walking => paused ? SearchPoint.None : walk;

        /// <summary>Why the last walk to the boss, or back to the zone, ended early, until the next walk. Null: time
        /// or sight ended it.</summary>
        public string Ended { get; private set; }

        /// <summary>Only the way back to the zone is walked like the way to any fixed place, stepping down to it
        /// when no path is left. Inside the zone a look around is not worth a step off a ledge.</summary>
        public bool Chase => !backToZone;

        /// <summary>The walker starts every new goal on the careful route, so a bold one is no promise.</summary>
        public static double? Walkable(double? metres, int kind)
        {
            return kind == RouteProgress.Careful ? metres : null;
        }

        /// <summary>The member to walk to, as an index, or -1. The nearest living one, and once its route is
        /// measured that one until it is gone. After a refused route, or a walk to it that never saw it, the next
        /// one. When none is left they all count again, so a boss on its own gets every walk.</summary>
        public int Pick(double now, IReadOnlyList<BossMember> members)
        {
            if (member.HasValue)
            {
                for (int i = 0; i < members.Count; i++)
                    if (members[i].Alive && members[i].Id == member) return i;
                member = null;
                if (walk == SearchPoint.Boss)
                {
                    EndWalk(now, "gone");
                    bossWalked = false;
                }
            }
            int best = Nearest(members);
            if (best < 0 && refused.Count > 0)
            {
                refused.Clear();
                best = Nearest(members);
            }
            candidate = best < 0 ? (int?)null : members[best].Id;
            return best;
        }

        int Nearest(IReadOnlyList<BossMember> members)
        {
            int best = -1;
            for (int i = 0; i < members.Count; i++)
                if (members[i].Alive && !refused.Contains(members[i].Id) &&
                    (best < 0 || members[i].Metres < members[best].Metres)) best = i;
            return best;
        }

        /// <summary>The walk that is on, paused or not. grounded: only then a new walk begins, and one whose time
        /// is up ends; in a jump over a gap it still needs steering, for AirS at most. route: metres to the
        /// boss, null without a path; asked at most once per walk, and never after a walk to the boss, so the
        /// two kinds alternate. pause: something else comes first; the walk keeps the time it has left.</summary>
        public SearchPoint Note(double now, double charge, bool bossAlive, bool visible, bool hasVantage,
            bool grounded = true, Func<double?> route = null, bool pause = false, bool inZone = true)
        {
            double walked = paused ? 0 : now - last;
            last = now;
            paused = pause;
            // A fight can end far from where the walk was, and the old nearest point would not be beaten in time.
            if (pause) { offPath.Reset("boss"); onPathS = 0; }
            if (!(charge >= 1) || !bossAlive || visible)
            {
                EndWalk(-1);
                bossWalked = centerNext = sightSpent = false;
                bossWalks = 0;
                member = candidate = null;
                refused.Clear();
                return SearchPoint.None;
            }
            if (waitFrom < 0) waitFrom = now;
            if (walk != SearchPoint.None)
            {
                left -= walked;
                if (backToZone) { if (inZone) EndWalk(now); }
                else
                {
                    double over = Math.Max(-left, now - openUntil);
                    if (over >= 0 && (grounded || pause || over >= AirS))
                    {
                        if (walk == SearchPoint.Boss) NeverSeen(left <= 0);
                        EndWalk(now - over);
                    }
                }
            }
            if (walk != SearchPoint.None) return walk;
            if (now - waitFrom < WaitS || !grounded || pause) return SearchPoint.None;
            bool enough = bossWalks >= MaxBossWalks;
            bool ask = !bossWalked && !enough;
            double? metres = ask && route != null ? route() : null;
            if (metres <= BossRouteM)
            {
                walk = SearchPoint.Boss;
                offPath.Reset("boss");
                onPathS = 0;
                bossWalked = true;
                member = candidate;
            }
            else
            {
                if (ask && candidate.HasValue) refused.Add(candidate.Value);
                // No way to the boss from out here: back to the zone, for as long as the walker gets on. The
                // last sighting may be out here too, and it led nowhere.
                backToZone = (ask || enough) && !inZone;
                sightSpent |= backToZone;
                walk = !centerNext && hasVantage && !sightSpent ? SearchPoint.LastSight : SearchPoint.Center;
                centerNext = !centerNext;
                bossWalked = false;
            }
            Ended = null;
            left = walk == SearchPoint.Boss ? BossWalkS : WalkS;
            openUntil = now + MaxOpenS;
            return walk;
        }

        /// <summary>Tell it every step of a walk. Off the path the walker heads straight for the boss, and pacing
        /// along a wall or a rim is not being stuck. True: the walk to the boss got no metre nearer in NoNearerS
        /// off the path and should end. Not in the air, where it still needs steering. After a detour on the path
        /// it measures from where that ended. A new route starts with a frame that has none, so time off the path
        /// wears a detour down, and a second of it undoes one still under DetourS.</summary>
        public bool NoNearer(double seconds, double metres, bool grounded, bool onPath = false)
        {
            if (Walking != SearchPoint.Boss) return false;
            if (onPath) { onPathS += seconds; return false; }
            if (onPathS >= DetourS)
            {
                // Nearer than ever still starts the count over; only then forget how near that was.
                offPath.Spend("boss", 0, metres);
                offPath.Rebase("boss", metres);
                onPathS = 0;
            }
            else onPathS = Math.Max(0, onPathS - seconds * DetourS);
            return offPath.Spend("boss", seconds, metres) && grounded;
        }

        /// <summary>What the walker says: it arrived, or why it gave up. Either ends a walk to the boss, giving up
        /// also ends the walk back to the zone, and true says so. The other walks run out by themselves.</summary>
        public bool Walked(Goal goal, double now, bool arrived, string gaveUp)
        {
            bool boss = Walking == SearchPoint.Boss, back = Walking != SearchPoint.None && backToZone;
            if (goal != Goal.HoldZone || !(boss && arrived || (boss || back) && gaveUp != null)) return false;
            if (boss) NeverSeen();
            EndWalk(now, gaveUp ?? "arrived");
            return true;
        }

        // A walk to the boss is over and did not see it. The next one is another member's. One that was cut by
        // MaxOpenS says nothing about the way, so it does not count toward MaxBossWalks.
        void NeverSeen(bool counts = true)
        {
            if (counts) bossWalks++;
            if (member.HasValue) refused.Add(member.Value);
            member = null;
        }

        /// <summary>The walk is over; the next one waits from now.</summary>
        public void EndWalk(double now, string why = null)
        {
            walk = SearchPoint.None;
            waitFrom = now;
            backToZone = false;
            Ended = why;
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
