namespace RunPilot.Core.Tests
{
    /// <summary>Which dropped item the autopilot fetches (issue 48). In rounds 37 and 47 an item lay within 60 m in
    /// a straight line and 120 to 230 m away on foot: the walk to it left the 60 m range, the goal went back to the
    /// teleporter, the item came back into range, and so on, for one to three minutes.</summary>
    [Suite("core")]
    public static class ItemErrandTests
    {
        const double Inf = double.PositiveInfinity;
        const int Line = RouteProgress.Line, Careful = RouteProgress.Careful, Bold = RouteProgress.Bold;

        /// <summary>An errand that has seen and measured these items, three values each: id, straight line,
        /// path from here.</summary>
        static ItemErrand Make(params object[] items)
        {
            var e = new ItemErrand();
            Look(e, 0, items);
            return e;
        }

        /// <summary>One look at now: these items are in sight and get these readings.</summary>
        static void Look(ItemErrand e, double now, params object[] items)
        {
            e.Begin();
            for (int i = 0; i < items.Length; i += 3) e.Offer((string)items[i], System.Convert.ToDouble(items[i + 1]));
            for (int i = 0; i < items.Length; i += 3) e.Put((string)items[i], System.Convert.ToDouble(items[i + 2]), Careful, now);
        }

        static void Asks(string name, ItemErrand e, double now, string id)
        {
            string a = e.Next(now);
            T.Check(name, a == id, "got " + (a ?? "null"));
        }

