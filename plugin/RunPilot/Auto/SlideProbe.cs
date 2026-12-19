using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    // A body handed to the walker on a steep bank may never have a
    // grounded frame. Probe back toward the upper floor before steering.
    internal sealed class SlideProbe
    {
        static readonly float[] Angles = { 0, 30, -30, 60, -60 };
        bool active, tried, jumped, blinked;
        Vector3 origin, target, heading;
        float started, settling = -1;

        public void Reset()
        {
            active = tried = false;
            settling = -1;
        }

        public bool Step(CharacterBody body, Vector3 foot, float slope, float now, bool eligible,
            bool intentional, bool dropping, out Vector3 move, out bool tap)
        {
            var motor = body.characterMotor;
            move = default;
            tap = false;
            if (SlideRecovery.Contact(motor.isGrounded, motor.isGrounded && active && blinked && Blinking(body)))
            {
                if (active)
                {
                    Vector3 offset = foot - origin;
                    bool landed = SlideRecovery.Landed(Vector3.Dot(offset, heading),
                        Vector3.Cross(heading, offset).y, offset.y, blinked);
                    Report(landed ? "landed" : "miss", foot);
                }
                Reset();
                return false;
            }
            if (!eligible || dropping || (active && now - started > 1.4f))
            {
                if (active) Report("released", foot);
                active = false;
                return false;
            }
            if (!active)
            {
                var v = motor.velocity;
                Vector3 drift = new Vector3(v.x, 0, v.z);
                bool settle = !intentional && SlideRecovery.Settle(v.y, drift.magnitude, settling < 0 ? 0 : now - settling);
                if (tried || (!settle && !SlideRecovery.Check(eligible, motor.isGrounded, intentional, dropping, v.y, drift.magnitude)) ||
                    VirtualInput.Buttons.Pending(Btn.Jump) || VirtualInput.Buttons.Pending(Btn.Utility)) return false;
                jumped = motor.jumpCount < body.maxJumpCount;
                if (!jumped && !HasBlink(body)) return false;
                if (!FindFloor(foot, settle ? (Vector3?)null : drift.normalized, slope, body.maxJumpHeight)) return false;
                if (settle)
                {
                    // No direction yet. Do not start sprinting or spend a skill.
                    if (settling < 0) settling = now;
                    return true;
                }
                active = tried = true;
                started = now;
                origin = foot;
                blinked = false;
                tap = jumped;
                Report("start", foot);
            }
            if (!jumped && !blinked)
            {
                if (now - started > .2f || !HasBlink(body) || (foot - origin).sqrMagnitude > 2.25f)
                {
                    Report("released", foot);
                    active = false;
                    return false;
                }
                move = heading;
                if (SlideRecovery.CanBlink(now - started, Vector3.Dot(body.inputBank.moveVector, heading),
                    (foot - origin).magnitude, body.moveSpeed) && !VirtualInput.Buttons.Pending(Btn.Utility))
                {
                    VirtualInput.Buttons.Tap(Btn.Utility);
                    blinked = true;
                    Report("blink", foot);
                }
                return true;
            }
            Vector3 toward = target - foot;
            toward.y = 0;
            move = toward.sqrMagnitude > .25f ? toward.normalized : Vector3.zero;
            return true;
        }

        static bool Blinking(CharacterBody body)
        {
            foreach (var machine in body.GetComponents<EntityStateMachine>())
                if (machine && machine.state is EntityStates.Huntress.MiniBlinkState) return true;
            return false;
        }

        static bool HasBlink(CharacterBody body)
        {
            var slot = body.skillLocator ? body.skillLocator.utility : null;
            return slot && slot.skillDef && body.inputBank && slot.IsReady() && body.moveSpeed <= 8 &&
                slot.skillDef.activationState.stateType == typeof(EntityStates.Huntress.MiniBlinkState);
        }

        bool FindFloor(Vector3 foot, Vector3? drift, float slope, float jump)
        {
            int mask = LayerIndex.world.mask;
            const QueryTriggerInteraction ignore = QueryTriggerInteraction.Ignore;
            if (!Physics.Raycast(foot + Vector3.up, Vector3.down, out var hit, 2.6f, mask, ignore)) return false;
            var downhill = new Vector3(hit.normal.x, 0, hit.normal.z).normalized;
            if (!SlideRecovery.OnFace(hit.normal.y, slope, foot.y - hit.point.y,
                drift.HasValue ? Vector3.Dot(drift.Value, downhill) : (double?)null)) return false;
            if (Physics.Raycast(foot + downhill * 4 + Vector3.up, Vector3.down, 1 + (float)FightMove.EdgeDropM,
                mask, ignore)) return false;
            if (!drift.HasValue) return true;
            // Mini Blink can carry past the near shelf. Check another
            // twelve metres along the same line for walls and drops.
            int end = jumped ? 4 : 16;
            foreach (float angle in Angles)
            {
                var back = Quaternion.Euler(0, angle, 0) * -downhill;
                if (Physics.Raycast(foot + Vector3.up, back, end, mask, ignore)) continue;
                for (int d = 2; d <= end; d += d < 4 ? 1 : 2)
                {
                    Vector3 at = foot + Vector3.up * 2.5f + back * d;
                    if (!Physics.Raycast(at, Vector3.down, out var floor, 8.5f, mask, ignore) ||
                        !SlideRecovery.Support(floor.normal.y, floor.point.y - foot.y, jump, d > 4)) break;
                    if (d == 4) target = floor.point;
                    if (d == end) { heading = back; return true; }
                }
            }
            return false;
        }

        void Report(string phase, Vector3 foot)
        {
            Events.Emit("autopilot.slide", w =>
            {
                w.Name("phase"); w.Value(phase);
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("target"); EventHooks.Vec(w, target);
                w.Name("jumped"); w.Value(jumped);
            });
        }
    }
}
