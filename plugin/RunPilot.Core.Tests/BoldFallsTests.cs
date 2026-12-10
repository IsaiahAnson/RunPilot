using RunPilot.Core;

namespace RunPilot.Core.Tests
{
    /// <summary>The walker's count of bold jumps that fell short, kept per goal.</summary>
    [Suite("core")]
    public static class BoldFallsTests
    {
        public static void Run()
        {
            var f = new BoldFalls();
            T.Check("bold_allowed_at_first", f.Allowed(-110, 81, 190), "");
            f.Fell(-110, 81, 190);
            T.Check("bold_allowed_after_one_fall", f.Allowed(-110, 81, 190), "");
            // Walking to an enemy in between must not wipe the teleporter's count (the round 2 loop).
            f.Fell(40, 20, -30);
            f.Fell(-111, 81, 191);
            T.Check("bold_ends_after_two_falls_for_the_goal", !f.Allowed(-110, 81, 190), "");
            T.Check("bold_other_goal_keeps_its_own_count", f.Allowed(40, 20, -30), "");
            T.Check("bold_far_goal_is_another_goal", f.Allowed(-110, 81, 260), "");
            f.Clear();
            T.Check("bold_clear_starts_over", f.Allowed(-110, 81, 190), "");
        }
    }
}
