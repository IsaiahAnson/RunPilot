using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>state.sample's arguments (PROTOCOL section 4), checked before the job starts. Buff fields take any
    /// name here; the game resolves it against BuffCatalog and lists the closest names when it isn't one.</summary>
    public sealed class SampleSpec
    {
        public const double MinEveryS = 0.05, MaxForS = 300;
        public const int MaxPoints = 3000, MaxTargets = 16;
        public const string BuffPrefix = "buffs.";

        /// <summary>The fields that need no name: buffs is every active buff with its count.</summary>
        public static readonly string[] PlainFields = { "hp", "hpFrac", "shield", "barrier", "pos", "alive", "velocity", "buffs" };

        SampleSpec() { }

        public string[] Targets { get; private set; }
        public string[] Fields { get; private set; }
        public double EveryS { get; private set; }
        public double ForS { get; private set; }

        /// <summary>The series label, or null.</summary>
        public string As { get; private set; }

        /// <summary>The names in buffs.&lt;name&gt; fields, in order.</summary>
        public IEnumerable<string> BuffNames
        {
            get { return Fields.Where(f => f.StartsWith(BuffPrefix, StringComparison.Ordinal)).Select(f => f.Substring(BuffPrefix.Length)); }
        }

        public static SampleSpec Parse(string[] targets, string[] fields, double everyS, double forS, string asName)
        {
            if (targets == null || targets.Length == 0 || targets.Length > MaxTargets || targets.Any(string.IsNullOrWhiteSpace))
                throw Bad("targets", "1 to " + MaxTargets + " targets: player, enemies, allies, a body name or a group name");
            const string wantFields = "a list of hp, hpFrac, shield, barrier, pos, alive, velocity, buffs or buffs.<BuffDef name>";
            if (fields == null || fields.Length == 0) throw Bad("fields", wantFields);
            var kept = new List<string>();
            foreach (var f in fields)
            {
                bool known = f != null && (PlainFields.Contains(f, StringComparer.Ordinal)
                    || (f.StartsWith(BuffPrefix, StringComparison.Ordinal) && f.Length > BuffPrefix.Length));
                if (!known) throw Bad("fields", wantFields, "unknown field '" + f + "'");
                if (!kept.Contains(f)) kept.Add(f);
            }
            if (double.IsNaN(everyS) || everyS < MinEveryS)
                throw Bad("everyS", "at least " + MinEveryS.ToString(CultureInfo.InvariantCulture) + " seconds");
            if (double.IsNaN(forS) || forS <= 0 || forS > MaxForS)
                throw Bad("forS", "more than 0 and at most " + MaxForS.ToString(CultureInfo.InvariantCulture) + " seconds");
            if (forS / everyS > MaxPoints) throw Bad("forS", "at most " + MaxPoints + " samples (forS / everyS)");
            if (asName != null) NameRule.Check("as", asName);
            return new SampleSpec { Targets = targets.ToArray(), Fields = kept.ToArray(), EveryS = everyS, ForS = forS, As = asName };
        }

        static ApiException Bad(string arg, string want, string what = null)
        {
            var data = new JsonObject();
            data["arg"] = new JsonString(arg);
            data["want"] = new JsonString(want);
            return new ApiException(ErrorKind.InvalidRequest, (what != null ? what + "; " : "") + "arg '" + arg + "' must be " + want, data: data);
        }
    }
}
