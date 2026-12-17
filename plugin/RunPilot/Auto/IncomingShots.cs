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
        }

        readonly List<Flight> flights = new List<Flight>(32);
        public void Clear() => flights.Clear();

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
            if (!body || flights.Count >= 32) return;
            var f = new Flight { shot = shot, start = Time.time };
            if (Read(ref f, body, f.start)) flights.Add(f);
        }

        public double Approach(CharacterBody body, float now)
        {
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
                flights[i] = f;
                var travel = f.position - from;
                double lead = Incoming.Approach(prior, f.offset, new V3(travel.x, travel.y, travel.z), elapsed);
                if (lead >= .14 && lead <= .5 && (best == 0 || lead < best) &&
                    !Blocked(f.position, f.position + travel * (float)(lead / elapsed))) best = lead;
            }
            return best;
        }

        public static void Requested(double lead, bool retreat)
        {
            Events.Emit("autopilot.evade", w =>
            {
                w.Name("lead"); w.Value(Math.Round(lead, 3));
                w.Name("retreat"); w.Value(retreat);
            });
        }
    }
}
