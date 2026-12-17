using System;

namespace RunPilot.Core
{
    public enum EdgeAction { Clear, Turn, Brake, Stop }

    /// <summary>One horizontal movement decision. Sample the direction of travel before
    /// the next input, since steering cannot instantly cancel a slide.</summary>
    public readonly struct LedgeGuard
    {
        public readonly V3 Move;
        public readonly EdgeAction Action;
        public bool Changed => Action != EdgeAction.Clear;
        // Signed preference only for a supported side step. A reverse is not a tangent.
        public readonly int Side;
        public readonly bool BothSidesClear;

        LedgeGuard(V3 move, EdgeAction action, int side = 0, bool bothClear = false)
        {
            Move = move;
            Action = action;
            Side = side;
            BothSidesClear = bothClear;
        }

        public static bool CheckWalk(bool fixedGoal, bool routed, bool grounded, double jump, bool dropping) =>
            grounded && jump <= 0 && !dropping && (!fixedGoal || !routed);

        // Probe receives a direction (not necessarily a unit vector) and metres to check.
        public static LedgeGuard Steer(V3 move, V3 target, V3 drift, bool grounded, Func<V3, double, bool> edge, int prefer = 0)
        {
            drift.Y = 0;
            double speed = Math.Sqrt(drift.X * drift.X + drift.Z * drift.Z);
            double probe = Escape.Probe(speed);
            var stop = new LedgeGuard(default, EdgeAction.Stop);
            if (Escape.Brake(speed, true, grounded) && edge(drift, probe))
            {
                var brake = new V3(-drift.X / speed, 0, -drift.Z / speed);
                return edge(brake, probe) ? stop : new LedgeGuard(brake, EdgeAction.Brake);
            }
            if (move.X * move.X + move.Z * move.Z < .0001 || !edge(move, probe))
                return new LedgeGuard(move, EdgeAction.Clear);

            var left = new V3(move.Z, 0, -move.X);
            var right = new V3(-move.Z, 0, move.X);
            var back = new V3(-move.X, 0, -move.Z);
            double bias = left.X * target.X + left.Z * target.Z;
            bool leftClear = !edge(left, probe), rightClear = !edge(right, probe);
            int turn = Escape.Turn(false, leftClear, rightClear, !edge(back, probe), prefer == 0 ? bias : prefer);
            if (turn == -1) return stop;
            return new LedgeGuard(turn == 90 ? left : turn == -90 ? right : back, EdgeAction.Turn,
                turn == 90 ? 1 : turn == -90 ? -1 : 0, leftClear && rightClear);
        }
    }
}
