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
        readonly long back;
        readonly Func<long> front;
        readonly Func<long, bool> ours, usable, give;
        readonly Func<long, IEnumerable<long>> below;

        /// <summary>back: the window he was in when the run was launched (0 for none). front: the foreground
        /// window (0 for none). ours: the window belongs to this process. usable: the window can take the
        /// foreground (it exists, shows, and is a normal top-level window). below: the windows under a window in
        /// z-order, nearest first. give: makes a window the foreground window; false when Windows refuses.</summary>
        public BootFocus(long back, Func<long> front, Func<long, bool> ours, Func<long, bool> usable,
                         Func<long, IEnumerable<long>> below, Func<long, bool> give)
        {
            this.back = back;
            this.front = front;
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
            if (now == 0 || !ours(now)) return false;
            long target = Target(now);
            if (target == 0 || !give(target))
            {
                Refused++;
                return false;
            }
            GivenBack++;
            return true;
        }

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
