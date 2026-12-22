namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class SurvivalTests
    {
        public static void Run()
        {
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
            T.Check("nova_keeps_recovery_grace", r.Note(10.5, 1, true, Danger.None, c));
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
            // Check the game adapter too. Core only receives the already classified Danger.
            string adapter = System.IO.File.ReadAllText(System.IO.Path.Combine(
                MembersTests.Meta("PluginSource"), "RunPilot", "Auto", "Autopilot.cs"));
            T.Check("nova_only_while_charging", adapter.Contains("is EntityStates.VagrantMonster.ChargeMegaNova") &&
                !adapter.Contains("is EntityStates.VagrantMonster.FireMegaNova"));
            T.Check("laser_warning_through_fire", adapter.Contains("is EntityStates.TitanMonster.ChargeMegaLaser") &&
                adapter.Contains("is EntityStates.TitanMonster.FireMegaLaser"));
            T.Check("seek_nova_cover", Escape.SeekCover(true, Danger.Nova));
            // The warning can be a quarter of a second old, and its charge over since.
            T.Check("seek_no_cover_from_a_nova_that_is_over", !Escape.SeekCover(true, Danger.Nova, true));
            T.Check("seek_laser_cover_whatever_the_nova_did", Escape.SeekCover(true, Danger.Laser, true));
            T.Check("assault_same_heading", AssaultHeading.Aligned(-.9, -.45, -.89, -.45));
            T.Check("assault_steered_by_navigator", AssaultHeading.Aligned(-.95, .32, -.89, -.45));
            T.Check("assault_reversed", !AssaultHeading.Aligned(-.9, -.45, .89, .45));
            T.Check("assault_crossing", !AssaultHeading.Aligned(1, 0, .42, .91));
            T.Check("assault_zero_move", !AssaultHeading.Aligned(0, 0, 1, 0));
            T.Check("assault_vertical", !AssaultHeading.Aligned(-.9, -.45, -.001, 0));
            // Ballista travels behind the view. The Wetland case had clear
            // ground along the strafe, but a 22 m drop behind the shot.
            var aim = new V3(.69, .3, -.73);
            var reverse = new V3(-.69, 0, .73);
            bool Wetland(V3 offset) => offset.X > -5 || offset.Z < 5;
            T.Check("ballista_exposed", BallistaLanding.Check(true, false, aim, aim, Wetland) == BallistaDecision.Drop);
            T.Check("ballista_reversed", BallistaLanding.Check(true, false, reverse, reverse, Wetland) == BallistaDecision.Clear);
            T.Check("ballista_turning", BallistaLanding.Check(true, false, aim, reverse, _ => true) == BallistaDecision.Turning);
            T.Check("ballista_already_airborne", BallistaLanding.Check(false, false, aim, aim, _ => true) == BallistaDecision.Moving);
            T.Check("ballista_jump_or_blink_pending", BallistaLanding.Check(true, true, aim, aim, _ => true) == BallistaDecision.Moving);
            T.Check("ballista_vertical_aim", BallistaLanding.Check(true, false, new V3(0, 1, 0), aim, _ => true) == BallistaDecision.Turning);
            var forward = new V3(0, 0, 1);
            T.Check("ballista_current_heading", BallistaLanding.Check(true, false, forward, new V3(.21, 0, 1),
                p => p.X != 0) == BallistaDecision.Drop);
            T.Check("ballista_target_heading", BallistaLanding.Check(true, false, forward, new V3(.21, 0, 1),
                p => p.X > -2) == BallistaDecision.Drop);
            T.Check("ballista_check_outer_edge", BallistaLanding.Check(true, false, forward, forward,
                p => p.Z > -11) == BallistaDecision.Drop);
            T.Check("ballista_check_sides", BallistaLanding.Check(true, false, forward, forward,
                p => p.X >= 0) == BallistaDecision.Drop);
            // Two Distant Roost approach vectors. A clear near field doesn't
            // establish the destination, even when a wall stops the walk probe.
            var rimAim = new V3(.25, -.13, -.96);
            var riseAim = new V3(.11, .23, -.97);
            double? FlatDash(V3 p) => 0;
            T.Check("assault_level_route", AssaultLanding.Check(rimAim, rimAim, FlatDash) == AssaultDecision.Clear);
            T.Check("assault_roost_beyond_ledge", AssaultLanding.Check(rimAim, rimAim,
                p => p.Z < -29 ? (double?)null : 0) == AssaultDecision.Gap);
            T.Check("assault_roost_high_crossing", AssaultLanding.Check(riseAim, riseAim,
                p => p.Z < -16 && p.Z > -20 ? 8 : 0) == AssaultDecision.Rise);
            var straight = new V3(0, 0, 1);
            T.Check("assault_reject_lower_shelf", AssaultLanding.Check(straight, straight,
                p => p.Z >= 30 ? -6.1 : 0) == AssaultDecision.Drop);
            T.Check("assault_reject_sudden_descending_step", AssaultLanding.Check(straight, straight,
                p => p.Z < 26 ? 4 : -4) == AssaultDecision.Drop);
            T.Check("assault_reject_side_gap", AssaultLanding.Check(straight, straight,
                p => p.X < -1 && p.Z > 32 ? (double?)null : 0) == AssaultDecision.Gap);
            T.Check("assault_probe_end", AssaultLanding.Check(straight, straight,
                p => p.Z >= 44 ? (double?)null : 0) == AssaultDecision.Gap);
            T.Check("assault_recheck_target_bearing", AssaultLanding.Check(straight, new V3(.16, .02, .98),
                p => p.X > 5 ? (double?)null : 0) == AssaultDecision.Gap);
            T.Check("assault_wait_for_aim", AssaultLanding.Check(straight, rimAim, FlatDash) == AssaultDecision.Turning);
            T.Check("assault_wait_vertical", AssaultLanding.Check(new V3(0, 1, 0), straight, FlatDash) == AssaultDecision.Turning);
            T.Check("assault_gentle_slope", AssaultLanding.Check(straight, straight, p => p.Z * -.08) == AssaultDecision.Clear);
            T.Check("assault_unknown_height", AssaultLanding.Check(straight, straight, p => double.NaN) == AssaultDecision.Gap);

            var heading = new AssaultHeading();
            T.Check("assault_unarmed", !heading.Hold(0, true));
            heading.Arm(1);
            T.Check("assault_input_delay", heading.Hold(1.06, false));
            T.Check("assault_enter_prep", heading.Hold(1.13, true));
            T.Check("assault_keep_through_windup", heading.Hold(1.35, true));
            T.Check("assault_release_at_dash", !heading.Hold(1.39, false));
            T.Check("assault_no_reuse", !heading.Hold(1.4, true));
            heading.Arm(2);
            T.Check("assault_tap_refused", !heading.Hold(2.25, false));
            heading.Arm(3);
            T.Check("assault_short_prep", heading.Hold(3.02, true) && !heading.Hold(3.09, false));
            // A shove on Roost travelled 11.17 m. All three post-hit inputs
            // dropped 9.90 m, while starting 1.31 m further in stayed on top.
            int probes = 0;
            bool Shelf(NovaMove move) { ++probes; return move == NovaMove.Inward; }
            T.Check("nova_only_grounded", NovaFooting.Pick(Danger.Nova, true, false, false, 25, Shelf) == NovaMove.Normal);
            T.Check("nova_keep_shelter", NovaFooting.Pick(Danger.Nova, true, true, true, 25, Shelf) == NovaMove.Normal);
            T.Check("nova_no_laser_change", NovaFooting.Pick(Danger.Laser, true, true, false, 25, Shelf) == NovaMove.Normal);
            T.Check("nova_no_ordinary_change", NovaFooting.Pick(Danger.None, false, true, false, 25, Shelf) == NovaMove.Normal);
            T.Check("nova_no_stale_warning", NovaFooting.Pick(Danger.Nova, false, true, false, 25, Shelf) == NovaMove.Normal);
            T.Check("nova_no_bearing", NovaFooting.Pick(Danger.Nova, true, true, false, 0, Shelf) == NovaMove.Normal);
            T.Equal("nova_skip_unused_probes", 0, probes);
            T.Check("nova_roost_supported_step", NovaFooting.Pick(Danger.Nova, true, true, false, 25, Shelf) == NovaMove.Inward);
            T.Check("nova_do_not_close_on_near_enemy", NovaFooting.Pick(Danger.Nova, true, true, false, 10, Shelf) == NovaMove.Hold);
            T.Check("nova_clear_escape", NovaFooting.Pick(Danger.Nova, true, true, false, 25, m => true) == NovaMove.Normal);
            T.Check("nova_keep_buffer", NovaFooting.Pick(Danger.Nova, true, true, false, 25,
                m => m != NovaMove.Normal) == NovaMove.Hold);
            T.Check("nova_prefer_side", NovaFooting.Pick(Danger.Nova, true, true, false, 25,
                m => m == NovaMove.Right || m == NovaMove.Inward) == NovaMove.Right);
            T.Check("nova_cannot_cross_opposite_rim", NovaFooting.Pick(Danger.Nova, true, true, false, 25, m => false) == NovaMove.Hold);
            T.Check("nova_roost_same_contour", NovaFooting.StepSupported(.42, .44, -.09));
            T.Check("nova_steeper_slope", !NovaFooting.StepSupported(.44, .42, -.09));
            T.Check("nova_steep_from_flat", !NovaFooting.StepSupported(1, .44, 0));
            T.Check("nova_wall_is_not_floor", !NovaFooting.StepSupported(.1, .2, 0));
            T.Check("nova_separate_shelf", !NovaFooting.StepSupported(.42, .44, -1.2));
            T.Check("nova_gentle_ramp", NovaFooting.StepSupported(.8, .7, .6));
            var firing = new FightStep { fire = true, dodge = true, airDash = true, jump = true, radial = -1 };
            var ordinary = Escape.Shelter(firing, Danger.None);
            T.Check("shelter_keeps_counter", ordinary.fire && !ordinary.sprint && ordinary.radial == -1);
            T.Check("shelter_no_move_skill", !ordinary.dodge && !ordinary.airDash && !ordinary.jump);
            var sprint = Escape.Shelter(new FightStep { sprint = true }, Danger.None);
            T.Check("shelter_keeps_sprint", sprint.sprint && !sprint.fire);
            foreach (var warning in new[] { Danger.Nova, Danger.Laser })
            {
                var urgent = Escape.Shelter(firing, warning);
                T.Check("shelter_urgent_" + warning, !urgent.fire && urgent.sprint && !urgent.dodge && !urgent.jump);
            }

            var melee = CombatStyle.Resolve("MercBody", AttackRange.Melee, AttackRange.Melee, AttackRange.Ranged);
            T.Check("recovery_melee_cannot_chase", !melee.CanAnswer(15, true, false));
            T.Check("recovery_ready_special", melee.CanAnswer(15, false, true));
            T.Check("recovery_special_bounded", !melee.CanAnswer(41, false, true));
            T.Check("recovery_primary_in_reach", CombatStyle.Commando.CanAnswer(18, false, false));
            T.Check("recovery_missing_distance", !melee.CanAnswer(0, true, true));
            var fighter = new FightMove();
            var view = new FightView { style = melee, dist = 15, targetDistance = 16, retreat = true, specialReady = true };
            T.Check("recovery_counter_on_route", Escape.Shelter(fighter.Next(view), Danger.None).fire);
            view.specialReady = false;
            T.Check("recovery_cooldown_run", Escape.Shelter(fighter.Next(view), Danger.None).sprint);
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
