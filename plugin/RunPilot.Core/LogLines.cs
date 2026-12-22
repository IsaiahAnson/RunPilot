using System;
using System.Globalization;
using System.Collections.Generic;
using System.Text;
using System.Text.RegularExpressions;

namespace RunPilot.Core
{
    /// <summary>How one log entry becomes a LogRecord (PROTOCOL section 6): its first line is the text, the rest is
    /// the stack. Unity's logMessageReceivedThreaded and BepInEx's listeners call FromUnity and FromBepInEx; the
    /// startup read-back of LogOutput.log calls ParseStartup. Pure, so the core suite tests them.</summary>
    public static class LogLines
    {
        public const int TextCap = 2000, StackCap = 4000;
        public const string UnitySource = "Unity Log";

        /// <summary>The chainloader's line for RunPilot itself; the startup read-back stops there.</summary>
        public const string RunPilotLoadingPrefix = "Loading [RunPilot ";

        static readonly string[] Levels = { "fatal", "error", "warning", "message", "info", "debug" };

        // "[Warning:  HarmonyX] text": BepInEx pads the level to 7 and the source to 10 characters. A logging mod can put
        // the time in front: "[06:39:31.5312345] [Warning:  HarmonyX] text".
        static readonly Regex Header = new Regex("^(?:\\[\\d[\\d:., TZ+/-]*\\] *)?\\[(Fatal|Error|Warning|Message|Info|Debug) *: *(.*?)\\] ?(.*)$",
            RegexOptions.CultureInvariant);

        /// <summary>RunPilot's own line for log lines it lost. LogStore.Add takes the same count with it.</summary>
        public static LogRecord Lost(long n)
        {
            return Make("warning", "RunPilot", "RunPilot lost " + n.ToString(CultureInfo.InvariantCulture) + (n == 1 ? " log line " : " log lines ")
                + "here: the game logged faster than they could be read, or one couldn't be read", null, false);
        }

        /// <summary>A Unity log message. unityLogType is UnityEngine.LogType's value: Error 0, Assert 1, Warning 2,
        /// Log 3, Exception 4. The condition's first line is the text; its other lines and stackTrace are the stack.</summary>
        public static LogRecord FromUnity(string condition, string stackTrace, int unityLogType)
        {
            string level;
            switch (unityLogType)
            {
                case 0: case 1: case 4: level = "error"; break;
                case 2: level = "warning"; break;
                default: level = "info"; break;
            }
            Split(condition, out string text, out string rest);
            return Make(level, UnitySource, text, Join(rest, Clean(stackTrace)), unityLogType == 4);
        }

        /// <summary>A BepInEx log event. level is BepInEx's LogLevel as text ("Error", or flags such as
        /// "Error, Warning", which read as the most severe); the message splits at its first newline.</summary>
        public static LogRecord FromBepInEx(string level, string source, string message)
        {
            Split(message, out string text, out string rest);
            return Make(Level(level), source, text, rest, false);
        }

        /// <summary>The entries of a BepInEx disk log (LogOutput.log) before RunPilot's own "Loading [RunPilot"
        /// line, each flagged Startup. A line without a header belongs to the entry above it (its stack); lines
        /// before the first header are skipped.</summary>
        public static List<LogRecord> ParseStartup(string log)
        {
            var records = new List<LogRecord>();
            if (string.IsNullOrEmpty(log)) return records;
            string level = null, source = null, text = null;
            var stack = new StringBuilder();
            foreach (var raw in log.Split('\n'))
            {
                string line = raw.EndsWith("\r", StringComparison.Ordinal) ? raw.Substring(0, raw.Length - 1) : raw;
                var m = Header.Match(line);
                if (m.Success)
                {
                    if (level != null) records.Add(Startup(level, source, text, stack));
                    level = m.Groups[1].Value.ToLowerInvariant();
                    source = m.Groups[2].Value.Trim();
                    text = m.Groups[3].Value;
                    stack.Clear();
                    if (source == "BepInEx" && text.StartsWith(RunPilotLoadingPrefix, StringComparison.Ordinal))
                        return records;
                }
                else if (level != null)
                {
                    if (stack.Length > 0) stack.Append('\n');
                    stack.Append(line);
                }
            }
            if (level != null) records.Add(Startup(level, source, text, stack));
            return records;
        }

        static LogRecord Startup(string level, string source, string text, StringBuilder stack)
        {
            var r = Make(level, source, text, Clean(stack.ToString()), false);
            r.Startup = true;
            return r;
        }

        /// <summary>A record with the caps applied; Seq, T, Frame, Plugin and Sig are the caller's.</summary>
        public static LogRecord Make(string level, string source, string text, string stack, bool exception)
        {
            return new LogRecord
            {
                Level = level,
                Source = source,
                Text = Cap(text ?? "", TextCap),
                Stack = string.IsNullOrEmpty(stack) ? null : Cap(stack, StackCap),
                Exception = exception,
                Repeat = 1,
            };
        }

        static string Level(string bepinex)
        {
            if (string.IsNullOrEmpty(bepinex)) return "info";
            string lower = bepinex.ToLowerInvariant();
            foreach (var l in Levels)
                foreach (var part in lower.Split(','))
                    if (part.Trim() == l) return l;
            return "info";
        }

        static void Split(string message, out string text, out string rest)
        {
            message = (message ?? "").Replace("\r\n", "\n");
            int nl = message.IndexOf('\n');
            if (nl < 0) { text = message; rest = null; return; }
            text = message.Substring(0, nl);
            rest = Clean(message.Substring(nl + 1));
        }

        /// <summary>CRLF to LF, trailing blank lines dropped; null when nothing is left.</summary>
        static string Clean(string s)
        {
            if (string.IsNullOrEmpty(s)) return null;
            s = s.Replace("\r\n", "\n").TrimEnd('\n', '\r', ' ');
            return s.Length == 0 ? null : s;
        }

        static string Join(string a, string b)
        {
            if (a == null) return b;
            if (b == null) return a;
            return a + "\n" + b;
        }

        static string Cap(string s, int cap) { return s.Length <= cap ? s : s.Substring(0, cap); }
    }
}
