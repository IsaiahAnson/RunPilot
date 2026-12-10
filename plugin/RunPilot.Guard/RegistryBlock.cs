using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;

namespace RunPilot.Guard
{
    /// <summary>One import slot of a PE image: the DLL and function it names, and the RVA of the 8-byte slot the
    /// loader fills with the function's address.</summary>
    public sealed class ImportSlot
    {
        public string Dll;
        public string Name;
        public uint SlotRva;
        public bool Delay;
    }

    /// <summary>Keeps Unity from writing the game's registry key: three of UnityPlayer.dll's import slots are pointed
    /// at stubs that count the call and return ERROR_SUCCESS. RegCreateKeyEx/RegCreateKey stay live (their callers
    /// use an HKEY no stub ever set) and so does RegSetValueExW (Unity's DeviceId, which regwatch reports).</summary>
    public static class RegistryBlock
    {
        /// <summary>lock inc qword [rip+8] (the counter at +16); xor eax, eax; ret.</summary>
        static readonly byte[] Stub = { 0xF0, 0x48, 0xFF, 0x05, 0x08, 0x00, 0x00, 0x00, 0x31, 0xC0, 0xC3 };
        const int StubStride = 32, CounterOffset = 16;

        static readonly string[,] Blocked =
        {
            { "advapi32.dll", "RegSetValueExA" },
            { "advapi32.dll", "RegDeleteValueA" },
            { "shlwapi.dll", "SHDeleteKeyW" },
        };

        /// <summary>The counters' addresses, in Blocked order, once Install ran; hello reads them live.</summary>
        internal static long[] CounterAddresses = new long[0];

        /// <summary>Both the normal and the delay-load import tables of a PE32+ image. mapped == false reads the file
        /// on disk (RVAs map to file offsets through their section); mapped == true reads sections laid out at their
        /// RVAs. Function names come from the lookup table (OriginalFirstThunk); ordinals show as #N.
        /// Throws InvalidOperationException for anything that isn't a readable PE32+ image.</summary>
        public static List<ImportSlot> FindImports(byte[] image, bool mapped)
        {
            try
            {
                return new PeReader(image, mapped).Imports();
            }
            catch (Exception e) when (e is IndexOutOfRangeException || e is ArgumentException || e is OverflowException)
            {
                throw new InvalidOperationException("the image isn't a readable PE32+ file (" + e.GetType().Name + ")", e);
            }
        }

        /// <summary>Points UnityPlayer.dll's three slots at counting stubs and returns how many it patched (3). Every
        /// slot is checked before any is written: it must be a normal import found exactly once, and it must hold
        /// the address GetProcAddress gives. Throws InvalidOperationException otherwise; Initialize then ends the game.</summary>
        public static int Install()
        {
            IntPtr module = Native.GetModuleHandleW("UnityPlayer.dll");
            if (module == IntPtr.Zero) throw new InvalidOperationException("UnityPlayer.dll isn't loaded");
            var slots = FindImports(File.ReadAllBytes(Native.ModuleFileName(module)), false);

            int count = Blocked.GetLength(0);
            var targets = new IntPtr[count];
            for (int i = 0; i < count; i++)
            {
                string dll = Blocked[i, 0], name = Blocked[i, 1];
                var found = slots.Where(s => s.Name == name && string.Equals(s.Dll, dll, StringComparison.OrdinalIgnoreCase)).ToList();
                if (found.Count != 1) throw new InvalidOperationException("UnityPlayer.dll imports " + dll + "!" + name + " " + found.Count + " times");
                if (found[0].Delay) throw new InvalidOperationException(dll + "!" + name + " is a delay-load import");
                IntPtr slot = module + checked((int)found[0].SlotRva);
                IntPtr real = Native.GetProcAddress(Native.GetModuleHandleW(dll), name);
                if (real == IntPtr.Zero || Marshal.ReadIntPtr(slot) != real)
                    throw new InvalidOperationException(dll + "!" + name + "'s import slot doesn't hold the real function");
                targets[i] = slot;
            }

            IntPtr block = Native.VirtualAlloc(IntPtr.Zero, (UIntPtr)4096, Native.MemCommit | Native.MemReserve, Native.PageExecuteReadWrite);
            if (block == IntPtr.Zero) throw new InvalidOperationException("VirtualAlloc failed (" + Marshal.GetLastWin32Error() + ")");
            var counters = new long[count];
            for (int i = 0; i < count; i++)
            {
                IntPtr stub = block + i * StubStride;
                Marshal.Copy(Stub, 0, stub, Stub.Length);
                counters[i] = (long)(stub + CounterOffset);
            }
            Native.FlushInstructionCache(Native.GetCurrentProcess(), block, (UIntPtr)4096);

            for (int i = 0; i < count; i++)
            {
                if (!Native.VirtualProtect(targets[i], (UIntPtr)8, Native.PageReadWrite, out uint old))
                    throw new InvalidOperationException("VirtualProtect failed (" + Marshal.GetLastWin32Error() + ")");
                Marshal.WriteIntPtr(targets[i], block + i * StubStride);
                Native.VirtualProtect(targets[i], (UIntPtr)8, old, out _);
            }
            CounterAddresses = counters;
            return count;
        }

