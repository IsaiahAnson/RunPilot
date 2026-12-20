using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>Gives the foreground back while the game boots. Unity's new window comes up in front before the
    /// plugin exists, and it kept the foreground for 5.4 s (LIVE A): another process can't take it back while the
    /// game isn't pumping messages, but the foreground process itself may always hand it on. The guard runs Step
    /// on its own thread from the session claim until the plugin's window keeper takes over. During the boot a
    /// game window in front is never his choice, so his input isn't looked at. Windows are plain handles here and
    /// every look at the desktop comes in as a delegate, so the rules are tested without one.</summary>
    public sealed class BootFocus
    {
        public const int Activate = 5; // HCBT_ACTIVATE
        public static bool SuppressActivation(int code, bool owned, string windowClass, bool mouse, bool booting) =>
            code == Activate && booting && owned && !mouse && windowClass == "UnityWndClass";

        readonly long back;
        readonly Func<long> front;
        readonly Func<long> elapsedMs;
        long firstFront = -1, firstAttempt = -1, lastAttempt = -1, firstAway = -1;
        readonly object observations = new object();
        int episodes, closed;
        long longest = -1, lastFront = -1, lastRequest = -1, lastAway = -1;
        readonly Func<long, bool> ours, usable, give;
        readonly Func<long, IEnumerable<long>> below;

        /// <summary>back: the window he was in when the run was launched (0 for none). front: the foreground
        /// window (0 for none). ours: the window belongs to this process. usable: the window can take the
        /// foreground (it exists, shows, and is a normal top-level window). below: the windows under a window in
        /// z-order, nearest first. give: makes a window the foreground window; false when Windows refuses.</summary>
        public BootFocus(long back, Func<long> front, Func<long, bool> ours, Func<long, bool> usable,
                         Func<long, IEnumerable<long>> below, Func<long, bool> give, Func<long> elapsedMs = null)
        {
            this.back = back;
            this.front = front;
            this.elapsedMs = elapsedMs ?? (() => 0L);
            this.ours = ours;
            this.usable = usable;
            this.below = below;
            this.give = give;
        }

        /// <summary>How many times the foreground was given back.</summary>
        public int GivenBack { get; private set; }

        /// <summary>How many looks found the game in front and couldn't give the foreground to anyone.</summary>
        public int Refused { get; private set; }

        /// <summary>One look. True when the game was in front and the foreground was given back.</summary>
        public bool Step()
        {
            long now = front();
            if (now == 0 || !ours(now))
            {
                if (now != 0) NoteAway();
                return false;
            }
            lock (observations)
            {
                if (episodes == closed)
                {
                    episodes++;
                    lastFront = elapsedMs();
                    lastRequest = lastAway = -1;
                    if (firstFront < 0) firstFront = lastFront;
                }
            }
            long target = Target(now);
            // Finding an eligible target can take several desktop calls. Don't undo a newer focus switch.
            long checkedFront = front();
            if (checkedFront != now)
            {
                if (checkedFront != 0 && !ours(checkedFront)) NoteAway();
                return false;
            }
            if (target != 0)
            {
                lock (observations)
                {
                    lastRequest = lastAttempt = elapsedMs();
                    if (firstAttempt < 0) firstAttempt = lastAttempt;
                }
            }
            if (target == 0 || !give(target))
            {
                Refused++;
                return false;
            }
            GivenBack++;
            // An accepted request alone does not prove which window is in front.
            long after = front();
            if (after != 0 && !ours(after)) NoteAway();
            return true;
        }

        void NoteAway()
        {
            if (episodes == closed) return;
            lock (observations)
            {
                lastAway = elapsedMs();
                if (firstAway < 0) firstAway = lastAway;
                longest = Math.Max(longest, lastAway - lastFront);
                closed++;
            }
        }

        // The plugin reads on the Unity thread. Never hold this lock across
        // a window lookup or return request on the background thread.
        public string Snapshot(long handoff)
        {
            lock (observations) return Timing() + " handoffMs=" + handoff + " " + Episodes();
        }

        // The last request belongs to the last observed episode, including
        // when no request was needed. An unknown foreground cannot close it.
        public string Episodes() => "episodes=" + episodes + " closed=" + closed + " longestMs=" + longest
            + " lastFrontMs=" + lastFront + " lastRequestMs=" + lastRequest + " lastAwayMs=" + lastAway;

        // First foreground episode and attempt range, in process-relative ms. -1 means unobserved.
        public string Timing() => "frontMs=" + firstFront + " firstAttemptMs=" + firstAttempt
            + " lastAttemptMs=" + lastAttempt + " awayMs=" + firstAway;

        long Target(long now)
        {
            if (back != 0 && back != now && !ours(back) && usable(back)) return back;
            foreach (long h in below(now))
                if (h != 0 && h != now && !ours(h) && usable(h)) return h;
            return 0;
        }

        /// <summary>"given,refused", for the plugin's log line.</summary>
        public string Report()
        {
            return GivenBack + "," + Refused;
        }
    }
}
