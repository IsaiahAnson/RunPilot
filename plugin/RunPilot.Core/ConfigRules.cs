using System;
using System.Collections.Generic;
using System.IO;

namespace RunPilot.Core
{
    /// <summary>config.get and config.set's limits (PROTOCOL section 4): a file must be a .cfg inside the lab
    /// profile's BepInEx\config folder, and a GUID must be a loaded plugin. The plugin resolves reparse points
    /// first and checks the final paths here, so a link inside the folder can't point out of it.</summary>
    public static class ConfigRules
    {
        /// <summary>The file's full path, or InvalidRequest when it isn't a .cfg file inside configDir.</summary>
        public static string File(string configDir, string file)
        {
            const string want = "a .cfg file inside this lab profile's BepInEx\\config folder";
            if (string.IsNullOrWhiteSpace(file) || string.IsNullOrWhiteSpace(configDir)) throw ArgReader.Invalid("file", want);
            string dir, full;
            try
            {
                dir = Path.GetFullPath(configDir).TrimEnd('\\', '/');
                full = Path.GetFullPath(Path.IsPathRooted(file) ? file : Path.Combine(dir, file));
            }
            catch (Exception e) when (e is ArgumentException || e is NotSupportedException || e is PathTooLongException)
            {
                throw ArgReader.Invalid("file", want, "not a path");
            }
            if (!full.StartsWith(dir + "\\", StringComparison.OrdinalIgnoreCase) && !full.StartsWith(dir + "/", StringComparison.OrdinalIgnoreCase))
                throw ArgReader.Invalid("file", want, "outside the config folder");
            if (!full.EndsWith(".cfg", StringComparison.OrdinalIgnoreCase)) throw ArgReader.Invalid("file", want, "not a .cfg file");
            return full;
        }

        /// <summary>The GUID, or InvalidRequest when no loaded plugin has it (compared by loaded's own comparer).</summary>
        public static string Guid(string guid, ICollection<string> loaded)
        {
            if (string.IsNullOrWhiteSpace(guid) || loaded == null || !loaded.Contains(guid))
                throw ArgReader.Invalid("guid", "the GUID of a loaded plugin");
            return guid;
        }
    }
}
