using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using HarmonyLib;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>What the lab's start-up leaves out that a player's has: the splash's own clock, the intro, and the rest of
    /// what StartParts names. The title is loaded when the game has nothing left to start up.
    /// None of this guards anything, so each part is applied by itself, and a start can do without any of them: on
    /// request, or because a game update took its member away. The game does it its own way then, only slower.
    /// Of the game's own start nothing here changes anything. It only reads, so that ready means the same.</summary>
    internal static class Shortcuts
    {
        static readonly TitleOnce title = new TitleOnce();
        static StartParts parts;
        static MethodInfo introFinish;
        static object intro;
        static Func<bool> logbookBuilt;
        static Func<int> assetLoads;
        static OneSurvivor<RoR2.SurvivorDef> survivors;
        static FieldInfo loadsUnderWay;
        static PutBack<Delegate> loadErrors;
        static int lateSteps;
        static bool lateStepsWatched, lateStepsDone, lateStepsRan;      // done: they have ended; ran: every one of them ran

        /// <summary>The intro cutscene's scene, as RoR2Application asks for it.</summary>
        const string IntroScene = "330d792ae1727574e969e68ce8e966d2";

        /// <summary>How many kinds of asset a content pack may have under way. The game knows 33, so this is as good as all.</summary>
        const int AllLoads = 32;

        /// <summary>Applies the parts this start uses, as far as this game build has them.</summary>
        public static void Apply(Harmony harmony, StartParts start)
        {
            parts = start;
            Part(StartParts.Title, () =>
            {
                // An intro is up by then only when the splash wasn't held. One that can't be ended is cut off by the title.
                if (!Quietly(() => introFinish = (MethodInfo)Bind.Method(PluginRows.IntroFinish))) return;
                Quietly(() => harmony.Patch(Bind.Method(PluginRows.IntroStart),
                    postfix: new HarmonyMethod(typeof(Shortcuts), nameof(IntroStarted))));
            });
            Part(StartParts.Intro, () =>
            {
                Bind.Method(PluginRows.SplashStart);        // a splash that can't be held would load the intro itself
                Bind.Method(PluginRows.SplashFinish);
                harmony.Patch(Bind.Method(PluginRows.StartLoadScene), prefix: First(nameof(SkipIntroLoad)));
            });
            Part(StartParts.Splash, () =>
            {
                harmony.Patch(Bind.Method(PluginRows.SplashStart), prefix: First(nameof(HoldSplash)));
                harmony.Patch(Bind.Method(PluginRows.SplashFinish), prefix: First(nameof(HoldSplash)));
            });
            // Left to its own clock, the splash may go to the intro, but not to the title: that one is loaded here.
            if (parts.Has(StartParts.Title) && !parts.Has(StartParts.Splash))
                Quietly(() => harmony.Patch(Bind.Method(PluginRows.SplashFinish), prefix: First(nameof(SplashLeaves))));
            Part(StartParts.LateSteps, () => WatchLateSteps(harmony, First(nameof(LateStepsFaster))));
            Part(StartParts.Logbook, BindLogbook);
            Part(StartParts.Assets, BindAssetLoads);
            Part(StartParts.Survivors, () =>
            {
                var load = Bind.Call<Func<RoR2.SurvivorDef, bool, object>>(PluginRows.PreloadSurvivor);
                harmony.Patch(Bind.Method(PluginRows.PreloadSurvivors), prefix: First(nameof(OnlyTheRunsSurvivor)));
                survivors = new OneSurvivor<RoR2.SurvivorDef>((def, now) => load(def, now));
            });
            Part(StartParts.Loads, () =>
            {
                Assembly.Load("Unity.ResourceManager");
                var helper = Bind.TypeOf(PluginRows.LoadSteps);
                var handler = Bind.Property(PluginRows.LoadErrors);
                loadsUnderWay = Bind.Field(PluginRows.LoadsUnderWay);
                loadErrors = new PutBack<Delegate>(() => (Delegate)handler.GetValue(null), h => handler.SetValue(null, h),
                    h => h?.Method.DeclaringType?.DeclaringType == helper);
                harmony.Patch(Bind.Method(PluginRows.LoadSteps), postfix: new HarmonyMethod(typeof(Shortcuts), nameof(LoadAllAtOnce)));
            });
            Part(StartParts.Scans, () =>
            {
                var scans = new[]
                {
                    AsKnown(PluginRows.AttributeScan, OwnMembers.AttributeScan),
                    AsKnown(PluginRows.ConVarScan, OwnMembers.ConVarScan),
                };
                var change = new HarmonyMethod(typeof(Shortcuts), nameof(ForOwnMembers));
                foreach (var scan in scans) harmony.Patch(scan, transpiler: change);
            });

            // What was left out is still looked at, for the marks and so that the wait for the steps ends when they do.
            if (!lateStepsWatched && !start.Game) Quietly(() => WatchLateSteps(harmony, null));
            if (logbookBuilt == null) Quietly(BindLogbook);
            if (assetLoads == null) Quietly(BindAssetLoads);
        }

        static void Part(string name, Action apply)
        {
            parts.Apply(name, apply, e => (e is LayerFailed ? "" : e.GetType().Name + ": ") + e.Message);
        }

        static bool Quietly(Action bind)
        {
            try { bind(); }
            catch (Exception) { return false; }
            return true;
        }

        static void WatchLateSteps(Harmony harmony, HarmonyMethod faster)
        {
            lateSteps = Convert.ToInt32(Bind.Field(PluginRows.LateStartupPhase).GetRawConstantValue());
            harmony.Patch(Bind.Method(PluginRows.StartupSteps), prefix: faster,
                postfix: new HarmonyMethod(typeof(Shortcuts), nameof(LateStepsWatched)));
            lateStepsWatched = true;
        }

        static void BindLogbook() { logbookBuilt = Bind.StaticThen<bool>(PluginRows.Logbook, PluginRows.Available); }

        static void BindAssetLoads()
        {
            Assembly.Load("LegacyResourcesAPI");
            assetLoads = Bind.Static<int>(PluginRows.AssetLoads);
        }

        /// <summary>Whether the start is over only once this is done. The game's own start waits for everything that can
        /// be read: a player comes to the title long after it, but a run could begin the moment ready turns true.</summary>
        static bool WaitsFor(string name) { return parts.Game || parts.Has(name); }

        static HarmonyMethod First(string method)
        {
            return new HarmonyMethod(typeof(Shortcuts), method) { priority = Priority.First };
        }

        /// <summary>The splash stays up until the title is loaded: its own clock (and splash_skip) would leave it for the intro
        /// or for a title with nobody signed in, while the game still loads behind it.</summary>
        static bool HoldSplash() { return false; }

        static bool SplashLeaves() { return parts.SplashLeaves(RoR2.IntroCutsceneController.shouldSkip); }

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
                lateStepsRan = true;                          // one that throws ends them all, and the game goes on without the rest
            }
            finally
            {
                lateStepsDone = true;
            }
        }

        /// <summary>A helper has two kinds of asset under way, and asks for the next only when one is in. Asked for at once,
        /// they load while the game does other work, and a load it blocks on takes them all along. They swap the handler
        /// for failed loads as they go, so that is put back when the last helper is through.</summary>
        static void LoadAllAtOnce(object __instance, ref IEnumerator __result)
        {
            if (GameReads.LoadFinished()) return;
            loadsUnderWay.SetValue(__instance, AllLoads);
            __result = loadErrors.Around(__result);
        }

        /// <summary>One of the pack's scans, if it asks types for their members as it is known to. This looks before anything
        /// is changed: a transpiler that throws stays on its method, and fails the next mod's patch there too.</summary>
        static MethodBase AsKnown(GameMember row, string expected)
        {
            var scan = Bind.Method(row);
            var code = PatchProcessor.ReadMethodBody(scan).Select(step => new CodeInstruction(step.Key, step.Value));
            string wrong = OwnMembers.Wrong(AsksForAll(code), expected);
            if (wrong != null) throw new LayerFailed(row.Name + " " + wrong);
            return scan;
        }

        static IEnumerable<CodeInstruction> ForOwnMembers(IEnumerable<CodeInstruction> instructions)
        {
            var list = instructions.ToList();
            foreach (var ask in AsksForAll(list))
            {
                ask.Key.opcode = OpCodes.Ldc_I4;
                ask.Key.operand = OwnMembers.Own;
            }
            return list;
        }

        static List<KeyValuePair<CodeInstruction, string>> AsksForAll(IEnumerable<CodeInstruction> code)
        {
            return OwnMembers.Asks(code, ins => ins.LoadsConstant(OwnMembers.All),
                ins => ins.operand is MethodInfo called && called.DeclaringType == typeof(Type) ? called.Name : null);
        }

        /// <summary>The game loads every survivor with all its skins ahead of the lobby. Nothing needs that: whatever shows a
        /// survivor loads what is missing itself, and waits for it.</summary>
        static bool OnlyTheRunsSurvivor(bool __0)
        {
            survivors.All(__0);
            return false;
        }

        /// <summary>run.start names the run's survivor before it leaves the title: while a scene loads, the game turns down
        /// what isn't loaded yet.</summary>
        internal static void SurvivorFor(RoR2.SurvivorDef def) { survivors?.Starts(def); }

        internal static void SurvivorDone() { survivors?.Over(); }

        /// <summary>True once the game has nothing left to start up, or has had its time for it.</summary>
        internal static bool Settled { get { return title.Settled; } }

        /// <summary>True once the assets the last steps asked for are in, or have had their time.</summary>
        internal static bool AssetsIn { get { return title.AssetsIn; } }

        // What really happened, for the start's marks: no time limit, and false while nothing can tell.
        internal static bool LateStepsRan { get { return lateStepsRan; } }
        internal static bool LogbookBuilt { get { return logbookBuilt != null && GameReads.LoadFinished() && logbookBuilt(); } }
        internal static bool AssetsCounted { get { return assetLoads != null && WaitsFor(StartParts.Assets) && title.AssetsLoaded; } }

        /// <summary>Called every frame by the pump: says when the start is over, and goes to the title then, as the end of
        /// the intro would. An intro that is up is ended instead. The game's own start gets there by itself.</summary>
        internal static void Frame()
        {
            if (title.Settled)
            {
                if (!title.AssetsIn && GameReads.MainMenuInitialized())
                    title.Assets(Clock.Ms / 1000.0, assetLoads == null || !WaitsFor(StartParts.Assets) ? 0 : assetLoads());
                return;
            }
            bool loaded = GameReads.LoadFinished();
            bool steps = lateStepsWatched ? lateStepsDone : title.Counted(loaded);
            bool logbook = loaded && (logbookBuilt == null || !WaitsFor(StartParts.Logbook) || logbookBuilt());
            bool go = title.Frame(Clock.Ms / 1000.0, loaded, steps && logbook, GameReads.MainMenuInitialized());
            bool ran = lateStepsWatched ? lateStepsRan : steps;
            if (title.GaveUp || (title.Settled && !ran)) Unfinished(ran, logbook);
            if (!go || !parts.Has(StartParts.Title)) return;
            BootMarks.Now(BootMoments.TitleAsked);
            if (introFinish != null && Readiness.Alive(intro)) introFinish.Invoke(intro, null);
            else ToTitle();
        }

        static void Unfinished(bool steps, bool logbook)
        {
            Events.Emit("harness.startup_unfinished", w =>
            {
                w.Name("steps"); w.Value(steps);
                w.Name("logbook"); w.Value(logbook);
                w.Name("gaveUp"); w.Value(title.GaveUp);
            });
        }

        static void ToTitle() { RoR2.Console.instance.SubmitCmd(null, "set_scene title"); }
    }
}
