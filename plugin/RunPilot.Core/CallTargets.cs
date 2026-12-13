using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;

namespace RunPilot.Core
{
    /// <summary>One method to count: the name its count goes by, its type's full name (Outer+Inner for a nested type), its own
    /// name, and its parameter types as Cecil full names. Params is null when the caller gave none.</summary>
    public sealed class CallTarget
    {
        public string As, Type, Method;
        public string[] Params;
    }

    /// <summary>calls.watch's arguments (PROTOCOL section 4), checked before anything in the game changes.</summary>
    public sealed class CallSpec
    {
        public const int MaxMethods = 16;

        /// <summary>The preset that counts the sounds the game asks for, and the name its counts go by.</summary>
        public const string Sounds = "sounds";

        const string Want = "a list of at most 16 {as, type, method, params?}; an empty list clears the watch";
        const int MaxName = 500;

        public CallTarget[] Methods { get; private set; }
        public bool CountSounds { get; private set; }

        CallSpec() { }

        public static CallSpec Parse(JsonArray methods, string[] presets)
        {
            if (methods == null && presets == null) throw ArgReader.Invalid("methods", Want, "give methods, presets or both");
            foreach (var preset in presets ?? new string[0])
                if (preset != Sounds) throw ArgReader.Invalid("presets", "a list that holds " + Sounds + ", or an empty one", "there is no preset '" + preset + "'");
            int count = methods == null ? 0 : methods.Count;
            if (count > MaxMethods) throw ArgReader.Invalid("methods", Want, count + " methods");
            var targets = new CallTarget[count];
            for (int i = 0; i < count; i++)
            {
                targets[i] = One(methods[i], i + 1);
                for (int j = 0; j < i; j++)
                    if (targets[j].As == targets[i].As) throw Bad(i + 1, "'" + targets[i].As + "' names two methods");
            }
            return new CallSpec { Methods = targets, CountSounds = presets != null && presets.Length > 0 };
        }

        static CallTarget One(JsonValue item, int n)
        {
            if (!(item is JsonObject o)) throw Bad(n, "it isn't an object");
            foreach (var key in o.Keys)
                if (key != "as" && key != "type" && key != "method" && key != "params") throw Bad(n, "it has no '" + key + "'");
            string name = NameRule.Check("methods " + n + " as", o.Str("as"));
            if (name == Sounds) throw Bad(n, "the name " + Sounds + " is the preset's own");
            string type = Text(o, "type", n), method = Text(o, "method", n);
            if (type.IndexOf(',') >= 0) throw Bad(n, "type is a full name without its assembly");
            string[] ps = null;
            if (o["params"].Kind != JsonKind.Null)
            {
                var list = o.Arr("params");
                if (list == null || list.Any(p => !(p is JsonString))) throw Bad(n, "params is a list of type names, such as [\"System.Int32\"]");
                ps = list.Select(p => ((JsonString)p).Value.Replace('+', '/')).ToArray();
            }
            return new CallTarget { As = name, Type = type.Replace('/', '+'), Method = method, Params = ps };
        }

        static string Text(JsonObject o, string key, int n)
        {
            string value = o.Str(key);
            if (string.IsNullOrWhiteSpace(value) || value.Length > MaxName) throw Bad(n, key + " is missing, empty or not a name");
            return value;
        }

        static ApiException Bad(int n, string why)
        {
            return ArgReader.Invalid("methods", Want, "methods " + n + ": " + why);
        }
    }

    /// <summary>Finds the method a CallTarget names, among the loaded assemblies. A method whose calls a patch can't see
    /// comes back with the reason: its count would stay at 0 and pass for a method that never ran.</summary>
    public static class CallTargets
    {
        const BindingFlags All = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly;
        const int ListMax = 12;

        /// <summary>The Mono runtime copies a method shorter than this many bytes of IL into its callers.</summary>
        const int InlineBytes = 20;

        /// <summary>The method, or null with why not. offLimits answers for a name (with no type) and for the type.</summary>
        public static MethodBase Find(CallTarget target, IEnumerable<Assembly> assemblies, Func<string, Type, string> offLimits, out string why)
        {
            var type = FindType(target.Type, assemblies, offLimits, out why);
            if (type == null) return null;
            MethodBase m = null;
            try { m = Pick(type, target, out why); }
            catch (Exception e) { why = type.FullName + " can't be read: " + e.Message; }       // such as a mod it needs that isn't there
            if (m != null) why = WhyNot(m);
            return why == null ? m : null;
        }

        /// <summary>The loaded type with this full name, or null with why not. Each assembly looks the name up itself.
        /// Going through the types instead would load them all, and one mod's generated hooks make that most of a
        /// minute.</summary>
        public static Type FindType(string name, IEnumerable<Assembly> assemblies, Func<string, Type, string> offLimits, out string why)
        {
            why = offLimits(name, null);
            if (why == null)
            {
                var all = assemblies.ToList();
                var found = Live(Named(all, name));
                if (found.Count == 1) why = offLimits(name, found[0]);
                if (found.Count == 1 && why == null) return found[0];
                if (found.Count > 1)
                {
                    why = "more than one assembly has a type " + name + ": " + string.Join(", ", found.Select(t => t.Assembly.GetName().Name));
                    return null;
                }
                if (found.Count == 0)
                {
                    string nested = Nested(all, name);
                    why = "no type " + name + " in the loaded assemblies" + (nested != null ? "; a nested type is written " + nested : "");
                    return null;
                }
            }
            why = name + " is off limits: " + why;
            return null;
        }

