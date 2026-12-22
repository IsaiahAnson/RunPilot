using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class IncomingTests
    {
        public static void Run()
        {
            var prior = new V3(9, 0, 0);
            var now = new V3(6, 0, 0);
            var travel = new V3(-3, 0, 0);
            double Lead(V3 a, V3 b, V3 world) => Incoming.Approach(a, b, world, .15);
            T.Check("incoming_closest", Math.Abs(Lead(prior, now, travel) - .30) < .0001);
            T.Check("approach_static_object", Lead(prior, now, default) == 0);
            T.Check("overtaking_departing_object", Lead(prior, now, new V3(1, 0, 0)) == 0);
            T.Check("slow_world_drift", Lead(prior, now, new V3(-.01, 0, 0)) == 0);
            T.Check("shot_receding_relative", Lead(now, prior, travel) == 0);
            T.Check("ignore_parallel_motion", Lead(now, now, travel) == 0);
            T.Check("shot_outside_width", Lead(new V3(9, 0, 2), new V3(6, 0, 2), travel) == 0);
            T.Check("shot_above", Lead(new V3(9, 1, 0), new V3(6, 1, 0), travel) == 0);
            T.Check("shot_below", Lead(new V3(9, -2, 0), new V3(6, -2, 0), travel) == 0);
            T.Check("shot_descending", Lead(new V3(9, 3, 0), new V3(6, 2, 0), new V3(-3, -1, 0)) > 0);
            T.Check("shot_relative_crossing", Lead(new V3(9, 0, 3), new V3(6, 0, 2), travel) > 0);
            T.Check("shot_stale", Incoming.Approach(prior, now, travel, .4) == 0);
            T.Check("shot_one_frame", Incoming.Approach(prior, now, travel, 0) == 0);
            T.Check("shot_invalid", Lead(prior, now, new V3(double.NaN, 0, 0)) == 0);
            double At(double speed) => Lead(new V3(2 + speed * .15, 0, 0), new V3(2, 0, 0), new V3(-speed * .15, 0, 0));
            T.Check("shot_closing_speed_limit", At(5.9) == 0 && Math.Abs(At(6.1) - 2 / 6.1) < .0001);
            T.Check("shot_leaves", Incoming.Leaves(new V3(3, 0, 0), new V3(1, 0, 0)) && Incoming.Leaves(new V3(0, 0, -3), new V3(1, 0, -1)));
            T.Check("shot_leaves_not_yet", !Incoming.Leaves(new V3(1.9, 9, 0), new V3(1, 0, 0)) && !Incoming.Leaves(new V3(3, 0, 0), new V3(-1, 0, 0)) &&
                !Incoming.Leaves(new V3(3, 0, 0), default) && !Incoming.Leaves(new V3(double.NaN, 0, 0), new V3(1, 0, 0)));
            bool Allow(double lead = .25, bool ground = true, bool cliff = false, bool busy = false,
                Danger danger = Danger.None, double last = 2) =>
                Incoming.CanJump(lead, ground, cliff, busy, danger, last);
            T.Check("incoming_grounded", Allow());
            T.Check("incoming_too_early", !Allow(.6));
            T.Check("incoming_too_late", !Allow(.1));
            T.Check("incoming_airborne", !Allow(ground: false));
            T.Check("incoming_edge", !Allow(cliff: true));
            T.Check("incoming_windup", !Allow(danger: Danger.Nova) && !Allow(danger: Danger.Laser));
            T.Check("incoming_cover_or_utility", !Allow(busy: true));
            T.Check("incoming_cooldown", !Allow(last: 1));

            var log = new CrossingLog();
            object shot = new object(), other = new object(), player = new object();
            int calls = 0;
            CrossingResult result = default;
            log.Closed += r => { calls++; result = r; };
            int id = log.Predict(shot, player, 1, .25);
            T.Check("crossing_repeat_sample", id > 0 && id == log.Predict(shot, player, 1.1, .15));
            log.Damage(other, player, 1.2, 20);
            log.Damage(shot, other, 1.2, 20);
            log.Damage(null, player, 1.2, 20);
            T.Check("crossing_requires_both_identities", calls == 0);
            log.Damage(shot, player, 1.25, 11.5);
            log.Damage(shot, player, 1.26, 10);
            T.Check("crossing_first_hit_once", calls == 1 && result.Id == id && result.Health == 11.5 &&
                result.Outcome == ShotOutcome.Hit);
            int next = log.Predict(other, player, 2, .25);
            log.Visible(next, 2.35, new V3(-1, 0, 0), new V3(-3, 0, 0), .05);
            log.Tick(2.4);
            T.Check("crossing_wait_for_splash", calls == 1);
            log.Damage(other, player, 2.5, 4);
            T.Check("crossing_hit_beats_pass", calls == 2 && result.Outcome == ShotOutcome.Hit);
            next = log.Predict(shot, player, 3, .25);
            log.Visible(next, 3.3, new V3(2, 0, 0), new V3(4, 0, 0), .05);
            log.Tick(3.8);
            T.Check("crossing_outbound_after_due", calls == 3 && result.Id == next && result.Outcome == ShotOutcome.Passed);
            next = log.Predict(shot, player, 4, .25);
            log.Visible(next, 4.1, new V3(2, 0, 0), new V3(4, 0, 0), .05);
            log.Visible(next, 4.4, new V3(4, 0, 0), new V3(3, 0, 0), .05);
            log.Tick(4.8);
            T.Check("crossing_early_or_approaching_unknown", calls == 4 && result.Outcome == ShotOutcome.Unknown);
            next = log.Predict(shot, player, 5, .25);
            log.Damage(shot, player, 5.2, 0);
            log.Tick(5.8);
            T.Check("crossing_zero_contact", calls == 5 && result.Outcome == ShotOutcome.Contact);
            next = log.Predict(shot, player, 6, .25);
            log.Damage(shot, player, 6.9, 5);
            log.Tick(7);
            T.Check("crossing_late_damage_unknown", calls == 6 && result.Outcome == ShotOutcome.Unknown);
            next = log.Predict(shot, player, 7, .25);
            log.Spawn(shot, 7.1);
            log.Damage(shot, player, 7.2, 1);
            T.Check("crossing_pooled_object", calls == 7 && result.Id == next && result.Outcome == ShotOutcome.Unknown);
            next = log.Predict(shot, player, 8, .25);
            log.Visible(next, 8.3, new V3(1, 0, 0), new V3(3, 0, 0), .05);
            log.Clear(8.4);
            T.Check("crossing_ended_early", calls == 8 && result.Outcome == ShotOutcome.Unknown);
            for (int i = 0; i < 65; i++) log.Predict(new object(), player, 10, .3);
            T.Check("crossing_bounded", calls == 9 && result.Outcome == ShotOutcome.Unknown);
            log.Clear(10.1);
            T.Check("crossing_all_closed", calls == 73);
            Edges();
            Chances();
            Matching();
            Clearing();
            Watched();
            Passes();
        }

        /// <summary>The rule's limits belong to it on both sides, and a number that isn't one allows nothing.</summary>
        static void Edges()
        {
            bool At(double lead, double last = 2) => Incoming.CanJump(lead, true, false, false, Danger.None, last);
            T.Check("chance_lead_limits", At(.14) && At(.5) && !At(.139) && !At(.501));
            T.Check("chance_no_crossing", !At(0) && !At(double.NaN));
            T.Check("chance_wait_after_a_jump", At(.25, FightMove.JumpEveryS) && !At(.25, FightMove.JumpEveryS - .01) &&
                At(.25, double.PositiveInfinity) && !At(.25, double.NaN));
        }

        /// <summary>No jump follows a chance here, so the same crossing would meet the rule at every plan until it hits.</summary>
        static void Chances()
        {
            var log = new CrossingLog();
            var closed = new List<CrossingResult>();
            log.Closed += closed.Add;
            object shot = new object(), player = new object();
            int id = log.Predict(shot, player, 1, .45);
            bool first = log.Chance(id), again = log.Chance(id);
            int same = log.Predict(shot, player, 1.15, .3);
            T.Check("chance_once_per_crossing", first && !again && same == id && !log.Chance(same));
            T.Check("chance_needs_a_crossing", !log.Chance(0) && !log.Chance(id + 1) && !log.Chance(-1));
            log.Damage(shot, player, 1.4, 3);
            T.Check("chance_told_with_the_outcome", closed.Count == 1 && closed[0].Id == id && closed[0].Chance &&
                closed[0].Outcome == ShotOutcome.Hit);
            T.Check("chance_closed_crossing", !log.Chance(id));
            int next = log.Predict(shot, player, 3, .3, id, true);
            T.Check("chance_same_shot_again", next != id && log.Chance(next));
        }

        static CrossingResult Of(List<CrossingResult> closed, int id) => closed.FirstOrDefault(r => r.Id == id);

        /// <summary>Several shots at once: each outcome belongs to the crossing of the object that caused it.</summary>
        static void Matching()
        {
            var log = new CrossingLog();
            var closed = new List<CrossingResult>();
            log.Closed += closed.Add;
            object a = new object(), b = new object(), c = new object(), player = new object();
            int first = log.Predict(a, player, 1, .2), second = log.Predict(b, player, 1, .3), third = log.Predict(c, player, 1, .4);
            log.Chance(second);
            log.Damage(a, player, 1.2, 7);
            T.Check("outcome_of_the_right_crossing", closed.Count == 1 && closed[0].Id == first &&
                closed[0].Outcome == ShotOutcome.Hit && closed[0].Health == 7 && !closed[0].Chance);
            log.Damage(c, player, 1.4, 0);
            log.Visible(second, 1.4, new V3(2, 0, 0), new V3(4, 0, 0), .05);
            log.Tick(2);
            T.Check("outcome_each_crossing_once", closed.Count == 3 && closed.Select(r => r.Id).Distinct().Count() == 3);
            T.Check("outcome_after_another_closed", Of(closed, second).Outcome == ShotOutcome.Passed && Of(closed, second).Chance &&
                Of(closed, third).Outcome == ShotOutcome.Contact && !Of(closed, third).Chance);
            int lost = log.Predict(b, player, 5, .3);
            log.Chance(lost);
            log.Tick(5.79);
            bool early = closed.Count == 3;
            log.Tick(5.8);
            T.Check("outcome_unknown_stays_unknown", early && closed.Count == 4 && closed[3].Id == lost && closed[3].Chance &&
                closed[3].Outcome == ShotOutcome.Unknown && closed[3].Health == 0);
        }

        /// <summary>A watch that ends early says so, once for each open crossing, and what comes after belongs to none.</summary>
        static void Clearing()
        {
            var log = new CrossingLog();
            var closed = new List<CrossingResult>();
            log.Closed += closed.Add;
            object a = new object(), b = new object(), player = new object();
            int first = log.Predict(a, player, 1, .3), second = log.Predict(b, player, 1, .3);
            log.Chance(first);
            log.Visible(second, 1.35, new V3(2, 0, 0), new V3(4, 0, 0), .05);
            log.Clear(1.4);
            T.Check("clear_invents_nothing", closed.Count == 2 && closed.All(r => r.Outcome == ShotOutcome.Unknown && r.Health == 0) &&
                Of(closed, first).Chance && Of(closed, second).Id == second && !Of(closed, second).Chance);
            log.Damage(a, player, 1.45, 5);
            log.Visible(second, 1.45, new V3(2, 0, 0), new V3(4, 0, 0), .05);
            log.Tick(9);
            log.Clear(9);
            T.Check("clear_leaves_nothing_open", closed.Count == 2 && !log.Chance(first));
            T.Check("clear_starts_no_number_again", log.Predict(a, player, 10, .3) > second);
        }

        /// <summary>One rule for every outcome: the last look was at most 0.35 s old when the shot hit, or else when it was due.
        /// Without it a pause hides misses and no hits.</summary>
        static void Watched()
        {
            var log = new CrossingLog();
            var closed = new List<CrossingResult>();
            log.Closed += closed.Add;
            object shot = new object(), player = new object();
            V3 near = new V3(2, 0, 0), far = new V3(4, 0, 0);
            bool Last(ShotOutcome outcome, bool watched) => closed[closed.Count - 1].Outcome == outcome && closed[closed.Count - 1].Watched == watched;
            log.Predict(shot, player, 1, .3);
            log.Damage(shot, player, 1.3, 5);
            T.Check("watched_hit", Last(ShotOutcome.Hit, true));
            log.Predict(shot, player, 2, .5);
            log.Damage(shot, player, 2.4, 5);
            T.Check("watched_hit_after_a_gap", Last(ShotOutcome.Hit, false));
            int id = log.Predict(shot, player, 3, .5);
            log.Visible(id, 3.2, far, near, .2);
            log.Damage(shot, player, 3.5, 5);
            T.Check("watched_hit_seen_again", Last(ShotOutcome.Hit, true));
            id = log.Predict(shot, player, 4, .3);
            log.Visible(id, 4.35, near, far, .35);
            log.Tick(4.9);
            T.Check("watched_pass", Last(ShotOutcome.Passed, true));
            id = log.Predict(shot, player, 5, .5);
            log.Visible(id, 5.6, near, near, .6);
            log.Visible(id, 5.7, near, far, .1);
            log.Tick(6.1);
            T.Check("watched_pass_seen_only_after", Last(ShotOutcome.Passed, false));
            log.Predict(shot, player, 7, .3);
            log.Tick(7.9);
            T.Check("watched_unknown", Last(ShotOutcome.Unknown, true));
            log.Predict(shot, player, 8, .45);
            log.Tick(9);
            T.Check("watched_unknown_after_a_gap", Last(ShotOutcome.Unknown, false));
            log.Predict(shot, player, 10, .5);
            log.Damage(shot, player, 10.3, 0);
            log.Tick(11);
            T.Check("watched_contact_at_its_report", Last(ShotOutcome.Contact, true));
            id = log.Predict(shot, player, 12, .45);
            log.Damage(shot, player, 12.4, 0);
            log.Visible(id, 12.41, far, near, .41);
            log.Damage(shot, player, 12.42, 0);
            log.Tick(13);
            T.Check("watched_contact_at_the_first", Last(ShotOutcome.Contact, false));
            // The look has to be fresh when it hits, not when it was due.
            log.Predict(shot, player, 13.1, .5);
            log.Damage(shot, player, 13.3, 5);
            T.Check("watched_hit_early", Last(ShotOutcome.Hit, true));
            log.Predict(shot, player, 13.4, .3);
            log.Damage(shot, player, 13.9, 5);
            T.Check("watched_hit_late", Last(ShotOutcome.Hit, false));
            log.Predict(shot, player, 14, .3);
            log.Clear(14.2);
            T.Check("watched_never_got_there", Last(ShotOutcome.Unknown, false));
            id = log.Predict(shot, player, 15, .3);
            log.Visible(id, 15.7, near, far, .7);
            log.Tick(15.9);
            T.Check("pass_needs_two_near_looks", Last(ShotOutcome.Unknown, true));
        }

        /// <summary>One pass is one crossing, however it closed. Only a shot that flew away and turned back makes another.</summary>
        static void Passes()
        {
            var log = new CrossingLog();
            var closed = new List<CrossingResult>();
            log.Closed += closed.Add;
            object shot = new object(), player = new object();
            int id = log.Predict(shot, player, 1, .4);
            log.Damage(shot, player, 1.1, 5);
            int still = log.Predict(shot, player, 1.15, .2, id);
            log.Damage(shot, player, 1.3, 5);
            log.Tick(3);
            T.Check("pass_goes_on_after_its_hit", still == id && closed.Count == 1 && !log.Chance(still));
            int back = log.Predict(shot, player, 4, .3, id, true);
            T.Check("pass_turned_back", back > id && log.Predict(shot, player, 4.1, .2, back) == back);
            log.Tick(5);
            T.Check("pass_goes_on_after_its_window", closed.Count == 2 && log.Predict(shot, player, 5.1, .3, back) == back && log.Chance(back) == false);
            int open = log.Predict(shot, player, 6, .2, back, true);
            int second = log.Predict(shot, player, 6.5, .2, open, true);
            T.Check("pass_turned_back_soon", second > open && closed.Count == 3 && closed[2].Id == open &&
                closed[2].Outcome == ShotOutcome.Passed && closed[2].Watched);
            log.Damage(shot, player, 6.7, 9);
            T.Check("pass_second_has_its_own_hit", closed.Count == 4 && closed[3].Id == second && closed[3].Health == 9);
            open = log.Predict(shot, player, 8, .2, second, true);
            log.Damage(shot, player, 8.2, 0);
            log.Predict(shot, player, 8.5, .2, open, true);
            T.Check("pass_with_contact_stays_one", closed.Count == 5 && closed[4].Outcome == ShotOutcome.Contact);
            log.Spawn(shot, 9);
            int again = log.Predict(shot, player, 9.1, .3);
            T.Check("pass_of_a_pooled_object", again > open && closed.Count == 6);
        }
    }
}
