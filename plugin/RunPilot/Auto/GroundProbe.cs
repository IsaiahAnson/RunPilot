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
        Vector3? route;
        bool Edge(V3 dir, double metres)
        {
            Vector3 heading = Flat(dir);
            if (!route.HasValue) return FightMover.EdgeAhead(body, heading, metres);
            // The node only vouches for the descent in its direction. A slide
            // across the path or a turn still needs ground on this floor.
            Vector3 offset = route.Value - body.footPosition;
            float rise = offset.y;
            offset.y = 0;
            bool along = Vector3.Dot(offset.normalized, heading.normalized) > .99f;
            double look = along ? Math.Min(metres, offset.magnitude) : metres;
            return FightMover.EdgeAhead(body, heading, look, RouteGuard.Depth(along ? rise : 0, body.maxJumpHeight));
        }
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
            EdgeAction held = EdgeAction.Clear, Vector3? waypoint = null)
        {
            body = current;
            route = waypoint;
            var plan = LedgeGuard.Steer(Flat(move), Flat(target), Flat(velocity), grounded, edge, held);
            body = null;
            route = null;
            move = Flat(plan.Move);
            return plan.Action;
        }
    }
}
