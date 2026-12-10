namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class AutopilotJobTests
    {
        static bool Throws(ErrorKind kind, System.Action a)
        {
            try { a(); } catch (ApiException e) { return e.Kind == kind; }
            return false;
        }

        public static void Run()
        {
            AutopilotRun.Reset();
            var run = AutopilotRun.Begin(new UntilClock(null, 2, null), 10);
            T.Check("ap_running", AutopilotRun.Current == run && run.Goal == Goal.Wait);
            T.Check("ap_second_start_conflicts", Throws(ErrorKind.Conflict, () => AutopilotRun.Begin(new UntilClock(null, null, null), 11)));
            T.Check("ap_keeps_going", run.Check(true, 12, 1, null) == ApEnd.None);
            T.Check("ap_goal_change_reported_once", run.SetGoal(Goal.Fight, 12) && !run.SetGoal(Goal.Fight, 13) && run.Since == 12 && run.GoalChanges == 1);
            T.Check("ap_job_done_at_until", run.Check(true, 20, 2, null) == ApEnd.Done);
            run.End();
            T.Check("ap_end_frees_the_slot", AutopilotRun.Current == null);

            var second = AutopilotRun.Begin(new UntilClock(60, null, null), 0);
            T.Check("ap_job_cancels_when_owner_is_human", second.Check(false, 1, 1, null) == ApEnd.Cancelled);
            second.End();

            var third = AutopilotRun.Begin(new UntilClock(null, null, "boss.defeated"), 0);
            T.Check("ap_event_ends_it", third.Check(true, 1, 1, "purchase") == ApEnd.None && third.Check(true, 2, 1, "boss.defeated") == ApEnd.Done);
            third.End();

            var fourth = AutopilotRun.Begin(new UntilClock(null, null, null), 0);
            AutopilotRun.RequestStop();
            T.Check("ap_stop_ends_it", fourth.Check(true, 5, 1, null) == ApEnd.Stopped);
            T.Check("ap_owner_loss_beats_stop", fourth.Check(false, 5, 1, null) == ApEnd.Cancelled);
            fourth.End();
            T.Check("ap_stop_with_none_running_is_false", !AutopilotRun.RequestStop());
            var fifth = AutopilotRun.Begin(new UntilClock(null, null, null), 0);
            T.Check("ap_old_stop_does_not_end_a_new_run", fifth.Check(true, 1, 1, null) == ApEnd.None);
            fifth.Count("purchase"); fifth.Count("item.pickup"); fifth.Count("item.pickup"); fifth.Count("character.death"); fifth.Count("chat");
            T.Check("ap_counts_events", fifth.Purchases == 1 && fifth.Items == 2 && fifth.Kills == 1);
            fifth.End();

            var sixth = AutopilotRun.Begin(new UntilClock(null, 5, null), 0);
            T.Check("ap_ends_when_the_run_is_over", sixth.Check(true, 3, 1, "run.gameover") == ApEnd.RunOver && sixth.Check(true, 3, 1, "run.end") == ApEnd.RunOver);
            sixth.End();
            var seventh = AutopilotRun.Begin(new UntilClock(null, null, "run.gameover"), 0);
            T.Check("ap_until_event_wins_over_run_over", seventh.Check(true, 3, 1, "run.gameover") == ApEnd.Done);
            seventh.End();

            // autopilot.start has no policy argument in v0.2: the reader refuses what the command didn't read.
            var args = new JsonObject();
            args["policy"] = new JsonString("greedy");
            var reader = new ArgReader(args, "autopilot.start");
            reader.Obj("until");
            T.Check("ap_policy_arg_refused", Throws(ErrorKind.InvalidRequest, () => reader.Done()));
        }
    }
}
