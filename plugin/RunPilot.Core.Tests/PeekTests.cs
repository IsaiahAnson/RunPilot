using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using RunPilot.Core;
using static RunPilot.Core.Tests.T;

namespace UnityEngine.Sim
{
    /// <summary>Stands in for a Unity object: it has a name, and it can be gone while a field still points at it.</summary>
    public class Obj
    {
        readonly string label;
        public bool Gone;
        public Obj(string label) { this.label = label; }
        public string Label() { return label; }
    }

    /// <summary>Stands in for a game object.</summary>
    public sealed class Holder : Obj
    {
        public readonly object[] Parts;
        public Holder(params object[] parts) : base("body") { Parts = parts; }
    }

    public struct Vec { public float x, y, z; }

    /// <summary>Stands in for a Color32: its four bytes, and the same four once more as one number.</summary>
    [StructLayout(LayoutKind.Explicit)]
    public struct Tint
    {
        [FieldOffset(0)] int rgba;
        [FieldOffset(0)] public byte r;
        [FieldOffset(1)] public byte g;
        [FieldOffset(2)] public byte b;
        [FieldOffset(3)] public byte a;
        public Tint(int rgba) : this() { this.rgba = rgba; }
    }
}

// What hangs on it. These have a mod's namespace, so the real rules on types hold for them.
namespace SomeMod.Sim
{
    using UnityEngine.Sim;

    public enum Mood { Calm, Angry }
    public enum Rank : byte { Low, High }
    [Flags] public enum Marks { None = 0, One = 1, Two = 2 }
    public struct Spot { public float x, y, z; }
    public struct Cache { public Motor motor; public Spot spot; public int n; }

    public class Motor : Obj
    {
        public float mass = 100;
        float speed = 2.5f;
        public Motor(string label) : base(label) { }
        public float Speed { get { return speed; } }
    }

    public sealed class FastMotor : Motor { public FastMotor(string label) : base(label) { } }
    public class State { public float age = 0.25f; public Machine outer; public string Name { get; private set; } = "walk"; }
    public sealed class Walk : State { public int steps = 7; }

    public class Machine : Obj
    {
        static int machines = 3;
        public string customName;
        public Cache common;
        public Holder owner;
        State state;
        public Machine(string name, State state) : base("body") { customName = name; this.state = state; }
        public static int Computed { get { throw new Exception("a property was called"); } }
        public int Count() { return machines; }
    }

    public class Skill : Obj
    {
        public string skillName;
        public int stock = 2;
        public Skill(string name) : base("body") { skillName = name; }
    }

    public class NetworkUser : Obj { public ulong id = 76561190000000001; public NetworkUser() : base("Somebody's name") { } }
    public class SaveSystemThing { public int n = 1; }
    public class AutoThing : SaveSystemThing { public int more = 2; }
    public class ListOfMine : List<int> { public int own = 4; }
    public class Open<T> { public static int n = 1; }
    public class Older { public int n = 1; public string Label { get; set; } = "old"; }

    public sealed class Newer : Older
    {
        public new int n = 2;
        public new string Label { get { throw new Exception("a property was called"); } }
    }

