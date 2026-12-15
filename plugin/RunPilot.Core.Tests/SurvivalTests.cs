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
