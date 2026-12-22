using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace RunPilot.Core.Tests
{
    /// <summary>The R.E.P.O. adapter's lobby and single-player answers, read from its built DLL: they fail closed, and
    /// "lobby" means the multiplayer lobby menu, not the truck between levels that single player visits too.</summary>
    [Suite("core")]
    public static class RepoAdapterContractTests
    {
        public static void Run()
        {
            string pluginRoot = MembersTests.Meta("PluginSource");
            string dll = new[]
            {
                Path.Combine(pluginRoot, "out", "RunPilot.Adapter.REPO.dll"),
                Path.Combine(pluginRoot, "RunPilot.Adapter.REPO", "bin", "Release", "netstandard2.1", "RunPilot.Adapter.REPO.dll"),
            }.FirstOrDefault(File.Exists);
            string repoManaged = MembersTests.Meta("RepoManaged");
            if (dll == null)
            {
                // tools/build.ps1 builds the adapter only where R.E.P.O. is installed; there it must exist.
                if (!string.IsNullOrEmpty(repoManaged) && Directory.Exists(repoManaged)) T.Check("repo_adapter_built", false);
                else T.Note("repo_adapter_built", "R.E.P.O. isn't installed, so its adapter wasn't built or checked");
                return;
            }
            using (var asm = AssemblyDefinition.ReadAssembly(dll))
            {
                var type = asm.MainModule.GetType("RunPilot.Adapter.REPO.RepoAdapter");
                MethodDefinition Method(string name) => type.Methods.First(m => m.Name == name && m.Parameters.Count == 0);
                bool Calls(MethodDefinition m, string declaring, string name) => m.Body.Instructions.Any(i =>
                    i.Operand is MethodReference r && r.DeclaringType.Name == declaring && r.Name == name);
                // What a catch block returns: the int constants loaded between its start and its end.
                int[] CatchReturns(MethodDefinition m) => m.Body.ExceptionHandlers
                    .Where(h => h.HandlerType == ExceptionHandlerType.Catch)
                    .SelectMany(h => m.Body.Instructions.SkipWhile(i => i != h.HandlerStart).TakeWhile(i => i != h.HandlerEnd))
                    .Where(i => i.OpCode == OpCodes.Ldc_I4_0 || i.OpCode == OpCodes.Ldc_I4_1)
                    .Select(i => i.OpCode == OpCodes.Ldc_I4_1 ? 1 : 0).ToArray();

                var lobby = Method("IsInLobby");
                var single = Method("IsSinglePlayer");
                T.Check("repo_adapter_lobby_is_lobby_menu", Calls(lobby, "SemiFunc", "RunIsLobbyMenu") && !Calls(lobby, "SemiFunc", "RunIsLobby"));
                T.Check("repo_adapter_lobby_sees_photon_lobby", Calls(lobby, "PhotonNetwork", "get_InLobby"));
                T.Check("repo_adapter_lobby_fails_closed", CatchReturns(lobby).SequenceEqual(new[] { 1 }), string.Join(",", CatchReturns(lobby)));
                T.Check("repo_adapter_single_fails_closed", CatchReturns(single).SequenceEqual(new[] { 0 }), string.Join(",", CatchReturns(single)));
            }
        }
    }
}
