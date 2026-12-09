using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;

namespace RunPilot.Core
{
    /// <summary>Groups log lines that differ only in numbers, ids and code offsets. The signature is FNV-1a 32 over
    /// the UTF-8 bytes of "level|source|normalized first line|top frames", as 8 lowercase hex chars.</summary>
    public static class LogSignature
    {
        const int LineCap = 200;
        static readonly char[] LineBreaks = { '\r', '\n' };

        static readonly Regex Guid = new Regex(
            "[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}", RegexOptions.CultureInvariant);
        static readonly Regex Hex = new Regex("0[xX][0-9A-Fa-f]+", RegexOptions.CultureInvariant);
        static readonly Regex Number = new Regex("[0-9]+(?:\\.[0-9]+)?", RegexOptions.CultureInvariant);
        static readonly Regex Space = new Regex("\\s+", RegexOptions.CultureInvariant);

        // Frame locations that change between builds or launches. Unity writes "(at <mvid>:IL_0075)" or
        // "(at path:line)", Mono writes "[0x00075] in <mvid>:0", and MonoMod's hook frames carry ids such as
        // "DMD<>?-1595125824", which change every launch.
        static readonly Regex UnityLocation = new Regex("\\s*\\(at [^)]*\\)", RegexOptions.CultureInvariant);
        static readonly Regex MonoLocation = new Regex("\\s*\\bin <[^>]*>:[0-9]+", RegexOptions.CultureInvariant);
        static readonly Regex IlOffset = new Regex("\\s*\\[0x[0-9A-Fa-f]+\\]", RegexOptions.CultureInvariant);
        static readonly Regex IlLabel = new Regex("\\s*\\bIL_[0-9A-Fa-f]+", RegexOptions.CultureInvariant);
        static readonly Regex UnknownFile = new Regex("\\s*<filename unknown>:[0-9]+", RegexOptions.CultureInvariant);
        static readonly Regex HookId = new Regex("\\?-?[0-9]+", RegexOptions.CultureInvariant);

        /// <summary>GUIDs, 0x hex and numbers become #, whitespace runs become one space, and the result is
        /// trimmed and capped at 200 chars.</summary>
        public static string NormalizeLine(string line)
        {
            if (string.IsNullOrEmpty(line)) return "";
            string s = Guid.Replace(line, "#");
            s = Hex.Replace(s, "#");
            s = Number.Replace(s, "#");
            s = Space.Replace(s, " ").Trim();
            return s.Length > LineCap ? s.Substring(0, LineCap) : s;
        }

        /// <summary>The first n frames of a stack, one per line, without "at ", locations, IL offsets or hook ids.
        /// Blank lines and BepInEx's "Stack trace:" heading are skipped.</summary>
        public static string TopFrames(string stack, int n = 3)
        {
            if (string.IsNullOrEmpty(stack) || n <= 0) return "";
            var frames = new List<string>(n);
            foreach (var raw in stack.Split('\n'))
            {
                string line = raw.Trim();
                if (line.Length == 0 || string.Equals(line, "Stack trace:", StringComparison.OrdinalIgnoreCase)) continue;
                if (line.StartsWith("at ", StringComparison.Ordinal)) line = line.Substring(3);
                line = UnityLocation.Replace(line, "");
                line = MonoLocation.Replace(line, "");
                line = IlOffset.Replace(line, "");
                line = IlLabel.Replace(line, "");
                line = UnknownFile.Replace(line, "");
                line = HookId.Replace(line, "?#");
                line = Space.Replace(line, " ").Trim();
                if (line.Length == 0) continue;
                frames.Add(line);
                if (frames.Count == n) break;
            }
            return string.Join("\n", frames);
        }

        /// <summary>The signature of one record: its level, source, first text line and top 3 frames.</summary>
        public static string Compute(string level, string source, string text, string stack)
        {
            string firstLine = text ?? "";
            int end = firstLine.IndexOfAny(LineBreaks);
            if (end >= 0) firstLine = firstLine.Substring(0, end);
            string payload = (level ?? "") + "|" + (source ?? "") + "|" + NormalizeLine(firstLine) + "|" + TopFrames(stack);
            uint hash = 2166136261;
            foreach (byte b in Encoding.UTF8.GetBytes(payload))
            {
                hash ^= b;
                hash = unchecked(hash * 16777619);
            }
            return hash.ToString("x8", CultureInfo.InvariantCulture);
        }
    }
}
