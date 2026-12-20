using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class NovaSampleTests
    {
        public static void Run()
        {
            var reply = new NovaPistol { Primary = true, Sprint = true, Outward = true, Exposed = true,
                Distance = 20, Duration = 4, SprintSpeed = 12, Radius = 80 };
            Check("nova_pistol_exposed", reply.CanFire);
            var test = reply; test.Exposed = false;
            Check("nova_pistol_waits_for_failed_search", !test.CanFire);
            test = reply; test.Distance = 28;
            Check("nova_pistol_reserves_sprint_at_boundary", !test.CanFire);
            test = reply; test.Edge = true;
            Check("nova_pistol_edge", !test.CanFire);
            test = reply; test.Outward = false;
            Check("nova_pistol_never_closes", !test.CanFire);
            test = reply; test.OtherWarning = true;
            Check("nova_pistol_multiple", !test.CanFire);
            test = reply; test.Evading = true;
            Check("nova_pistol_dodge", !test.CanFire);
            test = reply; test.Primary = false;
            Check("nova_pistol_only", !test.CanFire);
            test = reply; test.Duration = double.NaN;
            Check("nova_pistol_needs_budget", !test.CanFire);

            var sample = new NovaSample();
            Check("nova_unseen", sample.SeenAt == null && sample.Searches == 0);
            sample.RequestPrimary();
            sample.Outgoing(10);
            Check("nova_before_sight_unknown", !sample.PrimaryRequested && sample.OutgoingReports == 0);
            sample.See(1.25);
            sample.Outgoing(0);
            sample.Outgoing(-3);
            sample.Outgoing(double.NaN);
            sample.Outgoing(double.PositiveInfinity);
            Check("nova_invalid_damage_ignored", sample.OutgoingReports == 0);
            sample.Outgoing(10);
            sample.Outgoing(2.5);
            Check("nova_damage_without_request", !sample.PrimaryRequested && sample.OutgoingDamage == 12.5 &&
                sample.OutgoingReports == 2 && !sample.Damage.HasValue);
            sample.See(1.5);
            Equal("nova_first_sighting", 1.25, sample.SeenAt.Value);
            sample.Search(false);
            Check("nova_no_route", sample.Searches == 1 && sample.Routes == 0);
            sample.Search(true);
            Check("nova_route", sample.Searches == 2 && sample.Routes == 1);
            Check("nova_no_hit_list_unknown", sample.Hit == null);
            sample.Blast(false);
            Check("nova_empty_list_miss", sample.Hit == false && sample.Damage == null);
            sample.Blast(true);
            Check("nova_nested_blast_ambiguous", sample.Hit == null);
            var next = new NovaSample();
            var observed = new NovaSample();
            observed.See(2);
            observed.RequestPrimary();
            Check("nova_request_without_hit", observed.PrimaryRequested && observed.OutgoingReports == 0 &&
                observed.OutgoingDamage == 0 && !sample.PrimaryRequested);
            next.Blast(true);
            Check("nova_contact_without_report", next.Hit == true && next.Damage == null);
            next.Report(0);
            Check("nova_reported_zero", next.Damage == 0);
            next.Report(2.5);
            Check("nova_subthreshold_damage", next.Damage == 2.5 && next.Reports == 2);
            Check("nova_no_carry_over", next.SeenAt == null && next.Routes == 0);
        }
    }
}
