using System;
using System.Collections.Generic;
using Mono.Cecil;

namespace RunPilot.SelfTest
{
    /// <summary>rp selftest's throwing patcher (design section 14, item 2): BepInEx's preloader calls Patch on RoR2.dll
    /// and gets an exception. The case passes when the game then ends before any Facepunch.Steamworks log line, with
    /// nothing written. Never part of a profile outside that one selftest launch.</summary>
    public static class SelfTestPatcher
    {
        /// <summary>BepInEx's patcher scan wants exactly a public static IEnumerable&lt;string&gt; property.</summary>
        public static IEnumerable<string> TargetDLLs { get; } = new[] { "RoR2.dll" };

        public static void Patch(AssemblyDefinition asm)
        {
            throw new InvalidOperationException("RunPilot.SelfTest: this patcher throws on " + asm.Name.Name + " on purpose");
        }
    }
}
