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
        }
    }
}
