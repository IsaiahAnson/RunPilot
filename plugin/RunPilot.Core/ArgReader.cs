using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>Reads one command's args object. Each getter records the name it read, so Done() can refuse
    /// the names no getter asked for. A missing key and an explicit null both mean "not given". A bad value
    /// throws ApiException(InvalidRequest) with data {arg, want}.</summary>
    public sealed class ArgReader
    {
        readonly JsonObject args;
        readonly string command;
        readonly List<string> known = new List<string>();

        public ArgReader(JsonObject args, string command)
        {
            this.args = args ?? new JsonObject();
            this.command = command ?? "";
        }

        /// <summary>The whole args object, to look at. A name in it still counts as unknown until a getter reads it.</summary>
        public JsonObject All { get { return args; } }

        /// <summary>The whole args object, for a command whose own parser checks every name in it.</summary>
        public JsonObject TakeAll()
        {
            known.AddRange(args.Keys.Where(k => !known.Contains(k)).ToArray());
            return args;
        }

        public string Str(string name, bool required = false, string def = null)
        {
            const string want = "a string";
            var v = Get(name, required, want);
            if (v == null) return def;
            if (v is JsonString s) return s.Value;
            throw Bad(name, want, v);
        }

        public long Int(string name, bool required = false, long def = 0, long min = long.MinValue, long max = long.MaxValue)
        {
            string want = Range("an integer", min == long.MinValue ? null : Text(min), max == long.MaxValue ? null : Text(max));
            var v = Get(name, required, want);
            if (v == null) return def;
            if (v is JsonNumber n && n.Value == Math.Floor(n.Value) && n.Value >= -9223372036854775808.0 && n.Value < 9223372036854775808.0)
            {
                long l = (long)n.Value;
                if (l >= min && l <= max) return l;
            }
            throw Bad(name, want, v);
        }

        public double Num(string name, bool required = false, double def = 0, double min = double.NegativeInfinity, double max = double.PositiveInfinity)
        {
            string want = Range("a number", double.IsNegativeInfinity(min) ? null : Text(min), double.IsPositiveInfinity(max) ? null : Text(max));
            var v = Get(name, required, want);
            if (v == null) return def;
            if (v is JsonNumber n && n.Value >= min && n.Value <= max) return n.Value;
            throw Bad(name, want, v);
        }

        public bool Bool(string name, bool required = false, bool def = false)
        {
            const string want = "true or false";
            var v = Get(name, required, want);
            if (v == null) return def;
            if (v is JsonBool b) return b.Value;
            throw Bad(name, want, v);
        }

        /// <summary>One of the allowed strings, matched exactly (case-sensitive).</summary>
        public string Enum(string name, string[] allowed, string def = null, bool required = false)
        {
            string want = "one of " + string.Join(", ", allowed);
            var v = Get(name, required, want);
            if (v == null) return def;
            if (v is JsonString s && Array.IndexOf(allowed, s.Value) >= 0) return s.Value;
            throw Bad(name, want, v);
        }

        /// <summary>[x, y, z] as three numbers, or null when not given.</summary>
        public double[] Vec3(string name, bool required = false)
        {
            const string want = "[x, y, z], three numbers";
            var v = Get(name, required, want);
            if (v == null) return null;
            if (v is JsonArray a && a.Count == 3 && a.All(e => e is JsonNumber)) return a.Select(e => ((JsonNumber)e).Value).ToArray();
            throw Bad(name, want, v);
        }

        /// <summary>A list of strings, or null when not given.</summary>
        public string[] List(string name, bool required = false)
        {
            const string want = "a list of strings";
            var v = Get(name, required, want);
            if (v == null) return null;
            if (v is JsonArray a && a.All(e => e is JsonString)) return a.Select(e => ((JsonString)e).Value).ToArray();
            throw Bad(name, want, v);
        }

        /// <summary>An object, such as run.start's loadout, or null when not given.</summary>
        public JsonObject Obj(string name, bool required = false)
        {
            const string want = "an object";
            var v = Get(name, required, want);
            if (v == null) return null;
            if (v is JsonObject o) return o;
            throw Bad(name, want, v);
        }

        /// <summary>A list of any values, such as act's steps, or null when not given.</summary>
        public JsonArray Arr(string name, bool required = false)
        {
            const string want = "a list";
            var v = Get(name, required, want);
            if (v == null) return null;
            if (v is JsonArray a) return a;
            throw Bad(name, want, v);
        }

        /// <summary>The value as sent, for an arg that takes more than one type (spawn's around: a name or [x, y, z]).
        /// The caller checks it. Null when not given.</summary>
        public JsonValue Raw(string name, bool required = false)
        {
            return Get(name, required, "a value");
        }

        /// <summary>Call after reading every arg the command takes: refuses any name no getter asked for.</summary>
        public void Done()
        {
            foreach (var key in args.Keys)
            {
                if (known.Contains(key)) continue;
                string takes = known.Count == 0 ? "no args" : "one of " + string.Join(", ", known);
                throw new ApiException(ErrorKind.InvalidRequest,
                    "unknown arg '" + key + "' for " + command + "; it takes " + takes, data: Data(key, takes));
            }
        }

        JsonValue Get(string name, bool required, string want)
        {
            if (!known.Contains(name)) known.Add(name);
            var v = args[name];
            if (v.Kind != JsonKind.Null) return v;
            if (required) throw new ApiException(ErrorKind.InvalidRequest, "missing arg '" + name + "' for " + command + ": want " + want, data: Data(name, want));
            return null;
        }

        ApiException Bad(string name, string want, JsonValue got)
        {
            string shown = Json.Write(got);
            if (shown.Length > 60)
            {
                int cut = char.IsHighSurrogate(shown[59]) ? 59 : 60;    // never half of a surrogate pair
                shown = shown.Substring(0, cut) + "...";
            }
            return new ApiException(ErrorKind.InvalidRequest,
                "arg '" + name + "' for " + command + " must be " + want + "; got " + shown, data: Data(name, want));
        }

        /// <summary>An InvalidRequest for an arg that parsed but breaks a rule across args (spawn's at with around),
        /// with the same {arg, want} data as the getters' errors.</summary>
        public static ApiException Invalid(string arg, string want, string why = null)
        {
            return new ApiException(ErrorKind.InvalidRequest, (why != null ? why + "; " : "") + "arg '" + arg + "' must be " + want, data: Data(arg, want));
        }

        static JsonObject Data(string arg, string want)
        {
            var data = new JsonObject();
            data["arg"] = new JsonString(arg);
            data["want"] = new JsonString(want);
            return data;
        }

        static string Range(string what, string min, string max)
        {
            if (min == null && max == null) return what;
            if (max == null) return what + " >= " + min;
            if (min == null) return what + " <= " + max;
            return what + " from " + min + " to " + max;
        }

        static string Text(long v) { return v.ToString(CultureInfo.InvariantCulture); }

        static string Text(double v) { return v.ToString("R", CultureInfo.InvariantCulture); }
    }
}
