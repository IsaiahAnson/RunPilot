using System;
using System.IO;
using System.Linq;
using System.Reflection;
using BepInEx.Logging;

namespace RunPilot.Adapter
{
    /// <summary>Discovers an optional game adapter (RunPilot.Adapter.*.dll) next to RunPilot.Unity.Host.dll using
    /// [assembly: RunPilotAdapter(gameId, typeof(T))]. Never calls Assembly.GetTypes().</summary>
    internal static class AdapterLoader
    {
        public static IGameAdapter Load(string gameId, string hostDllPath, ManualLogSource log)
        {
            string want = string.IsNullOrEmpty(gameId) ? "unknown" : gameId;
            if (!string.IsNullOrEmpty(hostDllPath))
            {
                string dir = Path.GetDirectoryName(hostDllPath);
                if (!string.IsNullOrEmpty(dir) && Directory.Exists(dir))
                {
                    foreach (string dll in Directory.EnumerateFiles(dir, "RunPilot.Adapter.*.dll", SearchOption.TopDirectoryOnly).OrderBy(p => p, StringComparer.OrdinalIgnoreCase))
                    {
                        var found = TryLoadAssembly(dll, want, log);
                        if (found != null) return found;
                    }
                }
            }

            // Also inspect any already-loaded RunPilot.Adapter.* assembly (e.g. loaded via Chainloader or test harness).
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                string name = asm.GetName().Name ?? "";
                if (!name.StartsWith("RunPilot.Adapter.", StringComparison.OrdinalIgnoreCase)) continue;
                var found = TryInspect(asm, want, log);
                if (found != null) return found;
            }

            return new NullGameAdapter(want);
        }

        static IGameAdapter TryLoadAssembly(string dllPath, string gameId, ManualLogSource log)
        {
            try
            {
                var asm = Assembly.LoadFrom(dllPath);
                return TryInspect(asm, gameId, log);
            }
            catch (Exception e)
            {
                log?.LogWarning("RunPilot: adapter " + Path.GetFileName(dllPath) + " failed to load: " + e.GetType().Name + ": " + e.Message);
                return null;
            }
        }

        static IGameAdapter TryInspect(Assembly asm, string gameId, ManualLogSource log)
        {
            try
            {
                var attrs = asm.GetCustomAttributes(typeof(RunPilotAdapterAttribute), false).OfType<RunPilotAdapterAttribute>();
                foreach (var attr in attrs)
                {
                    if (!string.Equals(attr.GameId, gameId, StringComparison.OrdinalIgnoreCase)) continue;
                    if (!typeof(IGameAdapter).IsAssignableFrom(attr.AdapterType))
                    {
                        log?.LogWarning("RunPilot: adapter type " + attr.AdapterType.FullName + " does not implement IGameAdapter");
                        continue;
                    }
                    var instance = (IGameAdapter)Activator.CreateInstance(attr.AdapterType);
                    log?.LogInfo("RunPilot: loaded adapter " + instance.GameId + " v" + instance.Version + " (tier " + instance.Tier + ")");
                    return instance;
                }
            }
            catch (Exception e)
            {
                log?.LogWarning("RunPilot: inspecting adapter " + asm.GetName().Name + " failed: " + e.GetType().Name + ": " + e.Message);
            }
            return null;
        }
    }
}
