namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class LedgeGuardTests
    {
        public static void Run()
        {
            T.Check("brake_slow_slide", Escape.Brake(1.67, true, true));
            T.Check("held_input_recheck_shove", LedgeGuard.Recheck(4, 4, -4.05, -3.96));
            T.Check("held_input_recheck_start_slide", LedgeGuard.Recheck(0, .9, 0, 1.67));
            T.Check("held_input_small_change", !LedgeGuard.Recheck(1, 3, 1, 3.1));
            T.Check("ignore_stationary_noise", !Escape.Brake(.1, true, true));
            T.Check("pursuit_unchanged", !LedgeGuard.CheckWalk(false, true, true, 0, false)
                && !LedgeGuard.CheckWalk(false, false, true, 0, false));
            T.Check("fixed_fallback_checks", LedgeGuard.CheckWalk(true, false, true, 0, false));
            T.Check("keep_routed_fixed_walk", !LedgeGuard.CheckWalk(true, true, true, 0, false));
            T.Check("keep_jump_link", !LedgeGuard.CheckWalk(true, false, true, 7, false));
            T.Check("keep_deliberate_drop", !LedgeGuard.CheckWalk(true, false, true, 0, true));
            T.Check("no_midair_walk_check", !LedgeGuard.CheckWalk(true, false, false, 0, false));
            // Wetland 927907. The lip and the next waypoint are on the upper
            // floor. The line between them cuts across a steep bank.
            T.Check("screen_idle_approach", RouteGuard.Check(true, true, true, true, 0, false));
            T.Check("keep_pursuit", !RouteGuard.Check(false, true, true, true, 0, false));
            T.Check("keep_zone_return", !RouteGuard.Check(true, false, true, true, 0, false));
            T.Check("keep_fallback_guard", !RouteGuard.Check(true, true, false, true, 0, false));
            T.Check("keep_flight", !RouteGuard.Check(true, true, true, false, 0, false));
            T.Check("keep_merc_link", !RouteGuard.Check(true, true, true, true, 14.5, false));
            T.Check("keep_planned_drop", !RouteGuard.Check(true, true, true, true, 0, true));
            // Titanic Plains 464825. The chest itself was returned as the
            // next node, 41 m below the takeoff and still 290 m away.
            T.Check("save_up_lower_floor", RouteGuard.Check(true, false, true, true, 0, false, 41));
            T.Check("save_up_same_floor", !RouteGuard.Check(true, false, true, true, 0, false, FightMove.EdgeDropM));
            T.Check("save_up_higher_floor", !RouteGuard.Check(true, false, true, true, 0, false, -41));
            T.Check("save_up_keep_links", !RouteGuard.Check(true, false, true, true, 7, false, 41));
            T.Check("save_up_keep_drop", !RouteGuard.Check(true, false, true, true, 0, true, 41));
            T.Check("save_up_keep_air", !RouteGuard.Check(true, false, true, false, 0, false, 41));
            T.Check("bank_below_uphill_waypoint", RouteGuard.Depth(2.34, 3.75) < 6.4);
            T.Check("allow_one_jump_dip", RouteGuard.Depth(2.34, 3.75) >= 3.75);
            T.Check("allow_verified_grade", RouteGuard.Depth(-4.5, 3.75) >= 4.5);
            T.Check("dip_below_downhill_waypoint", RouteGuard.Depth(-4.5, 3.75) < 9);
            T.Check("bold_route_uses_body_jump", RouteGuard.Depth(0, 8) <= FightMove.EdgeDropM);
            T.Check("cap_at_landing_limit", RouteGuard.Depth(-100, 3.75) == DropDown.MaxLandingDropM);

            // The next node was 1.87 m higher. Already 2 m ahead, the bank
            // was 6.1 m below the pilot. The way out was to the west.
            var bank = new V3(.55, 0, -.83);
            bool bankEdge(V3 d, double m) => d.X > 0 && m >= 2 && 6.1 > RouteGuard.Depth(1.87, 3.75);
            var alongBank = LedgeGuard.Steer(bank, new V3(21, 0, 237), new V3(-.12, 0, -1.33), true, bankEdge);
            T.Check("bank_leave_bad_line_before_departure", alongBank.Action == EdgeAction.Turn && alongBank.Move.X < 0);
            var bankDrift = LedgeGuard.Steer(bank, default, new V3(2.45, 0, -5.39), true, bankEdge);
            T.Check("bank_brake_before_turning", bankDrift.Action == EdgeAction.Brake && bankDrift.Move.X < 0);

            // Wetland. The last grounded point replayed from rest is already
            // slipping down a 71-degree face with no planned takeoff.
            T.Check("slide_initial_handoff", SlideRecovery.Check(true, false, false, false, -3.64, 1.22));
            T.Check("slide_only_idle_approach", !SlideRecovery.Check(false, false, false, false, -3.64, 1.22));
            T.Check("slide_grounded_guard_owns_step", !SlideRecovery.Check(true, true, false, false, -3.64, 1.22));
            T.Check("slide_keep_link_or_skill", !SlideRecovery.Check(true, false, true, false, -3.64, 1.22));
            T.Check("slide_keep_deliberate_drop", !SlideRecovery.Check(true, false, false, true, -3.64, 1.22));
            T.Check("slide_ignore_rising_motion", !SlideRecovery.Check(true, false, false, false, 2, 3));
            T.Check("slide_skip_terminal_fall", !SlideRecovery.Check(true, false, false, false, -22, 5));
            T.Check("slide_ignore_vertical_fall", !SlideRecovery.Check(true, false, false, false, -2, 0));
            T.Check("slide_steep_face", SlideRecovery.OnFace(.32, 70, 1.2, .95));
            T.Check("slide_ordinary_slope", !SlideRecovery.OnFace(.94, 70, 1.2, .95));
            T.Check("slide_traversing_contour", !SlideRecovery.OnFace(.32, 70, 1.2, .1));
            T.Check("slide_keep_airborne_crossing", !SlideRecovery.OnFace(.32, 70, 4, .95));
            T.Check("slide_safe_return", SlideRecovery.Support(.94, .5, 3.75));
            T.Check("slide_no_second_cliff", !SlideRecovery.Support(.32, .4, 3.75));
            T.Check("slide_no_low_shelf", !SlideRecovery.Support(.97, -6.1, 3.75));
            T.Check("slide_no_impossible_rise", !SlideRecovery.Support(.97, 4, 3.75));

            T.Check("slide_blink_aligned", SlideRecovery.CanBlink(.08, .999, 1, 7));
            T.Check("slide_no_stale_skill", !SlideRecovery.CanBlink(.23, 1, 1, 7));
            T.Check("slide_wrong_way", !SlideRecovery.CanBlink(.08, .93, 1, 7));
            T.Check("slide_moved_off_probe", !SlideRecovery.CanBlink(.08, 1, 3, 7));
            T.Check("slide_changed_speed", !SlideRecovery.CanBlink(.08, 1, .2, 9));
            T.Check("slide_blink_runout", SlideRecovery.Support(.9, -4.5, 3.75, true));
            T.Check("slide_blink_overshoot", !SlideRecovery.Support(.9, -7, 3.75, true));
            T.Check("slide_wait_to_confirm_drift", SlideRecovery.Settle(-3, 0, .05));
            T.Check("slide_never_wait_rising", !SlideRecovery.Settle(1, 0, .05));
            T.Check("slide_never_wait_moving", !SlideRecovery.Settle(-3, 1.41, .05));
            T.Check("slide_never_wait_late", !SlideRecovery.Settle(-3, 0, .17));
            T.Check("slide_sprint_no_blink", !SlideRecovery.CanBlink(.08, 1, .3, 10.15));
            T.Check("slide_trailing_contact", !SlideRecovery.Contact(true, true));
            T.Check("slide_real_contact", SlideRecovery.Contact(true, false));
            T.Check("slide_still_falling", !SlideRecovery.Contact(false, false));
            T.Check("slide_past_near_probe", SlideRecovery.Landed(8, .4, -4, true));
            T.Check("slide_down_cliff", !SlideRecovery.Landed(8, .4, -12, true));
            T.Check("slide_wrong_side", !SlideRecovery.Landed(-2, .4, 0, true));
            T.Check("slide_off_corridor", !SlideRecovery.Landed(6, 3, -.4, true));
            T.Check("slide_jump_overshot", !SlideRecovery.Landed(9, .4, -.4, false));

            // Wetland, seed 927907. The route was reported reachable after the player
            // landed below the graph. The next position was one floor too high.
            var floor = new WaypointHeight();
            T.Check("wetland_reject_upper_floor", !WaypointHeight.Accept(185.84 - 175.60, -164.49 + 249.49,
                -301.48 + 305.37, 8, 60));
            T.Check("wetland_request_new_agent", floor.Replan(12));
            T.Check("shelf_wait_for_repeat", !floor.Repeated);
            T.Check("wetland_throttle_bad_replies", !floor.Replan(12.1));
            T.Check("wetland_ignore_repeat_bad_node", !WaypointHeight.Accept(-18, 103, 17, 8, 60));
            T.Check("wetland_recover_on_new_waypoint", WaypointHeight.Accept(3, 2, 5, 3.75, 45));
            T.Check("wetland_retry_if_still_below", floor.Replan(14));
            T.Check("shelf_repeated_replans", floor.Repeated);
            T.Check("shelf_distant_node_passes_angle", WaypointHeight.Accept(36, 84, 13, 8, 70));
            T.Check("shelf_require_support_after_traverse", floor.NeedsRamp(84, 8));
            T.Check("shelf_keep_traversing_under_gap", floor.Reject(true, true, 36, 84, 13, 8, 70, false) && floor.Repeated);
            T.Check("shelf_ordinary_link_exempt", !floor.NeedsRamp(8, 8));
            T.Check("shelf_verified_ramp", !floor.Reject(true, true, 36, 84, 13, 8, 70, true));
            T.Check("shelf_no_probe_after_recovery", !floor.NeedsRamp(84, 8));
            T.Check("shelf_new_route_clears_repeat", !floor.Reject(true, true, 5, 0, 0, 4, 70) && !floor.Repeated);
            T.Check("shelf_support_along_contour", ShelfRoute.Supports(.35, .12, 70));
            T.Check("shelf_honor_slope_limit", !ShelfRoute.Supports(.35, .12, 60));
            T.Check("shelf_reject_steeper_face", !ShelfRoute.Supports(.29, .2, 70));
            T.Check("shelf_reject_drop", !ShelfRoute.Supports(.8, -2.5, 70));
            T.Check("shelf_reject_high_step", !ShelfRoute.Supports(.8, 2.5, 70));
            // A lower slope may have no route at all, so waiting for a
            // rejected upper waypoint can miss the whole climb.
            T.Check("uphill_no_node", ShelfRoute.SeekClimb(90, 8, 1.51, false));
            T.Check("uphill_wait_for_agent", !ShelfRoute.SeekClimb(90, 8, 1, false));
            T.Check("uphill_keep_mapped", !ShelfRoute.SeekClimb(90, 8, 5, true));
            T.Check("uphill_ignore_nearby_goal", !ShelfRoute.SeekClimb(8, 8, 10, false));
            T.Check("uphill_ignore_downhill", !ShelfRoute.SeekClimb(-30, 8, 10, false));
            T.Check("uphill_choose_verified_gain", ShelfRoute.ClimbScore(.96, .1, 2.4, 0)
                > ShelfRoute.ClimbScore(1, .1, 0, 0));
            T.Check("uphill_keep_heading_on_equal_gain", ShelfRoute.ClimbScore(1, -.1, 2, .5)
                > ShelfRoute.ClimbScore(-1, .1, 2, -.5));
            T.Check("uphill_ignore_noise", !ShelfRoute.Climbing(.1));
            T.Check("uphill_level_over_drop", ShelfRoute.ClimbScore(1, .1, 0, 0)
                > ShelfRoute.ClimbScore(1, .1, -1.5, 0));
            T.Check("uphill_resume_gain_after_handoff", ShelfRoute.Resume(2.1, 0));
            T.Check("uphill_never_retry_flat", !ShelfRoute.Resume(.1, 0));
            T.Check("uphill_still_bounded", !ShelfRoute.Resume(2, 2));
            T.Check("uphill_exit_before_downturn", ShelfRoute.Downturn(17, -2.13));
            T.Check("uphill_keep_small_dip", !ShelfRoute.Downturn(28, -.23));
            T.Check("uphill_retry_near_origin", ShelfRoute.Downturn(6.18, -2.13, 1));
            T.Check("uphill_retry_small_dip", !ShelfRoute.Downturn(6.18, -.2, 1));
            T.Check("uphill_keep_short_traverse", !ShelfRoute.Downturn(5, -1.8));
            T.Check("uphill_reject_descent_after_handoff", ShelfRoute.LosingGround(EdgeAction.Turn, -1.5));
            T.Check("uphill_preserve_brake", !ShelfRoute.LosingGround(EdgeAction.Brake, -3));
            T.Check("uphill_allow_level_handoff", !ShelfRoute.LosingGround(EdgeAction.Clear, -.3));
            T.Check("shelf_keep_heading", ShelfRoute.Score(1, -1, 0) > ShelfRoute.Score(-1, 1, 0));
            T.Check("shelf_prefer_climb", ShelfRoute.Score(1, 0, 1) > ShelfRoute.Score(1, 0, -1));
            T.Check("shelf_keep_level_over_wall", ShelfRoute.Score(1, 0, 0) > ShelfRoute.Score(1, 0, 2.6));
            T.Check("shelf_prefer_goal", ShelfRoute.Score(0, 1, 0) > ShelfRoute.Score(0, -1, 0));
            // At the bend in the basin the level route toward the goal led
            // straight back underneath the node on the other floor.
            T.Check("shelf_avoid_return_under_node", ShelfRoute.Score(0, -.18, 0, -.64) >
                ShelfRoute.Score(0, .18, 0, .64));
            T.Check("shelf_no_flip_when_node_changes", ShelfRoute.Score(1, -.18, 0, .64) >
                ShelfRoute.Score(-1, .18, 0, -.64));
            T.Check("shelf_end_before_retracing", ShelfRoute.Finished(69, -.97));
            T.Check("shelf_allow_first_turn", !ShelfRoute.Finished(2, -.97));
            T.Check("shelf_bend_around_corner", !ShelfRoute.Finished(45, .2));
            T.Check("shelf_end_at_dead_end", ShelfRoute.Finished(18, -1));
            T.Check("shelf_retry_after_losing_ground", ShelfRoute.Retry(74, 51, 0));
            T.Check("shelf_no_retry_on_small_correction", !ShelfRoute.Retry(74, 67, 0));
            T.Check("shelf_no_retry_when_closer_to_exit", !ShelfRoute.Retry(74, 84, 0));
            T.Check("shelf_limit_retries", !ShelfRoute.Retry(74, 50, 2));
            T.Check("shelf_brake_takes_over", ShelfRoute.BrakeHandoff(65, EdgeAction.Brake));
            T.Check("shelf_keep_short_brake", !ShelfRoute.BrakeHandoff(3, EdgeAction.Brake));
            T.Check("shelf_keep_clear_traverse", !ShelfRoute.BrakeHandoff(40, EdgeAction.Clear));
            T.Check("shelf_stop_retracing", ShelfRoute.Retracing(72, 54, 2, -.8, EdgeAction.Turn));
            T.Check("shelf_keep_forward_escape", !ShelfRoute.Retracing(72, 54, 2, .6, EdgeAction.Clear));
            T.Check("shelf_keep_emergency_brake", !ShelfRoute.Retracing(72, 54, 2, -1, EdgeAction.Brake));
            T.Check("waypoint_keep_diagonal_ramp", WaypointHeight.Accept(6, 12, -8, 3.75, 45));
            T.Check("waypoint_reject_wall", !WaypointHeight.Accept(0, 14, .1, 3.75, 45));
            T.Check("waypoint_use_actual_slope", !WaypointHeight.Accept(10, 12, 0, 3.75, 30));
            T.Check("waypoint_keep_bold_link", WaypointHeight.Accept(0, 8, 0, 8, 45));
            T.Check("waypoint_keep_downhill", WaypointHeight.Accept(1, -28, 0, 3.75, 45));
            T.Check("waypoint_ramp_boundary", WaypointHeight.Accept(10, 13.75, 0, 3.75, 45));
            T.Check("waypoint_live_wetland", floor.Reject(true, true, 5.14, 85.68, 12.38, 3.75, 70));
            T.Check("waypoint_pending_agent_still_unusable", floor.Reject(false, true, 0, 0, 0, 8, 70));
            T.Check("waypoint_flight_does_not_validate", floor.Reject(true, false, 2, 0, 2, 8, 70));
            T.Check("waypoint_accept_new_floor", !floor.Reject(true, true, 2, 0, 2, 8, 70));
            T.Check("waypoint_leave_active_jump_alone", !floor.Reject(true, false, 0, 30, 0, 8, 70));
            var east = new V3(1, 0, 0);
            var north = new V3(0, 0, 1);
            // Wetland arrival, seed 927907. One stuck window before the body starts moving.
            var stuck = new StuckDetector();
            stuck.Update(123.99, -140.33, -327.42, 0);
            bool rim(V3 d, double m) => d.Z > 0 && m > 8;
            bool arrivalWalk = LedgeGuard.CheckWalk(true, false, true, 0, false);
            var straight = LedgeGuard.Steer(north, north, default, true, rim);
            T.Check("wetland_walk_is_clear_but_stuck_hop_would_cross_rim", straight.Action == EdgeAction.Clear &&
                stuck.Update(123.99, -140.32, -327.42, 1.51) &&
                !LedgeGuard.CanUnstick(arrivalWalk, straight.Action, straight.Move, rim));
            T.Check("wetland_do_not_hop_blindly", !LedgeGuard.CanUnstick(true, EdgeAction.Clear, default, rim));
            T.Check("ordinary_recovery_preserved", LedgeGuard.CanUnstick(false, EdgeAction.Clear, north, rim)
                && LedgeGuard.CanUnstick(true, EdgeAction.Clear, east, rim));
            T.Check("no_hop_during_turn", !LedgeGuard.CanUnstick(true, EdgeAction.Turn, east, rim));
            // Huntress had a valid route at +1.43 s but the body was still at spawn.
            // The first recovery would discard it and tap jump immediately before control returned.
            stuck.BeginStage(109.41);
            stuck.Update(123.99, -140.32, -327.42, 109.41);
            stuck.Update(123.99, -140.32, -327.42, 110.84);
            T.Check("no_recovery_during_spawn", !stuck.Update(123.97, -140.32, -327.40, 110.93)
                && stuck.InARow == 0);
            stuck.Update(123.97, -140.32, -327.40, 111.42);
            T.Check("ordinary_stall_after_arrival", stuck.Update(123.97, -140.32, -327.40, 112.93)
                && stuck.InARow == 1);
            // Running parallel to the rim, a strafe would cross it. Only south is safe.
            var s = LedgeGuard.Steer(east, north, default, true, (d, m) => d.Z >= 0);
            T.Check("strafe_uses_safe_side", s.Action == EdgeAction.Turn && s.Move.Z == -1);
            // Either turn is supported. Follow the zone, even when that is the second turn.
            var z = LedgeGuard.Steer(east, north, default, true, (d, m) => d.X > 0);
            T.Check("turn_toward_zone", z.Action == EdgeAction.Turn && z.Move.Z == 1);
            var back = LedgeGuard.Steer(east, north, default, true, (d, m) => d.X >= 0);
            T.Check("back_out_on_narrow_path", back.Move.X == -1 && back.Move.Z == 0);
            var stop = LedgeGuard.Steer(east, north, default, true, (d, m) => true);
            T.Check("no_exit_no_input", stop.Action == EdgeAction.Stop && stop.Move.X == 0 && stop.Move.Z == 0);
            var slide = new V3(0, 7, -1.67);
            var b = LedgeGuard.Steer(east, east, slide, true, (d, m) => d.Z < 0);
            T.Check("brake_before_strafe", b.Action == EdgeAction.Brake && b.Move.Z == 1 && b.Move.Y == 0);
            var narrow = LedgeGuard.Steer(east, east, slide, true, (d, m) => d.Z != 0);
            T.Check("no_reverse_over_opposite_edge", narrow.Action == EdgeAction.Stop);
            var air = LedgeGuard.Steer(east, east, slide, false, (d, m) => d.Z < 0);
            T.Check("no_reverse_in_air", air.Action == EdgeAction.Clear && air.Move.X == 1);
            var momentum = LedgeGuard.Steer(default, east, new V3(10, 0, 0), true, (d, m) => d.X > 0 && m >= 5);
            T.Check("brake_even_when_stopped", momentum.Action == EdgeAction.Brake && momentum.Move.X == -1);
            // Distant Roost, Huntress 639125. Probes from the observed shove and
            // last footing. The first reading has a rim in both directions.
            var kick = new V3(30.85, -1.04, -6.43);
            var stopAtHit = LedgeGuard.Steer(new V3(.9, 0, -.43), east, kick, true,
                (d, m) => m > (d.X > 0 ? 11 : 9));
            T.Check("roost_avoid_opposite_rim", stopAtHit.Action == EdgeAction.Stop && stopAtHit.Move.X == 0);
            var rimBrake = LedgeGuard.Steer(new V3(-.11, 0, -.22), east, new V3(8.67, 0, -2.02), true,
                (d, m) => d.X > 0 && m > 2);
            T.Check("roost_brake_on_supported_return", rimBrake.Action == EdgeAction.Brake &&
                rimBrake.Move.X < -.97 && rimBrake.Move.Z > .22);
            // Synthetic follow-through between plans. The brake must end when the
            // slide ends, even on a small change through the speed threshold.
            T.Check("recheck_end_of_slide", LedgeGuard.Recheck(1.2, 0, .8, 0));
            var released = LedgeGuard.Steer(rimBrake.Move, east, default, true, (d, m) => false, rimBrake.Action);
            T.Check("held_brake_cannot_become_reverse_walk", released.Action == EdgeAction.Stop &&
                released.Move.X == 0 && released.Move.Z == 0);
            var changed = LedgeGuard.Steer(rimBrake.Move, east, new V3(-3, 0, 0), true,
                (d, m) => d.X < 0, rimBrake.Action);
            T.Check("new_shove_takes_priority", changed.Action == EdgeAction.Brake && changed.Move.X == 1);
            var returnMove = LedgeGuard.Steer(rimBrake.Move, east, default, true, (d, m) => false);
            T.Check("fresh_return_input_is_not_a_brake", returnMove.Action == EdgeAction.Clear &&
                returnMove.Move.X == rimBrake.Move.X);
            var walk = LedgeGuard.Steer(new V3(.5, 0, 0), north, default, true, (d, m) => false);
            T.Check("safe_input_unchanged", walk.Action == EdgeAction.Clear && walk.Move.X == .5);
            // Arrival velocity on Wetland pointed out, even though the command already pointed in.
            foreach (double vz in new[] { 1.67, 2.65, 4.33 })
            {
                var inward = new V3(0, 0, -1);
                var drift = new V3(0, 0, vz);
                var arrival = LedgeGuard.Steer(inward, inward, drift, true, (d, m) => d.Z > 0);
                T.Check("wetland_brake_" + vz, arrival.Action == EdgeAction.Brake && arrival.Move.Z == -1);
            }
        }
    }
}
