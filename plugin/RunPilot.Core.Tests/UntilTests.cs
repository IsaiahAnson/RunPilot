using System;
using System.Collections.Generic;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>wait_for's conditions: the argument checks, and when a condition counts as met.</summary>
    [Suite("core")]
    public static class UntilTests
    {
        public static void Run()
        {
            SpecRows();
            BodyRows();
            GroupRows();
            HoldRows();
            TextRows();
            SteadyRows();
            SpawnRows();
            LookRows();
        }

        static JsonObject Doc(string json) { return (JsonObject)Json.Parse(json); }
        static UntilSpec Spec(string json) { return UntilSpec.Parse(Doc(json)); }

        static bool Rejects(string json, string arg, string mention = null)
        {
            return Throws<ApiException>(() => Spec(json), e => e.Kind == ErrorKind.InvalidRequest && e.Data is JsonObject d
                && d["arg"] is JsonString a && a.Value == arg && (mention == null || e.Message.Contains(mention)));
        }

        static void SpecRows()
        {
            var s = Spec("{\"riding\":true}");
            Check("until_defaults", s.Who == "player" && s.ForS == 0 && s.TimeoutS == UntilSpec.DefaultTimeoutS && !s.Any
                && s.Terms.Length == 1 && s.Terms[0].Kind == "riding" && s.Terms[0].Want);
            s = Spec("{\"who\":\"boars\",\"still\":false,\"grounded\":true,\"for_s\":0.5,\"timeout_s\":8,\"any\":true}");
            Check("until_reads_every_field", s.Who == "boars" && s.ForS == 0.5 && s.TimeoutS == 8 && s.Any
                && s.Terms.Select(t => t.Kind + t.Want).OrderBy(x => x, StringComparer.Ordinal).SequenceEqual(new[] { "groundedTrue", "stillFalse" }));
            Check("until_takes_every_flag", UntilSpec.Flags.All(f => Spec("{\"" + f + "\":true}").Terms.Single().Kind == f));
            var slot = Spec("{\"can_cast\":\"special\"}").Terms.Single();
            Check("until_can_cast", slot.Kind == "can_cast" && slot.Name == "special");
            var buff = Spec("{\"buff\":\"bdEntangle\"}").Terms.Single();
            var gone = Spec("{\"no_buff\":\"bdEntangle\"}").Terms.Single();
            Check("until_buffs", buff.Kind == "buff" && buff.Name == "bdEntangle" && buff.Want && gone.Kind == "buff" && gone.Name == "bdEntangle" && !gone.Want);
            var near = Spec("{\"near\":{\"to\":\"teleporter\",\"m\":12}}").Terms.Single();
            Check("until_near_a_target", near.Kind == "near" && near.Name == "teleporter" && near.Number == 12 && near.Point == null);
            near = Spec("{\"near\":{\"to\":[1,2.5,-3],\"m\":4}}").Terms.Single();
            Check("until_near_a_point", near.Name == null && near.Point.SequenceEqual(new[] { 1, 2.5, -3 }));
            var hp = Spec("{\"hp_below\":0.5}").Terms.Single();
            Check("until_hp", hp.Kind == "hp_below" && hp.Number == 0.5);
            var above = Spec("{\"hp_above\":0.9}").Terms.Single();
            Check("until_hp_above", above.Kind == "hp_above" && above.Number == 0.9);
            Check("until_optional", !s.Optional && Spec("{\"still\":true,\"optional\":true}").Optional && Rejects("{\"still\":true,\"optional\":1}", "optional"));
            Check("until_count", Spec("{\"who\":\"enemies\",\"count\":0}").Terms.Single().Number == 0);

            // What the command list says it takes is what the parser takes: no more, no less.
            var listed = UntilSpec.Args.Select(a => a.Name).ToList();
            string said = "";
            Throws<ApiException>(() => Spec("{\"nope\":1}"), e => { said = e.Message; return true; });
            Check("until_args_are_listed", listed.Distinct().Count() == listed.Count && UntilSpec.Flags.All(listed.Contains)
                && said.Substring(said.IndexOf(": ", StringComparison.Ordinal) + 2).Split(new[] { ", " }, StringSplitOptions.None).All(listed.Contains)
                && listed.Except(new[] { "who", "any", "for_s", "timeout_s", "optional" }).All(said.Contains), string.Join(",", listed) + " / " + said);
            Check("until_needs_a_condition", Rejects("{\"who\":\"player\",\"timeout_s\":5}", "wait_for", "riding"));
            Check("until_refuses_an_unknown_one", Rejects("{\"mounted\":true}", "mounted", "riding"));
            Check("until_refuses_a_quoted_bool", Rejects("{\"riding\":\"true\"}", "riding"));
            Check("until_refuses_a_bad_slot", Rejects("{\"can_cast\":\"ultimate\"}", "can_cast", "special"));
            Check("until_refuses_a_bad_count", Rejects("{\"count\":1.5}", "count") && Rejects("{\"count\":-1}", "count"));
            Check("until_refuses_a_bad_hp", Rejects("{\"hp_below\":40}", "hp_below") && Rejects("{\"hp_above\":-0.1}", "hp_above"));
            Check("until_refuses_a_bad_near", Rejects("{\"near\":\"teleporter\"}", "near") && Rejects("{\"near\":{\"to\":[1,2],\"m\":4}}", "near")
                && Rejects("{\"near\":{\"to\":\"x\",\"m\":0}}", "near") && Rejects("{\"near\":{\"to\":\"x\"}}", "near")
                && Rejects("{\"near\":{\"to\":\"x\",\"m\":3,\"by\":1}}", "near"));
            Check("until_refuses_bad_times", Rejects("{\"riding\":true,\"for_s\":-1}", "for_s") && Rejects("{\"riding\":true,\"timeout_s\":0}", "timeout_s")
                && Rejects("{\"riding\":true,\"timeout_s\":\"5\"}", "timeout_s"));
            Check("until_refuses_a_blank_name", Rejects("{\"who\":\"\",\"riding\":true}", "who") && Rejects("{\"buff\":\"\"}", "buff"));
            // Nothing is true of "none living" and of a living body at once.
            Check("until_refuses_dead_and_riding", Rejects("{\"alive\":false,\"riding\":true}", "alive") && Rejects("{\"count\":0,\"still\":true}", "count"));
        }

        static readonly string[] None = new string[0];
        static string[] Bodies(params string[] whyNot) { return whyNot; }

        static void BodyRows()
        {
            var run = new UntilRun(Spec("{\"riding\":true}"));
            Check("until_not_met", !run.Step(1, Bodies("no vehicle")) && run.Last == "no vehicle");
            Check("until_met", run.Step(2, Bodies((string)null)));
            run = new UntilRun(Spec("{\"riding\":true}"));
            Check("until_nobody_isnt_met", !run.Step(1, None) && run.Last == "no living body");

            run = new UntilRun(Spec("{\"who\":\"enemies\",\"still\":true}"));
            Check("until_needs_every_body", !run.Step(1, Bodies(null, "moving 4 m/s")) && run.Last == "1 of 2: moving 4 m/s");
            Check("until_every_body_is_enough", run.Step(2, Bodies(null, null)));
            run = new UntilRun(Spec("{\"who\":\"enemies\",\"still\":true,\"any\":true}"));
            Check("until_any_body_is_enough", !run.Step(1, Bodies("moving 4 m/s", "in the air")) && run.Step(2, Bodies("moving 4 m/s", null)));
        }

        static void GroupRows()
        {
            var dead = new UntilRun(Spec("{\"who\":\"enemies\",\"alive\":false}"));
            Check("until_dead", !dead.Step(1, Bodies(null, null)) && dead.Last == "2 alive" && dead.Step(2, None));
            var alive = new UntilRun(Spec("{\"who\":\"boars\",\"alive\":true}"));
            Check("until_alive", !alive.Step(1, None) && alive.Step(2, Bodies((string)null)));
            var two = new UntilRun(Spec("{\"who\":\"boars\",\"count\":2}"));
            Check("until_count_is_exact", !two.Step(1, Bodies((string)null)) && two.Last == "1 alive" && !two.Step(2, Bodies(null, null, null)) && two.Step(3, Bodies(null, null)));
            var both = new UntilRun(Spec("{\"who\":\"boars\",\"count\":2,\"still\":true}"));
            Check("until_count_and_a_body_rule", !both.Step(1, Bodies((string)null)) && !both.Step(2, Bodies(null, "moving 1 m/s")) && both.Step(3, Bodies(null, null)));
        }

        static void HoldRows()
        {
            var run = new UntilRun(Spec("{\"still\":true,\"for_s\":0.5}"));
            Check("until_hold_starts_counting", !run.Step(10, Bodies((string)null)) && !run.Step(10.4, Bodies((string)null)));
            Check("until_hold_broken_starts_again", !run.Step(10.45, Bodies("moving 2 m/s")) && !run.Step(10.6, Bodies((string)null)) && !run.Step(11, Bodies((string)null)));
            Check("until_hold_met", run.Step(11.1, Bodies((string)null)));
            run = new UntilRun(Spec("{\"still\":true,\"for_s\":0.5}"));
            run.Step(1, Bodies((string)null));
            Check("until_hold_says_so", run.Last == "true, but not for 0.5 s yet");
        }

        static void TextRows()
        {
            Equal("until_text", "player riding, not still", Spec("{\"riding\":true,\"still\":false}").ToString());
            Equal("until_text_names", "boars can_cast special, buff bdEntangle, no buff bdCloak", Spec("{\"who\":\"boars\",\"can_cast\":\"special\",\"buff\":\"bdEntangle\",\"no_buff\":\"bdCloak\"}").ToString());
            Equal("until_text_numbers", "enemies count 2, hp_below 0.5, within 12 m of teleporter", Spec("{\"who\":\"enemies\",\"count\":2,\"hp_below\":0.5,\"near\":{\"to\":\"teleporter\",\"m\":12}}").ToString());
            Equal("until_text_hold", "any of enemies still for 0.5 s", Spec("{\"who\":\"enemies\",\"still\":true,\"any\":true,\"for_s\":0.5}").ToString());
        }

        static void SteadyRows()
        {
            var s = new SteadyFrames(3, 0.1);
            Check("steady_needs_a_row_of_fast_frames", !s.Frame(0.016) && !s.Frame(0.016) && s.Frame(0.016));
            s = new SteadyFrames(3, 0.1);
            s.Frame(0.016); s.Frame(0.016); s.Frame(2.4);
            Check("steady_a_slow_frame_starts_again", !s.Frame(0.016) && !s.Frame(0.016) && s.Frame(0.016));
            Check("steady_stays_true", s.Frame(0.016));
        }

        sealed class Idle { }
        sealed class Spawn { }
        sealed class TeleportIn { }
        sealed class Main { }

        static void SpawnRows()
        {
            Type idle = typeof(Idle), spawn = typeof(Spawn), tp = typeof(TeleportIn), main = typeof(Main);
            Check("spawning_before_its_first_state", SpawnIn.Playing(null, spawn, null, main));
            Check("spawning_in_a_monsters_spawn_state", SpawnIn.Playing(spawn, spawn, null, main));
            Check("spawning_in_the_players_teleport_in", SpawnIn.Playing(tp, main, tp, main));
            Check("spawned_in_its_main_state", !SpawnIn.Playing(main, spawn, tp, main));
            // A survivor starts in its main state, so that state is never "still spawning".
            Check("spawned_when_it_starts_in_its_main_state", !SpawnIn.Playing(main, main, tp, main));
            // A rider's machine is idled by the seat: not spawning.
            Check("spawned_in_any_other_state", !SpawnIn.Playing(idle, spawn, tp, main));
        }

        /// <summary>The frame a look ended on, and whether it was on its target; 0 when it never ended.</summary>
        static string Look(int frames, Func<int, double> error, double step, Func<int, bool> blending = null)
        {
            var look = new LookSettle();
            for (int f = 1; f <= frames; f++)
                if (look.Frame(f, error(f), f == 1 ? double.NaN : step, blending != null && blending(f))) return f + " " + look.OnTarget;
            return "0";
        }

        static void LookRows()
        {
            Equal("look_takes_three_frames", "3 True", Look(10, f => 0.2, 0));
            Equal("look_waits_for_the_turn", "5 True", Look(10, f => f < 5 ? 40.0 / f : 0.1, 0));
            // The picture is one frame behind a moving target, however good the aim.
            Equal("look_on_a_moving_target", "3 True", Look(10, f => 1.4, 1.3));
            // Straight up is out of the camera's reach: the error stops shrinking, and waiting longer won't help.
            Equal("look_out_of_reach_ends_early", "9 False", Look(90, f => f < 3 ? 60 : 12, 0));
            // While the rig blends between two views the picture creeps towards the aim; that isn't being stuck.
            Equal("look_waits_out_a_blend", "61 True", Look(90, f => f <= 60 ? 10 - f * 0.1 : 0.1, 0, f => f <= 60));
            // A blend also makes the target seem to move fast, which must not pass for a moving target.
            Equal("look_strict_during_a_blend", "21 True", Look(90, f => f <= 20 ? 4 : 0.2, 5, f => f <= 20));
            Check("look_a_frame_counts_once", LookTwice());
            Equal("look_before_the_first_frame", "0", Look(1, f => double.NaN, double.NaN));
        }

        /// <summary>A frame the controller skipped (a paused or cutscene frame) repeats the last reading.</summary>
        static bool LookTwice()
        {
            var look = new LookSettle();
            for (int i = 0; i < 40; i++)
                if (look.Frame(4, 12, 0, false)) return false;
            return true;
        }
    }
}
