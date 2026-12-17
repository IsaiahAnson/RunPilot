using System;
using System.Collections.Generic;
using System.Reflection;
using HarmonyLib;
using RunPilot.Core;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RunPilot.Adapter.REPO
{
    /// <summary>R.E.P.O.-specific safety layers and event hooks:
    /// 1. es3_persist_lock: guarantees ES3Internal.ES3IO.persistentDataPath points at session.PersistDir.
    /// 2. repo_events: emits level.loaded, extraction.state, shop.loaded, valuable.broken.
    /// 3. repo_session_hooks: applies requested level and seed overrides deterministically.</summary>
    internal static class RepoHooks
    {
        internal static volatile Level PendingLevel;
        internal static int? PendingSeed;
        internal static volatile int MainSceneSeq;
        internal static volatile int LevelGenSeq;
        internal static volatile int LastLoadedAtScene;
        internal static volatile Level LastLoadedLevel;

        static readonly FieldInfo Es3PersistField = typeof(ES3Internal.ES3IO).GetField("persistentDataPath", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        static readonly FieldInfo EpCurrentState = typeof(ExtractionPoint).GetField("currentState", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        static readonly FieldInfo EpHaulCurrent = typeof(ExtractionPoint).GetField("haulCurrent", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        static readonly FieldInfo VoValueCurrent = typeof(ValuableObject).GetField("dollarValueCurrent", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);

        public static IEnumerable<LayerStatus> ApplySafetyLayers(Harmony harmony, SessionFile session)
        {
            var list = new List<LayerStatus>();

            // 1. Lock Easy Save 3's cached static persistentDataPath to the run's isolated persist folder.
            try
            {
                if (Es3PersistField == null) throw new LayerFailed("ES3Internal.ES3IO.persistentDataPath field not found");
                Es3PersistField.SetValue(null, session.PersistDir);
                string actual = Es3PersistField.GetValue(null) as string;
                if (!string.Equals(actual, session.PersistDir, StringComparison.OrdinalIgnoreCase))
                    throw new LayerFailed("ES3IO.persistentDataPath did not take session.PersistDir");
                list.Add(new LayerStatus("es3_persist_lock", "ok", "ES3IO.persistentDataPath locked to run persist folder"));
            }
            catch (Exception e)
            {
                list.Add(new LayerStatus("es3_persist_lock", "failed", e.Message));
            }

            // 2. Virtualize R.E.P.O.'s InputManager for zero-OS-input actions and movement.
            try
            {
                string detail = RepoInput.Install(harmony);
                list.Add(new LayerStatus("repo_input", "ok", detail));
            }
            catch (Exception e)
            {
                list.Add(new LayerStatus("repo_input", "failed", e.Message));
            }

            return list;
        }

        public static void InstallEventAndSessionHooks(Harmony harmony)
        {
            SceneManager.sceneLoaded += OnSceneLoaded;
            PatchPostfix(harmony, typeof(SemiFunc), nameof(SemiFunc.OnLevelGenDone), Type.EmptyTypes, nameof(OnLevelGenDonePostfix));
            PatchPostfix(harmony, typeof(ExtractionPoint), "StateSet", new[] { typeof(ExtractionPoint.State) }, nameof(ExtractionStatePostfix));
            PatchPostfix(harmony, typeof(ShopManager), nameof(ShopManager.ShopInitialize), Type.EmptyTypes, nameof(ShopInitPostfix));
            PatchPostfix(harmony, typeof(ValuableObject), "RemoveFromDollarHaulList", Type.EmptyTypes, nameof(ValuableRemovedPostfix));
            PatchPostfix(harmony, typeof(RunManager), nameof(RunManager.SetRunLevel), Type.EmptyTypes, nameof(SetRunLevelPostfix));
            PatchPrefix(harmony, typeof(GameDirector), "Awake", Type.EmptyTypes, nameof(GameDirectorAwakePrefix));
        }

        static void OnSceneLoaded(Scene scene, LoadSceneMode mode)
        {
            if (string.Equals(scene.name, "Main", StringComparison.Ordinal))
                MainSceneSeq++;
        }

        static void PatchPostfix(Harmony harmony, Type target, string name, Type[] parms, string hookName)
        {
            var m = target.GetMethod(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static, null, parms, null);
            if (m == null) return;
            var h = typeof(RepoHooks).GetMethod(hookName, BindingFlags.NonPublic | BindingFlags.Static);
            harmony.Patch(m, postfix: new HarmonyMethod(h));
        }

        static void PatchPrefix(Harmony harmony, Type target, string name, Type[] parms, string hookName)
        {
            var m = target.GetMethod(name, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static, null, parms, null);
            if (m == null) return;
            var h = typeof(RepoHooks).GetMethod(hookName, BindingFlags.NonPublic | BindingFlags.Static);
            harmony.Patch(m, prefix: new HarmonyMethod(h));
        }

        static void OnLevelGenDonePostfix()
        {
            LastLoadedLevel = RunManager.instance?.levelCurrent;
            LastLoadedAtScene = MainSceneSeq;
            LevelGenSeq++;
            try
            {
                var rm = RunManager.instance;
                string levelName = rm != null && rm.levelCurrent != null
                    ? (string.IsNullOrEmpty(rm.levelCurrent.NarrativeName) ? rm.levelCurrent.name : rm.levelCurrent.NarrativeName)
                    : FrameSnapshot.Current.Scene;
                int completed = rm != null ? rm.levelsCompleted : 0;
                Events.Emit("level.loaded", w =>
                {
                    w.Name("level"); w.Value(levelName ?? "");
                    w.Name("levelsCompleted"); w.Value((long)completed);
                });
            }
            catch (Exception) { }
        }

        static void ExtractionStatePostfix(ExtractionPoint __instance, ExtractionPoint.State __0)
        {
            try
            {
                int goal = __instance != null ? __instance.haulGoal : 0;
                int cur = __instance != null && EpHaulCurrent != null ? (int)EpHaulCurrent.GetValue(__instance) : 0;
                double progress = goal > 0 ? Math.Round(Math.Min(1.0, (double)cur / goal), 3) : 0.0;
                Events.Emit("extraction.state", w =>
                {
                    w.Name("state"); w.Value(__0.ToString());
                    w.Name("progress"); w.Value(progress);
                });
            }
            catch (Exception) { }
        }

        static void ShopInitPostfix(ShopManager __instance)
        {
            try
            {
                int items = __instance != null ? __instance.itemSpawnTargetAmount : 0;
                Events.Emit("shop.loaded", w =>
                {
                    w.Name("items"); w.Value((long)items);
                });
            }
            catch (Exception) { }
        }

        static void ValuableRemovedPostfix(ValuableObject __instance)
        {
            try
            {
                if (__instance == null) return;
                float val = VoValueCurrent != null ? (float)VoValueCurrent.GetValue(__instance) : 0f;
                if (val > 0.01f) return;   // only emit valuable.broken when broken down to 0
                Events.Emit("valuable.broken", w =>
                {
                    w.Name("name"); w.Value(__instance.name.Replace("(Clone)", ""));
                    w.Name("value"); w.Value(0L);
                });
            }
            catch (Exception) { }
        }

        static void SetRunLevelPostfix(RunManager __instance)
        {
            var forced = PendingLevel;
            if (forced == null || __instance == null) return;
            PendingLevel = null;
            __instance.levelCurrent = forced;
        }

        static void GameDirectorAwakePrefix(GameDirector __instance)
        {
            if (PendingSeed is int seed && __instance != null)
            {
                __instance.RandomSeed = false;
                __instance.Seed = seed;
            }
        }
    }
}
