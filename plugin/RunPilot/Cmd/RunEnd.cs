using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using BepInEx.Configuration;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>run.end: back to the title in the same game, with what a run was given put back, so the next run.start
    /// begins where the first one did. It leaves the way the pause menu does, through the game's own disconnect; a
    /// launch takes a minute or more, this takes a few seconds.
    /// What a mod keeps to itself (a toggle its own command flipped) can't be seen or put back here, so the bridge
    /// gives a scenario that uses a mod's own commands its own game, unless it says it leaves none behind.</summary>
    internal static class RunEnd
    {
        const double TitleWaitS = 60, SteadyWaitS = 10;
        const int SteadyRow = 30;
        const double SteadyFrameS = 0.1;

        /// <summary>The settings of BepInEx and of every loaded plugin as they were when the last run started, or null
        /// before the first.</summary>
        static SettingsMemory<ConfigEntryBase> settings;

        public static void Register()
        {
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "run.end",
                Summary = "leaves the run or lobby for the title in the same game and puts back what the run was given: input, time scale, director, god mode, spawn groups, watches and every setting of BepInEx or a plugin changed since run.start",
                Mutates = true,
                Needs = Needs.None,
                Args = new ArgSpec[0],
            }, args =>
            {
                args.Done();
                return End();
            });
        }

        /// <summary>run.start: every setting that config.set can change, as this run finds it. One changed at the title
        /// before the run belongs to the run and stays.</summary>
        public static void Remember()
        {
            settings = new SettingsMemory<ConfigEntryBase>(Entries(), e => e.GetSerializedValue(), (e, v) => e.SetSerializedValue(v));
        }

        static IEnumerable<ConfigEntryBase> Entries()
        {
            foreach (var config in SetupCommands.Owners())
                foreach (var definition in config.Keys.ToArray())
                    if (config.ContainsKey(definition)) yield return config[definition];
        }

        static IEnumerator End()
        {
            long from = Clock.Ms;
            string left = Readiness.Stage();
            if (left == "exiting") throw new ApiException(ErrorKind.PreconditionFailed, "the game is exiting");

            // Whatever still plays stops first. Its own clean-up runs at its next step, so give it that.
            AutopilotRun.RequestStop();
            JobRunner.CancelOthers("run.end");
            yield return Wait.Frames(2);
            VirtualInput.ReleaseAll();
            VirtualInput.Owner = InputOwner.Human;
            GameSpeed.Normal();

            // A lobby that was sent for comes whatever happens here, and the title shows until it does. A scene load
            // between two of them reads as boot. Either way: wait for what it leads to.
            while (RunStart.LobbyComing() || Readiness.Stage() == "boot")
            {
                if (Clock.Ms - from > TitleWaitS * 1000) throw Late("a scene load is still going on");
                yield return null;
            }
            if (Readiness.Stage() != "title")
                RunStart.Submit(GameReads.ConsoleInstance(), GameReads.FirstLocalUser(), "disconnect");
            string why;
            while ((why = NotBack()) != null)
            {
                if (Clock.Ms - from > TitleWaitS * 1000) throw Late(why);
                yield return null;
            }

            Director.Reset();
            God.Reset();
            SpawnGroups.Clear();
            Spawner.Reset();
            WatchSets.Clear();
            CallWatch.Off("run.end");       // the end of a run ends it too, but one set at the title may never have had a run
            LogCapture.ForgetErrors();
            var stuck = new List<ConfigEntryBase>();
            var restored = settings != null ? settings.PutBack(out stuck) : new List<ConfigEntryBase>();
            settings = null;                // a setting changed at the title after this belongs to the next run

            var steady = new SteadyFrames(SteadyRow, SteadyFrameS);
            long steadyBy = Clock.Ms + (long)(SteadyWaitS * 1000);
            while (!steady.Frame(Time.unscaledDeltaTime) && Clock.Ms < steadyBy) yield return null;
            GameSpeed.Normal();             // the game puts back the scale its pause control first saw

            var result = new JsonObject();
            result["left"] = new JsonString(left);
            result["stage"] = new JsonString(Readiness.Stage());
            result["seconds"] = new JsonNumber(Math.Round((Clock.Ms - from) / 1000.0, 2));
            result["settingsRestored"] = Names(restored);
            result["settingsStuck"] = Names(stuck);
            result["unlocks"] = Unlocks();
            yield return result;
        }

        static ApiException Late(string why)
        {
            return new ApiException(ErrorKind.Timeout, "waited " + TitleWaitS + " s for the title screen: " + why);
        }

        static string NotBack()
        {
            return Readiness.Alive(GameReads.RunInstance()) ? "the run is still there" : Readiness.TitleWhyNot(Readiness.Stage());
        }

        static JsonArray Names(IEnumerable<ConfigEntryBase> entries)
        {
            var a = new JsonArray();
            foreach (var e in entries)
                a.Add(new JsonString(System.IO.Path.GetFileName(e.ConfigFile.ConfigFilePath) + " [" + e.Definition.Section + "] " + e.Definition.Key));
            return a;
        }

        /// <summary>How many unlocks the test profile holds. A run that unlocks something changes what the next run's
        /// chests can hold.</summary>
        public static JsonValue Unlocks()
        {
            var stats = GameReads.FirstLocalUser()?.userProfile?.statSheet;
            return stats != null ? (JsonValue)new JsonNumber(stats.GetUnlockableCount()) : JsonNull.Instance;
        }
    }
}
