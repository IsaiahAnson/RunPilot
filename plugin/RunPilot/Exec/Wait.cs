using System;
using System.Globalization;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>What a command's enumerator yields to wait. The job runner asks Done() on the main thread once a
    /// frame; Done() throws ApiException(Timeout) when a bounded wait gives up. A wait counts from its creation.</summary>
    public abstract class Wait
    {
        internal abstract bool Done();

        /// <summary>n more pump frames.</summary>
        public static Wait Frames(int n)
        {
            long target = Events.Frame + Math.Max(0, n);
            return new Poll(() => Events.Frame >= target);
        }

        /// <summary>n more fixed-update ticks.</summary>
        public static Wait Ticks(int n)
        {
            long target = Pump.Tick + Math.Max(0, n);
            return new Poll(() => Pump.Tick >= target);
        }

        /// <summary>s seconds of real time.</summary>
        public static Wait Real(double s)
        {
            long target = Clock.Ms + (long)(Math.Max(0, s) * 1000);
            return new Poll(() => Clock.Ms >= target);
        }

        /// <summary>s seconds of game time (scaled; stops while paused); gives up after maxReal real seconds.</summary>
        public static Wait Game(double s, double maxReal)
        {
            double target = Time.time + Math.Max(0, s);
            return Bounded(() => Time.time >= target, maxReal, Seconds(s) + " s of game time");
        }

        /// <summary>Until condition is true (checked once a frame), or throws ApiException(Timeout, "waited
        /// &lt;timeoutS&gt; s for &lt;what&gt;").</summary>
        public static Wait Until(Func<bool> condition, double timeoutS, string what)
        {
            if (condition == null) throw new ArgumentNullException(nameof(condition));
            return Bounded(condition, timeoutS, what);
        }

        static Wait Bounded(Func<bool> condition, double timeoutS, string what)
        {
            long deadline = Clock.Ms + (long)(Math.Max(0, timeoutS) * 1000);
            return new Poll(() =>
            {
                if (condition()) return true;
                if (Clock.Ms > deadline) throw new ApiException(ErrorKind.Timeout, "waited " + Seconds(timeoutS) + " s for " + what);
                return false;
            });
        }

        static string Seconds(double s)
        {
            return s.ToString("0.###", CultureInfo.InvariantCulture);
        }

        sealed class Poll : Wait
        {
            readonly Func<bool> done;

            public Poll(Func<bool> done) { this.done = done; }

            internal override bool Done() { return done(); }
        }
    }

    /// <summary>Yielded by a running command to set its job's progress (GET /v1/jobs shows it while the job runs).
    /// The command goes on next frame, or at once with goOn.</summary>
    public sealed class JobProgress
    {
        public readonly JsonValue Value;
        public readonly bool GoOn;

        public JobProgress(JsonValue value, bool goOn = false)
        {
            Value = value;
            GoOn = goOn;
        }
    }
}
