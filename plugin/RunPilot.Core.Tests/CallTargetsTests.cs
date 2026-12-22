using System;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>calls.watch's arguments, and finding the one method each of them names.</summary>
    [Suite("core")]
    public static class CallTargetsTests
    {
        public delegate void Handler(int n);

        public interface IThing { void Do(); }

        public class Parent
        {
            public void Shared() { }
            public virtual void Over() { }
        }

        public abstract class Sample : Parent
        {
            static readonly int seed = Environment.TickCount;
            static Sample() { Console.Out.Flush(); }
            protected Sample(int n) { Number = n; }
            protected Sample(string s) { }

            public int Number { get; set; }
            public void Once() { }
            public override void Over() { }
            void Hidden(ref int n, Nested.Deep d) { n += seed; }
            public void Twice(int n) { }
            public void Twice(string[] names) { }
            public void Mixed(int n) { }
            public void Mixed<T>(T value) { }
            public abstract void Empty();
            public T Any<T>(T value) { return value; }
            [DllImport("nowhere")] public static extern int Outside();

            public class Nested
            {
                public struct Deep { }
                public void Inner() { }
            }
        }

        public class Open<T>
        {
            public void Go() { }
            public class Inside { public void Stay() { } }
        }

        public class Filled : Open<Parent> { }

        public static class Short
        {
            public static int Tiny() { return 4; }
            [MethodImpl(MethodImplOptions.NoInlining)] public static int Kept() { return 4; }
            [MethodImpl(MethodImplOptions.AggressiveInlining)]
            public static int Forced(int n) { for (int i = 0; i < 5; i++) n += i * n; return n + 7; }
            public static int Long(int n) { for (int i = 0; i < 5; i++) n += i * n; return n + 7; }
            public static void Guarded() { try { Tiny(); } finally { Tiny(); } }
        }

        public class Loose { public virtual int Tiny() { return 4; } }
        public sealed class Tight : Loose { public override int Tiny() { return 5; } }

        const string Me = "RunPilot.Core.Tests.CallTargetsTests+";
        const string Cecil = "RunPilot.Core.Tests.CallTargetsTests/";

        /// <summary>Asks the way calls.watch does. No params is none given; one empty text is an empty list.</summary>
        static MethodBase Find(string type, string method, out string why, params string[] ps)
        {
            var item = new JsonObject();
            item["as"] = new JsonString("x");
            item["type"] = new JsonString(type);
            item["method"] = new JsonString(method);
            var list = new JsonArray();
            foreach (var p in ps.Where(p => p != "")) list.Add(new JsonString(p));
            if (ps.Length > 0) item["params"] = list;
            var methods = new JsonArray();
            methods.Add(item);
            return CallTargets.Find(CallSpec.Parse(methods, null).Methods[0], new[] { typeof(CoreInfo).Assembly, typeof(CallTargetsTests).Assembly },
                (name, t) => t == typeof(Short) ? "a test says so" : null, out why);
        }

        /// <summary>One row: the method isn't counted, and the reason holds every one of these.</summary>
        static void Refused(string name, string type, string method, string[] ps, params string[] says)
        {
            var m = Find(type, method, out string why, ps ?? new string[0]);
            Check(name, m == null && why != null && says.All(why.Contains), m != null ? "it found " + m : why);
        }

        public static void Run()
        {
            FindRows();
            RefusedRows();
            InlineRows();
            ArgRows();
        }

        static void FindRows()
        {
            foreach (var (name, type, method, ps) in new (string, string, string, string[])[]
            {
                ("calls_find_plain", Me + "Sample", "Once", new string[0]),
                ("calls_find_private_by_ref", Me + "Sample", "Hidden", new string[0]),
                ("calls_find_accessor", Me + "Sample", "set_Number", new string[0]),
                ("calls_find_override", Me + "Sample", "Over", new string[0]),
                ("calls_find_nested_type", Me + "Sample+Nested", "Inner", new string[0]),
                ("calls_find_nested_type_with_slashes", Cecil + "Sample/Nested", "Inner", new string[0]),
                ("calls_find_by_params", Me + "Sample", "Twice", new[] { "System.String[]" }),
                ("calls_find_by_nested_params", Me + "Sample", "Hidden", new[] { "System.Int32&", Me + "Sample+Nested+Deep" }),
                ("calls_find_without_params", Me + "Sample", "Once", new[] { "" }),
                ("calls_find_constructor", Me + "Sample", ".ctor", new[] { "System.Int32" }),
                ("calls_find_past_a_generic_namesake", Me + "Sample", "Mixed", new[] { "System.Int32" }),
            })
            {
                var m = Find(type, method, out string why, ps);
                Check(name, m != null && why == null && m.Name == method && (ps.Length == 0 || ps[0] == "" || m.GetParameters().Length == ps.Length)
                    && !m.ContainsGenericParameters, why);
            }
        }

        static void RefusedRows()
        {
            Refused("calls_no_such_type", "RoR2.NoSuchThing", "Go", null, "no type RoR2.NoSuchThing");
            Refused("calls_nested_type_hint", "RunPilot.Core.Tests.CallTargetsTests.Sample.Nested", "Inner", null, "no type", Me + "Sample+Nested");
            Refused("calls_no_such_method", Me + "Sample", "Onse", null, "no method Onse", "Once");
            Refused("calls_overloads_are_listed", Me + "Sample", "Twice", null, "params", "Twice(System.Int32)", "Twice(System.String[])");
            Refused("calls_wrong_params_list_the_overloads", Me + "Sample", "Twice", new[] { "System.Single" }, "Twice(System.Int32)", "Twice(System.String[])");
            Refused("calls_wrong_params_of_the_only_one", Me + "Sample", "Once", new[] { "System.Single" }, "Once()");
            Refused("calls_constructors_are_listed", Me + "Sample", ".ctor", null, "params", ".ctor(System.Int32)", ".ctor(System.String)");
            Refused("calls_inherited_names_the_type", Me + "Sample", "Shared", null, Me + "Parent");
            Refused("calls_property_names_its_accessors", Me + "Sample", "Number", null, "get_Number", "set_Number");
            Refused("calls_generic_method", Me + "Sample", "Any", null, "generic");
            Refused("calls_generic_method_by_params", Me + "Sample", "Any", new[] { "T" }, "generic");
            Refused("calls_generic_type", Me + "Open`1", "Go", null, "generic");
            Refused("calls_generic_type_filled_in", Me + "Open`1[" + Me + "Parent]", "Go", null, "generic");
            Refused("calls_type_in_a_generic_type_filled_in", Me + "Open`1+Inside[" + Me + "Parent]", "Stay", null, "generic");
            // Asking on the type that declares it wouldn't help, so the answer doesn't send anyone there.
            Check("calls_inherited_from_a_generic_type", Find(Me + "Filled", "Go", out string filled) == null && filled.Contains("generic")
                && !filled.Contains("count it there"), filled);
            Refused("calls_abstract", Me + "Sample", "Empty", null, "abstract");
            Refused("calls_interface", Me + "IThing", "Do", null, "abstract");
            Refused("calls_extern", Me + "Sample", "Outside", null, "extern");
            Refused("calls_made_by_the_runtime", Me + "Handler", "Invoke", null, "extern");
            Refused("calls_static_constructor", Me + "Sample", ".cctor", null, "static constructor");
            Refused("calls_off_limits", Me + "Short", "Tiny", null, "a test says so");

            // The names alone decide before any type is looked up, so a type that isn't loaded is refused as well.
            var m = CallTargets.Find(new CallTarget { As = "x", Type = "RoR2.SaveSystem", Method = "Save" }, new Assembly[0], OffLimits.Why, out string why);
            Check("calls_off_limits_by_name", m == null && why.Contains("save") && !why.Contains("no type"), why);

            var twins = new[] { typeof(Json).Assembly, Twin() };
            m = CallTargets.Find(new CallTarget { As = "x", Type = "RunPilot.Core.Json", Method = "Parse" }, twins, (name, t) => null, out why);
            Check("calls_two_types_of_one_name", m == null && why.Contains("RunPilot.Core") && why.Contains("RunPilot.Twin"), why);

            // An assembly that only forwards to where a type lives now answers for it too: the game's Assembly-CSharp does
            // that for every type of RoR2.dll. It is one type.
            var forwards = Assembly.Load("netstandard");
            var lives = typeof(System.Text.StringBuilder).Assembly;
            var t = CallTargets.FindType("System.Text.StringBuilder", new[] { forwards, lives }, (name, x) => null, out why);
            Check("calls_a_forwarded_type_is_one_type", forwards != lives && t == typeof(System.Text.StringBuilder), why);
        }

        /// <summary>An assembly with a RunPilot.Core.Json of its own, as the guard is one: it compiles Json.cs in.</summary>
        static Assembly Twin()
        {
            var twin = AssemblyBuilder.DefineDynamicAssembly(new AssemblyName("RunPilot.Twin"), AssemblyBuilderAccess.Run);
            twin.DefineDynamicModule("RunPilot.Twin").DefineType("RunPilot.Core.Json", TypeAttributes.Public).CreateType();
            return twin;
        }

        static void InlineRows()
        {
            bool May(Type t, string name) { return CallTargets.MayBeInlined(t.GetMethod(name)); }
            Check("inline_tiny", May(typeof(Short), "Tiny"));
            Check("inline_forced", May(typeof(Short), "Forced"));
            Check("inline_sealed_override", May(typeof(Tight), "Tiny"));
            Check("inline_not_long", !May(typeof(Short), "Long"));
            Check("inline_not_when_told_not_to", !May(typeof(Short), "Kept"));
            Check("inline_not_with_a_handler", !May(typeof(Short), "Guarded"));
            Check("inline_virtual", May(typeof(Loose), "Tiny"));          // into an override that calls its base
        }

        static CallSpec Parse(string methods, params string[] presets)
        {
            return CallSpec.Parse(methods == null ? null : (JsonArray)Json.Parse(methods), presets.Length == 0 ? null : presets[0] == "" ? new string[0] : presets);
        }

        static void ArgRows()
        {
            var spec = Parse("[{\"as\":\"shots\",\"type\":\"A.B/C\",\"method\":\"Go\"},{\"as\":\"more\",\"type\":\"A.B+C\",\"method\":\"Go\",\"params\":[\"A.B+C\",\"System.Int32\"]}]", "sounds");
            Check("calls_args", spec.Methods.Length == 2 && spec.CountSounds && spec.Methods[0].As == "shots" && spec.Methods[0].Type == "A.B+C"
                && spec.Methods[0].Params == null && spec.Methods[1].Params.SequenceEqual(new[] { "A.B/C", "System.Int32" }),
                spec.Methods.Length == 0 ? "no methods" : spec.Methods[0].Type + " " + spec.Methods[0].Method);
            Check("calls_args_empty_lists", Parse("[]").Methods.Length == 0 && !Parse("[]").CountSounds && Parse(null, "").Methods.Length == 0 && Parse(null, "sounds").CountSounds);

            string item = "{\"as\":\"a\",\"type\":\"T\",\"method\":\"M\"}";
            var bad = new (string, string, string[])[]
            {
                ("nothing", null, new string[0]),
                ("not_an_object", "[1]", new string[0]),
                ("no_name", "[{\"type\":\"T\",\"method\":\"M\"}]", new string[0]),
                ("bad_name", "[{\"as\":\"My Shots\",\"type\":\"T\",\"method\":\"M\"}]", new string[0]),
                ("twice_the_same_name", "[" + item + "," + item + "]", new string[0]),
                ("the_presets_name", "[{\"as\":\"sounds\",\"type\":\"T\",\"method\":\"M\"}]", new string[0]),
                ("no_type", "[{\"as\":\"a\",\"method\":\"M\"}]", new string[0]),
                ("empty_type", "[{\"as\":\"a\",\"type\":\"\",\"method\":\"M\"}]", new string[0]),
                ("type_with_assembly", "[{\"as\":\"a\",\"type\":\"T, Asm\",\"method\":\"M\"}]", new string[0]),
                ("no_method", "[{\"as\":\"a\",\"type\":\"T\"}]", new string[0]),
                ("params_not_names", "[{\"as\":\"a\",\"type\":\"T\",\"method\":\"M\",\"params\":[1]}]", new string[0]),
                ("unknown_key", "[{\"as\":\"a\",\"type\":\"T\",\"method\":\"M\",\"parms\":[]}]", new string[0]),
                ("unknown_preset", "[]", new[] { "effects" }),
                ("too_many", "[" + string.Join(",", Enumerable.Range(0, CallSpec.MaxMethods + 1).Select(i => item.Replace("\"a\"", "\"a" + i + "\""))) + "]", new string[0]),
            };
            foreach (var (name, methods, presets) in bad)
                Check("calls_args_refused_" + name, Throws<ApiException>(() => Parse(methods, presets), e => e.Kind == ErrorKind.InvalidRequest && e.Data is JsonObject), "it was taken");
        }
    }
}
