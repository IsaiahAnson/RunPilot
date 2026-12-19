using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Keep the link chosen at takeoff. The agent can advance to
    /// another node before the body has reached the first one.</summary>
    internal sealed class LinkFlight
    {
        JumpLanding plan;
        Vector3 target;
        float began;
        bool airborne, interrupted, spent;
        public bool Active { get; private set; }
        public bool Steering => Active && airborne && (plan.Extra || interrupted);

        public void Reset() => Active = false;

        public void Begin(JumpLanding prediction, Vector3 end, Vector3 foot, float now)
        {
            plan = prediction;
            target = end;
            began = now;
            airborne = interrupted = spent = false;
            Active = true;
            Report("takeoff", foot, now);
        }

        // Called before a change of combat target can stop the walker or
        // spend a movement skill. Never postpone an emergency response.
        public Goal Update(CharacterBody body, Goal wanted, bool idle, Danger danger, float now, out bool replan)
        {
            replan = false;
            var motor = body.characterMotor;
            Vector3 foot = body.footPosition;
            Vector3 delta = target - foot;
            float distance = new Vector2(delta.x, delta.z).magnitude;
            float age = now - began;
            if (motor.isGrounded && airborne)
            {
                bool missed = JumpLanding.Missed(distance, -delta.y);
                Report(missed ? "miss" : "landed", foot, now);
                Active = false;
                replan = plan.Replan(interrupted, missed);
                return wanted;
            }
            if (!plan.Hold(age, wanted, danger, idle) || (motor.isGrounded && age > .25f))
            {
                Report("released", foot, now);
                Active = false;
                replan = airborne;
                return wanted;
            }
            airborne |= !motor.isGrounded;
            if (wanted == Goal.Fight && !interrupted)
            {
                interrupted = true;
                Report("combat", foot, now);
            }
            if (airborne && motor.jumpCount > 0 && motor.jumpCount < body.maxJumpCount &&
                plan.TakeExtra(motor.velocity.y, delta.y, distance, spent) && !VirtualInput.Buttons.Pending(Btn.Jump))
            {
                VirtualInput.Buttons.Tap(Btn.Jump);
                spent = true;
                Report("extra", foot, now);
            }
            return Goal.GoToTeleporter;
        }

        public Vector3 Heading(Vector3 foot, Vector3 velocity, float now)
        {
            Vector3 toward = target - foot - velocity * (float)plan.Lead(now - began);
            toward.y = 0;
            return toward.sqrMagnitude < .25f ? Vector3.zero : toward.normalized;
        }

        void Report(string phase, Vector3 foot, float now)
        {
            Events.Emit("autopilot.link", w =>
            {
                w.Name("phase"); w.Value(phase);
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("target"); EventHooks.Vec(w, target);
                w.Name("predictedS"); w.Value(System.Math.Round(plan.Seconds, 2));
                w.Name("elapsedS"); w.Value(System.Math.Round(now - began, 2));
                w.Name("extra"); w.Value(plan.Extra);
                w.Name("interrupted"); w.Value(interrupted);
            });
        }
    }
}
