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
        V3 lastMove;
        Vector3? refuge;
        float coverUntil;
        Vector3 novaOrigin, visibleOrigin;
        readonly NovaHold hold = new NovaHold();
        float coverStart;
        int novaRange;
        Danger planned;
        bool notedRejoin, occluded;
        readonly NovaSweep sweep = new NovaSweep();
        public bool SeekingCover => refuge.HasValue;
        public bool Redirected { get; private set; }

        /// <summary>One frame of fight movement against an enemy at enemyAt. Returns the step being played, so
        /// the caller knows whether to hold fire.</summary>
        public FightStep Step(CharacterBody body, Vector3 enemyAt, bool retreat, HoldoutZoneController zone, CombatStyle style, Danger danger,
            NovaWatch.Charge nova, Vector3? visibleNovaOrigin, float expectedBlast)
        {
            float now = Time.time;
            if (body != bound)
            {
                bound = body;
                local.SetBody(body);
                nextPlan = 0f;
                lastMove = default;
                refuge = null;
                novaRange = 0;
                hold.Clear();
                sweep.Reset();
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
                targetDistance = Vector3.Distance(body.corePosition, enemyAt),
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
            view.edgeAhead = EdgeAhead(body, going.sqrMagnitude > 0.0001f ? going : to);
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
            step = move.Next(view);

            // Measure the real walk against the threat position seen at selection.
            // A lost target alone is not evidence of a wall between them.
            if (refuge.HasValue && novaRange > 0 && !occluded && now <= coverUntil &&
                Physics.Linecast(novaOrigin, body.corePosition, LayerIndex.world.mask, QueryTriggerInteraction.Ignore))
            {
                NoteRefuge("occluded", now);
                occluded = true;
            }
            if (!retreat || now >= coverUntil) refuge = null;
            if (!retreat || danger != Danger.Nova) sweep.Reset();
            Vector3 target;
            if (step.toZone && zone != null) target = zone.transform.position;
            else
            {
                Vector3 ahead = dist > 0.01f ? to / dist : body.transform.forward;
                Vector3 side = Vector3.Cross(Vector3.up, ahead);
                Vector3 dir = side * step.strafe + ahead * step.radial;
                target = dir.sqrMagnitude > 0.0001f ? at + dir.normalized * AheadM : at;
                if (!refuge.HasValue && Escape.SeekCover(retreat, danger))
                {
                    refuge = Cover(body, enemyAt, dir, danger, visibleNovaOrigin, out int range);
                    nova?.Search(enemyAt, refuge.HasValue);
                    coverUntil = now + NovaHold.WalkSeconds;
                    hold.Clear();
                    planned = danger;
                    notedRejoin = occluded = false;
                    novaRange = danger == Danger.Nova ? range : 0;
                    if (novaRange > 0)
                    {
                        novaOrigin = enemyAt;
                        visibleOrigin = visibleNovaOrigin.Value;
                        hold.Plan(now, expectedBlast);
                        coverStart = now;
                        NoteRefuge("selected", now);
                    }
                }
                // Keep the same destination briefly if the threat disappears behind cover.
                if (refuge.HasValue)
                {
                    target = refuge.Value;
                    step.sprint = true;
                    step.fire = false;
                    step.jump = step.dodge = false;
                }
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
            var drift = motor ? motor.velocity : Vector3.zero;
            drift.y = 0;
            double probe = Escape.Probe(drift.magnitude);
            // A turn does not instantly cancel lateral velocity. Check both directions
            // while there is still ground to brake against, including a return to zone.
            bool braking = Escape.Brake(drift.magnitude, grounded && drift.sqrMagnitude > 16 &&
                EdgeAhead(body, drift, probe), grounded);
            bool blocked = mv.sqrMagnitude > 0.0001f && EdgeAhead(body, mv, probe);
            Redirected = blocked || braking;
            if (braking)
            {
                var reverse = -drift.normalized;
                mv = EdgeAhead(body, reverse, probe) ? Vector3.zero : reverse;
                step.sprint = step.jump = step.dodge = false;
            }
            else if (blocked)
            {
                var left = Vector3.Cross(Vector3.up, mv);
                int turn = Escape.Turn(false, !EdgeAhead(body, left, probe), !EdgeAhead(body, -left, probe), !EdgeAhead(body, -mv, probe));
                mv = turn == 90 ? left : turn == -90 ? -left : turn == 180 ? -mv : Vector3.zero;
                step.dodge = step.jump = false;
            }
            lastMove = new V3(mv.x, 0, mv.z);
            VirtualInput.SetMoveWorld(lastMove);
            // The plan may have turned since the look ahead: the new way is looked along too, or the way to the
            // enemy when it stands (a dodge with no move goes the way it looks).
            bool edgeNow = EdgeAhead(body, mv.sqrMagnitude > 0.0001f ? mv : to);
            if (edgeNow) step.jump = step.dodge = false;
            LastEdge = Redirected || view.edgeAhead || edgeNow;

            var buttons = VirtualInput.Buttons;
            if (step.sprint != sprinting)
            {
                if (step.sprint) buttons.Hold(Btn.Sprint); else buttons.Release(Btn.Sprint);
                sprinting = step.sprint;
            }
            if ((step.jump || (local.jumpSpeed > 0f && !LastEdge && !SeekingCover)) && grounded && !buttons.Pending(Btn.Jump)) { buttons.Tap(Btn.Jump); JumpAt = now; }
            if (step.dodge)
            {
                // The camera can still point at the enemy as a retreat begins. Do not let
                // a dash carry the player over the edge in either direction.
                bool unsafeDash = !grounded || mv.sqrMagnitude < 0.0001f ||
                    (style.UtilityLook > FightMove.EdgeLookM && EdgeAhead(body, mv, style.UtilityLook)) ||
                    (body.inputBank && EdgeAhead(body, body.inputBank.aimDirection, style.UtilityLook));
                if (unsafeDash) step.dodge = false;
                else if (!buttons.Pending(Btn.Utility)) { buttons.Tap(Btn.Utility); DodgeAt = now; }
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
            return dir.sqrMagnitude > .001f && !EdgeAhead(body, dir, look) &&
                !EdgeAhead(body, body.inputBank.aimDirection, look);
        }

        // Stop only while the player is actually shielded from both remembered positions. Recheck
        // terrain every frame. Neither an old occlusion nor the disappearance of the target suffices.
        public bool HoldNova(CharacterBody body, float now, in WorldView view, Goal goal, Danger danger)
        {
            if (!refuge.HasValue || planned != Danger.Nova) return false;
            bool wasHolding = hold.Active;
            int mask = LayerIndex.world.mask;
            bool sheltered = body && body == bound && body.characterMotor && body.characterMotor.isGrounded &&
                !LastEdge && danger == Danger.None &&
                Physics.Linecast(novaOrigin, body.corePosition, mask, QueryTriggerInteraction.Ignore) &&
                Physics.Linecast(visibleOrigin, body.corePosition, mask, QueryTriggerInteraction.Ignore);
            if (sheltered)
            {
                var drift = body.characterMotor.velocity;
                drift.y = 0;
                if (drift.sqrMagnitude > 1 && EdgeAhead(body, drift, Escape.Probe(drift.magnitude))) sheltered = false;
            }
            if (!hold.Hold(now, sheltered, view, goal, danger))
            {
                if (wasHolding)
                {
                    NoteRefuge("released", now);
                    refuge = null;
                    nextPlan = 0;
                }
                return false;
            }
            if (!wasHolding)
            {
                if (!occluded) NoteRefuge("occluded", now);
                occluded = true;
                NoteRefuge("sheltered", now);
            }
            if (sprinting) VirtualInput.Buttons.Release(Btn.Sprint);
            sprinting = false;
            step = default;
            lastMove = default;
            VirtualInput.SetMoveWorld(lastMove);
            return true;
        }

        // Keep following an accepted route during a rejoin request. The walker will retest ledges
        // on every plan as usual, and coverUntil is never moved by this check.
        public bool FinishNova(CharacterBody body, float now)
        {
            if (!NovaSweep.FinishRoute(body && body == bound, refuge.HasValue, planned, coverUntil - now))
                return false;
            if (!notedRejoin)
            {
                NoteRefuge("rejoinDeferred", now);
                notedRejoin = true;
            }
            return true;
        }

        void NoteRefuge(string phase, float now)
        {
            Events.Emit("autopilot.novaCover", w =>
            {
                w.Name("phase"); w.Value(phase);
                w.Name("metres"); w.Value(novaRange);
                w.Name("elapsed"); w.Value(Math.Round(now - coverStart, 2));
            });
        }

        // A visible charging Vagrant has a body origin as well as the targeted hurt box.
        // Both lines must be blocked from the proposed position. Never read a hidden boss.
        Vector3? Cover(CharacterBody body, Vector3 boss, Vector3 away, Danger danger,
            Vector3? visibleNovaOrigin, out int range)
        {
            range = 0;
            if (away.sqrMagnitude < 0.0001f) return null;
            bool nova = danger == Danger.Nova;
            var at = body.corePosition;
            int mask = LayerIndex.world.mask;
            int close = 0, footing = 0, exposed = 0, blocked = 0, edge = 0;
            float selected = 0;
            Vector3? result = null;
            foreach (int metres in Escape.CoverDistances(danger))
            {
                int count = nova ? sweep.Count(metres) : 9;
                for (int i = 0; i < count; i++)
                {
                    float degrees = nova ? sweep.Angle(i, metres) : ((i + 1) / 2) * (i % 2 == 0 ? 45 : -45);
                    var dir = Quaternion.Euler(0, degrees, 0) * away.normalized;
                    var point = at + dir * metres;
                    if (nova)
                    {
                        var foot = body.footPosition + dir * metres;
                        if (!Physics.Raycast(foot + Vector3.up * 3, Vector3.down, out var floor, 6, mask,
                            QueryTriggerInteraction.Ignore) || !NovaSweep.Walkable(floor.point.y - foot.y, floor.normal.y))
                        { footing++; continue; }
                        point.y += floor.point.y - foot.y;
                    }
                    if ((boss - point).sqrMagnitude < (boss - at).sqrMagnitude * .65f) { close++; continue; }
                    if (!Physics.Linecast(boss, point, mask, QueryTriggerInteraction.Ignore) ||
                        (nova && (!visibleNovaOrigin.HasValue ||
                            !Physics.Linecast(visibleNovaOrigin.Value, point, mask, QueryTriggerInteraction.Ignore))))
                    { exposed++; continue; }
                    if (Physics.Linecast(at, point, mask, QueryTriggerInteraction.Ignore)) { blocked++; continue; }
                    // Keep the full ledge margin, even for a 4 m sprint.
                    if (EdgeAhead(body, dir, 10)) { edge++; continue; }
                    range = metres;
                    selected = degrees;
                    result = point;
                    break;
                }
                if (result.HasValue) break;
            }
            if (nova)
            {
                int chosen = range;
                bool offset = sweep.Offset;
                sweep.Finish(result.HasValue);
                Events.Emit("autopilot.novaSearch", w =>
                {
                    w.Name("offset"); w.Value(offset);
                    w.Name("metres"); w.Value(chosen);
                    w.Name("angle"); if (chosen > 0) w.Value(selected); else w.Null();
                    w.Name("footing"); w.Value(footing);
                    w.Name("tooClose"); w.Value(close);
                    w.Name("exposed"); w.Value(exposed);
                    w.Name("blocked"); w.Value(blocked);
                    w.Name("edge"); w.Value(edge);
                });
            }
            return result;
        }

        /// <summary>Whether the ground drops away within FightMove.EdgeLookM of the body along dir: no ground
        /// within EdgeDropM below the body's feet at a sample on the way. A wall or ground that rises
        /// past head height on the way ends the look: it stops a roll too, and a ray that starts inside rock sees
        /// no ground under it. Something low on the way (the teleporter's rim, a rock) does not: a roll from the
        /// middle of the teleporter went over the plateau's edge 9 m off when it did.</summary>
        static bool EdgeAhead(CharacterBody body, Vector3 dir, double look = FightMove.EdgeLookM)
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
                if (!Physics.Raycast(from, Vector3.down, up + (float)FightMove.EdgeDropM, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)) return true;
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
            s.jump = s.dodge = false;
            return s;
        }

        /// <summary>The fight is over or paused: sprint up. The move direction is the next walker's to set.</summary>
        public void Stop()
        {
            if (!active) return;
            active = false;
            hold.Clear();
            sweep.Reset();
            refuge = null;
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
