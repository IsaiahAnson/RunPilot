using System;

namespace RunPilot.Core.Tests
{
    /// <summary>Whether an autopilot round still gets anywhere. Three recorded rounds didn't and ran on to the job's
    /// limit of 1,700 s: one paused by a key 33 s in, one standing at a teleporter it never left through, one
    /// after chests it couldn't get for 20 minutes.</summary>
    [Suite("core")]
    public static class StandstillTests
    {
        static JsonValue D(string json) { return Json.Parse(json); }

        /// <summary>Does this event start the clock over? Told at second 200, and asked at second 400.</summary>
        static bool Forward(string kind, string data)
        {
            var s = new Standstill(0);
            s.Note(kind, data == null ? null : D(data), 200);
            return s.Why(Standstill.StillS + 100, 0, false) == null;
        }

        public static void Run()
        {
            var none = new Standstill(5000);        // a round can begin late in a game: both clocks start with it
            T.Check("standstill_gives_it_time", none.Why(5000 + Standstill.StillS - 0.1, 0, false) == null);
            string why = none.Why(5000 + Standstill.StillS, 0, false);
            T.Check("standstill_says_why", why != null && why.Contains("300") && why.Contains("forward"), why);

            foreach (var e in new[]
            {
                new[] { "purchase", "{\"object\":\"Chest1\",\"player\":true}" }, new[] { "item.pickup", "{\"item\":\"x\",\"player\":true}" },
                new[] { "player.levelup", "{\"level\":3}" }, new[] { "teleporter.state", "{\"state\":\"charged\",\"charge\":1}" },
                new[] { "boss.start", "{\"name\":\"x\"}" }, new[] { "boss.defeated", null }, new[] { "stage.start", null }, new[] { "stage.complete", null },
            })
                T.Check("standstill_" + e[0] + "_is_a_step_forward", Forward(e[0], e[1]));
            // Monsters come for ever, so a kill alone proves nothing; the level it brings does. What the autopilot
            // says it is trying proves nothing either.
            foreach (var e in new[]
            {
                new[] { "character.death", "{\"victim\":\"BeetleBody\",\"team\":\"Monster\",\"player\":false}" }, new[] { "purchase", "{\"object\":\"Chest1\",\"player\":false}" },
                new[] { "item.pickup", "{\"item\":\"x\",\"player\":false}" }, new[] { "item.pickup", null }, new[] { "autopilot.goal", "{\"goal\":\"Leave\"}" },
                new[] { "autopilot.stuck", "{\"goal\":\"Leave\"}" }, new[] { "autopilot.loot", "{\"dist\":3}" }, new[] { "damage.summary", "{}" }, new[] { "autopilot.where", null },
            })
                T.Check("standstill_" + e[0] + (e[1] == null ? "_without_data" : "") + "_is_none", !Forward(e[0], e[1]));

            Way();
            Charge();
            Stage();
            Paused();
        }

        static string Where(string goal, double pathLeft) { return "{\"goal\":\"" + goal + "\",\"pathLeft\":" + (int)pathLeft + "}"; }

        /// <summary>The way to the teleporter, shorter than ever on this stage: on a wide map that walk takes minutes.</summary>
        static void Way()
        {
            Func<string, double, string, double, bool> second = (g1, p1, g2, p2) =>
            {
                var s = new Standstill(0);
                s.Note("autopilot.where", D(Where(g1, p1)), 100);
                s.Note("autopilot.where", D(Where(g2, p2)), 200);
                return s.Why(Standstill.StillS + 100, 0, false) == null;
            };
            T.Check("standstill_a_shorter_way_to_the_teleporter_counts", second("GoToTeleporter", 900, "GoToTeleporter", 850)
                && second("StartTeleporter", 90, "StartTeleporter", 70) && second("Leave", 900, "Leave", 850));
            T.Check("standstill_the_same_way_doesnt", !second("Leave", 236, "Leave", 236) && !second("GoToTeleporter", 300, "GoToTeleporter", 295));
            T.Check("standstill_a_longer_way_doesnt", !second("GoToTeleporter", 300, "GoToTeleporter", 900));
            // It went after chests for 20 minutes, and every new one began with a long way that got shorter.
            T.Check("standstill_a_shorter_way_to_a_chest_doesnt", !second("Loot", 900, "Loot", 100) && !second("Pickup", 90, "Pickup", 10) && !second("SaveUp", 90, "SaveUp", 10));
            T.Check("standstill_the_first_way_is_only_the_mark", !Forward("autopilot.where", Where("GoToTeleporter", 900)));
            var again = new Standstill(0);
            again.Note("autopilot.where", D(Where("GoToTeleporter", 100)), 10);
            again.Note("autopilot.where", D(Where("GoToTeleporter", 500)), 100);
            again.Note("autopilot.where", D(Where("GoToTeleporter", 300)), 200);
            T.Check("standstill_back_where_it_was_is_no_step", again.Why(Standstill.StillS, 0, false) != null);
            var next = new Standstill(0);
            next.Note("autopilot.where", D(Where("Leave", 5)), 10);
            next.Note("stage.start", null, 20);
            next.Note("autopilot.where", D(Where("GoToTeleporter", 900)), 30);
            next.Note("autopilot.where", D(Where("GoToTeleporter", 800)), 200);
            T.Check("standstill_a_new_stage_has_its_own_way", next.Why(Standstill.StillS + 100, 0, false) == null);
        }

