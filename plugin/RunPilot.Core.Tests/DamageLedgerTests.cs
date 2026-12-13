using System;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>The damage ledger: hits that share an attacker, victim, skill, inflictor, dot and crit add up in one row.</summary>
    [Suite("core")]
    public static class DamageLedgerTests
    {
        sealed class Names : IHitNames
        {
            public string Body(int index) { return index < 0 ? null : index == 1 ? "CommandoBody" : index == 2 ? "GolemBody" : "Body" + index; }
            public string Skill(int tag) { return tag == 0 ? "NoneSpecified" : tag == 1 ? "Primary" : "Tag" + tag; }
            public string Inflictor(int id) { return id < 0 ? null : "Thing" + id; }
            public string Dot(int index) { return index < 0 ? null : "Dot" + index; }
        }

        static readonly Names names = new Names();

        static HitKey Key(int attacker = 1, int victim = 2, int inflictor = 0, int dot = -1, int skill = 1, bool byPlayer = true, bool onPlayer = false, bool crit = false)
        {
            return new HitKey { Attacker = attacker, Victim = victim, Inflictor = inflictor, Dot = dot, Skill = (byte)skill, ByPlayer = byPlayer, OnPlayer = onPlayer, Crit = crit };
        }

        static Hit Of(float dealt, float raw = 0, float toHealth = 0, float proc = 1, bool killed = false)
        {
            return new Hit { Dealt = dealt, Raw = raw, ToHealth = toHealth, Proc = proc, Killed = killed };
        }

        static JsonArray Rows(DamageLedger ledger)
        {
            var w = new JsonWriter();
            ledger.WriteRows(w, names);
            return (JsonArray)Json.Parse(w.ToString());
        }

        public static void Run()
        {
            SumRows();
            KeyRows();
            CapRows();
            OddRows();
            CostRows();
            NameRows();
        }

        static void SumRows()
        {
            var ledger = new DamageLedger();
            Equal("ledger_starts_empty", "[]", Rows(ledger).ToString());
            ledger.Add(Key(), Of(10, 12, 10, 1));
            ledger.Add(Key(), Of(7.5f, 9, 5, 0.5f));
            ledger.Add(Key(), Of(12.25f, 14, 30, 1, true));
            Equal("ledger_adds_hits_to_one_row",
                "[{\"attacker\":\"CommandoBody\",\"byPlayer\":true,\"victim\":\"GolemBody\",\"onPlayer\":false,\"skill\":\"Primary\","
                + "\"inflictor\":\"Thing0\",\"dot\":null,\"crit\":false,\"hits\":3,\"dealt\":29.75,\"raw\":35,\"toHealth\":45,"
                + "\"min\":7.5,\"max\":12.25,\"proc\":2.5,\"kills\":1}]", Rows(ledger).ToString());
            Check("ledger_not_truncated", !ledger.Truncated && ledger.Count == 1);

            // A hit of nothing (a stun, say) is still a hit the game reported.
            ledger.Add(Key(), Of(0, 0, 0, 0));
            var row = (JsonObject)Rows(ledger)[0];
            Check("ledger_counts_a_hit_of_nothing", row.Int("hits") == 4 && row.Num("min", -1) == 0 && row.Num("dealt") == 29.75, row.ToString());

            ledger.Clear();
            Check("ledger_clear", ledger.Count == 0 && Rows(ledger).Count == 0);
            ledger.Add(Key(), Of(3));
            Check("ledger_after_clear", ((JsonObject)Rows(ledger)[0]).Num("min") == 3 && ((JsonObject)Rows(ledger)[0]).Int("hits") == 1);
        }

        static void KeyRows()
        {
            var ledger = new DamageLedger();
            var keys = new[] { Key(), Key(attacker: 3), Key(victim: 3), Key(inflictor: 1), Key(dot: 0), Key(skill: 8), Key(byPlayer: false), Key(onPlayer: true), Key(crit: true) };
            for (int round = 0; round < 2; round++)
                foreach (var key in keys) ledger.Add(key, Of(1));
            var rows = Rows(ledger);
            Check("ledger_every_part_of_the_key_splits", rows.Count == keys.Length && rows.All(r => ((JsonObject)r).Int("hits") == 2), rows.ToString());
            // Rows stay in the order their first hit came.
            Equal("ledger_row_order", "Body3", ((JsonObject)rows[1]).Str("attacker"));
            Check("ledger_no_body_no_inflictor", NullRow());
        }

        static bool NullRow()
        {
            var ledger = new DamageLedger();
            ledger.Add(Key(attacker: -1, inflictor: -1, skill: 0, byPlayer: false), Of(5));
            var row = (JsonObject)Rows(ledger)[0];
            return row["attacker"] is JsonNull && row["inflictor"] is JsonNull && row.Str("skill") == "NoneSpecified" && row.Has("attacker");
        }

        static void CapRows()
        {
            var ledger = new DamageLedger();
            for (int i = 0; i < DamageLedger.MaxRows; i++) ledger.Add(Key(victim: 1000 + i), Of(1));
            Check("ledger_full_isnt_truncated", !ledger.Truncated && Rows(ledger).Count == 500 && DamageLedger.MaxRows == 500);
            ledger.Add(Key(victim: 1), Of(4, 5, 3, 1));
            ledger.Add(Key(victim: 5), Of(2, 3, 2, 0.5f, true));
            ledger.Add(Key(victim: 1000), Of(6));                // a row that is there keeps counting
            var rows = Rows(ledger);
            Check("ledger_cap", ledger.Truncated && rows.Count == 501, rows.Count.ToString());
            Equal("ledger_other_row", "{\"other\":true,\"hits\":2,\"dealt\":6,\"raw\":8,\"toHealth\":5,\"min\":2,\"max\":4,\"proc\":1.5,\"kills\":1}",
                rows[rows.Count - 1].ToString());
            Check("ledger_known_rows_count_past_the_cap", ((JsonObject)rows[0]).Int("hits") == 2 && ((JsonObject)rows[0]).Num("max") == 6);
            ledger.Clear();
            ledger.Add(Key(), Of(1));
            Check("ledger_clear_forgets_the_cap", !ledger.Truncated && Rows(ledger).Count == 1);
        }

        static void OddRows()
        {
            // Some mods kill with an infinite hit. JSON has no infinity: the numbers it spoils are null, never 0.
            var ledger = new DamageLedger();
            ledger.Add(Key(), Of(10, 10, 10));
            ledger.Add(Key(), Of(float.PositiveInfinity, float.PositiveInfinity, 400));
            var row = (JsonObject)Rows(ledger)[0];
            Check("ledger_infinite_hit", row.Int("hits") == 2 && row["dealt"] is JsonNull && row["max"] is JsonNull && row["raw"] is JsonNull
                && row.Num("min") == 10 && row.Num("toHealth") == 410, row.ToString());
            ledger.Clear();
            ledger.Add(Key(), Of(float.NaN));
            ledger.Add(Key(), Of(5));
            row = (JsonObject)Rows(ledger)[0];
            Check("ledger_hit_of_nan", row.Int("hits") == 2 && row["dealt"] is JsonNull && row["min"] is JsonNull && row["max"] is JsonNull, row.ToString());
            // Sums are kept in double, so a long window doesn't drift, and are written rounded.
            ledger.Clear();
            for (int i = 0; i < 100000; i++) ledger.Add(Key(), Of(0.1f));
            Check("ledger_sum_precision", ((JsonObject)Rows(ledger)[0]).Num("dealt") == 10000, Rows(ledger)[0].ToString());
        }

        static void CostRows()
        {
            // It runs on every hit of a run: no hit on a known row may allocate, and neither may finding its names.
            var ledger = new DamageLedger();
            var ids = new NameIds();
            for (int i = 0; i < 50; i++) ledger.Add(Key(victim: i), Of(1));
            ids.AddObject(-77, "CommandoBody(Clone)");
            ids.AddProjectile(12, "Javelin");
            long sum = 0;
            for (int pass = 0; pass < 2; pass++)                // the first pass lets the runtime compile everything
            {
                long before = GC.GetAllocatedBytesForCurrentThread();
                for (int i = 0; i < 20000; i++)
                {
                    ids.TryObject(-77, out int a);
                    ids.TryProjectile(12, out int b);
                    sum += a + b;
                    ledger.Add(Key(victim: i % 50, inflictor: 0), Of(i));
                }
                long used = GC.GetAllocatedBytesForCurrentThread() - before;
                if (pass == 1) Check("ledger_a_hit_allocates_nothing", used == 0 && sum > 0, used + " bytes for 20,000 hits");
            }
        }

        static void NameRows()
        {
            var ids = new NameIds();
            Check("names_unknown", !ids.TryObject(5, out int none) && none == NameIds.None && !ids.TryProjectile(5, out none) && none == NameIds.None
                && NameIds.None == -1 && ids.Name(NameIds.None) == null && ids.Name(99) == null);
            int golem = ids.AddObject(5, "GolemBody(Clone)");
            Check("names_by_object", ids.TryObject(5, out int again) && again == golem && ids.Name(golem) == "GolemBody", ids.Name(golem));
            Check("names_same_name_same_number", ids.AddObject(6, "GolemBody(Clone)") == golem && ids.AddObject(7, "GolemBody") == golem
                && ids.AddObject(8, "Beetle") != golem);
            int javelin = ids.AddProjectile(3, "Javelin");
            Check("names_by_projectile", ids.TryProjectile(3, out again) && again == javelin && ids.Name(javelin) == "Javelin"
                && !ids.TryProjectile(2, out _) && !ids.TryProjectile(-1, out _) && !ids.TryProjectile(4000, out _));
            Check("names_projectile_and_object_share_a_name", ids.AddObject(9, "Javelin(Clone)") == javelin);
            Check("names_empty", ids.AddObject(10, null) == NameIds.None && ids.TryObject(10, out again) && again == NameIds.None);

            // Objects come and go all run: the lookup forgets old ones instead of growing, and keeps the numbers.
            for (int i = 0; i < NameIds.MaxObjects + 10; i++) ids.AddObject(1000 + i, "Mine(Clone)");
            Check("names_objects_are_capped", ids.Objects <= NameIds.MaxObjects && ids.Objects > 0, ids.Objects.ToString());
            Check("names_numbers_stay", ids.Name(golem) == "GolemBody" && ids.AddObject(5, "GolemBody(Clone)") == golem);

            // Trim only forgets once there are too many names, as with objects that each have a name of their own.
            ids.Trim();
            Check("names_trim_leaves_a_few", ids.Name(golem) == "GolemBody" && ids.TryProjectile(3, out _));
            for (int i = 0; i < NameIds.MaxObjects; i++) ids.AddObject(i, "Crate " + i);
            ids.Trim();
            Check("names_trim_forgets_too_many", ids.Name(golem) == null && !ids.TryObject(1, out _) && !ids.TryProjectile(3, out _)
                && ids.AddObject(5, "GolemBody(Clone)") == 0 && ids.Name(0) == "GolemBody");
        }
    }
}
