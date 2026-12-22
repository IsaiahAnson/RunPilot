using System;
using System.IO;
using System.Linq;
using Mono.Cecil;

namespace RunPilot.Core.Tests
{
    /// <summary>Verifies that the universal unity-bepinex5 connector (RunPilot.Unity.Host) stays 100% decoupled
    /// from Risk of Rain 2 and any game-specific DLLs, both in its project file and in its compiled assembly.</summary>
    [Suite("core")]
    public static class HostContractTests
    {
        static readonly string[] ForbiddenRefs =
        {
            "RoR2", "Facepunch.Steamworks", "Rewired_Core", "Zio",
            "HGCSharpUtils", "HGUnityUtils", "KinematicCharacterController",
            "LegacyResourcesAPI", "Assembly-CSharp"
        };

        public static void Run()
        {
            string pluginRoot = MembersTests.Meta("PluginSource");
            string csproj = Path.Combine(pluginRoot, "RunPilot.Unity.Host", "RunPilot.Unity.Host.csproj");
            T.Check("host_csproj_exists", File.Exists(csproj));
            string text = File.ReadAllText(csproj);
            foreach (var bad in ForbiddenRefs)
                T.Check("host_csproj_no_" + bad, !text.Contains(bad), "csproj mentions " + bad);

            // Inspect compiled RunPilot.Unity.Host.dll if built into plugin/out or bin/Release.
            string[] candidates =
            {
                Path.Combine(pluginRoot, "RunPilot.Unity.Host", "bin", "Release", "netstandard2.1", "RunPilot.Unity.Host.dll"),
                Path.Combine(pluginRoot, "out", "RunPilot.Unity.Host.dll"),
            };
            string dll = candidates.FirstOrDefault(File.Exists);
            if (dll == null)
            {
                // Where the game's and BepInEx's DLLs are, the host can be built, so there it must exist: these rows were
                // left out without a word in a checkout that hadn't built it.
                const string why = "RunPilot.Unity.Host.dll isn't built, so its contract wasn't checked; tools/run_tests.ps1 builds it";
                if (Directory.Exists(MembersTests.Meta("Managed")) && Directory.Exists(MembersTests.Meta("BepInExCore")))
                    T.Check("host_built", false, why);
                else T.Note("host_built", why);
                return;
            }
            using (var asm = AssemblyDefinition.ReadAssembly(dll))
            {
                var refs = asm.MainModule.AssemblyReferences.Select(r => r.Name).ToArray();
                var leaks = refs.Where(r => ForbiddenRefs.Any(f => string.Equals(f, r, StringComparison.OrdinalIgnoreCase))).ToArray();
                T.Check("host_dll_zero_game_refs", leaks.Length == 0, "leaked refs: " + string.Join(", ", leaks));
                T.Check("host_dll_has_plugin", asm.MainModule.GetType("RunPilot.Plugin") != null);
                T.Check("host_dll_has_adapter_iface", asm.MainModule.GetType("RunPilot.Adapter.IGameAdapter") != null);
                T.Check("host_dll_has_adapter_attr", asm.MainModule.GetType("RunPilot.Adapter.RunPilotAdapterAttribute") != null);
                T.Check("host_dll_has_legacy_input", asm.MainModule.GetType("RunPilot.Input.LegacyInputBackend") != null);

                var calls = asm.MainModule.GetTypes().SelectMany(t => t.Methods).Where(m => m.HasBody)
                    .SelectMany(m => m.Body.Instructions.Select(i => new { Caller = m, Callee = i.Operand as MethodReference }))
                    .Where(c => c.Callee != null).ToArray();
                bool Calls(string type, string name) => calls.Any(c => c.Callee.DeclaringType.FullName == type && c.Callee.Name == name);
                // The host's lobby check uses the rule that ends a multiplayer session (before, it passed no client).
                T.Check("host_lobby_check_uses_host_rule", Calls("RunPilot.Core.LobbyRules", "HostShouldExit")
                    && !Calls("RunPilot.Core.LobbyRules", "ShouldExit"));
                var pump = asm.MainModule.GetType("RunPilot.Pump");
                var update = pump.Methods.Single(m => m.Name == "Update");
                var steps = update.Body.Instructions.Select(i => i.Operand).OfType<MethodReference>().ToArray();
                int safety = Array.FindIndex(steps, m => m.DeclaringType.FullName == "RunPilot.Core.HostWatchdog" && m.Name == "AllowsFrame");
                int frame = Array.FindIndex(steps, m => m.DeclaringType == pump && m.Name == "Frame");
                T.Check("host_safety_precedes_fallible_frame", safety >= 0 && safety < frame);
                T.Check("host_unsafe_update_exits", steps.Any(m => m.DeclaringType.FullName == "RunPilot.LabExit" && m.Name == "Now"));
                // The adapter comes only from the file the session names, never from whatever is loaded.
                // A named adapter that can't be loaded ends the run: nothing in the loader catches and goes on without it.
                var loader = asm.MainModule.GetTypes().FirstOrDefault(t => t.Name == "AdapterLoader");
                T.Check("host_adapter_load_fails_loudly", loader != null
                    && loader.Methods.All(m => !m.HasBody || m.Body.ExceptionHandlers.All(h =>
                        h.HandlerType == Mono.Cecil.Cil.ExceptionHandlerType.Finally)));
                T.Check("host_adapter_from_named_file", Calls("RunPilot.Core.AdapterFile", "Resolve")
                    && !calls.Any(c => c.Caller.DeclaringType.Name == "AdapterLoader" && c.Callee.Name == "GetAssemblies"));
            }

            // Inspect compiled RunPilot.Adapter.REPO.dll if built: must carry [RunPilotAdapter("repo", ...)].
            string repoAdapterDll = new[]
            {
                Path.Combine(pluginRoot, "RunPilot.Adapter.REPO", "bin", "Release", "netstandard2.1", "RunPilot.Adapter.REPO.dll"),
                Path.Combine(pluginRoot, "out", "RunPilot.Adapter.REPO.dll"),
            }.FirstOrDefault(File.Exists);
            if (repoAdapterDll != null)
            {
                using (var asm = AssemblyDefinition.ReadAssembly(repoAdapterDll))
                {
                    var attr = asm.CustomAttributes.FirstOrDefault(a => a.AttributeType.FullName == "RunPilot.Adapter.RunPilotAdapterAttribute");
                    T.Check("repo_adapter_has_attr", attr != null && attr.ConstructorArguments.Count == 2
                        && (string)attr.ConstructorArguments[0].Value == "repo");
                    T.Check("repo_adapter_has_type", asm.MainModule.GetType("RunPilot.Adapter.REPO.RepoAdapter") != null);
                }
            }
        }
    }
}