    /// <summary>One of everything a field can hold. The 17 digits are no account's.</summary>
    public class Values
    {
        public bool yes = true;
        public sbyte tiny = -3;
        public long big = -9007199254740991;
        public float half = 0.5f, tenth = 0.1f;
        public double nan = double.NaN, inf = double.PositiveInfinity;
        public decimal money = 12.5m;
        public char letter = 'q';
        public string text = "hello", none = null, endless = new string('b', 500);
        public string dashed = "a8656119000000000123b, 76561190000000001.", longer = "865611900000000012";
        public string secret = "x the-token-of-this-run-0123456789abcdefghijklm y";
        public string cut = new string('a', 195) + " 76561190000000001";
        public string path = @"C:\Users\Somebody\mods\x.cfg", url = "c:/users/somebody/mods/x.cfg", other = @"C:\Users\Somebody2\x.cfg";
        public ulong id = 76561190000000001, longerId = 865611900000000012;
        public long idAsLong = -76561190000000001;
        public double idAsDouble = 76561190000000001;
        public ulong[] ids = { 5, 76561190000000001 };
        public Mood mood = Mood.Angry;
        public Marks marks = Marks.One | Marks.Two;
        public int? maybe = 4, not = null;
        public object boxed = 12;
        public Spot spot = new Spot { x = 1, y = 2.5f, z = -3 };
        public Vec vec = new Vec { x = 4, y = 5, z = 6 };
        public int[] numbers = Enumerable.Range(0, 25).ToArray();
        public int[,] grid = new int[2, 3];
        public int[][] rows = { new[] { 1, 2 }, new[] { 3 } };
        public List<string> words = new List<string> { "a", null, "c" };
        public List<Motor> motors = new List<Motor> { new Motor("left"), null, new FastMotor("right") { Gone = true } };
        public ListOfMine mine = new ListOfMine { 1, 2 };
        public Dictionary<string, int> map = new Dictionary<string, int> { { "a", 1 } };
        public Motor gone = new Motor("old") { Gone = true };
        public byte[] ticket = new byte[] { 20, 0, 0, 0 }.Concat(BitConverter.GetBytes(76561190000000001)).ToArray();
    }

    public class Colors
    {
        public Tint tint = new Tint(0x281E140A);
        public Tint[] tints = { new Tint(1), new Tint(0x0100) };
    }

    /// <summary>What has rules of its own.</summary>
    public class Others
    {
        public NetworkUser user = new NetworkUser(), nobody = null;
        public List<NetworkUser> users = new List<NetworkUser> { new NetworkUser() };
        public SaveSystemThing save = new SaveSystemThing();
        public AutoThing thing = new AutoThing();
        public Newer newer = new Newer();
        public Action act = () => throw new Exception("a delegate was called");
    }

    public class Wide { public int a1, a2, a3, a4, a5, a6, a7, a8, a9, b1, b2, b3, b4, b5, b6, b7, b8, b9, c1, c2, c3, c4, c5, c6, c7, c8, c9; }
    public class Wider : Wide { public int d1, d2, d3, d4, d5, d6, d7, d8, d9, e1, e2, e3, e4, e5, e6, e7, e8, e9; }

    /// <summary>Every way to run code by looking at an object. None of it may run.</summary>
    public class Trap : IEnumerable<int>, IFormattable, IConvertible
    {
        public static int Ran;
        int[] inner = { 1, 2 };
        public int Auto { get; set; } = 8;
        public int Computed { get { Ran++; return inner.Length; } }
        public int this[int i] { get { Ran++; return i; } }
        public override string ToString() { Ran++; return "trap"; }
        public override bool Equals(object other) { Ran++; return true; }
        public override int GetHashCode() { Ran++; return 1; }
        public static bool operator ==(Trap a, object b) { Ran++; return true; }
        public static bool operator !=(Trap a, object b) { Ran++; return false; }
        public IEnumerator<int> GetEnumerator() { Ran++; yield break; }
        IEnumerator IEnumerable.GetEnumerator() { Ran++; return null; }
        public string ToString(string f, IFormatProvider p) { Ran++; return ""; }
        TypeCode IConvertible.GetTypeCode() { Ran++; return TypeCode.Int32; }
        bool IConvertible.ToBoolean(IFormatProvider p) { Ran++; return true; }
        byte IConvertible.ToByte(IFormatProvider p) { Ran++; return 0; }
        char IConvertible.ToChar(IFormatProvider p) { Ran++; return 'a'; }
        DateTime IConvertible.ToDateTime(IFormatProvider p) { Ran++; return default; }
        decimal IConvertible.ToDecimal(IFormatProvider p) { Ran++; return 0; }
        double IConvertible.ToDouble(IFormatProvider p) { Ran++; return 0; }
        short IConvertible.ToInt16(IFormatProvider p) { Ran++; return 0; }
        int IConvertible.ToInt32(IFormatProvider p) { Ran++; return 0; }
        long IConvertible.ToInt64(IFormatProvider p) { Ran++; return 0; }
        sbyte IConvertible.ToSByte(IFormatProvider p) { Ran++; return 0; }
        float IConvertible.ToSingle(IFormatProvider p) { Ran++; return 0; }
        string IConvertible.ToString(IFormatProvider p) { Ran++; return ""; }
        object IConvertible.ToType(Type t, IFormatProvider p) { Ran++; return null; }
        ushort IConvertible.ToUInt16(IFormatProvider p) { Ran++; return 0; }
        uint IConvertible.ToUInt32(IFormatProvider p) { Ran++; return 0; }
        ulong IConvertible.ToUInt64(IFormatProvider p) { Ran++; return 0; }
    }

