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

            // Nothing watches the late steps in the game's own start. The game runs at least one a frame, so a number
            // of frames is enough to know they are over.
            var own = new TitleOnce();
            int frames = 0;
            for (int i = 0; i < 1000; i++) own.Counted(false);
            while (!own.Counted(true)) frames++;
            T.Equal("steps_counted_from_loading", TitleOnce.LateFrames, frames);
            T.Check("steps_stay_counted", own.Counted(true));
            T.Check("steps_counted_for_twice_the_games_own", TitleOnce.LateFrames >= 2 * 43 && TitleOnce.LateFrames / 60.0 < TitleOnce.LateLimitS / 2);

            // A late step only asks for its assets: the fields they fill stay null until the loads are in.
            var assets = new TitleOnce();
            assets.Assets(1, 0);
            T.Check("assets_not_before_the_late_steps", !assets.AssetsIn);
            assets.Frame(2, true, true, false);
            assets.Assets(2, 40);
            assets.Assets(3, 12);
            assets.Assets(4.9, 3);
            T.Check("assets_wait_while_they_come_in", !assets.AssetsIn);
            assets.Assets(5, 0);
            T.Check("assets_in", assets.AssetsIn);
            assets.Assets(6, 9);
            T.Check("assets_stay_in", assets.AssetsIn);

            // A load with a bad key never leaves the count, so one that stops falling is not waited for.
            var bad = new TitleOnce();
            bad.Frame(0, true, true, false);
            bad.Assets(0, 30);
            bad.Assets(1, 2);
            bad.Assets(1 + TitleOnce.AssetsStuckS - 0.1, 2);
            T.Check("assets_stuck_not_at_once", !bad.AssetsIn);
            bad.Assets(1 + TitleOnce.AssetsStuckS, 2);
            T.Check("assets_stuck_not_waited_for", bad.AssetsIn);

            // New loads that keep coming don't hold a run back for ever.
            var many = new TitleOnce();
            many.Frame(0, true, true, false);
            for (double t = 0; t < TitleOnce.LateLimitS; t += 0.5) many.Assets(t, 1000 - (int)(t * 2));
            T.Check("assets_wait_to_the_limit", !many.AssetsIn);
            many.Assets(TitleOnce.LateLimitS, 900);
            T.Check("assets_limit", many.AssetsIn);

            // The start's mark says that they are in, not that nobody waits for them any more.
            T.Check("assets_loaded", assets.AssetsLoaded);
            T.Check("assets_stuck_are_not_loaded", !bad.AssetsLoaded);
            T.Check("assets_over_the_limit_are_not_loaded", !many.AssetsLoaded);
            T.Check("assets_not_loaded_before_the_wait", !new TitleOnce().AssetsLoaded);
        }
    }
}
