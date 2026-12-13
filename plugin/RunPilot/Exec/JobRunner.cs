using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Runs command jobs on the main thread. A command's enumerator yields a Wait to wait, a JobProgress to
    /// report progress (with goOn it goes on in the same frame), null to resume next frame, or a JsonValue to finish with that result (ending without one
    /// finishes with {}). An ApiException it throws fails the job with that error; any other exception fails it as
    /// internal. Each frame the pump starts queued jobs and steps each running job at most once, within 2 ms.</summary>
    public static class JobRunner
    {
        sealed class Running
        {
            public readonly Job Job;
            public readonly CommandEntry Entry;
            public readonly IEnumerator Run;
            public Wait Wait;

            public Running(Job job, CommandEntry entry, IEnumerator run)
            {
                Job = job;
                Entry = entry;
                Run = run;
            }
        }

        static readonly object gate = new object();
        static readonly Dictionary<Job, Running> pending = new Dictionary<Job, Running>();
        static readonly List<Running> running = new List<Running>(), stepped = new List<Running>(), waiting = new List<Running>();
        static readonly List<Job> swept = new List<Job>();
        static readonly Stopwatch budget = new Stopwatch();
        static readonly long BudgetTicks = Stopwatch.Frequency * 2 / 1000;

        /// <summary>Queues the job (request thread). Throws ApiException(Busy) when 32 are queued or running.</summary>
        public static Job Submit(CommandEntry entry, IEnumerator run, int timeoutMs, string leaseId)
        {
            lock (gate)
            {
                var job = RunPilotState.Jobs.Enqueue(entry.Descriptor.Name, timeoutMs, leaseId);
                pending[job] = new Running(job, entry, run);
                return job;
            }
        }

        /// <summary>A queued job ends cancelled at once; a running one at its next step, on the main thread, where its
        /// finally blocks run.</summary>
        public static void Cancel(Job job)
        {
            if (job.IsFinished) return;
            job.CancelRequested = true;
            if (job.State == JobState.Queued) job.TryComplete(JobState.Cancelled, null, Cancelled("the job was cancelled"));
        }

        /// <summary>Main thread: cancels every queued or running job of any other command.</summary>
        public static void CancelOthers(string command)
        {
            lock (gate)
                foreach (var job in pending.Keys)
                    if (job.Command != command) Cancel(job);
            foreach (var r in running)
                if (r.Job.Command != command) Cancel(r.Job);
        }

        /// <summary>Main thread, once a frame.</summary>
        public static void Step()
        {
            budget.Restart();
            while (budget.ElapsedTicks < BudgetTicks)
            {
                Running r;
                lock (gate)
                {
                    if (!RunPilotState.Jobs.TryDequeue(out var job)) break;
                    if (!pending.TryGetValue(job, out r))
                    {
                        job.TryComplete(JobState.Failed, null, new ApiException(ErrorKind.Internal, "the job has no command to run"));
                        continue;
                    }
                    pending.Remove(job);
                }
                string why = Precondition(r.Entry);
                if (why != null) Settle(r, JobState.Failed, null, new ApiException(ErrorKind.PreconditionFailed, why, true));
                else running.Add(r);
            }

            bool over = false;
            stepped.Clear();
            waiting.Clear();
            foreach (var r in running)
            {
                if (over)
                {
                    waiting.Add(r);
                    continue;
                }
                if (StepOne(r)) stepped.Add(r);
                if (budget.ElapsedTicks >= BudgetTicks) over = true;
            }
            // Jobs that waited for the budget go first next frame.
            running.Clear();
            running.AddRange(waiting);
            running.AddRange(stepped);
        }

        /// <summary>Main thread, once a second: drops jobs that settled while queued (cancelled or timed out) and
        /// never started, so their enumerators don't pile up.</summary>
        public static void Sweep()
        {
            lock (gate)
            {
                swept.Clear();
                foreach (var pair in pending)
                    if (pair.Key.IsFinished) swept.Add(pair.Key);
                foreach (var job in swept) pending.Remove(job);
            }
        }

        /// <summary>False once the job settled.</summary>
        static bool StepOne(Running r)
        {
            var job = r.Job;
            if (job.IsFinished)
            {
                Dispose(r);   // timed out by the watchdog, or settled elsewhere
                return false;
            }
            if (job.CancelRequested)
            {
                Settle(r, JobState.Cancelled, null, Cancelled("the job was cancelled"));
                return false;
            }
            if (r.Entry.DrivesInput && job.LeaseId != null && !RunPilotState.Leases.IsValid(job.LeaseId))
            {
                Settle(r, JobState.Cancelled, null, Cancelled("the lease it was called under ended"));
                return false;
            }
            try
            {
                if (r.Wait != null)
                {
                    if (!r.Wait.Done()) return true;
                    r.Wait = null;
                }
                while (true)
                {
                    if (!r.Run.MoveNext())
                    {
                        Settle(r, JobState.Done, new JsonObject(), null);
                        return false;
                    }
                    switch (r.Run.Current)
                    {
                        case JsonValue result:
                            Settle(r, JobState.Done, result, null);
                            return false;
                        case Wait wait:
                            r.Wait = wait;
                            return true;
                        case JobProgress progress:
                            job.Progress = progress.Value;
                            if (progress.GoOn) continue;
                            return true;
                        default:
                            return true;
                    }
                }
            }
            catch (ApiException e)
            {
                // A job that says it was cancelled (the autopilot losing the input) ends cancelled, not failed.
                Settle(r, e.Kind == ErrorKind.Cancelled ? JobState.Cancelled : JobState.Failed, null, e);
                return false;
            }
            catch (Exception e)
            {
                Settle(r, JobState.Failed, null, Router.Internal(e));
                return false;
            }
        }

        /// <summary>Why the command can't start now, or null. A mutating command needs single player once a lobby or
        /// run exists (PROTOCOL section 4).</summary>
        static string Precondition(CommandEntry entry)
        {
            var d = entry.Descriptor;
            bool needsSingle = (d.Needs & Needs.SinglePlayer) != 0;
            if (d.Mutates || needsSingle)
            {
                bool single = GameReads.SinglePlayer();
                if (needsSingle && !single) return "the game isn't single player";
                bool runOrLobby = Readiness.Alive(GameReads.RunInstance()) || Readiness.Alive(GameReads.PreGameInstance()) || Pump.InLobby;
                if (d.Mutates && runOrLobby && !single) return "the game isn't single player";
            }
            if ((d.Needs & Needs.Title) != 0)
            {
                string why = Readiness.TitleWhyNot(Readiness.Stage());
                if (why != null) return why;
            }
            if ((d.Needs & Needs.Run) != 0 && !Readiness.Alive(GameReads.RunInstance())) return "no run";
            if ((d.Needs & Needs.Body) != 0 && GameReads.PlayerBody() == null) return "no player body";
            return null;
        }

        static void Settle(Running r, JobState state, JsonValue result, ApiException error)
        {
            r.Job.TryComplete(state, result, error);
            Dispose(r);
        }

        /// <summary>Runs the enumerator's finally blocks (on the main thread).</summary>
        static void Dispose(Running r)
        {
            try
            {
                (r.Run as IDisposable)?.Dispose();
            }
            catch (Exception e)
            {
                RunPilotState.Log?.LogError("RunPilot: job " + r.Job.Id + " (" + r.Job.Command + ") failed to clean up: " + e.GetType().Name + ": " + e.Message);
            }
        }

        static ApiException Cancelled(string why)
        {
            return new ApiException(ErrorKind.Cancelled, why);
        }
    }
}