    public class Traps
    {
        public Trap one = new Trap();
        public Trap[] many = { new Trap(), new Trap() };
        public List<Trap> list = new List<Trap> { new Trap() };
    }

    public class Plugin
    {
        public const int Version = 12;
        public const Mood Temper = Mood.Angry;
        public static List<string> queue = new List<string> { "first", "second" };
        public static Rank[] ranks = { Rank.High, Rank.Low };
        static int hidden = 42;
        public int own = hidden;
        public static Plugin Instance { get; private set; } = new Plugin();
    }

    public static class Asleep
    {
        public const string Name = "asleep";
        public static int N;
        static Asleep() { Woken.Yes = true; N = 1; }
    }

    public static class Woken { public static bool Yes; }
}

namespace RunPilot.Core.Tests
{
    using SomeMod.Sim;
    using UnityEngine.Sim;

    /// <summary>state.peek: the path, the walk along it, what it answers, and what it never touches.</summary>
    [Suite("core")]
    public static class PeekTests
    {
        const string Token = "the-token-of-this-run-0123456789abcdefghijklm", Home = @"C:\Users\Somebody";
        const string Account = "it has to do with saves, the user profile, the platform account or signing in to a server";

        sealed class World : IPeekWorld
        {
            public object[] Parts(object value) { return (value as Holder)?.Parts; }

            public bool Named(object value, out string name)
            {
                var o = value as Obj;
                name = o == null || o.Gone ? null : o.Label();
                return o != null;
            }

            public string Called(object part) { return (part as Machine)?.customName ?? (part as Skill)?.skillName; }

            /// <summary>The real rules. This assembly's own name would put everything in it off limits.</summary>
            public string OffLimits(Type type)
            {
                string from = type.Namespace == "SomeMod.Sim" ? "SomeMod" : type.Namespace == "UnityEngine.Sim" ? "UnityEngine" : null;
                return from == null ? Core.OffLimits.Why(type) : Core.OffLimits.Why(from, type.FullName) ?? Core.OffLimits.WhyBase(type);
            }

            public string NotReady(Type type) { return type == typeof(Asleep) ? "its static constructor hasn't run" : null; }
        }

        static readonly Peeker peeker = new Peeker(new World(), Token, Home);
        static readonly Values values = new Values();
        static readonly Others others = new Others();

        static Holder Body()
        {
            var walk = new Walk();
            var body = new Machine("Body", walk);
            walk.outer = body;
            body.common = new Cache { motor = new FastMotor("body"), spot = new Spot { x = 1 }, n = 4 };
            body.owner = new Holder(new Skill("Primary"), new Skill("Special"), new Skill("Special"), body, new Machine("Weapon", null),
                new FastMotor("body"), new NetworkUser(), null);
            return body.owner;
        }

        static JsonObject Read(object from, string path) { return peeker.Read(from, PeekPath.Parse(path)); }

        static JsonObject Static(Type type, string path) { return peeker.ReadStatic(type, PeekPath.Parse(path)); }

        static void Says(string name, string want, JsonObject answer) { Equal(name, want, answer.ToString()); }

        /// <summary>One row: the whole answer is this type and this value.</summary>
        static void Value(string name, string type, string value, JsonObject answer)
        {
            Says(name, "{\"type\":\"" + type + "\",\"value\":" + value + "}", answer);
        }

