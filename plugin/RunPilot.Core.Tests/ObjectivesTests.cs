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
            T.Check("recover_can_pressure_visible_boss", Objectives.RecoveryTarget(true, true, 18, Danger.None, true));
            T.Check("recover_does_not_chase", !Objectives.RecoveryTarget(true, true, 18, Danger.None, false));
            T.Check("recover_ignores_hidden_boss", !Objectives.RecoveryTarget(true, false, 18, Danger.None, true));
            T.Check("recover_close_add_first", !Objectives.RecoveryTarget(true, true, 9, Danger.None, true));
            T.Check("recover_telegraph_first", !Objectives.RecoveryTarget(true, true, 18, Danger.Laser, true));
            T.Check("recover_no_switch_outside_retreat", !Objectives.RecoveryTarget(false, true, 18, Danger.None, true));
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
            T.Check("search_rejects_detour", !BossSearch.Walkable(10, 180, false));
            T.Check("search_rejects_bold_jump", !BossSearch.Walkable(15, 17, true));
            T.Check("search_rejects_unknown_path", !BossSearch.Walkable(12, null, false));
            T.Check("search_skips_current_location", !BossSearch.Walkable(2, 2, false));
            T.Check("search_allows_short_path", BossSearch.Walkable(20, 29, false));
            T.Check("search_cap_even_across_zone", !BossSearch.Walkable(68, 80, false));
            T.Check("full_meter_extends_boss_sight", BossSearch.Range(1, true, 60) > 60);
            T.Check("partial_meter_keeps_sight", BossSearch.Range(.96, true, 60) == 60);
            T.Check("defeated_keeps_sight", BossSearch.Range(1, false, 60) == 60);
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