        static List<Type> Named(List<Assembly> assemblies, string name)
        {
            var found = new List<Type>();
            foreach (var assembly in assemblies)
            {
                Type type = null;
                try { type = assembly.GetType(name, false); }
                catch (Exception) { }                         // an assembly that can't answer has no such type
                if (type != null) found.Add(type);
            }
            return found;
        }

        /// <summary>Without the types of a second copy. The game's own assembly is loaded twice when a preloader patched it,
        /// and only the copy that a reference by name gets is the one that runs.</summary>
        static List<Type> Live(List<Type> found)
        {
            if (found.Count < 2 || found.Any(t => t.Assembly.FullName != found[0].Assembly.FullName)) return found;
            Assembly runs;
            try { runs = Assembly.Load(found[0].Assembly.FullName); }
            catch (Exception) { return found; }
            var live = found.Where(t => t.Assembly == runs).ToList();
            return live.Count == 1 ? live : found;
        }

        /// <summary>The name with its last dots as +, when that is a type.</summary>
        static string Nested(List<Assembly> assemblies, string name)
        {
            for (int dot = name.LastIndexOf('.'); dot > 0; dot = name.LastIndexOf('.', dot - 1))
            {
                name = name.Substring(0, dot) + "+" + name.Substring(dot + 1);
                if (Named(assemblies, name).Count > 0) return name;
            }
            return null;
        }

        static MethodBase Pick(Type type, CallTarget target, out string why)
        {
            why = null;
            if (target.Method == ".cctor")
            {
                why = "a static constructor can't be counted: it runs once, and patching it could run it early";
                return null;
            }
            var named = Named(type, target.Method);
            if (named.Length == 0)
            {
                why = Missing(type, target.Method);
                return null;
            }
            if (named.Length == 1 && (target.Params == null || named[0].IsGenericMethodDefinition)) return named[0];
            var picked = target.Params == null ? null : Signatures.Pick(named, target.Params);
            if (picked == null)
                why = (target.Params == null ? target.Method + " has " + named.Length + " overloads, so say which with params: "
                    : "no " + target.Method + "(" + string.Join(", ", target.Params) + ") in " + type.FullName + "; there is ")
                    + string.Join(", ", named.Take(ListMax).Select(Label)) + (named.Length > ListMax ? " and " + (named.Length - ListMax) + " more" : "");
            return picked;
        }

        static MethodBase[] Named(Type type, string method)
        {
            if (method == ".ctor") return type.GetConstructors(All & ~BindingFlags.Static);
            return type.GetMethods(All).Where(m => m.Name == method).ToArray();
        }

        static string Label(MethodBase m)
        {
            string generic = m.IsGenericMethodDefinition ? "<" + string.Join(", ", m.GetGenericArguments().Select(a => a.Name)) + ">" : "";
            return m.Name + generic + "(" + string.Join(", ", m.GetParameters().Select(p => Signatures.NameOf(p.ParameterType))) + ")";
        }

        /// <summary>What to ask for instead of a method the type doesn't declare.</summary>
        static string Missing(Type type, string method)
        {
            var property = type.GetProperties(All).FirstOrDefault(p => p.Name == method);
            if (property != null) return method + " is a property; count " + string.Join(" or ", property.GetAccessors(true).Select(a => a.Name));
            for (var b = type.BaseType; b != null; b = b.BaseType)
                if (Named(b, method).Length > 0)
                    return type.FullName + " doesn't declare " + method + ", " + b.FullName + " does; count it there, for every type that shares it";
            var closest = NameMatch.Closest(method, type.GetMethods(All).Select(m => m.Name));
            return "no method " + method + " in " + type.FullName + (closest.Length > 0 ? "; closest: " + string.Join(", ", closest) : "");
        }

        static string WhyNot(MethodBase m)
        {
            if (m.ContainsGenericParameters || m.DeclaringType.ContainsGenericParameters)
                return "it's generic: each set of types runs code of its own, so a count would miss calls";
            if (m.IsAbstract) return "it's abstract, so it has no code; count the method that overrides it";
            const MethodImplAttributes elsewhere = MethodImplAttributes.CodeTypeMask | MethodImplAttributes.Unmanaged | MethodImplAttributes.InternalCall;
            if ((m.Attributes & MethodAttributes.PinvokeImpl) != 0 || (m.GetMethodImplementationFlags() & elsewhere) != 0)
                return "it's extern: its code isn't in the assembly";
            return m.GetMethodBody() == null ? "it has no code to count in" : null;
        }

        /// <summary>True for a method so short that the runtime may have copied it into a caller. Patching turns that off
        /// from then on, but a caller that was compiled before has its own copy and never gets to the counter.</summary>
        public static bool MayBeInlined(MethodBase m)
        {
            if (m.IsVirtual && !m.IsFinal && !m.DeclaringType.IsSealed) return false;
            var flags = m.GetMethodImplementationFlags();
            if ((flags & (MethodImplAttributes.NoInlining | MethodImplAttributes.Synchronized)) != 0) return false;
            var body = m.GetMethodBody();
            if (body == null || body.ExceptionHandlingClauses.Count > 0) return false;
            return (flags & MethodImplAttributes.AggressiveInlining) != 0 || body.GetILAsByteArray().Length < InlineBytes;
        }
    }
}
