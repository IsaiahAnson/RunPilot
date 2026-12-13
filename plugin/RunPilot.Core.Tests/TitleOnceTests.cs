namespace RunPilot.Core.Tests
{
    /// <summary>When the title is loaded: once, and never before the game's last start-up steps are done.</summary>
    [Suite("core")]
    public static class TitleOnceTests
    {
        public static void Run()
        {
            // A run that starts before the late steps are done finds game assets that aren't there yet.
            var usual = new TitleOnce();
            T.Check("title_waits_for_loading", !usual.Frame(0, false, false, false) && !usual.Settled);
            T.Check("title_waits_for_the_late_steps", !usual.Frame(1, true, false, false) && !usual.Frame(5, true, false, false) && !usual.Settled);
            T.Check("title_on_the_first_frame_after_them", usual.Frame(5.1, true, true, false) && usual.Settled && !usual.GaveUp);
            T.Check("title_loaded_once", !usual.Frame(5.2, true, true, false) && !usual.Frame(60, true, true, true) && usual.Settled);

            // A mod can break the logbook for good, so the wait ends; the limit counts from the end of loading.
            var stuck = new TitleOnce();
            stuck.Frame(0, false, false, false);
            stuck.Frame(100, true, false, false);
            T.Check("title_limit_counts_from_loading", !stuck.Frame(100 + TitleOnce.LateLimitS - 0.1, true, false, false) && !stuck.Settled);
            T.Check("title_without_the_late_steps_after_the_limit", stuck.Frame(100 + TitleOnce.LateLimitS, true, false, false) && stuck.Settled && stuck.GaveUp);
            T.Check("title_stays_given_up", !stuck.Frame(120, true, true, false) && stuck.GaveUp);

            // The game goes to the title by itself when it fails to start, to show why.
            var there = new TitleOnce();
            T.Check("title_already_up", !there.Frame(1, true, true, true) && there.Settled && !there.Frame(2, true, true, false));
        }
    }
}
