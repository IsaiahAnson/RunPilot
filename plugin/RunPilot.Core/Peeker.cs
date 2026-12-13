using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;

namespace RunPilot.Core
{
    /// <summary>What a walk along a state.peek path has to ask the game.</summary>
    public interface IPeekWorld
    {
        /// <summary>The components of a game object, or null when the value isn't one.</summary>
        object[] Parts(object value);

        /// <summary>True for one of the engine's objects. name is null once it was destroyed.</summary>
        bool Named(object value, out string name);

        /// <summary>What a component is called among others of its type, or null when it has no such name.</summary>
        string Called(object part);

        /// <summary>Why no field of this type is read, or null.</summary>
        string OffLimits(Type type);

        /// <summary>Why a static field of this type can't be read without running its static constructor, or null.</summary>
        string NotReady(Type type);
    }

    /// <summary>Reads fields along a path, for state.peek (PROTOCOL section 4.3). An answer is {type, value}, with more about
    /// a list or an object, or a reason under why and no value. No code of the game or of a mod runs: no property, method,
    /// operator, ToString or static constructor. What is off limits is named by its type and not read, wherever the path
    /// meets it.</summary>
    public sealed class Peeker
    {
        /// <summary>How much an answer shows of a list, an object and a text. truncated says that something was left out.</summary>
        public const int MaxItems = 20, MaxFields = 40, MaxText = 200;

        const BindingFlags Own = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly;
        const string AccountId = "<17 digits>";

        static readonly Regex SeventeenDigits = new Regex("(?<![0-9])[0-9]{17}(?![0-9])");

        static readonly string[] Axes = { "x", "y", "z", "w", "r", "g", "b", "a", "m_X", "m_Y", "m_Z" };

        /// <summary>Ends a walk that comes to no value.</summary>
        sealed class Stop : Exception
        {
            public Stop(string why) : base(why) { }
        }

        /// <summary>Where a walk is: a value, the type it was declared with, and the path to it.</summary>
        struct Place
        {
            public object Value;
            public Type Declared;
            public string At;
        }

        readonly IPeekWorld world;
        readonly string token;
        readonly Regex home;
        bool cut;

        /// <summary>token and home, the folder with the user's name in it, are masked in every text.</summary>
        public Peeker(IPeekWorld world, string token, string home)
        {
            this.world = world;
            this.token = token;
            if (!string.IsNullOrEmpty(home))
                this.home = new Regex(Regex.Escape(home).Replace(@"\\", @"[\\/]+") + "(?![A-Za-z0-9_])", RegexOptions.IgnoreCase);
        }

        /// <summary>From an object. On a game object the first name is a component's.</summary>
        public JsonObject Read(object from, PeekHop[] path)
        {
            return Answer(() => path.Aggregate(new Place { Value = from }, Step));
        }

        /// <summary>From a static field of the type, which the first name is.</summary>
        public JsonObject ReadStatic(Type type, PeekHop[] path)
        {
            return Answer(() => path.Skip(1).Aggregate(Static(type, path[0]), Step));
        }

        JsonObject Answer(Func<Place> walk)
        {
            var o = new JsonObject();
            cut = false;
            try { Show(o, walk()); }
            catch (Stop e) { o["why"] = new JsonString(Masked(e.Message)); }
            catch (Exception e) { o["why"] = new JsonString(Masked("it can't be read: " + e.GetType().Name + ": " + e.Message)); }
            if (cut) o["truncated"] = JsonBool.True;
            return o;
        }

        // ---- the walk ----

        Place Step(Place on, PeekHop hop)
        {
            if (on.Value == null) throw new Stop(on.At + " is null");
            if (Gone(on.Value)) throw new Stop(on.At + " was destroyed");
            var parts = world.Parts(on.Value);
            if (parts != null) return Component(on, parts, hop);
            var type = on.Value.GetType();
            if (IsPlain(type)) throw new Stop(What(on) + ", and that has no fields");
            if (ListOf(on.Value) != null) throw new Stop(on.At + " is a list: take an item of it, as in " + on.At + "[0]");
            string why = Closed(type);
            if (why != null) throw new Stop(What(on) + ", and that is off limits: " + why);
            return Items(FieldOf(type, hop.Name, false), on.Value, Join(on.At, hop.Name), hop.Keys);
        }

