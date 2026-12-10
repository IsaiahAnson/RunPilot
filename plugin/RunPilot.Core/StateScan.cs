using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>Which loaded assemblies can hold an entity state type. A type can only derive from the root type in
    /// the assembly that defines it or in one that references that assembly, so the rest are never listed; listing
    /// every type of every assembly froze the game for about 27 s on a large mod profile.</summary>
    public static class StateScan
    {
        public static bool ShouldScan(string assemblyName, bool isRootAssembly, IEnumerable<string> referencedNames, string rootName)
        {
            if (isRootAssembly) return true;
            if (assemblyName != null && assemblyName.StartsWith("MMHOOK_", StringComparison.OrdinalIgnoreCase)) return false;
            if (referencedNames == null || rootName == null) return false;
            foreach (var name in referencedNames)
                if (string.Equals(name, rootName, StringComparison.Ordinal)) return true;
            return false;
        }
    }
}
