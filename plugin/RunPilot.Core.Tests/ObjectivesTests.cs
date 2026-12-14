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
            v.loot = LootMode.Full;
            v.stageSeconds = 150;
            T.Check("prepare_bounded", AutopilotPolicy.Choose(v) == Goal.StartTeleporter);
            v.stageSeconds = 80;
            v.noGear = false;
            T.Check("prepared_go", AutopilotPolicy.Choose(v) == Goal.StartTeleporter);
            v.hpFrac = .53;
            T.Check("prepare_recover", AutopilotPolicy.Choose(v) == Goal.Prepare);
            var reward = new Reward();
            reward.Paid(100);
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
