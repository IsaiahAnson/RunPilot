using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using RoR2;
using RoR2.Projectile;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Watches the enemy shots a fighting survivor could see coming and reports what became of them (issue
    /// 148): autopilot.crossing when one is predicted to hit, autopilot.evadeChance when a jump would have been possible
    /// then, autopilot.shotOutcome when it is over. It measures only. No method returns anything and no failure leaves
    /// it, so the pilot plays as it would without it. events.watch and its lists are independent of this.
    /// Main thread only.</summary>
    internal sealed class IncomingShots
    {
        /// <summary>The mover's own state at the point of its step where the closed experiment asked for a jump.
        /// Copies: nothing in here leads back to the mover.</summary>
        internal struct Stance
        {
            public bool grounded, edge, busy, retreat;
            public Danger danger;
            /// <summary>Game seconds since the last jump, infinity for never.</summary>
            public double sinceJump;
            public Vector3 drift;
        }

        struct Flight
        {
            public ProjectileController shot;
            public Vector3 position;
            public V3 offset;
            /// <summary>Its start and the last look at it, minus infinity before the first.</summary>
            public float start, at;
            public int crossing;
            /// <summary>It has flown away since that crossing.</summary>
            public bool left;
        }

        const string Source = "autopilot.crossing";
        const int Most = 32;
        const float FollowS = 4f, FollowM = 60f;

        readonly List<Flight> flights = new List<Flight>(Most);
        readonly List<(int id, double lead)> timely = new List<(int id, double lead)>(Most);
        readonly CrossingLog crossings = new CrossingLog();
        CharacterBody survivor;

        public IncomingShots() { crossings.Closed += Report; }

        /// <summary>Once for each new plan of a fight: where every followed shot is now, and whether one is about to hit.</summary>
        public void Look(CharacterBody body, float now, Stance s)
        {
            try { LookNow(body, now, s); }
            catch (Exception e) { EventHooks.Warn(Source, e); }
        }

        /// <summary>A projectile has started, anyone's.</summary>
        public void Observe(ProjectileController shot)
        {
            try { ObserveNow(shot); }
            catch (Exception e) { EventHooks.Warn(Source, e); }
        }

        /// <summary>The player was hit.</summary>
        public void Damage(DamageReport report)
        {
            try { DamageNow(report); }
            catch (Exception e) { EventHooks.Warn(Source, e); }
        }

        /// <summary>Each frame: closes the crossings whose time is over.</summary>
        public void Tick()
        {
            try { TickNow(); }
            catch (Exception e) { EventHooks.Warn(Source, e); }
        }

        /// <summary>The survivor, the stage or the run is over: open crossings close with what was seen so far.</summary>
        public void End()
        {
            try { EndNow(); }
            catch (Exception e) { EventHooks.Warn(Source, e); }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        void TickNow() { crossings.Tick(Time.time); }

        [MethodImpl(MethodImplOptions.NoInlining)]
        void EndNow()
        {
            flights.Clear();
            survivor = null;
            crossings.Clear(Time.time);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        void DamageNow(DamageReport report)
        {
            if (report.damageInfo != null)
                crossings.Damage(report.damageInfo.inflictor, report.victimBody, Time.time, report.effectiveDamageToHealth);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        void ObserveNow(ProjectileController shot)
        {
            if (!shot) return;
            crossings.Spawn(shot.gameObject, Time.time);
            for (int i = flights.Count - 1; i >= 0; i--)
                if (ReferenceEquals(flights[i].shot, shot)) flights.RemoveAt(i);
            if (!survivor) return;
            var f = new Flight { shot = shot, start = Time.time, at = float.NegativeInfinity };
            if (!Live(f, survivor, f.start)) return;
            // Nothing looks between two fights, so shots that are gone can still hold a place.
            if (flights.Count >= Most) flights.RemoveAll(old => !Live(old, survivor, Time.time));
            if (flights.Count >= Most) return;
            See(ref f, survivor, f.start);
            flights.Add(f);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        void LookNow(CharacterBody body, float now, Stance s)
        {
            survivor = body;
            timely.Clear();
            for (int i = flights.Count - 1; i >= 0; i--)
            {
                var f = flights[i];
                float elapsed = now - f.at;
                if (elapsed <= .01f) continue;
                if (!Live(f, body, now))
                {
                    flights.RemoveAt(i);
                    continue;
                }
                var prior = f.offset;
                var from = f.position;
                if (!See(ref f, body, now)) continue;
                crossings.Visible(f.crossing, now, prior, f.offset, elapsed);
                var path = f.position - from;
                var travel = new V3(path.x, path.y, path.z);
                if (elapsed <= Incoming.FreshS && Incoming.Leaves(f.offset, travel)) f.left = true;
                double due = Incoming.Approach(prior, f.offset, travel, elapsed);
                if (Incoming.InTime(due) && !Blocked(f.position, f.position + path * (float)(due / elapsed)))
                {
                    int id = crossings.Predict(f.shot.gameObject, body, now, due, f.crossing, f.left);
                    if (id != f.crossing)
                    {
                        f.crossing = id;
                        f.left = false;
                        Crossing(id, EventHooks.Clean(f.shot.name), due);
                    }
                    timely.Add((id, due));
                }
                flights[i] = f;
            }
            // All of them are in time, so the rest of the rule is the same for each: one jump would do for all. Asking marks
            // the crossing, so that comes last. A jump the mover asks for by itself makes it busy.
            if (timely.Count == 0 || !Incoming.CanJump(timely[0].lead, s.grounded, s.edge, s.busy, s.danger, s.sinceJump) ||
                !KeepsGround(body, s.drift)) return;
            foreach (var (id, lead) in timely)
                if (crossings.Chance(id)) Chance(id, lead, s.retreat);
        }

        /// <summary>Whether the shot is worth its place: still there, an enemy's, not too old and not too far. It carries its
        /// team itself, because the shooter can be dead by now.</summary>
        static bool Live(Flight f, CharacterBody body, float now)
        {
            if (!f.shot || !f.shot.gameObject.activeInHierarchy || !body.teamComponent || now - f.start > FollowS) return false;
            var team = f.shot.teamFilter;
            return team && TeamMask.GetEnemyTeams(body.teamComponent.teamIndex).HasTeam(team.teamIndex) &&
                (f.shot.transform.position - body.corePosition).sqrMagnitude <= FollowM * FollowM;
        }

        /// <summary>A look at where the shot is from the survivor. False: terrain is in between. That isn't the end of it, so
        /// the look before stays the last one.</summary>
        static bool See(ref Flight f, CharacterBody body, float now)
        {
            Vector3 centre = body.corePosition, position = f.shot.transform.position;
            if (Blocked(centre, position)) return false;
            var d = position - centre;
            f.position = position;
            f.offset = new V3(d.x, d.y, d.z);
            f.at = now;
            return true;
        }

        static bool Blocked(Vector3 from, Vector3 to) =>
            Physics.Linecast(from, to, LayerIndex.world.mask, QueryTriggerInteraction.Ignore);

        /// <summary>Whether a jump would come down on ground: a slide carries on through the air.</summary>
        static bool KeepsGround(CharacterBody body, Vector3 drift)
        {
            drift.y = 0f;
            return drift.sqrMagnitude < 1f || !FightMover.EdgeAhead(body, drift);
        }

        static void Crossing(int id, string projectile, double lead)
        {
            Events.Emit("autopilot.crossing", w =>
            {
                w.Name("crossing"); w.Value((long)id);
                w.Name("projectile"); w.Value(projectile);
                w.Name("lead"); w.Value(Math.Round(lead, 3));
            });
        }

        static void Chance(int id, double lead, bool retreat)
        {
            Events.Emit("autopilot.evadeChance", w =>
            {
                w.Name("crossing"); w.Value((long)id);
                w.Name("lead"); w.Value(Math.Round(lead, 3));
                w.Name("retreat"); w.Value(retreat);
            });
        }

        static void Report(CrossingResult r)
        {
            Events.Emit("autopilot.shotOutcome", w =>
            {
                w.Name("crossing"); w.Value((long)r.Id);
                w.Name("outcome"); w.Value(r.Outcome.ToString());
                if (r.Outcome == ShotOutcome.Hit)
                {
                    w.Name("health"); w.Value(Math.Round(r.Health, 3));
                }
                w.Name("chance"); w.Value(r.Chance);
                w.Name("watched"); w.Value(r.Watched);
            });
        }
    }
}
