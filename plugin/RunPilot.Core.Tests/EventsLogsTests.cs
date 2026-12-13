using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Linq;
using System.Threading;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class EventsLogsTests
    {
        public static void Run()
        {
            RingRows();
            SignatureRows();
            RateRows();
            LogRows();
            AttributionRows();
        }

        static void RingRows()
        {
            var ring = new EventRing();
            for (int i = 0; i < 3; i++) ring.Append("run.start", null, i, i, null, "w");
            var all = ring.Read(0, null, 100);
            Check("ring_read", Seqs(all) == "1,2,3" && all.Next == 3 && all.Dropped == 0 && ring.LastSeq == 3,
                Seqs(all) + " next " + all.Next + " dropped " + all.Dropped);
            var tail = ring.Read(2, null, 100);
            Check("ring_read_after", Seqs(tail) == "3" && tail.Next == 3, Seqs(tail) + " next " + tail.Next);
            var caughtUp = ring.Read(3, null, 100);
            Check("ring_read_caught_up", caughtUp.Items.Count == 0 && caughtUp.Next == 3, "next " + caughtUp.Next);

            // overflow: the ring keeps the newest events and counts the ones a reader lost
            var small = new EventRing(4);
            for (int i = 0; i < 10; i++) small.Append("x", null, i, i, null, "w");
            var over = small.Read(0, null, 100);
            Check("ring_overflow", Seqs(over) == "7,8,9,10" && over.Dropped == 6 && over.Next == 10,
                Seqs(over) + " dropped " + over.Dropped + " next " + over.Next);
            Equal("ring_overflow_partial", 3L, small.Read(3, null, 100).Dropped);
            Equal("ring_overflow_none_lost", 0L, small.Read(6, null, 100).Dropped);

            // kinds and limit; next moves past events the filter skipped, so a reader never rescans them
            var mixed = new EventRing();
            foreach (var kind in new[] { "a", "b", "a", "c" }) mixed.Append(kind, null, 0, 0, null, "w");
            var onlyA = new HashSet<string> { "a" };
            var one = mixed.Read(0, onlyA, 1);
            Check("ring_kinds_limit", Seqs(one) == "1" && one.Items[0].Kind == "a" && one.Next == 1, Seqs(one) + " next " + one.Next);
            var rest = mixed.Read(one.Next, onlyA, 10);
            Check("ring_kinds_next", Seqs(rest) == "3" && rest.Next == 4, Seqs(rest) + " next " + rest.Next);
            var peek = mixed.Read(0, null, 0);
            Check("ring_limit_zero", peek.Items.Count == 0 && peek.Next == 0, "next " + peek.Next);

            // PROTOCOL section 5 shape
            var shapes = new EventRing();
            var data = new JsonObject();
            data["victim"] = new JsonString("Beetle");
            shapes.Append("character.death", data, 134.552, 8051, 41.3, "2026-12-08T23:16:40.101-05:00");
            shapes.Append("harness.ready", null, 2.5, 9, null, "2026-12-08T23:16:41.000-05:00");
            var events = shapes.Read(0, null, 10).Items;
            Equal("event_json",
                "{\"seq\":1,\"t\":134.552,\"wall\":\"2026-12-08T23:16:40.101-05:00\",\"frame\":8051,\"gt\":41.3,\"kind\":\"character.death\",\"data\":{\"victim\":\"Beetle\"}}",
                Show(events[0].Write));
            Equal("event_json_outside_run",
                "{\"seq\":2,\"t\":2.5,\"wall\":\"2026-12-08T23:16:41.000-05:00\",\"frame\":9,\"gt\":null,\"kind\":\"harness.ready\",\"data\":{}}",
                Show(events[1].Write));

            // WaitAfter: at once when newer events exist, woken by an append, false at the deadline
            var waiting = new EventRing();
            for (int i = 0; i < 3; i++) waiting.Append("x", null, i, i, null, "w");
            var sw = Stopwatch.StartNew();
            Check("ring_wait_already", waiting.WaitAfter(2, 1000) && sw.ElapsedMilliseconds < 200, sw.ElapsedMilliseconds + " ms");
            var appender = new Thread(() => { Thread.Sleep(30); waiting.Append("x", null, 3, 3, null, "w"); });
            sw.Restart();
            appender.Start();
            bool woke = waiting.WaitAfter(3, 1000);
            long wokeMs = sw.ElapsedMilliseconds;
            appender.Join();
            Check("ring_wait", woke && wokeMs < 500 && waiting.LastSeq == 4, "woke " + woke + " after " + wokeMs + " ms");
            sw.Restart();
            bool timedOut = !waiting.WaitAfter(4, 60);
            long waitedMs = sw.ElapsedMilliseconds;
            Check("ring_wait_timeout", timedOut && waitedMs >= 55 && waitedMs < 1000, "waited " + waitedMs + " ms");
            Check("ring_wait_negative", !waiting.WaitAfter(4, -5));
            Check("ring_bad_capacity", Throws<ArgumentOutOfRangeException>(() => new EventRing(0)));
        }

        static void SignatureRows()
        {
            var a = LogSignature.Compute("error", "Unity Log", "Index 5 out of range (0x1f, 3fa85f64-5717-4562-b3fc-2c963f66afa6)", null);
            var b = LogSignature.Compute("error", "Unity Log", "Index 7 out of range (0x2a, 0b0c0d0e-1111-2222-3333-444455556666)", null);
            Check("sig_same_after_normalize", a == b && a.Length == 8, a + " vs " + b);
            // FNV-1a 32 over the UTF-8 bytes of "error|Unity Log|Index # out of range (#, #)|"
            Equal("sig_fnv_value", "3843b1c2", a);
            Equal("sig_fnv_utf8", "a7f3ac54", LogSignature.Compute("error", "s", "\u00e9", null));
            Equal("sig_normalize_line", "Index # out of range (#, #)",
                LogSignature.NormalizeLine("Index 5 out of range (0x1f, 3fa85f64-5717-4562-b3fc-2c963f66afa6)"));
            Equal("sig_normalize_space", "took # ms, v#.#", LogSignature.NormalizeLine("  took \t 12.5 ms,\r\n v1.2.3 "));
            Equal("sig_normalize_cap", 200, LogSignature.NormalizeLine(new string('x', 250)).Length);
            Equal("sig_normalize_null", "", LogSignature.NormalizeLine(null));

            string stack = "  at Mod.A () [0x00001] in <aa>:0\n  at Mod.B ()\n  at Mod.C ()\n  at Mod.D ()";
            string sig = LogSignature.Compute("error", "Unity Log", "boom", stack);
            Check("sig_level_matters", sig != LogSignature.Compute("warning", "Unity Log", "boom", stack));
            Check("sig_source_matters", sig != LogSignature.Compute("error", "BepInEx", "boom", stack));
            Check("sig_frames_matter", sig != LogSignature.Compute("error", "Unity Log", "boom", stack.Replace("Mod.B", "Mod.E")));
            Equal("sig_top_three_frames", sig, LogSignature.Compute("error", "Unity Log", "boom", stack.Replace("Mod.D", "Mod.F")));
            Equal("sig_first_line", sig, LogSignature.Compute("error", "Unity Log", "boom\r\nand a later line 7", stack));
            Equal("sig_null_parts", 8, LogSignature.Compute(null, null, null, null).Length);

            Equal("frames_strip_offsets",
                LogSignature.TopFrames("  at X.Y.Z () [0x00075] in <abc>:0\n  at A.B () IL_0075"),
                LogSignature.TopFrames("  at X.Y.Z () [0x0001b] in <def>:0\n  at A.B () IL_0010"));
            Equal("frames_shape", "X.Y.Z ()\nA.B ()", LogSignature.TopFrames("  at X.Y.Z () [0x00075] in <abc>:0\n  at A.B () IL_0075"));
            // Unity's own format: "(at <mvid>:IL_0075)" locations, and MonoMod hook frames whose ids change every launch
            string unity1 = "Mod.Hooks.OnPulse (On.X+orig_Pulse orig, X self) (at <4c1e5d5b0f5d4a5a>:IL_0075)\n"
                + "DMD<>?-1595125824.Hook<X::Pulse>?-1137612288 (X ) (at <filename unknown>:0)\n"
                + "X.FixedUpdate () (at C:/build/X.cs:42)";
            string unity2 = "Mod.Hooks.OnPulse (On.X+orig_Pulse orig, X self) (at <9f00aa11bb22cc33>:IL_0010)\n"
                + "DMD<>?708263681.Hook<X::Pulse>?1622338011 (X ) (at <filename unknown>:0)\n"
                + "X.FixedUpdate () (at C:/build/X.cs:57)";
            Equal("frames_unity_locations", LogSignature.TopFrames(unity1), LogSignature.TopFrames(unity2));
            Equal("frames_unity_shape", "Mod.Hooks.OnPulse (On.X+orig_Pulse orig, X self)\nDMD<>?#.Hook<X::Pulse>?# (X )\nX.FixedUpdate ()",
                LogSignature.TopFrames(unity1));
            Equal("frames_top_three", "a ()\nb ()\nc ()", LogSignature.TopFrames("a ()\nb ()\nc ()\nd ()"));
            Equal("frames_top_n", "a ()", LogSignature.TopFrames("a ()\nb ()", 1));
            Equal("frames_skip_header_and_blanks", "a ()\nb ()", LogSignature.TopFrames("Stack trace:\n\n  a ()\r\n  b ()\n"));
            Equal("frames_null", "", LogSignature.TopFrames(null));
        }

        static void RateRows()
        {
            var rate = new RateDetector(20, 5);
            bool early = false;
            for (int i = 1; i <= 19; i++) early |= rate.Hit("s", i * 0.1);
            bool twentieth = rate.Hit("s", 2.0);
            bool twentyFirst = rate.Hit("s", 2.1);
            Check("rate_fires_at_threshold", !early && twentieth && !twentyFirst,
                "early " + early + ", 20th " + twentieth + ", 21st " + twentyFirst);
            bool looping = false;
            for (int i = 1; i <= 100; i++) looping |= rate.Hit("s", 2.1 + i * 0.1);   // a loop that never pauses for 5 s
            Check("rate_silent_while_looping", !looping);
            double resume = 12.1 + 6;   // 6 s after the loop's last hit
            bool beforeTwentieth = false;
            for (int i = 0; i < 19; i++) beforeTwentieth |= rate.Hit("s", resume + i * 0.01);
            Check("rate_rearms_after_quiet", !beforeTwentieth && rate.Hit("s", resume + 0.5));

            var slow = new RateDetector(20, 5);
            bool trickle = false;
            for (int i = 0; i < 40; i++) trickle |= slow.Hit("s", i * 0.5);   // 10 per 5 s at most
            Check("rate_needs_density", !trickle);

            var keyed = new RateDetector(3, 5);
            keyed.Hit("a", 0);
            keyed.Hit("a", 0.1);
            bool bFirst = keyed.Hit("b", 0.2);
            bool aThird = keyed.Hit("a", 0.3);
            Check("rate_per_key", !bFirst && aThird);

            // a late line stamped before the loop began must not look like a quiet window
            var late = new RateDetector(3, 5);
            late.Hit("k", 10);
            late.Hit("k", 11);
            bool fired = late.Hit("k", 12);
            late.Hit("k", 0);
            bool refired = late.Hit("k", 13) | late.Hit("k", 14) | late.Hit("k", 15);
            Check("rate_late_hit", fired && !refired, "fired " + fired + ", refired " + refired);

            var edge = new RateDetector(2, 5);
            edge.Hit("k", 0);
            bool atEdge = edge.Hit("k", 5.0);
            bool inside = edge.Hit("k", 5.1);
            Check("rate_window_edge", !atEdge && inside, "at 5.0 " + atEdge + ", at 5.1 " + inside);

            var sweep = new RateDetector(20, 5);
            for (int i = 0; i < 1100; i++) sweep.Hit("k" + i.ToString(CultureInfo.InvariantCulture), 0);
            for (int i = 0; i < 1024; i++) sweep.Hit("z", 10 + i * 0.001);
            Equal("rate_forgets_quiet_keys", 1, sweep.KeyCount);
            Check("rate_bad_args", Throws<ArgumentOutOfRangeException>(() => new RateDetector(0, 5))
                && Throws<ArgumentOutOfRangeException>(() => new RateDetector(20, 0)));
        }

        static void LogRows()
        {
            var store = new LogStore();
            var first = store.Add(Rec("error", "s1", 10.0, "boom", "com.example.mod"));
            var again = store.Add(Rec("error", "s1", 10.5, "boom"));
            var atEdge = store.Add(Rec("error", "s1", 11.0, "boom"));
            var merged = store.Read(0, null, null, null, 100);
            Check("logs_repeat_merges", merged.Items.Count == 1 && ReferenceEquals(first, again) && ReferenceEquals(first, atEdge)
                && first.Repeat == 3 && first.Seq == 1, Seqs(merged) + " repeat " + first.Repeat);
            var later = store.Add(Rec("error", "s1", 11.5, "boom"));   // 1.5 s after the record's first line
            Check("logs_repeat_window", later.Seq == 2 && later.Repeat == 1, "seq " + later.Seq + " repeat " + later.Repeat);
            store.Add(Rec("info", "s2", 11.6, "hello"));
            store.Add(Rec("error", "s1", 11.7, "boom"));   // same sig as seq 2, but not the last record
            var all = store.Read(0, null, null, null, 100);
            Check("logs_interleaved_kept", Seqs(all) == "1,2,3,4" && all.Next == 4, Seqs(all));
            Equal("logs_min_level", "1,2,4", Seqs(store.Read(0, "warning", null, null, 100)));
            Equal("logs_min_level_case", "1,2,4", Seqs(store.Read(0, "Warning", null, null, 100)));
            Equal("logs_sig_filter", "3", Seqs(store.Read(0, null, "s2", null, 100)));
            Equal("logs_plugin_filter", "1", Seqs(store.Read(0, null, null, "com.example.mod", 100)));
            Check("logs_bad_min", Throws<ApiException>(() => store.Read(0, "loud", null, null, 10), e => e.Kind == ErrorKind.InvalidRequest));

            // "charge 1" and "charge 2" share a signature; merged, the second line's text would be gone
            var numbered = new LogStore();
            numbered.Add(Rec("info", "s", 5.0, "charge 1"));
            numbered.Add(Rec("info", "s", 5.2, "charge 2"));
            var third = numbered.Add(Rec("info", "s", 5.4, "charge 2"));
            Check("logs_other_text_not_merged", third.Seq == 2 && third.Text == "charge 2" && third.Repeat == 2,
                "seq " + third.Seq + " '" + third.Text + "' repeat " + third.Repeat);

            var mixed = new LogStore();
            mixed.Add(Rec("error", "s", 5.0, "x"));
            var startup = Rec("error", "s", 5.2, "x");
            startup.Startup = true;
            Equal("logs_startup_not_merged", 2L, mixed.Add(startup).Seq);
            var earlier = Rec("error", "s", 4.9, "x");
            earlier.Startup = true;
            Equal("logs_earlier_not_merged", 3L, mixed.Add(earlier).Seq);
            var unsigned = new LogStore();
            unsigned.Add(Rec("info", null, 1, "a"));
            Equal("logs_null_sig_not_merged", 2L, unsigned.Add(Rec("info", null, 1, "b")).Seq);

            var small = new LogStore(4);
            for (int i = 0; i < 10; i++) small.Add(Rec("info", "s" + i.ToString(CultureInfo.InvariantCulture), i * 2, "line"));
            var tail = small.Read(0, null, null, null, 100);
            Check("logs_overflow", Seqs(tail) == "7,8,9,10" && tail.Dropped == 6 && tail.Next == 10,
                Seqs(tail) + " dropped " + tail.Dropped + " next " + tail.Next);
            var errorsOnly = small.Read(0, "error", null, null, 100);
            Check("logs_filter_next", errorsOnly.Items.Count == 0 && errorsOnly.Next == 10, "next " + errorsOnly.Next);
            Check("logs_bad_capacity", Throws<ArgumentOutOfRangeException>(() => new LogStore(0)));

            // PROTOCOL section 6 shape; exception and startup appear only when true
            var shapes = new LogStore();
            var rec = shapes.Add(Rec("error", "9f2c1a07", 140.002, "NullReferenceException: x", "com.example.mod"));
            rec.Stack = "Mod.A ()";
            shapes.Add(Rec("error", "9f2c1a07", 140.5, "NullReferenceException: x"));
            Equal("logs_json",
                "{\"seq\":1,\"t\":140.002,\"frame\":3,\"level\":\"error\",\"source\":\"Unity Log\",\"plugin\":\"com.example.mod\",\"sig\":\"9f2c1a07\",\"text\":\"NullReferenceException: x\",\"stack\":\"Mod.A ()\",\"repeat\":2}",
                Show(rec.Write));
            var flagged = new LogRecord { Seq = 5, T = 1, Frame = 0, Level = "error", Source = "BepInEx", Sig = "00000000", Text = "t", Exception = true, Startup = true, Repeat = 1 };
            Equal("logs_json_flags",
                "{\"seq\":5,\"t\":1,\"frame\":0,\"level\":\"error\",\"source\":\"BepInEx\",\"plugin\":null,\"sig\":\"00000000\",\"text\":\"t\",\"stack\":null,\"repeat\":1,\"exception\":true,\"startup\":true}",
                Show(flagged.Write));

            // summary: every line counts, repeats included; most frequent signature first
            var sum = new LogStore();
            sum.Add(Rec("error", "s1", 1.0, "boom", "com.example.mod"));
            sum.Add(Rec("error", "s1", 1.5, "boom"));
            sum.Add(Rec("warning", "s2", 3.0, "meh"));
            sum.Add(Rec("error", "s1", 4.0, "boom"));
            Equal("logs_summary",
                "{\"bySig\":[{\"sig\":\"s1\",\"level\":\"error\",\"plugin\":\"com.example.mod\",\"count\":3,\"first\":1,\"last\":4,\"text\":\"boom\"},"
                + "{\"sig\":\"s2\",\"level\":\"warning\",\"plugin\":null,\"count\":1,\"first\":3,\"last\":3,\"text\":\"meh\"}],"
                + "\"counts\":{\"fatal\":0,\"error\":3,\"warning\":1,\"message\":0,\"info\":0,\"debug\":0}}",
                Show(sum.WriteSummary));
            var evicting = new LogStore(2);
            for (int i = 0; i < 5; i++) evicting.Add(Rec("error", "e" + i.ToString(CultureInfo.InvariantCulture), i * 2, "x"));
            string evicted = Show(evicting.WriteSummary);
            Check("logs_summary_outlives_ring", evicted.Contains("\"error\":5") && evicted.Contains("\"sig\":\"e0\""), evicted);
        }

        static void AttributionRows()
        {
            Equal("attrib_first_plugin", "com.DestroyedClone.AncientScepter", Attribution.Pick(
                new[] { "System.Collections.Generic.List`1", "DMD<RootPulse>", "AncientScepter.TreebotFlower2_2", "RoR2.Projectile" },
                t => t.StartsWith("AncientScepter.") ? "com.DestroyedClone.AncientScepter" : null));
            Equal("attrib_none", null, Attribution.Pick(new[] { "RoR2.X", "UnityEngine.Y" }, _ => null));

            Func<string, string> plugins = t =>
                t.StartsWith("RunPilot.") ? "com.Mentalize.RunPilot"
                : t.StartsWith("R2API.") ? "com.bepis.r2api"
                : t.StartsWith("Mod.") ? "com.example.mod"
                : null;
            // a frame no plugin owns (a game library such as HG.) doesn't hide the mod under it
            Equal("attrib_passes_unowned_frames", "com.example.mod",
                Attribution.Pick(new[] { "HG.ArrayUtils", "KinematicCharacterController.KinematicCharacterMotor", "Mod.Hooks" }, plugins));
            // RunPilot and R2API are plugins too, but never the ones blamed
            Equal("attrib_skips_frameworks", "com.example.mod", Attribution.Pick(new[]
            {
                "RunPilot.Events", "R2API.ContentManagement.X", "(wrapper dynamic-method) RoR2.X", "On.RoR2.CharacterBody", "IL.RoR2.Y",
                "BepInEx.Logging.Logger", "HarmonyLib.Z", "MonoMod.Cil.ILContext", "Mono.Cecil.X", "Rewired.Player", "Zio.FileSystem",
                "EntityStates.Treebot.X", "UnityEngine.Debug", "Mod.Hooks",
            }, plugins));
            // A mod's own type in a game namespace (EntityStates.<Mod>.X) is still the mod's: the map, keyed by full
            // type name, decides, so the vanilla types around it in the same namespaces aren't claimed.
            Func<string, string> byType = t => t == "EntityStates.MyMod.FireBeam" ? "com.me.mymod" : t == "Other.Hooks" ? "com.other" : null;
            Equal("attrib_mod_in_game_namespace", "com.me.mymod",
                Attribution.Pick(new[] { "EntityStates.MyMod.FireBeam", "RoR2.EntityStateMachine", "Other.Hooks" }, byType));
            Equal("attrib_vanilla_in_game_namespace", "com.other",
                Attribution.Pick(new[] { "RoR2.EntityStateMachine", "EntityStates.Commando.FirePistol", "UnityEngine.Debug", "Other.Hooks" }, byType));
            Equal("attrib_null_frames", "com.example.mod", Attribution.Pick(new[] { null, "", "Mod.Hooks" }, plugins));
            Equal("attrib_no_frames", null, Attribution.Pick(new string[0], plugins));
        }

        static LogRecord Rec(string level, string sig, double t, string text, string plugin = null)
        {
            return new LogRecord { Level = level, Source = "Unity Log", Sig = sig, T = t, Frame = 3, Text = text, Plugin = plugin };
        }

        static string Seqs(ReadResult<EventRecord> r)
        {
            return string.Join(",", r.Items.Select(e => e.Seq.ToString(CultureInfo.InvariantCulture)));
        }

        static string Seqs(ReadResult<LogRecord> r)
        {
            return string.Join(",", r.Items.Select(e => e.Seq.ToString(CultureInfo.InvariantCulture)));
        }

        static string Show(Action<JsonWriter> write)
        {
            var w = new JsonWriter();
            write(w);
            return w.ToString();
        }
    }
}
