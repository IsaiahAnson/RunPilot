using System;
using System.Collections.Generic;
using System.IO;
using Mono.Cecil;

namespace RunPilot.SelfTest
{
    /// <summary>Throw on a guarded assembly of the selected game. Only the fail-dead self-test installs this
    /// patcher and the name of its target together in the lab profile.</summary>
    public static class SelfTestPatcher
    {
        /// <summary>BepInEx's patcher scan wants exactly a public static IEnumerable&lt;string&gt; property.</summary>
        public static IEnumerable<string> TargetDLLs
        {
            get
            {
                var folder = Path.GetDirectoryName(typeof(SelfTestPatcher).Assembly.Location);
                yield return File.ReadAllText(Path.Combine(folder, "target.txt")).Trim();
            }
        }

        public static void Patch(AssemblyDefinition asm)
        {
            throw new InvalidOperationException("RunPilot.SelfTest: this patcher throws on " + asm.Name.Name + " on purpose");
        }
    }
}