        /// <summary>One row: there is no value, and the reason holds every one of these.</summary>
        static void None(string name, JsonObject answer, params string[] says)
        {
            string why = answer.Str("why");
            Check(name, why != null && says.All(why.Contains) && !answer.Has("value") && !answer.Has("fields"), answer.ToString());
        }

        public static void Run()
        {
            PathRows();
            WalkRows();
            ComponentRows();
            NoValueRows();
            StaticRows();
            ValueRows();
            ListRows();
            FieldRows();
            MaskRows();
            NothingRuns();
        }

        static void PathRows()
        {
            string Text(string path)
            {
                return string.Join("|", PeekPath.Parse(path).Select(h => h.Name + string.Concat(h.Keys.Select(k => "<" + k + ">"))));
            }
            Equal("peek_path_hops", "Machine<Body>|state", Text("Machine[Body].state"));
            Equal("peek_path_one", "a", Text("a"));
            Equal("peek_path_indexes", "grid<1><2>|x", Text("grid[1][2].x"));
            Equal("peek_path_odd_names", "<state>k__BackingField|_a1", Text("<state>k__BackingField._a1"));
            Equal("peek_path_key_with_dot_and_space", "Machine<My State.2>|state", Text("Machine[My State.2].state"));
            Equal("peek_path_eight", 8, PeekPath.Parse("a.b.c.d.e.f.g.h").Length);
            foreach (var bad in new[] { null, "", ".a", "a.", "a..b", "a[", "a]", "a[]", "[0]", "a[0]b", "a[[0]]", "a b", "a.b.c.d.e.f.g.h.i",
                "a[0][0][0][0][0][0][0][0]", new string('a', 301) })
            {
                string name = bad == null ? "null" : bad.Length > 30 ? "long" : "'" + bad + "'";
                Check("peek_path_bad " + name, Throws<ApiException>(() => PeekPath.Parse(bad),
                    e => e.Kind == ErrorKind.InvalidRequest && e.Data is JsonObject d && d.Str("arg") == "path" && d.Str("want") != null), "it was taken");
            }
        }

        static void WalkRows()
        {
            var body = Body();
            Says("peek_state", "{\"type\":\"SomeMod.Sim.Walk\",\"value\":{\"type\":\"SomeMod.Sim.Walk\"},\"fields\":{\"steps\":7,\"age\":0.25,"
                + "\"outer\":{\"type\":\"SomeMod.Sim.Machine\",\"object\":\"body\"},\"Name\":\"walk\"}}", Read(body, "Machine[Body].state"));
            Value("peek_private_field_of_a_base", "System.Single", "2.5", Read(body, "FastMotor.speed"));
            Value("peek_auto_property", "System.String", "\"walk\"", Read(body, "Machine[Body].state.Name"));
            Value("peek_backing_field", "System.String", "\"walk\"", Read(body, "Machine[Body].state.<Name>k__BackingField"));
            Value("peek_through_a_struct", "System.Single", "100", Read(body, "Machine[Body].common.motor.mass"));
            Value("peek_there_and_back", "System.String", "\"Body\"", Read(body, "Machine[Body].state.outer.customName"));
            Value("peek_through_a_game_object", "System.Single", "100", Read(body, "Machine[Body].owner.Motor.mass"));
            Value("peek_a_game_object", "UnityEngine.Sim.Holder", "{\"type\":\"UnityEngine.Sim.Holder\",\"object\":\"body\"}", Read(body, "Machine[Body].owner"));
            Value("peek_the_newer_of_two_fields", "System.Int32", "2", Read(others, "newer.n"));
            Value("peek_a_number_of_a_vector", "System.Single", "5", Read(values, "vec.y"));
            Value("peek_null", "SomeMod.Sim.State", "null", Read(body, "Machine[Weapon].state"));
            Value("peek_array_item", "System.Int32", "24", Read(values, "numbers[24]"));
            Value("peek_item_of_an_item", "System.Int32", "2", Read(values, "rows[0][1]"));
            Value("peek_field_of_an_item", "System.Single", "100", Read(values, "motors[0].mass"));
            Value("peek_null_item", "System.String", "null", Read(values, "words[1]"));
        }

