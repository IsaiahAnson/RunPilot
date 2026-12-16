using System;
using System.Collections.Generic;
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
        V3 lastMove;
        Vector3? refuge;
        float coverUntil;
        Danger plannedDanger;
        bool sheltered;
        public bool SeekingCover => refuge.HasValue && sheltered;
        public bool Redirected { get; private set; }

        /// <summary>One frame of fight movement against an enemy at enemyAt. Returns the step being played, so
        /// the caller knows whether to hold fire.</summary>
        public FightStep Step(CharacterBody body, Vector3 enemyAt, bool retreat, HoldoutZoneController zone, CombatStyle style, Danger danger,
            List<Vector3> contacts, bool pressure, double contact, HurtBox flyer)
        {
            float now = Time.time;
            if (body != bound)
            {
                bound = body;
                local.SetBody(body);
                nextPlan = 0f;
                lastMove = default;
                refuge = null;
            }
            if (!active) { active = true; nextPlan = 0f; lastPlan = now - PlanEveryS; }
            if (now < nextPlan)
            {
                // The walker zeroes the move every frame it has nowhere to go, so the plan is sent again.
                VirtualInput.SetMoveWorld(lastMove);
                return Held();
            }
            float dt = Mathf.Clamp(now - lastPlan, 0.02f, 0.5f);
            nextPlan = now + PlanEveryS;
            lastPlan = now;

            Vector3 at = body.transform.position;
            Vector3 to = enemyAt - at;
            to.y = 0f;
            float dist = to.magnitude;
            var view = new FightView
            {
                dist = dist,
                targetDistance = contact > 0 ? contact : Vector3.Distance(body.corePosition, enemyAt),
                style = style,
                danger = danger,
                hpFrac = body.healthComponent != null ? body.healthComponent.combinedHealthFraction : 1,
                now = now,
                obstructed = local.wasObstructedLastUpdate,
                retreat = retreat,
            };
            // Along the way it was last moving, or toward the enemy when it stands: a dodge with no move goes
            // the way it looks.
            var going = new Vector3((float)lastMove.X, 0f, (float)lastMove.Z);
            view.edgeAhead = CliffGuard.EdgeAhead(body, going.sqrMagnitude > 0.0001f ? going : to);
            var skills = body.skillLocator;
            view.utilityReady = skills != null && skills.utility != null && skills.utility.IsReady();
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
            if (flyer && body.inputBank)
            {
                var offset = flyer.transform.position - body.corePosition;
                view.airTarget = true;
                view.height = offset.y;
                view.alignment = Vector3.Dot(offset.normalized, body.inputBank.aimDirection.normalized);
            }
            step = move.Next(view);

            if (!retreat || now >= coverUntil || (danger != Danger.None && plannedDanger != danger)
                || (refuge.HasValue && (body.corePosition - refuge.Value).sqrMagnitude < 2))
                refuge = null;
            Vector3 target;
            if (step.toZone && zone != null) target = zone.transform.position;
            else
            {
                Vector3 ahead = dist > 0.01f ? to / dist : body.transform.forward;
                Vector3 side = Vector3.Cross(Vector3.up, ahead);
                Vector3 dir = side * step.strafe + ahead * step.radial;
                target = dir.sqrMagnitude > 0.0001f ? at + dir.normalized * AheadM : at;
                if (!refuge.HasValue && retreat && (pressure || Escape.SeekCover(retreat, danger) || view.hpFrac < .5)
                    && (now >= coverUntil || danger != plannedDanger))
                {
                    refuge = Destination(body, enemyAt, dir, danger, contacts, zone, out sheltered);
                    plannedDanger = danger;
                    coverUntil = now + (sheltered ? 1.2f : .55f);
                }
                // Only an active warning can interrupt a counter to reach shelter.
                if (refuge.HasValue) target = refuge.Value;
                if (SeekingCover) step = Escape.Shelter(step, danger);
            }
            local.targetPosition = target;
            local.allowWalkOffCliff = false;
            local.Update(dt);
            Vector3 mv = local.moveVector;
            mv.y = 0f;
            // NaN comes back when the target is the body's own position.
            if (float.IsNaN(mv.x) || float.IsNaN(mv.z)) mv = Vector3.zero;
            // Test the navigator's actual output before sending it. Suppressing only jumps
            // and rolls left ordinary strafes free to walk over the rim (#106).
            var motor = body.characterMotor;
            bool grounded = motor == null || motor.isGrounded;
            Vector3 preferred = zone && danger == Danger.None ? zone.transform.position - at : target - at;
            Redirected = CliffGuard.Steer(body, preferred, ref mv);
            if (Redirected) step.sprint = step.jump = step.dodge = false;
            lastMove = new V3(mv.x, 0, mv.z);
            VirtualInput.SetMoveWorld(lastMove);
            // The plan may have turned since the look ahead: the new way is looked along too, or the way to the
            // enemy when it stands (a dodge with no move goes the way it looks).
            bool edgeNow = CliffGuard.EdgeAhead(body, mv.sqrMagnitude > 0.0001f ? mv : to);
            if (edgeNow) step.jump = step.dodge = false;
            LastEdge = Redirected || view.edgeAhead || edgeNow;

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
                    (style.UtilityLook > FightMove.EdgeLookM && CliffGuard.EdgeAhead(body, mv, style.UtilityLook)) ||
                    (body.inputBank && CliffGuard.EdgeAhead(body, body.inputBank.aimDirection, style.UtilityLook));
                if (step.airDash && (!flyer || !ClearForDash(body, flyer.transform.position, style.UtilityLook)))
                    unsafeDash = true;
                if (unsafeDash || buttons.Pending(Btn.Utility)) step.dodge = false;
                else
                {
                    buttons.Tap(Btn.Utility);
                    DodgeAt = now;
                    if (step.airDash)
                    {
                        step.fire = false;
                        var targetBody = flyer.healthComponent ? flyer.healthComponent.body : null;
                        Events.Emit("autopilot.airDash", w =>
                        {
                            w.Name("target"); w.Value(targetBody ? BodyCatalog.GetBodyName(targetBody.bodyIndex) : "");
                            w.Name("distance"); w.Value(Math.Round(view.targetDistance, 1));
                            w.Name("height"); w.Value(Math.Round(view.height, 1));
                            w.Name("alignment"); w.Value(Math.Round(view.alignment, 3));
                        });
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

        // A movement special can follow the previous aim while the look controller turns.
        // Probe both rays and reject a dash from midair or a known edge.
        public bool ClearForDash(CharacterBody body, Vector3 target, double look)
        {
            if (LastEdge || !body.characterMotor || !body.characterMotor.isGrounded || !body.inputBank) return false;
            Vector3 dir = target - body.corePosition;
            dir.y = 0;
            return dir.sqrMagnitude > .001f && !CliffGuard.EdgeAhead(body, dir, look) &&
                !CliffGuard.EdgeAhead(body, body.inputBank.aimDirection, look);
        }

        // Sample two rings a few times per second. Require both a clear walk and
        // continuous ground. A nearby second threat can make otherwise good cover lethal.
        static Vector3? Destination(CharacterBody body, Vector3 threat, Vector3 away, Danger danger,
            List<Vector3> contacts, HoldoutZoneController zone, out bool sheltered)
        {
            sheltered = false;
            if (away.sqrMagnitude < .0001f) return null;
            var at = body.corePosition;
            int mask = LayerIndex.world.mask;
            var forward = away.normalized;
            float range = Vector3.Distance(threat, at);
            double best = double.NegativeInfinity;
            Vector3? destination = null;
            for (int i = 0; i < 8; i++)
            {
                var dir = Quaternion.Euler(0, 45 * i, 0) * forward;
                for (int distance = 6; distance <= 12; distance += 6)
                {
                    var point = at + dir * distance;
                    if (Physics.Linecast(at, point, mask, QueryTriggerInteraction.Ignore)) break;
                    bool hidden = Physics.Linecast(threat, point, mask, QueryTriggerInteraction.Ignore);
                    float room = 24;
                    foreach (var other in contacts)
                    {
                        if ((other - threat).sqrMagnitude < 1) continue;
                        room = Mathf.Min(room, Vector3.Distance(other, point));
                    }
                    double zoneFrac = zone && zone.currentRadius > 0 ?
                        Vector3.Distance(point, zone.transform.position) / zone.currentRadius : 0;
                    double score = Escape.Score(danger, hidden, Vector3.Dot(forward, dir),
                        Vector3.Distance(threat, point) - range, room, zoneFrac);
                    if (score <= best || CliffGuard.EdgeAhead(body, dir, distance)) continue;
                    best = score;
                    destination = point;
                    sheltered = hidden;
                }
            }
            return destination;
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
            coverUntil = 0;
            Redirected = false;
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
