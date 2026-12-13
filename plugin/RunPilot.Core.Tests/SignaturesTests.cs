using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;

namespace RunPilot.Core.Tests
{
    /// <summary>The binder's method pick: by the candidates' own parameter types, written as Cecil full names.</summary>
    [Suite("core")]
    public static class SignaturesTests
    {
        const BindingFlags All = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly;

        public sealed class Outer
        {
            public struct Inner { }
        }

        public sealed class Sample
        {
            public Sample() { }
            public Sample(string name) { }

            public void Join(Outer.Inner id) { }
            public void Join(object any) { }
            public void Join(string[] args) { }
            public void Join(ref Outer.Inner id) { }
            public void None() { }
            public void Deep(Dictionary<string, Outer.Inner> map, int[,] grid) { }
            public void Twice(int n) { }
            public void Twice<T>(int n) { }
            public void OnlyGeneric<T>(T value) { }
            public static explicit operator int(Sample s) { return 0; }
            public static explicit operator long(Sample s) { return 0; }
        }

        static MethodInfo[] Named(string name) { return typeof(Sample).GetMethods(All).Where(m => m.Name == name).ToArray(); }

        static string Picked(string name, params string[] want)
        {
            var m = Signatures.Pick(Named(name), want);
            return m == null ? null : string.Join(",", m.GetParameters().Select(p => Signatures.NameOf(p.ParameterType)));
        }

        public static void Run()
        {
            const string me = "RunPilot.Core.Tests.SignaturesTests/";

            T.Equal("signature_name_plain", "System.String", Signatures.NameOf(typeof(string)));
            T.Equal("signature_name_nested", me + "Outer/Inner", Signatures.NameOf(typeof(Outer.Inner)));
            T.Equal("signature_name_by_ref", me + "Outer/Inner&", Signatures.NameOf(typeof(Outer.Inner).MakeByRefType()));
            T.Equal("signature_name_array", "System.Int32[]", Signatures.NameOf(typeof(int[])));
            T.Equal("signature_name_grid", "System.Int32[0...,0...]", Signatures.NameOf(typeof(int[,])));
            T.Equal("signature_name_generic", "System.Collections.Generic.List`1<" + me + "Outer/Inner>", Signatures.NameOf(typeof(List<Outer.Inner>)));

            T.Equal("signature_picks_nested", me + "Outer/Inner", Picked("Join", me + "Outer/Inner"));
            T.Equal("signature_picks_by_ref", me + "Outer/Inner&", Picked("Join", me + "Outer/Inner&"));
            T.Equal("signature_picks_array", "System.String[]", Picked("Join", "System.String[]"));
            T.Equal("signature_picks_none", "", Picked("None"));
            T.Equal("signature_picks_generic_parameter", "System.Collections.Generic.Dictionary`2<System.String," + me + "Outer/Inner>,System.Int32[0...,0...]",
                Picked("Deep", "System.Collections.Generic.Dictionary`2<System.String," + me + "Outer/Inner>", "System.Int32[0...,0...]"));

            // Strict: a type that would only fit by conversion, a wrong count and an unknown name all find nothing.
            T.Check("signature_no_conversion", Picked("Join", "System.String") == null, "a string went to the object overload");
            T.Check("signature_count_must_match", Picked("Join") == null && Picked("None", "System.Int32") == null);
            T.Check("signature_unknown_type", Picked("Join", "Epic.OnlineServices.Lobby.LobbyDetails") == null);
            T.Check("signature_no_candidates", Signatures.Pick(new MethodInfo[0], new string[0]) == null);

            // A generic method definition can't be bound or patched as it is, so it never wins.
            var twice = Signatures.Pick(Named("Twice"), new[] { "System.Int32" });
            T.Check("signature_skips_generic_definitions", twice != null && !twice.IsGenericMethodDefinition
                && Signatures.Pick(Named("OnlyGeneric"), new[] { "T" }) == null);

            // Two that fit (conversion operators differ only in what they return) is an error, never the first one.
            var conversions = typeof(Sample).GetMethods(All).Where(m => m.Name == "op_Explicit").ToArray();
            T.Check("signature_two_fits_is_an_error", conversions.Length == 2
                && T.Throws<AmbiguousMatchException>(() => Signatures.Pick(conversions, new[] { me + "Sample" })));

            var ctors = typeof(Sample).GetConstructors(All);
            var made = Signatures.Pick(ctors, new[] { "System.String" });
            T.Check("signature_picks_constructors", made != null && made.GetParameters().Length == 1);
            T.Check("signature_null_list_is_refused", T.Throws<ArgumentNullException>(() => Signatures.Pick(ctors, null)));
        }
    }
}
