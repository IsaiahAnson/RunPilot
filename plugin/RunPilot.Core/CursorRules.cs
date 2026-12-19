namespace RunPilot.Core
{
    /// <summary>The cursor layer's decision: the game may lock or confine the cursor only while a human owns input
    /// and he put the game's window in front himself (FocusTracker.ByUser), so a lab run never traps his mouse.</summary>
    public static class CursorRules
    {
        public sealed class ClipHistory
        {
            int[] previous;
            bool eligible;

            // Only the watcher can trace background clips back through startup. The
            // plugin can help with a new clip observed while the game is in front.
            public bool Observe(int[] clip, int[] full, bool matches, bool inFront)
            {
                if (!IsRect(clip) || !IsRect(full)) { previous = null; eligible = false; return false; }
                if (previous == null || !Same(previous, clip))
                {
                    eligible = previous != null;
                    previous = (int[])clip.Clone();
                }
                eligible &= matches && inFront && !Same(clip, full);
                return eligible;
            }
        }

        /// <summary>The lock mode to apply (0 None, 1 Locked, 2 Confined): wanted when ownerHuman and focused, else 0.
        /// focused: the game is in front by the person's own doing.</summary>
        public static int Mode(int wanted, bool ownerHuman, bool focused)
        {
            return ownerHuman && focused ? wanted : 0;
        }

        /// <summary>True when the cursor clip is one the game's window set: its client rect (as Windows clamps it
        /// to the screen) for Confined, or a single point inside or on the edge of it for Locked. A free cursor, a
        /// smaller rect and another window's rect are not the game's. Rects are left, top, right, bottom.</summary>
        public static bool ClipIsGames(int[] clip, int[] client, int[] full)
        {
            if (!IsRect(clip) || !IsRect(client) || !IsRect(full) || Same(clip, full)) return false;
            if (clip[0] == clip[2] && clip[1] == clip[3])
                return clip[0] >= client[0] && clip[0] <= client[2] && clip[1] >= client[1] && clip[1] <= client[3];
            var clamped = new[]
            {
                System.Math.Max(client[0], full[0]), System.Math.Max(client[1], full[1]),
                System.Math.Min(client[2], full[2]), System.Math.Min(client[3], full[3]),
            };
            return Same(clip, clamped);
        }

        static bool IsRect(int[] r)
        {
            return r != null && r.Length == 4 && r[2] >= r[0] && r[3] >= r[1];
        }

        static bool Same(int[] a, int[] b)
        {
            return a[0] == b[0] && a[1] == b[1] && a[2] == b[2] && a[3] == b[3];
        }
    }
}
