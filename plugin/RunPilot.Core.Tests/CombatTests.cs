namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class CombatTests
    {
        public static void Run()
        {
            var v = new FightView { hpFrac = 1, dist = 10, utilityReady = true };
            var normal = new FightMove().Next(v);
            T.Check("commando_keeps_band", normal.radial == -1 && !normal.dodge);
            v.style = CombatStyle.For("MercBody");
            var close = new FightMove().Next(v);
            T.Check("merc_dash_checks_full_escape", v.style.UtilityLook >= 42);
            T.Check("huntress_blink_checks_beyond_roll", CombatStyle.Huntress.UtilityLook > CombatStyle.Commando.UtilityLook);
            T.Check("merc_closes_gap", close.radial == 1 && close.strafe == 0 && close.dodge);
            v.dist = 3;
            var melee = new FightMove().Next(v);
            T.Check("merc_stays_in_reach", melee.radial == 0 && !melee.dodge && !melee.jump);
            T.Check("merc_special_close", v.style.SpecialFirst(5, false) && !v.style.SpecialFirst(30, false));
            v.style = CombatStyle.For("HuntressBody");
            v.dist = 14;
            T.Check("huntress_makes_room", new FightMove().Next(v).radial == -1);
            T.Check("huntress_special_for_boss", v.style.SpecialFirst(20, true) && !v.style.SpecialFirst(20, false));
            T.Check("other_melee_and_ranged_bodies", CombatStyle.For("LoaderBody").Far < 6 && CombatStyle.For("RailgunnerBody").Near > 15);
            T.Check("utility_not_for_escape", !CombatStyle.For("DrifterBody").UseUtility(5, true, .25));
            T.Check("engage_not_in_retreat", !CombatStyle.For("LoaderBody").UseUtility(10, true, .2));
            T.Check("defend_in_retreat", CombatStyle.For("EngiBody").UseUtility(10, true, .2));
            foreach (var name in new[] { "Bandit2", "Captain", "Croco", "Engi", "Huntress", "Loader", "Mage",
                     "Merc", "Toolbot", "Treebot", "Railgunner", "VoidSurvivor", "Chef", "FalseSon", "Seeker",
                     "Drifter", "DroneTech", "Acolyte", "Enforcer2" })
            {
                var style = CombatStyle.For(name + "Body");
                T.Check("profile_" + name, style != CombatStyle.Commando && style.Near > 0 && style.Far > style.Near);
            }
            T.Check("unknown_body_uses_default", CombatStyle.For("ModBody") == CombatStyle.Commando);
            AdaptiveLoadouts();
        }

        static void AdaptiveLoadouts()
        {
            var blade = CombatStyle.Resolve("ModBody", AttackRange.Melee, driverMax: 50);
            T.Check("melee_primary_beats_long_ai_chase", blade.Melee && blade.Source == "primary" && blade.Far <= 5);
            var step = new FightMove().Next(new FightView { style = blade, hpFrac = 1, dist = 9, utilityReady = true });
            T.Check("new_melee_closes_without_blind_dash", step.radial == 1 && step.strafe == 0 && !step.dodge);
            var mixed = CombatStyle.Resolve("ModBody", AttackRange.Ranged, AttackRange.Melee, AttackRange.Ranged);
            T.Check("melee_secondary_does_not_change_spacing", !mixed.Melee && mixed.Near >= 10);
            T.Check("save_melee_secondary_at_range", !mixed.SecondaryInReach(20) && mixed.SecondaryInReach(3));
            T.Check("allow_ranged_special_at_range", mixed.SpecialInReach(20));
            var close = CombatStyle.Resolve("ModBody", AttackRange.Close, special: AttackRange.Melee);
            T.Check("close_range_special", !close.Melee && close.Far <= 16 && !close.SpecialInReach(12)
                && close.SpecialInReach(3) && close.SpecialFirst(3, false));
            var swap = CombatStyle.Resolve("ToolbotBody", AttackRange.Melee, defaultPrimary: false);
            var far = CombatStyle.Resolve("ToolbotBody", AttackRange.Long, defaultPrimary: false);
            T.Check("same_body_different_primaries", swap.Melee && far.Near >= 18 && !CombatStyle.For("ToolbotBody").Melee);
            var ranged = CombatStyle.Resolve("MercBody", AttackRange.Ranged, defaultPrimary: false);
            T.Check("replaced_primary_changes_role", !ranged.Melee && ranged.Near >= 10);
            var hint = CombatStyle.Resolve("ModBody", AttackRange.Unknown, driverMax: 5);
            T.Check("ai_distance_as_evidence", hint.Melee && hint.Source == "game distance" && hint.Far <= 5);
            T.Check("ai_distance_mid", CombatStyle.Resolve("ModBody", AttackRange.Unknown, driverMax: 14).Far <= 14);
            foreach (double cap in new[] { double.NaN, double.PositiveInfinity, -1, 0, 10000 })
            {
                var unknown = CombatStyle.Resolve("ModBody", AttackRange.Unknown, driverMax: cap);
                T.Check("no_bad_distance_" + cap, unknown.Source == "fallback" && unknown.Far == FightMove.FarM
                    && !unknown.UseUtility(5, true, .25));
            }
            var huntress = CombatStyle.Resolve("HuntressBody", AttackRange.Ranged, driverMax: 6);
            T.Check("default_huntress_preserves_tuning", huntress.Near == 16 && huntress.Far == 28
                && huntress.UtilityLook == 24 && huntress.SpecialFirst(20, true));
            var fleeing = new FightMove().Next(new FightView { style = huntress, retreat = true, hpFrac = .2, dist = 5 });
            T.Check("adapted_huntress_keeps_firing", fleeing.fire && !fleeing.sprint);
            var aimed = CombatStyle.Resolve("HuntressBody", AttackRange.Ranged, defaultPrimary: false);
            T.Check("temporary_primary_keeps_same_band", aimed.Near == huntress.Near && aimed.Far == huntress.Far);
            var shorter = CombatStyle.Resolve("HuntressBody", AttackRange.Unknown, driverMax: 18, defaultPrimary: false);
            T.Check("bounded_alternate_stays_within_evidence", shorter.Far <= 18);
            var different = CombatStyle.Resolve("HuntressBody", AttackRange.Melee, defaultPrimary: false);
            T.Check("true_role_swap_changes_distance", different.Melee);
            var rifle = CombatStyle.Resolve("Bandit2Body", AttackRange.Long, defaultPrimary: false);
            T.Check("optional_long_primary_changes_distance", rifle.Near >= 20 && rifle.Far > 30);
            var unknownUtility = CombatStyle.Resolve("CommandoBody", AttackRange.Ranged, movement: MovementSkill.Unknown);
            T.Check("alternate_utility_not_a_dodge", !unknownUtility.UseUtility(4, true, .1));
            var blink = CombatStyle.Resolve("ModBody", AttackRange.Ranged, movement: MovementSkill.Evade);
            T.Check("known_evasion_on_unlisted_body", blink.UseUtility(3, true, .2) && blink.UtilityLook >= 24);
            var assault = CombatStyle.Resolve("MercBody", AttackRange.Melee, movement: MovementSkill.Engage);
            T.Check("assault_for_approach_only", assault.UseUtility(10, false, 1) && !assault.UseUtility(10, true, .4)
                && !assault.UseUtility(10, false, .25) && !assault.UseUtility(2, false, 1) && assault.UtilityLook >= 44);
            var air = new FightView { style = assault, dist = 2, targetDistance = 10, hpFrac = 1,
                airTarget = true, grounded = true, compatibleDash = true, height = 9, alignment = .99, utilityReady = true };
            var lunge = new FightMove().Next(air);
            T.Check("merc_dash_up_at_flyer", lunge.dodge && lunge.airDash && !lunge.jump);
            T.Check("merc_overhead_direction", lunge.radial == 1 && lunge.strafe == 0);
            air.dist = 1;
            var highClose = new FightMove().Next(air);
            T.Check("merc_high_close_does_not_backpedal", highClose.airDash && highClose.radial == 1 && highClose.strafe == 0);
            air.dist = 12;
            air.targetDistance = 18;
            T.Check("merc_diagonal_dash", new FightMove().Next(air).airDash);
            air.targetDistance = 23;
            T.Check("merc_air_out_of_reach", !new FightMove().Next(air).dodge);
            air.dist = 6;
            air.targetDistance = 10;
            air.alignment = .68;
            T.Check("merc_waits_to_aim", !new FightMove().Next(air).dodge);
            air.alignment = .999;
            air.edgeAhead = true;
            T.Check("merc_no_air_dash_at_edge", !new FightMove().Next(air).dodge);
            air.edgeAhead = false;
            air.zoneRadius = 30;
            air.zoneDist = 25;
            T.Check("merc_do_not_leave_zone", !new FightMove().Next(air).dodge);
            air.zoneDist = 2;
            air.retreat = true;
            T.Check("merc_no_air_dash_fleeing", !new FightMove().Next(air).airDash);
            air.retreat = false;
            air.hpFrac = .52;
            T.Check("merc_no_air_dash_hurt", !new FightMove().Next(air).dodge);
            air.hpFrac = 1;
            air.danger = Danger.Nova;
            T.Check("merc_no_air_dash_at_warning", !new FightMove().Next(air).dodge);
            air.danger = Danger.None;
            air.utilityReady = false;
            T.Check("merc_waits_for_cooldown", !new FightMove().Next(air).dodge);

            air.utilityReady = true;
            air.grounded = false;
            T.Check("merc_dash_requires_ground", !new FightMove().Next(air).dodge);
            air.grounded = true;
            air.compatibleDash = false;
            T.Check("merc_dash_equipped_check", !new FightMove().Next(air).dodge);
            air.compatibleDash = true;
            air.danger = Danger.Laser;
            T.Check("merc_dash_yields_to_beam", !new FightMove().Next(air).dodge);
            air.danger = Danger.None;
            air.dist = 0;
            air.height = air.targetDistance = 10;
            T.Check("merc_vertical_dash", new FightMove().Next(air).airDash);
            var overhead = new FightMove().Next(air);
            T.Check("merc_overhead_moves_with_aim", overhead.radial == 1 && overhead.strafe == 0);
            var diagonal = new V3(.6, .8, 0);
            T.Check("merc_land_flat", FightMove.AirLanding(diagonal, p => true));
            T.Check("merc_land_side_gap", !FightMove.AirLanding(diagonal, p => p.Z < 1));
            T.Check("merc_land_high_shelf", !FightMove.AirLanding(diagonal, p => p.X < 19 || p.Y < 20));
            T.Check("merc_land_far_gap", !FightMove.AirLanding(diagonal, p => p.X < 26));
            T.Check("merc_land_no_bearing", !FightMove.AirLanding(new V3(0, 1, 0), p => true));
            air.airTarget = false;
            T.Check("merc_tall_grounded_target_no_dash", !new FightMove().Next(air).dodge);
            air.airTarget = true;
            var dash = new FightMove();
            dash.Next(air);
            air.now = .5;
            T.Check("merc_dash_never_repeated_on_hold", !dash.Next(air).dodge);
            T.Check("known_unclassified_keeps_band", CombatStyle.Resolve("LoaderBody", AttackRange.Unknown).Melee);
        }
    }
}
