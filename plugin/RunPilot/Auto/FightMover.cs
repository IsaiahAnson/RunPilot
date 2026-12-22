using System;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Plays FightMove's steps (issue 37): it turns "strafe, back off, go back into the zone" into a point
    /// to head for, lets the game's own LocalNavigator bend that round walls and away from cliffs, and sends the
    /// result as a world move direction, jump, sprint and utility presses. Its only output is VirtualInput.
    /// Main thread only.</summary>
    internal sealed class FightMover
    {
        const float PlanEveryS = 0.15f, AheadM = 10f;

        readonly LocalNavigator local = new LocalNavigator();
        readonly FightMove move = new FightMove();
        CharacterBody bound;
        float nextPlan, lastPlan;
        FightStep step;
        bool sprinting, active;
        AssaultHeading assault;
        EntityStateMachine assaultMachine;
        Vector3 assaultMove;
        V3 lastMove;
        Vector3? refuge;
        float coverUntil;
        bool staying;
        public bool SeekingCover => refuge.HasValue;
        /// <summary>The last step gave a cover up. The danger it planned by may be old: look again at once.</summary>
        public bool DroppedCover { get; private set; }
        readonly GroundProbe guard = new GroundProbe();
        readonly NovaProbe novaProbe = new NovaProbe();
        NovaWatch.Charge shelterCharge;
        Danger plannedDanger;
        NovaMove lastFooting;
        float nextFootingSample;
        Vector3 checkedDrift, checkedTarget;
        public EdgeAction Correction { get; private set; }
        public Vector3 Requested { get; private set; }
        public bool Redirected => Correction != EdgeAction.Clear;

        /// <summary>One frame of fight movement against an enemy at enemyAt. Returns the step being played, so
        /// the caller knows whether to hold fire.</summary>
        public FightStep Step(CharacterBody body, Vector3 enemyAt, bool retreat, HoldoutZoneController zone, CombatStyle style, Danger danger, NovaWatch.Charge nova, HurtBox flyer)
        {
            float now = Time.time;
            DroppedCover = false;
            if (body != bound)
            {
                assaultMachine = null;
                bound = body;
                local.SetBody(body);
                nextPlan = 0f;
                lastMove = default;
                refuge = null;
            }
            if (refuge.HasValue && now < coverUntil) shelterCharge?.Observe(body.corePosition);
            if (!active) { active = true; nextPlan = 0f; lastPlan = now - PlanEveryS; }
            bool warning = retreat && danger == Danger.Nova;
            // The charge this cover was chosen for says when to stop there. Look every frame: a run covers 1.5 m
            // in one plan interval, and that is as close as the point counts.
            var follow = !retreat || !refuge.HasValue ? CoverMove.None :
                shelterCharge != null ? shelterCharge.Follow(body, danger != Danger.None && nova != shelterCharge) :
                now < coverUntil ? CoverMove.Walk : CoverMove.None;
            bool stay = follow == CoverMove.Stay;
            // For the step only. A search, the footing check and every report go by the danger that is seen.
            var felt = NovaShelter.Felt(danger, follow, shelterCharge != null);
            // A cover that is given up steers no longer, not even until the next plan is due.
            bool dropped = shelterCharge != null && refuge.HasValue && follow == CoverMove.None;
            if (!dropped && now < nextPlan && danger == plannedDanger && stay == staying)
            {
                // A push between plans can turn a safe strafe into a slide. Refresh only
                // the ground decision, never repeat a jump, roll or attack.
                var heldMotor = body.characterMotor;
                if (heldMotor && heldMotor.isGrounded)
                {
                    var v = heldMotor.velocity;
                    if (LedgeGuard.Recheck(checkedDrift.x, checkedDrift.z, v.x, v.z))
                    {
                        checkedDrift = v;
                        var held = new Vector3((float)lastMove.X, 0, (float)lastMove.Z);
                        var action = guard.Check(body, checkedTarget - body.footPosition, v, true, ref held, Correction);
                        if (action != EdgeAction.Clear)
                        {
                            Correction = action;
                            LastEdge = true;
                            lastMove = new V3(held.x, 0, held.z);
                            if (sprinting) VirtualInput.Buttons.Release(Btn.Sprint);
                            sprinting = step.sprint = false;
                        }
                    }
                }
                // The walker zeroes the move every frame it has nowhere to go, so the plan is sent again.
                VirtualInput.SetMoveWorld(lastMove);
                return Held();
            }
            float dt = Mathf.Clamp(now - lastPlan, 0.02f, 0.5f);
            plannedDanger = danger;
            nextPlan = now + PlanEveryS;
            lastPlan = now;

            Vector3 at = body.transform.position;
            Vector3 to = enemyAt - at;
            to.y = 0f;
            float dist = to.magnitude;
            var view = new FightView
            {
                dist = dist,
                targetDistance = Vector3.Distance(body.corePosition, enemyAt),
                style = style,
                danger = felt,
                hpFrac = body.healthComponent != null ? body.healthComponent.combinedHealthFraction : 1,
                now = now,
                obstructed = local.wasObstructedLastUpdate,
                retreat = retreat,
            };
            // Along the way it was last moving, or toward the enemy when it stands: a dodge with no move goes
            // the way it looks.
            var going = new Vector3((float)lastMove.X, 0f, (float)lastMove.Z);
            view.edgeAhead = EdgeAhead(body, going.sqrMagnitude > 0.0001f ? going : to);
            var skills = body.skillLocator;
            view.utilityReady = skills != null && skills.utility != null && skills.utility.IsReady();
            if (flyer && body.inputBank)
            {
                var offset = flyer.transform.position - body.corePosition;
                view.airTarget = true;
                view.compatibleDash = skills && EquippedStyle.MercDash(skills.utility);
                view.height = offset.y;
                view.alignment = Vector3.Dot(body.inputBank.aimDirection.normalized, offset.normalized);
                view.grounded = body.characterMotor && body.characterMotor.isGrounded;
            }
            if (retreat && style.Melee && skills)
            {
                view.specialReady = skills.special && skills.special.IsReady();
                view.secondaryReady = skills.secondary && skills.secondary.IsReady();
            }
            if (zone != null)
            {
                Vector3 toZone = zone.transform.position - body.corePosition;
                view.zoneRadius = zone.currentRadius;
                view.zoneDist = toZone.magnitude;
            }
            staying = stay;
            // Standing still behind cover also holds fire: some attacks move the body.
            step = stay ? default : move.Next(view);

            if (follow == CoverMove.None) refuge = null;
            DroppedCover = dropped;
            Vector3 target;
            if (stay) target = at;
            else if (step.toZone && zone != null) target = zone.transform.position;
            else
            {
                Vector3 ahead = dist > 0.01f ? to / dist : body.transform.forward;
                if (step.airDash && dist <= .01f)
                    ahead = Vector3.ProjectOnPlane(body.inputBank.aimDirection, Vector3.up).normalized;
                Vector3 side = Vector3.Cross(Vector3.up, ahead);
                Vector3 dir = side * step.strafe + ahead * step.radial;
                target = dir.sqrMagnitude > 0.0001f ? at + dir.normalized * AheadM : at;
                if (!refuge.HasValue && Escape.SeekCover(retreat, danger, nova != null && nova.Over))
                {
                    int metres = 10;
                    if (warning && nova != null) refuge = SurveyNova(body, enemyAt, dir, nova, out metres);
                    if (!refuge.HasValue) refuge = Cover(body, enemyAt, dir, warning ? nova : null);
                    shelterCharge = warning && refuge.HasValue ? nova : null;
                    nova?.Search(enemyAt, refuge, metres);
                    shelterCharge?.Observe(body.corePosition);
                    coverUntil = now + 1.2f;
                }
                // Keep the same destination briefly if the threat disappears behind cover.
                if (refuge.HasValue)
                {
                    target = refuge.Value;
                    step = Escape.Shelter(step, felt);
                }
            }
            var motor = body.characterMotor;
            bool grounded = motor == null || motor.isGrounded;
            Vector3 origin = nova?.Origin ?? enemyAt;
            Vector3 adjustment = default;
            var footing = warning ? novaProbe.Check(body.footPosition, origin, view,
                motor && grounded, refuge.HasValue, out adjustment) : NovaMove.Normal;
            bool positioning = footing != NovaMove.Normal;
            if (positioning)
            {
                target = at + adjustment * (float)NovaFooting.StepM;
                step.sprint = step.jump = step.dodge = false;
            }
            local.targetPosition = target;
            local.allowWalkOffCliff = false;
            local.Update(dt);
            // Only the tested direction has verified ground for the push. Behind cover send no move at all, but
            // let the drift check below brake a slide toward a rim.
            Vector3 mv = stay ? Vector3.zero : positioning ? adjustment : local.moveVector;
            mv.y = 0f;
            // NaN comes back when the target is the body's own position.
            if (float.IsNaN(mv.x) || float.IsNaN(mv.z)) mv = Vector3.zero;
            // Test the navigator's actual output before sending it. Suppressing only jumps
            // and rolls left ordinary strafes free to walk over the rim (#106).
            var drift = motor ? motor.velocity : Vector3.zero;
            Requested = mv;
            checkedTarget = target;
            checkedDrift = drift;
            Correction = guard.Check(body, target - body.footPosition, drift, grounded, ref mv);
            if ((positioning || stay) && Correction == EdgeAction.Turn)
            {
                mv = Vector3.zero;
                Correction = EdgeAction.Stop;
            }
            if (Redirected) step.sprint = step.jump = step.dodge = false;
            lastMove = new V3(mv.x, 0, mv.z);
            VirtualInput.SetMoveWorld(lastMove);
            // The plan may have turned since the look ahead: the new way is looked along too, or the way to the
            // enemy when it stands (a dodge with no move goes the way it looks).
            bool edgeNow = EdgeAhead(body, mv.sqrMagnitude > 0.0001f ? mv : to);
            if (edgeNow) step.jump = step.dodge = false;
            LastEdge = positioning || Redirected || view.edgeAhead || edgeNow;
            if (positioning && (lastFooting == NovaMove.Normal || now >= nextFootingSample))
            {
                nextFootingSample = now + .5f;
                ReportFooting(footing, body.footPosition, origin, mv);
            }
            lastFooting = footing;

            var buttons = VirtualInput.Buttons;
            if (step.sprint != sprinting)
            {
                if (step.sprint) buttons.Hold(Btn.Sprint); else buttons.Release(Btn.Sprint);
                sprinting = step.sprint;
            }
            if (!step.airDash && (step.jump || (local.jumpSpeed > 0f && !LastEdge && !SeekingCover)) && grounded && !buttons.Pending(Btn.Jump)) { buttons.Tap(Btn.Jump); JumpAt = now; }
            if (step.dodge)
            {
                // The camera can still point at the enemy as a retreat begins. Do not let
                // a dash carry the player over the edge in either direction.
                bool unsafeDash = !grounded || mv.sqrMagnitude < 0.0001f ||
                    (style.UtilityLook > FightMove.EdgeLookM && EdgeAhead(body, mv, style.UtilityLook)) ||
                    (body.inputBank && EdgeAhead(body, body.inputBank.aimDirection, style.UtilityLook));
                // Repeat the line check against the current position. Never use a
                // stale sight sample to commit a dash through terrain.
                if (step.airDash)
                    unsafeDash |= !flyer || !flyer.healthComponent || !flyer.healthComponent.alive ||
                        !flyer.healthComponent.body || !flyer.healthComponent.body.isFlying ||
                        buttons.Pending(Btn.Jump) || buttons.Pending(Btn.Special) || buttons.Pending(Btn.Secondary) ||
                        EdgeAhead(body, enemyAt - body.corePosition, style.UtilityLook) ||
                        !AirLanding(body) ||
                        Physics.Linecast(body.corePosition, enemyAt, LayerIndex.world.mask, QueryTriggerInteraction.Ignore);
                var utility = skills ? skills.utility : null;
                bool focused = utility && utility.skillDef &&
                    utility.skillDef.activationState.stateType == typeof(EntityStates.Merc.FocusedAssaultPrep);
                if (focused)
                {
                    var aim = body.inputBank ? body.inputBank.aimDirection : Vector3.zero;
                    unsafeDash |= !utility.stateMachine || !AssaultHeading.Aligned(mv.x, mv.z, aim.x, aim.z);
                    if (!unsafeDash && !step.airDash && !buttons.Pending(Btn.Utility))
                        unsafeDash = !GroundAssault(body, aim, enemyAt);
                }
                if (unsafeDash || buttons.Pending(Btn.Utility)) step.airDash = step.dodge = false;
                else
                {
                    buttons.Tap(Btn.Utility);
                    DodgeAt = now;
                    if (step.airDash)
                    {
                        step.fire = false;
                        var targetBody = flyer.healthComponent.body;
                        Events.Emit("autopilot.airDash", w =>
                        {
                            w.Name("target"); w.Value(BodyCatalog.GetBodyName(targetBody.bodyIndex));
                            w.Name("distance"); w.Value(Math.Round(view.targetDistance, 2));
                            w.Name("height"); w.Value(Math.Round(view.height, 2));
                            w.Name("alignment"); w.Value(Math.Round(view.alignment, 3));
                        });
                    }
                    if (focused)
                    {
                        assaultMachine = utility.stateMachine;
                        assault.Arm(now);
                        assaultMove = mv;
                        ReportAssault(body, "tap");
                    }
                }
            }
            return step;
        }

        /// <summary>For autopilot.fall: when it last tapped jump and the utility skill (game seconds, -1 for never),
        /// the step it is playing and the way it is moving.</summary>
        public float JumpAt { get; private set; } = -1f;
        public float DodgeAt { get; private set; } = -1f;
        public FightStep LastStep { get { return step; } }
        public V3 LastMove { get { return lastMove; } }
        /// <summary>Whether the last plan saw a ledge ahead.</summary>
        public bool LastEdge { get; private set; }

        // A goal or target can change before the skill commits. Suspend tracking
        // even when the walker has taken over. The next plan resumes normal aim.
        public void PreserveDashAim(CharacterBody body)
        {
            if (!assaultMachine) return;
            if (!body || body != bound || !body.inputBank)
            {
                assaultMachine = null;
                return;
            }
            if (!assault.Hold(Time.time, assaultMachine.state is EntityStates.Merc.FocusedAssaultPrep))
            {
                if (assaultMachine.state is EntityStates.Merc.FocusedAssaultDash) ReportAssault(body, "dash");
                assaultMachine = null;
                return;
            }
            LookController.Stop();
        }

        void ReportAssault(CharacterBody body, string phase)
        {
            Events.Emit("autopilot.assault", w =>
            {
                w.Name("phase"); w.Value(phase);
                w.Name("pos"); EventHooks.Vec(w, body.footPosition);
                w.Name("aim"); EventHooks.Vec(w, body.inputBank.aimDirection);
                w.Name("move"); EventHooks.Vec(w, assaultMove);
            });
        }

        void ReportFooting(NovaMove action, Vector3 foot, Vector3 origin, Vector3 intent)
        {
            Events.Emit("autopilot.novaFooting", w =>
            {
                w.Name("action"); w.Value(action.ToString());
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("origin"); EventHooks.Vec(w, origin);
                w.Name("distance"); w.Value(Math.Round(Vector3.ProjectOnPlane(foot - origin, Vector3.up).magnitude, 2));
                w.Name("requested"); EventHooks.Vec(w, Requested);
                w.Name("intent"); EventHooks.Vec(w, intent);
                w.Name("correction"); w.Value(Correction.ToString());
            });
        }

        static bool GroundAssault(CharacterBody body, Vector3 aim, Vector3 enemyAt)
        {
            var foot = body.footPosition;
            var target = enemyAt - body.corePosition;
            Vector3 probe = foot;
            double? Height(V3 offset)
            {
                probe = foot + new Vector3((float)offset.X, 0, (float)offset.Z);
                const float up = 10f;
                if (!Physics.Raycast(probe + Vector3.up * up, Vector3.down, out var hit,
                    up + (float)FightMove.EdgeDropM + 2, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)
                    || hit.normal.y < .65f) return null;
                return hit.point.y - foot.y;
            }
            var decision = AssaultLanding.Check(new V3(aim.x, aim.y, aim.z),
                new V3(target.x, target.y, target.z), Height);
            Events.Emit("autopilot.assaultCheck", w =>
            {
                w.Name("decision"); w.Value(decision.ToString());
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("aim"); EventHooks.Vec(w, aim);
                if (decision != AssaultDecision.Clear && decision != AssaultDecision.Turning)
                {
                    w.Name("probe"); EventHooks.Vec(w, probe);
                }
            });
            return decision == AssaultDecision.Clear;
        }

        static bool AirLanding(CharacterBody body)
        {
            var foot = body.footPosition;
            var aim = body.inputBank.aimDirection.normalized;
            bool Supported(V3 offset)
            {
                var start = foot + new Vector3((float)offset.X, (float)offset.Y + 2, (float)offset.Z);
                return Physics.Raycast(start, Vector3.down, out var hit,
                    (float)offset.Y + 2 + (float)FightMove.EdgeDropM, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)
                    && hit.normal.y >= .65f && hit.point.y - foot.y <= FightMove.EdgeDropM;
            }
            return FightMove.AirLanding(new V3(aim.x, aim.y, aim.z), Supported);
        }

        // A movement special can follow the previous aim while the look controller turns.
        // Probe both rays and reject a dash from midair or a known edge.
        public bool ClearForDash(CharacterBody body, Vector3 target, double look)
        {
            if (LastEdge || !body.characterMotor || !body.characterMotor.isGrounded || !body.inputBank) return false;
            Vector3 dir = target - body.corePosition;
            dir.y = 0;
            return dir.sqrMagnitude > .001f && !EdgeAhead(body, dir, look) &&
                !EdgeAhead(body, body.inputBank.aimDirection, look);
        }

        // During a nova or laser windup, prefer nearby cover on the same floor to
        // running straight over the rim. Only try points with an unobstructed walk.
        // Keep surveying all rings after a selection for a matching comparison.
        static Vector3? SurveyNova(CharacterBody body, Vector3 boss, Vector3 away, NovaWatch.Charge charge, out int selected)
        {
            selected = 10;
            if (away.sqrMagnitude < .0001f) return null;
            var at = body.corePosition;
            var foot = body.footPosition;
            var coverage = charge.Coverage;
            float speed = body.moveSpeed, now = Time.time;
            int mask = LayerIndex.world.mask;
            const QueryTriggerInteraction ignore = QueryTriggerInteraction.Ignore;
            Vector3? Passes(int metres, double degrees)
            {
                var dir = Quaternion.Euler(0, (float)degrees, 0) * away.normalized;
                var point = at + dir * metres;
                coverage.Probe(point.x, point.y, point.z);
                if (!Physics.Raycast(foot + dir * metres + Vector3.up * 3, Vector3.down,
                    out var floor, 6, mask, ignore)) return null;
                float rise = floor.point.y - foot.y;
                if (!NovaCoverage.Walkable(rise, floor.normal.y)) return null;
                point.y += rise;
                if ((boss - point).sqrMagnitude < (boss - at).sqrMagnitude * .65f ||
                    !Physics.Linecast(boss, point, mask, ignore) ||
                    !Physics.Linecast(charge.Origin, point, mask, ignore) ||
                    Physics.Linecast(at, point, mask, ignore) ||
                    EdgeAhead(body, dir, 10)) return null;
                coverage.Pass(point.x, point.y, point.z, now, speed, metres);
                return point;
            }
            // A chosen cover switches the footing check off, so its own floor is checked for the push first.
            return NovaShelter.Choose<Vector3>(speed, Passes,
                point => NovaProbe.RoomBehindCover(point - at + foot, charge.Origin), out selected);
        }

        /// <summary>The standard 10 m search. charge is the tracked Nova it is for, or null for any other danger.</summary>
        static Vector3? Cover(CharacterBody body, Vector3 boss, Vector3 away, NovaWatch.Charge charge)
        {
            if (away.sqrMagnitude < 0.0001f) return null;
            var at = body.corePosition;
            var foot = body.footPosition;
            int mask = LayerIndex.world.mask;
            const QueryTriggerInteraction ignore = QueryTriggerInteraction.Ignore;
            Vector3 Way(double degrees) => Quaternion.Euler(0, (float)degrees, 0) * away.normalized;
            Vector3? Standing(double degrees)
            {
                var point = at + Way(degrees) * 10;
                if (Physics.Linecast(at, point, mask, ignore)) return null;
                // The way to the point is clear at this height, so the floor is below it, as deep as EdgeAhead allows.
                double? floor = Physics.Raycast(point, Vector3.down, out var hit, at.y - foot.y + (float)FightMove.EdgeDropM,
                    mask, ignore) ? hit.point.y : (double?)null;
                point.y = (float)NovaShelter.StandY(at.y, foot.y, floor);
                return (boss - point).sqrMagnitude < (boss - at).sqrMagnitude * .65f ? (Vector3?)null : point;
            }
            // As in SurveyNova: a chosen cover switches the footing check off.
            Func<Vector3, bool> room = null;
            if (charge != null) room = point => NovaProbe.RoomBehindCover(point - at + foot, charge.Origin);
            return NovaShelter.Fallback<Vector3>(Standing, point => Physics.Linecast(boss, point, mask, ignore),
                degrees => EdgeAhead(body, Way(degrees), 10), room);
        }

        /// <summary>Whether the ground drops away within FightMove.EdgeLookM of the body along dir: no ground
        /// within EdgeDropM below the body's feet at a sample on the way. A wall or ground that rises
        /// past head height on the way ends the look: it stops a roll too, and a ray that starts inside rock sees
        /// no ground under it. Something low on the way (the teleporter's rim, a rock) does not: a roll from the
        /// middle of the teleporter went over the plateau's edge 9 m off when it did.</summary>
        internal static bool EdgeAhead(CharacterBody body, Vector3 dir, double look = FightMove.EdgeLookM,
            double depth = FightMove.EdgeDropM)
        {
            dir.y = 0f;
            if (dir.sqrMagnitude < 0.0001f) return false;
            dir.Normalize();
            Vector3 foot = body.footPosition;
            const float up = 3f;
            Vector3 knee = foot + Vector3.up, head = foot + Vector3.up * up;
            int samples = Math.Max(4, (int)Math.Ceiling(look / 4));
            for (int i = 1; i <= samples; i++)
            {
                float d = (float)(look * i / samples);
                if (Physics.Linecast(knee, knee + dir * d, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)
                    && Physics.Linecast(head, head + dir * d, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)) return false;
                Vector3 from = foot + dir * d + Vector3.up * up;
                if (!Physics.Raycast(from, Vector3.down, up + (float)depth, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)) return true;
            }
            return false;
        }

        /// <summary>A point 20 m along the planned move, for looking where it runs. Null with no body or no move.</summary>
        public Vector3? Ahead()
        {
            if (!bound) return null;
            var d = new Vector3((float)lastMove.X, 0f, (float)lastMove.Z);
            if (d.sqrMagnitude < 0.0001f) return null;
            return bound.corePosition + d.normalized * 20f;
        }

        /// <summary>Between plans the last step holds, without its one-off presses.</summary>
        FightStep Held()
        {
            var s = step;
            s.airDash = s.jump = s.dodge = false;
            return s;
        }

        /// <summary>The fight is over or paused: sprint up. The move direction is the next walker's to set.</summary>
        public void Stop()
        {
            if (!active) return;
            active = false;
            refuge = null;
            shelterCharge = null;
            staying = false;
            plannedDanger = Danger.None;
            lastFooting = NovaMove.Normal;
            Correction = EdgeAction.Clear;
            if (sprinting) VirtualInput.Buttons.Release(Btn.Sprint);
            sprinting = false;
        }

        /// <summary>The body is gone or the stage is changing.</summary>
        public void Release()
        {
            Stop();
            bound = null;
            local.SetBody(null);
        }
    }
}
