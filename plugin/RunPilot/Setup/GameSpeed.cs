using System.Globalization;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>The game's time scale, set through its own timescale ConVar.</summary>
    internal static class GameSpeed
    {
        static bool pauseAsked;

        public static void Set(double value)
        {
            var console = GameReads.ConsoleInstance();
            var cv = Readiness.Alive(console) ? console.FindConVar("timescale") : null;
            if (cv == null) throw new ApiException(ErrorKind.Internal, "the timescale ConVar isn't there");
            cv.SetString(value.ToString("R", CultureInfo.InvariantCulture));
            pauseAsked = value == 0;
        }

        /// <summary>The game stands still and time.scale didn't ask for it: somebody opened the pause screen, or a mod
        /// stopped the clock. Asked every frame, so that a pause of ours that is long over doesn't cover for the
        /// next one.</summary>
        public static bool PausedByOthers()
        {
            if (Time.timeScale != 0f) pauseAsked = false;
            return Time.timeScale == 0f && !pauseAsked;
        }
    }
}
