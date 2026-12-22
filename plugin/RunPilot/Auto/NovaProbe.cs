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
            if (choice == NovaMove.Hold) return RoomToPush(foot, boss);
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
            return RoomToPush(foot + offset + Vector3.up * rise, boss);
        }

        /// <summary>Ground for the whole push from floor in the open, away from a charge at origin.</summary>
        static bool RoomToPush(Vector3 floor, Vector3 origin) =>
            NovaFooting.RoomToPush(Point(floor), Point(origin), ground);

        /// <summary>The same for a spot behind cover, as far as no steep face stops the push.</summary>
        internal static bool RoomBehindCover(Vector3 floor, Vector3 origin) =>
            NovaFooting.RoomBehindCover(Point(floor), Point(origin), floorAt, terrain);

        static readonly Func<V3, bool> ground = p => Ground(Point(p), out _);
        static readonly Func<V3, double?> floorAt = p => Ground(Point(p), out var hit) ? hit.point.y : (double?)null;
        static readonly Func<V3, V3, double?> terrain = (from, to) => Physics.Linecast(Point(from), Point(to), out var hit,
            LayerIndex.world.mask, QueryTriggerInteraction.Ignore) ? hit.distance : (double?)null;

        static V3 Point(Vector3 v) => new V3(v.x, v.y, v.z);
        static Vector3 Point(V3 v) => new Vector3((float)v.X, (float)v.Y, (float)v.Z);

        static bool Ground(Vector3 at, out RaycastHit floor) => Physics.Raycast(at + Vector3.up * (float)NovaFooting.HeadM,
            Vector3.down, out floor, (float)(NovaFooting.HeadM + FightMove.EdgeDropM), LayerIndex.world.mask,
            QueryTriggerInteraction.Ignore);

        static bool GroundAhead(Vector3 at, Vector3 direction, double distance)
        {
            for (int m = 1; m <= distance; ++m)
                if (!Ground(at + direction * m, out _)) return false;
            return true;
        }
    }
}
