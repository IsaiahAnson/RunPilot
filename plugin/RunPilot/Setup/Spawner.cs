using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using RoR2;
using RoR2.CharacterAI;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>spawn (design 9.9): MasterSummon with a fixed team, no team limit and the ambient level, at positions
    /// snapped to the ground. Every master it makes is remembered for the L1 spawn gate until the next run.</summary>
    internal static class Spawner
    {
        const float GroundProbeUp = 5f, GroundProbeFar = 500f, GroundProbeHigh = 50f;

        static readonly HashSet<CharacterMaster> owned = new HashSet<CharacterMaster>();
        static FieldInfo aiComponents;

        public static void Install(List<string> failed)
        {
            try
            {
                aiComponents = Bind.Field(PluginRows.MasterAiComponents);
                if (aiComponents.FieldType != typeof(BaseAI[])) throw new LayerFailed("CharacterMaster.aiComponents isn't BaseAI[]");
            }
            catch (Exception e) { failed.Add("braindead (" + e.Message + ")"); }
        }

        public static bool Owns(CharacterMaster master)
        {
            return master != null && owned.Contains(master);
        }

        /// <summary>Run start: the last run's masters are gone.</summary>
        public static void Reset()
        {
            owned.Clear();
        }

        /// <summary>[{name, netId, position}] for each master made, in order.</summary>
        public static JsonValue Spawn(SpawnSpec spec)
        {
            var prefab = MasterCatalog.FindMasterPrefab(spec.Master);
            if (!prefab) throw NameMatch.Unknown("master", spec.Master, MasterCatalog.allMasters.Where(m => m).Select(m => m.name));
            EliteDef elite = null;
            if (spec.Elite != null)
                elite = Elites().FirstOrDefault(e => string.Equals(e.name, spec.Elite, StringComparison.Ordinal))
                    ?? throw NameMatch.Unknown("elite", spec.Elite, Elites().Select(e => e.name));
            if (spec.Braindead && aiComponents == null) throw new ApiException(ErrorKind.Internal, "braindead isn't bound on this game build");
            var team = (TeamIndex)Enum.Parse(typeof(TeamIndex), spec.Team);

            var player = GameReads.PlayerBody();
            Vector3 center = Base(spec, player);
            var made = new List<CharacterMaster>();
            var w = new JsonWriter();
            w.BeginArray();
            int failed = 0;
            for (int i = 0; i < spec.Count; i++)
            {
                Vector3 pos = Ground(Ring(center, (float)spec.Spread, i, spec.Count), out bool grounded);
                var summon = new MasterSummon
                {
                    masterPrefab = prefab,
                    position = pos,
                    rotation = Facing(pos, player),
                    teamIndexOverride = team,
                    ignoreTeamMemberLimit = true,
                    useAmbientLevel = true,
                    preSpawnSetupCallback = m =>
                    {
                        owned.Add(m);
                        if (elite != null) MakeElite(m, elite);
                    },
                };
                var master = summon.Perform();
                if (!master)
                {
                    failed++;
                    continue;
                }
                owned.Add(master);
                if (spec.Braindead) Braindead(master);
                if (spec.God) God.SetMaster(master, true);
                made.Add(master);
                var body = master.GetBody();
                w.BeginObject();
                w.Name("name"); w.Value(Readiness.Alive(body) ? EventHooks.Clean(body.name) : master.name.Replace("(Clone)", ""));
                w.Name("netId");
                if (Readiness.Alive(body)) w.Value((long)body.netId.Value); else w.Null();
                w.Name("position"); EventHooks.Vec(w, Readiness.Alive(body) ? body.footPosition : pos);
                if (!grounded) { w.Name("grounded"); w.Value(false); }
                w.EndObject();
            }
            w.EndArray();
            if (made.Count == 0)
                throw new ApiException(ErrorKind.PreconditionFailed, "MasterSummon made none of the " + spec.Count + " " + spec.Master + " masters");
            if (spec.As != null) SpawnGroups.Add(spec.As, made);
            var result = (JsonArray)Json.Parse(w.ToString());
            if (failed > 0)
                RunPilotState.Log?.LogWarning("RunPilot: spawn made " + made.Count + " of " + spec.Count + " " + spec.Master + " masters");
            return result;
        }

        static IEnumerable<EliteDef> Elites()
        {
            foreach (var index in EliteCatalog.eliteList)
            {
                var def = EliteCatalog.GetEliteDef(index);
                if (def) yield return def;
            }
        }

        /// <summary>The point the masters stand around: the given point; around a point or the last projectile,
        /// distance toward the player; or distance and bearing from the player's aim, level with the ground.</summary>
        static Vector3 Base(SpawnSpec spec, CharacterBody player)
        {
            switch (spec.Where)
            {
                case SpawnSpec.Place.At:
                    return Vec(spec.At);
                case SpawnSpec.Place.AroundPoint:
                case SpawnSpec.Place.AroundProjectile:
                    Vector3 c;
                    if (spec.Where == SpawnSpec.Place.AroundPoint) c = Vec(spec.At);
                    else c = WatchSets.LastProjectile
                        ?? throw new ApiException(ErrorKind.PreconditionFailed, "no watched projectile has landed yet; arm watch.set first", true);
                    Vector3 toward = Readiness.Alive(player) ? Flat(player.footPosition - c) : Vector3.forward;
                    if (toward == Vector3.zero) toward = Vector3.forward;
                    return c + toward * (float)spec.Distance;
                default:
                    if (!Readiness.Alive(player)) throw new ApiException(ErrorKind.PreconditionFailed, "no player body to measure from; give at", true);
                    Vector3 forward = Readiness.Alive(player.inputBank) ? Flat(player.inputBank.aimDirection) : Vector3.zero;
                    if (forward == Vector3.zero) forward = Flat(player.transform.forward);
                    if (forward == Vector3.zero) forward = Vector3.forward;
                    return player.footPosition + Quaternion.Euler(0f, (float)spec.Bearing, 0f) * forward * (float)spec.Distance;
            }
        }

        /// <summary>Master i of n on a circle of the given radius around center; one master stands on center.</summary>
        static Vector3 Ring(Vector3 center, float radius, int i, int n)
        {
            if (n <= 1 || radius <= 0f) return center;
            float angle = 360f * i / n;
            return center + Quaternion.Euler(0f, angle, 0f) * Vector3.forward * radius;
        }

        /// <summary>The ground below p (world layer), probed from just above it, then from high above.</summary>
        static Vector3 Ground(Vector3 p, out bool grounded)
        {
            if (Physics.Raycast(p + Vector3.up * GroundProbeUp, Vector3.down, out var hit, GroundProbeFar, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)
                || Physics.Raycast(p + Vector3.up * GroundProbeHigh, Vector3.down, out hit, GroundProbeFar, LayerIndex.world.mask, QueryTriggerInteraction.Ignore))
            {
                grounded = true;
                return hit.point;
            }
            grounded = false;
            return p;
        }

        static Quaternion Facing(Vector3 pos, CharacterBody player)
        {
            if (!Readiness.Alive(player)) return Quaternion.identity;
            Vector3 d = Flat(player.footPosition - pos);
            return d == Vector3.zero ? Quaternion.identity : Quaternion.LookRotation(d);
        }

        /// <summary>The elite's equipment plus BoostHp, as DebugToolkit and the combat director give them.</summary>
        static void MakeElite(CharacterMaster master, EliteDef elite)
        {
            var inv = master.inventory;
            if (!inv) return;
            if (elite.eliteEquipmentDef)
            {
                var location = inv.activeEquipmentLocation;
                inv.SetEquipmentIndex(elite.eliteEquipmentDef.equipmentIndex, in location);
            }
            int boost = Mathf.RoundToInt((elite.healthBoostCoefficient - 1f) * 10f);
            if (boost > 0) inv.GiveItemPermanent(RoR2Content.Items.BoostHp.itemIndex, boost);
        }

        /// <summary>Destroys the master's BaseAI components and leaves aiComponents an empty array, never null: the
        /// master loops over it with no null check on body start, damage and death.</summary>
        static void Braindead(CharacterMaster master)
        {
            foreach (var ai in master.GetComponents<BaseAI>()) UnityEngine.Object.Destroy(ai);
            aiComponents.SetValue(master, Array.Empty<BaseAI>());
        }

        static Vector3 Flat(Vector3 v)
        {
            v.y = 0f;
            return v.sqrMagnitude < 1e-8f ? Vector3.zero : v.normalized;
        }

        static Vector3 Vec(double[] a)
        {
            return new Vector3((float)a[0], (float)a[1], (float)a[2]);
        }
    }
}
