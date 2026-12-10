using System;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using BepInEx.Logging;
using RunPilot.Core;

namespace RunPilot.Guard
{
    /// <summary>Ends the game at once with TerminateProcess (no managed shutdown, so nothing gets a chance to save),
    /// after writing why. The run folder gets exit.json once the session claim passed; before that the lab profile
    /// gets runpilot-guard-exit.json, and only when it carries runpilot.profile.json.</summary>
    public static class Kill
    {
        /// <summary>Set by Initialize once guard.json was claimed. Before that, a kill must not write into a run
        /// folder: a reused session's folder belongs to the game that used it first.</summary>
        internal static string RunDir;

        /// <summary>The lab profile the session check worked out, or null.</summary>
        internal static string ProfileDir;

        /// <summary>The log source Initialize created; a bare new ManualLogSource reaches no listener.</summary>
        internal static ManualLogSource Log;

        static readonly object Gate = new object();

        public static void Now(string what)
        {
            // One writer at a time; a second caller waits here until the process is gone.
            lock (Gate)
            {
                try { WriteExit(what); } catch (Exception) { }
                try { Log?.LogFatal("RunPilot guard ended the game: " + what); } catch (Exception) { }
                try { foreach (var listener in Logger.Listeners.OfType<DiskLogListener>()) listener.LogWriter?.Flush(); } catch (Exception) { }
                Native.TerminateProcess(Native.GetCurrentProcess(), 1);
                Environment.FailFast("RunPilot guard: " + what);
            }
        }

        /// <summary>Where the exit file goes: the run folder's exit.json, else the marked lab profile's
        /// runpilot-guard-exit.json, else null (write nothing).</summary>
        public static string ExitPath(string runDir, string profileDir, Func<string, bool> fileExists)
        {
            if (!string.IsNullOrEmpty(runDir)) return Path.Combine(runDir, "exit.json");
            if (!string.IsNullOrEmpty(profileDir) && fileExists(Path.Combine(profileDir, "runpilot.profile.json")))
                return Path.Combine(profileDir, "runpilot-guard-exit.json");
            return null;
        }

        /// <summary>PROTOCOL section 1's exit.json for a guard kill.</summary>
        public static string ExitJson(string what, DateTime utc)
        {
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("reason"); w.Value("guard:" + what);
            w.Name("code"); w.Value(1L);
            w.Name("frame"); w.Value(-1L);
            w.Name("utc"); w.Value(utc.ToUniversalTime().ToString("yyyy-MM-dd'T'HH:mm:ss.fff'Z'", CultureInfo.InvariantCulture));
            w.EndObject();
            return w.ToString();
        }

        static void WriteExit(string what)
        {
            string runDir = RunDir ?? AppDomain.CurrentDomain.GetData("RunPilot.RunDir") as string;
            string path = ExitPath(runDir, ProfileDir, File.Exists);
            if (path == null) return;
            byte[] bytes = new UTF8Encoding(false).GetBytes(ExitJson(what, DateTime.UtcNow));
            using (var fs = new FileStream(path, FileMode.Create, FileAccess.Write, FileShare.Read))
            {
                fs.Write(bytes, 0, bytes.Length);
                fs.Flush(true);
            }
        }
    }

    /// <summary>Every Win32 call the guard makes. Initialize prelinks them all, so a kill never JITs a marshaller.</summary>
    internal static class Native
    {
        internal const uint MemCommit = 0x1000, MemReserve = 0x2000, PageReadWrite = 0x04, PageExecuteReadWrite = 0x40;

        [DllImport("kernel32.dll")]
        internal static extern IntPtr GetCurrentProcess();

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool TerminateProcess(IntPtr process, uint exitCode);

        [DllImport("kernel32.dll")]
        internal static extern uint GetCurrentProcessId();

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool GetProcessTimes(IntPtr process, out long creation, out long exit, out long kernel, out long user);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        internal static extern IntPtr GetModuleHandleW(string name);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        internal static extern uint GetModuleFileNameW(IntPtr module, StringBuilder name, uint size);

        [DllImport("kernel32.dll", CharSet = CharSet.Ansi, ExactSpelling = true, SetLastError = true)]
        internal static extern IntPtr GetProcAddress(IntPtr module, string name);

        [DllImport("kernel32.dll", SetLastError = true)]
        internal static extern IntPtr VirtualAlloc(IntPtr address, UIntPtr size, uint type, uint protect);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool VirtualProtect(IntPtr address, UIntPtr size, uint newProtect, out uint oldProtect);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        internal static extern bool FlushInstructionCache(IntPtr process, IntPtr address, UIntPtr size);

        /// <summary>This process's start time (local), from GetProcessTimes.</summary>
        internal static DateTime ProcessStart()
        {
            if (!GetProcessTimes(GetCurrentProcess(), out long creation, out _, out _, out _))
                throw new InvalidOperationException("GetProcessTimes failed (" + Marshal.GetLastWin32Error() + ")");
            return DateTime.FromFileTime(creation);
        }

        internal static string ModuleFileName(IntPtr module)
        {
            var sb = new StringBuilder(32768);
            uint n = GetModuleFileNameW(module, sb, (uint)sb.Capacity);
            if (n == 0 || n >= sb.Capacity) throw new InvalidOperationException("GetModuleFileName failed (" + Marshal.GetLastWin32Error() + ")");
            return sb.ToString(0, (int)n);
        }
    }
}
