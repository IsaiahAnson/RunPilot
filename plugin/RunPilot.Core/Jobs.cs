using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Threading;

namespace RunPilot.Core
{
    public enum JobState { Queued, Running, Done, Failed, Cancelled, Timeout }

    /// <summary>One command call. Request threads enqueue it and wait on it, the main thread runs it, and the
    /// watchdog expires it. TryComplete settles it exactly once, whoever gets there first; the outcome (state,
    /// result, error, end time) is published in one step, so a reader that sees a final State sees the rest.</summary>
    /// <summary>One consistent reading of a job (Job.Snapshot).</summary>
    public sealed class JobSnapshot
    {
        readonly string id;
        readonly long ms;
        readonly JsonValue progress;

        public readonly bool Finished;
        public readonly JobState State;
        public readonly JsonValue Result;
        public readonly ApiException Error;

        internal JobSnapshot(string id, bool finished, JobState state, JsonValue result, ApiException error, long ms, JsonValue progress)
        {
            this.id = id;
            this.ms = ms;
            this.progress = progress;
            Finished = finished;
            State = state;
            Result = result;
            Error = error;
        }

        /// <summary>{id, state, ms[, progress]}.</summary>
        public void WriteJson(JsonWriter w)
        {
            w.BeginObject();
            w.Name("id");
            w.Value(id);
            w.Name("state");
            w.Value(Job.Wire(State));
            w.Name("ms");
            w.Value(ms);
            if (!Finished && progress != null)
            {
                w.Name("progress");
                w.Value(progress);
            }
            w.EndObject();
        }
    }

    public sealed class Job
    {
        sealed class Outcome
        {
            public readonly JobState State;
            public readonly JsonValue Result;
            public readonly ApiException Error;
            public readonly long EndedMs;

            public Outcome(JobState state, JsonValue result, ApiException error, long endedMs)
            {
                State = state;
                Result = result;
                Error = error;
                EndedMs = endedMs;
            }
        }

        readonly Func<long> clock;
        readonly Action<Job> settled;
        readonly ManualResetEventSlim done = new ManualResetEventSlim(false);
        Outcome outcome;
        int state = (int)JobState.Queued;
        long startedMs;
        JsonValue progress;

        /// <summary>Set by a cancel request; the main thread ends the job at its next step.</summary>
        public volatile bool CancelRequested;

        internal LinkedListNode<Job> QueueNode;

        internal Job(string id, string command, string leaseId, long createdMs, long deadlineMs, Func<long> clock, Action<Job> settled)
        {
            Id = id;
            Command = command;
            LeaseId = leaseId;
            CreatedMs = createdMs;
            DeadlineMs = deadlineMs;
            this.clock = clock;
            this.settled = settled;
        }

        public string Id { get; }
        public string Command { get; }

        /// <summary>The lease the call was made under (null for a read-only command). A job that drives input
        /// ends cancelled on the first tick that this lease is no longer valid.</summary>
        public string LeaseId { get; }

        public long CreatedMs { get; }
        public long DeadlineMs { get; }

        /// <summary>0 until the main thread starts the job (and for a job settled while queued).</summary>
        public long StartedMs => Volatile.Read(ref startedMs);

        public long EndedMs => Volatile.Read(ref outcome)?.EndedMs ?? 0;
        public JsonValue Result => Volatile.Read(ref outcome)?.Result;
        public ApiException Error => Volatile.Read(ref outcome)?.Error;
        public bool IsFinished => Volatile.Read(ref outcome) != null;

        public JobState State
        {
            get
            {
                var o = Volatile.Read(ref outcome);
                return o != null ? o.State : (JobState)Volatile.Read(ref state);
            }
        }

        /// <summary>Set by the running command; assign a new value each time rather than changing a shared one.</summary>
        public JsonValue Progress
        {
            get => Volatile.Read(ref progress);
            set => Volatile.Write(ref progress, value);
        }

        /// <summary>Settles the job as Done, Failed, Cancelled or Timeout. True for the one caller that settled it.</summary>
        public bool TryComplete(JobState final, JsonValue result, ApiException error)
        {
            if (final < JobState.Done) throw new ArgumentException("a job ends Done, Failed, Cancelled or Timeout, not " + final, nameof(final));
            var o = new Outcome(final, result, error, clock());
            if (Interlocked.CompareExchange(ref outcome, o, null) != null) return false;
            settled?.Invoke(this);   // the table first, so a waiter that wakes sees a freed slot
            done.Set();
            return true;
        }

        /// <summary>Waits up to ms (a negative wait counts as 0) for the job to settle; true once it has.</summary>
        public bool Wait(int ms)
        {
            return done.Wait(ms < 0 ? 0 : ms);
        }

        /// <summary>{id, state, ms[, progress]}: ms counts from the enqueue to now, or to the end once settled;
        /// progress shows only while the job is unsettled.</summary>
        public void WriteJson(JsonWriter w)
        {
            Snapshot().WriteJson(w);
        }

        /// <summary>The job as one read of it: an answer built from a snapshot can't say "finished" in one place
        /// and "running" in another when the job settles meanwhile.</summary>
        public JobSnapshot Snapshot()
        {
            var o = Volatile.Read(ref outcome);
            return o != null
                ? new JobSnapshot(Id, true, o.State, o.Result, o.Error, Math.Max(0, o.EndedMs - CreatedMs), null)
                : new JobSnapshot(Id, false, (JobState)Volatile.Read(ref state), null, null, Math.Max(0, clock() - CreatedMs), Progress);
        }

