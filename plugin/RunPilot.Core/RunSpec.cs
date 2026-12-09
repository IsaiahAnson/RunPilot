using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>run.start's arguments (PROTOCOL section 4), checked before anything touches the game.</summary>
    public sealed class RunSpec
    {
        public const long MaxSeed = int.MaxValue;
        public static readonly string[] Slots = { "primary", "secondary", "utility", "special" };
        public static readonly string[] Levels = { "L0", "L1" };
        public static readonly string[] GodModes = { "off", "master", "buddha" };

        RunSpec() { }

        public string Survivor { get; private set; }
        public long Seed { get; private set; }
        public string Stage { get; private set; }
        public bool Pod { get; private set; }

        /// <summary>A short difficulty name such as Easy, or null for the default.</summary>
        public string Difficulty { get; private set; }

        /// <summary>{slot: SkillDef name}; slots are primary, secondary, utility and special.</summary>
        public IReadOnlyDictionary<string, string> Loadout { get; private set; }
        public string[] Artifacts { get; private set; }

        /// <summary>{rule global name: choice local name}.</summary>
        public IReadOnlyDictionary<string, string> Rules { get; private set; }
        public string Level { get; private set; }
        public string God { get; private set; }

        public static RunSpec Parse(ArgReader args)
        {
            var spec = new RunSpec
            {
                Survivor = Name(args, "survivor"),
                Seed = args.Int("seed", required: true, min: 0, max: MaxSeed),
                Stage = Name(args, "stage"),
                Pod = args.Bool("pod"),
                Difficulty = args.Str("difficulty"),
                Loadout = Map(args.Obj("loadout"), "loadout", Slots),
                Artifacts = args.List("artifacts") ?? new string[0],
                Rules = Map(args.Obj("rules"), "rules", null),
                Level = args.Enum("level", Levels, "L0"),
                God = args.Enum("god", GodModes, "off"),
            };
            args.Done();
            return spec;
        }

        static string Name(ArgReader args, string name)
        {
            string v = args.Str(name, required: true);
            if (string.IsNullOrWhiteSpace(v)) throw ArgReader.Invalid(name, "a non-empty name");
            return v;
        }

        /// <summary>A string-to-string object; keys must be in allowed when it's given.</summary>
        static IReadOnlyDictionary<string, string> Map(JsonObject obj, string arg, string[] allowed)
        {
            var map = new Dictionary<string, string>(StringComparer.Ordinal);
            if (obj == null) return map;
            string want = allowed != null ? "{slot: name} with slots " + string.Join(", ", allowed) : "{name: choice} of strings";
            foreach (var key in obj.Keys)
            {
                if (allowed != null && !allowed.Contains(key, StringComparer.Ordinal)) throw ArgReader.Invalid(arg, want, "unknown key '" + key + "'");
                if (!(obj[key] is JsonString s) || string.IsNullOrWhiteSpace(s.Value)) throw ArgReader.Invalid(arg, want, "'" + key + "' isn't a string");
                map[key] = s.Value;
            }
            return map;
        }
    }
}