        public static void Run()
        {
            // What to measure next: one run of the path finder per ask.
            var e = new ItemErrand();
            e.Begin();
            Asks("errand_asks_nothing_without_items", e, 0, null);
            T.Check("errand_picks_nothing_without_items", e.Pick().id == null);
            e.Offer("far", 40);
            e.Offer("near", 12);
            Asks("errand_asks_for_the_nearest_new_item_first", e, 0, "near");
            T.Check("errand_picks_nothing_before_it_is_measured", e.Pick().id == null);
            e.Put("near", 30, Careful, 0);
            Asks("errand_asks_for_the_other_new_item", e, 0, "far");
            e.Put("far", 70, Bold, 0);
            Asks("errand_asks_nothing_while_readings_are_fresh", e, 0.25, null);
            var got = e.Pick();
            T.Check("errand_picks_the_nearest_by_path", got.id == "near" && got.dist == 30 && got.kind == Careful && !got.kept, "got " + got.id);
            T.Check("errand_remembers_its_pick", e.Current == "near" && e.Pick().kept);
            // The item it is fetching is measured first once its reading is stale, then the others, oldest first.
            e.Begin(); e.Offer("far", 40); e.Offer("near", 12);
            e.Put("far", 70, Bold, 0.5);
            Asks("errand_measures_its_own_item_first", e, ItemErrand.FreshS, "near");
            e.Put("near", 22, Careful, ItemErrand.FreshS);
            Asks("errand_fresh_readings_wait", e, ItemErrand.FreshS + 0.25, null);
            Asks("errand_then_the_stale_ones", e, ItemErrand.FreshS + 0.5, "far");
            var order = Make("a", 30, 50, "b", 20, 80);
            order.Pick();
            order.Put("a", 48, Careful, 0.5);
            Asks("errand_its_own_item_comes_before_an_older_reading", order, 1.5, "a");
            e.Put("ghost", 5, Careful, 1);
            T.Check("errand_ignores_an_item_it_never_saw", e.Pick().id == "near");
            var kinds = new ItemErrand();
            kinds.Begin(); kinds.Offer("a", 30); kinds.Put("a", 60, Bold, 0);
            T.Check("errand_kind_of_the_reading_passes_through", kinds.Pick().kind == Bold);

            // Close enough to fetch is metres of path, not of straight line (round 47: 40 m away, 229 m on foot).
            T.Check("item_within_the_fetch_path_is_fetched", Make("a", 20, 60).Pick().id == "a");
            T.Check("item_at_the_fetch_limit_is_fetched", Make("a", 20, ItemErrand.FetchM).Pick().id == "a");
            T.Check("item_far_by_path_is_left", Make("a", 40, 229).Pick().id == null);
            T.Check("item_far_in_a_line_but_near_by_path_is_fetched", Make("a", 80, 70).Pick().id == "a");

            // Once it has set out for an item it stays on it: the limit to keep going is half as far again.
            var keep = Make("a", 30, 90);
            keep.Pick();
            Look(keep, 1, "a", 55, ItemErrand.FetchM + 30);
            got = keep.Pick();
            T.Check("item_it_set_out_for_is_kept_past_the_limit", got.id == "a" && got.kept);
            // Much further than thought has to be read twice, FreshS apart: the path finder takes the careful
            // way whenever there is one, so the length jumps for a moment when one shows up along a bold walk.
            Look(keep, 2, "a", 55, ItemErrand.FetchM * 1.5 + 5);
            T.Check("item_one_reading_much_further_does_not_drop_it", keep.Pick().id == "a");
            Look(keep, 2.5, "a", 55, ItemErrand.FetchM * 1.5 + 5);
            T.Check("item_nor_a_second_one_right_after", keep.Pick().id == "a");
            Look(keep, 2 + ItemErrand.FreshS, "a", 55, ItemErrand.FetchM * 1.5 + 5);
            T.Check("item_much_further_than_thought_is_dropped", keep.Pick().id == null && keep.Current == null);
            T.Check("item_dropped_says_which_and_why", keep.Dropped == "a" && keep.DroppedWhy == "too far");
            keep.Pick();
            T.Check("item_dropped_is_said_once", keep.Dropped == null && keep.DroppedWhy == null);
            Look(keep, 4, "a", 55, ItemErrand.FetchM + 30);
            T.Check("item_dropped_has_to_be_within_the_limit_again", keep.Pick().id == null);
            var jump = Make("a", 30, 80);
            jump.Pick();
            Look(jump, 1, "a", 30, 170);
            jump.Pick();
            Look(jump, 1.5, "a", 30, 75);
            jump.Pick();
            Look(jump, 2.5, "a", 30, 170);
            T.Check("item_a_reading_back_inside_starts_that_over", jump.Pick().id == "a");

            // An item it won't fetch from here is not measured every second: the looks are for the chests too.
            var farItem = Make("a", 40, 229);
            Asks("item_out_of_reach_is_not_measured_every_second", farItem, ItemErrand.FreshS, null);
            Asks("item_out_of_reach_is_measured_now_and_then", farItem, ItemErrand.RetryS, "a");
            var nearItem = Make("a", 40, ItemErrand.FetchM - 1);
            Asks("item_within_reach_is_measured_every_second", nearItem, ItemErrand.FreshS, "a");
            var gaveFar = Make("a", 30, 60);
            gaveFar.Pick();
            gaveFar.GaveUp("a");
            Look(gaveFar, 20, "a", 30, 60);
            Asks("item_given_up_on_and_not_close_is_not_measured_every_second", gaveFar, 20 + ItemErrand.FreshS, null);
            var mineFar = Make("a", 30, 90);
            mineFar.Pick();
            Look(mineFar, 1, "a", 55, ItemErrand.FetchM + 30);
            mineFar.Pick();
            Asks("item_it_is_fetching_is_measured_every_second_past_the_limit_too", mineFar, 1 + ItemErrand.FreshS, "a");

            // Out of sight for a look it is no longer the item it set out for, and the wider limit is gone.
            var blink = Make("a", 30, 90);
            blink.Pick();
            Look(blink, 1);
            blink.Pick();
            Look(blink, 2, "a", 30, ItemErrand.FetchM + 30);
            T.Check("item_out_of_sight_for_a_look_starts_from_scratch", blink.Pick().id == null);

            // Two items: the nearer one by path, but not a change of mind for a few metres.
            T.Check("item_nearest_by_path_not_by_line", Make("a", 10, 90, "b", 40, 50).Pick().id == "b");
            var two = Make("a", 30, 50, "b", 40, 80);
            two.Pick();
            Look(two, 1, "a", 30, 48, "b", 40, 40);
            T.Check("item_is_kept_over_one_a_little_nearer", two.Pick().id == "a");
            T.Check("item_kept_is_not_a_drop", two.Dropped == null);
            Look(two, 2, "a", 30, 46, "b", 40, 46 - ItemErrand.KeepM - 1);
            T.Check("item_changes_for_one_clearly_nearer", two.Pick().id == "b");
            T.Check("item_changing_to_a_nearer_one_is_not_a_drop", two.Dropped == null);

            // The item is gone (picked up) or out of sight: nothing is kept of the pick.
            var gone = Make("a", 30, 50, "b", 40, 80);
            gone.Pick();
            Look(gone, 1, "b", 40, 80);
            got = gone.Pick();
            T.Check("item_gone_makes_room_for_the_next", got.id == "b" && !got.kept);
            T.Check("item_picked_up_is_not_a_drop", gone.Dropped == null);
            Look(gone, 2);
            T.Check("item_none_left", gone.Pick().id == null && gone.Current == null);
            gone.Begin(); gone.Offer("b", 40);
            Asks("item_back_in_sight_is_measured_again", gone, 1.5, "b");

            // No path found is not "too far": the walker gets its try, as it always did, and says so itself when
            // it can't get there. In round 51 the first version read "no path" as a reason to leave an item, and
            // the stage 1 boss's item, 39 m away, stayed behind. Only after giving up once does "no path" count,
            // unless the item is right next to it.
            got = Make("a", 40, Inf).Pick();
            T.Check("item_without_a_path_is_still_tried", got.id == "a" && got.dist == 40 && got.kind == Line);
            var triedOnce = Make("a", 40, Inf);
            triedOnce.Pick();
            triedOnce.GaveUp("a");
            Look(triedOnce, 20, "a", ItemErrand.NearLineM + 5, Inf);
            T.Check("item_without_a_path_is_left_after_giving_up", triedOnce.Pick().id == null);
            Look(triedOnce, 30, "a", ItemErrand.NearLineM - 1, Inf);
            got = triedOnce.Pick();
            T.Check("item_without_a_path_close_by_is_fetched_even_then", got.id == "a" && got.dist == ItemErrand.NearLineM - 1 && got.kind == Line);
            var noPath = Make("a", 20, Inf);
            Asks("item_without_a_path_is_not_asked_every_second", noPath, ItemErrand.FreshS, null);
            Asks("item_without_a_path_is_tried_again_later", noPath, ItemErrand.RetryS, "a");

            // "No path" where there was a path is a reading taken in the air; a jump lasts longer than one look.
            // It changes nothing until it has lasted HoldS, and meanwhile the item is asked again every
            // MissEveryS, not every look.
            var miss = Make("a", 30, 60);
            miss.Pick();
            miss.Put("a", Inf, Careful, 1);
            got = miss.Pick();
            T.Check("item_one_missed_reading_keeps_it", got.id == "a" && got.dist == 60);
            Asks("item_a_missed_reading_is_not_asked_again_the_next_look", miss, 1.25, null);
            Asks("item_a_missed_reading_is_asked_again_soon", miss, 1 + ItemErrand.MissEveryS, "a");
            miss.Put("a", Inf, Careful, 1 + ItemErrand.MissEveryS);
            miss.Put("a", Inf, Careful, 0.75 + ItemErrand.HoldS);
            T.Check("item_misses_during_a_jump_keep_it", miss.Pick().id == "a" && miss.Pick().dist == 60);
            miss.Put("a", Inf, Careful, 1 + ItemErrand.HoldS);
            got = miss.Pick();
            T.Check("item_no_path_that_lasts_is_a_straight_line_from_then", got.id == "a" && got.dist == 30 && got.kind == Line && got.kept);
            // But an item that was too far by path is not started in a straight line when the path finder then
            // finds nothing: that would be the old back and forth again. A reading within reach clears that.
            var farThenNone = Make("a", 40, 229);
            farThenNone.Pick();
            Look(farThenNone, 10, "a", 40, Inf);
            Look(farThenNone, 10 + ItemErrand.HoldS, "a", 40, Inf);
            T.Check("item_too_far_by_path_is_not_started_when_the_path_is_lost", farThenNone.Pick().id == null);
            // The item it is fetching keeps its straight-line try even when its last path was past the limit.
            var mineThenNone = Make("a", 40, 90);
            mineThenNone.Pick();
            Look(mineThenNone, 5, "a", 40, ItemErrand.FetchM + 20);
            mineThenNone.Pick();
            Look(mineThenNone, 10, "a", 40, Inf);
            Look(mineThenNone, 10 + ItemErrand.HoldS, "a", 40, Inf);
            T.Check("item_it_is_fetching_is_tried_when_the_path_is_lost", mineThenNone.Pick().id == "a");
            var nearThenNone = Make("a", 40, 229);
            Look(nearThenNone, 5, "a", 40, 80);
            Look(nearThenNone, 10, "a", 40, Inf);
            Look(nearThenNone, 10 + ItemErrand.HoldS, "a", 40, Inf);
            T.Check("item_within_reach_by_path_is_tried_when_the_path_is_lost", nearThenNone.Pick().id == "a");
            var miss2 = Make("a", 30, 60);
            miss2.Put("a", Inf, Careful, 1);
            miss2.Put("a", 58, Careful, 1.5);
            miss2.Put("a", Inf, Careful, 1.5 + ItemErrand.HoldS);
            T.Check("item_a_good_reading_starts_the_hold_over", miss2.Pick().id == "a" && miss2.Pick().dist == 58);

            // Given up on (the walker was stuck, or half a minute without getting closer): it is only fetched
            // again when the way has become short, so it can't pull the walk to the teleporter back three times.
            var gave = Make("a", 30, 60);
            gave.Pick();
            gave.GaveUp("a");
            T.Check("item_given_up_on_is_no_longer_the_pick", gave.Current == null && gave.Pick().id == null);
            gave.Begin(); gave.Offer("a", 30);
            Asks("item_given_up_on_is_measured_again", gave, 0.25, "a");
            Look(gave, 20, "a", 30, 60);
            T.Check("item_given_up_on_is_not_fetched_from_as_far", gave.Pick().id == null);
            Look(gave, 21, "a", 20, ItemErrand.RetryM - 1);
            T.Check("item_given_up_on_is_fetched_from_close_by", gave.Pick().id == "a");
            Look(gave, 22, "a", 20, ItemErrand.RetryM + 10);
            T.Check("item_given_up_on_is_kept_a_little_past_that", gave.Pick().id == "a");
            Look(gave, 23, "a", 20, ItemErrand.RetryM * 1.5 + 5);
            gave.Pick();
            Look(gave, 23 + ItemErrand.FreshS, "a", 20, ItemErrand.RetryM * 1.5 + 5);
            T.Check("item_given_up_on_is_dropped_sooner", gave.Pick().id == null);
            // What it knew about the way before it gave up doesn't count afterwards.
            var stale = Make("a", 10, 20);
            stale.Pick();
            stale.GaveUp("a");
            stale.Begin(); stale.Offer("a", 10);
            T.Check("item_given_up_on_needs_a_new_reading", stale.Pick().id == null);
            gave.GaveUp("nobody");
            gave.GaveUp(null);

            // And an item gets so many seconds in all, however they come about.
            var time = Make("a", 30, 60);
            time.Pick();
            bool said = false;
            for (int i = 0; i < (int)ItemErrand.BudgetS - 1; i++) said |= time.Spend("a", 1);
            T.Check("item_time_is_not_up_before_the_budget", !said && time.Pick().id == "a");
            T.Check("item_time_is_up_says_so", time.Spend("a", 1) | time.Spend("a", 1));
            T.Check("item_time_is_up_says_so_once", !time.Spend("a", 1));
            Look(time, 50, "a", 3, 3);
            T.Check("item_out_of_time_is_left_even_next_to_it", time.Pick().id == null && time.Current == null);
            time.Begin(); time.Offer("a", 3);
            Asks("item_out_of_time_is_not_measured", time, 60, null);
            T.Check("item_time_for_an_unknown_item_is_nothing", !time.Spend("nobody", 100) && !time.Spend(null, 100));
            var next = Make("a", 30, 50, "b", 40, 80);
            next.Pick();
            next.Spend("a", ItemErrand.BudgetS);
            got = next.Pick();
            T.Check("item_out_of_time_makes_room_for_the_next_at_once", got.id == "b" && !got.kept);
            // Giving up and coming back doesn't refill it.
            var both = Make("a", 30, 60);
            both.Pick();
            for (int i = 0; i < 30; i++) both.Spend("a", 1);
            both.GaveUp("a");
            Look(both, 40, "a", 10, 20);
            T.Check("item_given_up_on_keeps_its_time_spent", both.Pick().id == "a" && !both.Spend("a", ItemErrand.BudgetS - 31) && both.Spend("a", 2));

            // A new stage forgets all of it.
            time.Reset();
            Look(time, 0, "a", 30, 60);
            T.Check("item_reset_forgets_the_time_spent", time.Pick().id == "a");
            gave.Reset();
            Look(gave, 0, "a", 30, 60);
            T.Check("item_reset_forgets_giving_up", gave.Pick().id == "a");

            // The item it set out for turns into one it won't fetch (an equipment, once every slot is taken):
            // still in sight, so leaving it is a drop with its reason.
            var turned = Make("a", 30, 50, "b", 40, 80);
            T.Check("item_refused_starts_as_the_pick", turned.Pick().id == "a");
            turned.Begin();
            turned.Refuse("a", "needs the interact button");
            turned.Offer("b", 40); turned.Put("b", 80, Careful, 1);
            got = turned.Pick();
            T.Check("item_refused_makes_room_for_the_next", got.id == "b" && !got.kept);
            T.Check("item_refused_is_a_drop_with_its_reason", turned.Dropped == "a" && turned.DroppedWhy == "needs the interact button");
            Look(turned, 2, "b", 40, 80);
            turned.Refuse("a", "needs the interact button");
            turned.Pick();
            T.Check("item_refused_when_not_set_out_for_is_not_a_drop", turned.Dropped == null && turned.Current == "b");
        }
    }
}
