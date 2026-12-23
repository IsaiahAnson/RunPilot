using RunPilot.Core;

namespace RunPilot.Core.Tests
{
    /// <summary>Which steps of the walk to a boss out of sight write an autopilot.walk row.</summary>
    [Suite("core")]
    public static class WalkTraceTests
    {
        static bool Step(WalkTrace t, double now, bool reachable = true, bool wrongFloor = false, bool bold = false,
            int resets = 3, double jumpAt = -1) => t.Due(now, reachable, wrongFloor, bold, resets, jumpAt);

        static WalkTrace Begun()
        {
            var t = new WalkTrace();
            Step(t, 10);
            return t;
        }

        public static void Run()
        {
            T.Check("walk_row_first_step", Step(new WalkTrace(), 10));
            T.Check("walk_row_not_every_frame", !Step(Begun(), 10.02) && !Step(Begun(), 10.49));
            T.Check("walk_row_twice_a_second", Step(Begun(), 10.5));

            // 40 s at 60 frames a second, with nothing to say but where it is.
            var steady = new WalkTrace();
            int rows = 0;
            for (int i = 0; i < 2400; i++) if (Step(steady, i / 60.0)) rows++;
            T.Check("walk_row_steady_count", rows >= 77 && rows <= 80, rows + " rows");

            T.Check("walk_row_path_lost", Step(Begun(), 10.02, reachable: false));
            T.Check("walk_row_wrong_floor", Step(Begun(), 10.02, wrongFloor: true));
            T.Check("walk_row_bold", Step(Begun(), 10.02, bold: true));
            T.Check("walk_row_path_thrown_away", Step(Begun(), 10.02, resets: 4));
            T.Check("walk_row_jump", Step(Begun(), 10.02, jumpAt: 10.02));

            // A change is told once, and the half second counts from there. The way back is a change too.
            var t = Begun();
            Step(t, 10.3, reachable: false);
            T.Check("walk_row_change_told_once", !Step(t, 10.32, reachable: false) && !Step(t, 10.6, reachable: false));
            T.Check("walk_row_after_change", Step(t, 10.8, reachable: false));
            T.Check("walk_row_path_back", Step(t, 10.82));

            // A fight in between: the walk that goes on starts with a row, whatever was the same.
            t = Begun();
            t.Reset();
            T.Check("walk_row_after_pause", Step(t, 10.1) && !Step(t, 10.12));
        }
    }
}
