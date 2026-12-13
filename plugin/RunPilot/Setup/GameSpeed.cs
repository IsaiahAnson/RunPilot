using System.Globalization;
using System.Reflection;
using RoR2;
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

        /// <summary>The game stands still and time.scale didn't ask for it: somebody opened the pause screen, or a mod
        /// stopped the clock. Asked every frame, so that a pause of ours that is long over doesn't cover for the
        /// next one.</summary>
        public static bool PausedByOthers()
        {
            if (Time.timeScale != 0f) pauseAsked = false;
            return Time.timeScale == 0f && !pauseAsked;
        }
    }

    /// <summary>The time scale and the one the game's pause control keeps, in a private field. Where a game build has no
    /// such field, making one of these fails.</summary>
    internal sealed class GameClock : IGameClock
    {
        readonly FieldInfo kept = Bind.Field(PluginRows.PauseOldTimeScale);

        public double Scale { get { return Time.timeScale; } set { GameSpeed.Set(value); } }

        public double AfterPause
        {
            get { return Readiness.Alive(PauseStopController.instance) ? (float)kept.GetValue(PauseStopController.instance) : double.NaN; }
            set { kept.SetValue(PauseStopController.instance, (float)value); }
        }
    }
}
