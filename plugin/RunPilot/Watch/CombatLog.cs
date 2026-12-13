using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using RoR2;
using RoR2.Projectile;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The damage ledger and its windows (PROTOCOL section 5, damage.window): one hit per damage report the
    /// server raises, whoever dealt it. Once an attacker, a victim and an inflictor have been seen, a hit allocates
    /// nothing. Main thread.</summary>
    internal static class CombatLog
    {
        sealed class Names : IHitNames
        {
            public string Body(int index) { return BodyCatalog.GetBodyName((BodyIndex)index); }
            public string Skill(int tag) { return ((DamageSource)tag).ToString(); }
            public string Inflictor(int id) { return inflictors.Name(id); }
            public string Dot(int index) { return index < 0 ? null : ((DotController.DotIndex)index).ToString(); }
        }

        static readonly DamageLedger ledger = new DamageLedger();
        static readonly NameIds inflictors = new NameIds();
        static readonly Names names = new Names();
        static readonly SortedSet<int> gods = new SortedSet<int>();          // a body index * 2, + 1 for the player's own body
        static readonly Windows windows = new Windows(WriteContent, Events.T);
        static long lost;

        /// <summary>Called for every report. A hit that can't be read never costs the caller its own event: it's logged
        /// once and counted as lost, so the window doesn't pass for a whole one.</summary>
        public static void Hit(DamageReport r)
        {
            try { Add(r); }
            catch (Exception e)
            {
                lost++;
                EventHooks.Warn("damage ledger", e);
            }
        }

        /// <summary>Closes the open window at t: its rows go out as one damage.window event, also when there are none,
        /// and the next window starts empty.</summary>
        public static void Cut(string name, double t)
        {
            NoteGods();
            JsonObject closed;
            try { closed = windows.Cut(name, t); }
            finally
            {
                ledger.Clear();
                inflictors.Trim();
                lost = 0;
                gods.Clear();
                NoteGods();                    // who is in god mode now starts the next window that way
            }
            Events.Emit("damage.window", w =>
            {
                foreach (var key in closed.Keys)
                {
                    w.Name(key);
                    w.Value(closed[key]);
                }
            });
        }

        /// <summary>combat.read: the open window so far and the closed ones still in memory.</summary>
        public static JsonValue Read()
        {
            if (Edges.Problem != null) throw new ApiException(ErrorKind.Internal, "no damage windows in this game: " + Edges.Problem);
            NoteGods();
            var w = new JsonWriter();
            windows.Write(w, Events.T);
            return Json.Parse(w.ToString());
        }

        /// <summary>Adds every body in god mode now to the window's god list. It runs every fixed tick: the game raises no
        /// report for a hit on such a body, so the window has to remember who was in god mode, however short that was.</summary>
        public static void NoteGods()
        {
            var player = GameReads.PlayerBody();
            var bodies = CharacterBody.readOnlyInstancesList;
            for (int i = 0; i < bodies.Count; i++)
            {
                var body = bodies[i];
                if (body == null || body.healthComponent == null || !body.healthComponent.godMode) continue;
                gods.Add((int)body.bodyIndex * 2 + (body == player ? 1 : 0));
            }
        }

        static void WriteContent(JsonWriter w)
        {
            w.Name("rows"); ledger.WriteRows(w, names);
            w.Name("truncated"); w.Value(ledger.Truncated);
            w.Name("lost"); w.Value(lost);
            w.Name("god");
            w.BeginArray();
            foreach (int god in gods)
            {
                w.BeginObject();
                w.Name("body"); w.Value(names.Body(god >> 1));
                w.Name("player"); w.Value((god & 1) != 0);
                w.EndObject();
            }
            w.EndArray();
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Add(DamageReport r)
        {
            var info = r.damageInfo;
            if (info == null) return;
            var player = GameReads.FirstLocalUser()?.cachedMaster;
            var key = new HitKey
            {
                Attacker = (int)r.attackerBodyIndex,
                Victim = (int)r.victimBodyIndex,
                Inflictor = Inflictor(info.inflictor),
                Dot = (int)r.dotType,
                Skill = (byte)info.damageType.damageSource,
                ByPlayer = player != null && (r.attackerMaster == player || r.attackerOwnerMaster == player),
                OnPlayer = player != null && r.victimMaster == player,
                Crit = info.crit,
            };
            var hit = new Hit
            {
                Dealt = r.damageDealt,
                Raw = info.damage,
                ToHealth = r.effectiveDamageToHealth,
                Proc = info.procCoefficient,
                Killed = Killed(r),
            };
            ledger.Add(key, hit);
        }

        /// <summary>The game raises the report before it deals with a death: it's a kill when the health is gone and
        /// none of the two things that put it back to 1 applies.</summary>
        static bool Killed(DamageReport r)
        {
            var body = r.victimBody;
            return body != null && r.victim != null && !r.victim.alive && (body.bodyFlags & CharacterBody.BodyFlags.Buddha) == 0
                && !body.HasBuff(DLC2Content.Buffs.SoulSurge);
        }

        /// <summary>What dealt the hit. A projectile is known by its prefab; most other hits name the attacker's own
        /// object, and some name nothing.</summary>
        static int Inflictor(UnityEngine.GameObject o)
        {
            if (o == null) return NameIds.None;
            int instance = o.GetInstanceID();
            if (inflictors.TryObject(instance, out int id)) return id;
            int prefab = o.TryGetComponent<ProjectileController>(out var projectile) ? projectile.catalogIndex : -1;
            if (prefab < 0) return inflictors.AddObject(instance, o.name);
            return inflictors.TryProjectile(prefab, out id) ? id : inflictors.AddProjectile(prefab, o.name);
        }
    }
}
