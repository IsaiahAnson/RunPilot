using System;
using System.Reflection;
using RoR2;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The edges that cut the game into windows (PROTOCOL section 5): every harness.mark, and a run's start and
    /// end. What is counted between two edges is a window's own. Main thread.</summary>
    internal static class Edges
    {
        /// <summary>Why no windows are cut, or null. Without the game's damage event every window would look empty, so then
        /// none goes out, and a check that needs one fails for that.</summary>
        public static string Problem { get; private set; } = "the windows aren't installed yet";

        public static void Install()
        {
            string problem = null;
            try
            {
                var damage = RunPilot.Bind.Event(PluginRows.ServerDamageDealt).EventHandlerType;
                if (damage != typeof(Action<DamageReport>)) throw new LayerFailed("the game's damage event is " + damage);
                RunPilot.Bind.Event(PluginRows.RunStartGlobal).AddEventHandler(null, (Action<Run>)(run => Cut(Windows.RunStart, Events.T)));
                RunPilot.Bind.Event(PluginRows.RunDestroyGlobal).AddEventHandler(null, (Action<Run>)(run => Cut(Windows.RunEnd, Events.T)));
                var onFixed = typeof(Edges).GetMethod(nameof(OnFixedUpdate), BindingFlags.NonPublic | BindingFlags.Static);
                GameReads.FixedUpdate.AddEventHandler(null, Delegate.CreateDelegate(GameReads.FixedUpdate.EventHandlerType, onFixed));
            }
            catch (Exception e) { problem = e.Message; }
            Problem = problem;
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("windows", problem == null, problem ?? "a run's start and end cut the windows"));
        }

        /// <summary>Closes every open window at t, an edge's own time, and opens the next one under its name. A window that
        /// can't be closed is missing from the record, and a check that needs it fails for that.</summary>
        public static void Cut(string name, double t)
        {
            if (Problem != null) return;
            try { CombatLog.Cut(name, t); }
            catch (Exception e) { EventHooks.Warn("damage.window", e); }
            try { CallWatch.Cut(name, t); }
            catch (Exception e) { EventHooks.Warn("calls.window", e); }
        }

        static void OnFixedUpdate()
        {
            try { CombatLog.NoteGods(); }
            catch (Exception e) { EventHooks.Warn("damage.window god mode", e); }
            CallWatch.Tick();
        }
    }
}
