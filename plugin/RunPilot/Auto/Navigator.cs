using System;
using RoR2;
using RoR2.CharacterAI;
using RoR2.Navigation;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    internal enum NavResult { Arrived, Moving, Stuck, NoPath }

    /// <summary>Walks the player's body to a point through the game's ground node graph (design 9.10). It asks the
    /// navigation system for an agent, feeds it the body's and the goal's positions, and turns the next waypoint
    /// into a world move direction and the agent's jump into jump taps. Its only output is VirtualInput. The one
    /// walker for act's move_to and interact and for the autopilot. Main thread only; Dispose gives the agent back.</summary>
    internal sealed class Navigator : IDisposable
    {
        /// <summary>Stuck windows in a row before a walk gives up.</summary>
        const int GiveUpAfter = 4;
        const float SprintBeyondM = 10f, VerticalReachM = 4f;

        BroadNavigationSystem.Agent agent;
        bool hasAgent;
        CharacterBody agentBody;
        readonly StuckDetector stuck = new StuckDetector();
        int stucks;
        bool sprinting;

        /// <summary>How many times the walk has been stuck since it last moved on.</summary>
        public int Stucks { get { return stucks; } }

        /// <summary>One frame of walking toward goal. Arrived within withinM metres (level distance, and no more than
        /// a jump apart in height) stops the body. Stuck and NoPath come after four stuck windows in a row.</summary>
        public NavResult Step(CharacterBody body, Vector3 goal, double withinM)
        {
            if (body == null) { Stop(); return NavResult.Moving; }
            Vector3 foot = body.footPosition;
            Vector3 flat = goal - foot;
            float dy = Mathf.Abs(flat.y);
            flat.y = 0f;
            if (flat.magnitude <= withinM && dy <= VerticalReachM)
            {
                Stop();
                stucks = 0;
                stuck.Reset();
                return NavResult.Arrived;
            }

            Bind(body);
            Vector3 next = goal;
            bool reachable = true;
            float jump = 0f;
            if (hasAgent)
            {
                agent.currentPosition = foot;
                agent.goalPosition = goal;
                var o = agent.output;
                if (o.nextPosition.HasValue) next = o.nextPosition.Value;
                reachable = o.targetReachable;
                jump = o.desiredJumpVelocity;
            }
            Vector3 dir = next - foot;
            dir.y = 0f;
            if (dir.sqrMagnitude < 0.04f) { dir = goal - foot; dir.y = 0f; }
            dir.Normalize();
            VirtualInput.SetMoveWorld(new V3(dir.x, 0, dir.z));

            bool far = flat.magnitude > SprintBeyondM;
            if (far != sprinting)
            {
                if (far) VirtualInput.Buttons.Hold(Btn.Sprint); else VirtualInput.Buttons.Release(Btn.Sprint);
                sprinting = far;
            }
            var motor = body.characterMotor;
            bool grounded = motor == null || motor.isGrounded;
            if (jump > 0f && grounded && !VirtualInput.Buttons.Pending(Btn.Jump)) VirtualInput.Buttons.Tap(Btn.Jump);

            if (stuck.Update(foot.x, foot.y, foot.z, Time.time))
            {
                stucks++;
                if (hasAgent) agent.InvalidatePath();
                if (grounded && !VirtualInput.Buttons.Pending(Btn.Jump)) VirtualInput.Buttons.Tap(Btn.Jump);
                if (stucks >= GiveUpAfter)
                {
                    stucks = 0;
                    return reachable ? NavResult.Stuck : NavResult.NoPath;
                }
            }
            return NavResult.Moving;
        }

        /// <summary>No move and no sprint; the agent is kept for the next step.</summary>
        public void Stop()
        {
            VirtualInput.SetMoveWorld(new V3(0, 0, 0));
            if (sprinting) VirtualInput.Buttons.Release(Btn.Sprint);
            sprinting = false;
        }

        void Bind(CharacterBody body)
        {
            if (hasAgent && agentBody == body) return;
            Return();
            try
            {
                BaseAI.nodeGraphNavigationSystem.RequestAgent(ref agent);
                agent.ConfigureFromBody(body);
                agent.enabled = true;
                hasAgent = true;
                agentBody = body;
            }
            catch (Exception)
            {
                // A stage without a ground node graph: walk the straight line.
                hasAgent = false;
                agentBody = null;
            }
        }

        void Return()
        {
            if (!hasAgent) return;
            hasAgent = false;
            agentBody = null;
            try { BaseAI.nodeGraphNavigationSystem.ReturnAgent(ref agent); } catch (Exception) { }
        }

        public void Dispose()
        {
            Stop();
            Return();
        }
    }
}
