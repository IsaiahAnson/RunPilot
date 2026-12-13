using System;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class MeasuredSpeedTests
    {
        public static void Run()
        {
            var ride = new MeasuredSpeed();
            T.Check("speed_unknown_until_measured", ride.At(0, 0, 0, 0) == null && ride.At(0.05, 1, 0, 0) == null);
            T.Check("speed_measured", Is(20, ride.At(0.125, 2.5, 0, 0)));
            // Physics moves a vehicle less often than the screen is drawn: a frame without a move is no stop.
            T.Check("speed_kept_between_measures", Is(20, ride.At(0.13, 2.5, 0, 0)));
            T.Check("speed_at_rest", Is(0, ride.At(0.25, 2.5, 0, 0)));
            T.Check("speed_in_every_direction", Is(26, ride.At(0.75, 5.5, 4, 12)));
        }

        static bool Is(double want, double? got) { return got != null && Math.Abs(got.Value - want) < 1e-9; }
    }
}
