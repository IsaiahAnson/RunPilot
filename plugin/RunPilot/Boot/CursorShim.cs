using System;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>The cursor layer. The game's two Cursor.lockState writes go through SetLockState: the game may lock
    /// or confine the cursor only while the person plays it: a human owns input and he put its window in front
    /// himself. So it never traps the mouse while Claude or the autopilot plays, while the game sits in the
    /// background, or when the game took the foreground on its own.
    /// Tick and ReleaseStray free a clip the game holds anyway: Windows keeps a clip after its process ends, so a
    /// leftover would leave his mouse stuck on one point (LIVE A).</summary>
    public static class CursorShim
    {
        static readonly CursorRules.ClipHistory history = new CursorRules.ClipHistory();
        public static void SetLockState(CursorLockMode wanted)
        {
            Cursor.lockState = (CursorLockMode)CursorRules.Mode((int)wanted, RunPilotState.Owner == InputOwner.Human, WindowKeeper.ByUser);
        }

        /// <summary>The person plays the lab game: a human owns input and he put the window in front himself.
        /// Application.isFocused can't answer the second part: it is true for a window that never had the
        /// foreground. Human is also the owner nobody set, so the owner alone says nothing.</summary>
        public static bool HePlays()
        {
            return RunPilotState.Owner == InputOwner.Human && WindowKeeper.ByUser;
        }

        /// <summary>Twice a second from the pump (main thread): while the game may not hold the cursor, a clip
        /// that is its own is freed, and Unity is told to stop asking for one.</summary>
        public static void Tick()
        {
            int[] freed = ReleaseStray(allowRelease: !HePlays());
            if (freed == null) return;
            Cursor.lockState = CursorLockMode.None;
            RunPilotState.Log?.LogWarning("RunPilot: freed the cursor from the game's own clip");
            Events.Emit("harness.cursor_released", w =>
            {
                w.Name("rect");
                w.BeginArray();
                foreach (int v in freed) w.Value((long)v);
                w.EndArray();
            });
        }

        /// <summary>Frees the cursor when its clip is this game's: the window's client area, or a point in it, at
        /// any of the places the window has been, newly seen in front. Background cleanup belongs to
        /// the watcher. Returns the clip it freed, or null. Win32 only, so any thread
        /// may call it; LabExit does from whichever thread ends the game. Never throws.</summary>
        public static int[] ReleaseStray(bool allowRelease = true)
        {
            lock (history)
            try
            {
                if (!Native.GetClipCursor(out var c))
                {
                    history.Observe(null, null, false, false);
                    return null;
                }
                var clip = new[] { c.Left, c.Top, c.Right, c.Bottom };
                int x = Native.GetSystemMetrics(Native.SM_XVIRTUALSCREEN), y = Native.GetSystemMetrics(Native.SM_YVIRTUALSCREEN);
                var full = new[] { x, y, x + Native.GetSystemMetrics(Native.SM_CXVIRTUALSCREEN), y + Native.GetSystemMetrics(Native.SM_CYVIRTUALSCREEN) };
                bool matches = Array.Exists(WindowKeeper.ClientRects(), client => CursorRules.ClipIsGames(clip, client, full));
                if (!history.Observe(clip, full, matches, WindowKeeper.OwnsForeground()) || !allowRelease)
                    return null;
                if (!WindowKeeper.OwnsForeground() || !Native.GetClipCursor(out var current) ||
                    c.Left != current.Left || c.Top != current.Top || c.Right != current.Right || c.Bottom != current.Bottom)
                    return null;
                return Native.ClipCursor(IntPtr.Zero) ? clip : null;
            }
            catch (Exception)
            {
                return null;
            }
        }
    }
}
