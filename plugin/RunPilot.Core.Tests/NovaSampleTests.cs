using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class NovaSampleTests
    {
        public static void Run()
        {
            var route = new NovaRoute(4, 3);
            route.Observe(3, 4, false);
            route.Observe(3.25, 2, true);
            route.Observe(3.75, 1, false);
            route.Observe(4, .5, true);
            Check("nova_arrival_and_line_independent", route.Metres == 4 && route.Samples == 4
                && route.ArrivalS == .75 && route.BlockedS == .25);
            var edge = new NovaRoute(4, 0);
            edge.Observe(.1, double.NaN, false);
            edge.Observe(.2, -1, false);
            edge.Observe(.3, NovaShelter.ArriveM + .01, false);
            Check("nova_not_there_yet", edge.Samples == 3 && edge.ArrivalS == null);
            edge.Observe(.4, NovaShelter.ArriveM, false);
            Check("nova_there_at_the_arrival_distance", edge.ArrivalS == .4);
            var late = new NovaRoute(10, 1);
            late.Observe(2.25, 0, true);
            Check("nova_expired_plan_unknown", late.Samples == 0 && !late.ArrivalS.HasValue && !late.BlockedS.HasValue);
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
            var charge = new NovaSample();
            charge.Enter(true, false);
            Check("nova_charging_goes_on", !charge.BrokenOff);
            // The detonation is recorded while the game enters the blast's own state.
            charge.Enter(false, true);
            Check("nova_the_blast_does_not_break_it_off", !charge.BrokenOff);
            charge.Enter(false, false);
            Check("nova_a_stun_or_a_death_breaks_it_off", charge.BrokenOff);
            charge.Enter(true, false);
            Check("nova_broken_off_for_good", charge.BrokenOff);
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
