using System;
using System.Collections.Concurrent;
using System.Threading;

namespace RunPilot.Core
{
    /// <summary>The queue between the game's log and the LogStore. Any thread offers lines; one at a time drains. A line
    /// that is lost on the way gets its number all the same, then comes a line that says so: a reader's dropped counts
    /// it, and a check that needs every line can't pass without it. Pure, so the core suite tests it.</summary>
    public sealed class LogIntake
    {
        const int TellEvery = 10000;

        readonly ConcurrentQueue<LogRecord> queue = new ConcurrentQueue<LogRecord>();
        readonly LogStore store;
        readonly int max;
        readonly Func<LogRecord, string> pluginOf;
        readonly Action<LogRecord> stamp;
        readonly Action<LogRecord, bool> stored;
        int queued;
        long lost;                            // since the last TellLoss

        /// <summary>pluginOf names the plugin behind a line with a stack. stamp sets the time and frame of a line
        /// RunPilot adds. stored is called with each line once it is in the store, and whether it is a new record or a
        /// repeat of the last one.</summary>
        public LogIntake(LogStore store, int max, Func<LogRecord, string> pluginOf, Action<LogRecord> stamp, Action<LogRecord, bool> stored)
        {
            this.store = store;
            this.max = max;
            this.pluginOf = pluginOf;
            this.stamp = stamp;
            this.stored = stored;
        }

        /// <summary>Counts a line that couldn't be read.</summary>
        public void Lose() { Interlocked.Increment(ref lost); }

        /// <summary>Queues a line, or counts it as lost when max of them wait.</summary>
        public bool Offer(LogRecord r)
        {
            if (Interlocked.Increment(ref queued) > max)
            {
                Interlocked.Decrement(ref queued);
                Lose();
                return false;
            }
            queue.Enqueue(r);
            return true;
        }

        /// <summary>Stores everything queued. The caller sees to it that one thread at a time drains or takes.</summary>
        public void Drain()
        {
            int since = 0;
            while (queue.TryDequeue(out var r))
            {
                Interlocked.Decrement(ref queued);
                Take(r);
                if (++since % TellEvery == 0) TellLoss();      // a storm may never let the queue run empty
            }
            TellLoss();
        }

        /// <summary>Stores one line, after lost ones that never got here.</summary>
        public void Take(LogRecord r, long lost = 0)
        {
            r.Sig = LogSignature.Compute(r.Level, r.Source, r.Text, r.Stack);
            if (r.Stack != null)
                try { r.Plugin = pluginOf(r); }
                catch (Exception) { }                          // the list of plugins can change meanwhile; the line counts, whoever logged it
            bool isNew = ReferenceEquals(store.Add(r, lost), r);
            try { stored(r, isNew); }
            catch (Exception) { }                              // it is in the store, and the lines behind it still have to come
        }

        void TellLoss()
        {
            long n = Interlocked.Exchange(ref lost, 0);
            if (n == 0) return;
            var notice = LogLines.Lost(n);
            stamp(notice);
            Take(notice, n);
        }
    }
}
