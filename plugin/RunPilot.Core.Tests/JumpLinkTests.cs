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
