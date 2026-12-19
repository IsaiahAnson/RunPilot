using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    // No enemy coordinates. Pick one short walk from the inner zone,
    // on the same floor, with a clear line back. Never follow a graph detour.
    internal sealed class ZoneScout
    {
        int sector = -1;
        Vector3 origin;
        public Vector3? Target { get; private set; }

        public void Clear()
        {
            sector = -1;
            Target = null;
        }

        public bool Prepare(CharacterBody body, int next, bool returning, float radius, double fraction)
        {
            var motor = body.characterMotor;
            if (!motor || !motor.isGrounded || fraction > .65)
            {
                Target = null;
                return false;
            }
            Vector3 foot = body.footPosition;
            if (sector == next)
            {
                if (Target.HasValue && returning) Target = origin;
                if (Target.HasValue && (Vector3.Distance(foot, origin) > 18 ||
                    !ClearPath(foot, Target.Value))) Target = null;
                return Target.HasValue;
            }

            sector = next;
            origin = foot;
            Target = null;
            float length = (float)BossSearch.Distance(radius, fraction);
            if (returning || length <= 0) return false;
            for (int i = 0; i < 8; i++)
            {
                var heading = Quaternion.Euler(0, (next + i) * 135, 0) * Vector3.right;
                Vector3 end = foot + heading * length;
                if (!ClearPath(foot, end)) continue;
                Target = end;
                return true;
            }
            return false;
        }

        static bool ClearPath(Vector3 foot, Vector3 target)
        {
            Vector3 delta = target - foot;
            delta.y = 0;
            int count = Mathf.CeilToInt(delta.magnitude);
            int mask = LayerIndex.world.mask;
            const QueryTriggerInteraction ignore = QueryTriggerInteraction.Ignore;
            Vector3 previous = foot;
            for (int i = 1; i <= count; i++)
            {
                var sample = foot + delta * ((float)i / count);
                sample.y = previous.y + 1.5f;
                if (!Physics.Raycast(sample, Vector3.down, out var hit, 3, mask, ignore) ||
                    !BossSearch.Floor(hit.normal.y, hit.point.y - previous.y, hit.point.y - foot.y) ||
                    Physics.Linecast(previous + Vector3.up, hit.point + Vector3.up, mask, ignore)) return false;
                previous = hit.point;
            }
            return true;
        }
    }
}
