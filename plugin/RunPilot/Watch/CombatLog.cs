using System;
using System.Runtime.CompilerServices;
using RoR2;
using RoR2.Projectile;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Feeds the damage ledger: one hit per damage report the server raises, whoever dealt it. Once an
    /// attacker, a victim and an inflictor have been seen, a hit allocates nothing. Main thread.</summary>
    internal static class CombatLog
    {
        static readonly DamageLedger ledger = new DamageLedger();
        static readonly NameIds inflictors = new NameIds();

        /// <summary>Called for every report. A failure here is logged once and never costs the caller its own event.</summary>
        public static void Hit(DamageReport r)
        {
            try { Add(r); }
            catch (Exception e) { EventHooks.Warn("damage ledger", e); }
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
