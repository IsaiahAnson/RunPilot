namespace RunPilot.Core.Tests
{
    /// <summary>When the intro cutscene is ended: once, and never before the game has finished loading.</summary>
    [Suite("core")]
    public static class IntroEndTests
    {
        public static void Run()
        {
            // Asked while the game loads, its own skip is dropped: onLoad is cleared right after it runs.
            var early = new IntroEnd();
            T.Check("intro_end_waits_for_loading", !early.Frame(true, false) && !early.Frame(true, false));
            T.Check("intro_end_on_the_first_frame_after_loading", early.Frame(true, true));
            T.Check("intro_end_asks_once", !early.Frame(true, true) && !early.Frame(false, true) && !early.Frame(true, true));

            // Loading can finish before the intro's scene is up.
            var late = new IntroEnd();
            T.Check("intro_end_nothing_to_end", !late.Frame(false, false) && !late.Frame(false, true));
            T.Check("intro_end_of_a_late_intro", late.Frame(true, true) && !late.Frame(true, true));
        }
    }
}
