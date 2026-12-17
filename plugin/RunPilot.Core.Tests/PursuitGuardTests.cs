using System;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class PursuitGuardTests
    {
        public static void Run()
        {
            var p = new PursuitGuard();
            var east = new V3(1, 0, 0);
            var wp = new V3(10, 0, 0);
            var north = new V3(0, 0, 1);
            var south = new V3(0, 0, -1);
            bool Rim(V3 d, double metres) => d.X > .9;
            LedgeGuard Walk(double now, V3 prefer, V3 foot = default) =>
                p.Steer(now, foot, wp, east, prefer, default, Rim);

            T.Check("pursuit_first_side", Walk(0, south).Move.Z == -1);
            T.Check("pursuit_first_reason", p.PickedSide && p.Reason == SideReset.Start && !p.PreviousSafe.HasValue);
            T.Check("pursuit_reject_flip", Walk(.50, north).Move.Z == -1 && p.KeptSide);
            T.Check("pursuit_ignore_small_steer", p.Steer(.8, default, wp, new V3(.98, 0, .2),
                north, default, Rim).Move.Z < 0);
            Walk(1.2, north);
            T.Check("pursuit_side_expires", Walk(1.6, north).Move.Z == 1 && !p.KeptSide);
            T.Check("pursuit_expired_supported", p.PickedSide && p.Reason == SideReset.Expired && p.PreviousSafe == true);
            bool checkedSide = false;
            var safe = p.Steer(1.7, default, wp, east, north, default, (d, m) =>
            {
                if (d.Z > 0) checkedSide = true;
                return d.X > .9 || d.Z > 0;
            });
            T.Check("pursuit_reprobes_and_abandons_unsafe_side", checkedSide && safe.Move.Z == -1 && !p.KeptSide);
            T.Check("pursuit_unsafe_reason", p.PickedSide && p.Reason == SideReset.Unsafe && p.PreviousSafe == false);
            var brake = p.Steer(1.8, default, wp, east, north, new V3(0, 0, -7), (d, m) => d.Z < 0);
            T.Check("pursuit_braking_first", brake.Action == EdgeAction.Brake && brake.Move.Z == 1 && !p.KeptSide);
            T.Check("pursuit_after_brake_new_choice", Walk(1.9, north).Move.Z == 1 && !p.KeptSide);
            T.Check("pursuit_brake_reason", p.Reason == SideReset.Brake);
            T.Check("pursuit_waypoint_changed", p.Steer(2, default, new V3(18, 0, 0), east, south, default, Rim).Move.Z == -1);
            p.End();
            T.Check("pursuit_new_threat_no_memory", Walk(2.1, north).Move.Z == 1 && !p.KeptSide);
            var forward = p.Steer(2.2, default, wp, east, north, default, (d, m) => false);
            T.Check("pursuit_forward_clear", forward.Move.X == 1 && !p.KeptSide);
            T.Check("pursuit_ground_lost_stop", p.Steer(2.3, default, wp, east, north, default,
                (d, m) => true).Action == EdgeAction.Stop);
            p.End();
            int resets = 0;
            for (int i = 0; i <= 40; i++)
            {
                // Substantial motion in both directions, no gain toward the waypoint.
                Walk(10 + i * .25, i % 2 == 0 ? north : south, new V3(0, 0, i % 2 == 0 ? 1 : -1));
                if (p.Replan) { resets++; p.ResetRoute(); }
            }
            T.Check("pursuit_refresh_once_through_agent_change", resets == 1);
            p.End();
            resets = 0;
            for (int i = 0; i < 20; i++)
            {
                Walk(22 + i * .25, north, new V3(i * .3, 0, 0));
                if (p.Replan) resets++;
            }
            T.Check("pursuit_approach_makes_progress", resets == 0);
            p.End();
            Walk(30, north);
            Walk(33, north);
            T.Check("pursuit_isolated_corrections", !p.Replan);
            for (int i = 1; i <= 6; i++) Walk(33 + i * .25, north);
            T.Check("pursuit_new_episode_gets_retry", p.Replan);
            p.End();
            T.Check("pursuit_cancel_clears_request", !p.Replan && !p.KeptSide);
            for (int i = 0; i <= 6; i++) Walk(35 + i * .25, south);
            T.Check("pursuit_no_refresh_storm", !p.Replan);

            // The moving goal slides along a straight approach. Neither the heading
            // nor the ground changes. Do not let the moving point erase a stall.
            p.End();
            Walk(50, south);
            var shifted = new V3(11.5, 0, 0);
            T.Check("pursuit_same_approach_keeps_side",
                p.Steer(50.25, default, shifted, east, north, default, Rim).Move.Z == -1 && p.KeptSide);
            T.Check("pursuit_shift_report", p.WaypointChanged && p.Continued && p.PreviousGain == 0 &&
                p.PreviousWaypoint.X == 10 && p.Anchor.X == 10);
            for (int i = 2; i <= 6; i++)
                p.Steer(50 + i * .25, default, i % 2 == 0 ? wp : shifted, east, north, default, Rim);
            T.Check("pursuit_drift_still_retries", p.Replan && p.Gain == 0 && !p.WaypointChanged);
            p.End();
            Walk(60, south);
            p.Steer(60.25, default, shifted, east, north, default, Rim);
            T.Check("pursuit_drift_limit_from_anchor",
                p.Steer(60.45, default, new V3(13.25, 0, 0), east, north, default, Rim).Move.Z == 1 && !p.KeptSide);
            p.End();
            Walk(61, south, new V3(8.5, 0, 0));
            p.Steer(61.1, new V3(8.75, 0, 0), shifted, east, north, default, Rim);
            T.Check("pursuit_near_corner_resets", p.WaypointChanged && !p.Continued &&
                p.Reason == SideReset.Waypoint && p.PreviousGain == .25 && !p.KeptSide);
            p.End();
            Walk(62, south);
            T.Check("pursuit_changed_height",
                p.Steer(62.4, default, new V3(10, 1.1, 0), east, north, default, Rim).Move.Z == 1);
            p.End();
            Walk(63, south);
            T.Check("pursuit_lateral_waypoint",
                p.Steer(63.1, default, new V3(10, 0, 2.9), new V3(.96, 0, .28), north, default, Rim).Move.Z > 0);
            p.End();
            Walk(64, south);
            T.Check("pursuit_drift_unsafe",
                p.Steer(64.3, default, shifted, east, south, default, (d, m) => d.X > .9 || d.Z < 0).Move.Z == 1 &&
                p.Reason == SideReset.Unsafe && p.PreviousSafe == false);
            p.End();
            Walk(65, south);
            p.ResetRoute();
            T.Check("pursuit_route_break",
                p.Steer(65.2, default, shifted, east, north, default, Rim).Move.Z == 1 && !p.KeptSide);

            // Three sampled requests from the 708035 pursuit. Model the same rim with
            // both tangents supported and the target preference changing sides.
            p.End();
            var inputs = new[] { new V3(.86, 0, .52), new V3(.77, 0, .64), new V3(.83, 0, .56) };
            V3 prev = default;
            for (int i = 0; i < inputs.Length; i++)
            {
                var turn = p.Steer(71.2 + i * .51, default, wp, inputs[i], i == 1 ? north : south,
                    default, (d, m) => d.X > 0 && d.Z > 0);
                T.Check("pursuit_708035_" + i, turn.Action == EdgeAction.Turn &&
                    (i == 0 || (p.KeptSide && prev.X * turn.Move.X + prev.Z * turn.Move.Z > .9)));
                prev = turn.Move;
            }
            var rotated = p.Steer(72.3, default, wp, north, east, default, (d, m) => d.Z > .9);
            T.Check("pursuit_changed_heading", rotated.Move.X == 1 && !p.KeptSide);

            // Brief clear frames between two corrections can reverse an otherwise safe
            // tangent. Use the clear route now, then recheck before preferring a side.
            p.End();
            Walk(80, south);
            var open = p.Steer(80.05, default, wp, east, north, default, (d, m) => false);
            T.Check("pursuit_clear_frame_moves_ahead", open.Action == EdgeAction.Clear);
            T.Check("pursuit_clear_gap_stable", Walk(80.15, north).Move.Z == -1 && p.KeptSide);
            p.Steer(80.25, default, wp, east, north, default, (d, m) => false);
            T.Check("pursuit_clear_gap_expires", Walk(80.55, north).Move.Z == 1 && !p.KeptSide);
            p.End();
            Walk(90, south);
            p.Steer(90.1, default, wp, east, north, default, (d, m) => false);
            var unsafeSide = p.Steer(90.2, default, wp, east, south, default, (d, m) => d.X > .9 || d.Z < 0);
            T.Check("pursuit_gap_unsafe_overrides", unsafeSide.Move.Z == 1 && !p.KeptSide && p.PreviousSafe == false);
            p.End(SideReset.Warning);
            p.ResetRoute();
            Walk(90.3, south);
            T.Check("pursuit_warning_first_reason", p.Reason == SideReset.Warning && !p.KeptSide && p.PreviousSafe == true);
            p.End();
            Walk(95, north);
            Walk(95.5, north);
            Walk(96, north);
            p.Steer(96.20, default, wp, east, south, default, (d, m) => false);
            T.Check("pursuit_clear_does_not_extend", Walk(96.26, south).Move.Z == -1 && p.Reason == SideReset.Expired);
        }
    }
}
