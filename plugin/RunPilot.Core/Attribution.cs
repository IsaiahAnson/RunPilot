using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>Blames a log record or a blocked call on the plugin nearest the top of its stack.</summary>
    public static class Attribution
    {
        // The runtime, the modding frameworks and RunPilot itself are never blamed, even when they are plugins.
        // The game's and engine's namespaces (UnityEngine., RoR2., EntityStates., Rewired., Zio.) aren't skipped
        // here: mods put their own types there (EntityStates.<Mod>.*), so guidForType, keyed by full type name,
        // decides; it maps no vanilla type, so vanilla frames are passed over as frames no plugin owns.
        static readonly string[] Skipped =
        {
            "System.", "Mono.", "(wrapper",
            "BepInEx.", "HarmonyLib.", "MonoMod.", "On.", "IL.", "DMD<", "R2API.",
            "RunPilot.",
        };

        /// <summary>The GUID of the first frame, top first, that isn't skipped and that guidForType maps to a
        /// plugin. Frames no plugin owns (the game, game libraries such as HG.) are passed over. Null when none.</summary>
        public static string Pick(IEnumerable<string> frameTypes, Func<string, string> guidForType)
        {
            if (guidForType == null) throw new ArgumentNullException(nameof(guidForType));
            if (frameTypes == null) return null;
            foreach (var type in frameTypes)
            {
                if (string.IsNullOrEmpty(type) || IsSkipped(type)) continue;
                string guid = guidForType(type);
                if (!string.IsNullOrEmpty(guid)) return guid;
            }
            return null;
        }

        static bool IsSkipped(string type)
        {
            foreach (var prefix in Skipped)
                if (type.StartsWith(prefix, StringComparison.Ordinal)) return true;
            return false;
        }
    }
}
