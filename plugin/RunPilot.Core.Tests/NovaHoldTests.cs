using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class NovaHoldTests
    {
        public static void Run()
        {
            var h = new NovaHold();
            var v = new WorldView { tpState = TpState.Charging, hpFrac = .8 };
            Check("shelter_requires_a_plan", !h.Hold(1, true, v, Goal.Retreat, Danger.None));
            h.Plan(1, 4);
            Check("shelter_requires_both_rays", !h.Hold(1.2, false, v, Goal.Retreat, Danger.None));
            Check("shelter_holds_after_lost_sight", h.Hold(1.6, true, v, Goal.Retreat, Danger.None));
            Check("shelter_outlasts_walk", h.Hold(2.3, true, v, Goal.Fight, Danger.None));
            Check("shelter_brief_zone_wait", h.Hold(3, true, v, Goal.HoldZone, Danger.None));
            Check("shelter_time_cap", !h.Hold(3.61, true, v, Goal.HoldZone, Danger.None));
            Check("shelter_cannot_renew", !h.Hold(3.7, true, v, Goal.Fight, Danger.None));
            h.Plan(4, 5);
            Check("shelter_late_start", h.Hold(4.7, true, v, Goal.Fight, Danger.None));
            Check("shelter_expected_detonation", !h.Hold(5, true, v, Goal.Fight, Danger.None));
            h.Plan(6, 9);
            Check("shelter_cannot_begin_after_walk", !h.Hold(7.3, true, v, Goal.Fight, Danger.None));
            h.Plan(8, 12);
            Check("shelter_start_again", h.Hold(8.6, true, v, Goal.Fight, Danger.None));
            Check("shelter_end_on_lost_obstruction", !h.Hold(8.7, false, v, Goal.Fight, Danger.None));
            Check("shelter_no_rearm", !h.Hold(8.8, true, v, Goal.Fight, Danger.None));
            h.Plan(9, 12);
            Check("shelter_yields_to_laser", !h.Hold(9.5, true, v, Goal.Retreat, Danger.Laser));
            h.Plan(10, 12);
            Check("shelter_yields_to_nova", !h.Hold(10.5, true, v, Goal.Retreat, Danger.Nova));
            v.enemiesInRange = 1;
            v.nearestEnemyDist = 4;
            Check("shelter_yields_to_nearby_enemy", !h.Hold(10.6, true, v, Goal.Retreat, Danger.None));
            v.nearestEnemyDist = 15;
            Check("shelter_yields_to_stage_end", !h.Hold(10.7, true, v, Goal.Leave, Danger.None));
            h.Plan(11, 14);
            Check("shelter_far_enemy", h.Hold(11.2, true, v, Goal.Retreat, Danger.None));
            v.hpFrac = .6;
            Check("shelter_yields_to_lost_health", !h.Hold(11.4, true, v, Goal.Retreat, Danger.None));
        }
    }
}
