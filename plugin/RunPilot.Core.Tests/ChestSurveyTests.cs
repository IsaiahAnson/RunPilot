namespace RunPilot.Core.Tests
{
    /// <summary>Which chest the autopilot goes for (issue 46). In rounds 37, 38 and 44 stage 2 took ten minutes:
    /// the nearest chest in a straight line changed as it walked, so it went back and forth between two chests
    /// for minutes, and chests far back by path counted as on the way.</summary>
    [Suite("core")]
    public static class ChestSurveyTests
    {
        const double Inf = double.PositiveInfinity;
        const int Line = RouteProgress.Line, Careful = RouteProgress.Careful, Bold = RouteProgress.Bold;

        static SurveyAsk Here(string id) { return new SurveyAsk { leg = SurveyLeg.HereToChest, id = id }; }
        static SurveyAsk ToTp(string id) { return new SurveyAsk { leg = SurveyLeg.ChestToTeleporter, id = id }; }
        static SurveyAsk Tp() { return new SurveyAsk { leg = SurveyLeg.HereToTeleporter }; }

        /// <summary>A survey with a teleporter hereToTp metres of path away and these chests, four values each:
        /// id, straight line, path from here, path from the chest to the teleporter.</summary>
        static ChestSurvey Make(double hereToTp, params object[] chests) { return Fill(new ChestSurvey(), hereToTp, chests); }

        static ChestSurvey Fill(ChestSurvey s, double hereToTp, params object[] chests)
        {
            s.Begin(true);
            for (int i = 0; i < chests.Length; i += 4) s.Offer((string)chests[i], System.Convert.ToDouble(chests[i + 1]));
            s.Put(Tp(), hereToTp, Careful, 0);
            for (int i = 0; i < chests.Length; i += 4)
            {
                s.Put(Here((string)chests[i]), System.Convert.ToDouble(chests[i + 2]), Careful, 0);
                s.Put(ToTp((string)chests[i]), System.Convert.ToDouble(chests[i + 3]), Careful, 0);
            }
            return s;
        }

        static void Asks(string name, ChestSurvey s, double now, SurveyLeg leg, string id)
        {
            var a = s.Next(now);
            T.Check(name, a.leg == leg && a.id == id, "got " + a.leg + " " + a.id);
        }

        public static void Run()
        {
            const double early = 10, mid = AutopilotPolicy.FreeLootS + 20, late = AutopilotPolicy.LootBudgetS + 1;

            var funded = Make(100, "nearby", 90, 115, 145);
            T.Check("survey_funded_route", funded.Pick(true, mid, LootMode.Full, 1, true).id == "nearby");
            T.Check("survey_does_not_extend_budget", funded.Pick(true, late, LootMode.Full, 1, true).id == null);
            T.Check("survey_declines_spawn_loop", Make(110, "far", 90, 240, 400).Pick(true, mid, LootMode.Full, 1, true).id == null);
            var returnTrip = Make(100, "extra", 110, 204, 246);
            T.Check("funded_third_before_budget", returnTrip.Pick(true, mid, LootMode.Full, 2, true).id == "extra");
            T.Check("no_fourth_long_detour", returnTrip.Pick(true, mid, LootMode.Full, 3, true).id == null);
            T.Check("report_cost_of_declined_detour", returnTrip.Nearest.dist == 204 && returnTrip.Nearest.detour == 350);
            returnTrip.Begin(true);
            returnTrip.Pick(true, mid);
            T.Check("no_stale_opportunities", returnTrip.Nearest.id == null);
            var saving = Make(100, "long", 60, 1127, 200, "short", 75, 140, 70);
            saving.Offer("long", 60, saving: true);
            saving.Offer("short", 75, saving: true);
            T.Check("cant_buy_for_savings", saving.Pick(true, early).id == null);
            T.Check("decline_kilometre_saving_trip", double.IsInfinity(saving.SavingDistance("long", 60)));
            T.Check("measure_saving_trip_by_route", saving.SavingDistance("short", 75) == 140);
            var idle = Make(220, "spot", 3, 4, 219, "across", 85, 105, 230, "remote", 40, 560, 670);
            idle.Offer("spot", 3, true, 30);
            idle.Offer("across", 85, true, 30);
            idle.Offer("remote", 40, true, 30);
            T.Check("no_scout_before_wait", idle.Scout(10, "spot", true) == null);
            T.Check("enemy_breaks_idle_streak", idle.Scout(15, "spot", false) == null);
            T.Check("short_idle_no_change", idle.Scout(16, "spot", true) == null);
            idle.Put(Here("across"), 105, Careful, 22);
            T.Check("idle_saving_explores_another_region", idle.Scout(23, "spot", true) == "across");
            T.Check("keep_walking_to_scout", idle.Scout(25, "spot", true) == "across");
            T.Check("buyable_chest_ends_scout", idle.Scout(26, null, false) == null);
            T.Check("no_back_and_forth", idle.Scout(34, "spot", true) == null);
            idle.Reset();
            T.Check("stage_does_not_inherit_route", idle.Scout(0, "spot", true) == null);
            var final = Make(200, "shrine", 100, 215, 320, "back", 80, 302, 552);
            final.Offer("shrine", 100, saving: true);
            final.Offer("back", 80, saving: true);
            T.Check("spend_gold_when_path_is_measured", final.SparePath("shrine", 1, 134) == 215);
            T.Check("shrine_before_budget_end_only", final.SparePath("shrine", 1, 210) == 0);
            T.Check("shrine_skips_long_return_trip", final.SparePath("back", 1, 140) == 0);
            T.Check("one_long_shrine_trip_per_stage", final.SparePath("shrine", 1, 145, 2) == 0);
            var local = Make(160, "near", 48, 56, 138, "ahead", 130, 151, 30);
            local.Offer("near", 48, saving: true);
            local.Offer("ahead", 130, saving: true);
            T.Check("another_nearby_shrine", local.SparePath("near", 1, 170, 2) == 56);
            T.Check("another_shrine_on_the_way", local.SparePath("ahead", 1, 170, 2) == 151);
            final.Put(Here("shrine"), 210, Bold, 1);
            T.Check("shrine_skips_risky_path", final.SparePath("shrine", 1, 134) == 0);
            var onPair = Make(200, "a", 210, 403, 407, "b", 231, 431, 438);
            onPair.Offer("a", 210, price: 30, position: new V3(5, 0, 15));
            onPair.Offer("b", 231, price: 30, position: new V3(44, 0, 15));
            T.Check("walk_estimate_never_starts_new_trip", onPair.Pick(true, 180, LootMode.Full, 2, true, 75, 234).id == null);
            T.Check("take_pair_with_time_to_spare", onPair.Pick(true, 145, LootMode.Full, 2, true, 75).id == "a");
            T.Check("keep_progressing_pair_on_actual_path", onPair.Pick(true, 180, LootMode.Full, 2, true, 75, 234).id == "a");
            T.Check("walker_too_late_to_finish", onPair.Pick(true, 205, LootMode.Full, 2, true, 75, 234).id == null);
            var barrels = Make(190, "near", 55, 69, 210, "far", 50, 310, 420, "ledge", 11, 30, 175);
            foreach (string id in new[] { "near", "far", "ledge" })
                barrels.Offer(id, 55, saving: true);
            barrels.Put(Here("ledge"), 30, Bold, 0);
            T.Check("funding_requires_careful_path", barrels.Funding("ledge", 0) == 0);
            T.Check("take_gold_instead_of_waiting", barrels.Funding("near", 0) == 69);
            T.Check("no_long_funding_trips", barrels.Funding("far", 0) == 0);
            T.Check("stale_barrel_no_longer_counts", barrels.Funding("near", 10) == 0);
            T.Check("gold_never_competes_with_paid_items", barrels.Pick(true, early).id == null);
            var price = Make(150, "dear", 60, 70, 90, "cheap", 65, 80, 90);
            price.Offer("dear", 60, price: 50);
            price.Offer("cheap", 65, price: 25);
            T.Check("prefer_two_purchases_to_one", price.Pick(true, early, LootMode.Full, 0, true).id == "cheap");
            ChestPick Cluster(double cash = 60, double height = 0, double apart = 32,
                double second = 235, double now = 130, int purchases = 2)
            {
                var routes = Make(150, "a", 120, 210, 420, "b", 148, second, 430);
                routes.Offer("a", 120, price: 30, position: new V3(5, 0, 15));
                routes.Offer("b", 148, price: 30, position: new V3(5 + apart, height, 15));
                return routes.Pick(true, now, LootMode.Full, purchases, true, cash);
            }
            T.Check("affordable_pair_worth_one_trip", Cluster().paired && Cluster().id == "a");
            T.Check("keep_buying_when_efficient", Cluster(purchases: 4).id == "a");
            T.Check("cash_for_one_only", Cluster(cash: 55).id == null);
            T.Check("ignore_other_floor", Cluster(height: 16).id == null);
            T.Check("ignore_adjacent_shop_choices", Cluster(apart: 2).id == null);
            T.Check("respect_route_difference", Cluster(second: 500).id == null);
            T.Check("respect_late_budget", Cluster(now: 230).id == null);
            // What to measure next. One reading is a run of the path finder, so they are taken a few a second.
            var s = new ChestSurvey();
            s.Begin(false);
            Asks("survey_asks_nothing_without_chests_or_teleporter", s, 0, SurveyLeg.None, null);
            s.Begin(true);
            Asks("survey_asks_for_the_way_to_the_teleporter_first", s, 0, SurveyLeg.HereToTeleporter, null);
            s.Put(Tp(), 500, Careful, 0);
            Asks("survey_asks_nothing_more_without_chests", s, 0.25, SurveyLeg.None, null);
            s.Begin(true);
            s.Offer("far", 90);
            s.Offer("near", 20);
            Asks("survey_a_new_chest_is_measured_nearest_first", s, 0.5, SurveyLeg.HereToChest, "near");
            s.Put(Here("near"), 60, Careful, 0.5);
            Asks("survey_then_the_way_from_that_chest_to_the_teleporter", s, 0.5, SurveyLeg.ChestToTeleporter, "near");
            s.Put(ToTp("near"), 450, Careful, 0.5);
            Asks("survey_then_the_next_chest", s, 0.75, SurveyLeg.HereToChest, "far");
            s.Put(Here("far"), 200, Careful, 0.75);
            s.Put(ToTp("far"), 700, Careful, 0.75);
            Asks("survey_fresh_readings_ask_nothing", s, 1, SurveyLeg.None, null);
            Asks("survey_the_teleporter_reading_goes_stale", s, ChestSurvey.FreshS, SurveyLeg.HereToTeleporter, null);
            s.Put(Tp(), 480, Careful, ChestSurvey.FreshS);
            Asks("survey_a_stale_chest_reading_is_taken_again_oldest_first", s, 0.75 + ChestSurvey.FreshS, SurveyLeg.HereToChest, "near");
            s.Put(Here("near"), 40, Careful, 0.75 + ChestSurvey.FreshS);
            Asks("survey_then_the_next_oldest", s, 0.75 + ChestSurvey.FreshS, SurveyLeg.HereToChest, "far");
            s.Put(Here("far"), 180, Careful, 0.75 + ChestSurvey.FreshS);
            Asks("survey_the_way_from_a_chest_to_the_teleporter_is_measured_once", s, 0.75 + ChestSurvey.FreshS, SurveyLeg.None, null);

            var noTp = new ChestSurvey();
            noTp.Begin(false);
            noTp.Offer("a", 30);
            Asks("survey_without_a_teleporter_only_the_way_to_the_chest", noTp, 0, SurveyLeg.HereToChest, "a");
            noTp.Put(Here("a"), 50, Careful, 0);
            Asks("survey_without_a_teleporter_no_teleporter_legs", noTp, 0.25, SurveyLeg.None, null);
            T.Check("pick_without_a_teleporter_takes_the_chest", noTp.Pick(false, late).id == "a");

            // A chest that is no longer offered (bought, too dear, given up on) loses its reading from here.
            var gone = Make(500, "a", 30, 50, 460);
            gone.Begin(true);
            gone.Begin(true);
            gone.Offer("a", 30);
            T.Check("pick_a_chest_that_was_away_is_not_picked_on_its_old_reading", gone.Pick(true, early).id == null);
            Asks("survey_a_chest_that_was_away_is_measured_again", gone, 0.5, SurveyLeg.HereToChest, "a");
            gone.Put(Here("a"), 55, Careful, 0.5);
            Asks("survey_its_way_to_the_teleporter_is_still_known", gone, 0.5, SurveyLeg.None, null);

            var left = Make(500, "a", 30, 50, 460);
            T.Check("pick_sets_the_current_chest", left.Pick(true, early).id == "a" && left.Current == "a");
            left.Begin(true);
            T.Check("pick_a_current_chest_that_is_gone_is_let_go", left.Pick(true, early).id == null && left.Current == null);

            var fresh = Make(500, "a", 30, 50, 460);
            fresh.Pick(true, early);
            fresh.Reset();
            fresh.Begin(true);
            fresh.Offer("a", 30);
            T.Check("survey_reset_forgets_every_reading", fresh.Pick(true, early).id == null && fresh.Current == null);
            Asks("survey_reset_measures_the_teleporter_again", fresh, 0, SurveyLeg.HereToTeleporter, null);

            // The pick. Nothing is picked on a guess: a chest counts once the way to it is measured.
            var none = new ChestSurvey();
            none.Begin(true);
            none.Offer("a", 20);
            T.Check("pick_none_before_a_reading", none.Pick(true, early).id == null);

            // On Aphelian Sanctuary a chest 17 m away in a straight line had 440 m of path to it.
            var p = Make(900, "close-by-line", 17, 440, 1200, "close-by-path", 60, 80, 850);
            var got = p.Pick(true, early);
            T.Check("pick_nearest_by_path_not_by_line", got.id == "close-by-path" && got.dist == 80 && !got.kept, "got " + got.id + " " + got.dist);
            T.Check("pick_becomes_the_current_chest", p.Current == "close-by-path");
            T.Check("pick_again_is_kept", p.Pick(true, early).kept);

            // The round 44 trap: two chests about as far, and the nearer one changes as it walks. The chest it is
            // on stays picked until another is clearly nearer.
            var two = Make(900, "a", 50, 200, 800, "b", 55, 210, 800);
            T.Check("pick_the_nearer_of_two", two.Pick(true, early).id == "a");
            two.Put(Here("a"), 215, Careful, 1);
            two.Put(Here("b"), 215 - ChestSurvey.KeepM + 1, Careful, 1);
            T.Check("pick_keeps_its_chest_over_one_a_little_nearer", two.Pick(true, early).id == "a");
            two.Put(Here("b"), 215 - ChestSurvey.KeepM - 1, Careful, 2);
            got = two.Pick(true, early);
            T.Check("pick_changes_to_a_chest_clearly_nearer", got.id == "b" && !got.kept && two.Current == "b");

            // After the free time a chest is worth the walk when the way to the teleporter through it is at most
            // DetourM longer. In round 38 it stood 455 m of path from the teleporter and went back 455 m to two
            // chests at the spawn, 990 m from the teleporter: 990 m more, where the straight lines said 70.
            var back = Make(455, "at-the-spawn", 230, 455, 990);
            got = back.Pick(true, mid);
            T.Check("pick_a_chest_far_back_by_path_is_left", got.id == null && back.Current == null, "got " + got.id);
            T.Check("pick_early_in_a_stage_it_is_still_bought", back.Pick(true, early).id == "at-the-spawn");
            T.Check("pick_without_a_waiting_teleporter_it_is_bought", Make(455, "at-the-spawn", 230, 455, 990).Pick(false, mid).id == "at-the-spawn");

            var onWay = Make(500, "on-the-way", 120, 150, 500 - 150 + AutopilotPolicy.DetourM - 1);
            got = onWay.Pick(true, mid);
            T.Check("pick_a_chest_on_the_way_is_bought", got.id == "on-the-way" && System.Math.Abs(got.detour - (AutopilotPolicy.DetourM - 1)) < 1e-9, "got " + got.id + " " + got.detour);
            T.Check("pick_not_after_the_loot_budget", Make(500, "on-the-way", 120, 150, 500 - 150 + AutopilotPolicy.DetourM - 1).Pick(true, late).id == null);

            var justPast = Make(500, "c", 120, 150, 500 - 150 + AutopilotPolicy.DetourM + 10);
            T.Check("pick_a_chest_just_past_the_detour_is_not_started", justPast.Pick(true, mid).id == null);
            T.Check("pick_but_started_early_it_is_kept_a_little_past_the_detour", justPast.Pick(true, early).id == "c" && justPast.Pick(true, mid).id == "c");
            justPast.Put(ToTp("c"), 500 - 150 + AutopilotPolicy.DetourM + AutopilotPolicy.KeepDetourM + 1, Careful, 1);
            T.Check("pick_past_the_kept_detour_it_is_dropped", justPast.Pick(true, mid).id == null && justPast.Current == null);

            // The nearer chest lies behind, a further one lies on the way: the one on the way is the pick, early
            // in a stage too. The free time decides which chests count, not which of them goes first.
            T.Check("pick_the_chest_on_the_way_over_a_nearer_one_behind", Make(500, "behind", 40, 90, 600, "ahead", 150, 180, 330).Pick(true, mid).id == "ahead");
            T.Check("pick_early_the_chest_on_the_way_too", Make(500, "behind", 40, 90, 600, "ahead", 150, 180, 330).Pick(true, early).id == "ahead");
            T.Check("pick_without_a_waiting_teleporter_the_nearer_one", Make(500, "behind", 40, 90, 600, "ahead", 150, 180, 330).Pick(false, early).id == "behind");
            Order(early, late);

            // A chest close by is always bought, whatever the detour and the time.
            var near = Make(500, "n", 20, AutopilotPolicy.NearLootM - 1, 900);
            T.Check("pick_a_chest_close_by_is_bought_late", near.Pick(true, late).id == "n");
            near.Put(Here("n"), AutopilotPolicy.NearLootM + 10, Careful, 1);
            T.Check("pick_a_chest_it_is_on_is_kept_a_little_past_near", near.Pick(true, late).id == "n");
            near.Put(Here("n"), AutopilotPolicy.KeepLootM + 1, Careful, 2);
            T.Check("pick_then_dropped", near.Pick(true, late).id == null);
            T.Check("pick_close_by_line_but_far_by_path_is_not_close", Make(500, "n", 17, 440, 900).Pick(true, late).id == null);

            // No path to a chest: it is only tried when it is close by in a straight line (a ledge above it).
            got = Make(500, "below", AutopilotPolicy.NearLootM - 5, Inf, 400).Pick(true, mid);
            T.Check("pick_no_path_but_close_by_is_tried_by_the_line", got.id == "below" && got.dist == AutopilotPolicy.NearLootM - 5 && got.kind == Line, "got " + got.id + " " + got.dist + " " + got.kind);
            T.Check("pick_no_path_and_far_is_left_even_early", Make(500, "island", 120, Inf, 400).Pick(true, early).id == null);
            T.Check("pick_no_path_and_far_is_left_without_a_teleporter", Make(500, "island", 120, Inf, 400).Pick(false, early).id == null);

            // Without a way to measure the detour, only the free time and "close by" count.
            T.Check("pick_no_path_to_the_teleporter_and_late_is_left", Make(Inf, "a", 120, 150, 300).Pick(true, mid).id == null);
            T.Check("pick_no_path_to_the_teleporter_and_early_is_bought", Make(Inf, "a", 120, 150, 300).Pick(true, early).id == "a");
            for (int round = 0; round < 2; round++)
            {
                var half = new ChestSurvey();
                half.Begin(true);
                half.Offer("a", 120);
                half.Put(Tp(), 500, Careful, 0);
                half.Put(Here("a"), 150, Careful, 0);
                got = half.Pick(true, round == 0 ? early : mid);
                if (round == 0) T.Check("pick_a_detour_not_measured_yet_is_zero", got.id == "a" && got.detour == 0, "got " + got.id + " " + got.detour);
                else T.Check("pick_a_detour_not_measured_yet_is_not_on_the_way", got.id == null);
            }

            // The way a reading was taken goes with the pick: the patience count keeps the ways apart.
            var kinds = new ChestSurvey();
            kinds.Begin(true);
            kinds.Offer("a", 40);
            kinds.Put(Tp(), 500, Bold, 0);
            kinds.Put(Here("a"), 70, Bold, 0);
            T.Check("pick_says_how_the_distance_was_read", kinds.Pick(true, early).kind == Bold);
            // A detour that comes out below zero (readings a few seconds apart) still counts as known.
            got = Make(500, "a", 40, 60, 430).Pick(true, mid);
            T.Check("pick_a_detour_below_zero_is_known_and_small", got.id == "a" && got.detour > 0 && got.detour <= 0.01, "got " + got.id + " " + got.detour);

            // Review findings on the first version.
            // Readings are up to FreshS old and it runs 10 m a second: a chest measured just now must not win
            // against the chest it is on by a reading from four seconds and 40 m ago. It asks for the older
            // reading again and decides with the two taken together.
            var ages = Make(900, "a", 50, 139, 800, "b", 55, 200, 800);
            T.Check("pick_ages_start_on_a", ages.Pick(true, early).id == "a");
            ages.Put(Tp(), 880, Careful, 3.9);
            ages.Put(Here("b"), 110, Careful, 3.9);
            T.Check("pick_a_fresh_reading_does_not_beat_an_old_one", ages.Pick(true, early).id == "a");
            Asks("survey_asks_for_the_older_reading_again", ages, 3.9, SurveyLeg.HereToChest, "a");
            ages.Put(Here("a"), 100, Careful, 4.0);
            T.Check("pick_taken_together_its_own_chest_is_nearer", ages.Pick(true, early).id == "a");
            Asks("survey_the_second_look_is_asked_once", ages, 4.0, SurveyLeg.None, null);
            var ages2 = Make(900, "a", 50, 139, 800, "b", 55, 200, 800);
            ages2.Pick(true, early);
            ages2.Put(Tp(), 880, Careful, 3.9);
            ages2.Put(Here("b"), 110, Careful, 3.9);
            ages2.Pick(true, early);
            ages2.Put(Here("a"), 139, Careful, 4.0);
            T.Check("pick_taken_together_the_other_chest_wins", ages2.Pick(true, early).id == "b");
            // The other way round: the chest it is on was measured just now, the challenger long ago.
            var ages3 = Make(900, "a", 50, 200, 800, "b", 55, 110, 800);
            T.Check("pick_ages3_starts_on_b", ages3.Pick(true, early).id == "b");
            ages3.Put(Here("a"), 60, Careful, 0.5);
            ages3.Put(Tp(), 880, Careful, 3.0);
            ages3.Put(Here("b"), 90, Careful, 3.0);
            T.Check("pick_an_old_reading_does_not_beat_a_fresh_one", ages3.Pick(true, early).id == "b");
            Asks("survey_asks_for_the_old_reading_again", ages3, 3.0, SurveyLeg.HereToChest, "a");
            ages3.Put(Here("a"), 95, Careful, 3.25);
            T.Check("pick_and_then_stays_where_it_is", ages3.Pick(true, early).id == "b");

            // "No path" for a chest with a path is a reading taken in the air, over a gap or in a jump that
            // lasts longer than one look. It changes nothing until it has lasted HoldS; meanwhile the chest is
            // asked again every MissEveryS, not every look: a search that finds nothing walks the whole graph.
            const double lost = 1 + ChestSurvey.HoldS;
            var miss = Make(900, "a", 80, 120, 800);
            miss.Pick(true, early);
            miss.Put(Tp(), 900, Careful, 1);
            miss.Put(Here("a"), Inf, Careful, 1);
            T.Check("pick_one_missed_reading_keeps_the_chest", miss.Pick(true, early).id == "a" && miss.Pick(true, early).dist == 120);
            Asks("survey_a_missed_reading_is_not_asked_again_the_next_look", miss, 1.25, SurveyLeg.None, null);
            Asks("survey_a_missed_reading_is_asked_again_soon", miss, 1 + ChestSurvey.MissEveryS, SurveyLeg.HereToChest, "a");
            miss.Put(Here("a"), Inf, Careful, 1 + ChestSurvey.MissEveryS);
            miss.Put(Here("a"), Inf, Careful, lost - 0.25);
            T.Check("pick_misses_during_a_jump_keep_the_chest", miss.Pick(true, early).id == "a" && miss.Pick(true, early).dist == 120);
            miss.Put(Here("a"), Inf, Careful, lost);
            T.Check("pick_no_path_that_lasts_drops_it", miss.Pick(true, early).id == null);
            Asks("survey_a_chest_without_a_path_is_not_asked_every_four_seconds", miss, lost + ChestSurvey.FreshS, SurveyLeg.HereToTeleporter, null);
            miss.Put(Tp(), 900, Careful, lost + ChestSurvey.FreshS);
            Asks("survey_a_chest_without_a_path_waits_for_the_retry_time", miss, lost + ChestSurvey.FreshS, SurveyLeg.None, null);
            miss.Put(Tp(), 900, Careful, lost + ChestSurvey.RetryS);
            Asks("survey_a_chest_without_a_path_is_tried_again_later", miss, lost + ChestSurvey.RetryS, SurveyLeg.HereToChest, "a");
            miss.Put(Here("a"), 130, Careful, lost + ChestSurvey.RetryS);
            miss.Put(Here("a"), Inf, Careful, lost + ChestSurvey.RetryS + 0.25);
            T.Check("pick_a_good_reading_starts_the_hold_over", miss.Pick(true, early).id == "a");
            // A good reading in between ends the hold: the next miss starts a new one.
            var miss2 = Make(900, "a", 80, 120, 800);
            miss2.Pick(true, early);
            miss2.Put(Here("a"), Inf, Careful, 1);
            miss2.Put(Here("a"), 118, Careful, 1.5);
            miss2.Put(Here("a"), Inf, Careful, lost + 0.5);
            T.Check("pick_a_miss_long_after_an_earlier_one_is_a_new_miss", miss2.Pick(true, early).id == "a");

            // The way from a chest to the teleporter is measured once, unless that reading was no path or a
            // straight line taken while nothing could measure: those are tried again after RetryS.
            var again = new ChestSurvey();
            again.Begin(true);
            again.Offer("a", 40);
            again.Put(Tp(), 500, Careful, 0);
            again.Put(Here("a"), 60, Careful, 0);
            again.Put(ToTp("a"), Inf, Careful, 0);
            Asks("survey_no_way_to_the_teleporter_is_not_asked_again_at_once", again, 0.25, SurveyLeg.None, null);
            again.Put(Tp(), 500, Careful, ChestSurvey.RetryS);
            again.Put(Here("a"), 60, Careful, ChestSurvey.RetryS);
            Asks("survey_no_way_to_the_teleporter_is_tried_again_later", again, ChestSurvey.RetryS, SurveyLeg.ChestToTeleporter, "a");
            again.Put(ToTp("a"), 440, Line, ChestSurvey.RetryS);
            again.Put(Tp(), 500, Careful, 2 * ChestSurvey.RetryS);
            again.Put(Here("a"), 60, Careful, 2 * ChestSurvey.RetryS);
            Asks("survey_a_straight_line_to_the_teleporter_is_tried_again_later", again, 2 * ChestSurvey.RetryS, SurveyLeg.ChestToTeleporter, "a");
            again.Put(ToTp("a"), 470, Careful, 2 * ChestSurvey.RetryS);
            again.Put(Tp(), 500, Careful, 3 * ChestSurvey.RetryS);
            again.Put(Here("a"), 60, Careful, 3 * ChestSurvey.RetryS);
            Asks("survey_a_measured_way_to_the_teleporter_is_final", again, 3 * ChestSurvey.RetryS, SurveyLeg.None, null);

            // A teleporter that shows up after the chests were measured still gets its legs.
            var lateTp = new ChestSurvey();
            lateTp.Begin(false);
            lateTp.Offer("a", 40);
            lateTp.Put(Here("a"), 60, Careful, 0);
            lateTp.Begin(true);
            lateTp.Offer("a", 40);
            Asks("survey_a_teleporter_that_shows_up_is_measured", lateTp, 0.25, SurveyLeg.ChestToTeleporter, "a");

            // The detour is made of readings from one moment. The way to the chest is only measured next to
            // a reading of the way to the teleporter that is at most PairS old, and that pair makes the detour;
            // a later reading of the way to the teleporter alone doesn't change it.
            var pair = Make(500, "a", 120, 150, 400);
            Asks("survey_before_a_chest_reading_the_teleporter_reading_is_renewed", pair, ChestSurvey.FreshS, SurveyLeg.HereToTeleporter, null);
            pair.Put(Tp(), 440, Careful, ChestSurvey.FreshS);
            got = pair.Pick(true, mid);
            T.Check("pick_the_detour_keeps_the_pair_it_was_measured_with", got.id == "a" && System.Math.Abs(got.detour - 50) < 1e-9, "got " + got.id + " " + got.detour);
            pair.Put(Here("a"), 90, Careful, ChestSurvey.FreshS);
            got = pair.Pick(true, mid);
            T.Check("pick_a_new_pair_makes_a_new_detour", System.Math.Abs(got.detour - 50) < 1e-9 && got.dist == 90, "got " + got.detour);
            var lone = Make(500, "a", 120, 150, 400);
            lone.Put(Here("a"), 90, Careful, ChestSurvey.PairS + 1);
            T.Check("pick_a_chest_reading_without_its_pair_has_no_detour", lone.Pick(true, early).detour == 0);
            var s2 = Make(500, "a", 120, 150, 400);
            Asks("survey_a_chest_reading_waits_for_a_fresh_teleporter_reading", s2, ChestSurvey.PairS, SurveyLeg.None, null);
            s2.Offer("b", 30);
            Asks("survey_a_new_chest_asks_for_the_teleporter_reading_first", s2, ChestSurvey.PairS, SurveyLeg.HereToTeleporter, null);

            // loot: near leaves out the free first two minutes, with or without a teleporter to go to instead; none
            // leaves out every chest. Without the option nothing changes.
            T.Check("pick_loot_near_leaves_a_far_chest_early", Make(500, "c", 120, 150, 900).Pick(true, early).id == "c"
                && Make(500, "c", 120, 150, 900).Pick(true, early, LootMode.Near).id == null);
            T.Check("pick_loot_near_takes_a_chest_close_by", Make(500, "c", 20, 25, 900).Pick(true, early, LootMode.Near).id == "c");
            T.Check("pick_loot_near_takes_a_chest_on_the_way", Make(500, "c", 120, 150, 400).Pick(true, early, LootMode.Near).id == "c");
            T.Check("pick_loot_near_without_a_teleporter", Make(500, "c", 120, 150, 900).Pick(false, early, LootMode.Near).id == null
                && Make(500, "c", 20, 25, 900).Pick(false, early, LootMode.Near).id == "c");
            T.Check("pick_loot_none_takes_no_chest", Make(500, "c", 20, 25, 500).Pick(true, early, LootMode.None).id == null
                && Make(500, "c", 20, 25, 500).Pick(false, early, LootMode.None).id == null);

            // A reading for a chest that was never offered is ignored, not a crash.
            var odd = new ChestSurvey();
            odd.Begin(true);
            odd.Put(Here("ghost"), 10, Careful, 0);
            odd.Put(ToTp("ghost"), 10, Careful, 0);
            odd.Put(new SurveyAsk { leg = SurveyLeg.None }, 10, Careful, 0);
            odd.Offer(null, 5);
            T.Check("survey_ignores_readings_for_unknown_chests", odd.Pick(true, early).id == null);
        }

        /// <summary>Which chest goes first while a teleporter waits: the walk to it plus what it adds to the way
        /// there. Taking the nearest cost a two-stage round 480 m: in 37 of 38 rounds it walked 200 to 730 m out
        /// of the way for a chest, mostly with another one just measured that lay on the way.</summary>
        static void Order(double early, double late)
        {
            // Set 20261212-051347: 218 m away and 422 m out of the way, with one of 322 m only 41 m out of it.
            T.Check("pick_the_shorter_way_through_not_the_nearer_chest", Make(500, "behind", 100, 218, 704, "ahead", 300, 322, 219).Pick(true, early).id == "ahead");
            // The detour alone would send it to the far end first and leave the chest next to it behind.
            T.Check("pick_the_near_chest_before_one_by_the_teleporter", Make(500, "near", 50, 60, 520, "by-the-teleporter", 470, 480, 20).Pick(true, early).id == "near");

            // The chest it is on is kept until the other way is clearly shorter: KeepM of walking there, twice.
            var way = Make(600, "a", 80, 100, 600);
            T.Check("pick_order_starts_on_a", way.Pick(true, early).id == "a");
            way.Offer("b", 90);
            way.Put(Here("b"), 100, Careful, 0);
            way.Put(ToTp("b"), 600 - 2 * ChestSurvey.KeepM + 1, Careful, 0);
            T.Check("pick_keeps_its_chest_over_a_way_a_little_shorter", way.Pick(true, early).id == "a");
            way.Put(ToTp("b"), 600 - 2 * ChestSurvey.KeepM - 1, Careful, 0);
            T.Check("pick_changes_to_a_way_clearly_shorter", way.Pick(true, early).id == "b");

            // A chest just seen has its way on to the teleporter measured a look later. It doesn't take over on half
            // a measurement, or the goal would flip there and back.
            var seen = Make(500, "a", 300, 322, 219);
            seen.Pick(true, early);
            seen.Offer("b", 80);
            seen.Put(Here("b"), 120, Careful, 0);
            T.Check("pick_a_chest_half_measured_does_not_take_over", seen.Pick(true, early).id == "a");
            seen.Put(ToTp("b"), 1100, Careful, 0);
            T.Check("pick_and_measured_it_is_the_longer_way", seen.Pick(true, early).id == "a");
            // No way on from a chest: it counts as far from the teleporter as the autopilot stands itself.
            T.Check("pick_a_near_chest_without_a_way_on", Make(500, "a", 300, 322, 219, "b", 80, 100, Inf).Pick(true, early).id == "b");
            T.Check("pick_not_a_far_chest_without_a_way_on", Make(500, "a", 300, 322, 219, "b", 280, 300, Inf).Pick(true, early).id == "a");
            // That is the last way there that was one: a reading taken in the air has none, and the last stage's doesn't count.
            var air = Make(500, "a", 300, 322, 219, "b", 80, 100, Inf);
            air.Put(Tp(), Inf, Careful, 0);
            T.Check("pick_a_near_chest_without_a_way_on_after_a_reading_in_the_air", air.Pick(true, early).id == "b");
            var next = Make(900, "old", 20, 25, 900);
            next.Reset();
            T.Check("survey_reset_forgets_how_far_the_teleporter_was", Fill(next, Inf, "a", 300, 322, 219, "b", 80, 100, Inf).Pick(true, early).id == "b");

            // A detour past LongDetourM is a last resort: not while another chest counts, however near it is, and
            // once FewChests were bought on the stage not at all.
            const int few = AutopilotPolicy.FewChests;
            T.Check("pick_a_long_detour_comes_last", Make(500, "down-there", 50, 60, 700, "ahead", 250, 300, 290).Pick(true, early).id == "ahead");
            T.Check("pick_a_long_detour_when_nothing_else_counts", Make(500, "down-there", 50, 60, 700).Pick(true, early, LootMode.Full, few - 1).id == "down-there");
            T.Check("pick_no_long_detour_with_enough_bought", Make(500, "down-there", 50, 60, 700).Pick(true, early, LootMode.Full, few).id == null);
            T.Check("pick_enough_bought_still_takes_the_rest", Make(500, "c", 200, 240, 500).Pick(true, early, LootMode.Full, few).id == "c");
            T.Check("pick_a_chest_close_by_is_bought_whatever_the_detour", Make(500, "n", 20, 25, 900).Pick(true, late, LootMode.Full, few).id == "n");
            T.Check("pick_without_a_waiting_teleporter_no_detour_counts", Make(455, "at-the-spawn", 230, 455, 990).Pick(false, early, LootMode.Full, few).id == "at-the-spawn");
            var resort = Make(500, "down-there", 50, 60, 740);
            T.Check("pick_starts_on_a_last_resort", resort.Pick(true, early).id == "down-there");
            resort.Offer("ahead", 250);
            resort.Put(Here("ahead"), 300, Careful, 0);
            resort.Put(ToTp("ahead"), 290, Careful, 0);
            T.Check("pick_leaves_a_last_resort_for_any_other_chest", resort.Pick(true, early).id == "ahead");
            // The line doesn't flip the goal either: the chest it is on may be KeepDetourM past it.
            var line = Make(500, "c", 150, 200, 300 + AutopilotPolicy.LongDetourM - 1);
            T.Check("pick_a_chest_up_to_the_long_detour", line.Pick(true, early, LootMode.Full, few).id == "c");
            line.Put(ToTp("c"), 300 + AutopilotPolicy.LongDetourM + AutopilotPolicy.KeepDetourM - 1, Careful, 0);
            T.Check("pick_keeps_it_a_little_past_the_long_detour", line.Pick(true, early, LootMode.Full, few).id == "c");
            line.Put(ToTp("c"), 300 + AutopilotPolicy.LongDetourM + AutopilotPolicy.KeepDetourM + 1, Careful, 0);
            T.Check("pick_then_lets_it_go", line.Pick(true, early, LootMode.Full, few).id == null);
        }
    }
}
