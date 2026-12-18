using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;

namespace RunPilot.Guard
{
    /// <summary>Protect the save prefix on Unity and Mono native file imports. Managed FileSystem
    /// calls also require ManagedFileBlock because they can resolve Windows APIs separately.</summary>
    public static class LocalLowBlock
    {
        static readonly Guid FolderIdLocalAppDataLow = new Guid("A520A1A4-1780-4FF6-BD18-167343C5AF16");

        // Write/create/delete access bits for CreateFileW dwDesiredAccess:
        // GENERIC_WRITE (0x40000000) | GENERIC_ALL (0x10000000) | MAXIMUM_ALLOWED (0x02000000)
        // | DELETE (0x00010000) | FILE_WRITE_ATTRIBUTES (0x0100) | FILE_WRITE_EA (0x0010)
        // | FILE_APPEND_DATA (0x0004) | FILE_WRITE_DATA (0x0002)
        const uint WriteAccessMask = 0x52010116u;
        const uint OpenExisting = 3u;
        const uint ErrorAccessDenied = 5u;

        [Flags]
        enum Paths { Open = 0, First = 1, Second = 2, Third = 4 }

        static readonly (string name, bool required, Paths paths)[] HookedApis =
        {
            ("CreateFileW", true, Paths.Open),
            ("CreateDirectoryW", true, Paths.First),
            ("DeleteFileW", true, Paths.First),
            ("MoveFileExW", true, Paths.First | Paths.Second),
            ("ReplaceFileW", false, Paths.First | Paths.Second | Paths.Third),
            ("CopyFileW", false, Paths.Second),
            ("RemoveDirectoryW", false, Paths.First),
            ("SetFileAttributesW", false, Paths.First),
            ("MoveFileW", false, Paths.First | Paths.Second),
            ("CopyFileExW", false, Paths.Second),
        };

        /// <summary>Address of the 64-bit blocked-write counter once Install ran; 0 when inactive.</summary>
        internal static long CounterAddress;

        /// <summary>Resolves %USERPROFILE%\AppData\LocalLow\&lt;localLowRel&gt; via SHGetKnownFolderPath.</summary>
        public static string ResolveLocalLowPath(string localLowRel)
        {
            ValidateRel(localLowRel);
            Guid id = FolderIdLocalAppDataLow;
            IntPtr ptr = IntPtr.Zero;
            int hr = SHGetKnownFolderPath(ref id, 0, IntPtr.Zero, out ptr);
            if (hr != 0 || ptr == IntPtr.Zero)
                throw new InvalidOperationException("SHGetKnownFolderPath(LocalAppDataLow) failed: 0x" + hr.ToString("X8"));
            try
            {
                string root = Marshal.PtrToStringUni(ptr);
                if (string.IsNullOrEmpty(root))
                    throw new InvalidOperationException("LocalAppDataLow resolved to an empty path");
                string rel = localLowRel.Replace('/', '\\').Trim('\\');
                return Path.GetFullPath(Path.Combine(root, rel));
            }
            finally
            {
                CoTaskMemFree(ptr);
            }
        }

        /// <summary>Validates a manifest localLowRel value: non-empty relative path with no traversal or drive prefix.</summary>
        public static void ValidateRel(string localLowRel)
        {
            if (string.IsNullOrWhiteSpace(localLowRel))
                throw new FormatException("localLowRel must be a non-empty relative path");
            if (Path.IsPathRooted(localLowRel) || localLowRel.Contains(":"))
                throw new FormatException("localLowRel '" + localLowRel + "' must be relative");
            foreach (var seg in localLowRel.Split('/', '\\'))
            {
                if (seg == "." || seg == "..")
                    throw new FormatException("localLowRel '" + localLowRel + "' cannot contain '.' or '..'");
            }
        }