        Place Static(Type type, PeekHop hop)
        {
            string why = Closed(type);
            if (why != null) throw new Stop(Name(type) + " is off limits: " + why);
            if (type.ContainsGenericParameters) throw new Stop(Name(type) + " is generic, and each of its types has static fields of its own");
            var field = FieldOf(type, hop.Name, true);
            why = field.IsLiteral ? null : world.NotReady(field.DeclaringType);
            if (why != null) throw new Stop(Name(field.DeclaringType) + "." + hop.Name + " can't be read: " + why);
            return Items(field, null, hop.Name, hop.Keys);
        }

        /// <summary>A field's value, and then an item of it for every key.</summary>
        Place Items(FieldInfo field, object on, string at, string[] keys)
        {
            return keys.Aggregate(new Place { Value = Get(field, on), Declared = field.FieldType, At = at }, Item);
        }

        /// <summary>One of a game object's components, by its type or a type it derives from. Where there are several of them, a
        /// key says which: the name it carries, or its number.</summary>
        Place Component(Place on, object[] parts, PeekHop hop)
        {
            parts = parts.Where(p => p != null).ToArray();
            var found = parts.Where(p => IsA(p.GetType(), hop.Name)).ToArray();
            string at = Join(on.At, hop.Name);
            if (found.Length == 0)
                throw new Stop("there is no component " + at + "; there are " + string.Join(", ", parts.Select(p => p.GetType().Name).Distinct().Take(MaxFields)));
            if (hop.Keys.Length > 1) throw new Stop(at + " takes one name or number");
            if (hop.Keys.Length == 1) found = Pick(found, hop.Name, at, hop.Keys[0]);
            else if (found.Length > 1)
                throw new Stop("there are " + found.Length + " " + at + ": " + Names(found) + "; pick one with " + at + "[name] or " + at + "[number]");
            return new Place { Value = found[0], At = hop.Keys.Length == 0 ? at : at + "[" + hop.Keys[0] + "]" };
        }

        object[] Pick(object[] found, string type, string at, string key)
        {
            if (IsNumber(key, out int i))
            {
                if (i < found.Length) return new[] { found[i] };
                throw new Stop("there is no " + at + "[" + key + "]: there are " + found.Length);
            }
            var named = found.Where(p => world.Called(p) == key).ToArray();
            if (named.Length == 0) named = found.Where(p => string.Equals(world.Called(p), key, StringComparison.OrdinalIgnoreCase)).ToArray();
            if (named.Length == 1) return named;
            if (named.Length == 0) throw new Stop("no " + type + " is called " + key + "; there are " + Names(found));
            throw new Stop(named.Length + " " + type + " are called " + key + "; pick one by its number");
        }

        Place Item(Place on, string key)
        {
            string at = on.At + "[" + key + "]";
            if (on.Value == null) throw new Stop(on.At + " is null");
            var list = ListOf(on.Value);
            if (list == null) throw new Stop(What(on) + ", not an array or a List");
            if (on.Value is Array table && table.Rank > 1) throw new Stop(on.At + " has " + table.Rank + " dimensions, and only one can be indexed");
            if (!IsNumber(key, out int i)) throw new Stop(at + " doesn't work: an item goes by a whole number from 0");
            if (i >= list.Count) throw new Stop("there is no " + at + ": it has " + list.Count + (list.Count == 1 ? " item" : " items"));
            var type = on.Value.GetType();
            return new Place { Value = list[i], Declared = type.IsArray ? type.GetElementType() : type.GetGenericArguments()[0], At = at };
        }

        /// <summary>The field with this name, or the one behind an automatic property; the most derived type's comes first. Any
        /// other member ends the walk, and so does a name that nothing has.</summary>
        FieldInfo FieldOf(Type type, string name, bool isStatic)
        {
            for (var t = type; t != null; t = t.BaseType)
            {
                var field = t.GetField(name, Own) ?? t.GetField("<" + name + ">k__BackingField", Own);
                if (field == null && !t.GetProperties(Own).Any(p => p.Name == name)) continue;
                string full = Name(t) + "." + name, why = Closed(t);
                if (why != null) throw new Stop(full + " is off limits: " + why);
                if (field == null) throw new Stop(full + " is computed, not read");
                if (field.IsStatic == isStatic) return field;
                throw new Stop(isStatic ? name + " isn't static: take it from an object" : name + " is static: ask for it with of: " + Name(t));
            }
            var closest = NameMatch.Closest(name, Fields(type, isStatic).Select(Label));
            throw new Stop(Name(type) + " has no " + (isStatic ? "static " : "") + "field " + name
                + (closest.Length > 0 ? "; closest: " + string.Join(", ", closest) : ""));
        }

