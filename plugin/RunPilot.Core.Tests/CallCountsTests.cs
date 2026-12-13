using System;
using System.Linq;
using System.Threading;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>The counters behind calls.watch: one per watched method, and one per sound the game asked for.</summary>
    [Suite("core")]
    public static class CallCountsTests
    {
        static string Call(CallCounts counts, int slot)
        {
            var w = new JsonWriter();
            w.BeginObject();
            counts.WriteCall(w, slot);
            w.EndObject();
            return w.ToString();
        }

        static JsonArray Sounds(CallCounts counts, Func<uint, string> nameOf = null)
        {
            var w = new JsonWriter();
            counts.WriteSounds(w, nameOf ?? (id => null));
            return (JsonArray)Json.Parse(w.ToString());
        }

        public static void Run()
        {
            var counts = new CallCounts();
            const string none = "{\"count\":0,\"firstT\":null,\"lastT\":null,\"firstGt\":null,\"lastGt\":null}";
            Equal("counts_start_at_none", none, Call(counts, 0));
            counts.Call(0, 10.5, 2);
            counts.Call(0, 11.25, 2.75);
            counts.Call(0, 12, double.NaN);
            counts.Call(CallSpec.MaxMethods - 1, 3, double.NaN);
            Equal("counts_one_method", "{\"count\":3,\"firstT\":10.5,\"lastT\":12,\"firstGt\":2,\"lastGt\":null}", Call(counts, 0));
            Equal("counts_outside_a_run", "{\"count\":1,\"firstT\":3,\"lastT\":3,\"firstGt\":null,\"lastGt\":null}", Call(counts, CallSpec.MaxMethods - 1));
            Equal("counts_the_others_stay", none, Call(counts, 1));
            counts.Clear();
            Equal("counts_clear", none, Call(counts, 0));

            SoundRows();
            ThreadRow();
        }

        static void SoundRows()
        {
            // The engine's own id for a name: two that every Wwise project has.
            Equal("sounds_id_of_a_name", 1355168291u, CallCounts.SoundId("Init"));
            Equal("sounds_id_ignores_case", 3803692087u, CallCounts.SoundId("MASTER audio Bus"));

            var counts = new CallCounts();
            Equal("sounds_start_with_none", "[]", Sounds(counts).ToString());
            counts.Sound("Play_item_use", 1, 0.5);
            counts.Sound("Play_item_use", 2, 1.5);
            counts.Sound(77u, 3, 2.5);
            Equal("sounds_by_name_and_by_id", "[{\"name\":\"Play_item_use\",\"id\":" + CallCounts.SoundId("Play_item_use")
                + ",\"count\":2,\"firstT\":1,\"lastT\":2,\"firstGt\":0.5,\"lastGt\":1.5},{\"name\":null,\"id\":77,\"count\":1,\"firstT\":3,\"lastT\":3,\"firstGt\":2.5,\"lastGt\":2.5}]",
                Sounds(counts).ToString());
            Equal("sounds_name_from_the_game", "Play_known", ((JsonObject)Sounds(counts, id => id == 77 ? "Play_known" : null)[1]).Str("name"));

            // The same sound by id and by name is one sound, whichever came first.
            counts.Sound(CallCounts.SoundId("Play_item_use"), 4, 3);
            counts.Sound(CallCounts.SoundId("Play_late"), 5, 4);
            counts.Sound("Play_late", 6, 5);
            var rows = Sounds(counts);
            Check("sounds_one_row_for_a_name_and_its_id", rows.Count == 3 && ((JsonObject)rows[0]).Int("count") == 3
                && ((JsonObject)rows[2]).Str("name") == "Play_late" && ((JsonObject)rows[2]).Int("count") == 2, rows.ToString());
            counts.Clear();
            Equal("sounds_clear", "[]", Sounds(counts).ToString());

            for (uint i = 0; i < CallCounts.MaxSounds + 5; i++) counts.Sound(i + 1, i, i);
            counts.Sound(1u, 999, 999);
            rows = Sounds(counts);
            var last = (JsonObject)rows[rows.Count - 1];
            Check("sounds_are_capped", counts.Truncated && rows.Count == CallCounts.MaxSounds + 1 && last.Bool("other") && last.Int("count") == 5
                && ((JsonObject)rows[0]).Int("count") == 2, rows.Count + " rows");
            counts.Clear();
            Check("sounds_clear_the_cap", !counts.Truncated);
        }

        static void ThreadRow()
        {
            var counts = new CallCounts();
            var threads = Enumerable.Range(0, 4).Select(n => new Thread(() =>
            {
                for (int i = 0; i < 20000; i++)
                {
                    counts.Call(2, i, i);
                    counts.Sound("Play_" + i % 7, i, i);
                }
            })).ToArray();
            foreach (var t in threads) t.Start();
            foreach (var t in threads) t.Join();
            long sounds = Sounds(counts).Sum(r => ((JsonObject)r).Int("count"));
            Check("counts_from_many_threads", Call(counts, 2).StartsWith("{\"count\":80000,") && sounds == 80000, Call(counts, 2) + " and " + sounds + " sounds");
        }
    }
}
