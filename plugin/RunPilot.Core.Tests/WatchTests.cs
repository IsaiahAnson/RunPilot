using System;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>Task 17's pure parts: the name rule, how a log entry splits into text and stack, and the startup
    /// read-back of LogOutput.log.</summary>
    [Suite("core")]
    public static class WatchTests
    {
        public static void Run()
        {
            NameRows();
            SplitRows();
            StartupRows();
            FrameRows();
            MatchRows();
        }

        static string[] Closest(ApiException e)
        {
            return e.Data is JsonObject d && d["closest"] is JsonArray a ? a.OfType<JsonString>().Select(x => x.Value).ToArray() : new string[0];
        }

        static bool Names(ApiException e, string arg, string name)
        {
            return e.Kind == ErrorKind.InvalidRequest && e.Data is JsonObject d && d["arg"] is JsonString a && a.Value == arg
                && d["name"] is JsonString n && n.Value == name && e.Message.Contains(name);
        }

        static void MatchRows()
        {
            // events.watch's unknown names: the closest names, an exact match ignoring case first, then names that
            // contain the query (or that it contains), then by edit distance.
            var names = new[] { "TreebotFlower1", "TreebotFlower2Projectile", "Fireball", "treebotflower2" };
            Equal("namematch_closest_order", "treebotflower2|TreebotFlower2Projectile|TreebotFlower1",
                string.Join("|", NameMatch.Closest("TreebotFlower2", names, 3)));
            Check("namematch_closest_cap", NameMatch.Closest("x", names, 2).Length == 2);
            Check("namematch_closest_empty", NameMatch.Closest("x", new string[0]).Length == 0);
            Check("namematch_unknown", Names(NameMatch.Unknown("projectiles", "Fireball2", names), "projectiles", "Fireball2")
                && Closest(NameMatch.Unknown("projectiles", "Fireball2", names)).FirstOrDefault() == "Fireball");

            // State types: a full name, or a short name (after the last . or +) that only one type has.
            var types = new[] { "EntityStates.Treebot.Weapon.FireFlower2", "EntityStates.Idle", "EntityStates.Foo.Idle", "EntityStates.Bar+Inner" };
            Equal("namematch_resolve_full", "EntityStates.Idle", NameMatch.ResolveType("states", "EntityStates.Idle", types));
            Equal("namematch_resolve_short", "EntityStates.Treebot.Weapon.FireFlower2", NameMatch.ResolveType("states", "FireFlower2", types));
            Equal("namematch_resolve_nested_short", "EntityStates.Bar+Inner", NameMatch.ResolveType("states", "Inner", types));
            Check("namematch_resolve_ambiguous", Throws<ApiException>(() => NameMatch.ResolveType("states", "Idle", types),
                e => Names(e, "states", "Idle") && Closest(e).Contains("EntityStates.Idle") && Closest(e).Contains("EntityStates.Foo.Idle")));
            Check("namematch_resolve_unknown", Throws<ApiException>(() => NameMatch.ResolveType("states", "FireFlower3", types),
                e => Names(e, "states", "FireFlower3") && Closest(e).FirstOrDefault() == "EntityStates.Treebot.Weapon.FireFlower2"));

            // The game's own list of registered states is at hand; listing every assembly's types freezes the game, so
            // that happens only for a name the short list can't settle.
            int scans = 0;
            Func<System.Collections.Generic.IEnumerable<string>> scan = () => { scans++; return types; };
            var registered = new[] { "EntityStates.Idle", "EntityStates.Treebot.Weapon.FireFlower2" };
            Equal("namematch_quick_list_settles_it", "EntityStates.Treebot.Weapon.FireFlower2 EntityStates.Idle 0",
                NameMatch.ResolveType("states", "FireFlower2", registered, scan) + " " + NameMatch.ResolveType("states", "Idle", registered, scan) + " " + scans);
            Equal("namematch_full_list_when_needed", "EntityStates.Bar+Inner 1", NameMatch.ResolveType("states", "Inner", registered, scan) + " " + scans);
            Check("namematch_both_lists_fail", Throws<ApiException>(() => NameMatch.ResolveType("states", "Innr", registered, scan),
                e => Names(e, "states", "Innr") && Closest(e).FirstOrDefault() == "EntityStates.Bar+Inner"));
        }

        static void FrameRows()
        {
            // Unity writes "Ns.Type:Method (args)"; Mono writes "  at Ns.Type.Method (args) [0x..] in <mvid>:0".
            string unity = "AncientScepter.TreebotFlower2_2.On_TreebotFlower2RootPulse (On.EntityStates.Treebot.X+orig_RootPulse orig) (at <abc>:IL_0010)\n"
                + "RoR2.HealthComponent:TakeDamage (RoR2.DamageInfo damageInfo)\n"
                + "(wrapper dynamic-method) RoR2.HealthComponent.DMD<RoR2.HealthComponent::TakeDamage>(RoR2.HealthComponent,RoR2.DamageInfo)";
            Equal("attrib_frame_types_unity", "AncientScepter.TreebotFlower2_2|RoR2.HealthComponent|(wrapper dynamic-method)",
                string.Join("|", Attribution.FrameTypes(unity)));
            string mono = "  at Ns.Outer+Inner.Method (System.Int32 a) [0x00000] in <mvid>:0\n"
                + "  at Ns.Gen`1[T].Run () [0x0001c] in <mvid>:0\n"
                + "  at Global.Method () [0x00000] in <mvid>:0\n"
                + "\n"
                + "  at NoParens";
            Equal("attrib_frame_types_mono", "Ns.Outer+Inner|Ns.Gen`1|Global", string.Join("|", Attribution.FrameTypes(mono)));
            Check("attrib_frame_types_empty", !Attribution.FrameTypes(null).Any() && !Attribution.FrameTypes("").Any());
            Equal("attrib_pick_from_stack", "guid.a", Attribution.Pick(Attribution.FrameTypes(unity),
                t => t == "AncientScepter.TreebotFlower2_2" ? "guid.a" : null));
        }

        static bool RejectsAs(string value)
        {
            return Throws<ApiException>(() => NameRule.Check("as", value),
                e => e.Kind == ErrorKind.InvalidRequest && e.Data is JsonObject d
                     && d["arg"] is JsonString arg && arg.Value == "as" && d["want"] is JsonString want && want.Value.Length > 0);
        }

        static void NameRows()
        {
            Check("name_rule_accepts", NameRule.Check("name", "group-a") == "group-a" && NameRule.Check("name", "t1") == "t1"
                && NameRule.Check("name", "start-path") == "start-path");
            Check("name_rule_accepts_40", NameRule.Check("name", new string('a', 40)) == new string('a', 40));
            Check("name_rule_rejects_upper", RejectsAs("groupA"));
            Check("name_rule_rejects_underscore", RejectsAs("a_b"));
            Check("name_rule_rejects_leading_dash", RejectsAs("-a"));
            Check("name_rule_rejects_path", RejectsAs(".." + (char)92 + "x"));
            Check("name_rule_rejects_empty", RejectsAs(""));
            Check("name_rule_rejects_null", RejectsAs(null));
            Check("name_rule_rejects_41", RejectsAs(new string('a', 41)));
        }

        static void SplitRows()
        {
            // Unity: condition is the text, stackTrace the stack; LogType.Exception (4) is an error with exception set.
            var ex = LogLines.FromUnity("NullReferenceException: Object reference not set", "Foo.Bar ()\nBaz.Qux ()\n", 4);
            Check("logcapture_unity_exception", ex.Level == "error" && ex.Exception && ex.Source == "Unity Log"
                && ex.Text == "NullReferenceException: Object reference not set" && ex.Stack == "Foo.Bar ()\nBaz.Qux ()",
                ex.Level + "|" + ex.Exception + "|" + ex.Text + "|" + ex.Stack);
            var err = LogLines.FromUnity("plain error", "", 0);
            Check("logcapture_unity_error", err.Level == "error" && !err.Exception && err.Stack == null, err.Level + "|" + err.Stack);
            Equal("logcapture_unity_assert", "error", LogLines.FromUnity("assert", null, 1).Level);
            Equal("logcapture_unity_warning", "warning", LogLines.FromUnity("careful", null, 2).Level);
            Equal("logcapture_unity_log", "info", LogLines.FromUnity("hello", null, 3).Level);
            var multi = LogLines.FromUnity("line1\nline2", "at X", 3);
            Check("logcapture_unity_multiline", multi.Text == "line1" && multi.Stack == "line2\nat X", multi.Text + "|" + multi.Stack);

            // BepInEx: the message splits at its first newline.
            var b = LogLines.FromBepInEx("Error", "AncientScepter", "a\nb");
            Check("logcapture_line_split", b.Level == "error" && b.Source == "AncientScepter" && b.Text == "a" && b.Stack == "b" && !b.Exception,
                b.Level + "|" + b.Source + "|" + b.Text + "|" + b.Stack);
            var crlf = LogLines.FromBepInEx("Warning", "x", "a\r\nb\r\nc");
            Check("logcapture_line_split_crlf", crlf.Text == "a" && crlf.Stack == "b\nc", crlf.Text + "|" + crlf.Stack);
            var one = LogLines.FromBepInEx("Info", "x", "only line");
            Check("logcapture_line_split_single", one.Level == "info" && one.Text == "only line" && one.Stack == null);
            Equal("logcapture_level_combined_flags", "error", LogLines.FromBepInEx("Error, Warning", "x", "m").Level);

            // Caps: text 2,000 and stack 4,000 characters.
            var big = LogLines.FromBepInEx("Info", "x", new string('t', 2500) + "\n" + new string('s', 5000));
            Check("logcapture_caps", big.Text.Length == LogLines.TextCap && big.Stack.Length == LogLines.StackCap
                && LogLines.TextCap == 2000 && LogLines.StackCap == 4000, big.Text.Length + "/" + big.Stack.Length);
        }

        static void StartupRows()
        {
            string log = string.Join("\r\n", new[]
            {
                "preamble without a header",
                "[Message:   BepInEx] BepInEx 5.4.21.0 - Risk of Rain 2",
                "[Warning:  HarmonyX] Something odd",
                "second line of the warning",
                "[Info   :   BepInEx] Loading [RunPilot 0.2.0]",
                "[Error  :Some Mod] after RunPilot",
                "",
            });
            var got = LogLines.ParseStartup(log);
            Check("startup_parse_count", got.Count == 2, string.Join(" / ", got.Select(r => r.Level + ":" + r.Source + ":" + r.Text)));
            if (got.Count == 2)
            {
                Check("startup_parse_first", got[0].Level == "message" && got[0].Source == "BepInEx"
                    && got[0].Text == "BepInEx 5.4.21.0 - Risk of Rain 2" && got[0].Stack == null && got[0].Startup,
                    got[0].Level + "|" + got[0].Source + "|" + got[0].Text + "|" + got[0].Stack);
                Check("startup_parse", got[1].Level == "warning" && got[1].Source == "HarmonyX" && got[1].Text == "Something odd"
                    && got[1].Stack == "second line of the warning" && got[1].Startup,
                    got[1].Level + "|" + got[1].Source + "|" + got[1].Text + "|" + got[1].Stack);
            }
            // AsyncLoggers puts the time in front of every line it writes. The first ones are BepInEx's own, without it.
            var timed = LogLines.ParseStartup(string.Join("\r\n", new[]
            {
                "[Message:   BepInEx] BepInEx 5.4.21.0 - Risk of Rain 2",
                "[06:39:31.5312345] [Error  :   BepInEx] Could not load [Some Mod 1.0.0]",
                "  at Some.Mod.Awake ()",
                "[10] is no header",
                "[2026-12-17 06:39:31] [Info   :   BepInEx] Loading [Other Mod 2.0.0]",
                "[06:39:32.0000000] [Info   :   BepInEx] Loading [RunPilot 0.2.0]",
                "[06:39:33.0000000] [Error  :Some Mod] after RunPilot",
            }));
            Check("startup_parse_timed", timed.Count == 3 && timed[1].Level == "error" && timed[1].Source == "BepInEx"
                && timed[1].Text == "Could not load [Some Mod 1.0.0]"
                && timed[1].Stack == "  at Some.Mod.Awake ()\n[10] is no header"
                && timed[2].Text == "Loading [Other Mod 2.0.0]",
                string.Join(" / ", timed.Select(r => r.Level + ":" + r.Source + ":" + r.Text + ":" + r.Stack)));
            var noMarker = LogLines.ParseStartup("[Info   :   BepInEx] one\n[Error  :Some Mod] two\n");
            Check("startup_parse_no_marker", noMarker.Count == 2 && noMarker[1].Source == "Some Mod" && noMarker[1].Level == "error");
            Check("startup_parse_empty", LogLines.ParseStartup("").Count == 0 && LogLines.ParseStartup(null).Count == 0);
        }
    }
}
