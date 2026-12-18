using System;
using System.IO;

namespace RunPilot.Core
{
    /// <summary>The one adapter a lab run may load: the file its session names, next to the Unity host.</summary>
    public static class AdapterFile
    {
        /// <summary>The adapter's path, or null when the session names none. A name that isn't a plain adapter file
        /// name throws FormatException, and a named file that isn't there throws FileNotFoundException, so the host
        /// stops the game instead of running it without the game's checks.</summary>
        public static string Resolve(string hostDir, string named)
        {
            if (string.IsNullOrEmpty(named)) return null;
            if (!SessionFile.IsAdapterName(named))
                throw new FormatException("adapter '" + named + "' isn't a RunPilot.Adapter.<name>.dll file name");
            string path = Path.Combine(hostDir, named);
            if (!File.Exists(path))
                throw new FileNotFoundException("the session names adapter " + named + ", and it isn't next to the host");
            return path;
        }
    }
}