        static void ComponentRows()
        {
            var body = Body();
            Value("peek_component_by_number", "System.String", "\"Weapon\"", Read(body, "Machine[1].customName"));
            Value("peek_component_by_name", "System.Int32", "4", Read(body, "Machine[body].common.n"));
            Value("peek_component_by_skill_name", "System.Int32", "2", Read(body, "Skill[Primary].stock"));
            Says("peek_component_by_its_base", "{\"type\":\"SomeMod.Sim.FastMotor\",\"value\":{\"type\":\"SomeMod.Sim.FastMotor\",\"object\":\"body\"},"
                + "\"fields\":{\"mass\":100,\"speed\":2.5}}", Read(body, "Motor"));
            None("peek_which_component", Read(body, "Machine.state"), "2 Machine", "Body, Weapon", "[name]");
            None("peek_no_such_component", Read(body, "Motr.mass"), "no component Motr", "FastMotor");
            None("peek_no_component_called_that", Read(body, "Machine[Bod].state"), "no Machine is called Bod", "Body, Weapon");
            None("peek_no_component_with_that_number", Read(body, "Machine[2].state"), "no Machine[2]", "there are 2");
            None("peek_two_components_called_that", Read(body, "Skill[Special].stock"), "2 Skill are called Special", "number");
            None("peek_component_without_a_name", Read(body, "Motor[fast].mass"), "no Motor is called fast");
            None("peek_component_takes_one_key", Read(body, "Machine[Body][0].state"), "one name or number");
            None("peek_component_off_limits", Read(body, "NetworkUser.id"), "NetworkUser is a SomeMod.Sim.NetworkUser, and that is off limits: " + Account);
        }

        static void NoValueRows()
        {
            var body = Body();
            None("peek_stops_at_null", Read(body, "Machine[Weapon].state.age"), "Machine[Weapon].state is null");
            None("peek_item_of_null", Read(values, "none[0]"), "none is null");
            None("peek_stops_at_gone", Read(values, "gone.mass"), "gone was destroyed");
            None("peek_no_such_field", Read(body, "Machine[Body].state.agee"), "SomeMod.Sim.Walk has no field agee", "age");
            None("peek_computed", Read(body, "Motor.Speed"), "SomeMod.Sim.Motor.Speed is computed, not read");
            None("peek_computed_hides_an_older_one", Read(others, "newer.Label"), "SomeMod.Sim.Newer.Label is computed, not read");
            None("peek_field_of_an_engine_type", Read(body, "Machine[Body].Gone"), "UnityEngine.Sim.Obj.Gone is off limits: it's part of Unity");
            None("peek_static_from_an_object", Read(body, "Machine[Body].machines"), "machines is static", "of: SomeMod.Sim.Machine");
            None("peek_static_property_from_an_object", Read(body, "Machine[Body].Computed"), "computed, not read");
            None("peek_field_of_a_number", Read(values, "half.x"), "half is a System.Single, and that has no fields");
            None("peek_field_of_a_text", Read(values, "text.Length"), "text is a System.String, and that has no fields");
            None("peek_field_of_an_enum", Read(values, "mood.value__"), "mood is a SomeMod.Sim.Mood, and that has no fields");
            None("peek_field_of_a_list", Read(values, "words._size"), "words is a list", "words[0]");
            None("peek_item_out_of_range", Read(values, "words[3]"), "words[3]", "3 items");
            None("peek_item_by_name", Read(values, "words[first]"), "words[first]", "a whole number from 0");
            None("peek_item_below_0", Read(values, "words[-1]"), "a whole number from 0");
            None("peek_item_of_an_object", Read(values, "spot[0]"), "spot is a SomeMod.Sim.Spot, not an array or a List");
            None("peek_item_of_a_list_of_its_own_kind", Read(values, "mine[0]"), "not an array or a List");
            None("peek_item_of_two_dimensions", Read(values, "grid[0]"), "grid has 2 dimensions");
            None("peek_into_an_account", Read(others, "user.id"), "user is a SomeMod.Sim.NetworkUser, and that is off limits: " + Account);
            None("peek_into_an_account_in_a_list", Read(others, "users[0].id"), "users[0] is a SomeMod.Sim.NetworkUser, and that is off limits: " + Account);
            None("peek_into_a_save", Read(others, "save.n"), "off limits: " + Account);
            None("peek_into_what_derives_from_a_save", Read(others, "thing.more"), "off limits: it derives from SaveSystemThing");
            None("peek_into_dotnet", Read(values, "map._count"), "off limits: it's part of .NET");
            Says("peek_ends_off_limits", "{\"type\":\"SomeMod.Sim.NetworkUser\",\"why\":\"user is a SomeMod.Sim.NetworkUser, and that is off limits: "
                + Account + "\"}", Read(others, "user"));
        }

