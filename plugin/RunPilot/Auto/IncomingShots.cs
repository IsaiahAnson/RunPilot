using System;
using System.Collections.Generic;
using RoR2;
using RoR2.Projectile;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Short-lived observations for one combat mover. The projectile watch list
    /// and its reporting filters are independent of this bounded pilot input.</summary>
    internal sealed class IncomingShots
    {
        struct Flight
        {
            public ProjectileController shot;
            public Vector3 position;
            public V3 offset;
            public float start, at;
            public int crossing;
        }

        readonly List<Flight> flights = new List<Flight>(32);
        readonly CrossingLog crossings = new CrossingLog();
        int selected;

        public IncomingShots() { crossings.Closed += Report; }

        public void Clear() => flights.Clear();
        public void Tick() => crossings.Tick(Time.time);
        public void Finish() => crossings.Clear(Time.time);
        public void Damage(GameObject shot, CharacterBody victim, float health) =>
            crossings.Damage(shot, victim, Time.time, health);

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
            });
        }

        static bool Read(ref Flight f, CharacterBody body, float now)
        {
            if (!f.shot || !f.shot.gameObject.activeInHierarchy || !f.shot.owner ||
                !body.teamComponent || now - f.start > 4f) return false;
            var owner = f.shot.owner.GetComponent<CharacterBody>();
            if (!owner || !owner.teamComponent ||
                !TeamMask.GetEnemyTeams(body.teamComponent.teamIndex).HasTeam(owner.teamComponent.teamIndex)) return false;
            Vector3 centre = body.corePosition, position = f.shot.transform.position;
            var d = position - centre;
            if (!(d.sqrMagnitude <= 60 * 60) || Blocked(centre, position)) return false;
            f.position = position;
            f.offset = new V3(d.x, d.y, d.z);
            f.at = now;
            return true;
        }

        static bool Blocked(Vector3 from, Vector3 to) =>
            Physics.Linecast(from, to, LayerIndex.world.mask, QueryTriggerInteraction.Ignore);

        public void Observe(ProjectileController shot, CharacterBody body)
        {
            if (!shot) return;
            crossings.Spawn(shot.gameObject, Time.time);
            for (int i = flights.Count - 1; i >= 0; --i)
                if (ReferenceEquals(flights[i].shot, shot)) flights.RemoveAt(i);
            if (!body || flights.Count >= 32) return;
            var f = new Flight { shot = shot, start = Time.time };
            if (Read(ref f, body, f.start)) flights.Add(f);
        }

        public double Approach(CharacterBody body, float now)
        {
            selected = 0;
            double best = 0;
            for (int i = flights.Count - 1; i >= 0; --i)
            {
                var f = flights[i];
                float elapsed = now - f.at;
                if (elapsed <= .01f) continue;
                var prior = f.offset;
                var from = f.position;
                if (!Read(ref f, body, now))
                {
                    flights.RemoveAt(i);
                    continue;
                }
                if (f.crossing != 0 && elapsed <= .35f)
                    crossings.Visible(f.crossing, now, prior, f.offset);
                var travel = f.position - from;
                double lead = Incoming.Approach(prior, f.offset, new V3(travel.x, travel.y, travel.z), elapsed);
                if (lead >= .14 && lead <= .5 &&
                    !Blocked(f.position, f.position + travel * (float)(lead / elapsed)))
                {
                    int id = crossings.Predict(f.shot.gameObject, body, now, lead);
                    if (id != f.crossing)
                    {
                        f.crossing = id;
                        Predict(id, EventHooks.Clean(f.shot.name), lead);
                    }
                    if (best == 0 || lead < best)
                    {
                        selected = id;
                        best = lead;
                    }
                }
                flights[i] = f;
            }
            return best;
        }

        static void Predict(int id, string projectile, double lead)
        {
            Events.Emit("autopilot.crossing", w =>
            {
                w.Name("crossing"); w.Value((long)id);
                w.Name("projectile"); w.Value(projectile);
                w.Name("lead"); w.Value(Math.Round(lead, 3));
            });
        }

        public void Requested(double lead, bool retreat)
        {
            Events.Emit("autopilot.evade", w =>
            {
                w.Name("crossing"); w.Value((long)selected);
                w.Name("lead"); w.Value(Math.Round(lead, 3));
                w.Name("retreat"); w.Value(retreat);
            });
        }
    }
}
