using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using HarmonyLib;

namespace RunPilot.Guard
{
    // Unity's managed FileSystem can call Windows directly instead of using the runtime's native file imports.
    // Cover those operations before game code loads. The native guard remains required for engine writes.
    static class ManagedFileBlock
    {
        static string root;
        static int denied;

        internal static void Install(string path)
        {
            if (root != null) throw new InvalidOperationException("managed file guard already installed");
            if (!Path.IsPathFullyQualified(path)) throw new ArgumentException("expected an absolute save root");
            root = FullPath(path).TrimEnd('\\');
            var harmony = new Harmony("runpilot.guard.managedfiles");
            Type fs = typeof(File).Assembly.GetType("System.IO.FileSystem", true);
            void Guard(MethodBase target, string prefix)
            {
                if (target == null) throw new MissingMethodException("missing Unity file operation for " + prefix);
                var check = AccessTools.Method(typeof(ManagedFileBlock), prefix);
                harmony.Patch(target, prefix: new HarmonyMethod(check));
                if (Harmony.GetPatchInfo(target)?.Prefixes.Any(p => p.PatchMethod == check) != true)
                    throw new InvalidOperationException("missing managed file check for " + prefix);
            }
            Guard(AccessTools.Method(fs, "CopyFile", new[] { typeof(string), typeof(string), typeof(bool) }), nameof(Copy));
            Guard(AccessTools.Method(fs, "DeleteFile", new[] { typeof(string) }), nameof(Modify));
            Guard(AccessTools.Method(fs, "SetAttributes", new[] { typeof(string), typeof(FileAttributes) }), nameof(Modify));
            Guard(AccessTools.Method(fs, "CreateDirectory", new[] { typeof(string) }), nameof(Modify));
            Guard(AccessTools.Method(fs, "RemoveDirectory", new[] { typeof(string), typeof(bool) }), nameof(RemoveTree));
            Guard(AccessTools.Method(fs, "MoveDirectory", new[] { typeof(string), typeof(string) }), nameof(MoveTree));
            Guard(AccessTools.Method(fs, "MoveFile", new[] { typeof(string), typeof(string) }), nameof(Move));
            Guard(AccessTools.Method(fs, "ReplaceFile", new[] {
                typeof(string), typeof(string), typeof(string), typeof(bool) }), nameof(Replace));
            Guard(AccessTools.Constructor(typeof(FileStream), new[] {
                typeof(string), typeof(FileMode), typeof(FileAccess), typeof(FileShare), typeof(int),
                typeof(bool), typeof(FileOptions) }), nameof(Open));
            AppDomain.CurrentDomain.SetData("RunPilot.ManagedFileDenials", (Func<int>)(() => Volatile.Read(ref denied)));
        }

        static string FullPath(string path)
        {
            path = path.Replace('/', '\\');
            if (path.StartsWith(@"\\?\", StringComparison.Ordinal) || path.StartsWith(@"\\.\", StringComparison.Ordinal)
                || path.StartsWith(@"\??\", StringComparison.Ordinal))
                path = path.Substring(4);
            return Path.GetFullPath(path);
        }

        static void Check(string path, bool tree = false)
        {
            if (string.IsNullOrEmpty(path)) return;
            string full = FullPath(path);
            bool inside = full.StartsWith(root, StringComparison.OrdinalIgnoreCase) &&
                (full.Length == root.Length || full[root.Length] == '\\' || full[root.Length] == ':');
            if (inside || (tree && root.StartsWith(full.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase)))
            {
                Interlocked.Increment(ref denied);
                throw new UnauthorizedAccessException("RunPilot refused a managed write to protected saves");
            }
        }

        static void Copy(string __1) => Check(__1);
        static void Modify(string __0) => Check(__0);
        static void RemoveTree(string __0) => Check(__0, true);
        static void MoveTree(string __0, string __1) { Check(__0, true); Check(__1, true); }
        static void Move(string __0, string __1) { Check(__0); Check(__1); }
        static void Replace(string __0, string __1, string __2) { Move(__0, __1); Check(__2); }

        static void Open(string __0, FileMode __1, FileAccess __2, FileOptions __6)
        {
            if (__1 != FileMode.Open || __2 != FileAccess.Read || (__6 & FileOptions.DeleteOnClose) != 0)
                Check(__0);
        }
    }
}
