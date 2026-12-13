using System;
using System.Collections.Generic;
using System.Runtime.CompilerServices;
using HarmonyLib;
using RoR2;
using RunPilot.Core;
using UnityEngine.Networking;

namespace RunPilot
{
    /// <summary>Arming step 8 for Task 19: god mode, the director and spawn hooks, reported as one self-test row.</summary>
    internal static class SetupHooks
    {
        public static void Install(Harmony harmony)
        {
            var failed = new List<string>();
            God.Install(harmony, failed);
            Director.Install(harmony, failed);
            Spawner.Install(failed);
            string detail = failed.Count == 0 ? "god, director, spawn gate and braindead bound" : "not bound: " + string.Join("; ", failed.ToArray());
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("setup_hooks", failed.Count == 0, detail));
        }
    }

    /// <summary>director.set and level L1 (design 9.9 and 11). Combat goes off through director_combat_disable, which
    /// also zeroes the scene's monster credit; a SceneDirector.onPrePopulateSceneServer handler sets only
    /// interactableCredit = 0, so interactables go off from the next populate. While combat is off a spawn gate
    /// removes every enemy-team body that no spawn call made, and a sweep removes the ones already standing. L1 also
    /// pins the run stopwatch (a postfix on Run.ShouldUpdateRunStopwatch), which pins the difficulty.</summary>
    internal static class Director
    {
        static bool interactablesOff, gate, pinned;
        static long gated;

        public static void Install(Harmony harmony, List<string> failed)
        {
            try
            {
                var populate = Bind.Event(PluginRows.PrePopulateScene);
                populate.AddEventHandler(null, (Action<SceneDirector>)OnPrePopulate);
            }
            catch (Exception e) { failed.Add("interactables off (" + e.Message + ")"); }
            try
            {
                Bind.Event(PluginRows.BodyStartGlobal).AddEventHandler(null, (Action<CharacterBody>)OnBodyStart);
            }
            catch (Exception e) { failed.Add("spawn gate (" + e.Message + ")"); }
            try
            {
                harmony.Patch(Bind.Method(PluginRows.RunStopwatchShouldUpdate), postfix: new HarmonyMethod(typeof(Director), nameof(StopwatchPostfix)));
            }
            catch (Exception e) { failed.Add("stopwatch pin (" + e.Message + ")"); }
        }

        public static bool CombatOff { get { return CombatDirector.cvDirectorCombatDisable.value; } }

        public static bool InteractablesOff { get { return interactablesOff; } }

        public static bool Pinned { get { return pinned; } }

        /// <summary>Sets the parts given (null leaves one as it is). Combat off turns the gate on and sweeps; on turns
        /// it off. Returns how many bodies the sweep removed.</summary>
        public static int Set(bool? combatOn, bool? interactablesOn)
        {
            int swept = 0;
            if (combatOn is bool c)
            {
                CombatDirector.cvDirectorCombatDisable.SetString(c ? "0" : "1");
                gate = !c;
                if (gate) swept = Sweep();
            }
            if (interactablesOn is bool i) interactablesOff = !i;
            return swept;
        }

        public static void Pin(bool on) { pinned = on; }

        /// <summary>Removes every living enemy-team body that no spawn call made; returns the count.</summary>
        public static int Sweep()
        {
            if (!NetworkServer.active) return 0;
            int n = 0;
            foreach (var body in new List<CharacterBody>(CharacterBody.readOnlyInstancesList))
                if (Unwanted(body))
                {
                    Remove(body);
                    n++;
                }
            gated += n;
            return n;
        }

        /// <summary>{combat, interactables, gate, stopwatch, gated} as the game and the gate hold them now.</summary>
        public static void Write(JsonWriter w)
        {
            w.BeginObject();
            w.Name("combat"); w.Value(CombatOff ? "off" : "on");
            w.Name("interactables"); w.Value(interactablesOff ? "off" : "on");
            w.Name("gate"); w.Value(gate);
            w.Name("stopwatch"); w.Value(pinned ? "pinned" : "running");
            w.Name("gated"); w.Value(gated);
            w.EndObject();
        }

        /// <summary>Everything back to the game's own behavior: combat and interactables on, gate off, stopwatch free.</summary>
        public static void Reset()
        {
            Set(true, true);
            pinned = false;
            gated = 0;
        }

        /// <summary>The teams whose bodies are the player's enemies on any stage.</summary>
        public static readonly TeamIndex[] EnemyTeams = { TeamIndex.Monster, TeamIndex.Lunar, TeamIndex.Void };

        public static bool IsEnemyTeam(TeamIndex team)
        {
            return Array.IndexOf(EnemyTeams, team) >= 0;
        }

        static bool Unwanted(CharacterBody body)
        {
            if (!Readiness.Alive(body) || !Readiness.Alive(body.teamComponent)) return false;
            return IsEnemyTeam(body.teamComponent.teamIndex) && !Spawner.Owns(body.master);
        }

        /// <summary>Destroys the body and its master without a death, so no on-kill item and no reward fires.</summary>
        static void Remove(CharacterBody body)
        {
            var master = body.master;
            if (Readiness.Alive(master))
            {
                master.DestroyBody();
                NetworkServer.Destroy(master.gameObject);
            }
            else NetworkServer.Destroy(body.gameObject);
        }

        static void OnPrePopulate(SceneDirector director)
        {
            if (!interactablesOff) return;
            try { ZeroInteractables(director); }
            catch (Exception e) { EventHooks.Warn("interactables off", e); }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void ZeroInteractables(SceneDirector director)
        {
            director.interactableCredit = 0;
        }

        static void OnBodyStart(CharacterBody body)
        {
            if (!gate) return;
            try { Gate(body); }
            catch (Exception e) { EventHooks.Warn("spawn gate", e); }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Gate(CharacterBody body)
        {
            if (!NetworkServer.active || !Unwanted(body)) return;
            Remove(body);
            gated++;
        }

        static void StopwatchPostfix(ref bool __result)
        {
            if (pinned) __result = false;
        }
    }
}
