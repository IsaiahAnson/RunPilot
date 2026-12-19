using RunPilot.Core;

namespace RunPilot.Core.Tests
{
    /// <summary>The walker's decision at a jump link that the jump alone doesn't clear.</summary>
    [Suite("core")]
    public static class JumpLinkTests
    {
        public static void Run()
        {
            // Aphelian Sanctuary's 11.6 m gap asks for 17.8 m/s up; Commando's jump gives 15.
            T.Check("link_high_jump_needs_boost", JumpLink.NeedsBoost(17.8, 15), "");
            T.Check("link_normal_jump_needs_none", !JumpLink.NeedsBoost(15.2, 15), "");
            T.Check("link_no_jump_needs_none", !JumpLink.NeedsBoost(0, 15), "");

            T.Check("link_waits_for_the_utility", JumpLink.Wait(true, true, false, 1), "");
            T.Check("link_goes_when_ready", !JumpLink.Wait(true, true, true, 1), "");
            T.Check("link_gives_up_waiting", !JumpLink.Wait(true, true, false, JumpLink.MaxWaitS + 0.1), "");
            T.Check("link_body_without_utility_goes", !JumpLink.Wait(true, false, false, 0), "");
            T.Check("link_normal_jump_never_waits", !JumpLink.Wait(false, true, false, 0), "");

            // Wetland 927907. A 5.47 m rise is above one Mercenary jump.
            // The second jump reaches this node without a long dash.
            var uphill = JumpLanding.Predict(5.47, 9.45, 15, 3.75, 10.15, true);
            T.Check("wetland_two_jump_arc", uphill.Extra && uphill.Seconds > 1.3 && uphill.Seconds < 1.4);
            T.Check("wetland_no_spare_jump", !JumpLanding.Predict(5.47, 9.45, 15, 3.75, 10.15, false).Reachable);
            T.Check("jump_no_margin_at_ceiling", !JumpLanding.Predict(7.49, 9, 15, 3.75, 10.15, true).Reachable);
            T.Check("jump_too_far", !JumpLanding.Predict(5.47, 17, 15, 3.75, 10.15, true).Reachable);
            T.Check("jump_no_vertical_speed", !JumpLanding.Predict(5, 9, 0, 3.75, 10, true).Reachable);
            T.Check("jump_bad_height", !JumpLanding.Predict(5, 9, 15, 0, 10, true).Reachable);
            var down = JumpLanding.Predict(-10.25, 9.89, 15, 3.75, 10.15, true);
            T.Check("keep_wetland_downhill_link", down.Reachable && !down.Extra && down.Seconds > 1.4);
            T.Check("jump_keep_ordinary_ascent", !JumpLanding.Predict(3.1, 4, 15, 3.75, 10.15, true).Extra);
            T.Check("jump_save_spare_at_launch", !uphill.TakeExtra(12.5, 4, 8, false));
            T.Check("jump_use_spare_near_apex", uphill.TakeExtra(2, 1.9, 5.4, false));
            T.Check("jump_already_committed", !uphill.TakeExtra(2, 1.9, 5.4, true));
            T.Check("jump_too_late_to_clear", !uphill.TakeExtra(-9, 4, 2, false));
            T.Check("jump_ordinary_no_extra", !down.TakeExtra(0, 1, 2, false));

            T.Check("jump_hold_through_combat", uphill.Hold(.94, Goal.Fight, Danger.None, true));
            T.Check("jump_no_indefinite_hold", !uphill.Hold(2.1, Goal.Fight, Danger.None, true));
            T.Check("jump_yield_to_nova", !uphill.Hold(.6, Goal.Fight, Danger.Nova, true));
            T.Check("jump_yield_to_retreat", !uphill.Hold(.6, Goal.Retreat, Danger.None, true));
            T.Check("jump_yield_to_zone", !uphill.Hold(.6, Goal.Fight, Danger.None, false));
            T.Check("jump_no_loot_takeover", !uphill.Hold(.6, Goal.Loot, Danger.None, true));
            T.Check("jump_clean_touchdown", !JumpLanding.Missed(1.53, .01));
            T.Check("jump_replan_wrong_floor", JumpLanding.Missed(1.53, -17.25));
            T.Check("jump_replan_overshoot", JumpLanding.Missed(33.8, -1.95));

            T.Check("jump_clear_cached_node_after_extra", uphill.Replan(false, false));
            T.Check("jump_clear_cached_node_after_combat", down.Replan(true, false));
            T.Check("jump_clear_cached_node_after_miss", down.Replan(false, true));
            T.Check("jump_leave_clean_follower_alone", !down.Replan(false, false));
            T.Check("jump_anticipate_drift", uphill.Lead(.7) > .15 && uphill.Lead(.7) <= .2);
            T.Check("jump_shorten_lead_at_touchdown", uphill.Lead(uphill.Seconds - .1) < .1 && uphill.Lead(2) == 0);

            // Round 23: on a ledge 33 m above the charged teleporter, 37 m away on the level, with no path down. It
            // paced along the edge for 16 minutes, because the straight line never walks off a cliff.
            T.Check("drop_from_a_ledge_above_the_goal", DropDown.Allowed(true, -33, 37, DropDown.AfterS + 1), "");
            T.Check("drop_waits_for_the_path_finder_first", !DropDown.Allowed(true, -33, 37, DropDown.AfterS - 1), "");
            T.Check("drop_never_toward_a_goal_above", !DropDown.Allowed(true, 10, 37, 60), "");
            T.Check("drop_never_for_a_goal_on_the_same_level", !DropDown.Allowed(true, -1, 37, 60), "");
            // Round 2: 400 m from the teleporter the plain line walked off the same ledge 25 times.
            T.Check("drop_never_from_far_away", !DropDown.Allowed(true, -33, 400, 60), "");
            // An enemy moves, and falls are counted per place: after one it could walk off the map again and again.
            T.Check("drop_never_after_a_moving_goal", !DropDown.Allowed(false, -33, 37, 60), "");
        }
    }
}