        sealed class PeReader
        {
            const int MaxDescriptors = 4096, MaxThunks = 65536;
            readonly byte[] img;
            readonly bool mapped;
            readonly List<(uint va, uint vsize, uint raw, uint ptr)> sections = new List<(uint, uint, uint, uint)>();
            uint sizeOfHeaders;
            ulong imageBase;

            internal PeReader(byte[] image, bool mapped)
            {
                img = image ?? throw new ArgumentException("no image");
                this.mapped = mapped;
            }

            internal List<ImportSlot> Imports()
            {
                if (img.Length < 0x40 || U16(0) != 0x5A4D) throw new InvalidOperationException("the image has no MZ header");
                int pe = checked((int)U32(0x3C));
                if (U32(pe) != 0x00004550) throw new InvalidOperationException("the image has no PE signature");
                int sectionCount = U16(pe + 6), optSize = U16(pe + 20), opt = pe + 24;
                if (U16(opt) != 0x20B) throw new InvalidOperationException("the image isn't PE32+");
                imageBase = U64(opt + 24);
                sizeOfHeaders = U32(opt + 60);
                uint dirs = U32(opt + 108);
                for (int i = 0; i < sectionCount; i++)
                {
                    int s = opt + optSize + i * 40;
                    sections.Add((U32(s + 12), U32(s + 8), U32(s + 16), U32(s + 20)));
                }

                var slots = new List<ImportSlot>();
                if (dirs > 1 && U32(opt + 112 + 8) != 0) Normal(U32(opt + 112 + 8), slots);
                if (dirs > 13 && U32(opt + 112 + 13 * 8) != 0) Delayed(U32(opt + 112 + 13 * 8), slots);
                return slots;
            }

            void Normal(uint table, List<ImportSlot> slots)
            {
                for (int d = 0; ; d++)
                {
                    if (d >= MaxDescriptors) throw new InvalidOperationException("the import table doesn't end");
                    int at = Off(table + (uint)(d * 20));
                    uint lookup = U32(at), nameRva = U32(at + 12), iat = U32(at + 16);
                    if (lookup == 0 && nameRva == 0 && iat == 0) return;
                    Thunks(Ascii(Off(nameRva)), lookup != 0 ? lookup : iat, iat, 0, false, slots);
                }
            }

            void Delayed(uint table, List<ImportSlot> slots)
            {
                for (int d = 0; ; d++)
                {
                    if (d >= MaxDescriptors) throw new InvalidOperationException("the delay-load table doesn't end");
                    int at = Off(table + (uint)(d * 32));
                    uint attributes = U32(at), nameRva = U32(at + 4), iat = U32(at + 12), names = U32(at + 16);
                    if (nameRva == 0) return;
                    // Attributes bit 0 clear: an old table holding virtual addresses instead of RVAs.
                    ulong bias = (attributes & 1) == 0 ? imageBase : 0;
                    Thunks(Ascii(Off(Rva(nameRva, bias))), Rva(names, bias), Rva(iat, bias), bias, true, slots);
                }
            }

            void Thunks(string dll, uint lookup, uint iat, ulong bias, bool delay, List<ImportSlot> slots)
            {
                for (int i = 0; ; i++)
                {
                    if (i >= MaxThunks) throw new InvalidOperationException(dll + "'s import list doesn't end");
                    ulong thunk = U64(Off(lookup + (uint)(i * 8)));
                    if (thunk == 0) return;
                    string name = (thunk & 0x8000000000000000UL) != 0
                        ? "#" + (thunk & 0xFFFF)
                        : Ascii(Off(Rva(checked((uint)((thunk - bias) & 0x7FFFFFFF)), 0)) + 2);
                    slots.Add(new ImportSlot { Dll = dll, Name = name, SlotRva = iat + (uint)(i * 8), Delay = delay });
                }
            }

            static uint Rva(uint value, ulong bias)
            {
                return bias == 0 ? value : checked((uint)(value - bias));
            }

            int Off(uint rva)
            {
                if (mapped || rva < sizeOfHeaders) return checked((int)rva);
                foreach (var s in sections)
                {
                    if (rva < s.va || rva - s.va >= Math.Max(s.vsize, s.raw)) continue;
                    if (rva - s.va >= s.raw) throw new InvalidOperationException("RVA " + rva + " has no file data");
                    return checked((int)(rva - s.va + s.ptr));
                }
                throw new InvalidOperationException("RVA " + rva + " is in no section");
            }

            int U16(int o) { Check(o, 2); return img[o] | img[o + 1] << 8; }

            uint U32(int o) { Check(o, 4); return BitConverter.ToUInt32(img, o); }

            ulong U64(int o) { Check(o, 8); return BitConverter.ToUInt64(img, o); }

            void Check(int o, int n)
            {
                if (o < 0 || o > img.Length - n) throw new InvalidOperationException("offset " + o + " is outside the image");
            }

            string Ascii(int o)
            {
                int end = o;
                while (true)
                {
                    Check(end, 1);
                    if (img[end] == 0) break;
                    if (++end - o > 512) throw new InvalidOperationException("an import name doesn't end");
                }
                return Encoding.ASCII.GetString(img, o, end - o);
            }
        }
    }
}
