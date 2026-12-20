using System;
using EntityStates;
using RoR2;
using RoR2.CharacterAI;
using RoR2.Skills;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Read the active slots, including overrides. Cache the decision only until the body
    /// or a skill changes. No skill is executed and no AI component is attached to the player.</summary>
    internal sealed class EquippedStyle
    {
        CharacterBody owner;
        SkillDef primary, secondary, utility, special;
        CombatStyle current;
        public bool Pistol => primary && primary.activationState.stateType == typeof(EntityStates.Commando.CommandoWeapon.FirePistol2);
        public bool DashSpecial => special && special.activationState.stateType == typeof(EntityStates.Merc.EvisDash);

        public CombatStyle Read(CharacterBody body)
        {
            var slots = body.skillLocator;
            var p = slots ? Definition(slots.primary) : null;
            var s = slots ? Definition(slots.secondary) : null;
            var u = slots ? Definition(slots.utility) : null;
            var x = slots ? Definition(slots.special) : null;
            if (body == owner && p == primary && s == secondary && u == utility && x == special) return current;

            owner = body;
            primary = p;
            secondary = s;
            utility = u;
            special = x;
            string name = BodyCatalog.GetBodyName(body.bodyIndex);
            var attack = Range(p);
            bool standard = p && slots.primary.skillFamily && p == slots.primary.defaultSkillDef;
            double hint = attack == AttackRange.Unknown && p && (!standard || !CombatStyle.Known(name))
                ? DriverDistance(body.bodyIndex, p, standard) : 0;
            var move = u && slots.utility.skillFamily && u == slots.utility.defaultSkillDef && CombatStyle.Known(name)
                ? MovementSkill.Default : Movement(u);
            current = CombatStyle.Resolve(name, attack, Range(s), Range(x), hint, standard, move);
            Events.Emit("autopilot.style", w =>
            {
                w.Name("style"); w.Value(current.Name);
                w.Name("band"); w.Value(current.Band.ToString());
                w.Name("near"); w.Value(current.Near);
                w.Name("far"); w.Value(current.Far);
                w.Name("source"); w.Value(current.Source);
                w.Name("secondary"); w.Value(current.Secondary.ToString());
                w.Name("special"); w.Value(current.Special.ToString());
                w.Name("utility"); w.Value(current.UtilityUse);
            });
            return current;
        }

        // Recheck the live slot before an aerial tap. A mod can override the
        // utility after the last sight sample.
        public static bool MercDash(GenericSkill slot)
        {
            var def = Definition(slot);
            return def && ((slot.skillFamily && def == slot.defaultSkillDef) ||
                def.activationState.stateType == typeof(EntityStates.Merc.FocusedAssaultPrep));
        }

        static SkillDef Definition(GenericSkill slot) => slot ? slot.skillDef : null;

        static AttackRange Range(SkillDef skill)
        {
            var t = skill ? skill.activationState.stateType : null;
            if (t == null) return AttackRange.Unknown;
            // Test specific states first. Some short-range attacks share the general ranged base.
            if (t == typeof(EntityStates.Toolbot.FireBuzzsaw) || t == typeof(EntityStates.Merc.GroundLight)
                || t == typeof(EntityStates.Merc.WhirlwindEntry) || t == typeof(EntityStates.Merc.Uppercut))
                return AttackRange.Melee;
            if (t == typeof(EntityStates.Toolbot.ChargeSpear) || t == typeof(EntityStates.Bandit2.Weapon.Bandit2FireRifle))
                return AttackRange.Long;
            if (t == typeof(EntityStates.Bandit2.Weapon.FireShotgun2)
                || t == typeof(EntityStates.Merc.EvisDash)
                || t == typeof(EntityStates.Commando.CommandoWeapon.FireShotgunBlast)
                || t == typeof(EntityStates.Commando.CommandoWeapon.FireShotgun))
                return AttackRange.Close;
            if (typeof(BasicMeleeAttack).IsAssignableFrom(t) || typeof(BaseMelee).IsAssignableFrom(t))
                return AttackRange.Melee;
            if (typeof(GenericBulletBaseState).IsAssignableFrom(t) || typeof(GenericProjectileBaseState).IsAssignableFrom(t)
                || typeof(EntityStates.Huntress.HuntressWeapon.FireSeekingArrow).IsAssignableFrom(t)
                || typeof(EntityStates.Huntress.BaseBeginArrowBarrage).IsAssignableFrom(t)
                || typeof(EntityStates.Huntress.BaseArrowBarrage).IsAssignableFrom(t)
                || typeof(EntityStates.Bandit2.Weapon.BasePrepSidearmRevolverState).IsAssignableFrom(t)
                || typeof(EntityStates.Bandit2.Weapon.BaseFireSidearmRevolverState).IsAssignableFrom(t)
                || t == typeof(EntityStates.Huntress.HuntressWeapon.FireGlaive)
                || t == typeof(EntityStates.Huntress.HuntressWeapon.ThrowGlaive)
                || t == typeof(EntityStates.Commando.CommandoWeapon.FireBarrage)
                || t == typeof(EntityStates.Commando.CommandoWeapon.PrepBarrage)
                || t == typeof(EntityStates.Bandit2.Weapon.Bandit2FireShiv)
                || t == typeof(EntityStates.Commando.CommandoWeapon.FirePistol2)
                || t == typeof(EntityStates.Toolbot.FireNailgun))
                return AttackRange.Ranged;
            return AttackRange.Unknown;
        }

        static MovementSkill Movement(SkillDef skill)
        {
            var t = skill ? skill.activationState.stateType : null;
            if (t == typeof(EntityStates.Merc.FocusedAssaultPrep)) return MovementSkill.Engage;
            return t != null && (typeof(EntityStates.Huntress.BlinkState).IsAssignableFrom(t) ||
                t == typeof(EntityStates.Commando.DodgeState) || t == typeof(EntityStates.Commando.SlideState))
                ? MovementSkill.Evade : MovementSkill.Unknown;
        }

        // A mod can supply its own AI driver even when the primary uses a custom state.
        // Ignore forbidden skills, traversal drivers and unbounded pursuit distances.
        static double DriverDistance(BodyIndex body, SkillDef skill, bool standard)
        {
            var index = MasterCatalog.FindAiMasterIndexForBody(body);
            var prefab = index.isValid ? MasterCatalog.GetMasterPrefab(index) : null;
            if (!prefab) return 0;
            double exact = 0, general = 0;
            foreach (var d in prefab.GetComponents<AISkillDriver>())
            {
                if (d.skillSlot != SkillSlot.Primary || d.moveTargetType != AISkillDriver.TargetType.CurrentEnemy ||
                    d.buttonPressType == AISkillDriver.ButtonPressType.Abstain || d.forbiddenSkill == skill ||
                    (d.additionalForbiddenSkills != null && Array.IndexOf(d.additionalForbiddenSkills, skill) >= 0) ||
                    !(d.maxDistance >= 2 && d.maxDistance <= 60 && d.minDistance < d.maxDistance)) continue;
                if (d.requiredSkill == skill) exact = Math.Max(exact, d.maxDistance);
                else if (standard && !d.requiredSkill) general = Math.Max(general, d.maxDistance);
            }
            return exact > 0 ? exact : general;
        }
    }
}
