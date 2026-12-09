using System;
using System.Collections.Generic;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>Task 19's pure parts: run.start's and spawn's argument checks, and config.get/set's path and GUID rules.</summary>
    [Suite("core")]
    public static class RunSpecTests
    {
        public static void Run()
        {
            RunRows();
            SpawnRows();
            ConfigRows();
        }

        static ArgReader Args(string json, string command)
        {
            return new ArgReader((JsonObject)Json.Parse(json), command);
        }

        static bool Rejects(Action parse, string arg)
        {
            return Throws<ApiException>(parse, e => e.Kind == ErrorKind.InvalidRequest && e.Data is JsonObject d
                && d["arg"] is JsonString a && a.Value == arg);
        }

        static RunSpec RunOf(string json) { return RunSpec.Parse(Args(json, "run.start")); }

        static void RunRows()
        {
            var min = RunOf("{\"survivor\":\"TreebotBody\",\"seed\":4242,\"stage\":\"golemplains\"}");
            Check("run_spec_minimal", min.Survivor == "TreebotBody" && min.Seed == 4242 && min.Stage == "golemplains" && !min.Pod
                && min.Level == "L0" && min.God == "off" && min.Difficulty == null && min.Loadout.Count == 0 && min.Artifacts.Length == 0 && min.Rules.Count == 0);

            var full = RunOf("{\"survivor\":\"TreebotBody\",\"seed\":0,\"stage\":\"golemplains\",\"pod\":true,\"difficulty\":\"Easy\","
                + "\"loadout\":{\"special\":\"TreebotBodyFireFlower2\"},\"artifacts\":[\"Command\"],\"rules\":{\"Misc.StartingMoney\":\"50\"},"
                + "\"level\":\"L1\",\"god\":\"master\"}");
            Check("run_spec_full", full.Pod && full.Seed == 0 && full.Difficulty == "Easy" && full.Loadout["special"] == "TreebotBodyFireFlower2"
                && full.Artifacts.SequenceEqual(new[] { "Command" }) && full.Rules["Misc.StartingMoney"] == "50" && full.Level == "L1" && full.God == "master");
            Check("run_spec_max_seed", RunOf("{\"survivor\":\"A\",\"seed\":2147483647,\"stage\":\"s\"}").Seed == 2147483647);

            Check("run_spec_needs_survivor", Rejects(() => RunOf("{\"seed\":1,\"stage\":\"s\"}"), "survivor"));
            Check("run_spec_needs_seed", Rejects(() => RunOf("{\"survivor\":\"A\",\"stage\":\"s\"}"), "seed"));
            Check("run_spec_needs_stage", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":1}"), "stage"));
            Check("run_spec_rejects_negative_seed", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":-1,\"stage\":\"s\"}"), "seed"));
            Check("run_spec_rejects_big_seed", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":2147483648,\"stage\":\"s\"}"), "seed"));
            Check("run_spec_rejects_level", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":1,\"stage\":\"s\",\"level\":\"L2\"}"), "level"));
            Check("run_spec_rejects_god", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":1,\"stage\":\"s\",\"god\":\"on\"}"), "god"));
            Check("run_spec_rejects_pod_string", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":1,\"stage\":\"s\",\"pod\":\"yes\"}"), "pod"));
            Check("run_spec_rejects_unknown_arg", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":1,\"stage\":\"s\",\"monsters\":0}"), "monsters"));
            Check("run_spec_rejects_slot", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":1,\"stage\":\"s\",\"loadout\":{\"ultimate\":\"X\"}}"), "loadout"));
            Check("run_spec_rejects_loadout_value", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":1,\"stage\":\"s\",\"loadout\":{\"special\":2}}"), "loadout"));
            Check("run_spec_rejects_rule_value", Rejects(() => RunOf("{\"survivor\":\"A\",\"seed\":1,\"stage\":\"s\",\"rules\":{\"Misc.StartingMoney\":50}}"), "rules"));
        }

        static SpawnSpec SpawnOf(string json) { return SpawnSpec.Parse(Args(json, "spawn")); }

        static void SpawnRows()
        {
            var min = SpawnOf("{\"master\":\"LemurianMaster\"}");
            Check("spawn_spec_minimal", min.Master == "LemurianMaster" && min.Count == 1 && min.Team == "Monster" && min.Where == SpawnSpec.Place.Ahead
                && min.Distance == SpawnSpec.DefaultDistance && min.Bearing == 0 && min.Spread == 0 && min.Elite == null && !min.Braindead && !min.God && min.As == null);
            var at = SpawnOf("{\"master\":\"M\",\"at\":[1,2,3],\"count\":50,\"team\":\"Player\",\"elite\":\"edFire\",\"braindead\":true,\"god\":true,\"as\":\"g1\",\"spread\":4}");
            Check("spawn_spec_at", at.Where == SpawnSpec.Place.At && at.At.SequenceEqual(new[] { 1.0, 2.0, 3.0 }) && at.Count == 50 && at.Team == "Player"
                && at.Elite == "edFire" && at.Braindead && at.God && at.As == "g1" && at.Spread == 4);
            var proj = SpawnOf("{\"master\":\"M\",\"around\":\"last_projectile\",\"distance\":5}");
            Check("spawn_spec_around_projectile", proj.Where == SpawnSpec.Place.AroundProjectile && proj.Distance == 5);
            var point = SpawnOf("{\"master\":\"M\",\"around\":[4,5,6]}");
            Check("spawn_spec_around_point", point.Where == SpawnSpec.Place.AroundPoint && point.At.SequenceEqual(new[] { 4.0, 5.0, 6.0 }) && point.Distance == 0);
            var ahead = SpawnOf("{\"master\":\"M\",\"distance\":20,\"bearing\":90}");
            Check("spawn_spec_ahead", ahead.Where == SpawnSpec.Place.Ahead && ahead.Distance == 20 && ahead.Bearing == 90);

            Check("spawn_spec_needs_master", Rejects(() => SpawnOf("{\"count\":1}"), "master"));
            Check("spawn_spec_rejects_at_and_around", Rejects(() => SpawnOf("{\"master\":\"M\",\"at\":[1,2,3],\"around\":\"last_projectile\"}"), "around"));
            Check("spawn_spec_rejects_at_and_bearing", Rejects(() => SpawnOf("{\"master\":\"M\",\"at\":[1,2,3],\"bearing\":10}"), "bearing"));
            Check("spawn_spec_rejects_zero_count", Rejects(() => SpawnOf("{\"master\":\"M\",\"count\":0}"), "count"));
            Check("spawn_spec_rejects_big_count", Rejects(() => SpawnOf("{\"master\":\"M\",\"count\":51}"), "count"));
            Check("spawn_spec_rejects_team", Rejects(() => SpawnOf("{\"master\":\"M\",\"team\":\"Pirates\"}"), "team"));
            Check("spawn_spec_rejects_bad_as", Rejects(() => SpawnOf("{\"master\":\"M\",\"as\":\"Group_A\"}"), "as"));
            Check("spawn_spec_rejects_around_word", Rejects(() => SpawnOf("{\"master\":\"M\",\"around\":\"player\"}"), "around"));
            Check("spawn_spec_rejects_negative_spread", Rejects(() => SpawnOf("{\"master\":\"M\",\"spread\":-1}"), "spread"));
            Check("spawn_spec_rejects_unknown_arg", Rejects(() => SpawnOf("{\"master\":\"M\",\"level\":3}"), "level"));
        }

        static void ConfigRows()
        {
            const string dir = @"C:\lab\profiles\smoke\BepInEx\config";
            Equal("config_rules_file", dir + @"\BepInEx.cfg", ConfigRules.File(dir, "BepInEx.cfg"));
            Equal("config_rules_file_trailing_sep", dir + @"\BepInEx.cfg", ConfigRules.File(dir + @"\", "BepInEx.cfg"));
            Equal("config_rules_subfolder", dir + @"\mods\x.cfg", ConfigRules.File(dir, @"mods\x.cfg"));
            Equal("config_rules_absolute_inside", dir + @"\y.cfg", ConfigRules.File(dir, dir + @"\y.cfg"));
            Check("config_rules_rejects_parent", Rejects(() => ConfigRules.File(dir, @"..\..\config.cfg"), "file"));
            Check("config_rules_rejects_outside", Rejects(() => ConfigRules.File(dir, @"C:\Windows\win.cfg"), "file"));
            Check("config_rules_rejects_sibling_prefix", Rejects(() => ConfigRules.File(dir, dir + @"2\x.cfg"), "file"));
            Check("config_rules_rejects_not_cfg", Rejects(() => ConfigRules.File(dir, "BepInEx.cfg.txt"), "file"));
            Check("config_rules_rejects_empty", Rejects(() => ConfigRules.File(dir, ""), "file"));
            Check("config_rules_rejects_the_dir", Rejects(() => ConfigRules.File(dir, "."), "file"));

            var loaded = new HashSet<string>(StringComparer.Ordinal) { "com.bepis.r2api", "com.Mentalize.RunPilot" };
            Equal("config_rules_guid", "com.bepis.r2api", ConfigRules.Guid("com.bepis.r2api", loaded));
            Check("config_rules_rejects_guid", Rejects(() => ConfigRules.Guid("com.nobody.mod", loaded), "guid"));
            Check("config_rules_guid_case", Rejects(() => ConfigRules.Guid("COM.BEPIS.R2API", loaded), "guid"));
        }
    }
}