        /// <summary>The fields a path can name, of the type and then of those it derives from, in the order they were written.</summary>
        IEnumerable<FieldInfo> Fields(Type type, bool isStatic)
        {
            var taken = new HashSet<string>(StringComparer.Ordinal);       // a more derived type's member hides one with the same name
            for (var t = type; t != null; t = t.BaseType)
            {
                if (Closed(t) != null) continue;
                var fields = t.GetFields(Own);
                foreach (var field in fields.OrderBy(f => f.MetadataToken))
                    if (field.IsStatic == isStatic && !taken.Contains(Label(field))) yield return field;
                taken.UnionWith(fields.Select(Label));
                taken.UnionWith(t.GetProperties(Own).Select(p => p.Name));
            }
        }

        static object Get(FieldInfo field, object on)
        {
            if (!field.IsLiteral) return field.GetValue(on);
            object constant = field.GetRawConstantValue();
            return field.FieldType.IsEnum ? Enum.ToObject(field.FieldType, constant) : constant;
        }

        // ---- the answer ----

        void Show(JsonObject o, Place end)
        {
            var type = end.Value == null ? end.Declared : end.Value.GetType();
            o["type"] = new JsonString(Name(type));
            var list = end.Value == null ? null : ListOf(end.Value);
            if (end.Value == null || IsPlain(type) || Numbers(type) != null || list != null && type.IsArray && type.GetArrayRank() > 1)
            {
                o["value"] = Short(end.Value);
                return;
            }
            if (list != null)
            {
                bool bytes = type == typeof(byte[]) || type == typeof(List<byte>);
                if (!bytes) o["value"] = First(list);
                o["count"] = new JsonNumber(list.Count);
                if (bytes) throw new Stop(end.At + " is a list of bytes, and an account's id in them couldn't be masked: take one, as in " + end.At + "[0]");
                return;
            }
            string why = Closed(type);
            if (why != null && why != OffLimits.Unity) throw new Stop(What(end) + ", and that is off limits: " + why);
            bool gone = Gone(end.Value);
            o["value"] = gone ? JsonNull.Instance : Short(end.Value);
            if (gone) o["gone"] = JsonBool.True;
            else if (why == null) o["fields"] = ShowFields(end.Value);
        }

        JsonArray First(IList list)
        {
            var items = new JsonArray();
            for (int i = 0; i < list.Count && i < MaxItems; i++) items.Add(Short(list[i]));
            cut |= list.Count > MaxItems;
            return items;
        }

        JsonObject ShowFields(object value)
        {
            var o = new JsonObject();
            foreach (var field in Fields(value.GetType(), false))
            {
                if (o.Count == MaxFields) { cut = true; break; }
                o[Label(field)] = Short(Get(field, value));
            }
            return o;
        }

        /// <summary>A value inside an answer: itself when it's plain, its numbers when it's a vector or a color, and otherwise its
        /// type, with the name of an engine object or the length of a list.</summary>
        JsonValue Short(object value)
        {
            if (value == null) return JsonNull.Instance;
            var type = value.GetType();
            if (IsPlain(type)) return Plain(value);
            var numbers = Numbers(type);
            if (numbers != null)
            {
                var a = new JsonArray();
                foreach (var field in numbers) a.Add(Plain(field.GetValue(value)));
                return a;
            }
            var o = new JsonObject();
            o["type"] = new JsonString(Name(type));
            var list = ListOf(value);
            string why = list == null ? Closed(type) : null;
            if (list != null) o["count"] = new JsonNumber(list.Count);
            else if ((why == null || why == OffLimits.Unity) && world.Named(value, out string name))
            {
                if (name == null) o["gone"] = JsonBool.True;
                else o["object"] = new JsonString(Text(name));
            }
            return o;
        }

