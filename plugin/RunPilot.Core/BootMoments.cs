using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>The moments of a start that no file of the run records (PROTOCOL section 5, boot.mark). The bridge
    /// knows them by these names. Nothing here throws: a start must not end over its own stopwatch, so a moment that
    /// can't be read or written is left out.</summary>
    public sealed class BootMoments
    {
        /// <summary>The start's own moments, each told once.</summary>
        public const string Loaded = "loaded", LateSteps = "late-steps", Logbook = "logbook", TitleAsked = "title-asked",
            Title = "title", Assets = "assets";

        /// <summary>run.start's moments, told at every run.</summary>
        public const string Run = "run", Host = "host", Lobby = "lobby", Pregame = "pregame", Stage = "stage", Player = "player";

        readonly Action<string> write;
        readonly HashSet<string> over = new HashSet<string>(StringComparer.Ordinal);

        public BootMoments(Action<string> write) { this.write = write; }

        /// <summary>Call once a frame: tells name on the first frame that has reached it. One whose reading throws is
        /// given up, or it would throw on every frame.</summary>
        public void Once(string name, Func<bool> reached)
        {
            if (over.Contains(name)) return;
            try
            {
                if (!reached()) return;
                over.Add(name);
                write(name);
            }
            catch (Exception)
            {
                over.Add(name);
            }
        }

        /// <summary>Tells name now, whether or not it was told before.</summary>
        public void Now(string name)
        {
            try { write(name); }
            catch (Exception) { }
        }
    }
}