        /// <summary>Normalizes a protected prefix into the lowercase backslash-separated form expected by the x64 stub.</summary>
        public static string NormalizePrefix(string fullPath)
        {
            if (string.IsNullOrWhiteSpace(fullPath))
                throw new ArgumentException("protected path cannot be empty", nameof(fullPath));
            string norm = fullPath.Trim().Replace('/', '\\');
            if (norm.StartsWith(@"\\?\", StringComparison.Ordinal) || norm.StartsWith(@"\\.\", StringComparison.Ordinal)
                || norm.StartsWith(@"\??\", StringComparison.Ordinal))
                norm = norm.Substring(4);
            // A-Z only, exactly as the stub folds: ToLowerInvariant would also fold letters such as "Ö", which the
            // stub leaves as they are, and the prefix would then never match.
            var chars = norm.TrimEnd('\\').ToCharArray();
            for (int i = 0; i < chars.Length; i++)
                if (chars[i] >= 'A' && chars[i] <= 'Z') chars[i] = (char)(chars[i] | 0x20);
            norm = new string(chars);
            if (norm.Length < 3)
                throw new ArgumentException("protected path is too short: " + fullPath, nameof(fullPath));
            return norm;
        }

        // Only the lab preloader calls Install. Resolve both modules before changing
        // either, and reject a runtime whose file API imports cannot be verified.
        public static Dictionary<string, uint> FileImports(List<ImportSlot> slots)
        {
            var result = new Dictionary<string, uint>();
            foreach (var api in HookedApis)
            {
                var found = slots.Where(s => s.Name == api.name).ToList();
                if (found.Count == 0 && !api.required) continue;
                if (found.Count != 1 || found[0].Delay ||
                    !string.Equals(found[0].Dll, "kernel32.dll", StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException("expected one direct kernel32.dll import for " + api.name);
                result.Add(api.name, found[0].SlotRva);
            }
            return result;
        }

        public static int Install(string localLowPath)
        {
            IntPtr k32 = Native.GetModuleHandleW("kernel32.dll");
            IntPtr setLastError = Native.GetProcAddress(k32, "SetLastError");
            if (setLastError == IntPtr.Zero) throw new InvalidOperationException("kernel32!SetLastError not found");

            var targets = new List<(IntPtr slot, int index)>();
            var reals = new IntPtr[HookedApis.Length];
            void Collect(IntPtr module)
            {
                var image = File.ReadAllBytes(Native.ModuleFileName(module));
                var slots = FileImports(RegistryBlock.FindImports(image, false));
                for (int i = 0; i < HookedApis.Length; i++)
                {
                    string name = HookedApis[i].name;
                    if (!slots.TryGetValue(name, out uint rva)) continue;
                    IntPtr slot = module + checked((int)rva);
                    IntPtr real = Native.GetProcAddress(k32, name);
                    if (real == IntPtr.Zero || Marshal.ReadIntPtr(slot) != real)
                        throw new InvalidOperationException("unverified kernel32.dll import for " + name);
                    targets.Add((slot, i));
                    reals[i] = real;
                }
            }

            IntPtr unity = Native.GetModuleHandleW("UnityPlayer.dll");
            if (unity == IntPtr.Zero) throw new InvalidOperationException("UnityPlayer.dll is not loaded");
            Collect(unity);
            int engines = 0;
            foreach (var name in new[] { "mono-2.0-bdwgc.dll", "mono-2.0-sgen.dll", "mono.dll" })
            {
                IntPtr mono = Native.GetModuleHandleW(name);
                if (mono == IntPtr.Zero) continue;
                Collect(mono);
                engines++;
            }
            if (engines == 0) throw new InvalidOperationException("cannot guard managed writes without the Unity Mono runtime");

            var block = BuildStubBlock(localLowPath, reals, setLastError);
            foreach (var target in targets)
            {
                if (!Native.VirtualProtect(target.slot, (UIntPtr)8, Native.PageReadWrite, out uint old))
                    throw new InvalidOperationException("VirtualProtect failed (" + Marshal.GetLastWin32Error() + ")");
                Marshal.WriteIntPtr(target.slot, block.Entries[target.index]);
                if (!Native.VirtualProtect(target.slot, (UIntPtr)8, old, out _))
                    throw new InvalidOperationException("cannot restore import protection");
            }
            CounterAddress = (long)block.CounterAddress;
            return targets.Count;
        }

        /// <summary>Compiled x64 stub page (also exposed for direct unit testing via Marshal.GetDelegateForFunctionPointer).</summary>
        public sealed class StubBlock
        {
            public IntPtr BaseAddress;
            public IntPtr CounterAddress;
            public IntPtr[] Entries;
        }

        /// <summary>Allocates an 8 KB RWX page containing the prefix data and the x64 file guards.</summary>
        public static StubBlock BuildStubBlock(string protectedPath, IntPtr[] realFunctions, IntPtr realSetLastError)
        {
            if (realFunctions == null || realFunctions.Length != HookedApis.Length)
                throw new ArgumentException("expected " + HookedApis.Length + " real function pointers", nameof(realFunctions));
            if (realSetLastError == IntPtr.Zero)
                throw new ArgumentException("SetLastError address required", nameof(realSetLastError));

            string prefix = NormalizePrefix(protectedPath);
            byte[] prefixBytes = Encoding.Unicode.GetBytes(prefix + "\0");
            if (prefixBytes.Length > 3800)
                throw new InvalidOperationException("protected path exceeds stub buffer capacity");

            const int PageSize = 4096;
            const int DataOffset = PageSize;
            const int OffSetLastError = DataOffset + 0x00;
            const int OffCounter = DataOffset + 0x08;
            const int OffReals = DataOffset + 0x10;
            int OffPrefix = OffReals + HookedApis.Length * 8;

            var code = new CodeBuf();

            // Shared prefix matcher: r10 = LPCWSTR path -> eax = 1 if under prefix, 0 otherwise.
            // Clobbers only rax, r10, r11; leaves rcx, rdx, r8, r9 and stack intact.
            int matchFn = code.Mark("match_prefix");
            code.Emit(0x4D, 0x85, 0xD2);                     // test r10, r10
            code.Jz("no_match");

            // Strip an optional \\?\, \\.\ or \??\ prefix: all three reach the same file. One WCHAR at a time, each
            // read only after the one before it was not NUL, so we never read past the end of the string.
            code.Emit(0x66, 0x41, 0x83, 0x3A, 0x5C);         // cmp word [r10], '\\'
            code.Jne("start_cmp");
            code.Emit(0x41, 0x0F, 0xB7, 0x42, 0x02);         // movzx eax, word [r10+2]
            code.Emit(0x83, 0xF8, 0x5C);                     // cmp eax, '\\'
            code.Je("pfx_second_backslash");
            code.Emit(0x83, 0xF8, 0x3F);                     // cmp eax, '?'
            code.Jne("start_cmp");
            code.Emit(0x66, 0x41, 0x83, 0x7A, 0x04, 0x3F);   // cmp word [r10+4], '?'      (\??\)
            code.Jne("start_cmp");
            code.Jmp("pfx_fourth");
            code.Mark("pfx_second_backslash");
            code.Emit(0x41, 0x0F, 0xB7, 0x42, 0x04);         // movzx eax, word [r10+4]
            code.Emit(0x83, 0xF8, 0x3F);                     // cmp eax, '?'                (\\?\)
            code.Je("pfx_fourth");
            code.Emit(0x83, 0xF8, 0x2E);                     // cmp eax, '.'                (\\.\)
            code.Jne("start_cmp");
            code.Mark("pfx_fourth");
            code.Emit(0x66, 0x41, 0x83, 0x7A, 0x06, 0x5C);   // cmp word [r10+6], '\\'
            code.Jne("start_cmp");
            code.Emit(0x49, 0x83, 0xC2, 0x08);               // add r10, 8

            code.Mark("start_cmp");
            code.LeaR11Data(OffPrefix);                      // lea r11, [rip + prefix]

            code.Mark("cmp_loop");
            code.Emit(0x41, 0x0F, 0xB7, 0x03);               // movzx eax, word [r11]
            code.Emit(0x85, 0xC0);                           // test eax, eax
            code.Jz("check_boundary");
            code.Emit(0x41, 0x0F, 0xB7, 0x02);               // movzx eax, word [r10]
            code.Emit(0x83, 0xF8, 0x2F);                     // cmp eax, '/'
            code.Jne("not_slash");
            code.Emit(0xB8, 0x5C, 0x00, 0x00, 0x00);         // mov eax, '\\'
            code.Mark("not_slash");
            code.Emit(0x83, 0xF8, 0x41);                     // cmp eax, 'A'
            code.Jb("not_upper");
            code.Emit(0x83, 0xF8, 0x5A);                     // cmp eax, 'Z'
            code.Ja("not_upper");
            code.Emit(0x83, 0xC8, 0x20);                     // or eax, 0x20
            code.Mark("not_upper");
            code.Emit(0x66, 0x41, 0x3B, 0x03);               // cmp ax, word [r11]
            code.Jne("no_match");
            code.Emit(0x49, 0x83, 0xC2, 0x02);               // add r10, 2
            code.Emit(0x49, 0x83, 0xC3, 0x02);               // add r11, 2
            code.Jmp("cmp_loop");

            code.Mark("check_boundary");
            code.Emit(0x41, 0x0F, 0xB7, 0x02);               // movzx eax, word [r10]
            code.Emit(0x85, 0xC0);                           // test eax, eax
            code.Jz("matched");
            code.Emit(0x83, 0xF8, 0x5C);                     // cmp eax, '\\'
            code.Je("matched");
            code.Emit(0x83, 0xF8, 0x2F);                     // cmp eax, '/'
            code.Je("matched");

            code.Mark("no_match");
            code.Emit(0x31, 0xC0);                           // xor eax, eax
            code.Emit(0xC3);                                 // ret

            code.Mark("matched");
            code.Emit(0xB8, 0x01, 0x00, 0x00, 0x00);         // mov eax, 1
            code.Emit(0xC3);                                 // ret

            // Shared block-and-return tails (Windows x64 ABI: align rsp, 32-byte shadow space, SetLastError(5)).
            code.Mark("block_invalid_handle");
            code.LockIncData(OffCounter);
            code.Emit(0x48, 0x83, 0xEC, 0x28);               // sub rsp, 0x28
            code.Emit(0xB9, (byte)ErrorAccessDenied, 0, 0, 0); // mov ecx, 5
            code.CallIndirectData(OffSetLastError);
            code.Emit(0x48, 0x83, 0xC4, 0x28);               // add rsp, 0x28
            code.Emit(0x48, 0xC7, 0xC0, 0xFF, 0xFF, 0xFF, 0xFF); // mov rax, -1 (INVALID_HANDLE_VALUE)
            code.Emit(0xC3);                                 // ret

            code.Mark("block_false");
            code.LockIncData(OffCounter);
            code.Emit(0x48, 0x83, 0xEC, 0x28);               // sub rsp, 0x28
            code.Emit(0xB9, (byte)ErrorAccessDenied, 0, 0, 0); // mov ecx, 5
            code.CallIndirectData(OffSetLastError);
            code.Emit(0x48, 0x83, 0xC4, 0x28);               // add rsp, 0x28
            code.Emit(0x31, 0xC0);                           // xor eax, eax (FALSE)
            code.Emit(0xC3);                                 // ret

            var entryOffsets = new int[HookedApis.Length];
            for (int i = 0; i < HookedApis.Length; i++)
            {
                code.Align16();
                entryOffsets[i] = code.Position;
                int realSlot = OffReals + i * 8;
                Paths paths = HookedApis[i].paths;
                string pass = "pass_" + i;

                if (paths == Paths.Open)
                {
                    // CreateFileW(rcx=path, rdx=access, r8=share, r9=sec, [rsp+0x28]=disposition, ...)
                    string chk = "cf_chk_" + i;
                    code.Emit(0xF7, 0xC2);                   // test edx, WriteAccessMask
                    code.EmitU32(WriteAccessMask);
                    code.Jnz(chk);
                    // FILE_FLAG_DELETE_ON_CLOSE also mutates an existing file.
                    code.Emit(0xF6, 0x44, 0x24, 0x33, 0x04); // test byte [rsp+0x33], 4
                    code.Jnz(chk);
                    code.Emit(0x83, 0x7C, 0x24, 0x28, (byte)OpenExisting); // cmp dword [rsp+0x28], OPEN_EXISTING
                    code.Je(pass);

                    code.Mark(chk);
                    code.Emit(0x49, 0x89, 0xCA);             // mov r10, rcx
                    code.Call("match_prefix");
                    code.Emit(0x85, 0xC0);                   // test eax, eax
                    code.Jnz("block_invalid_handle");

                    code.Mark(pass);
                    code.JmpIndirectData(realSlot);
                }
                else
                {
                    // Copies only mutate their destination. Replacements also mutate
                    // the optional backup. A null path never matches the prefix.
                    void Check(Paths argument, byte source)
                    {
                        if ((paths & argument) == 0) return;
                        code.Emit(argument == Paths.Third ? (byte)0x4D : (byte)0x49, 0x89, source);
                        code.Call("match_prefix");
                        code.Emit(0x85, 0xC0);
                        code.Jnz("block_false");
                    }
                    Check(Paths.First, 0xCA);  // rcx
                    Check(Paths.Second, 0xD2); // rdx
                    Check(Paths.Third, 0xC2);  // r8
                    code.JmpIndirectData(realSlot);
                }
            }

            if (code.Position > PageSize)
                throw new InvalidOperationException("LocalLowBlock stub exceeded 4 KB code page");
            byte[] bytes = code.Finish();

            IntPtr mem = Native.VirtualAlloc(IntPtr.Zero, (UIntPtr)(PageSize * 2), Native.MemCommit | Native.MemReserve, Native.PageExecuteReadWrite);
            if (mem == IntPtr.Zero)
                throw new InvalidOperationException("VirtualAlloc failed (" + Marshal.GetLastWin32Error() + ")");

            Marshal.Copy(bytes, 0, mem, bytes.Length);
            Marshal.WriteIntPtr(mem + OffSetLastError, realSetLastError);
            Marshal.WriteInt64(mem + OffCounter, 0L);
            for (int i = 0; i < realFunctions.Length; i++)
                Marshal.WriteIntPtr(mem + OffReals + i * 8, realFunctions[i]);
            Marshal.Copy(prefixBytes, 0, mem + OffPrefix, prefixBytes.Length);
            Native.FlushInstructionCache(Native.GetCurrentProcess(), mem, (UIntPtr)(PageSize * 2));

            var entries = new IntPtr[entryOffsets.Length];
            for (int i = 0; i < entryOffsets.Length; i++)
                entries[i] = mem + entryOffsets[i];

            return new StubBlock
            {
                BaseAddress = mem,
                CounterAddress = mem + OffCounter,
                Entries = entries,
            };
        }

        [DllImport("shell32.dll", ExactSpelling = true)]
        static extern int SHGetKnownFolderPath(ref Guid rfid, uint dwFlags, IntPtr hToken, out IntPtr ppszPath);

        [DllImport("ole32.dll", ExactSpelling = true)]
        static extern void CoTaskMemFree(IntPtr pv);

        /// <summary>Minimal relocatable x64 byte emitter with named labels and RIP-relative data references.</summary>
        sealed class CodeBuf
        {
            readonly List<byte> buf = new List<byte>(512);
            readonly Dictionary<string, int> labels = new Dictionary<string, int>(StringComparer.Ordinal);
            readonly List<(int pos, string label)> labelFixups = new List<(int, string)>();
            readonly List<(int pos, int dataOffset)> dataFixups = new List<(int, int)>();

            public int Position { get { return buf.Count; } }

            public int Mark(string name)
            {
                labels[name] = buf.Count;
                return buf.Count;
            }

            public void Align16()
            {
                while ((buf.Count & 15) != 0) buf.Add(0xCC);
            }

            public void Emit(params byte[] raw)
            {
                buf.AddRange(raw);
            }

            public void EmitU32(uint v)
            {
                buf.Add((byte)(v & 0xFF));
                buf.Add((byte)((v >> 8) & 0xFF));
                buf.Add((byte)((v >> 16) & 0xFF));
                buf.Add((byte)((v >> 24) & 0xFF));
            }

            void RelLabel(string label)
            {
                labelFixups.Add((buf.Count, label));
                EmitU32(0);
            }

            void RelData(int dataOffset)
            {
                dataFixups.Add((buf.Count, dataOffset));
                EmitU32(0);
            }

            public void Jz(string label) { Emit(0x0F, 0x84); RelLabel(label); }
            public void Je(string label) { Emit(0x0F, 0x84); RelLabel(label); }
            public void Jnz(string label) { Emit(0x0F, 0x85); RelLabel(label); }
            public void Jne(string label) { Emit(0x0F, 0x85); RelLabel(label); }
            public void Jb(string label) { Emit(0x0F, 0x82); RelLabel(label); }
            public void Ja(string label) { Emit(0x0F, 0x87); RelLabel(label); }
            public void Jmp(string label) { Emit(0xE9); RelLabel(label); }
            public void Call(string label) { Emit(0xE8); RelLabel(label); }

            public void LeaR11Data(int dataOffset) { Emit(0x4C, 0x8D, 0x1D); RelData(dataOffset); }
            public void LockIncData(int dataOffset) { Emit(0xF0, 0x48, 0xFF, 0x05); RelData(dataOffset); }
            public void CallIndirectData(int dataOffset) { Emit(0xFF, 0x15); RelData(dataOffset); }
            public void JmpIndirectData(int dataOffset) { Emit(0xFF, 0x25); RelData(dataOffset); }

            public byte[] Finish()
            {
                byte[] outBytes = buf.ToArray();
                foreach (var (pos, label) in labelFixups)
                {
                    if (!labels.TryGetValue(label, out int target))
                        throw new InvalidOperationException("undefined label: " + label);
                    WriteI32(outBytes, pos, target - (pos + 4));
                }
                foreach (var (pos, dataOffset) in dataFixups)
                {
                    WriteI32(outBytes, pos, dataOffset - (pos + 4));
                }
                return outBytes;
            }

            static void WriteI32(byte[] arr, int pos, int value)
            {
                arr[pos] = (byte)(value & 0xFF);
                arr[pos + 1] = (byte)((value >> 8) & 0xFF);
                arr[pos + 2] = (byte)((value >> 16) & 0xFF);
                arr[pos + 3] = (byte)((value >> 24) & 0xFF);
            }
        }
    }
}
