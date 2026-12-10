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

        /// <summary>The declaring type of each frame in a stack, top first, as reflection names it (Ns.Outer+Inner,
        /// Ns.Gen`1). Unity writes "Ns.Type:Method (args)" and Mono "at Ns.Type.Method (args) [0x..] in &lt;mvid&gt;:0";
        /// a "(wrapper ...)" frame yields its "(wrapper ...)" prefix, which Pick skips. Lines without a call are skipped.</summary>
        public static IEnumerable<string> FrameTypes(string stack)
        {
            if (string.IsNullOrEmpty(stack)) yield break;
            foreach (var raw in stack.Split('\n'))
            {
                string line = raw.Trim();
                if (line.StartsWith("at ", StringComparison.Ordinal)) line = line.Substring(3).TrimStart();
                if (line.StartsWith("(wrapper", StringComparison.Ordinal))
                {
                    int close = line.IndexOf(')');
                    if (close > 0) yield return line.Substring(0, close + 1);
                    continue;
                }
                int paren = line.IndexOf('(');
                if (paren <= 0) continue;
                string head = line.Substring(0, paren).Trim();
                head = StripGenericArgs(head);
                int colon = head.IndexOf(':');
                string type = colon > 0 ? head.Substring(0, colon) : head.LastIndexOf('.') > 0 ? head.Substring(0, head.LastIndexOf('.')) : null;
                if (!string.IsNullOrEmpty(type)) yield return type;
            }
        }

        /// <summary>Drops "[T]"-style generic arguments, keeping the `N arity reflection uses.</summary>
        static string StripGenericArgs(string s)
        {
            int open = s.IndexOf('[');
            if (open < 0) return s;
            var sb = new System.Text.StringBuilder(s.Length);
            int depth = 0;
            foreach (char c in s)
            {
                if (c == '[') { depth++; continue; }
                if (c == ']') { if (depth > 0) depth--; continue; }
                if (depth == 0) sb.Append(c);
            }
            return sb.ToString();
        }

        static bool IsSkipped(string type)
        {
            foreach (var prefix in Skipped)
                if (type.StartsWith(prefix, StringComparison.Ordinal)) return true;
            return false;
        }
    }
}
