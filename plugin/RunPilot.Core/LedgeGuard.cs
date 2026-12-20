using System;

namespace RunPilot.Core
{
    /// <summary>Check mapped teleporter approaches and downhill saving trips. A reachable
    /// waypoint across a ravine does not make a straight walk to it safe.</summary>
    public static class RouteGuard
    {
        public static bool Check(bool fixedGoal, bool idleTeleporter, bool routed, bool grounded,
            double jump, bool dropping, double saveDropM = 0) =>
            fixedGoal && (idleTeleporter || saveDropM > FightMove.EdgeDropM) &&
            routed && grounded && jump <= 0 && !dropping;

        // Allow the descent to the next node, plus a dip the body could jump back
        // out of. A bold agent's extra jump allowance is not available on foot.
        public static double Depth(double rise, double bodyJump) => Math.Min(DropDown.MaxLandingDropM,
            Math.Max(0, -rise) + Math.Clamp(bodyJump, 0, FightMove.EdgeDropM));
    }

    public enum EdgeAction { Clear, Turn, Brake, Stop }

    /// <summary>One horizontal movement decision. Sample the direction of travel before
    /// the next input, since steering cannot instantly cancel a slide.</summary>
    public readonly struct LedgeGuard
    {
        public readonly V3 Move;
        public readonly EdgeAction Action;
        public bool Changed => Action != EdgeAction.Clear;

        LedgeGuard(V3 move, EdgeAction action)
        {
            Move = move;
            Action = action;
        }

        public static bool CheckWalk(bool fixedGoal, bool routed, bool grounded, double jump, bool dropping) =>
            grounded && fixedGoal && !routed && jump <= 0 && !dropping;

        // A stuck jump can travel well past the short walking probe. Only the unplanned
        // fallback needs extra clearance. A navigation jump link is handled separately.
        public static bool CanUnstick(bool guarded, EdgeAction correction, V3 move, Func<V3, double, bool> edge)
            => correction == EdgeAction.Clear && (!guarded ||
                (move.X * move.X + move.Z * move.Z >= .0001 && !edge(move, FightMove.EdgeLookM)));

        // A held combat input can span several physics steps. Ignore vertical motion, but
        // check a shove or a crossing of the stationary band in either direction.
        public static bool Recheck(double oldX, double oldZ, double x, double z)
        {
            double dx = x - oldX, dz = z - oldZ;
            return dx * dx + dz * dz > 1 ||
                (oldX * oldX + oldZ * oldZ <= 1) != (x * x + z * z <= 1);
        }

        // Probe receives a direction (not necessarily a unit vector) and metres to check.
        public static LedgeGuard Steer(V3 move, V3 target, V3 drift, bool grounded, Func<V3, double, bool> edge,
            EdgeAction held = EdgeAction.Clear)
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
            // A held brake is a unit vector against the previous slide. Once that
            // slide ends, wait for a fresh plan instead of walking toward the far rim.
            if (held == EdgeAction.Brake && move.X * drift.X + move.Z * drift.Z >= -1)
                return stop;
            if (move.X * move.X + move.Z * move.Z < .0001 || !edge(move, probe))
                return new LedgeGuard(move, EdgeAction.Clear);

            var left = new V3(move.Z, 0, -move.X);
            var right = new V3(-move.Z, 0, move.X);
            var back = new V3(-move.X, 0, -move.Z);
            double bias = left.X * target.X + left.Z * target.Z;
            int turn = Escape.Turn(false, !edge(left, probe), !edge(right, probe), !edge(back, probe), bias);
            if (turn == -1) return stop;
            return new LedgeGuard(turn == 90 ? left : turn == -90 ? right : back, EdgeAction.Turn);
        }
    }
}
