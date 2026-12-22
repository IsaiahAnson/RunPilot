using System;
using System.Collections.Concurrent;
using System.IO;
using System.Text;
using System.Threading;

namespace RunPilot
{
    /// <summary>Appends JSON lines to one file in the run folder. Callers on any thread only enqueue; a background
    /// thread writes batches about every 200 ms. Flush (LabExit's flusher) drains the queue at once. A write error
    /// is counted, never thrown at a caller: a full disk must not take the game's hooks down. Log and event lines carry
    /// a number each, so a lost one leaves a gap that the bridge counts when it has to read the file.</summary>
    internal sealed class JsonlWriter
    {
        const int BatchMs = 200;
        const int MaxQueued = 100000;

        readonly string path;
        readonly ConcurrentQueue<string> queue = new ConcurrentQueue<string>();
        readonly object fileGate = new object();
        readonly UTF8Encoding utf8 = new UTF8Encoding(false);
        int queued;
        long dropped, failures;

        public JsonlWriter(string path, string flusherName)
        {
            this.path = path;
            var t = new Thread(Loop) { IsBackground = true, Name = "RunPilot " + Path.GetFileName(path) };
            t.Start();
            LabExit.AddFlusher(flusherName, Flush);
        }

        /// <summary>Lines lost because the queue was full or a write failed.</summary>
        public long Dropped { get { return Interlocked.Read(ref dropped) + Interlocked.Read(ref failures); } }

        public void Append(string jsonLine)
        {
            if (jsonLine == null) return;
            if (Interlocked.Increment(ref queued) > MaxQueued)
            {
                Interlocked.Decrement(ref queued);
                Interlocked.Increment(ref dropped);
                return;
            }
            queue.Enqueue(jsonLine);
        }

        /// <summary>Writes everything queued so far; safe from any thread.</summary>
        public void Flush()
        {
            lock (fileGate)
            {
                if (queue.IsEmpty) return;
                var sb = new StringBuilder();
                int n = 0;
                while (queue.TryDequeue(out var line))
                {
                    sb.Append(line).Append('\n');
                    n++;
                }
                Interlocked.Add(ref queued, -n);
                try
                {
                    using (var fs = new FileStream(path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete))
                    {
                        var bytes = utf8.GetBytes(sb.ToString());
                        fs.Write(bytes, 0, bytes.Length);
                    }
                }
                catch (Exception)
                {
                    Interlocked.Add(ref failures, n);
                }
            }
        }

        void Loop()
        {
            while (true)
            {
                Thread.Sleep(BatchMs);
                try { Flush(); } catch (Exception) { }
            }
        }
    }
}
