using System;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    // Reuse the probe delegate across plans. Only the game adapter sees Unity physics.
    internal sealed class GroundProbe
    {
        readonly Func<V3, double, bool> edge;
        CharacterBody body;
        public GroundProbe() { edge = Edge; }
        bool Edge(V3 dir, double metres) => FightMover.EdgeAhead(body, Flat(dir), metres);
        static V3 Flat(Vector3 v) => new V3(v.x, 0, v.z);
        static Vector3 Flat(V3 v) => new Vector3((float)v.X, 0, (float)v.Z);

        public bool CanUnstick(CharacterBody current, bool guarded, EdgeAction correction, Vector3 move)
        {
            body = current;
            bool allowed = LedgeGuard.CanUnstick(guarded, correction, Flat(move), edge);
            body = null;
            return allowed;
        }

        public EdgeAction Check(CharacterBody current, Vector3 target, Vector3 velocity, bool grounded, ref Vector3 move,
            EdgeAction held = EdgeAction.Clear)
        {
            body = current;
            var plan = LedgeGuard.Steer(Flat(move), Flat(target), Flat(velocity), grounded, edge, held);
            body = null;
            move = Flat(plan.Move);
            return plan.Action;
        }
    }
}
