using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>A wait_for that names a condition instead of an event (PROTOCOL 4.1): who it is about, what must be
    /// true of them, how long it must stay true, and when to give up. Checked before the step runs; the game
    /// resolves the names.</summary>
    public sealed class UntilSpec
    {
        public const double DefaultTimeoutS = 30;

        /// <summary>The conditions that are true or false.</summary>
        public static readonly string[] Flags = { "alive", "ready", "riding", "grounded", "still", "vulnerable" };

        static readonly string[] Slots = { "primary", "secondary", "utility", "special" };
        static readonly string[] Conditions = Flags.Concat(new[] { "count", "can_cast", "buff", "no_buff", "hp_below", "hp_above", "near" }).ToArray();
        static readonly string[] Others = { "who", "any", "for_s", "timeout_s", "optional" };
        static readonly string ConditionList = string.Join(", ", Conditions);

        /// <summary>What state.wait takes, as GET /v1/commands lists it.</summary>
        public static ArgSpec[] Args
        {
            get
            {
                var args = new List<ArgSpec> { new ArgSpec { Name = "who", Type = "string", Default = new JsonString("player") } };
                args.AddRange(Flags.Select(f => new ArgSpec { Name = f, Type = "bool" }));
                args.Add(new ArgSpec { Name = "count", Type = "integer" });
                args.Add(new ArgSpec { Name = "can_cast", Type = "string", Enum = Slots });
                args.Add(new ArgSpec { Name = "buff", Type = "string" });
                args.Add(new ArgSpec { Name = "no_buff", Type = "string" });
                args.Add(new ArgSpec { Name = "hp_below", Type = "number" });
                args.Add(new ArgSpec { Name = "hp_above", Type = "number" });
                args.Add(new ArgSpec { Name = "near", Type = "object" });
                args.Add(new ArgSpec { Name = "any", Type = "bool", Default = JsonBool.False });
                args.Add(new ArgSpec { Name = "for_s", Type = "number", Default = new JsonNumber(0) });
                args.Add(new ArgSpec { Name = "timeout_s", Type = "number", Default = new JsonNumber(DefaultTimeoutS) });
                args.Add(new ArgSpec { Name = "optional", Type = "bool", Default = JsonBool.False });
                return args.ToArray();
            }
        }

        /// <summary>One condition. Want is what a flag (or a buff) should be; the rest depends on Kind.</summary>
        public sealed class Term
        {
            /// <summary>A name from Flags, or count, can_cast, buff, hp_below, hp_above or near.</summary>
            public string Kind;

            public bool Want = true;

            /// <summary>can_cast's slot, buff's BuffDef, near's target (null when Point is set).</summary>
            public string Name;

            /// <summary>count's number, hp's fraction, near's metres.</summary>
            public double Number;

            public double[] Point;

            /// <summary>True for a condition of the whole group (how many live); the rest are asked of each body.</summary>
            public bool OfGroup { get { return Kind == "alive" || Kind == "count"; } }
        }

        UntilSpec() { }

        /// <summary>player, enemies, allies, a spawn group or a body name.</summary>
        public string Who { get; private set; }

        public Term[] Terms { get; private set; }

        /// <summary>How long every condition must hold without a break, in game time.</summary>
        public double ForS { get; private set; }

        /// <summary>When to give up, in real time.</summary>
        public double TimeoutS { get; private set; }

        /// <summary>One body is enough, instead of all of them.</summary>
        public bool Any { get; private set; }

        /// <summary>Go on when it never comes true, instead of failing; the answer then says met: false.</summary>
        public bool Optional { get; private set; }

        /// <summary>True when a wait_for object is about a condition: it names no event.</summary>
        public static bool Is(JsonObject o) { return o != null && !o.Has("event"); }

        public static UntilSpec Parse(JsonObject o)
        {
            foreach (string key in o.Keys)
                if (Array.IndexOf(Conditions, key) < 0 && Array.IndexOf(Others, key) < 0)
                    throw Bad(Shown(key), "a condition wait_for knows: " + ConditionList);
            var terms = new List<Term>();
            foreach (string flag in Flags)
                if (o.Has(flag)) terms.Add(new Term { Kind = flag, Want = Flag(o, flag) });
            if (o.Has("count"))
            {
                double n = Number(o, "count", 0, int.MaxValue, "a whole number from 0 up");
                if (n != Math.Floor(n)) throw Bad("count", "a whole number from 0 up");
                terms.Add(new Term { Kind = "count", Number = n });
            }
            if (o.Has("can_cast"))
            {
                string slot = Name(o, "can_cast");
                if (Array.IndexOf(Slots, slot) < 0) throw Bad("can_cast", "one of " + string.Join(", ", Slots));
                terms.Add(new Term { Kind = "can_cast", Name = slot });
            }
            if (o.Has("buff")) terms.Add(new Term { Kind = "buff", Name = Name(o, "buff") });
            if (o.Has("no_buff")) terms.Add(new Term { Kind = "buff", Name = Name(o, "no_buff"), Want = false });
            foreach (string hp in new[] { "hp_below", "hp_above" })
                if (o.Has(hp)) terms.Add(new Term { Kind = hp, Number = Number(o, hp, 0, 1, "a share of full health from 0 to 1") });
            if (o.Has("near")) terms.Add(Near(o["near"] as JsonObject));
            if (terms.Count == 0) throw Bad("wait_for", "an event, or a condition: " + ConditionList);

            var none = terms.FirstOrDefault(t => (t.Kind == "alive" && !t.Want) || (t.Kind == "count" && t.Number == 0));
            if (none != null && terms.Any(t => !t.OfGroup)) throw Bad(none.Kind, "alone: nobody is left to check the other conditions on");

            return new UntilSpec
            {
                Who = o.Has("who") ? Name(o, "who") : "player",
                Terms = terms.ToArray(),
                Any = o.Has("any") && Flag(o, "any"),
                Optional = o.Has("optional") && Flag(o, "optional"),
                ForS = o.Has("for_s") ? Number(o, "for_s", 0, 3600, "seconds from 0 up") : 0,
                TimeoutS = o.Has("timeout_s") ? Number(o, "timeout_s", double.Epsilon, 3600, "seconds above 0") : DefaultTimeoutS,
            };
        }

        static Term Near(JsonObject near)
        {
            const string want = "{to: a target or [x, y, z], m: metres above 0}";
            if (near == null || near.Keys.Any(k => k != "to" && k != "m") || !(near["m"] is JsonNumber m) || m.Value <= 0) throw Bad("near", want);
            if (near["to"] is JsonString s && s.Value.Length > 0) return new Term { Kind = "near", Name = s.Value, Number = m.Value };
            if (near["to"] is JsonArray a && a.Count == 3 && a.All(v => v is JsonNumber))
                return new Term { Kind = "near", Point = a.Select(v => ((JsonNumber)v).Value).ToArray(), Number = m.Value };
            throw Bad("near", want);
        }

        /// <summary>"player riding, not still for 0.5 s", for a timeout's message.</summary>
        public override string ToString()
        {
            return (Any ? "any of " : "") + Who + " " + string.Join(", ", Terms.Select(Text)) + (ForS > 0 ? " for " + Num(ForS) + " s" : "");
        }

        static string Text(Term t)
        {
            switch (t.Kind)
            {
                case "count": case "hp_below": case "hp_above": return t.Kind + " " + Num(t.Number);
                case "can_cast": return t.Kind + " " + t.Name;
                case "buff": return (t.Want ? "buff " : "no buff ") + t.Name;
                case "near": return "within " + Num(t.Number) + " m of " + (t.Name ?? "[" + string.Join(", ", t.Point.Select(Num)) + "]");
                default: return (t.Want ? "" : "not ") + t.Kind;
            }
        }

        internal static string Num(double v) { return v.ToString("0.###", CultureInfo.InvariantCulture); }

        static bool Flag(JsonObject o, string key)
        {
            if (o[key] is JsonBool b) return b.Value;
            throw Bad(key, "true or false");
        }

        static string Name(JsonObject o, string key)
        {
            if (o[key] is JsonString s && s.Value.Trim().Length > 0) return s.Value;
            throw Bad(key, "a name");
        }

        static double Number(JsonObject o, string key, double min, double max, string want)
        {
            if (o[key] is JsonNumber n && n.Value >= min && n.Value <= max) return n.Value;
            throw Bad(key, want);
        }

        static string Shown(string key) { return key.Length > 40 ? key.Substring(0, 40) + "..." : key; }

        static ApiException Bad(string arg, string want)
        {
            var data = new JsonObject();
            data["arg"] = new JsonString(arg);
            data["want"] = new JsonString(want);
            return new ApiException(ErrorKind.InvalidRequest, "'" + arg + "' must be " + want, data: data);
        }
    }

    /// <summary>One condition wait while it runs. Each frame the game says, for every living body, what is still
    /// missing (null when nothing is); this decides whether the group as a whole has met the condition, and for long
    /// enough. Last is the newest reason it hasn't.</summary>
    public sealed class UntilRun
    {
        readonly UntilSpec spec;
        readonly bool asksBodies;
        double? since;

        public UntilRun(UntilSpec spec)
        {
            this.spec = spec;
            asksBodies = spec.Terms.Any(t => !t.OfGroup);
        }

        public string Last { get; private set; }

        /// <summary>True once the condition is met. now is game time in seconds.</summary>
        public bool Step(double now, IList<string> whyNot)
        {
            string missing = Missing(whyNot);
            if (missing != null)
            {
                since = null;
                Last = missing;
                return false;
            }
            if (since == null) since = now;
            if (now - since.Value >= spec.ForS) return true;
            Last = "true, but not for " + UntilSpec.Num(spec.ForS) + " s yet";
            return false;
        }

        string Missing(IList<string> whyNot)
        {
            int living = whyNot.Count;
            foreach (var t in spec.Terms.Where(t => t.OfGroup))
            {
                bool met = t.Kind == "count" ? living == t.Number : t.Want == living > 0;
                if (!met) return living == 0 ? "no living body" : living + " alive";
            }
            if (!asksBodies) return null;
            if (living == 0) return "no living body";
            var missing = whyNot.Where(w => w != null).ToList();
            if (missing.Count == 0 || (spec.Any && missing.Count < living)) return null;
            return living == 1 ? missing[0] : missing.Count + " of " + living + ": " + missing[0];
        }
    }

    /// <summary>A stage load draws slow frames for a moment. This is true once a row of them came in fast.</summary>
    public sealed class SteadyFrames
    {
        readonly int want;
        readonly double limitS;
        int row;

        public SteadyFrames(int want, double limitS)
        {
            this.want = want;
            this.limitS = limitS;
        }

        /// <summary>Call once a frame with the seconds it took.</summary>
        public bool Frame(double dt)
        {
            row = dt < limitS ? row + 1 : 0;
            return row >= want;
        }
    }
}
