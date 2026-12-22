namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class AutopilotPolicyTests
    {
        static void Eq(string name, Goal want, WorldView v)
        {
            var got = AutopilotPolicy.Choose(v);
            T.Check(name, got == want, "got " + got);
        }

        static JsonObject Fields(string json) { return (JsonObject)Json.Parse(json); }

        static void FundedTrips()
        {
            var trip = new WorldView { hpFrac = .8, enemiesInRange = 2, nearestEnemyDist = 27, money = 40,
                tpState = TpState.Idle, tpDist = 220, loot = LootMode.Full, stageSeconds = 170,
                affordableChestDist = 65, chestDetourM = 120, carefulTrip = true, bought = 1 };
            Eq("ap_funded_trip_past_distant_threat", Goal.Loot, trip);
            var change = trip; change.enemiesInRange = 0;
            Eq("ap_funded_trip_after_fight", Goal.Loot, change);
            change = trip; change.nearestEnemyDist = 16;
            Eq("ap_funded_still_fights_close", Goal.Fight, change);
            change = trip; change.nearestEnemyDist = 22; change.enemiesInRange = 5;
            Eq("ap_funded_still_fights_crowd", Goal.Fight, change);
            change = trip; change.hpFrac = .65;
            Eq("ap_funded_still_fights_hurt", Goal.Fight, change);
            change = trip; change.warned = true;
            Eq("ap_funded_still_heeds_warning", Goal.Fight, change);
            change = trip; change.recovering = true;
            Eq("ap_funded_recovery_first", Goal.Retreat, change);
            change = trip; change.waitForDrop = true;
            Eq("ap_funded_waits_for_drop", Goal.WaitForDrop, change);
            change = trip; change.pickupDist = 6; change.preferDrop = true;
            Eq("ap_funded_paid_drop_first", Goal.Pickup, change);
            change = trip; change.tpState = TpState.Charging;
            Eq("ap_funded_charging_first", Goal.HoldZone, change);
            change = trip; change.loot = LootMode.Near;
            Eq("ap_funded_leaves_near_alone", Goal.Fight, change);
            change.loot = LootMode.None;
            Eq("ap_funded_leaves_none_alone", Goal.Fight, change);
            change = trip; change.carefulTrip = false;
            Eq("ap_funded_no_line_route", Goal.Fight, change);
            change = trip; change.affordableChestDist = 245; change.chestDetourM = 1;
            Eq("ap_funded_on_way_to_teleporter", Goal.Loot, change);
            change.stageSeconds = 205;
            Eq("ap_funded_arrival_budget", Goal.Fight, change);
            change = trip; change.chestDetourM = 251;
            Eq("ap_funded_no_long_return", Goal.Fight, change);
        }

        public static void Run()
        {
            FundedTrips();
            Eq("ap_retreat_low_hp", Goal.Retreat, new WorldView { hpFrac = 0.2, enemiesInRange = 3 });
            Eq("ap_low_hp_alone_is_not_retreat", Goal.Wander, new WorldView { hpFrac = 0.2 });
            Eq("ap_fight", Goal.Fight, new WorldView { hpFrac = 0.9, enemiesInRange = 1 });
            Eq("ap_loot", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 20 });
            Eq("ap_pickup_before_loot", Goal.Pickup, new WorldView { hpFrac = 1, pickupDist = 5, affordableChestDist = 20 });
            Eq("ap_fight_before_pickup", Goal.Fight, new WorldView { hpFrac = 1, enemiesInRange = 1, pickupDist = 5 });
            Eq("ap_hold_zone", Goal.HoldZone, new WorldView { hpFrac = 1, tpState = TpState.Charging, inZone = false });
            Eq("ap_back_to_zone_before_fight", Goal.HoldZone, new WorldView { hpFrac = 1, tpState = TpState.Charging, enemiesInRange = 2 });
            // Issue 49: the zone is a ball, and on a plateau the ground far below the teleporter is still in it.
            // At its edge the goal flipped between Fight and HoldZone some forty times in one charge, and each
            // flip dropped the 200 m walk back up. So it leaves a fight before the edge, and once it is walking
            // back it keeps walking until it is well inside. zoneFrac: distance to the middle over the radius.
            var inZone = new WorldView { hpFrac = 1, tpState = TpState.Charging, inZone = true, enemiesInRange = 2 };
            var z = inZone; z.zoneFrac = 0.8;
            Eq("ap_zone_fights_inside_the_edge", Goal.Fight, z);
            z = inZone; z.zoneFrac = 0.95;
            Eq("ap_zone_leaves_a_fight_before_the_edge", Goal.HoldZone, z);
            z = inZone; z.zoneFrac = 0.9;
            Eq("ap_zone_fights_at_the_line", Goal.Fight, z);
            z = inZone; z.zoneFrac = 0.6; z.returning = true;
            Eq("ap_zone_walk_back_is_kept", Goal.HoldZone, z);
            z = inZone; z.zoneFrac = 1.05;
            Eq("ap_zone_past_the_radius_is_out_whatever_in_zone_says", Goal.HoldZone, z);
            z = inZone; z.zoneFrac = 0.3; z.inZone = false;
            Eq("ap_zone_not_in_it_is_out_whatever_the_number_says", Goal.HoldZone, z);
            z = inZone; z.zoneFrac = 0.6; z.returning = true; z.hpFrac = 0.1;
            Eq("ap_zone_retreat_comes_first", Goal.Retreat, z);
            Eq("ap_zone_nobody_measured_goes_by_in_zone", Goal.Fight, inZone);
            // Issue 120: at a full meter the game waits only for the boss, so the zone no longer holds a fight back.
            var full = new WorldView { hpFrac = 1, tpState = TpState.Charging, meterFull = true, zoneFrac = 1.3, enemiesInRange = 1 };
            Eq("ap_full_meter_fights_outside", Goal.Fight, full);
            z = full; z.returning = true;
            Eq("ap_full_meter_fights_while_returning", Goal.Fight, z);
            z = full; z.inZone = true; z.zoneFrac = 0.95;
            Eq("ap_full_meter_fights_past_the_edge", Goal.Fight, z);
            z = full; z.enemiesInRange = 0;
            Eq("ap_full_meter_nothing_to_fight_holds", Goal.HoldZone, z);
            z = full; z.meterFull = false;
            Eq("ap_filling_meter_outside_still_walks_back", Goal.HoldZone, z);
            z = full; z.hpFrac = 0.1;
            Eq("ap_full_meter_retreat_comes_first", Goal.Retreat, z);

            // The walk back is its own state, not "the goal is HoldZone": with nothing to fight the goal is
            // HoldZone too, and a lull of one look at 0.6 must not cost the fight that follows.
            var walkBack = new ZoneReturn();
            T.Check("zone_return_starts_off", !walkBack.Note(true, true, 0.6));
            T.Check("zone_return_inside_the_edge_stays_off", !walkBack.Note(true, true, 0.9));
            T.Check("zone_return_starts_past_the_edge", walkBack.Note(true, true, 0.95));
            T.Check("zone_return_is_kept_inside_the_edge", walkBack.Note(true, true, 0.6));
            T.Check("zone_return_ends_well_inside", !walkBack.Note(true, true, 0.5));
            T.Check("zone_return_starts_outside", walkBack.Note(true, false, 0.4));
            T.Check("zone_return_ends_with_the_charge", !walkBack.Note(false, false, 1.4));
            walkBack.Note(true, false, 1.2);
            T.Check("zone_return_unmeasured_inside_ends_it", !walkBack.Note(true, true, 0));
            // No way to the middle (under a plateau with no path up): it stops walking at the cliff and fights
            // where it stands, and starts again only from outside or past the edge.
            walkBack.Note(true, false, 1.2);
            walkBack.Drop();
            T.Check("zone_return_dropped_stays_off_inside", !walkBack.Note(true, true, 0.7));
            T.Check("zone_return_dropped_starts_again_outside", walkBack.Note(true, false, 1.1));
            z = inZone; z.zoneFrac = 0.95; z.tpState = TpState.Idle;
            Eq("ap_zone_edge_means_nothing_before_the_charge", Goal.Fight, z);
            Eq("ap_fight_in_zone", Goal.Fight, new WorldView { hpFrac = 1, tpState = TpState.Charging, inZone = true, enemiesInRange = 2 });
            Eq("ap_stay_in_zone_over_loot", Goal.HoldZone, new WorldView { hpFrac = 1, tpState = TpState.Charging, inZone = true, affordableChestDist = 9 });
            Eq("ap_leave", Goal.Leave, new WorldView { hpFrac = 1, tpState = TpState.Charged });
            Eq("ap_boss_drop_before_leave", Goal.Pickup, new WorldView { hpFrac = 1, tpState = TpState.Charged, pickupDist = 6 });
            Eq("ap_go_to_teleporter", Goal.GoToTeleporter, new WorldView { hpFrac = 1, tpState = TpState.Idle, tpDist = 120 });
            Eq("ap_start_teleporter", Goal.StartTeleporter, new WorldView { hpFrac = 1, tpState = TpState.Idle, tpDist = 2.5 });
            Eq("ap_wander_when_nothing", Goal.Wander, new WorldView { hpFrac = 1 });
            // The loot budget: late on a stage, only a chest close by is worth a detour from the teleporter.
            Eq("ap_loot_within_budget", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 200, chestDetourM = AutopilotPolicy.DetourM - 1, tpState = TpState.Idle, tpDist = 120, stageSeconds = AutopilotPolicy.LootBudgetS - 1 });
            // The budget is 240 s: with about 110 s for the teleporter charge, a round that uses all of it still
            // ends under 400 s. At 300 s round 63 started the teleporter at 311 s and stage 2 took 442 s.
            Eq("ap_a_chest_on_the_way_at_250_s_is_left", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 200, chestDetourM = 40, tpState = TpState.Idle, tpDist = 300, stageSeconds = 250 });
            Eq("ap_a_chest_on_the_way_at_230_s_is_bought", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 200, chestDetourM = 40, tpState = TpState.Idle, tpDist = 300, stageSeconds = 230 });
            Eq("ap_far_chest_after_budget_is_left", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 200, chestDetourM = 10, tpState = TpState.Idle, tpDist = 120, stageSeconds = AutopilotPolicy.LootBudgetS + 1 });
            Eq("ap_near_chest_after_budget_is_bought", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = AutopilotPolicy.NearLootM - 1, tpState = TpState.Idle, tpDist = 120, stageSeconds = AutopilotPolicy.LootBudgetS + 1 });
            // Once it is on its way to a near chest it stays on it a little past the line, so the goal doesn't flip.
            Eq("ap_chest_just_past_near_is_kept_while_looting", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = AutopilotPolicy.NearLootM + 10, tpState = TpState.Idle, tpDist = 120, stageSeconds = AutopilotPolicy.LootBudgetS + 1, looting = true });
            Eq("ap_chest_just_past_near_is_not_started", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = AutopilotPolicy.NearLootM + 10, tpState = TpState.Idle, tpDist = 120, stageSeconds = AutopilotPolicy.LootBudgetS + 1 });
            Eq("ap_far_chest_is_dropped_even_while_looting", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = AutopilotPolicy.KeepLootM + 1, tpState = TpState.Idle, tpDist = 120, stageSeconds = AutopilotPolicy.LootBudgetS + 1, looting = true });
            // The detour rule: inside the budget a chest is worth it when the way to the teleporter through it is
            // at most DetourM longer. In rounds 6 and 8 it stood 50 m from the teleporter and walked 350 m back
            // to the spawn for a chest. The detour is path, not straight lines: in round 38 the lines said a
            // chest was 70 m out of the way that added 990 m of path (issue 46).
            Eq("ap_chest_far_behind_is_left", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 350, chestDetourM = 650, tpState = TpState.Idle, tpDist = 50, stageSeconds = 200 });
            Eq("ap_chest_within_the_detour_is_bought", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 350, chestDetourM = AutopilotPolicy.DetourM - 1, tpState = TpState.Idle, tpDist = 50, stageSeconds = 200 });
            Eq("ap_chest_just_past_the_detour_is_kept_while_looting", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 120, chestDetourM = AutopilotPolicy.DetourM + 10, tpState = TpState.Idle, tpDist = 50, stageSeconds = 200, looting = true });
            Eq("ap_chest_just_past_the_detour_is_not_started", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 120, chestDetourM = AutopilotPolicy.DetourM + 10, tpState = TpState.Idle, tpDist = 50, stageSeconds = 200 });
            Eq("ap_chest_past_the_kept_detour_is_dropped", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 120, chestDetourM = AutopilotPolicy.DetourM + AutopilotPolicy.KeepDetourM + 1, tpState = TpState.Idle, tpDist = 50, stageSeconds = 200, looting = true });
            // A detour nobody measured is not "on the way", however near the chest is next to the teleporter.
            Eq("ap_a_detour_that_is_not_known_is_not_on_the_way", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 60, tpState = TpState.Idle, tpDist = 200, stageSeconds = 200 });
            Eq("ap_chest_far_behind_is_bought_without_a_teleporter", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 350, stageSeconds = 100 });
            // The first two minutes of a stage it loots freely: in rounds 13 and 15 the detour rule sent it to the
            // first boss 73 s in with one item, and it died.
            Eq("ap_early_in_a_stage_a_far_chest_is_bought", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 350, tpState = TpState.Idle, tpDist = 50, stageSeconds = 60 });
            // The free time is for chests it reaches within it. Round 49: 83 s in it set out for a chest 407 m
            // away and 800 m out of the way, dropped it when the two minutes ended, and walked 732 m to the one
            // that was on the way.
            Eq("ap_a_chest_it_cannot_reach_in_the_free_time_is_not_free", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 407, chestDetourM = 804, tpState = TpState.Idle, tpDist = 50, stageSeconds = 83 });
            Eq("ap_but_on_the_way_it_is_bought", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 468, chestDetourM = 44, tpState = TpState.Idle, tpDist = 50, stageSeconds = 83 });
            Eq("ap_a_chest_it_just_reaches_in_the_free_time_is_free", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = (AutopilotPolicy.FreeLootS - 83) * AutopilotPolicy.WalkMps - 5, chestDetourM = 804, tpState = TpState.Idle, tpDist = 50, stageSeconds = 83 });
            // Before the detour is measured (0), a chest it can't reach in the free time is not on the way either.
            Eq("ap_a_far_chest_late_in_the_free_time_waits_for_its_detour", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 150, tpState = TpState.Idle, tpDist = 50, stageSeconds = 100 });
            // A fight on the way makes it late: the chest it is on is kept half a minute past the free time.
            Eq("ap_a_free_chest_it_is_on_is_kept_when_it_runs_late", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 140, chestDetourM = 804, tpState = TpState.Idle, tpDist = 50, stageSeconds = AutopilotPolicy.FreeLootS + AutopilotPolicy.KeepFreeS - 21, looting = true });
            Eq("ap_a_free_chest_is_not_started_that_late", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 140, chestDetourM = 804, tpState = TpState.Idle, tpDist = 50, stageSeconds = AutopilotPolicy.FreeLootS + AutopilotPolicy.KeepFreeS - 21 });
            Eq("ap_a_free_chest_it_is_on_is_dropped_when_it_runs_very_late", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 140, chestDetourM = 804, tpState = TpState.Idle, tpDist = 50, stageSeconds = AutopilotPolicy.FreeLootS + AutopilotPolicy.KeepFreeS - 19, looting = true });
            Eq("ap_after_the_free_time_a_far_chest_is_left", Goal.GoToTeleporter, new WorldView { hpFrac = 1, affordableChestDist = 350, chestDetourM = 650, tpState = TpState.Idle, tpDist = 50, stageSeconds = AutopilotPolicy.FreeLootS + 1 });
            Eq("ap_no_teleporter_keeps_looting", Goal.Loot, new WorldView { hpFrac = 1, affordableChestDist = 200, stageSeconds = AutopilotPolicy.LootBudgetS + 1 });
            var seen = new WorldView { hpFrac = 1, enemiesInRange = 1 };
            var absent = new WorldView { noBody = true };
            T.Check("ap_lost_body_invalidates_fight", AutopilotPolicy.SenseDue(seen, false, false, 1, 1.25));
            T.Check("ap_new_body_replaces_fight", AutopilotPolicy.SenseDue(seen, true, true, 1, 1.25));
            T.Check("ap_body_back_immediately", AutopilotPolicy.SenseDue(absent, true, false, 1, 1.25));
            T.Check("ap_same_body_waits", !AutopilotPolicy.SenseDue(seen, true, false, 1, 1.25));
            T.Check("ap_body_still_absent", !AutopilotPolicy.SenseDue(absent, false, true, 1, 1.25));
            T.Check("ap_sense_at_deadline", AutopilotPolicy.SenseDue(seen, true, false, 1.25, 1.25));
            Eq("ap_no_body_waits", Goal.Wait, new WorldView { noBody = true, enemiesInRange = 4, hpFrac = 0.1 });

            // Saving up (issue 44): seven rounds started the stage 1 boss by 83 s, at level 1 with one chest bought,
            // and three of them died. All 14 that started it after 136 s kept at least 49% of their health.
            Eq("ap_short_of_money_early_it_saves_up", Goal.SaveUp, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 40, tpState = TpState.Idle, tpDist = 200, stageSeconds = 60 });
            Eq("ap_next_to_the_teleporter_it_still_saves_up", Goal.SaveUp, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 40, tpState = TpState.Idle, tpDist = 1, stageSeconds = 60 });
            Eq("ap_saving_up_ends_at_the_ready_time", Goal.GoToTeleporter, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 40, tpState = TpState.Idle, tpDist = 200, stageSeconds = AutopilotPolicy.ReadyS });
            Eq("ap_just_before_the_ready_time_it_saves_up", Goal.SaveUp, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 40, tpState = TpState.Idle, tpDist = 200, stageSeconds = AutopilotPolicy.ReadyS - 1 });
            // Saving up is for a weak character. In rounds 33 and 34 it also waited by chests on stage 2, at level 4
            // or 5, and that stage went from about 5 minutes to 11.
            Eq("ap_one_level_short_it_saves_up", Goal.SaveUp, new WorldView { hpFrac = 1, level = AutopilotPolicy.ReadyLevel - 1, saveUpChestDist = 40, tpState = TpState.Idle, tpDist = 200, stageSeconds = 60 });
            Eq("ap_no_saving_up_at_the_ready_level", Goal.GoToTeleporter, new WorldView { hpFrac = 1, level = AutopilotPolicy.ReadyLevel, saveUpChestDist = 40, tpState = TpState.Idle, tpDist = 200, stageSeconds = 60 });
            Eq("ap_no_saving_up_on_a_later_stage", Goal.GoToTeleporter, new WorldView { hpFrac = 1, level = 5, saveUpChestDist = 40, tpState = TpState.Idle, tpDist = 200, stageSeconds = 10 });
            // Only for a chest it would also walk to with the money in hand.
            Eq("ap_no_saving_up_for_a_chest_far_behind", Goal.GoToTeleporter, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 350, tpState = TpState.Idle, tpDist = 50, stageSeconds = AutopilotPolicy.FreeLootS + 5 });
            Eq("ap_saving_up_for_a_chest_within_the_detour", Goal.SaveUp, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 50 + AutopilotPolicy.DetourM - 1, tpState = TpState.Idle, tpDist = 50, stageSeconds = AutopilotPolicy.FreeLootS + 5 });
            Eq("ap_saving_up_is_kept_a_little_past_the_detour", Goal.SaveUp, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 50 + AutopilotPolicy.DetourM + 10, tpState = TpState.Idle, tpDist = 50, stageSeconds = AutopilotPolicy.FreeLootS + 5, saving = true });
            Eq("ap_saving_up_is_not_started_past_the_detour", Goal.GoToTeleporter, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 50 + AutopilotPolicy.DetourM + 10, tpState = TpState.Idle, tpDist = 50, stageSeconds = AutopilotPolicy.FreeLootS + 5 });
            Eq("ap_a_chest_it_can_pay_for_comes_before_saving_up", Goal.Loot, new WorldView { hpFrac = 1, level = 1, affordableChestDist = 80, saveUpChestDist = 10, tpState = TpState.Idle, tpDist = 200, stageSeconds = 60 });
            Eq("ap_a_fight_comes_before_saving_up", Goal.Fight, new WorldView { hpFrac = 1, level = 1, enemiesInRange = 1, saveUpChestDist = 10, tpState = TpState.Idle, tpDist = 200, stageSeconds = 60 });
            Eq("ap_an_item_comes_before_saving_up", Goal.Pickup, new WorldView { hpFrac = 1, level = 1, pickupDist = 5, saveUpChestDist = 10, tpState = TpState.Idle, tpDist = 200, stageSeconds = 60 });
            // Saving up is for before the boss. With no teleporter to start there is nothing to be ready for.
            Eq("ap_no_saving_up_without_a_teleporter", Goal.Wander, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 40, stageSeconds = 60 });
            Eq("ap_no_saving_up_once_the_teleporter_is_charged", Goal.Leave, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 40, tpState = TpState.Charged, tpDist = 30, stageSeconds = 60 });
            Eq("ap_no_saving_up_while_the_teleporter_charges", Goal.HoldZone, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 40, tpState = TpState.Charging, inZone = true, stageSeconds = 60 });

            Eq("ap_saving_up_is_not_kept_past_the_ready_time", Goal.GoToTeleporter, new WorldView { hpFrac = 1, level = 1, saveUpChestDist = 40, tpState = TpState.Idle, tpDist = 200, stageSeconds = AutopilotPolicy.ReadyS, saving = true });

            // A fight or an item on the way interrupts saving up; it doesn't end it. Otherwise its keep margins
            // are lost each time something attacks, which while saving up is the whole idea.
            var errand = new ChestErrand();
            T.Check("errand_none_at_the_start", !errand.Saving);
            errand.Note(Goal.SaveUp);
            T.Check("errand_saving", errand.Saving);
            errand.Note(Goal.Fight);
            T.Check("errand_saving_survives_a_fight", errand.Saving);
            errand.Note(Goal.Retreat);
            errand.Note(Goal.Pickup);
            T.Check("errand_saving_survives_a_retreat_and_an_item", errand.Saving);
            errand.Note(Goal.Loot);
            T.Check("errand_buying_a_chest_ends_saving", !errand.Saving);
            errand.Note(Goal.Fight);
            T.Check("errand_a_fight_does_not_bring_saving_back", !errand.Saving);
            errand.Note(Goal.SaveUp);
            errand.Note(Goal.GoToTeleporter);
            T.Check("errand_ends_when_it_heads_for_the_teleporter", !errand.Saving);
            errand.Note(Goal.SaveUp);
            errand.Note(Goal.Wait);
            T.Check("errand_ends_without_a_body", !errand.Saving);
            errand.Note(Goal.SaveUp);
            errand.Reset();
            T.Check("errand_reset", !errand.Saving);

            // How long it stays after one chest without getting closer (issue 46). The distance comes from the
            // chest survey, read as a line, a careful path or a bold path; the three differ in length, so each
            // has its own nearest point.
            const int careful = RouteProgress.Careful, bold = RouteProgress.Bold, line = RouteProgress.Line;
            var cp = new ChestPatience(30);
            bool outOf = false;
            for (int i = 0; i < 29; i++) outOf |= cp.Spend("a", false, 1, careful, 50);
            T.Check("chest_patience_holds_for_half_a_minute", !outOf);
            T.Check("chest_patience_runs_out", cp.Spend("a", false, 1, careful, 50) | cp.Spend("a", false, 1, careful, 50));
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 60; i++) outOf |= cp.Spend("a", false, 1, careful, 500 - 5 * i);
            T.Check("chest_patience_getting_closer_is_not_waiting", !outOf);
            // A fight interrupts the walk; the count goes on where it was.
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 20; i++) outOf |= cp.Spend("a", false, 1, careful, 50);
            for (int i = 0; i < 5; i++) outOf |= cp.Spend(null, true, 1, line, 0);
            for (int i = 0; i < 10; i++) outOf |= cp.Spend("a", false, 1, careful, 50);
            T.Check("chest_patience_a_fight_does_not_start_the_count_over", !outOf && cp.Spend("a", false, 1, careful, 50));
            // A fight that pushed it back is not a new start: walking back to where it was is no progress.
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 20; i++) outOf |= cp.Spend("a", false, 1, careful, 50);
            for (int i = 0; i < 5; i++) outOf |= cp.Spend(null, true, 1, line, 0);
            for (int i = 0; i < 10; i++) outOf |= cp.Spend("a", false, 1, careful, 80 - i);
            T.Check("chest_patience_a_fight_that_pushed_it_back_is_not_progress", !outOf && cp.Spend("a", false, 1, careful, 70));
            // Coming back to a chest, every way of reading starts from here, not only the one in use.
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 20; i++) outOf |= cp.Spend("a", false, 1, bold, 100);
            cp.Spend(null, false, 1, line, 0);
            for (int i = 0; i < 5; i++) outOf |= cp.Spend("a", false, 1, careful, 300 - 8 * i);
            for (int i = 0; i < 15; i++) outOf |= cp.Spend("a", false, 1, bold, 260 - 8 * i);
            T.Check("chest_patience_coming_back_forgets_the_other_readings", !outOf);
            // It left the chest for something else and comes back from further away: the old nearest point
            // would not be beaten for a long time. It sets out anew, with the time it had spent kept.
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 20; i++) outOf |= cp.Spend("a", false, 1, careful, 100);
            cp.Spend(null, false, 1, line, 0);
            for (int i = 0; i < 25; i++) outOf |= cp.Spend("a", false, 1, careful, 300 - 8 * i);
            T.Check("chest_patience_coming_back_from_further_away_is_not_waiting", !outOf);
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 20; i++) outOf |= cp.Spend("a", false, 1, careful, 100);
            for (int i = 0; i < 5; i++) outOf |= cp.Spend("b", false, 1, careful, 40 - i * 2);
            for (int i = 0; i < 9; i++) outOf |= cp.Spend("a", false, 1, careful, 300);
            T.Check("chest_patience_coming_back_keeps_the_time_spent", !outOf && (cp.Spend("a", false, 1, careful, 300) | cp.Spend("a", false, 1, careful, 300)));
            // Another way of reading is another measure: the bold path is 300 m where the careful one was 100.
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 20; i++) outOf |= cp.Spend("a", false, 1, careful, 100);
            for (int i = 0; i < 25; i++) outOf |= cp.Spend("a", false, 1, bold, 300 - 8 * i);
            T.Check("chest_patience_another_way_of_reading_is_not_a_step_back", !outOf);
            // But switching back and forth between two readings without getting closer still ends.
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 70 && !outOf; i++) outOf |= cp.Spend("a", false, 1, i % 2 == 0 ? careful : line, i % 2 == 0 ? 120 + (i % 4) : 30);
            T.Check("chest_patience_alternating_readings_still_run_out", outOf);
            cp = new ChestPatience(30);
            outOf = false;
            for (int i = 0; i < 29; i++) { outOf |= cp.Spend("a", false, 1, careful, 50); }
            cp.Reset();
            for (int i = 0; i < 29; i++) { outOf |= cp.Spend("a", false, 1, careful, 50); }
            T.Check("chest_patience_reset_forgets", !outOf);
            cp = new ChestPatience(30);
            for (int i = 0; i < 31; i++) outOf |= cp.Spend("a", false, 1, careful, 50);
            outOf = false;
            for (int i = 0; i < 29; i++) outOf |= cp.Spend("a", false, 1, careful, 50);
            T.Check("chest_patience_starts_over_after_running_out", !outOf);

            // Which chest to save up for: the nearest of the cheap ones it can't pay for yet.
            T.Check("save_none_without_chests", SaveUpChest.Pick(new double[0], new double[0], 10) == -1);
            T.Check("save_none_when_it_can_pay_for_all", SaveUpChest.Pick(new double[] { 25, 25 }, new double[] { 10, 20 }, 30) == -1);
            T.Check("save_the_nearest_cheap_chest", SaveUpChest.Pick(new double[] { 25, 25, 25 }, new double[] { 90, 30, 60 }, 10) == 1);
            T.Check("save_not_for_a_large_chest_next_to_it", SaveUpChest.Pick(new double[] { 50, 25 }, new double[] { 5, 120 }, 10) == 1);
            T.Check("save_a_quarter_dearer_still_counts", SaveUpChest.Pick(new double[] { 30, 25 }, new double[] { 5, 120 }, 10) == 0);
            T.Check("save_a_chest_it_can_pay_for_is_not_the_cheapest", SaveUpChest.Pick(new double[] { 25, 50 }, new double[] { 5, 120 }, 30) == 1);
            T.Check("save_a_free_chest_is_ignored", SaveUpChest.Pick(new double[] { 0, 25 }, new double[] { 5, 120 }, 10) == 1);
            T.Check("save_lists_of_different_length_pick_none", SaveUpChest.Pick(new double[] { 25, 25 }, new double[] { 5 }, 10) == -1);
            // The chest it is already saving up for is kept until another is clearly nearer: the pick is by
            // straight line and runs four times a second, and two chests at about the same distance would swap.
            T.Check("save_keeps_its_chest_over_one_a_little_nearer", SaveUpChest.Pick(new double[] { 25, 25 }, new double[] { 40, 40 - SaveUpChest.KeepM + 1 }, 10, 0) == 0);
            T.Check("save_changes_to_a_chest_clearly_nearer", SaveUpChest.Pick(new double[] { 25, 25 }, new double[] { 40, 40 - SaveUpChest.KeepM - 1 }, 10, 0) == 1);
            T.Check("save_does_not_keep_a_chest_it_can_pay_for", SaveUpChest.Pick(new double[] { 25, 50 }, new double[] { 5, 120 }, 30, 0) == 1);
            T.Check("save_does_not_keep_a_chest_that_became_too_dear", SaveUpChest.Pick(new double[] { 50, 25 }, new double[] { 5, 120 }, 10, 0) == 1);
            T.Check("save_ignores_a_current_chest_that_is_gone", SaveUpChest.Pick(new double[] { 25, 25 }, new double[] { 60, 30 }, 10, 7) == 1);

            var stuck = new StuckDetector();
            T.Check("stuck_not_at_start", !stuck.Update(0, 0, 0, 0));
            T.Check("stuck_not_before_window", !stuck.Update(0.2, 0, 0, 1.0));
            T.Check("stuck_after_window", stuck.Update(0.3, 0, 0.3, 1.6));
            T.Check("stuck_fires_once_per_window", !stuck.Update(0.3, 0, 0.3, 1.7));
            var moving = new StuckDetector();
            moving.Update(0, 0, 0, 0);
            T.Check("moving_2m_is_not_stuck", !moving.Update(2, 0, 0, 1.0) && !moving.Update(4, 0, 0, 2.0) && !moving.Update(6, 0, 0, 3.0));
            moving.Reset();
            T.Check("reset_starts_over", !moving.Update(6, 0, 0, 9.0));

            var skip = new SkipList();
            skip.Skip("chest#4", 10);
            T.Check("skip_holds", skip.IsSkipped("chest#4", 29.9) && !skip.IsSkipped("chest#5", 11));
            T.Check("skip_expires_after_20s", !skip.IsSkipped("chest#4", 30.1));
            T.Check("skip_null_is_not_skipped", !skip.IsSkipped(null, 11));
            var ledge = new LedgeFall();
            T.Check("ledge_in_the_air_before_it_ever_stood_is_no_fall", !ledge.Note(false, 0, -50, 0, 0));
            ledge.Note(true, 1, 80, 2, 1.0);
            T.Check("ledge_a_hop_is_no_fall", !ledge.Note(false, 1, 83.7, 2, 1.5) && !ledge.Note(false, 2, 80.5, 2, 2.0));
            ledge.Note(true, 3, 80, 2, 2.2);
            T.Check("ledge_a_short_drop_is_no_fall", !ledge.Note(false, 4, 80 - LedgeFall.DropM + 0.5, 2, 2.6));
            T.Check("ledge_a_drop_past_the_mark_is_a_fall", ledge.Note(false, 5, 80 - LedgeFall.DropM, 2, 3.0));
            T.Check("ledge_fall_says_where_it_stood_and_when_it_left", ledge.FromX == 3 && ledge.FromY == 80 && ledge.LeftAt == 2.6);
            T.Check("ledge_fall_is_said_once", !ledge.Note(false, 6, 50, 2, 3.5));
            ledge.Note(true, 7, 45, 2, 4.0);
            T.Check("ledge_landing_starts_over", !ledge.Note(false, 7, 44, 2, 4.2) && ledge.Note(false, 7, 36, 2, 4.9) && ledge.FromY == 45);
            // A new stage or a new body: where the old one stood says nothing about this one.
            ledge.Note(true, 0, 200, 0, 5.0);
            ledge.Reset();
            T.Check("ledge_reset_forgets_where_it_stood", !ledge.Note(false, 0, 20, 0, 5.1));

            var air = new HuntressFlight();
            var airborne = new LedgeFall();
            var facing = new V3(1, 0, 0);
            airborne.Note(false, 1, 20, 0, 1);
            T.Check("air_no_footing_yet", !airborne.InAir);
            airborne.Note(true, 1, 20, 0, 2);
            airborne.Note(false, 1, 21, 0, 3);
            air.Sample(airborne, new V3(1, 21, 0), 3, false, false, facing);
            T.Check("air_no_skill_no_report", airborne.InAir && !air.Tracked);
            air.Sample(airborne, new V3(2, 24, 0), 3.5, true, false, facing);
            air.Sample(airborne, new V3(-8, 32, 0), 4, true, false, new V3(0, 0, 1));
            air.Sample(airborne, new V3(-9, 30, 0), 8, true, false, null);
            air.Sample(airborne, new V3(-10, 19, 0), 9, false, true, null);
            T.Check("air_late_ballista_keeps_first_sample", air.Tracked && air.BallistaAt == .5
                && air.BallistaFrom.X == 2 && air.Aim.Value.X == 1 && air.BallistaLast.X == -9);
            T.Check("air_peak_and_later_blink", air.Peak.Y == 32 && air.BlinkAt == 6);
            T.Check("air_pairs_with_fall", airborne.Note(false, -11, 10, 0, 9.5));
            airborne.Note(true, -12, 9, 0, 10);
            T.Check("air_first_contact_preserves_origin", !airborne.InAir && airborne.ActiveFall == 1 && air.From.Y == 20);
            air = default;
            T.Check("air_clear_previous_flight", !air.Tracked && !air.Aim.HasValue);
            airborne.Note(false, -12, 8, 0, 11);
            air.Sample(airborne, new V3(-12, 8, 0), 11, false, true, null);
            air.Sample(airborne, new V3(-12, 7, 0), 11.5, false, true, null);
            airborne.Note(true, -12, 7, 0, 12);
            T.Check("air_blink_without_fall", air.Tracked && air.BlinkAt == 0 && !air.BallistaAt.HasValue
                && air.Peak.Y == 8 && airborne.ActiveFall == 0 && !airborne.InAir);
            var trip = new LedgeFall();
            var reloc = new RelocationTrace();
            T.Check("relocation_baseline", !reloc.Note(true, new V3(94, -285, -328), 30, 4));
            T.Check("relocation_without_fall", reloc.Note(true, new V3(102, -151, -277), 30.02, 5)
                && reloc.Last == 1 && reloc.MapZone && reloc.WasGrounded && reloc.From.Y == -285 && reloc.Metres > 140);
            T.Check("relocation_once", !reloc.Note(true, new V3(103, -151, -277), 30.04, 5) && reloc.Last == 1);
            T.Check("relocation_at_threshold", !reloc.Note(false, new V3(118, -151, -277), 30.06, 5));
            T.Check("relocation_unconfirmed_step", reloc.Note(false, new V3(134, -151, -277), 30.08, 5)
                && !reloc.MapZone && !reloc.WasGrounded && reloc.Last == 2);
            T.Check("relocation_small_confirmed", reloc.Note(true, new V3(135, -151, -277), 30.10, 6)
                && reloc.MapZone && reloc.Metres == 1 && reloc.Last == 3);
            T.Check("relocation_gap_not_a_step", !reloc.Note(true, new V3(175, -151, -277), 31, 6));
            T.Check("relocation_confirmed_across_gap", reloc.Note(true, default, 32, 7) && reloc.MapZone && reloc.Last == 4);
            reloc.Reset();
            T.Check("relocation_new_body", !reloc.Note(false, new V3(2, -200, 1), 1, 10) && reloc.Last == 0);
            T.Check("relocation_before_standing", reloc.Note(true, new V3(2, -150, 1), 1.1, 10) && reloc.Last == 5);
            T.Check("relocation_clock_reset", !reloc.Note(true, default, 0, 11));
            trip.Note(true, 1, 25, 1, 1);
            trip.Note(false, 2, 23, 1, 2);
            trip.Note(true, 2, 22, 1, 3);
            T.Check("no_landing_for_small_step", !trip.Landed && trip.Number == 0);
            trip.Note(false, 3, 14, 1, 4);
            trip.Note(false, 4, 11, 1, 5);
            trip.Note(true, 6, 10, 1, 6);
            T.Check("first_contact_pairs_with_one_fall", trip.Landed && trip.Number == 1 && !trip.Displaced && trip.LeftAt == 4);
            trip.Note(true, 6, 10, 1, 7);
            T.Check("landing_once", !trip.Landed && trip.LastLanding == 1);
            trip.Note(false, 6, 1, 1, 8);
            trip.Note(false, 60, 80, 1, 9);
            trip.Note(true, 60, 79, 1, 10);
            T.Check("relocation_before_contact", trip.Landed && trip.Number == 2 && trip.Displaced);
            T.Check("relocation_contact_fall_id", trip.ActiveFall == 2);
            trip.Note(false, 60, 70, 1, 11);
            trip.Reset();
            T.Check("relocation_no_stale_fall_id", trip.ActiveFall == 0);
            trip.Note(true, 1, 10, 1, 12);
            T.Check("body_change_cancels_contact_preserves_number", !trip.Landed && trip.Number == 3 &&
                trip.LastLanding == 0 && !trip.Displaced);
            T.Equal("tap_from_link", "link", LedgeFall.JumpSource(8, 7.7, 7.9, true));
            T.Equal("tap_from_recovery", "recovery", LedgeFall.JumpSource(8, -1, 7.9, false));
            T.Equal("later_fight_tap", "fight", LedgeFall.JumpSource(8, 7.9, 7.8, true));
            T.Equal("tie_does_not_guess", "both", LedgeFall.JumpSource(8, 7.9, 7.9, true));
            T.Equal("old_tap_expires", "none", LedgeFall.JumpSource(8, 7, 7.5, true));
            T.Equal("no_tap_at_startup", "none", LedgeFall.JumpSource(0, -1, -1, false));
            var row = new StuckDetector();
            row.Update(0, 0, 0, 0);
            T.Check("stuck_counts_windows_in_a_row", row.Update(0, 0, 0, 1.6) && row.InARow == 1 && row.Update(0, 0, 0, 3.2) && row.InARow == 2);
            row.Update(5, 0, 0, 3.3);
            T.Check("stuck_moving_on_ends_the_row", row.InARow == 0);
            // Issue 61: a stuck walker taps jump, and a hop is 3.75 m up. Counted as moving, each hop ended the
            // row, so a body that hopped on one spot for 16 minutes was never four windows stuck.
            var hop = new StuckDetector();
            hop.Update(0, 0, 0, 0);
            bool first = hop.Update(0, 0, 0, 1.6);
            hop.Update(0, 3.7, 0, 2.1);
            hop.Update(0, 0, 0, 2.6);
            T.Check("stuck_a_hop_on_the_spot_is_not_moving_on", first && hop.InARow == 1);
            T.Check("stuck_hopping_on_the_spot_adds_up", hop.Update(0.1, 2, 0, 3.2) && hop.InARow == 2);
            T.Check("stuck_a_step_up_a_slope_still_moves_on", !hop.Update(1.2, 0.8, 0, 3.4) && hop.InARow == 0);
            // The walker stands at a ledge for DropDown.AfterS before it steps off, and on the way there the
            // bold plan starts the count once more. Four stuck windows are shorter than that, so a walker that
            // gave up at the ledge and started over never dropped: while a drop is still to come it doesn't give up.
            T.Check("drop_is_awaited_at_a_ledge_over_the_goal", DropDown.Awaited(true, -6, 30));
            // #175. From the upper shelf the teleporter is slightly higher, but the route runs below it.
            T.Check("plains_probe_after_no_route", DropDown.CheckLanding(true, true, 1, 234, 5, 10));
            T.Check("plains_no_pursuit", !DropDown.CheckLanding(false, true, 1, 234, 6, 10));
            T.Check("plains_no_airborne", !DropDown.CheckLanding(true, false, 1, 234, 6, 10));
            T.Check("plains_no_low_health", !DropDown.CheckLanding(true, true, .6, 234, 6, 10));
            T.Check("plains_wait_for_path", !DropDown.CheckLanding(true, true, 1, 234, 3, 10));
            T.Check("plains_leave_near_goal_alone", !DropDown.CheckLanding(true, true, 1, 30, 6, 10));
            T.Check("plains_no_overshoot", !DropDown.CheckLanding(true, true, 1, 234, 6, 18));
            T.Check("plains_landing_on_route", DropDown.Landing(32, .99, .8, 270));
            T.Check("plains_no_route_below", !DropDown.Landing(32, .99, .8, null));
            T.Check("plains_no_void", !DropDown.Landing(double.PositiveInfinity, .99, .8, 270));
            T.Check("plains_no_cliff_face", !DropDown.Landing(32, .35, .8, 270));
            T.Check("plains_no_narrow_ledge", !DropDown.Landing(32, .99, 6, 270));
            T.Check("plains_no_deep_fall", !DropDown.Landing(42, .99, .8, 270));
            T.Check("drop_is_not_awaited_for_a_goal_that_moves", !DropDown.Awaited(false, -6, 30));
            T.Check("drop_is_not_awaited_on_the_level", !DropDown.Awaited(true, -3, 30));
            T.Check("drop_is_not_awaited_far_from_the_goal", !DropDown.Awaited(true, -6, 81));
            T.Check("drop_is_awaited_before_it_is_allowed", DropDown.Awaited(true, -6, 30) && !DropDown.Allowed(true, -6, 30, DropDown.AfterS - 1));
            T.Check("drop_awaited_agrees_with_allowed", DropDown.Awaited(true, -4, 80) && DropDown.Allowed(true, -4, 80, DropDown.AfterS));
            row.Update(5, 0, 0, 5.0);
            row.Reset();
            T.Check("stuck_reset_ends_the_row", row.InARow == 0 && !row.Update(5, 0, 0, 99));
            var patience = new Patience(30);
            T.Check("patience_holds_under_the_limit", !patience.Spend("item#1", 29));
            T.Check("patience_other_target_has_its_own_clock", !patience.Spend("item#2", 29));
            T.Check("patience_adds_up_across_interruptions", patience.Spend("item#1", 2));
            patience.Reset("item#1");
            T.Check("patience_reset_starts_over", !patience.Spend("item#1", 29));
            T.Check("patience_null_never_runs_out", !patience.Spend(null, 999));
            // Coming back to a target from further away: the old nearest point says nothing. In round 19 it left
            // for chests, came back to the teleporter walk 400 m further out and was called stuck while walking.
            var back = new Patience(30);
            back.Spend("tp", 1, 400);
            back.Spend("tp", 20, 400);
            back.Rebase("tp", 900);
            T.Check("patience_rebase_keeps_the_time_spent", back.Spend("tp", 11, 900));
            back.Reset("tp");
            back.Spend("tp", 20, 400);
            back.Rebase("tp", 900);
            T.Check("patience_progress_after_a_rebase_starts_over", !back.Spend("tp", 11, 890) && !back.Spend("tp", 15, 890));
            back.Rebase("unknown", 5);
            T.Check("patience_rebase_of_an_unknown_target_is_nothing", !back.Spend("unknown", 29, 100));
            var far = new Patience(30);
            bool ran = false;
            for (int s = 0; s < 60; s++) ran |= far.Spend("chest", 1, 200 - 3 * s);      // a minute's walk, closer all the time
            T.Check("patience_getting_closer_is_not_waiting", !ran);
            for (int s = 0; s < 29; s++) ran |= far.Spend("chest", 1, 23);
            T.Check("patience_holds_for_30_s_without_getting_closer", !ran);
            T.Check("patience_runs_out_when_no_closer", far.Spend("chest", 1, 22.5));
            skip.Skip("chest#4", 31);
            T.Check("skip_second_time_lasts_twice_as_long", skip.IsSkipped("chest#4", 70.9) && !skip.IsSkipped("chest#4", 71.1));
            skip.Skip("chest#4", 72);
            T.Check("skip_third_time_lasts_four_times", skip.IsSkipped("chest#4", 151.9) && !skip.IsSkipped("chest#4", 152.1));
            for (int n = 0; n < 20; n++) skip.Skip("far", 0);
            T.Check("skip_is_capped_at_ten_minutes", skip.IsSkipped("far", 599) && !skip.IsSkipped("far", 601));

            var secs = new UntilClock(5, null, null);
            T.Check("until_seconds_starts_at_first_call", !secs.Done(100, 1, null) && !secs.Done(104.9, 1, null));
            T.Check("until_seconds_uses_game_time", !secs.Done(104.9, 1, null) && secs.Done(105, 1, null));
            T.Check("until_stage", !new UntilClock(null, 2, null).Done(0, 1, null) && new UntilClock(null, 2, null).Done(0, 2, null));
            T.Check("until_event", !new UntilClock(null, null, "boss.defeated").Done(0, 1, "purchase") && new UntilClock(null, null, "boss.defeated").Done(0, 1, "boss.defeated"));
            T.Check("until_nothing_never_ends", !new UntilClock(null, null, null).Done(1e9, 99, "run.end"));
            // An event kind alone is too coarse: teleporter.state comes three times on a stage.
            var left = new UntilClock(null, null, "teleporter.state", Fields("{\"state\":\"finished\"}"));
            T.Check("until_event_match", !left.Done(0, 1, "teleporter.state", Fields("{\"state\":\"charging\",\"charge\":0}"))
                && left.Done(0, 1, "teleporter.state", Fields("{\"state\":\"finished\",\"charge\":1}")));
            T.Check("until_event_match_needs_the_kind_and_the_data", !left.Done(0, 1, "teleporter.state")
                && !left.Done(0, 1, "boss.defeated", Fields("{\"state\":\"finished\"}")));
            T.Check("until_event_without_match_takes_any_data", new UntilClock(null, null, "boss.defeated").Done(0, 1, "boss.defeated", Fields("{\"name\":\"x\"}")));

            // The same comparison as an act step's wait_for: every field asked for, compared as JSON.
            var sent = Fields("{\"name\":\"Stone Titan\",\"n\":2,\"deep\":{\"a\":[1,2]}}");
            T.Check("match_nothing_asked_takes_everything", EventMatch.Fields(sent, null) && EventMatch.Fields(null, null) && EventMatch.Fields(null, new JsonObject()));
            T.Check("match_every_field_asked_for", EventMatch.Fields(sent, Fields("{\"name\":\"Stone Titan\",\"n\":2}")) && !EventMatch.Fields(sent, Fields("{\"name\":\"Stone Titan\",\"n\":3}")));
            T.Check("match_a_field_the_event_lacks", !EventMatch.Fields(sent, Fields("{\"stage\":2}")) && !EventMatch.Fields(null, Fields("{\"stage\":2}")));
            T.Check("match_compares_as_json", EventMatch.Fields(sent, Fields("{\"deep\":{\"a\":[1,2]}}")) && !EventMatch.Fields(sent, Fields("{\"n\":\"2\"}")));

            // loot: how much of a round goes into chests and dropped items. full is the 0 of WorldView, so every line
            // above is a round without the option.
            T.Check("loot_full_is_the_default", new WorldView().loot == LootMode.Full);
            var rich = new WorldView { hpFrac = 1, level = 1, tpState = TpState.Idle, tpDist = 100, pickupDist = 5, affordableChestDist = 20, saveUpChestDist = 10, stageSeconds = 20 };
            var l = rich; l.loot = LootMode.None;
            Eq("ap_loot_none_walks_past_items_and_chests", Goal.GoToTeleporter, l);
            l.tpDist = 2;
            Eq("ap_loot_none_starts_the_teleporter", Goal.StartTeleporter, l);
            l.enemiesInRange = 1;
            Eq("ap_loot_none_still_fights", Goal.Fight, l);
            l = rich; l.loot = LootMode.None; l.tpState = TpState.Unknown; l.tpDist = 0;
            Eq("ap_loot_none_without_a_teleporter_takes_nothing", Goal.Wander, l);
            l = rich; l.loot = LootMode.Near;
            Eq("ap_loot_near_takes_an_item_close_by", Goal.Pickup, l);
            l.pickupDist = 0;
            Eq("ap_loot_near_buys_a_chest_close_by", Goal.Loot, l);
            l.affordableChestDist = 150; l.chestDetourM = 60;
            Eq("ap_loot_near_buys_a_chest_on_the_way", Goal.Loot, l);
            l.chestDetourM = 300;
            Eq("ap_loot_near_has_no_free_time_for_far_chests", Goal.GoToTeleporter, l);
            l.loot = LootMode.Full;
            Eq("ap_loot_full_does", Goal.Loot, l);
            l.affordableChestDist = 0;
            Eq("ap_loot_full_saves_up", Goal.SaveUp, l);
            l.loot = LootMode.Near;
            Eq("ap_loot_near_never_saves_up", Goal.GoToTeleporter, l);
            l.affordableChestDist = 200; l.chestDetourM = 0; l.tpState = TpState.Unknown; l.tpDist = 0;
            Eq("ap_loot_near_without_a_teleporter_leaves_a_far_chest", Goal.Wander, l);
            T.Check("loot_item_range", AutopilotPolicy.ItemRangeM(LootMode.Full) == 60 && AutopilotPolicy.ItemRangeM(LootMode.Near) == AutopilotPolicy.NearLootM
                && AutopilotPolicy.ItemRangeM(LootMode.None) == 0);

            // Once the teleporter has finished the stage is over in a few seconds. 98 of 436 recorded walks to a
            // chest began after that, and none could end.
            Eq("ap_no_chest_once_the_teleporter_has_finished", Goal.Wander, new WorldView { hpFrac = 1, tpState = TpState.Finished, tpDist = 5, affordableChestDist = 20 });
            Eq("ap_it_still_fights_then", Goal.Fight, new WorldView { hpFrac = 1, tpState = TpState.Finished, enemiesInRange = 1, affordableChestDist = 20 });
            T.Check("chests_count_until_the_teleporter_is_started", AutopilotPolicy.ChestsCount(TpState.Unknown) && AutopilotPolicy.ChestsCount(TpState.Idle)
                && !AutopilotPolicy.ChestsCount(TpState.Charging) && !AutopilotPolicy.ChestsCount(TpState.Charged) && !AutopilotPolicy.ChestsCount(TpState.Finished));

            // director.set charge: with after_boss the teleporter's zone is full the moment its own boss is dead. A
            // two-stage round stood 72 and 60 s in the zone of a boss that was dead already.
            T.Equal("charge_modes", "full,after_boss", string.Join(",", ChargeEnd.Modes));
            T.Check("charge_after_boss_fills_the_teleporters_zone", ChargeEnd.FillsNow(ChargeEnd.AfterBoss, true, true, 0.2));
            T.Check("charge_full_is_left_to_the_game", !ChargeEnd.FillsNow(ChargeEnd.Full, true, true, 0.2));
            T.Check("charge_another_boss_group_fills_nothing", !ChargeEnd.FillsNow(ChargeEnd.AfterBoss, true, false, 0.2));
            T.Check("charge_only_the_server_fills", !ChargeEnd.FillsNow(ChargeEnd.AfterBoss, false, true, 0.2));
            T.Check("charge_a_full_zone_is_not_filled_again", !ChargeEnd.FillsNow(ChargeEnd.AfterBoss, true, true, 1));
        }
    }
}
