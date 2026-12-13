using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using HarmonyLib;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>What the lab's start-up leaves out that a player's has: the splash's own clock, the intro, and the first
    /// of two titles. The title is loaded once, when the game has nothing left to start up.
    /// None of this guards anything, so each part is applied by itself. A part whose member a game update took away is
    /// left out and said, and the game does it its own way: the start is slower, never refused.</summary>
    internal static class Shortcuts
    {
        static readonly TitleOnce title = new TitleOnce();
        static MethodInfo introFinish;
        static object intro;
        static Func<bool> logbookBuilt;
        static Func<int> assetLoads;
        static int lateSteps;
        static bool lateStepsDone;

        /// <summary>The intro cutscene's scene, as RoR2Application asks for it.</summary>
        const string IntroScene = "330d792ae1727574e969e68ce8e966d2";

        /// <summary>Applies every part it can and returns what it left out and why, or null.</summary>
        public static string Apply(Harmony harmony)
        {
            var missing = new List<string>();
            Try(missing, "the splash ends by its own clock", () =>
            {
                harmony.Patch(Bind.Method(PluginRows.SplashStart), prefix: First(nameof(HoldSplash)));
                harmony.Patch(Bind.Method(PluginRows.SplashFinish), prefix: First(nameof(HoldSplash)));
            });
            Try(missing, "the intro is loaded", () => harmony.Patch(Bind.Method(PluginRows.StartLoadScene), prefix: First(nameof(SkipIntroLoad))));
            Try(missing, "an intro that comes up isn't ended", () =>
            {
                introFinish = (MethodInfo)Bind.Method(PluginRows.IntroFinish);
                harmony.Patch(Bind.Method(PluginRows.IntroStart), postfix: new HarmonyMethod(typeof(Shortcuts), nameof(IntroStarted)));
            });
            Try(missing, "the title waits its full time for the last start-up steps", () =>
            {
                lateSteps = Convert.ToInt32(Bind.Field(PluginRows.LateStartupPhase).GetRawConstantValue());
                harmony.Patch(Bind.Method(PluginRows.StartupSteps), prefix: First(nameof(LateStepsFaster)), postfix: new HarmonyMethod(typeof(Shortcuts), nameof(LateStepsWatched)));
            });
            Try(missing, "the title doesn't wait for the logbook", () => logbookBuilt = Bind.StaticThen<bool>(PluginRows.Logbook, PluginRows.Available));
            Try(missing, "ready doesn't wait for the last asset loads", () =>
            {
                Assembly.Load("LegacyResourcesAPI");
                assetLoads = Bind.Static<int>(PluginRows.AssetLoads);
            });
            return missing.Count == 0 ? null : string.Join("; ", missing);
        }

        static void Try(List<string> missing, string without, Action apply)
        {
            try { apply(); }
            catch (Exception e) { missing.Add(without + " (" + (e is LayerFailed ? "" : e.GetType().Name + ": ") + e.Message + ")"); }
        }

        static HarmonyMethod First(string method)
        {
            return new HarmonyMethod(typeof(Shortcuts), method) { priority = Priority.First };
        }

        /// <summary>The splash stays up until LoadTitle: its own clock (and splash_skip) would leave it for the intro
        /// or for a title with nobody signed in, while the game still loads behind it.</summary>
        static bool HoldSplash() { return false; }

        /// <summary>A skipped load answers the default handle, which counts as done, so the start-up goes on.</summary>
        static bool SkipIntroLoad(string __0) { return __0 != IntroScene; }

        static void IntroStarted(object __instance) { intro = __instance; }

        /// <summary>The steps after loading run one a frame; the game runs the earlier ones five a frame.</summary>
        static void LateStepsFaster(object __0, ref int __1)
        {
            if (Convert.ToInt32(__0) == lateSteps && __1 < 5) __1 = 5;
        }

        static void LateStepsWatched(object __0, ref IEnumerator __result)
        {
            if (Convert.ToInt32(__0) == lateSteps) __result = ThenDone(__result);
        }

        static IEnumerator ThenDone(IEnumerator steps)
        {
            try
            {
                while (steps.MoveNext()) yield return steps.Current;
            }
            finally
            {
                lateStepsDone = true;
            }
        }

        /// <summary>True once the game has nothing left to start up, or has had its time for it.</summary>
        internal static bool Settled { get { return title.Settled; } }

        /// <summary>True once the assets the last steps asked for are in, or have had their time.</summary>
        internal static bool AssetsIn { get { return title.AssetsIn; } }

        // What really happened, for the start's marks: no time limit, and false while nothing can tell.
        internal static bool LateStepsDone { get { return lateStepsDone; } }
        internal static bool LogbookBuilt { get { return logbookBuilt != null && GameReads.LoadFinished() && logbookBuilt(); } }
        internal static bool AssetsCounted { get { return assetLoads != null && title.AssetsIn; } }

        /// <summary>Called every frame by the pump: goes to the title once the game is ready for a run, as the end of
        /// the intro would. An intro that came up after all (a game update can move its scene) is ended instead.</summary>
        internal static void LoadTitle()
        {
            if (title.Settled)
            {
                if (!title.AssetsIn) title.Assets(Clock.Ms / 1000.0, assetLoads == null ? 0 : assetLoads());
                return;
            }
            bool loaded = GameReads.LoadFinished();
            bool logbook = loaded && (logbookBuilt == null || logbookBuilt());
            bool go = title.Frame(Clock.Ms / 1000.0, loaded, lateStepsDone && logbook, GameReads.MainMenuInitialized());
            if (title.GaveUp)
                Events.Emit("harness.startup_unfinished", w =>
                {
                    w.Name("steps"); w.Value(lateStepsDone);
                    w.Name("logbook"); w.Value(logbook);
                    w.Name("waitedS"); w.Value(TitleOnce.LateLimitS);
                });
            if (!go) return;
            BootMarks.Now(BootMoments.TitleAsked);
            if (introFinish != null && Readiness.Alive(intro)) introFinish.Invoke(intro, null);
            else ToTitle();
        }

        static void ToTitle() { RoR2.Console.instance.SubmitCmd(null, "set_scene title"); }
    }
}
