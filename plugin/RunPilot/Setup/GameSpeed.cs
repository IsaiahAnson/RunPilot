using System.Globalization;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>The game's time scale, set through its own timescale ConVar.</summary>
    internal static class GameSpeed
    {
        static readonly RoundSpeed round = new RoundSpeed();
        static bool pauseAsked;

        public static void Set(double value)
        {
            var console = GameReads.ConsoleInstance();
            var cv = Readiness.Alive(console) ? console.FindConVar("timescale") : null;
            if (cv == null) throw new ApiException(ErrorKind.Internal, "the timescale ConVar isn't there");
            cv.SetString(value.ToString("R", CultureInfo.InvariantCulture));
            pauseAsked = value == 0;
            round.Chosen();
            Events.Emit("time.scale", w => { w.Name("value"); w.Value(value); });
        }

        /// <summary>Back to 1, when it isn't.</summary>
        public static void Normal()
        {
            if (Time.timeScale != 1f) Set(1);
        }

        /// <summary>The lease lapsed: whoever sped the game up is gone, so it goes back to its own speed. A pause stays,
        /// because a held run is paused on purpose.</summary>
        public static void Abandoned()
        {
            if (Time.timeScale > 0f) Normal();
        }

        /// <summary>An autopilot round that was asked to run at speed is over.</summary>
        public static void RoundOver(double speed) { if (round.Over(speed, Time.timeScale)) Set(1); }

        /// <summary>The pause screen closed. The game has set the scale from before it by now.</summary>
        public static void Resumed() { if (round.Resumed(Time.timeScale)) Set(1); }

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