        /// <summary>The zone fills while it stands in it, with nothing else to show for it for minutes.</summary>
        static void Charge()
        {
            var up = new Standstill(0);
            up.Note("autopilot.where", D("{\"goal\":\"HoldZone\",\"charge\":0.2}"), 100);
            up.Note("autopilot.where", D("{\"goal\":\"Fight\",\"charge\":0.25}"), 200);
            T.Check("standstill_a_growing_charge_counts", up.Why(Standstill.StillS + 100, 0, false) == null);
            var stopped = new Standstill(0);
            stopped.Note("autopilot.where", D("{\"goal\":\"HoldZone\",\"charge\":0.2}"), 100);
            stopped.Note("autopilot.where", D("{\"goal\":\"HoldZone\",\"charge\":0.2}"), 200);
            T.Check("standstill_a_charge_that_stands_still_doesnt", stopped.Why(Standstill.StillS + 100, 0, false) != null);
            var next = new Standstill(0);
            next.Note("autopilot.where", D("{\"goal\":\"HoldZone\",\"charge\":0.9}"), 100);
            next.Note("stage.start", null, 110);
            next.Note("autopilot.where", D("{\"goal\":\"HoldZone\",\"charge\":0.2}"), 200);
            T.Check("standstill_a_new_stage_has_its_own_charge", next.Why(Standstill.StillS + 110, 0, false) == null);
        }

        /// <summary>Busy isn't the same as getting somewhere: a stage whose teleporter isn't started after StageS is
        /// given up, however many chests it bought meanwhile.</summary>
        static void Stage()
        {
            Func<double, Standstill> buying = teleporterAt =>
            {
                var s = new Standstill(0);
                for (double t = 0; t <= Standstill.StageS; t += 100)
                {
                    s.Note("purchase", D("{\"object\":\"Chest1\",\"player\":true}"), t);
                    if (t == teleporterAt) s.Note("teleporter.state", D("{\"state\":\"charging\",\"charge\":0}"), t);
                }
                return s;
            };
            var busy = buying(-1);
            T.Check("standstill_a_busy_stage_has_its_time", busy.Why(Standstill.StageS - 0.1, 0, false) == null);
            string why = busy.Why(Standstill.StageS, 0, false);
            T.Check("standstill_then_it_is_given_up", why != null && why.Contains("900") && why.Contains("teleporter"), why);
            T.Check("standstill_not_with_the_teleporter_started", buying(800).Why(Standstill.StageS, 0, false) == null);
            busy.Note("stage.start", null, Standstill.StageS);
            T.Check("standstill_a_new_stage_starts_over", busy.Why(Standstill.StageS + 1, 0, false) == null);
            // The teleporter that was started on the last stage says nothing of this one's.
            var second = buying(800);
            second.Note("stage.start", null, Standstill.StageS);
            second.Note("purchase", D("{\"object\":\"Chest1\",\"player\":true}"), 2 * Standstill.StageS - 1);
            why = second.Why(2 * Standstill.StageS, 0, false);
            T.Check("standstill_a_new_stage_needs_its_own_teleporter", why != null && why.Contains("teleporter isn't started"), why);
            // Started in the middle of a charge, it never sees the teleporter start.
            var late = buying(-1);
            late.Note("autopilot.where", D("{\"goal\":\"HoldZone\",\"charge\":0.5}"), Standstill.StageS - 1);
            T.Check("standstill_a_charge_means_it_was_started", late.Why(Standstill.StageS, 0, false) == null);
        }

        /// <summary>Game time stands still in a pause, so nothing else would ever end it.</summary>
        static void Paused()
        {
            var s = new Standstill(0);
            T.Check("standstill_a_short_pause_is_fine", s.Why(10, 1000, true) == null && s.Why(10, 1000 + Standstill.PausedS - 0.1, true) == null);
            string why = s.Why(10, 1000 + Standstill.PausedS, true);
            T.Check("standstill_a_long_pause_isnt", why != null && why.Contains("paused") && why.Contains("60"), why);
            s.Why(11, 1070, false);
            T.Check("standstill_every_pause_counts_for_itself", s.Why(11, 1071, true) == null && s.Why(11, 1071 + Standstill.PausedS - 0.1, true) == null);

            // until: {seconds} ends by itself, and may be meant to stand still. A pause stops that clock too.
            var timed = new Standstill(0, timed: true);
            T.Check("standstill_a_timed_round_may_stand_still", timed.Why(10 * Standstill.StageS, 0, false) == null);
            timed.Why(10, 0, true);
            T.Check("standstill_a_timed_round_may_not_be_paused", timed.Why(10, Standstill.PausedS, true) != null);
        }
    }
}
