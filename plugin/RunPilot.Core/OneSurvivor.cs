using System;

namespace RunPilot.Core
{
    /// <summary>Which survivors are loaded before anything shows them. The game takes all of them with every skin, at the
    /// end of loading, on the title and in the lobby. A run needs one, so only that one is taken, while its run starts.
    /// Any other loads when it is shown, as the game has it for a body swapped in later in a run.</summary>
    public sealed class OneSurvivor<T> where T : class
    {
        readonly Action<T, bool> load;
        T wanted;

        /// <param name="load">Loads one survivor. With true it waits for the animator, as the lobby asks.</param>
        public OneSurvivor(Action<T, bool> load) { this.load = load; }

        /// <summary>A run with this survivor starts. It is asked for now, so that it comes before the lobby.</summary>
        public void Starts(T survivor)
        {
            wanted = survivor;
            // One that fails here fails again at the lobby's own call, and the log shows it there as the game's error.
            try { load(survivor, false); }
            catch (Exception) { }
        }

        /// <summary>The start is over, whatever came of it.</summary>
        public void Over() { wanted = null; }

        /// <summary>The game asks for all of them.</summary>
        public void All(bool now)
        {
            if (wanted != null) load(wanted, now);
        }
    }
}
