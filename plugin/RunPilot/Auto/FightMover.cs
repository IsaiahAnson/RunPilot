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

        /// <summary>One frame of fight movement against an enemy at enemyAt. Returns the step being played, so
        /// the caller knows whether to hold fire.</summary>
        public FightStep Step(CharacterBody body, Vector3 enemyAt, bool retreat, HoldoutZoneController zone)
        {
            float now = Time.time;
            if (body != bound)
            {
                bound = body;
                local.SetBody(body);
                nextPlan = 0f;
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
            if (zone != null)
            {
                Vector3 toZone = zone.transform.position - at;
                toZone.y = 0f;
                view.zoneRadius = zone.currentRadius;
                view.zoneDist = toZone.magnitude;
            }
            step = move.Next(view);

            Vector3 target;
            if (step.toZone && zone != null) target = zone.transform.position;
            else
            {
                Vector3 ahead = dist > 0.01f ? to / dist : body.transform.forward;
                Vector3 side = Vector3.Cross(Vector3.up, ahead);
                Vector3 dir = side * step.strafe + ahead * step.radial;
                target = dir.sqrMagnitude > 0.0001f ? at + dir.normalized * AheadM : at;
            }
            local.targetPosition = target;
            local.allowWalkOffCliff = false;
            local.Update(dt);
            Vector3 mv = local.moveVector;
            mv.y = 0f;
            // NaN comes back when the target is the body's own position.
            if (float.IsNaN(mv.x) || float.IsNaN(mv.z)) mv = Vector3.zero;
            lastMove = new V3(mv.x, 0, mv.z);
            VirtualInput.SetMoveWorld(lastMove);
            // The plan may have turned since the look ahead: the new way is looked along too, or the way to the
            // enemy when it stands (a dodge with no move goes the way it looks).
            bool edgeNow = EdgeAhead(body, mv.sqrMagnitude > 0.0001f ? mv : to);
            if (edgeNow) step.jump = step.dodge = false;
            LastEdge = view.edgeAhead || edgeNow;

            var buttons = VirtualInput.Buttons;
            if (step.sprint != sprinting)
            {
                if (step.sprint) buttons.Hold(Btn.Sprint); else buttons.Release(Btn.Sprint);
                sprinting = step.sprint;
            }
            var motor = body.characterMotor;
            bool grounded = motor == null || motor.isGrounded;
            if ((step.jump || (local.jumpSpeed > 0f && !view.edgeAhead && !edgeNow)) && grounded && !buttons.Pending(Btn.Jump)) { buttons.Tap(Btn.Jump); JumpAt = now; }
            if (step.dodge && !buttons.Pending(Btn.Utility)) { buttons.Tap(Btn.Utility); DodgeAt = now; }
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

        /// <summary>Whether the ground drops away within FightMove.EdgeLookM of the body along dir: no ground
        /// within EdgeDropM below the body's feet at one of four points on the way. A wall or ground that rises
        /// past head height on the way ends the look: it stops a roll too, and a ray that starts inside rock sees
        /// no ground under it. Something low on the way (the teleporter's rim, a rock) does not: a roll from the
        /// middle of the teleporter went over the plateau's edge 9 m off when it did.</summary>
        static bool EdgeAhead(CharacterBody body, Vector3 dir)
        {
            dir.y = 0f;
            if (dir.sqrMagnitude < 0.0001f) return false;
            dir.Normalize();
            Vector3 foot = body.footPosition;
            const float up = 3f;
            Vector3 knee = foot + Vector3.up, head = foot + Vector3.up * up;
            for (int i = 1; i <= 4; i++)
            {
                float d = (float)(FightMove.EdgeLookM * i / 4);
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
