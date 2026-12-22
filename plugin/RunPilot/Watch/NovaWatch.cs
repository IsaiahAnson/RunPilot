using System;
using System.Collections.Generic;
using EntityStates.VagrantMonster;
using HarmonyLib;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Read-only, main-thread observations. Detonate runs synchronously during FireMegaNova.OnEnter,
    /// before the state postfix. A charge belongs to one state machine, even with two Vagrants present.</summary>
    internal static class NovaWatch
    {
        internal sealed class Charge
        {
            public readonly NovaSample Sample = new NovaSample();
            public readonly NovaCoverage Coverage = new NovaCoverage();
            public readonly List<NovaRoute> Plans = new List<NovaRoute>();
            public Vector3? PlannedFrom;
            Vector3? destination;
            public bool Detonated;
            /// <summary>Where the charge was last seen. It never follows a Vagrant that is out of sight.</summary>
            public Vector3 Origin;
            public ChargeMegaNova State;
            /// <summary>No blast will come from it any more. Its machine is gone with a Vagrant that was removed.</summary>
            public bool Over => NovaShelter.Over(Detonated, Sample.BrokenOff, State.outer);

            public bool Matches(CharacterBody body) => body && State.outer &&
                State.outer.state == State && State.outer.gameObject == body.gameObject;

            public void Search(Vector3 origin, Vector3? target, int metres)
            {
                Sample.Search(target.HasValue);
                destination = target;
                if (!target.HasValue) return;
                PlannedFrom = origin;
                Plans.Add(new NovaRoute(metres, Time.time));
            }

            // Use the threat point that selected this route even after sight is lost.
            public void Observe(Vector3 core)
            {
                if (Plans.Count == 0 || !PlannedFrom.HasValue || !destination.HasValue) return;
                Plans[Plans.Count - 1].Observe(Time.time, Vector3.Distance(core, destination.Value),
                    Blocked(PlannedFrom.Value, core));
            }

            /// <summary>Whether to go on to the cover chosen for this charge, stay behind it or drop it. Sight of the
            /// Vagrant usually ends behind cover, before the blast does.</summary>
            public CoverMove Follow(CharacterBody player, bool otherWarning)
            {
                if (!destination.HasValue || !player) return CoverMove.None;
                var core = player.corePosition;
                float metres = Vector3.Distance(core, destination.Value), now = Time.time;
                // The head too: a body half behind a rock can still be hit.
                bool blocked = NovaShelter.Arrived(metres) && Blocked(Origin, core) &&
                    Blocked(Origin, core + Vector3.up * .5f);
                var motor = player.characterMotor;
                return Plans[Plans.Count - 1].Follow(now, metres, now - Sample.SeenAt, Over,
                    motor && motor.isGrounded, otherWarning, blocked);
            }

            static bool Blocked(Vector3 from, Vector3 to) =>
                Physics.Linecast(from, to, LayerIndex.world.mask, QueryTriggerInteraction.Ignore);
        }

        sealed class Impact
        {
            public Impact Previous;
            public GameObject Boss;
            public HealthComponent Player;
            public NovaSample Sample;
            public NovaCoverage Coverage;
            public List<NovaRoute> Plans;
            public float At;
            public float Radius, Distance;
            public bool CoreBlocked;
            public bool? PlannedBlocked, SurfaceBlocked;
            public double? Lead;
            public bool Tracked;
        }

        static readonly Dictionary<EntityStateMachine, Charge> charges = new Dictionary<EntityStateMachine, Charge>();
        static Impact active;
        const string Kind = "autopilot.novaImpact";

        public static void Install(Harmony h)
        {
            string error = null;
            try
            {
                h.Patch(RunPilot.Bind.Method(PluginRows.NovaDetonate),
                    prefix: new HarmonyMethod(typeof(NovaWatch), nameof(Begin)),
                    finalizer: new HarmonyMethod(typeof(NovaWatch), nameof(End)));
            }
            catch (Exception e) { error = e.Message; }
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("nova_impact", error == null, error ?? "detonation observer installed"));
        }

        public static void Clear() => charges.Clear();

        /// <summary>A state machine has entered a new state: a charge starts, or the one it had is over without a blast.
        /// At a detonation Begin has already taken the charge out, inside the blast state's OnEnter.</summary>
        public static void Entered(EntityStateMachine machine, EntityStates.EntityState state)
        {
            if (charges.TryGetValue(machine, out var tracked))
            {
                tracked.Sample.Enter(state is ChargeMegaNova, state is FireMegaNova);
                if (tracked.Sample.BrokenOff) charges.Remove(machine);
            }
            if (state is ChargeMegaNova charge) Start(machine, charge);
        }

        static void Start(EntityStateMachine machine, ChargeMegaNova state)
        {
            if (VirtualInput.Owner == InputOwner.Autopilot && machine) charges[machine] = new Charge { State = state };
        }

        public static Charge See(EntityStateMachine machine)
        {
            if (!charges.TryGetValue(machine, out var charge)) return null;
            charge.Origin = machine.transform.position;
            charge.Sample.See(Time.time);
            return charge;
        }

        static void Begin(FireMegaNova __instance, out Impact __state)
        {
            __state = null;
            if (VirtualInput.Owner != InputOwner.Autopilot) return;
            try
            {
                var machine = __instance.outer;
                bool tracked = charges.TryGetValue(machine, out var charge);
                charges.Remove(machine);
                if (tracked) charge.Detonated = true;
                var player = GameReads.PlayerBody();
                if (!player || !player.healthComponent || !player.healthComponent.alive) return;
                var origin = machine.transform.position;
                var core = player.corePosition;
                int mask = LayerIndex.world.mask;
                var sample = charge?.Sample ?? new NovaSample();
                var impact = new Impact
                {
                    Previous = active, Boss = machine.gameObject, Player = player.healthComponent,
                    Radius = __instance.novaRadius, Distance = Vector3.Distance(origin, core),
                    Sample = sample, Tracked = tracked, Lead = Time.time - sample.SeenAt,
                    Coverage = charge?.Coverage, Plans = charge?.Plans, At = Time.time,
                    CoreBlocked = Physics.Linecast(origin, core, mask, QueryTriggerInteraction.Ignore)
                };
                if (charge?.PlannedFrom is Vector3 planned)
                    impact.PlannedBlocked = Physics.Linecast(planned, core, mask, QueryTriggerInteraction.Ignore);
                // The game tests its nearest eligible hurt box. A single main hurt box is only a diagnostic.
                var hurt = player.mainHurtBox;
                if (hurt && hurt.collider && hurt.collider.Raycast(new Ray(origin, hurt.transform.position - origin),
                    out var contact, impact.Radius))
                    impact.SurfaceBlocked = Physics.Linecast(origin, contact.point, mask, QueryTriggerInteraction.Collide);
                active = __state = impact;
            }
            catch (Exception e) { EventHooks.Warn(Kind, e); }
        }

        public static void Blast(BlastAttack.HitPoint[] hits, GameObject attacker)
        {
            var current = active;
            if (current == null || !ReferenceEquals(attacker, current.Boss) || hits == null) return;
            try
            {
                bool found = false;
                foreach (var point in hits)
                    if (point.hurtBox && ReferenceEquals(point.hurtBox.healthComponent, current.Player))
                    {
                        found = true;
                        break;
                    }
                current.Sample.Blast(found);
            }
            catch (Exception e) { EventHooks.Warn(Kind, e); }
        }

        // Called only for player damage. A second Vagrant or an interrupted
        // charge on the same machine must not inherit the report.
        public static void Outgoing(DamageReport report)
        {
            if (charges.Count == 0 || VirtualInput.Owner != InputOwner.Autopilot) return;
            try
            {
                foreach (var charge in charges.Values)
                    if (charge.Matches(report.victimBody)) charge.Sample.Outgoing(report.damageDealt);
            }
            catch (Exception e) { EventHooks.Warn(Kind, e); }
        }

        public static void Damage(DamageReport report)
        {
            var current = active;
            if (current == null) return;
            try
            {
                var info = report.damageInfo;
                if (ReferenceEquals(report.victim, current.Player) && info != null &&
                    ReferenceEquals(info.attacker, current.Boss) && ReferenceEquals(info.inflictor, current.Boss) &&
                    info.damageType.damageSource == DamageSource.Special)
                    current.Sample.Report(report.damageDealt);
            }
            catch (Exception e) { EventHooks.Warn(Kind, e); }
        }

        // A void finalizer leaves the game's exception untouched and always closes the observation scope.
        static void End(Impact __state, Exception __exception)
        {
            if (__state == null) return;
            active = __state.Previous;
            if (__exception != null) return;
            try
            {
                var i = __state;
                var s = i.Sample;
                Events.Emit(Kind, w =>
                {
                    w.Name("radius"); w.Value(Math.Round(i.Radius, 2));
                    w.Name("distance"); w.Value(Math.Round(i.Distance, 2));
                    w.Name("coreBlocked"); w.Value(i.CoreBlocked);
                    w.Name("surfaceBlocked"); if (i.SurfaceBlocked is bool surface) w.Value(surface); else w.Null();
                    w.Name("plannedBlocked"); if (i.PlannedBlocked is bool planned) w.Value(planned); else w.Null();
                    w.Name("tracked"); w.Value(i.Tracked);
                    w.Name("leadS"); if (i.Lead is double lead) w.Value(Math.Round(lead, 2)); else w.Null();
                    w.Name("searches"); if (i.Tracked) w.Value(s.Searches); else w.Null();
                    w.Name("routes"); if (i.Tracked) w.Value(s.Routes); else w.Null();
                    if (i.Plans != null)
                    {
                        w.Name("plans"); w.BeginArray();
                        foreach (var plan in i.Plans)
                        {
                            w.BeginObject();
                            w.Name("metres"); w.Value(plan.Metres);
                            w.Name("samples"); w.Value(plan.Samples);
                            w.Name("arrivalS"); if (plan.ArrivalS is double a) w.Value(Math.Round(a, 3)); else w.Null();
                            w.Name("blockedS"); if (plan.BlockedS is double b) w.Value(Math.Round(b, 3)); else w.Null();
                            w.EndObject();
                        }
                        w.EndArray();
                    }
                    if (i.Tracked && s.SeenAt.HasValue)
                    {
                        w.Name("primaryRequested"); w.Value(s.PrimaryRequested);
                        w.Name("outgoingReports"); w.Value(s.OutgoingReports);
                        w.Name("outgoingDamage"); w.Value(Math.Round(s.OutgoingDamage, 2));
                    }
                    if (i.Coverage is NovaCoverage c)
                    {
                        w.Name("probes"); w.Value(c.Probes);
                        w.Name("probeCells"); w.Value(c.Cells);
                        w.Name("passing"); w.Value(c.Passing);
                        w.Name("shelterCells"); w.Value(c.Sheltered);
                        w.Name("withinWalk"); w.Value(c.WithinWalk);
                        w.Name("beforeImpact"); w.Value(c.BeforeImpact(i.At));
                        w.Name("shortCells"); w.Value(c.ShortCells);
                        w.Name("tenCells"); w.Value(c.TenCells);
                        w.Name("unknownSpeed"); w.Value(c.UnknownSpeed);
                    }
                    w.Name("blasts"); w.Value(s.Blasts);
                    w.Name("hit"); if (s.Hit is bool hit) w.Value(hit); else w.Null();
                    w.Name("reports"); w.Value(s.Reports);
                    w.Name("damage"); if (s.Damage is double damage) w.Value(Math.Round(damage, 2)); else w.Null();
                });
            }
            catch (Exception e) { EventHooks.Warn(Kind, e); }
        }
    }
}