        JsonValue Plain(object value)
        {
            var culture = CultureInfo.InvariantCulture;
            switch (value)
            {
                case Enum e: return new JsonString(Text(e.ToString()));
                case bool b: return b ? JsonBool.True : JsonBool.False;
                case char c: return new JsonString(c.ToString());
                case string s: return new JsonString(Text(s));
                case float f: return Number(double.Parse(f.ToString("R", culture), culture));         // 0.1, not 0.10000000149
                case double d: return Number(d);
                default: return Number(Convert.ToDecimal(value, culture));
            }
        }

        static JsonValue Number(double n)
        {
            if (Math.Abs(n) >= 1e16 && Math.Abs(n) < 1e17) return new JsonString(AccountId);
            if (double.IsNaN(n) || double.IsInfinity(n)) return new JsonString(n.ToString(CultureInfo.InvariantCulture));
            return new JsonNumber(n);
        }

        /// <summary>A whole number JSON would round is written as text.</summary>
        static JsonValue Number(decimal n)
        {
            if (Math.Abs(n) >= 1e16m && Math.Abs(n) < 1e17m) return new JsonString(AccountId);
            if (Math.Abs(n) > 9007199254740991m) return new JsonString(n.ToString(CultureInfo.InvariantCulture));
            return new JsonNumber((double)n);
        }

        string Text(string s)
        {
            s = Masked(s);
            if (s.Length <= MaxText) return s;
            cut = true;
            return s.Substring(0, MaxText);
        }

        string Masked(string s)
        {
            if (!string.IsNullOrEmpty(token)) s = s.Replace(token, "<token>");
            if (home != null) s = home.Replace(s, "%USERPROFILE%");
            return SeventeenDigits.Replace(s, AccountId);
        }

        // ---- what a value is ----

        static string Name(Type type) { return Signatures.NameOf(type); }

        static string Join(string at, string name) { return at == null ? name : at + "." + name; }

        static string What(Place place) { return (place.At ?? "it") + " is a " + Name(place.Value.GetType()); }

        /// <summary>The name a path uses: an automatic property's for the field behind it.</summary>
        static string Label(FieldInfo field)
        {
            return field.Name[0] == '<' && field.Name.EndsWith(">k__BackingField", StringComparison.Ordinal)
                ? field.Name.Substring(1, field.Name.IndexOf('>') - 1) : field.Name;
        }

        static bool IsA(Type type, string name)
        {
            for (; type != null; type = type.BaseType)
                if (type.Name == name) return true;
            return false;
        }

        static bool IsNumber(string key, out int i)
        {
            return int.TryParse(key, NumberStyles.None, CultureInfo.InvariantCulture, out i);
        }

        /// <summary>Why the type is off limits. A vector isn't, though it's the engine's: it is nothing but numbers.</summary>
        string Closed(Type type) { return Numbers(type) != null ? null : world.OffLimits(type); }

        bool Gone(object value) { return world.Named(value, out string name) && name == null; }

        static bool IsPlain(Type type)
        {
            return type.IsEnum || type == typeof(string) || type == typeof(decimal) || type.IsPrimitive && type != typeof(IntPtr) && type != typeof(UIntPtr);
        }

        /// <summary>The fields of a vector, a rotation or a color: a struct of two to four numbers with those names. A Color32
        /// also has its four bytes as one number, rgba, which says nothing new.</summary>
        static FieldInfo[] Numbers(Type type)
        {
            if (!type.IsValueType || type.IsPrimitive || type.IsEnum) return null;
            var fields = type.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic).Where(f => f.Name != "rgba").ToArray();
            return fields.Length >= 2 && fields.Length <= 4 && fields.All(f => Array.IndexOf(Axes, f.Name) >= 0 && IsPlain(f.FieldType)) ? fields : null;
        }

        /// <summary>An array, or exactly a List. Every other collection has code of its own.</summary>
        static IList ListOf(object value)
        {
            var type = value.GetType();
            return type.IsArray || type.IsGenericType && type.GetGenericTypeDefinition() == typeof(List<>) ? (IList)value : null;
        }

        /// <summary>The components by what they are called, or by their numbers.</summary>
        string Names(object[] parts)
        {
            return string.Join(", ", parts.Take(MaxItems).Select((p, i) =>
            {
                string name = world.Called(p);
                return string.IsNullOrEmpty(name) ? i.ToString(CultureInfo.InvariantCulture) : name;
            }));
        }
    }
}
