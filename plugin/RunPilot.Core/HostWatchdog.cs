using System;

namespace RunPilot.Core
{
    /// <summary>Check before the first Unity frame and once a second after it.
    /// Never reuse a failed check, even if the exit path returns.</summary>
    public sealed class HostWatchdog
    {
        long next;

        public bool AllowsFrame(long now, Func<bool> sessionSafe)
        {
            if (now < next) return true;
            try
            {
                if (!sessionSafe()) return false;
            }
            catch (Exception)
            {
                // An adapter that cannot report its session cannot establish single player.
                return false;
            }
            next = now + 1000;
            return true;
        }
    }
}
