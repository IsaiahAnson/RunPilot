using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class NovaReplyTests
    {
        static NovaReply Pistol() => new NovaReply
        {
            Visible = true, Retreat = true, Danger = Danger.Nova, Outward = true, SearchFailed = true,
            Distance = 32, Radius = 80, SprintSpeed = 10, Duration = 4, Pistol = true
        };

        public static void Run()
        {
            Check("nova_merc_melee_family", NovaReply.MercenaryMelee("MercBody", AttackRange.Melee));
            Check("nova_merc_no_range_guess", !NovaReply.MercenaryMelee("MercBody", AttackRange.Unknown));
            Check("nova_merc_no_ranged_override", !NovaReply.MercenaryMelee("MercBody", AttackRange.Ranged));
            Check("nova_no_other_melee", !NovaReply.MercenaryMelee("LoaderBody", AttackRange.Melee));
            var v = Pistol();
            Equal("nova_fire_past_preferred_band", NovaSlot.Primary, v.Choose());
            v.Cover = true;
            Equal("nova_cover_priority", NovaSlot.None, v.Choose());
            v = Pistol(); v.SearchFailed = false;
            Equal("nova_search_before_reply", NovaSlot.None, v.Choose());
            v = Pistol(); v.OtherWarning = true;
            Equal("nova_no_reply_during_mixed_warnings", NovaSlot.None, v.Choose());
            v = Pistol(); v.Edge = true;
            Equal("nova_edge_priority", NovaSlot.None, v.Choose());
            v = Pistol(); v.Outward = false;
            Equal("nova_no_approach", NovaSlot.None, v.Choose());
            v = Pistol(); v.Danger = Danger.Laser;
            Equal("nova_never_laser", NovaSlot.None, v.Choose());
            v = Pistol(); v.Danger = Danger.None;
            Equal("nova_never_normal", NovaSlot.None, v.Choose());
            v = Pistol(); v.Retreat = false;
            Equal("nova_no_attack_change_outside_retreat", NovaSlot.None, v.Choose());
            v = Pistol(); v.Visible = false;
            Equal("nova_lost_sight", NovaSlot.None, v.Choose());
            v = Pistol(); v.Evasive = true;
            Equal("nova_keep_dodge", NovaSlot.None, v.Choose());
            v = Pistol(); v.Distance = 74;
            Equal("nova_can_leave_radius", NovaSlot.None, v.Choose());
            v = Pistol(); v.SprintSpeed = 12;
            Equal("nova_sprint_at_boundary", NovaSlot.None, v.Choose());
            v = Pistol(); v.Duration = 0;
            Equal("nova_unknown_charge_duration", NovaSlot.None, v.Choose());
            v = Pistol(); v.Radius = double.NaN;
            Equal("nova_invalid_radius", NovaSlot.None, v.Choose());
            v = Pistol(); v.Pistol = false;
            Equal("nova_unknown_primary", NovaSlot.None, v.Choose());
            v.Sword = true;
            Equal("nova_no_contact_evidence", NovaSlot.None, v.Choose());
            v.Contact = 3.84;
            Equal("nova_no_long_slash", NovaSlot.None, v.Choose());
            v.Contact = 2.7;
            Equal("nova_verified_contact", NovaSlot.Primary, v.Choose());
            v.Contact = 7;
            v.Secondary = AttackRange.Close; v.SecondaryReady = true;
            Equal("nova_no_close_secondary", NovaSlot.None, v.Choose());
            v.Secondary = AttackRange.Ranged;
            Equal("nova_ready_ranged_secondary", NovaSlot.Secondary, v.Choose());
            v.SecondaryReady = false;
            Equal("nova_skill_cooldown", NovaSlot.None, v.Choose());
            v.Special = AttackRange.Long; v.SpecialReady = true;
            Equal("nova_ready_ranged_special", NovaSlot.Special, v.Choose());
            v.Special = AttackRange.Close;
            Equal("nova_no_eviscerate_dash", NovaSlot.None, v.Choose());
            v.Choose(out string rejected);
            Equal("nova_cooling_secondary_reason", "ranged skill unavailable", rejected);
            v.Secondary = AttackRange.Melee;
            v.Choose(out rejected);
            Equal("nova_no_skill_reason", "no ranged skill", rejected);
            v.Special = AttackRange.Ranged;
            v.SpecialReady = false;
            v.Choose(out rejected);
            Equal("nova_not_ready_reason", "ranged skill unavailable", rejected);
            v.Contact = null;
            v.Choose(out rejected);
            Equal("nova_sensor_gap", "no melee measurement", rejected);
            v = Pistol();
            v.Choose(out rejected);
            Equal("nova_permitted_reason", "attack", rejected);
            v.Distance = 75;
            v.Choose(out rejected);
            Equal("nova_budget_reason", "sprint escape", rejected);
            v.Edge = true;
            v.Choose(out rejected);
            Equal("nova_ledge_before_distance", "ledge", rejected);
            v.Cover = true;
            v.Choose(out rejected);
            Equal("nova_route_before_edge", "cover", rejected);
        }
    }
}
