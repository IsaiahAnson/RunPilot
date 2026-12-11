using System;
using System.Diagnostics;
using System.Linq;
using System.Threading;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class JobsTests
    {
        sealed class FakeClock
        {
            public long Now = 1000;
            public long Read() => Interlocked.Read(ref Now);
        }

        public static void Run()
        {
            var clock = new FakeClock();

            // race: 8 threads call TryComplete on one job; exactly one wins.
            var raced = new JobTable(clockMs: clock.Read).Enqueue("state.get", 30000);
            int winners = 0;
            using (var go = new ManualResetEventSlim(false))
            {
                var threads = Enumerable.Range(0, 8).Select(i => new Thread(() =>
                {
                    go.Wait();
                    if (raced.TryComplete(JobState.Done, new JsonString("t" + i), null)) Interlocked.Increment(ref winners);
                })).ToList();
                threads.ForEach(t => t.Start());
                go.Set();
                threads.ForEach(t => t.Join());
            }
            T.Equal("job_once", 1, winners);
            T.Check("job_once_outcome", raced.State == JobState.Done && raced.Result is JsonString && raced.EndedMs == 1000 && raced.IsFinished);

            // snapshot: one read of the job. A job that settles while the answer is being built reads as running
            // with no result, or as done with its result, never as done with no result.
            var snapTable = new JobTable(clockMs: clock.Read);
            Job settling = null;
            bool settle = false;
            var racing = new JobTable(clockMs: () =>
            {
                if (settle) { settle = false; settling.TryComplete(JobState.Done, new JsonString("late"), null); }
                return clock.Read();
            });
            settling = racing.Enqueue("state.get", 30000);
            settle = true;                                   // the clock read inside the snapshot settles the job
            var during = settling.Snapshot();
            var duringJson = new JsonWriter();
            during.WriteJson(duringJson);
            T.Check("job_snapshot_is_one_read", !during.Finished && during.Result == null
                && ((JsonObject)Json.Parse(duringJson.ToString())).Str("state") == "queued", duringJson.ToString());
            var after = settling.Snapshot();
            var afterJson = new JsonWriter();
            after.WriteJson(afterJson);
            T.Check("job_snapshot_after_settle", after.Finished && after.State == JobState.Done && after.Result is JsonString
                && ((JsonObject)Json.Parse(afterJson.ToString())).Str("state") == "done", afterJson.ToString());

            // cap: 32 queued or running; the 33rd is Busy (retryable); settling one frees a slot.
            var capped = new JobTable(clockMs: clock.Read);
            for (int i = 0; i < 32; i++) capped.Enqueue("x", 1000);
            T.Check("job_cap", Throws<ApiException>(() => capped.Enqueue("x", 1000), e => e.Kind == ErrorKind.Busy && e.Retryable));
            capped.TryDequeue(out var first);
            first.TryComplete(JobState.Done, null, null);
            T.Check("job_cap_frees", !Throws<ApiException>(() => capped.Enqueue("x", 1000)));

            // Active: queued plus running, what health reports as queue.
            var counted = new JobTable(clockMs: clock.Read);
            T.Equal("job_active_empty", 0, counted.Active);
            counted.Enqueue("x", 1000);
            var queuedTwo = counted.Enqueue("x", 1000);
            counted.TryDequeue(out var runningOne);
            T.Equal("job_active_counts", 2, counted.Active);
            runningOne.TryComplete(JobState.Done, null, null);
            queuedTwo.TryComplete(JobState.Cancelled, null, null);
            T.Equal("job_active_settled", 0, counted.Active);
            var crowd = new JobTable(clockMs: clock.Read);
            int accepted = 0, refused = 0;
            var crowders = Enumerable.Range(0, 8).Select(_ => new Thread(() =>
            {
                for (int k = 0; k < 10; k++)
                {
                    try { crowd.Enqueue("x", 1000); Interlocked.Increment(ref accepted); }
                    catch (ApiException) { Interlocked.Increment(ref refused); }
                }
            })).ToList();
            crowders.ForEach(t => t.Start());
            crowders.ForEach(t => t.Join());
            T.Check("job_cap_concurrent", accepted == 32 && refused == 48, accepted + " accepted, " + refused + " refused");

            // wait: a completer 20 ms later wakes Wait(1000) well before its limit; Wait(10) on a running job is false.
            var waits = new JobTable();
            var waited = waits.Enqueue("x", 5000);
            waits.TryDequeue(out _);
            T.Check("job_wait_running_false", !waited.Wait(10));
            var completer = new Thread(() => { Thread.Sleep(20); waited.TryComplete(JobState.Done, JsonNull.Instance, null); });
            var sw = Stopwatch.StartNew();
            completer.Start();
            bool finished = waited.Wait(1000);
            long took = sw.ElapsedMilliseconds;
            completer.Join();
            T.Check("job_wait", finished && took < 200, "finished=" + finished + ", took " + took + " ms");
            T.Check("job_wait_done_returns_at_once", waited.Wait(0) && waited.Wait(-5));

            // ids, order and the running list.
            var table = new JobTable(clockMs: clock.Read);
            var a = table.Enqueue("a", 1000);
            var b = table.Enqueue("b", 1000);
            T.Check("job_ids", a.Id == "j1" && b.Id == "j2" && a.Command == "a" && a.State == JobState.Queued && a.DeadlineMs == 2000);
            clock.Now = 1003;
            bool gotA = table.TryDequeue(out var d1), gotB = table.TryDequeue(out var d2), gotNone = table.TryDequeue(out var d3);
            T.Check("job_fifo", gotA && gotB && !gotNone && d1 == a && d2 == b && d3 == null && a.State == JobState.Running && a.StartedMs == 1003);
            T.Check("job_running_list", table.Running.Count == 2 && table.Running.Contains(a) && table.Running.Contains(b));
            a.TryComplete(JobState.Failed, null, new ApiException(ErrorKind.Internal, "boom"));
            T.Check("job_settled_leaves_running", table.Running.Count == 1 && table.Running[0] == b && table.Get("j1") == a && a.Error.Kind == ErrorKind.Internal && a.Result == null);
            T.Check("job_get_unknown", table.Get("j99") == null && table.Get(null) == null);
            T.Check("job_needs_final_state", Throws<ArgumentException>(() => b.TryComplete(JobState.Running, null, null)) && b.State == JobState.Running);
            T.Check("job_needs_positive_timeout", Throws<ArgumentException>(() => table.Enqueue("x", 0)));
            var leased = table.Enqueue("act", 1000, "L3");
            T.Check("job_lease_id", leased.LeaseId == "L3" && a.LeaseId == null, "lease ids " + leased.LeaseId + "," + a.LeaseId);

            // cancelled while queued: never starts, and the next queued job comes out instead.
            var cq = new JobTable(clockMs: clock.Read);
            var c1 = cq.Enqueue("a", 1000);
            var c2 = cq.Enqueue("b", 1000);
            c1.CancelRequested = true;
            c1.TryComplete(JobState.Cancelled, null, null);
            T.Check("job_cancelled_while_queued", cq.TryDequeue(out var nextUp) && nextUp == c2 && c1.StartedMs == 0 && c1.State == JobState.Cancelled && !cq.TryDequeue(out _));

            // prune: 300 finished keeps the newest 256; a running job is never pruned.
            var pruned = new JobTable(clockMs: clock.Read);
            for (int i = 0; i < 300; i++)
            {
                pruned.Enqueue("x", 1000);
                pruned.TryDequeue(out var j);
                j.TryComplete(JobState.Done, null, null);
            }
            pruned.Enqueue("x", 1000);
            pruned.TryDequeue(out var live);
            pruned.Prune();
            T.Check("job_prune", pruned.Get("j1") == null && pruned.Get("j44") == null && pruned.Get("j45") != null && pruned.Get("j300") != null && pruned.Get("j301") == live);

            // deadline: past DeadlineMs, ExpireDeadlines times out running and queued jobs alike.
            clock.Now = 1000;
            var timed = new JobTable(clockMs: clock.Read);
            var runner = timed.Enqueue("run", 500);
            timed.TryDequeue(out _);
            var waiting = timed.Enqueue("wait", 2000);
            var later = timed.Enqueue("later", 100000);
            clock.Now = 1500;
            timed.ExpireDeadlines();
            T.Check("job_deadline_not_yet", runner.State == JobState.Running && waiting.State == JobState.Queued);
            clock.Now = 1501;
            timed.ExpireDeadlines();
            T.Check("job_deadline", runner.State == JobState.Timeout && runner.Error?.Kind == ErrorKind.Timeout && runner.EndedMs == 1501 && timed.Running.Count == 0);
            clock.Now = 3001;
            timed.ExpireDeadlines();
            T.Check("job_deadline_queued", waiting.State == JobState.Timeout && timed.TryDequeue(out var survivor) && survivor == later);

            // WriteJson: {id, state, ms[, progress]}; ms counts from enqueue and stops at the end.
            var shown = new JobTable(clockMs: clock.Read);
            clock.Now = 5000;
            var sj = shown.Enqueue("state.get", 1000);
            T.Equal("job_json_queued", "{\"id\":\"j1\",\"state\":\"queued\",\"ms\":0}", Show(sj));
            shown.TryDequeue(out _);
            clock.Now = 5007;
            sj.Progress = Json.Parse("{\"step\":2}");
            T.Equal("job_json_running", "{\"id\":\"j1\",\"state\":\"running\",\"ms\":7,\"progress\":{\"step\":2}}", Show(sj));
            clock.Now = 5012;
            sj.TryComplete(JobState.Done, Json.Parse("{\"ok\":1}"), null);
            clock.Now = 9999;
            T.Equal("job_json_done", "{\"id\":\"j1\",\"state\":\"done\",\"ms\":12}", Show(sj));
            T.Equal("job_state_wire", "queued,running,done,failed,cancelled,timeout",
                string.Join(",", Enum.GetValues(typeof(JobState)).Cast<JobState>().Select(Job.Wire)));

            // leases (ttl 5000 on a fake clock).
            var lc = new FakeClock { Now = 0 };
            var leases = new LeaseManager(5000, lc.Read);
            var la = leases.Acquire("a");
            T.Check("lease_acquire", la.Id == "L1" && la.Owner == "a" && la.ExpiresMs == 5000 && leases.Current == la && leases.IsValid("L1"));
            T.Check("lease_conflict", Throws<ApiException>(() => leases.Acquire("b"), e => e.Kind == ErrorKind.Conflict && !e.Message.Contains("L1")));
            T.Check("lease_conflict_same_owner", Throws<ApiException>(() => leases.Acquire("a"), e => e.Kind == ErrorKind.Conflict));
            lc.Now += 4999;
            var renewed = leases.Renew(la.Id);
            lc.Now += 4999;
            T.Check("lease_renew", leases.IsValid(la.Id) && renewed.Id == la.Id && renewed.ExpiresMs == 9999, "expires " + renewed.ExpiresMs);
            lc.Now = renewed.ExpiresMs;
            T.Check("lease_valid_at_expiry", leases.IsValid(la.Id) && !leases.CheckExpired(out _));
            lc.Now = renewed.ExpiresMs + 1;
            T.Check("lease_lapsed_invalid_before_check", !leases.IsValid(la.Id));
            bool once = leases.CheckExpired(out var lapsed), twice = leases.CheckExpired(out var none);
            T.Check("lease_lapse_once", once && lapsed?.Id == la.Id && !twice && none == null);
            T.Check("lease_lapsed_is_gone", !leases.IsValid(la.Id) && leases.Current == null);
            T.Check("lease_lapsed_renew_conflict", Throws<ApiException>(() => leases.Renew(la.Id), e => e.Kind == ErrorKind.Conflict));
            var lb = leases.Acquire("b");
            T.Check("lease_reacquire", lb.Id == "L2" && leases.IsValid(lb.Id) && !leases.IsValid(la.Id));
            leases.Release(lb.Id);
            T.Check("lease_released", !leases.IsValid(lb.Id) && leases.Current == null
                && Throws<ApiException>(() => leases.Renew(lb.Id), e => e.Kind == ErrorKind.Conflict));
            lc.Now += 100000;
            T.Check("lease_release_no_lapse", !leases.CheckExpired(out _));
            var lcLease = leases.Acquire("c");
            lc.Now += 5001;
            var ld = leases.Acquire("d");
            T.Check("lease_lapse_after_takeover", leases.CheckExpired(out var gone) && gone.Id == lcLease.Id && !leases.CheckExpired(out _) && leases.IsValid(ld.Id));
            leases.Release(lcLease.Id);
            leases.Release("L99");
            leases.Release(null);
            T.Check("lease_stale_release_noop", leases.IsValid(ld.Id) && leases.Current == ld);
            T.Check("lease_null_ids", !leases.IsValid(null) && Throws<ApiException>(() => leases.Renew(null), e => e.Kind == ErrorKind.Conflict));
            lc.Now += 5001;
            var le = leases.Acquire("e");
            lc.Now += 5001;
            leases.Acquire("f");
            bool l1 = leases.CheckExpired(out var first1), l2 = leases.CheckExpired(out var second1), l3 = leases.CheckExpired(out _);
            T.Check("lease_lapses_queue", l1 && l2 && !l3 && first1.Id == ld.Id && second1.Id == le.Id, first1?.Id + "," + second1?.Id);
        }

        static string Show(Job j)
        {
            var w = new JsonWriter();
            j.WriteJson(w);
            return w.ToString();
        }
    }
}
