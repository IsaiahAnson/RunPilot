using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core.Tests
{
    /// <summary>Which start-up shortcuts a launch uses: the request in session.json, what one part needs of another,
    /// and what hello says about it.</summary>
    [Suite("core")]
    public static class StartPartsTests
    {
        static readonly Action Works = () => { };

        public static void Run()
        {
            // A start nobody said anything about uses everything.
            foreach (var session in new[] { "{}", "{\"start\":null}" })
                T.Equal("start_usual " + session, "on: all", Show(Applied(session)));

            // The two requests, as the bridge writes them.
            T.Equal("start_game_uses_none", "left out: all", Show(Applied("{\"runId\": \"x\", \"start\": \"game\"}")));
            T.Check("start_game", StartParts.Parse("{\"start\": \"game\"}").Game && !StartParts.Parse("{}").Game);
            T.Equal("start_without", "left out: late-steps, assets", Show(Applied("{\"start\": {\"without\": [\"assets\", \"late-steps\"]}}")));

            // The splash is held for RunPilot's title, and holding it over an intro that waits to be shown would stop
            // the game's loading for good: what a part needs goes before it, and takes it along.
            T.Equal("start_without_title", "left out: title, intro, splash", Show(Applied("{\"start\": {\"without\": [\"title\"]}}")));
            T.Equal("start_without_intro", "left out: intro, splash", Show(Applied("{\"start\": {\"without\": [\"intro\"]}}")));
            T.Equal("start_without_splash", "left out: splash", Show(Applied("{\"start\": {\"without\": [\"splash\"]}}")));

            // A game update took a member away: the part is missing, with what needs it, and the rest stays.
            T.Equal("start_missing", "missing: assets (no property X)", Show(Applied("{}", StartParts.Assets)));
            T.Equal("start_missing_takes_along", "missing: intro (no property X), splash (needs intro)", Show(Applied("{}", StartParts.Intro)));
            T.Equal("start_missing_and_left_out", "left out: intro, splash; missing: title (no property X)",
                Show(Applied("{\"start\": {\"without\": [\"intro\"]}}", StartParts.Title)));
            T.Check("start_left_out_isnt_applied", !Tried("{\"start\": {\"without\": [\"assets\"]}}").Contains(StartParts.Assets)
                && Tried("{\"start\": \"game\"}").Count == 0 && Tried("{}").Count == StartParts.Names.Length);

            // Whatever is asked for and whatever is missing, the start must end: a splash is held only when RunPilot
            // loads the title and no intro stands behind it.
            int n = StartParts.Names.Length, wrong = 0;
            for (int left = 0; left < 1 << n; left++)
                foreach (var broken in StartParts.Names.Concat(new[] { (string)null }))
                {
                    var names = StartParts.Names.Where((name, i) => (left & (1 << i)) != 0);
                    var p = Applied("{\"start\": {\"without\": [" + string.Join(",", names.Select(x => "\"" + x + "\"")) + "]}}", broken);
                    if (p.Has(StartParts.Splash) && !(p.Has(StartParts.Title) && p.Has(StartParts.Intro))) wrong++;
                    if (p.Has(StartParts.Intro) && !p.Has(StartParts.Title)) wrong++;
                    if (p.On.Count + p.LeftOut.Count + p.Missing.Count != n) wrong++;
                }
            T.Equal("start_every_choice_ends", 0, wrong);

            // What can't be read never stops a start. It is the usual one then, and hello says so: the bridge, which
            // asked for another, sees that it didn't get it.
            foreach (var odd in new[] { "", "nonsense", "[]", "{\"start\": 5}", "{\"start\": \"fast\"}", "{\"start\": {}}",
                                        "{\"start\": {\"without\": \"assets\"}}", "{\"start\": {\"without\": [5, null, \"nitro\"]}}" })
                T.Equal("start_odd " + odd, "on: all", Show(Applied(odd)));

            var w = new JsonWriter();
            Applied("{\"start\": {\"without\": [\"logbook\"]}}", StartParts.Assets).Write(w);
            T.Equal("start_hello", "{\"mode\":\"lab\",\"on\":[\"title\",\"intro\",\"splash\",\"late-steps\",\"survivors\",\"loads\",\"scans\"],"
                + "\"leftOut\":[\"logbook\"],\"missing\":[{\"name\":\"assets\",\"why\":\"no property X\"}]}", w.ToString());
            w = new JsonWriter();
            Applied("{\"start\": \"game\"}").Write(w);
            T.Equal("start_hello_game", "game", (((JsonObject)Json.Parse(w.ToString()))["mode"] as JsonString)?.Value);

            T.Equal("start_words_usual", "the lab's start", Applied("{}").ToString());
            T.Equal("start_words_game", "the game's own start", Applied("{\"start\": \"game\"}").ToString());
            T.Equal("start_words", "the lab's start without splash; missing in this game build: assets (no property X)",
                Applied("{\"start\": {\"without\": [\"splash\"]}}", StartParts.Assets).ToString());
        }

        /// <summary>Every part applied, in the plugin's order; broken names one whose member is gone.</summary>
        static StartParts Applied(string session, string broken = null)
        {
            return Applied(session, broken, new List<string>());
        }

        static List<string> Tried(string session)
        {
            var tried = new List<string>();
            Applied(session, null, tried);
            return tried;
        }

        static StartParts Applied(string session, string broken, List<string> tried)
        {
            var parts = StartParts.Parse(session);
            foreach (var name in StartParts.Names)
                parts.Apply(name, () =>
                {
                    tried.Add(name);
                    if (name == broken) throw new InvalidOperationException("no property X");
                }, e => e.Message);
            return parts;
        }

        static string Show(StartParts p)
        {
            var said = new List<string>();
            if (p.On.Count == StartParts.Names.Length) said.Add("on: all");
            if (p.LeftOut.Count == StartParts.Names.Length) said.Add("left out: all");
            else if (p.LeftOut.Count > 0) said.Add("left out: " + string.Join(", ", p.LeftOut));
            if (p.Missing.Count > 0) said.Add("missing: " + string.Join(", ", p.Missing.Select(m => m.Key + " (" + m.Value + ")")));
            return string.Join("; ", said);
        }
    }
}