        static void StaticRows()
        {
            Value("peek_static", "System.Int32", "3", Static(typeof(Machine), "machines"));
            Value("peek_static_item", "System.String", "\"second\"", Static(typeof(Plugin), "queue[1]"));
            Value("peek_static_auto_property", "System.Int32", "42", Static(typeof(Plugin), "Instance.own"));
            Value("peek_constant", "System.Int32", "12", Static(typeof(Plugin), "Version"));
            Value("peek_constant_of_an_enum", "SomeMod.Sim.Mood", "\"Angry\"", Static(typeof(Plugin), "Temper"));
            Value("peek_static_of_a_closed_generic", "System.Int32", "1", Static(typeof(Open<int>), "n"));
            None("peek_static_of_an_open_generic", Static(typeof(Open<>), "n"), "SomeMod.Sim.Open`1 is generic");
            None("peek_static_computed", Static(typeof(Machine), "Computed"), "SomeMod.Sim.Machine.Computed is computed, not read");
            None("peek_instance_field_of_a_type", Static(typeof(Plugin), "own"), "own isn't static");
            None("peek_static_missing", Static(typeof(Plugin), "queu"), "SomeMod.Sim.Plugin has no static field queu", "queue");
            None("peek_static_off_limits", Static(typeof(NetworkUser), "id"), "SomeMod.Sim.NetworkUser is off limits: " + Account);
            None("peek_static_constructor_waits", Static(typeof(Asleep), "N"), "SomeMod.Sim.Asleep.N can't be read: its static constructor hasn't run");
            Value("peek_constant_needs_no_constructor", "System.String", "\"asleep\"", Static(typeof(Asleep), "Name"));
            Check("peek_runs_no_static_constructor", !Woken.Yes);
        }

        static void ValueRows()
        {
            foreach (var (field, want) in new[]
            {
                ("yes", "true"), ("tiny", "-3"), ("big", "-9007199254740991"), ("half", "0.5"), ("tenth", "0.1"), ("nan", "\"NaN\""),
                ("inf", "\"Infinity\""), ("money", "12.5"), ("letter", "\"q\""), ("text", "\"hello\""), ("mood", "\"Angry\""),
                ("marks", "\"One, Two\""), ("maybe", "4"), ("boxed", "12"), ("spot", "[1,2.5,-3]"), ("vec", "[4,5,6]"),
            })
                Equal("peek_value " + field, want, Read(values, field)["value"].ToString());
            var colors = new Colors();
            Value("peek_a_color_of_bytes", "UnityEngine.Sim.Tint", "[10,20,30,40]", Read(colors, "tint"));
            Value("peek_a_byte_of_a_color", "System.Byte", "20", Read(colors, "tint.g"));
            Equal("peek_a_list_of_colors", "[[1,0,0,0],[0,1,0,0]]", Read(colors, "tints")["value"].ToString());
            Equal("peek_a_boxed_number_has_its_own_type", "System.Int32", Read(values, "boxed").Str("type"));
            Value("peek_a_null_has_the_fields_type", "System.Nullable`1<System.Int32>", "null", Read(values, "not"));
            Value("peek_a_null_text", "System.String", "null", Read(values, "none"));
            Value("peek_nobody", "SomeMod.Sim.NetworkUser", "null", Read(others, "nobody"));
            Says("peek_gone", "{\"type\":\"SomeMod.Sim.Motor\",\"value\":null,\"gone\":true}", Read(values, "gone"));
        }

