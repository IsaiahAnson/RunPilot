namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class FocusRulesTests
    {
        public static void Run()
        {
            // M2 review: the game may keep the foreground only when the person gave it. A foreground it holds at
            // the first look (the boot) or takes with no recent input of his is stolen, whoever owns input.
            var boot = new FocusTracker();
            T.Check("focus_first_look_in_front_is_stolen", boot.Update(true, 0));
            T.Check("focus_first_look_isnt_his", !boot.ByUser && boot.Stolen);
            T.Check("focus_stolen_is_reported_once", !boot.Update(true, 0) && boot.Stolen);
            T.Check("focus_his_input_cant_claim_a_stolen_one", !boot.Update(true, 10) && !boot.ByUser);

            var click = new FocusTracker();
            T.Check("focus_behind_is_nothing", !click.Update(false, 5000) && !click.ByUser && !click.Stolen);
            T.Check("focus_given_by_his_click_isnt_stolen", !click.Update(true, 300));
            T.Check("focus_given_by_his_click_is_his", click.ByUser && !click.Stolen);
            T.Check("focus_stays_his_while_in_front", !click.Update(true, 60000) && click.ByUser);
            T.Check("focus_leaving_clears", !click.Update(false, 0) && !click.ByUser && !click.Stolen);
            T.Check("focus_taken_with_no_input_is_stolen", click.Update(true, 5000) && !click.ByUser && click.Stolen);
            T.Check("focus_after_a_steal_he_can_still_give_it", !click.Update(false, 0) && !click.Update(true, 0) && click.ByUser);

            var edge = new FocusTracker();
            edge.Update(false, 0);
            T.Check("focus_999_ms_is_his", !edge.Update(true, 999) && edge.ByUser);
            edge.Update(false, 0);
            T.Check("focus_1000_ms_is_stolen", edge.Update(true, 1000) && !edge.ByUser);
            edge.Update(false, 0);
            T.Check("focus_unknown_idle_is_stolen", edge.Update(true, -1) && !edge.ByUser);
            T.Equal("focus_user_input_ms", 1000, FocusTracker.UserInputMs);
        }
    }
}
