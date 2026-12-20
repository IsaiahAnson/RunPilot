namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class TakeoffHitsTests
    {
        public static void Run()
        {
            var hits = new TakeoffHits();
            T.Check("takeoff_no_hit", !hits.At(3).HasValue);
            hits.Note(3, "first", 10, new V3(2, 0, 3));
            hits.Note(3.05, "second", 2, new V3(1, -4, 2));
            T.Check("takeoff_latest_without_upward_force", hits.At(3.05)?.Attacker == "second");
            hits.Note(3.1, "lift", 4, new V3(-2, 30, 5));
            hits.Note(3.15, "chip", 9, new V3(1, 3, 1));
            hits.Note(3.2, "bad", 1, new V3(double.NaN, 100, 1));
            var departure = hits.At(3.25);
            T.Check("takeoff_strongest_upward", departure?.Attacker == "lift" && departure?.Force.Y == 30);
            T.Check("takeoff_same_report", departure?.At == 3.1 && departure?.Damage == 4 && departure?.Force.X == -2);
            hits.Note(3.3, "in air", 12, new V3(0, 90, 0));
            T.Check("takeoff_snapshot_unchanged", departure?.Attacker == "lift");
            T.Check("takeoff_no_future_hit", hits.At(3.25)?.Attacker == "lift");
            T.Check("takeoff_expired", !hits.At(3.6).HasValue);
            hits.Clear();
            T.Check("takeoff_new_body", !hits.At(3.3).HasValue);
            for (int i = 0; i < 20; i++) hits.Note(5, null, i, new V3(0, 20 - i, 0));
            T.Check("takeoff_recent_sixteen_only", hits.At(5.25)?.Damage == 4);
            hits.Note(5.25, "latest", 12, new V3(2, 15, 0));
            T.Check("takeoff_latest_wins_tie", hits.At(5.25)?.Attacker == "latest");
        }
    }
}
