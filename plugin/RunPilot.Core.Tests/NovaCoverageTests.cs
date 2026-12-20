using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class NovaCoverageTests
    {
        public static void Run()
        {
            var sample = new NovaCoverage();
            Check("nova_no_coverage_yet", sample.Probes == 0 && sample.Sheltered == 0);
            sample.Probe(-.2, 12, 2);
            sample.Probe(-.8, 12, 2);
            sample.Probe(.2, 12, 2);
            sample.Probe(-.2, 15, 2);
            Equal("nova_count_all_probes", 4, sample.Probes);
            Equal("nova_repeat_negative_cell_and_upper_floor", 3, sample.Cells);
            sample.Pass(-.2, 12, 2, 10, 7, 4);
            sample.Pass(-.8, 12, 2, 10.1, 7, 4);
            sample.Pass(.2, 12, 2, 10.2, 7, 10);
            sample.Pass(-.2, 15, 2, 10.4, 7, 7);
            Equal("nova_all_passing_probes", 4, sample.Passing);
            Equal("nova_distinct_shelter", 3, sample.Sheltered);
            Equal("nova_walk_deadline_rules_out_ten", 2, sample.WithinWalk);
            Equal("nova_time_matters_at_detonation", 1, sample.BeforeImpact(11));
            Equal("nova_travel_before_actual_blast", 2, sample.BeforeImpact(12));
            Equal("nova_short_cells", 2, sample.ShortCells);
            Equal("nova_ten_cells", 1, sample.TenCells);
            Equal("nova_three_rings", 48, NovaCoverage.Samples(4)+NovaCoverage.Samples(7)+NovaCoverage.Samples(10));
            Check("nova_exclude_steep_floor", !NovaCoverage.Walkable(0,.5));
            Check("nova_exclude_roof", !NovaCoverage.Walkable(3,.95));
            Check("nova_exclude_shelf", !NovaCoverage.Walkable(-3,.95));
            Check("nova_4m_walk", NovaCoverage.ShortWalk(4, 4));
            Check("nova_7m_walk", NovaCoverage.ShortWalk(7, 7));
            Check("nova_keep_standard_fallback", !NovaCoverage.ShortWalk(10, 11));
            Check("nova_no_late_short_walk", !NovaCoverage.ShortWalk(7, 5));
            Check("nova_no_unknown_speed_walk", !NovaCoverage.ShortWalk(4, 0));
            Check("nova_flat_floor", NovaCoverage.Walkable(0,1));
            Equal("nova_short_window", 0, sample.BeforeImpact(10.2));
            sample.Pass(.2, 12, 2, 11, 10, 10);
            Equal("nova_same_shelter_better_approach", 3, sample.BeforeImpact(12.1));
            sample.Pass(5, 1, 1, 12, 0, 4);
            Equal("nova_unmeasured_speed", 1, sample.UnknownSpeed);
            Equal("nova_no_credit_without_speed", 3, sample.BeforeImpact(20));
            Equal("nova_separate_blast", 0, new NovaCoverage().Sheltered);
        }
    }
}
