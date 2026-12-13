using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>The shortcuts one start uses (PROTOCOL section 1, "start"). Each has a name and is applied by itself. One
    /// may be left out on request, and one is missing when this game build has no place for it: the start is slower
    /// then, never refused.</summary>
    public sealed class StartParts
    {
        public const string Title = "title", Intro = "intro", Splash = "splash", LateSteps = "late-steps", Logbook = "logbook",
            Assets = "assets", Survivors = "survivors", Loads = "loads", Scans = "scans";

        /// <summary>All of them, in the order to apply them: what another one needs comes before it.</summary>
        public static readonly string[] Names = { Title, Intro, Splash, LateSteps, Logbook, Assets, Survivors, Loads, Scans };

        /// <summary>The splash is held until RunPilot loads the title; without that it would stay for good. Nor may it be
        /// held over an intro the game has loaded: Unity loads nothing more until that scene is shown.</summary>
        static readonly Dictionary<string, string[]> Needs = new Dictionary<string, string[]>
        {
            { Intro, new[] { Title } },
            { Splash, new[] { Title, Intro } },
        };

        static readonly string[] None = new string[0];

        /// <summary>The game's own start: RunPilot changes nothing about it and only looks on.</summary>
        public readonly bool Game;

        readonly HashSet<string> on = new HashSet<string>(), leftOut;
        readonly Dictionary<string, string> missing = new Dictionary<string, string>();

        StartParts(bool game, IEnumerable<string> without)
        {
            Game = game;
            leftOut = new HashSet<string>(without);
            // A splash that isn't held leaves by its own clock, and for the intro: it loads that itself.
            if (leftOut.Contains(Splash)) leftOut.Add(Intro);
        }

        /// <summary>The request in session.json: "game", or {"without": [names]}; the usual start when there is none.
        /// The bridge checks the names. Anything else here counts as no request, and hello shows what is on.</summary>
        public static StartParts Parse(string sessionJson)
        {
            JsonValue start = null;
            try { start = (Json.Parse(sessionJson) as JsonObject)?["start"]; }
            catch (Exception) { }                  // the session's own reader says what is wrong with it
            if (start is JsonString s && s.Value == "game") return new StartParts(true, Names);
            var without = (start as JsonObject)?["without"] as JsonArray;
            return new StartParts(false, without == null ? None : without.OfType<JsonString>().Select(n => n.Value).Intersect(Names));
        }

        /// <summary>Applies one part, unless it or one it needs was left out. A part that throws is missing, and so is one
        /// that needs it.</summary>
        public void Apply(string name, Action apply, Func<Exception, string> why)
        {
            var needs = Needs.TryGetValue(name, out var found) ? found : None;
            if (needs.Any(leftOut.Contains)) leftOut.Add(name);
            if (leftOut.Contains(name)) return;
            string gone = needs.FirstOrDefault(n => !on.Contains(n));
            if (gone != null)
            {
                missing[name] = "needs " + gone;
                return;
            }
            try
            {
                apply();
                on.Add(name);
            }
            catch (Exception e)
            {
                missing[name] = why(e);
            }
        }

        public bool Has(string name) { return on.Contains(name); }

        /// <summary>Whether the splash may leave when its own clock runs out. It leaves for the intro, or for the title when
        /// the intro is skipped. RunPilot loads the title, so a splash that wants to go there waits for it.</summary>
        public bool SplashLeaves(bool introSkipped) { return !Has(Splash) && !(Has(Title) && introSkipped); }

        public List<string> On { get { return Names.Where(on.Contains).ToList(); } }

        public List<string> LeftOut { get { return Names.Where(leftOut.Contains).ToList(); } }

        /// <summary>(name, why) pairs.</summary>
        public List<KeyValuePair<string, string>> Missing
        {
            get { return Names.Where(missing.ContainsKey).Select(n => new KeyValuePair<string, string>(n, missing[n])).ToList(); }
        }

        /// <summary>hello's start object.</summary>
        public void Write(JsonWriter w)
        {
            w.BeginObject();
            w.Name("mode"); w.Value(Game ? "game" : "lab");
            w.Name("on"); List(w, On);
            w.Name("leftOut"); List(w, LeftOut);
            w.Name("missing");
            w.BeginArray();
            foreach (var m in Missing)
            {
                w.BeginObject();
                w.Name("name"); w.Value(m.Key);
                w.Name("why"); w.Value(m.Value);
                w.EndObject();
            }
            w.EndArray();
            w.EndObject();
        }

        static void List(JsonWriter w, List<string> names)
        {
            w.BeginArray();
            foreach (var name in names) w.Value(name);
            w.EndArray();
        }

        public override string ToString()
        {
            if (Game) return "the game's own start";
            string without = leftOut.Count == 0 ? "" : " without " + string.Join(", ", LeftOut);
            string gone = string.Join(", ", Missing.Select(m => m.Key + " (" + m.Value + ")"));
            return "the lab's start" + without + (gone == "" ? "" : "; missing in this game build: " + gone);
        }
    }
}
