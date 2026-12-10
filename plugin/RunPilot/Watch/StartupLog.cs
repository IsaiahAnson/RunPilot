using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using BepInEx.Logging;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The startup read-back (PROTOCOL section 6): the lines BepInEx wrote to LogOutput.log before RunPilot
    /// loaded, flagged startup. BepInEx's disk log flushes on a 2 s timer, so Collect flushes it first and reads
    /// again until RunPilot's own "Loading [RunPilot" line is on disk.</summary>
    internal static class StartupLog
    {
        const int Tries = 40, PauseMs = 250;

        /// <summary>The entries before RunPilot's line, read with FileShare.ReadWrite so BepInEx keeps writing.</summary>
        public static List<LogRecord> Read(string logOutputPath)
        {
            return LogLines.ParseStartup(ReadShared(logOutputPath));
        }

        /// <summary>Flushes the disk log and reads it, for up to 10 s while RunPilot's line is missing; empty when
        /// BepInEx has no disk log.</summary>
        public static List<LogRecord> Collect()
        {
            var disk = Logger.Listeners.OfType<DiskLogListener>().FirstOrDefault();
            string path = disk?.FileFullPath;
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) return new List<LogRecord>();
            string text = "";
            for (int i = 0; i < Tries; i++)
            {
                try { disk.LogWriter?.Flush(); } catch (Exception) { }
                text = ReadShared(path);
                if (text.Contains(LogLines.RunPilotLoadingPrefix)) break;
                Thread.Sleep(PauseMs);
            }
            return LogLines.ParseStartup(text);
        }

        static string ReadShared(string path)
        {
            using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var reader = new StreamReader(fs, new UTF8Encoding(false)))
                return reader.ReadToEnd();
        }
    }
}
