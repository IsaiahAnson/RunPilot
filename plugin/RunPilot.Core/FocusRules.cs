namespace RunPilot.Core
{
    /// <summary>Whose doing it is that the game's window is the foreground window. The person gave it when his own
    /// input came within a second before the switch (he clicked the window or Alt-Tabbed to it). Anything else is
    /// stolen, and so is a foreground the game already holds at the first look, which is the boot. The input owner
    /// plays no part: a game nobody is playing must not keep his focus either. Not thread-safe; the plugin calls it
    /// from the main thread only.</summary>
    public sealed class FocusTracker
    {
        /// <summary>A switch this soon after his own input is his.</summary>
        public const int UserInputMs = 1000;

        bool looked, inFront;

        /// <summary>The game is in front because the person put it there.</summary>
        public bool ByUser { get; private set; }

        /// <summary>The game is in front and the person didn't put it there.</summary>
        public bool Stolen => inFront && !ByUser;

        /// <summary>One look. ownsForeground: the foreground window is the game's. idleMs: milliseconds since
        /// his last input, or negative when unknown. Returns true on the look that finds a stolen foreground, once
        /// per steal, so the caller gives the foreground back.</summary>
        public bool Update(bool ownsForeground, long idleMs)
        {
            bool first = !looked;
            looked = true;
            if (!ownsForeground)
            {
                inFront = false;
                ByUser = false;
                return false;
            }
            if (inFront) return false;
            inFront = true;
            ByUser = !first && idleMs >= 0 && idleMs < UserInputMs;
            return !ByUser;
        }
    }
}
