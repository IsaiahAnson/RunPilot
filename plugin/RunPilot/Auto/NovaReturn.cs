using System;
using EntityStates.VagrantMonster;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Only the visible Vagrant and movement already approved by the walker are inputs.
    /// No impact observations or hidden enemy positions drive this decision.</summary>
    internal static class NovaReturn
    {
        static ChargeMegaNova active;
        static NovaSlot issued;

        public static NovaReply Read(CharacterBody body, HurtBox target, ChargeMegaNova charge,
            EquippedStyle equipped, CombatStyle style, FightMover mover, FightStep step, bool canTap)
        {
            if (!target || !target.healthComponent || charge == null || !charge.outer ||
                charge.outer.state != charge || !step.sprint || mover.FailedSearch != charge) return default;
            var boss = target.healthComponent.body;
            if (!boss || boss.gameObject != charge.outer.gameObject || !target.healthComponent.alive) return default;

            var at = body.corePosition;
            if (Physics.Linecast(at, target.transform.position, LayerIndex.world.mask, QueryTriggerInteraction.Ignore))
                return default;
            var to = boss.transform.position - at;
            var mv = mover.LastMove;
            var skills = body.skillLocator;
            var view = new NovaReply
            {
                Visible = true, Retreat = true, Danger = Danger.Nova, Cover = mover.SeekingCover,
                Edge = mover.LastEdge, SearchFailed = mover.FailedSearch == charge,
                Distance = to.magnitude, Radius = ChargeMegaNova.novaRadius,
                Duration = boss.attackSpeed > 0 ? ChargeMegaNova.baseDuration / boss.attackSpeed : 0,
                SprintSpeed = body.moveSpeed * (body.isSprinting ? 1 : body.sprintingSpeedMultiplier),
                Outward = mv.X * to.x + mv.Z * to.z < 0,
                Evasive = mover.LastStep.dodge || VirtualInput.Buttons.Pending(Btn.Utility),
                Pistol = equipped.Pistol,
                Sword = equipped.Sword,
                Secondary = style.Secondary, Special = style.Special
            };
            if (view.Sword)
            {
                var shape = target.collider;
                if (shape && shape.enabled && (shape is SphereCollider || shape is CapsuleCollider || shape is BoxCollider))
                    view.Contact = Vector3.Distance(at, shape.ClosestPoint(at));
                view.SecondaryReady = canTap && skills && skills.secondary && skills.secondary.IsReady() &&
                    !VirtualInput.Buttons.Pending(Btn.Secondary);
                view.SpecialReady = canTap && !equipped.DashSpecial && skills && skills.special && skills.special.IsReady() &&
                    !VirtualInput.Buttons.Pending(Btn.Special);
            }
            return view;
        }

        static ChargeMegaNova lastCharge;
        static string lastReason;

        public static void Clear()
        {
            active = lastCharge = null;
            issued = NovaSlot.None;
            lastReason = null;
        }

        public static void Decision(ChargeMegaNova charge, NovaReply view, string reason)
        {
            if (charge == null || (charge == lastCharge && reason == lastReason)) return;
            try
            {
                if (!charge.outer || charge.outer.state != charge) return;
                lastCharge = charge;
                lastReason = reason;
                Events.Emit("autopilot.novaDecision", w =>
                {
                    w.Name("reason"); w.Value(reason);
                    if (!view.Visible) return;
                    w.Name("distance"); w.Value(Math.Round(view.Distance, 2));
                    w.Name("sprintReach"); w.Value(Math.Round(view.SprintReach, 2));
                    w.Name("radius"); w.Value(Math.Round(view.Radius, 2));
                    if (!view.Sword) return;
                    w.Name("contact"); if (view.Contact.HasValue) w.Value(Math.Round(view.Contact.Value, 2)); else w.Null();
                    w.Name("secondary"); w.Value(view.Secondary.ToString());
                    w.Name("secondaryReady"); w.Value(view.SecondaryReady);
                    w.Name("special"); w.Value(view.Special.ToString());
                    w.Name("specialReady"); w.Value(view.SpecialReady);
                });
            }
            catch (Exception e) { EventHooks.Warn("autopilot.novaDecision", e); }
        }

        public static void Note(ChargeMegaNova charge, NovaSlot slot, NovaReply view)
        {
            if (slot == NovaSlot.None) charge = null;
            if (active == charge && issued == slot) return;
            active = charge;
            issued = slot;
            Events.Emit("autopilot.novaReply", w =>
            {
                w.Name("slot"); w.Value(slot.ToString());
                if (slot == NovaSlot.None) return;
                w.Name("distance"); w.Value(Math.Round(view.Distance, 2));
                w.Name("sprintReach"); w.Value(Math.Round(view.SprintReach, 2));
                w.Name("radius"); w.Value(Math.Round(view.Radius, 2));
                w.Name("contact"); if (view.Contact.HasValue) w.Value(Math.Round(view.Contact.Value, 2)); else w.Null();
            });
        }

        // Only direct player reports on the same Vagrant during this charge and reply window.
        // Keep the reported source separate from the requested slot: a projectile can already be in flight.
        public static void Hit(DamageReport report)
        {
            if (active == null) return;
            try
            {
                if (!active.outer || active.outer.state != active || !report.victimBody ||
                    report.victimBody.gameObject != active.outer.gameObject || report.damageInfo == null ||
                    !(report.damageDealt > 0)) return;
                string source = report.damageInfo.damageType.damageSource.ToString();
                double amount = Math.Round(report.damageDealt, 2);
                Events.Emit("autopilot.novaDamage", w =>
                {
                    w.Name("source"); w.Value(source);
                    w.Name("damage"); w.Value(amount);
                });
            }
            catch (Exception e) { EventHooks.Warn("autopilot.novaDamage", e); }
        }
    }
}