        /// <summary>The PROTOCOL name of a state: queued, running, done, failed, cancelled or timeout.</summary>
        public static string Wire(JobState s)
        {
            return s.ToString().ToLowerInvariant();
        }

        /// <summary>Queued to Running, for the table's TryDequeue (under its lock). False once settled.</summary>
        internal bool TryStart(long nowMs)
        {
            if (Volatile.Read(ref outcome) != null) return false;
            if (Interlocked.CompareExchange(ref state, (int)JobState.Running, (int)JobState.Queued) != (int)JobState.Queued) return false;
            Volatile.Write(ref startedMs, nowMs);
            return true;
        }
    }

    /// <summary>The queued, running and recently finished jobs, behind one lock. At most queueCap jobs are queued
    /// or running at once; the newest keepFinished settled jobs stay readable by id. Ids are j1, j2, ...</summary>
    public sealed class JobTable
    {
        static readonly Stopwatch DefaultClock = Stopwatch.StartNew();

        readonly object gate = new object();
        readonly int queueCap;
        readonly int keepFinished;
        readonly Func<long> clock;
        readonly LinkedList<Job> queue = new LinkedList<Job>();
        readonly List<Job> running = new List<Job>();
        readonly Dictionary<string, Job> byId = new Dictionary<string, Job>(StringComparer.Ordinal);
        readonly LinkedList<Job> finished = new LinkedList<Job>();
        Job[] runningView = new Job[0];
        int active;
        long lastId;

        public JobTable(int queueCap = 32, int keepFinished = 256, Func<long> clockMs = null)
        {
            if (queueCap < 1) throw new ArgumentOutOfRangeException(nameof(queueCap));
            if (keepFinished < 0) throw new ArgumentOutOfRangeException(nameof(keepFinished));
            this.queueCap = queueCap;
            this.keepFinished = keepFinished;
            clock = clockMs ?? (() => DefaultClock.ElapsedMilliseconds);
        }

        /// <summary>The running jobs, as a snapshot that is replaced (never changed) when one starts or settles,
        /// so reading it allocates nothing.</summary>
        public IReadOnlyList<Job> Running => Volatile.Read(ref runningView);

        /// <summary>How many jobs are queued or running (health's queue).</summary>
        public int Active
        {
            get { lock (gate) return active; }
        }

        /// <summary>Throws ApiException(Busy) when queueCap jobs are already queued or running. leaseId is the
        /// lease the call was made under, kept as Job.LeaseId.</summary>
        public Job Enqueue(string command, int timeoutMs, string leaseId = null)
        {
            if (timeoutMs <= 0) throw new ArgumentOutOfRangeException(nameof(timeoutMs), "a job needs a positive timeout");
            lock (gate)
            {
                if (active >= queueCap)
                    throw new ApiException(ErrorKind.Busy, "the job queue is full (" + queueCap.ToString(CultureInfo.InvariantCulture) + " queued or running)");
                long now = clock();
                var job = new Job("j" + (++lastId).ToString(CultureInfo.InvariantCulture), command, leaseId, now, now + timeoutMs, clock, Settled);
                job.QueueNode = queue.AddLast(job);
                byId[job.Id] = job;
                active++;
                return job;
            }
        }

        /// <summary>The oldest queued job, now Running; jobs settled while they waited never start.</summary>
        public bool TryDequeue(out Job job)
        {
            lock (gate)
            {
                while (queue.First != null)
                {
                    var next = queue.First.Value;
                    queue.RemoveFirst();
                    next.QueueNode = null;
                    if (!next.TryStart(clock())) continue;
                    running.Add(next);
                    Volatile.Write(ref runningView, running.ToArray());
                    job = next;
                    return true;
                }
            }
            job = null;
            return false;
        }

        public Job Get(string id)
        {
            if (id == null) return null;
            lock (gate) return byId.TryGetValue(id, out var job) ? job : null;
        }

        /// <summary>Times out every queued or running job whose deadline has passed (now > DeadlineMs).</summary>
        public void ExpireDeadlines()
        {
            List<Job> late = null;
            lock (gate)
            {
                long now = clock();
                foreach (var job in queue)
                    if (now > job.DeadlineMs) (late ??= new List<Job>()).Add(job);
                foreach (var job in running)
                    if (now > job.DeadlineMs) (late ??= new List<Job>()).Add(job);
            }
            if (late == null) return;
            foreach (var job in late)
            {
                long limit = job.DeadlineMs - job.CreatedMs;
                var data = new JsonObject();
                data["timeoutMs"] = new JsonNumber(limit);
                job.TryComplete(JobState.Timeout, null,
                    new ApiException(ErrorKind.Timeout, "the job passed its " + limit.ToString(CultureInfo.InvariantCulture) + " ms deadline", data: data));
            }
        }

        /// <summary>Drops the oldest settled jobs beyond keepFinished. Settling a job prunes too.</summary>
        public void Prune()
        {
            lock (gate) Trim();
        }

        void Settled(Job job)
        {
            lock (gate)
            {
                if (job.QueueNode != null)
                {
                    queue.Remove(job.QueueNode);
                    job.QueueNode = null;
                }
                if (running.Remove(job)) Volatile.Write(ref runningView, running.ToArray());
                active--;
                finished.AddLast(job);
                Trim();
            }
        }

        void Trim()
        {
            while (finished.Count > keepFinished)
            {
                var oldest = finished.First.Value;
                finished.RemoveFirst();
                byId.Remove(oldest.Id);
            }
        }
    }
}
