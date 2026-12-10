using System;
using System.Collections.Generic;
using Rewired;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>While Claude or the autopilot owns the input, or the lab game's window is behind, the person's real keyboard, mouse and gamepads are
    /// switched off inside the lab game. The input shim only covers the player controller's reads; the pause key,
    /// the scoreboard and the menus read Rewired directly, and Rewired takes raw input even when the window is
    /// behind. In round 7 of the two-stage run a key pressed in another game paused the lab game 35 s in, and the
    /// autopilot waited out the whole job. Only controllers this class switched off are switched back on.</summary>
    internal static class InputShield
    {
        static readonly HashSet<Controller> off = new HashSet<Controller>();
        static bool reported;
        static long lastWarnMs = -60000;

        /// <summary>Called from the pump every half second, and at once when the owner changes.</summary>
        public static void Tick()
        {
            try
            {
                if (!ReInput.isReady) return;
                // A person plays the lab game only with its window in front; behind, their keys are for another app.
                bool theirs = RunPilotState.Owner == InputOwner.Human && WindowKeeper.InFront;
                if (theirs)
                {
                    foreach (var c in off)
                        if (c != null) c.enabled = true;
                    off.Clear();
                }
                else
                {
                    foreach (var c in ReInput.controllers.Controllers)   // keyboard, mouse and every joystick
                        if (c != null && c.enabled) { c.enabled = false; off.Add(c); }
                }
                Report(true, "the person's keyboard, mouse and gamepads are off in the lab game unless they play it themselves with its window in front");
            }
            catch (Exception e)
            {
                Report(false, e.GetType().Name + ": " + e.Message);
                long ms = Clock.Ms;
                if (ms - lastWarnMs < 60000) return;
                lastWarnMs = ms;
                RunPilotState.Log?.LogWarning("RunPilot: the input shield failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        static void Report(bool ok, string detail)
        {
            if (reported) return;
            reported = true;
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("input_shield", ok, detail));
        }
    }
}
