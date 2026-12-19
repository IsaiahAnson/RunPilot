namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class ObjectivesTests
    {
        public static void Run()
        {
            T.Check("boss_visible_over_add", Objectives.PreferBoss(true, true, 15, 1, false));
            T.Check("boss_hidden", !Objectives.PreferBoss(true, false, 15, 1, false));
            T.Check("boss_immediate_danger", !Objectives.PreferBoss(true, true, 4, 1, false));
            T.Check("boss_retreat_first", !Objectives.PreferBoss(true, true, 14, .4, true));
            var v = new WorldView { hpFrac = 1, tpState = TpState.Charging, zoneFrac = .74, inZone = true };
            T.Check("hold_avoids_400m_detour", !Objectives.WalkToZone(v));
            v.inZone = false;
            T.Check("hold_walks_back_from_outside", Objectives.WalkToZone(v));
            v = new WorldView { hpFrac = .7, level = 2, noGear = true, tpState = TpState.Idle, tpDist = 1, stageSeconds = 130 };
            T.Check("lost_chest_reassess", AutopilotPolicy.Choose(v) == Goal.Prepare);
            v.tpDist = 5;
            T.Check("prepare_recheck_before_interact", !Objectives.Prepare(v) && Objectives.Prepare(v, inReach: true));
            v.tpDist = 1;
            v.affordableChestDist = 10;
            T.Check("lost_chest_alternative", AutopilotPolicy.Choose(v) == Goal.Loot);
            v.affordableChestDist = 0;
            v.loot = LootMode.Near;
            T.Check("prepare_near_unchanged", AutopilotPolicy.Choose(v) == Goal.StartTeleporter);
            v.loot = LootMode.None;
            T.Check("prepare_none_unchanged", AutopilotPolicy.Choose(v) == Goal.StartTeleporter);
            v.loot = LootMode.Full;
            v.stageSeconds = 150;
            T.Check("prepare_bounded", AutopilotPolicy.Choose(v) == Goal.StartTeleporter);
            v.stageSeconds = 80;
            v.noGear = false;
            T.Check("prepared_go", AutopilotPolicy.Choose(v) == Goal.StartTeleporter);
            v.hpFrac = .53;
            T.Check("prepare_recover", AutopilotPolicy.Choose(v) == Goal.Prepare);
            var edge = new WorldView { hpFrac = 1, tpState = TpState.Charging, zoneFrac = .94,
                inZone = true, returning = true, enemiesInRange = 1 };
            T.Check("edge_in_zone_can_evade", AutopilotPolicy.Choose(edge) == Goal.HoldZone && Objectives.EvadeInZone(edge));
            edge.inZone = false;
            T.Check("knockback_rejoins_zone", AutopilotPolicy.Choose(edge) == Goal.HoldZone && Objectives.WalkToZone(edge));
            edge.inZone = true;
            edge.enemiesInRange = 0;
            T.Check("back_inside_no_detour", AutopilotPolicy.Choose(edge) == Goal.HoldZone && !Objectives.WalkToZone(edge) && !Objectives.EvadeInZone(edge));
            var search = new BossSearch();
            T.Check("search_never_interferes_with_charge", search.Note(0, .99, true, false, true) == SearchPoint.None);
            T.Check("search_waits_for_lost_sight", search.Note(10, 1, true, false, true) == SearchPoint.None);
            T.Check("search_starts_at_vantage", search.Note(15, 1, true, false, true) == SearchPoint.LastSight);
            T.Check("search_ends_when_visible", search.Note(16, 1, true, true, true) == SearchPoint.None);
            T.Check("search_resets_delay", search.Note(17, 1, true, false, true) == SearchPoint.None);
            T.Check("search_again", search.Note(22, 1, true, false, true) == SearchPoint.LastSight);
            T.Check("search_bound", search.Note(31, 1, true, false, true) == SearchPoint.None);
            T.Check("search_alternate", search.Note(36, 1, true, false, true) == SearchPoint.Center);
            T.Check("search_defeated", search.Note(37, 1, false, false, true) == SearchPoint.None);
            T.Check("search_no_vantage_wait", search.Note(50, 1, true, false, false) == SearchPoint.None);
            T.Check("search_unknown_boss_position", search.Note(55, 1, true, false, false) == SearchPoint.Center);
            T.Check("search_stops_on_charge_change", search.Note(56, .999, true, false, false) == SearchPoint.None);
            // Seed 216367, full zone, no recorded sighting. Repeating
            // Center from 0.04 radii made no progress for a minute.
            T.Check("blind_start", search.Note(100, 1, true, false, false) == SearchPoint.None);
            T.Check("blind_center_first", search.Note(105, 1, true, false, false) == SearchPoint.Center);
            T.Check("blind_pause", search.Note(114, 1, true, false, false) == SearchPoint.None);
            T.Check("blind_try_another_position", search.Note(118, 1, true, false, false) == SearchPoint.Scout && search.Sector == 0);
            T.Check("blind_outward_first", !search.Returning);
            T.Check("blind_no_retarget", search.Note(125, 1, true, false, false) == SearchPoint.Scout && search.Sector == 0);
            T.Check("blind_walk_back", search.Returning);
            T.Check("blind_walk_bounded", search.Note(126, 1, true, false, false) == SearchPoint.None);
            T.Check("blind_return", search.Note(131, 1, true, false, false) == SearchPoint.Center);
            T.Check("blind_rotate", search.Note(144, 1, true, false, false) == SearchPoint.Scout && search.Sector == 1);
            T.Check("blind_visible_stops", search.Note(145, 1, true, true, false) == SearchPoint.None);
            T.Check("blind_new_wait", search.Note(146, 1, true, false, false) == SearchPoint.None);
            T.Check("blind_dead_stops", search.Note(164, 1, false, false, false) == SearchPoint.None);
            T.Check("blind_normal_zone", BossSearch.Distance(60, .04) == 16);
            T.Check("blind_shrinking_zone", BossSearch.Distance(30, .12) == 9);
            T.Check("blind_small_zone", BossSearch.Distance(15, .05) == 0);
            T.Check("blind_near_edge", BossSearch.Distance(60, .58) == 0);
            T.Check("blind_safe_floor", BossSearch.Floor(.9, .4, 1.8));
            T.Check("blind_no_steep_bank", !BossSearch.Floor(.32, 0, 0));
            T.Check("blind_no_drop", !BossSearch.Floor(.95, -2.8, -2.8));
            T.Check("blind_no_lower_floor", !BossSearch.Floor(.97, -.5, -7));
            var reward = new Reward();
            reward.Paid(90, "ItemIndex.B");
            T.Check("wrong_pickup_does_not_close_paid_window", !reward.Accepts("ItemIndex.A"));
            T.Check("paid_pickup_matches", reward.Accepts("ItemIndex.B"));
            reward.Paid(100);
            T.Check("unknown_reward_still_handles_pickup", reward.Accepts("ItemIndex.A"));
            v.hpFrac = .92;
            reward.Update(ref v, 101);
            T.Check("chest_wait_for_drop", AutopilotPolicy.Choose(v) == Goal.WaitForDrop);
            v.hpFrac = .52;
            reward.Update(ref v, 102);
            T.Check("chest_hurt_but_alone_stays", AutopilotPolicy.Choose(v) == Goal.WaitForDrop);
            v.hpFrac = .92;
            reward.Update(ref v, 104);
            T.Check("chest_missing_no_hang", AutopilotPolicy.Choose(v) == Goal.StartTeleporter);
            v.pickupDist = 21;
            v.enemiesInRange = 1;
            v.nearestEnemyDist = 20;
            reward.Update(ref v, 105);
            T.Check("chest_pickup_despite_contact", AutopilotPolicy.Choose(v) == Goal.Pickup);
            v.nearestEnemyDist = 4;
            reward.Update(ref v, 106);
            T.Check("chest_close_enemy_first", AutopilotPolicy.Choose(v) == Goal.Fight);
            v.nearestEnemyDist = 15;
            reward.Update(ref v, 106.5);
            T.Check("chest_resumes_after_contact", AutopilotPolicy.Choose(v) == Goal.Pickup);
            v.hpFrac = .22;
            reward.Update(ref v, 107);
            T.Check("chest_retreat_first", AutopilotPolicy.Choose(v) == Goal.Retreat);
            v.hpFrac = 1;
            v.nearestEnemyDist = 20;
            reward.Update(ref v, 114);
            T.Check("chest_priority_expires", reward.Expired(114) && AutopilotPolicy.Choose(v) == Goal.Fight);
            reward.Paid(115);
            reward.Close();
            reward.Update(ref v, 116);
            T.Check("chest_priority_clears", !v.preferDrop && !reward.Pending);
        }
    }
}
