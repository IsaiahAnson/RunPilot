using System.Collections.Generic;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    // Pick a viewpoint using only local terrain and the charging zone.
    internal sealed class ZoneScout
    {
        readonly List<Vector3> attempted = new List<Vector3>();
        int window = -1;
        bool arrived;
        Vector3 origin;
        public Vector3? Target { get; private set; }

        public void Reset()
        {
            attempted.Clear();
            window = -1;
            Target = null;
            arrived = false;
        }

        // The same window can never choose a second destination after a threat or an unsafe step.
        public void Cancel() => Target = null;

        public bool Prepare(CharacterBody body, HoldoutZoneController zone, int next, Vector3? vantage)
        {
            if (!body.characterMotor || !body.characterMotor.isGrounded || !zone)
            {
                Cancel();
                return false;
            }

            Vector3 foot = body.footPosition;
            Vector3 center = zone.transform.position;
            float radius = zone.currentRadius;
            Vector3 coreOffset = body.corePosition - foot;
            if (window == next)
            {
                if (!Target.HasValue || arrived) return Target.HasValue;
                if ((foot - origin).sqrMagnitude > BossSearch.MaxScoutM * BossSearch.MaxScoutM ||
                    !TryPath(foot, Target.Value, center, radius, coreOffset, out var floor) ||
                    Mathf.Abs(floor.y - Target.Value.y) > 1)
                {
                    Cancel();
                    return false;
                }
                return true;
            }

            window = next;
            origin = foot;
            Target = null;
            arrived = false;
            if (!BossSearch.Inside(Vector3.Distance(body.corePosition, center), radius)) return false;

            if (vantage.HasValue && TryPath(foot, vantage.Value, center, radius, coreOffset, out var known) &&
                Mathf.Abs(known.y - vantage.Value.y) <= 1 && IsNew(foot, known))
            {
                Target = known;
                attempted.Add(known);
                return true;
            }

            float best = float.NegativeInfinity;
            for (int i = 0; i < 8; i++)
            {
                Vector3 heading = Quaternion.Euler(0, (i * 45 + next * 135) % 360, 0) * Vector3.right;
                foreach (int length in WalkLengths)
                {
                    if (!TryPath(foot, foot + heading * length, center, radius, coreOffset, out var candidate) ||
                        !IsNew(foot, candidate)) continue;
                    float score = (candidate.y - foot.y) * 2 + length * .15f;
                    if (score <= best) continue;
                    best = score;
                    Target = candidate;
                }
            }
            if (Target.HasValue) attempted.Add(Target.Value);
            return Target.HasValue;
        }

        static readonly int[] WalkLengths = { 9, 16, 22 };

        bool IsNew(Vector3 foot, Vector3 target)
        {
            if ((target - foot).sqrMagnitude < 36) return false;
            foreach (var point in attempted)
                if ((target - point).sqrMagnitude < 36) return false;
            return true;
        }

        public bool Arrive(Vector3 foot)
        {
            if (arrived || !Target.HasValue || (foot - Target.Value).sqrMagnitude > 2.25f) return false;
            arrived = true;
            return true;
        }

        static bool TryPath(Vector3 from, Vector3 target, Vector3 center, float radius, Vector3 coreOffset, out Vector3 floor)
        {
            floor = from;
            var delta = target - from;
            delta.y = 0;
            float length = delta.magnitude;
            if (length > BossSearch.MaxScoutM) return false;
            int count = Mathf.CeilToInt(length);
            int mask = LayerIndex.world.mask;
            const QueryTriggerInteraction ignore = QueryTriggerInteraction.Ignore;
            for (int i = 1; i <= count; i++)
            {
                var sample = from + delta * ((float)i / count);
                sample.y = floor.y + 1.4f;
                if (!Physics.Raycast(sample, Vector3.down, out var hit, 2.8f, mask, ignore) ||
                    !BossSearch.Floor(hit.normal.y, hit.point.y - floor.y, hit.point.y - from.y) ||
                    !BossSearch.Inside(Vector3.Distance(hit.point + coreOffset, center), radius) ||
                    Physics.Linecast(floor + Vector3.up, hit.point + Vector3.up, mask, ignore) ||
                    Physics.Linecast(floor + coreOffset, hit.point + coreOffset, mask, ignore)) return false;
                floor = hit.point;
            }
            return true;
        }
    }
}
