using System;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    internal sealed class NovaProbe
    {
        readonly Func<NovaMove, bool> supported;
        Vector3 foot, boss, away;

        public NovaProbe() { supported = Supported; }

        public NovaMove Check(Vector3 at, Vector3 origin, in FightView view, bool grounded, bool cover,
            out Vector3 input)
        {
            foot = at;
            boss = origin;
            boss.y = foot.y;
            away = foot - boss;
            float distance = away.magnitude;
            away.Normalize();
            var choice = NovaFooting.Pick(view.danger, view.retreat, grounded, cover, distance, supported);
            input = Direction(choice);
            return choice;
        }

        Vector3 Direction(NovaMove choice)
        {
            switch (choice)
            {
                case NovaMove.Left: return new Vector3(-away.z, 0, away.x);
                case NovaMove.Right: return new Vector3(away.z, 0, -away.x);
                case NovaMove.Inward: return -away;
                default: return Vector3.zero;
            }
        }

        bool Supported(NovaMove choice)
        {
            if (choice == NovaMove.Normal) return GroundAhead(foot, away, FightMove.EdgeLookM);
            if (choice == NovaMove.Hold) return GroundAhead(foot, away, NovaFooting.PushM);
            Vector3 direction = Direction(choice);
            Vector3 offset = direction * (float)NovaFooting.StepM;
            // Check both the approach and the radial push from the proposed
            // position. A walkable sidestep can lead straight to another rim.
            if (!GroundAhead(foot, direction, Escape.Probe(0)) ||
                Physics.Linecast(foot + Vector3.up, foot + Vector3.up + offset,
                    LayerIndex.world.mask, QueryTriggerInteraction.Ignore)) return false;
            if (!Physics.Raycast(foot + Vector3.up * 2, Vector3.down, out var start, 4,
                    LayerIndex.world.mask, QueryTriggerInteraction.Ignore) ||
                !Physics.Raycast(foot + offset + Vector3.up * 2, Vector3.down, out var hit, 4,
                    LayerIndex.world.mask, QueryTriggerInteraction.Ignore)) return false;
            float rise = hit.point.y - start.point.y;
            if (!NovaFooting.StepSupported(start.normal.y, hit.normal.y, rise)) return false;
            Vector3 push = foot + offset - boss;
            return GroundAhead(foot + offset + Vector3.up * rise, push.normalized, NovaFooting.PushM);
        }

        static bool GroundAhead(Vector3 at, Vector3 direction, double distance)
        {
            for (int m = 1; m <= distance; ++m)
                if (!Physics.Raycast(at + direction * m + Vector3.up * 3, Vector3.down,
                    3 + (float)FightMove.EdgeDropM, LayerIndex.world.mask, QueryTriggerInteraction.Ignore))
                    return false;
            return true;
        }
    }
}
