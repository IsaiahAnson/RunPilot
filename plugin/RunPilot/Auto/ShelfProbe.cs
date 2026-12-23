using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    internal sealed class ShelfProbe
    {
        Vector3 heading;
        Vector3? origin;
        bool finished, onlyClimb;
        public bool Ascending => onlyClimb && heading != Vector3.zero;
        float atHandoff;
        int retries;
        public Vector3 Rejected { private get; set; }
        float next, report;

        Vector3 Travel(Vector3 foot)
        {
            Vector3 offset = foot - (origin ?? foot);
            offset.y = 0;
            return offset;
        }

        public bool AfterGuard(Vector3 foot, Vector3 move, EdgeAction action)
        {
            if (!origin.HasValue) return false;
            Vector3 offset = Travel(foot);
            float distance = offset.magnitude;
            if (!finished && ShelfRoute.BrakeHandoff(distance, action)) Finish(foot, distance);
            // The ordinary fallback can turn straight back down the same
            // slope. Check its actual output until a usable path takes over.
            if (finished && move.sqrMagnitude > .0001f && action != EdgeAction.Brake &&
                Physics.Raycast(foot + move.normalized * 2 + Vector3.up * 3, Vector3.down, out var hit,
                    3 + (float)FightMove.EdgeDropM, LayerIndex.world.mask, QueryTriggerInteraction.Ignore) &&
                ShelfRoute.LosingGround(action, hit.point.y - foot.y)) return true;
            return finished && ShelfRoute.Retracing(atHandoff, distance, retries,
                Vector3.Dot(offset.normalized, move.normalized), action);
        }

        void Finish(Vector3 foot, float distance)
        {
            finished = true;
            atHandoff = distance;
            heading = default;
            Report(foot, distance, 0);
        }

        void Report(Vector3 foot, float distance, float rise)
        {
            Events.Emit("autopilot.shelfRoute", w =>
            {
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("heading"); EventHooks.Vec(w, heading);
                w.Name("rise"); w.Value(System.Math.Round(rise, 2));
                w.Name("distance"); w.Value(System.Math.Round(distance, 2));
                w.Name("climbing"); w.Value(ShelfRoute.Climbing(rise));
                w.Name("gain"); w.Value(System.Math.Round(foot.y - (origin ?? foot).y, 2));
                w.Name("finished"); w.Value(finished);
            });
        }

        public static bool Ramp(Vector3 foot, Vector3 next, float jump, float slope)
        {
            Vector3 middle = (foot + next) * .5f;
            return Physics.Raycast(middle + Vector3.up * jump, Vector3.down, out var hit,
                2 * jump, LayerIndex.world.mask, QueryTriggerInteraction.Ignore) &&
                hit.normal.y >= Mathf.Cos(slope * Mathf.Deg2Rad);
        }

        public static bool WayUp(Vector3 foot, Vector3 next, float slope) => WayUp(foot, next, slope, out _);

        /// `height` is the ground's at the last sample that had any.
        public static bool WayUp(Vector3 foot, Vector3 next, float slope, out float height)
        {
            float ground = foot.y;
            Vector3 dir = next - foot;
            dir.y = 0;
            float metres = dir.magnitude;
            dir = dir.normalized * (float)ShelfRoute.SampleM;
            float most = (float)ShelfRoute.SampleRise(slope) + .1f, steepest = Mathf.Cos(slope * Mathf.Deg2Rad);
            bool way = ShelfRoute.WayUp(metres, next.y - foot.y, slope, (i, up) =>
            {
                Vector3 last = foot + dir * (i - 1) + Vector3.up * (float)up;
                if (!Physics.Raycast(last + dir + Vector3.up * most, Vector3.down, out var hit, 2 * most,
                        LayerIndex.world.mask, QueryTriggerInteraction.Ignore) ||
                    hit.normal.y < steepest ||
                    Physics.Linecast(last + Vector3.up, hit.point + Vector3.up, LayerIndex.world.mask,
                        QueryTriggerInteraction.Ignore)) return null;
                ground = hit.point.y;
                return ground - foot.y;
            });
            height = ground;
            return way;
        }

        public void Reset()
        {
            heading = default;
            origin = null;
            finished = false;
            retries = 0;
            next = report = 0;
        }

        public bool TryStep(Vector3 foot, Vector3 toward, float slope, float now, bool uphillOnly, out Vector3 move)
        {
            move = default;
            // Keep the direction of an existing ascent when the first
            // unreachable node appears, then allow level travel as well.
            if (onlyClimb != uphillOnly)
            {
                if (!Ascending) Reset();
                onlyClimb = uphillOnly;
                next = 0;
            }
            if (now >= next)
            {
                next = now + .2f;
                Vector3 travelled = Travel(foot);
                float distance = travelled.magnitude;
                bool retry = finished && ShelfRoute.Retry(atHandoff, distance, retries);
                if (retry) heading = travelled.normalized;
                if (finished && retries >= 2) return false;
                move = Choose(foot, toward.normalized, slope, out float rise);
                if (finished)
                {
                    if (!retry && !ShelfRoute.Resume(rise, retries))
                    {
                        next = now + 1;
                        move = default;
                        return false;
                    }
                    ++retries;
                    finished = false;
                }
                if (!origin.HasValue && move != Vector3.zero) origin = foot;
                if (ShelfRoute.Downturn(distance, rise, retries) ||
                    ShelfRoute.Finished(distance, move == Vector3.zero ? -1 : Vector3.Dot(move, heading)))
                {
                    Finish(foot, distance);
                    return false;
                }
                heading = move;
                if (move == Vector3.zero || now < report) return move != Vector3.zero;
                report = now + 2;
                Report(foot, distance, rise);
            }
            move = heading;
            return move != Vector3.zero;
        }

        Vector3 Choose(Vector3 foot, Vector3 toward, float slope, out float rise)
        {
            rise = 0;
            int mask = LayerIndex.world.mask;
            if (!Physics.Raycast(foot + Vector3.up, Vector3.down, out var start, 3, mask,
                    QueryTriggerInteraction.Ignore)) return default;
            var tangent = Vector3.Cross(Vector3.up, start.normal);
            if (tangent.sqrMagnitude < .01f) tangent = toward;
            tangent.Normalize();
            var blocked = onlyClimb ? Vector3.zero : Rejected - foot;
            blocked.y = 0;
            blocked.Normalize();
            double best = double.NegativeInfinity;
            Vector3 chosen = default;
            for (int side = -1; side <= 1; side += 2)
            for (int angle = -42; angle <= 42; angle += 7)
            {
                var dir = Quaternion.Euler(0, angle, 0) * (tangent * side);
                Vector3 last = start.point;
                for (int i = 1; i <= 4; ++i)
                {
                    if (!Physics.Raycast(last + dir + Vector3.up * 1.5f, Vector3.down, out var hit, 3, mask,
                            QueryTriggerInteraction.Ignore) ||
                        !ShelfRoute.Supports(hit.normal.y, hit.point.y - last.y, slope) ||
                        Physics.Linecast(last + Vector3.up, hit.point + Vector3.up, mask,
                            QueryTriggerInteraction.Ignore)) break;
                    last = hit.point;
                    if (i != 4) continue;
                    float delta = last.y - start.point.y;
                    if (onlyClimb && !ShelfRoute.Climbing(delta)) continue;
                    double score = ShelfRoute.ClimbScore(Vector3.Dot(dir, heading), Vector3.Dot(dir, toward),
                        delta, Vector3.Dot(dir, blocked));
                    if (score <= best) continue;
                    best = score;
                    chosen = dir;
                    rise = delta;
                }
            }
            return chosen;
        }
    }
}
