using System;
using System.IO;
using System.Linq;
using System.Reflection;
using BepInEx.Logging;
using RunPilot.Core;

namespace RunPilot.Adapter
{
    /// <summary>Loads the game adapter the session names (RunPilot.Adapter.*.dll next to RunPilot.Unity.Host.dll),
    /// found through [assembly: RunPilotAdapter(gameId, typeof(T))]. Never calls Assembly.GetTypes(). Any other
    /// RunPilot.Adapter assembly, in the folder or already loaded, is never used.</summary>
    internal static class AdapterLoader
    {
        /// <summary>The named adapter, or NullGameAdapter when the session names none. A named adapter that is
        /// missing, fails to load or doesn't declare this game throws, and arming then ends the game.</summary>
        public static IGameAdapter Load(string gameId, string adapterFile, string hostDllPath, ManualLogSource log)
        {
            string want = string.IsNullOrEmpty(gameId) ? "unknown" : gameId;
            string path = AdapterFile.Resolve(Path.GetDirectoryName(hostDllPath) ?? "", adapterFile);
            if (path == null) return new NullGameAdapter(want);

            var asm = Assembly.LoadFrom(path);
            var attrs = asm.GetCustomAttributes(typeof(RunPilotAdapterAttribute), false).OfType<RunPilotAdapterAttribute>();
            foreach (var attr in attrs)
            {
                if (!string.Equals(attr.GameId, want, StringComparison.OrdinalIgnoreCase)) continue;
                if (!typeof(IGameAdapter).IsAssignableFrom(attr.AdapterType))
                    throw new InvalidOperationException("adapter type " + attr.AdapterType.FullName + " does not implement IGameAdapter");
                var instance = (IGameAdapter)Activator.CreateInstance(attr.AdapterType);
                log?.LogInfo("RunPilot: loaded adapter " + instance.GameId + " v" + instance.Version + " (tier " + instance.Tier + ")");
                return instance;
            }
            throw new InvalidOperationException("adapter " + adapterFile + " declares no adapter for " + want);
        }
    }
}
