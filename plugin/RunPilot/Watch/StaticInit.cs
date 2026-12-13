using System;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;

namespace RunPilot
{
    /// <summary>Whether a type's static constructor has run. Reading a static field by reflection runs it, and that would change
    /// the game under the one who looks. .NET has no way to ask, so this reads the flag in the game's runtime, Mono.</summary>
    internal static class StaticInit
    {
        /// <summary>Where a MonoVTable says that its type is ready: after five pointers, a 32-bit number and a byte.</summary>
        const int InitializedAt = 45;

        const string Mono = "__Internal";                          // the runtime this code runs on, whatever its file is called

        [DllImport(Mono)] static extern IntPtr mono_domain_get();
        [DllImport(Mono)] static extern IntPtr mono_class_from_mono_type(IntPtr type);
        [DllImport(Mono)] static extern IntPtr mono_class_vtable(IntPtr domain, IntPtr klass);

        static class Probe
        {
            public static int Runs;
            static Probe() { Runs++; }
        }

        static string problem;
        static bool tried;

        /// <summary>Why a static field of this type can't be read, or null when reading it runs nothing.</summary>
        public static string WhyNot(Type type)
        {
            if (type.TypeInitializer == null) return null;
            if (!tried)
            {
                tried = true;
                problem = Try();
            }
            if (problem != null) return "it has a static constructor, and this game's runtime doesn't say whether that has run: " + problem;
            return HasRun(type) ? null : "its static constructor hasn't run, or it failed, and reading the field would run it";
        }

        /// <summary>Asks about a type of our own before and after its static constructor runs. Another version of Mono may keep the
        /// flag somewhere else, and then no answer is better than a wrong one.</summary>
        static string Try()
        {
            try
            {
                if (HasRun(typeof(Probe))) return "it answers yes before that";
                RuntimeHelpers.RunClassConstructor(typeof(Probe).TypeHandle);
                return HasRun(typeof(Probe)) ? null : "it answers no after that";
            }
            catch (Exception e) { return e.GetType().Name + ": " + e.Message; }
        }

        static bool HasRun(Type type)
        {
            var vtable = mono_class_vtable(mono_domain_get(), mono_class_from_mono_type(type.TypeHandle.Value));
            return vtable != IntPtr.Zero && Marshal.ReadByte(vtable, InitializedAt) == 1;
        }
    }
}