        static void ListRows()
        {
            var numbers = Read(values, "numbers");
            Check("peek_a_long_list_is_cut", numbers.Arr("value")?.Count == Peeker.MaxItems && numbers.Num("count") == 25 && numbers.Has("truncated")
                && numbers.Str("type") == "System.Int32[]", numbers.ToString());
            Says("peek_list", "{\"type\":\"System.Collections.Generic.List`1<System.String>\",\"value\":[\"a\",null,\"c\"],\"count\":3}", Read(values, "words"));
            Says("peek_list_of_objects", "{\"type\":\"System.Collections.Generic.List`1<SomeMod.Sim.Motor>\",\"value\":["
                + "{\"type\":\"SomeMod.Sim.Motor\",\"object\":\"left\"},null,{\"type\":\"SomeMod.Sim.FastMotor\",\"gone\":true}],\"count\":3}", Read(values, "motors"));
            Says("peek_list_of_lists", "{\"type\":\"System.Int32[][]\",\"value\":[{\"type\":\"System.Int32[]\",\"count\":2},{\"type\":\"System.Int32[]\",\"count\":1}],\"count\":2}",
                Read(values, "rows"));
            Says("peek_list_of_accounts", "{\"type\":\"System.Collections.Generic.List`1<SomeMod.Sim.NetworkUser>\",\"value\":[{\"type\":\"SomeMod.Sim.NetworkUser\"}],\"count\":1}",
                Read(others, "users"));
            Value("peek_table", "System.Int32[0...,0...]", "{\"type\":\"System.Int32[0...,0...]\",\"count\":6}", Read(values, "grid"));
        }

        static void FieldRows()
        {
            Says("peek_struct", "{\"type\":\"SomeMod.Sim.Cache\",\"value\":{\"type\":\"SomeMod.Sim.Cache\"},\"fields\":{"
                + "\"motor\":{\"type\":\"SomeMod.Sim.FastMotor\",\"object\":\"body\"},\"spot\":[1,0,0],\"n\":4}}", Read(Body(), "Machine[Body].common"));
            Equal("peek_fields_one_of_two_names", "{\"n\":2}", Read(others, "newer").Obj("fields")?.ToString());
            Equal("peek_fields_with_rules", "{\"user\":{\"type\":\"SomeMod.Sim.NetworkUser\"},\"nobody\":null,"
                + "\"users\":{\"type\":\"System.Collections.Generic.List`1<SomeMod.Sim.NetworkUser>\",\"count\":1},"
                + "\"save\":{\"type\":\"SomeMod.Sim.SaveSystemThing\"},\"thing\":{\"type\":\"SomeMod.Sim.AutoThing\"},"
                + "\"newer\":{\"type\":\"SomeMod.Sim.Newer\"},\"act\":{\"type\":\"System.Action\"}}", Read(new Holder(others), "Others").Obj("fields")?.ToString());
            var fields = Read(new Holder(values), "Values").Obj("fields") ?? new JsonObject();
            foreach (var (field, want) in new[]
            {
                ("numbers", "{\"type\":\"System.Int32[]\",\"count\":25}"), ("mine", "{\"type\":\"SomeMod.Sim.ListOfMine\"}"),
                ("map", "{\"type\":\"System.Collections.Generic.Dictionary`2<System.String,System.Int32>\"}"),
                ("gone", "{\"type\":\"SomeMod.Sim.Motor\",\"gone\":true}"), ("vec", "[4,5,6]"), ("tenth", "0.1"),
            })
                Equal("peek_field " + field, want, fields[field].ToString());
            var wide = Read(new Holder(new Wider()), "Wide");
            Check("peek_fields_are_cut", wide.Obj("fields")?.Count == Peeker.MaxFields && wide.Has("truncated"), wide.Obj("fields")?.Count + " fields");
        }

