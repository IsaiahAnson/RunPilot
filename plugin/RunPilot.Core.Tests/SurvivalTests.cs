namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class SurvivalTests
    {
        public static void Run()
        {
            var trend = new Recovery();
            var rifle = CombatStyle.Commando;
            trend.Note(0, .72, true, Danger.None, rifle);
            T.Check("pressure_one_sample_is_not_a_trend", !trend.Note(.25, .64, true, Danger.None, rifle));
            T.Check("pressure_before_next_hits", trend.Note(.5, .55, true, Danger.None, rifle) && trend.Reason == "pressure");
            T.Check("pressure_rejoin_after_quiet", !trend.Note(2.5, .62, true, Danger.None, rifle));
            T.Check("pressure_old_hits_expire", !trend.Note(4, .53, true, Danger.None, rifle));
            trend.Note(4.25, .58, true, Danger.None, rifle);
            T.Check("pressure_heal_breaks_trend", !trend.Note(4.5, .49, true, Danger.None, rifle));
            var rifleStep = new FightMove().Next(new FightView { style = rifle, retreat = true, dist = 16, hpFrac = .35 });
            T.Check("retreat_fires_inside_rifle_band", rifleStep.fire && !rifleStep.sprint && rifleStep.strafe != 0);
            T.Check("brake_slow_arrival_drift", Escape.Brake(1.67, true, true));
            T.Check("do_not_brake_at_rest", !Escape.Brake(.05, true, true));
            T.Check("guard_unrouted_teleporter", Escape.GuardWalk(true, true, 0, routed: false, dropping: false));
            T.Check("preserve_fixed_graph_walk", !Escape.GuardWalk(true, true, 0, routed: true, dropping: false));
            T.Check("preserve_allowed_drop", !Escape.GuardWalk(true, true, 0, routed: false, dropping: true));
            T.Check("preserve_jump_without_path", !Escape.GuardWalk(true, true, 9, routed: false, dropping: false));
            T.Check("slow_unplanned_approach", !Escape.CanSprint(true, false, 0));
            T.Check("keep_planned_jump_speed", Escape.CanSprint(true, false, 10));
            T.Check("keep_planned_route_speed", Escape.CanSprint(false, false, 0));
            T.Check("keep_deliberate_drop_speed", Escape.CanSprint(true, true, 0));
            T.Check("guard_chase_walk", Escape.GuardWalk(false, true, 0));
            T.Check("keep_planned_jump_link", !Escape.GuardWalk(false, true, 11));
            T.Check("do_not_block_deliberate_drop", !Escape.GuardWalk(true, true, 0));
            T.Check("keep_air_control", !Escape.GuardWalk(false, false, 0));
            var firing = new FightStep { fire = true, dodge = true, jump = true, radial = -1 };
            var ordinary = Escape.Shelter(firing, Danger.None);
            T.Check("shelter_keeps_counter", ordinary.fire && !ordinary.sprint && ordinary.radial == -1);
            T.Check("shelter_no_move_skill", !ordinary.dodge && !ordinary.jump);
            var sprint = Escape.Shelter(new FightStep { sprint = true }, Danger.None);
            T.Check("shelter_keeps_sprint", sprint.sprint && !sprint.fire);
            foreach (var warning in new[] { Danger.Nova, Danger.Laser })
            {
                var urgent = Escape.Shelter(firing, warning);
                T.Check("shelter_urgent_" + warning, !urgent.fire && urgent.sprint && !urgent.dodge && !urgent.jump);
            }
            T.Check("ordinary_cover_cannot_reverse_escape",
                double.IsNegativeInfinity(Escape.Score(Danger.None, true, -1, -5, 10, .2)));
            var open = Escape.Score(Danger.Laser, false, 1, 0, 15, .6);
            T.Check("laser_prefers_shelter", Escape.Score(Danger.Laser, true, .6, 0, 15, .6) > open);
            T.Check("escape_avoids_crowd", Escape.Score(Danger.Laser, false, 1, 0, 2, .6) < open);
            T.Check("escape_stays_inside_if_equal", Escape.Score(Danger.Laser, false, 1, 0, 15, 1.1) < open);
            T.Check("nova_no_exposed_shortcut", double.IsNegativeInfinity(Escape.Score(Danger.Nova, false, .7, -2, 6, .4)));
            T.Check("escape_does_not_run_into_add", double.IsNegativeInfinity(Escape.Score(Danger.Laser, true, 1, 0, 1, .3)));
            T.Check("steer_left_toward_zone", Escape.Turn(false, true, true, true, 1) == 90);
            T.Check("steer_right_toward_zone", Escape.Turn(false, true, true, true, -1) == -90);
            T.Check("steer_ignores_unsafe_preference", Escape.Turn(false, true, false, true, -1) == 90);
            var r = new Recovery();
            var c = CombatStyle.Commando;
            T.Check("retreat_below_40", r.Note(0, .38, true, Danger.None, c));
            T.Check("retreat_briefly_blind", r.Note(.3, .39, false, Danger.None, c));
            T.Check("retreat_no_flap_at_41", r.Note(.6, .41, true, Danger.None, c));
            T.Check("retreat_waits_for_recovery", r.Note(3, .58, true, Danger.None, c));
            T.Check("retreat_over_at_60", !r.Note(4, .60, true, Danger.None, c));
            T.Check("retreat_huntress_early", r.Note(5, .44, true, Danger.None, CombatStyle.Huntress));
            T.Check("retreat_grace_expires", !r.Note(7.1, .45, false, Danger.None, c));
            r.Note(8, .90, true, Danger.None, c);
            T.Check("retreat_on_burst", r.Note(8.25, .68, true, Danger.None, c));
            T.Check("retreat_after_burst_held", r.Note(8.5, .68, true, Danger.None, c));
            T.Check("retreat_visible_nova", r.Note(10, 1, true, Danger.Nova, c));
            T.Check("retreat_over_after_nova", !r.Note(11, 1, true, Danger.None, c));
            T.Check("retreat_outranks_zone", AutopilotPolicy.Choose(new WorldView { recovering = true, tpState = TpState.Charging }) == Goal.Retreat);
            var zone = new WorldView { tpState = TpState.Charging, recovering = true, zoneFrac = 1.2 };
            T.Check("retreat_bounded_outside", r.Rejoin(zone, Danger.None));
            zone.zoneFrac = 1.03;
            T.Check("retreat_return_persists", r.Rejoin(zone, Danger.None));
            T.Check("retreat_respects_active_nova", !r.Rejoin(zone, Danger.Nova));
            zone.inZone = true;
            T.Check("retreat_stops_return_inside", !r.Rejoin(zone, Danger.None));
            var v = new FightView { danger = Danger.Laser, retreat = true, dist = 30 };
            var s = new FightMove().Next(v);
            T.Check("laser_cross_beam", s.sprint && s.radial == 0 && s.strafe != 0);
            v.danger = Danger.Nova;
            s = new FightMove().Next(v);
            T.Check("nova_open_distance", s.sprint && s.radial == -1 && s.strafe == 0);
            v.style = CombatStyle.Huntress;
            v.dist = 8;
            foreach (var danger in new[] { Danger.None, Danger.Nova, Danger.Laser })
            {
                v.danger = danger;
                var kiting = new FightMove().Next(v);
                T.Check("huntress_fires_while_evading_" + danger, kiting.fire && !kiting.sprint &&
                    (kiting.radial < 0 || kiting.strafe != 0));
            }
            foreach (var style in new[] { CombatStyle.For("MercBody"), CombatStyle.Resolve("Custom", AttackRange.Melee) })
            {
                var chase = new FightView { style = style, dist = 3, retreat = true, hpFrac = .3 };
                var evade = new FightMove().Next(chase);
                T.Check("melee_retaliates_while_backing_off_" + style.Name,
                    evade.fire && !evade.sprint && evade.radial == -1 && evade.strafe != 0);
                chase.targetDistance = 18;
                T.Check("melee_enemy_overhead_" + style.Name, new FightMove().Next(chase).sprint);
                T.Check("counter_flat_" + style.Name, Escape.CounterDash(style, 3, Danger.None, true));
                T.Check("counter_ledge_" + style.Name, !Escape.CounterDash(style, 3, Danger.None, false));
                T.Check("counter_far_" + style.Name, !Escape.CounterDash(style, 24, Danger.None, true));
                T.Check("counter_nova_" + style.Name, !Escape.CounterDash(style, 3, Danger.Nova, true));
                chase.targetDistance = 0;
                chase.dist = style.Far + .25;
                evade = new FightMove().Next(chase);
                T.Check("melee_keeps_sprinting_outside_reach_" + style.Name, !evade.fire && evade.sprint);
                chase.dist = 3;
                chase.danger = Danger.Nova;
                evade = new FightMove().Next(chase);
                T.Check("melee_prioritizes_nova_" + style.Name, evade.sprint && !evade.fire && evade.radial < 0);
                chase.danger = Danger.Laser;
                evade = new FightMove().Next(chase);
                T.Check("melee_prioritizes_laser_" + style.Name, evade.sprint && !evade.fire && evade.strafe != 0);
            }
            var hybrid = CombatStyle.Resolve("MercBody", AttackRange.Melee, AttackRange.Melee,
                AttackRange.Ranged, movement: MovementSkill.Engage);
            var mixed = new FightView { retreat = true, dist = 10, style = hybrid, hpFrac = .2, specialReady = true };
            var answer = new FightMove().Next(mixed);
            T.Check("ranged_special_not_suppressed_between_bands", answer.fire && answer.radial < 0 && !answer.sprint);
            mixed.specialReady = false;
            T.Check("counter_sprints_during_cooldown", new FightMove().Next(mixed).sprint);
            mixed.secondaryReady = true;
            T.Check("counter_ignores_melee_secondary_out_of_range", new FightMove().Next(mixed).sprint);
            mixed.style = CombatStyle.Resolve("Custom", AttackRange.Melee, AttackRange.Long);
            T.Check("counter_long_secondary", new FightMove().Next(mixed).fire);
            mixed.danger = Danger.Laser;
            T.Check("counter_does_not_override_laser", !new FightMove().Next(mixed).fire);
            var far = new FightView { retreat = true, style = CombatStyle.Huntress, dist = 29, hpFrac = .38 };
            var band = new FightMove().Next(far);
            T.Check("escape_does_not_outrun_primary", band.radial == 0 && band.strafe != 0 && band.fire);
            far.danger = Danger.Nova;
            T.Check("nova_still_opens_distance", new FightMove().Next(far).radial == -1);
            var h = new Recovery();
            for (int i = 0; i < 14; ++i)
            {
                bool visible = i % 2 == 0;
                bool active = h.Note(i*.25, visible ? .39 : .42, visible, Danger.None, c);
                T.Check("recover_alternating_sight_" + i, active && AutopilotPolicy.Choose(new WorldView {
                    recovering = active, tpState = TpState.Charging, hpFrac = .42 }) == Goal.Retreat);
            }
            T.Check("return_after_heal", !h.Note(5, .72, false, Danger.None, c));
            T.Check("seek_laser_cover", Escape.SeekCover(true, Danger.Laser));
            T.Check("seek_nova_cover", Escape.SeekCover(true, Danger.Nova));
            T.Check("no_cover_detour_while_kiting", !Escape.SeekCover(true, Danger.None));
            T.Check("walk_probe_floor", Escape.Probe(0) == 4);
            T.Check("fast_probe_brakes_early", Escape.Probe(25) > 8);
            T.Check("probe_bound", Escape.Probe(1000) == FightMove.EdgeLookM);
            T.Check("brake_when_coasting_over_rim", Escape.Brake(15, true, true));
            T.Check("no_braking_in_air", !Escape.Brake(15, true, false));
            T.Check("no_braking_on_flat", !Escape.Brake(15, false, true));
            T.Check("edge_steers", Escape.Turn(false, false, true, true) == -90);
            T.Check("edge_stops_when_trapped", Escape.Turn(false, false, false, false) == -1);
            T.Check("edge_reverse", Escape.Turn(false, false, false, true) == 180);
        }
    }
}
