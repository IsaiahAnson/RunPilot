using System;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    internal static class CliffGuard
    {
        // Check momentum as well as intent. A strafe cannot cancel an existing
        // slide at once. If both turns have ground, prefer the one toward the goal.
        internal static bool Steer(CharacterBody body, Vector3 preferred, ref Vector3 move)
        {
            var motor = body.characterMotor;
            var drift = motor ? motor.velocity : Vector3.zero;
            drift.y = 0;
            double speed = drift.magnitude;
            double probe = Escape.Probe(speed);
            if (Escape.Brake(speed, speed > Escape.MinDrift && EdgeAhead(body, drift, probe), !motor || motor.isGrounded))
            {
                var reverse = -drift.normalized;
                move = EdgeAhead(body, reverse, probe) ? Vector3.zero : reverse;
                return true;
            }
            if (!EdgeAhead(body, move, probe)) return false;
            var left = Vector3.Cross(Vector3.up, move);
            int turn = Escape.Turn(false, !EdgeAhead(body, left, probe), !EdgeAhead(body, -left, probe),
                !EdgeAhead(body, -move, probe), Vector3.Dot(left, preferred));
            move = turn == 90 ? left : turn == -90 ? -left : turn == 180 ? -move : Vector3.zero;
            return true;
        }

        /// <summary>Whether the ground drops away within FightMove.EdgeLookM of the body along dir: no ground
        /// within EdgeDropM below the body's feet at a sample on the way. A wall or ground that rises
        /// past head height on the way ends the look: it stops a roll too, and a ray that starts inside rock sees
        /// no ground under it. Something low on the way (the teleporter's rim, a rock) does not: a roll from the
        /// middle of the teleporter went over the plateau's edge 9 m off when it did.</summary>
        internal static bool EdgeAhead(CharacterBody body, Vector3 dir, double look = FightMove.EdgeLookM)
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
                if (Escape.WallEndsProbe(look) && Physics.Linecast(knee, knee + dir * d, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)
                    && Physics.Linecast(head, head + dir * d, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)) return false;
                Vector3 from = foot + dir * d + Vector3.up * up;
                if (!Physics.Raycast(from, Vector3.down, up + (float)FightMove.EdgeDropM, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)) return true;
            }
            return false;
        }
    }
}