        static void MaskRows()
        {
            foreach (var (field, want) in new[]
            {
                ("dashed", "\"a8656119000000000123b, <17 digits>.\""), ("longer", "\"865611900000000012\""), ("secret", "\"x <token> y\""),
                ("path", "\"%USERPROFILE%\\\\mods\\\\x.cfg\""), ("url", "\"%USERPROFILE%/mods/x.cfg\""), ("other", "\"C:\\\\Users\\\\Somebody2\\\\x.cfg\""),
                ("id", "\"<17 digits>\""), ("idAsLong", "\"<17 digits>\""), ("idAsDouble", "\"<17 digits>\""), ("ids", "[5,\"<17 digits>\"]"),
                ("longerId", "\"865611900000000012\""),                 // more digits than a JSON number keeps
            })
                Equal("peek_mask " + field, want, Read(values, field)["value"].ToString());
            // An id is eight bytes of a ticket, and nothing in a row of small numbers says so.
            var ticket = Read(values, "ticket");
            None("peek_no_bytes_in_a_row", ticket, "ticket is a list of bytes", "ticket[0]");
            Check("peek_bytes_are_counted", ticket.Str("type") == "System.Byte[]" && ticket.Num("count") == 12, ticket.ToString());
            Value("peek_one_byte", "System.Byte", "20", Read(values, "ticket[0]"));
            Says("peek_names_that_are_bytes", "{\"type\":\"SomeMod.Sim.Rank[]\",\"value\":[\"High\",\"Low\"],\"count\":2}", Static(typeof(Plugin), "ranks"));
            Equal("peek_field ticket", "{\"type\":\"System.Byte[]\",\"count\":12}", Read(new Holder(values), "Values").Obj("fields")?["ticket"].ToString());
            string cut = Read(values, "cut").Str("value");
            Check("peek_masks_before_it_cuts", cut != null && cut.Length == Peeker.MaxText && !cut.Contains("76"), cut);
            var endless = Read(values, "endless");
            Check("peek_long_text_is_cut", endless.Str("value")?.Length == Peeker.MaxText && endless.Has("truncated"), endless.ToString());
            string all = Read(new Holder(values), "Values").ToString();
            Check("peek_masks_fields", all.Contains("<token>") && !all.Contains(Token) && !all.Contains("76561190000000001") && !all.Contains("Somebody\\"), all);
            string people = Read(Body(), "NetworkUser").ToString() + Read(others, "user") + Read(others, "users") + Read(new Holder(others), "Others");
            Check("peek_tells_no_persons_name", people.Contains("NetworkUser") && !people.Contains("Somebody's name"), people);
        }

        static void NothingRuns()
        {
            Trap.Ran = 0;
            var traps = new Holder(new Traps());
            Says("peek_trap", "{\"type\":\"SomeMod.Sim.Trap\",\"value\":{\"type\":\"SomeMod.Sim.Trap\"},\"fields\":{"
                + "\"inner\":{\"type\":\"System.Int32[]\",\"count\":2},\"Auto\":8}}", Read(traps, "Traps.one"));
            foreach (var path in new[] { "Traps", "Traps.one.inner", "Traps.one.Auto", "Traps.many", "Traps.many[1]", "Traps.list", "Traps.list[0].Auto",
                "Traps.one.Computed", "Traps.one[0]", "Traps.one.Item", "Traps.nothing" })
                Read(traps, path);
            Read(new Holder(new Trap(), new Trap()), "Trap[0].Auto");
            Read(new Holder(new Trap(), new Trap()), "Trap[x].Auto");
            Check("peek_runs_nothing", Trap.Ran == 0, Trap.Ran + " calls");
        }
    }
}
