namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class StateScanTests
    {
        public static void Run()
        {
            var refs = new[] { "RoR2", "UnityEngine" };
            T.Check("scan_root", StateScan.ShouldScan("RoR2", true, new string[0], "RoR2"));
            T.Check("scan_mod_that_references_root", StateScan.ShouldScan("SomeMod", false, refs, "RoR2"));
            T.Check("skip_no_reference", !StateScan.ShouldScan("Newtonsoft.Json", false, new[] { "mscorlib" }, "RoR2"));
            T.Check("skip_mmhook", !StateScan.ShouldScan("MMHOOK_RoR2", false, refs, "RoR2"));
            T.Check("skip_mmhook_any_case", !StateScan.ShouldScan("mmhook_Assembly-CSharp", false, refs, "RoR2"));
            T.Check("skip_null_refs", !StateScan.ShouldScan("Odd", false, null, "RoR2"));
        }
    }
}
