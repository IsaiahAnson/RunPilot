using System;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class AutopilotJobTests
    {
        static bool Throws(ErrorKind kind, System.Action a)
        {
            try { a(); } catch (ApiException e) { return e.Kind == kind; }
            return false;
        }

        public static void Run()
        {
            AutopilotRun.Reset();
            var run = AutopilotRun.Begin(new UntilClock(null, 2, null), 10);
            T.Check("ap_running", AutopilotRun.Current == run && run.Goal == Goal.Wait);
            T.Check("ap_second_start_conflicts", Throws(ErrorKind.Conflict, () => AutopilotRun.Begin(new UntilClock(null, null, null), 11)));
            T.Check("ap_keeps_going", run.Check(true, 12, 1, null) == ApEnd.None);
            T.Check("ap_goal_change_reported_once", run.SetGoal(Goal.Fight, 12) && !run.SetGoal(Goal.Fight, 13) && run.Since == 12 && run.GoalChanges == 1);
            T.Check("ap_job_done_at_until", run.Check(true, 20, 2, null) == ApEnd.Done);
            run.End();
            T.Check("ap_end_frees_the_slot", AutopilotRun.Current == null);

            var second = AutopilotRun.Begin(new UntilClock(60, null, null), 0);
            T.Check("ap_job_cancels_when_owner_is_human", second.Check(false, 1, 1, null) == ApEnd.Cancelled);
            second.End();

            var third = AutopilotRun.Begin(new UntilClock(null, null, "boss.defeated"), 0);
            T.Check("ap_event_ends_it", third.Check(true, 1, 1, "purchase") == ApEnd.None && third.Check(true, 2, 1, "boss.defeated") == ApEnd.Done);
            third.End();
            var boss2 = AutopilotRun.Begin(Parse("{\"until\":{\"event\":\"boss.defeated\",\"match\":{\"name\":\"Lynx Totem\"}}}"), 0);
            T.Check("ap_event_with_a_match_ends_it", boss2.Check(true, 1, 1, "boss.defeated", Json.Parse("{\"name\":\"Stone Titan\"}")) == ApEnd.None
                && boss2.Check(true, 2, 2, "boss.defeated") == ApEnd.None
                && boss2.Check(true, 2, 2, "boss.defeated", Json.Parse("{\"name\":\"Lynx Totem\"}")) == ApEnd.Done);
            boss2.End();

            var fourth = AutopilotRun.Begin(new UntilClock(null, null, null), 0);
            AutopilotRun.RequestStop();
            T.Check("ap_stop_ends_it", fourth.Check(true, 5, 1, null) == ApEnd.Stopped);
            T.Check("ap_owner_loss_beats_stop", fourth.Check(false, 5, 1, null) == ApEnd.Cancelled);
            fourth.End();
            T.Check("ap_stop_with_none_running_is_false", !AutopilotRun.RequestStop());
            var fifth = AutopilotRun.Begin(new UntilClock(null, null, null), 0);
            T.Check("ap_old_stop_does_not_end_a_new_run", fifth.Check(true, 1, 1, null) == ApEnd.None);
            Func<string, bool, JsonValue> death = (team, player) => Json.Parse("{\"victim\":\"x\",\"team\":\"" + team + "\",\"player\":" + (player ? "true" : "false") + "}");
            fifth.Count("purchase", null); fifth.Count("item.pickup", null); fifth.Count("item.pickup", null); fifth.Count("chat", null);
            fifth.Count("character.death", death("Monster", false));
            T.Check("ap_counts_events", fifth.Purchases == 1 && fifth.Items == 2 && fifth.Kills == 1);
            // A kill is an enemy's death: not the player's, an ally's, a drone's or a neutral thing's.
            fifth.Count("character.death", death("Player", true));
            fifth.Count("character.death", death("Player", false));
            fifth.Count("character.death", death("Neutral", false));
            fifth.Count("character.death", null);
            T.Equal("ap_kills_leave_out_the_player_allies_and_neutrals", 1, fifth.Kills);
            fifth.Count("character.death", death("Lunar", false));
            fifth.Count("character.death", death("Void", false));
            T.Equal("ap_kills_count_every_enemy_team", 3, fifth.Kills);

            // Chests the player opened on this stage: a barrel, a shrine or a drone's purchase is none.
            Func<string, bool, JsonValue> buy = (thing, player) => Json.Parse("{\"object\":\"" + thing + "\",\"player\":" + (player ? "true" : "false") + "}");
            fifth.Count("purchase", buy("Chest1", true));
            fifth.Count("purchase", buy("CategoryChestUtility", true));
            fifth.Count("purchase", buy("ShrineChance", true));
            fifth.Count("purchase", buy("Chest1", false));
            T.Equal("ap_counts_the_chests_of_this_stage", 2, fifth.StageChests);
            fifth.Count("stage.start", null);
            fifth.Count("purchase", buy("Chest2", true));
            T.Check("ap_a_new_stage_starts_the_chests_over", fifth.StageChests == 1 && fifth.Purchases == 6);

            fifth.Count("purchase", buy("MultiShopTerminal", true));
            fifth.Count("purchase", buy("MultiShopTerminal", false));
            fifth.Count("purchase", buy("MultiShopEquipmentTerminal", true));
            T.Equal("count_personal_item_terminal", 2, fifth.StageChests);
            // The interact step's proof: an interact event by the player on one of its own target's objects.
            var own = new[] { 41, 42 };
            T.Check("interact_own_target_by_the_player", ActSteps.OwnInteract(Json.Parse("{\"object\":\"Chest1\",\"id\":42,\"player\":true}"), own));
            T.Check("interact_another_object_is_not_proof", !ActSteps.OwnInteract(Json.Parse("{\"object\":\"Chest1\",\"id\":77,\"player\":true}"), own));
            T.Check("interact_by_someone_else_is_not_proof", !ActSteps.OwnInteract(Json.Parse("{\"object\":\"Chest1\",\"id\":42,\"player\":false}"), own));
            T.Check("interact_without_an_id_is_not_proof", !ActSteps.OwnInteract(Json.Parse("{\"object\":\"Chest1\",\"player\":true}"), own)
                && !ActSteps.OwnInteract(null, own));
            fifth.End();

            var sixth = AutopilotRun.Begin(new UntilClock(null, 5, null), 0);
            T.Check("ap_ends_when_the_run_is_over", sixth.Check(true, 3, 1, "run.gameover") == ApEnd.RunOver && sixth.Check(true, 3, 1, "run.end") == ApEnd.RunOver);
            sixth.End();
            var seventh = AutopilotRun.Begin(new UntilClock(null, null, "run.gameover"), 0);
            T.Check("ap_until_event_wins_over_run_over", seventh.Check(true, 3, 1, "run.gameover") == ApEnd.Done);
            seventh.End();

            // autopilot.start has no policy argument in v0.2: the reader refuses what the command didn't read.
            var args = new JsonObject();
            args["policy"] = new JsonString("greedy");
            var reader = new ArgReader(args, "autopilot.start");
            reader.Obj("until");
            T.Check("ap_policy_arg_refused", Throws(ErrorKind.InvalidRequest, () => reader.Done()));

            Options();
            Speed();
            Spent();
        }

        /// <summary>Where the seconds of a round went, stage by stage and goal by goal.</summary>
        static void Spent()
        {
            var run = AutopilotRun.Begin(new UntilClock(null, null, null), 100);
            T.Equal("ap_no_stage_no_seconds", "[]", Json.Write(run.Stages(100)));
            run.OnStage(1, 100);
            run.SetGoal(Goal.Fight, 102);
            run.SetGoal(Goal.Loot, 112);
            run.OnStage(2, 115.04);
            const string one = "{\"stage\":1,\"seconds\":15,\"goals\":{\"Fight\":10,\"Loot\":3,\"Wait\":2}}";
            T.Equal("ap_seconds_by_stage_and_goal", "[" + one + ",{\"stage\":2,\"seconds\":5,\"goals\":{\"Loot\":5}}]", Json.Write(run.Stages(120.04)));
            run.SetGoal(Goal.Fight, 120.04);
            run.SetGoal(Goal.Loot, 127.04);
            run.SetGoal(Goal.Fight, 128.04);
            T.Equal("ap_seconds_of_a_goal_add_up", "[" + one + ",{\"stage\":2,\"seconds\":14,\"goals\":{\"Fight\":8,\"Loot\":6}}]", Json.Write(run.Stages(129.04)));
            T.Equal("ap_asking_twice_changes_nothing", Json.Write(run.Stages(129.04)), Json.Write(run.Stages(129.04)));
            run.OnStage(2, 130.04);
            T.Equal("ap_the_same_stage_goes_on", 2, run.Stages(131.04).Count);
            // until: {stage: 3} ends the round as stage 3 starts. It played none of that one.
            run.OnStage(3, 131.04);
            T.Equal("ap_a_stage_it_only_reached_isnt_listed", 2, run.Stages(131.06).Count);
            run.End();
        }

        /// <summary>Who puts the time scale back after a fast round: the round, wherever the game still has the round's own.
        /// Each row is the scale as the round is over (or later, when the row goes on) and the one the next run in the same
        /// game has.</summary>
        static void Speed()
        {
            Func<double, Action<Game>, Game> after = (speed, play) =>
            {
                var game = new Game();
                game.Scale = speed;
                play(game);
                RoundSpeed.Over(speed, game);
                return game;
            };
            Func<Game, string> now = game => game.Scale.ToString("0.##") + ", next run " + game.NextRun().ToString("0.##");

            T.Equal("speed_goes_back_to_one", "1, next run 1", now(after(2, g => { })));
            T.Equal("speed_goes_back_though_the_game_keeps_floats", "1, next run 1", now(after(1.1, g => { })));
            T.Equal("speed_somebody_chose_in_a_round_at_one_stays", "3, next run 1", now(after(1, g => g.Scale = 3)));
            T.Equal("speed_a_round_at_one_has_nothing_to_put_back", 1, after(1, g => { }).Sets);
            T.Equal("speed_somebody_chose_meanwhile_stays", "3, next run 1", now(after(2, g => g.Scale = 3)));
            T.Equal("speed_a_held_game_stays_held", "0, next run 1", now(after(2, g => g.Scale = 0)));

            // The pause control keeps the scale from before a pause, and sets it again long after the pause is over.
            T.Equal("speed_a_pause_in_the_round_doesnt_bring_it_back", "1, next run 1", now(after(2, g => { g.Pause(); g.Unpause(); })));
            T.Equal("speed_a_pause_before_somebody_chose_doesnt_either", "3, next run 1", now(after(2, g => { g.Pause(); g.Unpause(); g.Scale = 3; })));
            T.Equal("speed_a_paused_game_stays_paused", "0, next run 1", now(after(2, g => g.Pause())));
            var paused = after(2, g => g.Pause());
            paused.Unpause();
            T.Equal("speed_goes_back_when_the_pause_ends", "1, next run 1", now(paused));
            foreach (double value in new[] { 0.0, 1.0 })
            {
                var told = after(2, g => g.Pause());
                told.Scale = value;
                told.Unpause();
                T.Equal("speed_time_scale_" + value + "_in_the_pause_doesnt_bring_it_back", "1, next run 1", now(told));
            }
            var behind = after(2, g => { g.Pause(); g.Scale = 1; });
            behind.Unpause();
            T.Equal("speed_a_round_that_went_on_behind_the_pause_screen", "1, next run 1", now(behind));
            var other = after(2, g => { g.Scale = 3; g.Pause(); });
            other.Unpause();
            T.Check("speed_the_pause_brings_back_somebody_elses", other.Scale == 3);
            T.Equal("speed_the_run_was_left_in_the_round", "1, next run 1", now(after(2, g => { g.Pause(); g.Unpause(); g.Leave(); })));
        }

        /// <summary>The game's clock and its pause control, the way RoR2.PauseStopController works (the members_pause_ rows):
        /// it keeps the scale it finds as it is made and as a pause begins, and sets that one as a pause ends, as the run is
        /// left and as a lobby opens, whether the game was paused or not.</summary>
        sealed class Game : IGameClock
        {
            float scale = 1, kept = 1;

            /// <summary>How often the clock was set: each time is an event for whoever reads them.</summary>
            public int Sets;

            public double Scale { get { return scale; } set { scale = (float)value; Sets++; } }

            /// <summary>The real one throws too when it is written after its control has gone with the run.</summary>
            public double AfterPause
            {
                get { return kept; }
                set { if (float.IsNaN(kept)) throw new System.InvalidOperationException("no pause control"); kept = (float)value; }
            }

            public void Pause() { kept = scale; scale = 0; }

            public void Unpause() { scale = kept; }

            /// <summary>The control goes with the run.</summary>
            public void Leave() { scale = kept; kept = float.NaN; }

            /// <summary>Leaves the run when there still is one, opens the next lobby and says the scale it starts with.</summary>
            public double NextRun()
            {
                if (!float.IsNaN(kept)) Leave();
                kept = scale;
                return scale;
            }
        }

        static AutopilotOptions Parse(string json)
        {
            return AutopilotOptions.Parse(new ArgReader((JsonObject)Json.Parse(json), "autopilot.start"));
        }

        /// <summary>What autopilot.start takes. A call without the newer options has to play as it always has.</summary>
        static void Options()
        {
            T.Equal("options_loot_modes", "full,near,none", string.Join(",", AutopilotOptions.LootModes));
            var plain = Parse("{}");
            T.Check("options_default_is_today", plain.Loot == LootMode.Full && !plain.Until.Done(1e9, 99, "run.end"));
            T.Check("options_loot_is_read", Parse("{\"loot\":\"full\"}").Loot == LootMode.Full && Parse("{\"loot\":\"near\"}").Loot == LootMode.Near
                && Parse("{\"loot\":\"none\"}").Loot == LootMode.None);
            T.Check("options_unknown_loot_is_refused", T.Throws<ApiException>(() => Parse("{\"loot\":\"some\"}"), e => e.Kind == ErrorKind.InvalidRequest && e.Message.Contains("full, near, none")));
            // They were accepted and dropped, so a caller thought the autopilot would play only those goals.
            foreach (string old in new[] { "{\"goals\":[\"Loot\"]}", "{\"goals\":[]}", "{\"seed\":7}", "{\"until\":{\"stage\":2},\"seed\":0}" })
                T.Check("options_" + old + "_is_refused_and_names_loot", T.Throws<ApiException>(() => Parse(old), e => e.Kind == ErrorKind.InvalidRequest && e.Message.Contains("loot")
                    && e.Message.Contains("near") && e.Message.Contains("none")));
            T.Check("options_unknown_names_say_what_it_takes", T.Throws<ApiException>(() => Parse("{\"policy\":\"greedy\"}"), e => e.Kind == ErrorKind.InvalidRequest
                && e.Message.Contains("until, loot, speed") && !e.Message.Contains("goals")));
            T.Check("options_speed", Parse("{\"speed\":1}").Speed == 1 && Parse("{\"speed\":2.5}").Speed == 2.5 && Parse("{\"speed\":3}").Speed == 3);
            T.Check("options_a_speed_of_one_is_a_speed", plain.Speed != Parse("{\"speed\":1}").Speed && plain.Speed == Parse("{\"speed\":null}").Speed);
            foreach (string bad in new[] { "0", "0.5", "3.1", "\"2\"", "true" })
                T.Check("options_speed_" + bad + "_is_refused", T.Throws<ApiException>(() => Parse("{\"speed\":" + bad + "}"), e => e.Kind == ErrorKind.InvalidRequest
                    && e.Message.Contains("speed") && e.Message.Contains("1") && e.Message.Contains("3")));
            T.Check("options_until_stage", !Parse("{\"until\":{\"stage\":2}}").Until.Done(0, 1, null) && Parse("{\"until\":{\"stage\":2}}").Until.Done(0, 2, null));
            T.Check("options_until_event", Parse("{\"until\":{\"event\":\"boss.defeated\"}}").Until.Done(0, 1, "boss.defeated"));
            var secs = Parse("{\"until\":{\"seconds\":5}}").Until;
            T.Check("options_until_seconds", !secs.Done(100, 1, null) && secs.Done(105, 1, null));
            T.Check("options_until_seconds_ends_by_itself", secs.Timed && !plain.Until.Timed && !Parse("{\"until\":{\"stage\":2}}").Until.Timed);
            var left = Parse("{\"until\":{\"event\":\"teleporter.state\",\"match\":{\"state\":\"finished\"}}}").Until;
            T.Check("options_until_match", !left.Done(0, 1, "teleporter.state", Json.Parse("{\"state\":\"charged\"}")) && left.Done(0, 1, "teleporter.state", Json.Parse("{\"state\":\"finished\"}")));
            T.Check("options_until_match_goes_with_an_event", T.Throws<ApiException>(() => Parse("{\"until\":{\"stage\":2,\"match\":{\"state\":\"finished\"}}}"), e => e.Kind == ErrorKind.InvalidRequest && e.Message.Contains("event"))
                && T.Throws<ApiException>(() => Parse("{\"until\":{\"event\":\"boss.defeated\",\"match\":\"x\"}}"), e => e.Kind == ErrorKind.InvalidRequest && e.Message.Contains("match")));
            // autopilot.begin says what was asked for, so a report doesn't have to guess which kind of round it was.
            Func<string, string> said = json =>
            {
                var w = new JsonWriter();
                w.BeginObject();
                Parse(json).Write(w);
                w.EndObject();
                return w.ToString();
            };
            T.Equal("options_say_what_was_asked", "{\"until\":{\"event\":\"teleporter.state\",\"match\":{\"state\":\"finished\"}},\"loot\":\"near\"}",
                said("{\"loot\":\"near\",\"until\":{\"event\":\"teleporter.state\",\"match\":{\"state\":\"finished\"}},\"speed\":2}"));
            T.Equal("options_say_the_default", "{\"loot\":\"full\"}", said("{}"));
            T.Check("options_until_refuses_what_it_doesnt_know", T.Throws<ApiException>(() => Parse("{\"until\":{\"boss\":1}}"), e => e.Message.Contains("boss"))
                && T.Throws<ApiException>(() => Parse("{\"until\":{\"seconds\":0}}"), e => e.Kind == ErrorKind.InvalidRequest)
                && T.Throws<ApiException>(() => Parse("{\"until\":{\"stage\":1.5}}"), e => e.Kind == ErrorKind.InvalidRequest));
        }
    }
}
