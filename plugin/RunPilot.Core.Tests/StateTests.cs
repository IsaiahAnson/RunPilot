using System;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>Task 18's pure parts: state.sample's argument checks and the snapshot's size fitting.</summary>
    [Suite("core")]
    public static class StateTests
    {
        public static void Run()
        {
            SpecRows();
            FitRows();
        }

        static bool Rejects(Action parse, string arg, string mention = null)
        {
            return Throws<ApiException>(parse, e => e.Kind == ErrorKind.InvalidRequest && e.Data is JsonObject d
                && d["arg"] is JsonString a && a.Value == arg && (mention == null || e.Message.Contains(mention)));
        }

        static void SpecRows()
        {
            var spec = SampleSpec.Parse(new[] { "player", "g1" }, new[] { "hp", "buffs.bdEntangle", "pos" }, 0.1, 3, "g1");
            Check("sample_spec_accepts", spec.Targets.SequenceEqual(new[] { "player", "g1" })
                && spec.Fields.SequenceEqual(new[] { "hp", "buffs.bdEntangle", "pos" }) && spec.EveryS == 0.1 && spec.ForS == 3 && spec.As == "g1");
            Check("sample_spec_all_plain_fields", SampleSpec.Parse(new[] { "enemies" },
                new[] { "hp", "hpFrac", "shield", "barrier", "pos", "alive", "velocity", "buffs" }, 0.5, 2, null).Fields.Length == 8);
            var anyBuff = SampleSpec.Parse(new[] { "player" }, new[] { "buffs.NotARealBuff" }, 0.05, 1, null);
            Check("sample_spec_any_buff", anyBuff.BuffNames.SequenceEqual(new[] { "NotARealBuff" }) && anyBuff.As == null);
            Check("sample_spec_dedupes_fields", SampleSpec.Parse(new[] { "player" }, new[] { "hp", "hp" }, 0.1, 1, null).Fields.Length == 1);
            Check("sample_spec_rejects_unknown_field", Rejects(() => SampleSpec.Parse(new[] { "player" }, new[] { "hp", "mana" }, 0.1, 1, null), "fields", "mana"));
            Check("sample_spec_rejects_empty_buff", Rejects(() => SampleSpec.Parse(new[] { "player" }, new[] { "buffs." }, 0.1, 1, null), "fields"));
            Check("sample_spec_rejects_no_fields", Rejects(() => SampleSpec.Parse(new[] { "player" }, new string[0], 0.1, 1, null), "fields"));
            Check("sample_spec_rejects_fast", Rejects(() => SampleSpec.Parse(new[] { "player" }, new[] { "hp" }, 0.04, 1, null), "everyS"));
            Check("sample_spec_accepts_min_every", SampleSpec.Parse(new[] { "player" }, new[] { "hp" }, 0.05, 1, null).EveryS == 0.05);
            Check("sample_spec_rejects_bad_as", Rejects(() => SampleSpec.Parse(new[] { "player" }, new[] { "hp" }, 0.1, 1, "Group_A"), "as"));
            Check("sample_spec_rejects_no_targets", Rejects(() => SampleSpec.Parse(new string[0], new[] { "hp" }, 0.1, 1, null), "targets"));
            Check("sample_spec_rejects_blank_target", Rejects(() => SampleSpec.Parse(new[] { " " }, new[] { "hp" }, 0.1, 1, null), "targets"));
            Check("sample_spec_rejects_zero_for", Rejects(() => SampleSpec.Parse(new[] { "player" }, new[] { "hp" }, 0.1, 0, null), "forS"));
            Check("sample_spec_rejects_long_for", Rejects(() => SampleSpec.Parse(new[] { "player" }, new[] { "hp" }, 1, SampleSpec.MaxForS + 1, null), "forS"));
            Check("sample_spec_rejects_too_many_points", Rejects(() => SampleSpec.Parse(new[] { "player" }, new[] { "hp" }, 0.05, 200, null), "forS"));
        }

        static JsonObject Doc(string json) { return (JsonObject)Json.Parse(json); }

        static void FitRows()
        {
            var small = Doc("{\"a\":[1,2],\"b\":\"x\"}");
            string before = Json.Write(small);
            Check("fit_noop", JsonFit.Fit(small, 1000) && Json.Write(small) == before && !small.Has("trimmed"));

            string big = "\"" + new string('x', 100) + "\"";
            var lists = Doc("{\"small\":[1,2,3,4,5,6,7,8,9,10],\"big\":[" + string.Join(",", Enumerable.Repeat(big, 5)) + "]}");
            bool fit = JsonFit.Fit(lists, 300);
            Check("fit_trims_largest_first", fit && JsonFit.Size(lists) <= 300 && lists.Arr("small").Count == 10
                && lists.Arr("big").Count < 5 && lists.Obj("trimmed").Int("big") == 5 - lists.Arr("big").Count, Json.Write(lists));
            Check("fit_keeps_key_order", Json.Write(lists).StartsWith("{\"small\":", StringComparison.Ordinal));

            string enemy = "{\"body\":\"BeetleBody\",\"hp\":120.5,\"distance\":14.25,\"bearing\":271.4}";
            var nested = Doc("{\"enemies\":{\"count\":20,\"nearest\":[" + string.Join(",", Enumerable.Repeat(enemy, 8)) + "]}}");
            Check("fit_nested_path", JsonFit.Fit(nested, 250) && JsonFit.Size(nested) <= 250 && nested.Obj("enemies").Int("count") == 20
                && nested.Obj("trimmed").Int("enemies.nearest") > 0, Json.Write(nested));

            var flat = Doc("{\"a\":\"" + new string('y', 3000) + "\",\"b\":\"keep\"}");
            Check("fit_error_when_no_lists", JsonFit.Fit(flat, 500) && JsonFit.Size(flat) <= 500 && flat.Obj("a") != null
                && flat.Obj("a").Str("error") != null && flat.Str("b") == "keep", Json.Write(flat));

            Equal("fit_size_counts_utf8", 4, JsonFit.Size(new JsonString("é")));
        }
    }
}
