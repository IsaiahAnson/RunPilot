using System;
using System.IO;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class AdapterFileTests
    {
        public static void Run()
        {
            string dir = Path.Combine(Path.GetTempPath(), "rp-adapter-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            try
            {
                T.Check("adapter_none_named", AdapterFile.Resolve(dir, "") == null && AdapterFile.Resolve(dir, null) == null);
                // A named adapter that isn't there stops the game; the host never runs a game without its checks.
                T.Check("adapter_named_missing_throws", T.Throws<FileNotFoundException>(() => AdapterFile.Resolve(dir, "RunPilot.Adapter.REPO.dll")));
                string path = Path.Combine(dir, "RunPilot.Adapter.REPO.dll");
                File.WriteAllBytes(path, new byte[] { 0x4d, 0x5a });
                T.Equal("adapter_named_found", path, AdapterFile.Resolve(dir, "RunPilot.Adapter.REPO.dll"));
                T.Check("adapter_bad_name_throws", T.Throws<FormatException>(() => AdapterFile.Resolve(dir, "..\\RunPilot.Adapter.REPO.dll")));
            }
            finally
            {
                Directory.Delete(dir, true);
            }
        }
    }
}
