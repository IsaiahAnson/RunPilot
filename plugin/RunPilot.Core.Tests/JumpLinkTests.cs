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
        }
    }
}
