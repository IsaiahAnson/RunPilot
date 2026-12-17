using System;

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
            log.Visible(next, 2.35, new V3(-1, 0, 0), new V3(-3, 0, 0));
            log.Tick(2.4);
            T.Check("crossing_wait_for_splash", calls == 1);
            log.Damage(other, player, 2.5, 4);
            T.Check("crossing_hit_beats_pass", calls == 2 && result.Outcome == ShotOutcome.Hit);
            next = log.Predict(shot, player, 3, .25);
            log.Visible(next, 3.3, new V3(2, 0, 0), new V3(4, 0, 0));
            log.Tick(3.8);
            T.Check("crossing_outbound_after_due", calls == 3 && result.Id == next && result.Outcome == ShotOutcome.Passed);
            next = log.Predict(shot, player, 4, .25);
            log.Visible(next, 4.1, new V3(2, 0, 0), new V3(4, 0, 0));
            log.Visible(next, 4.4, new V3(4, 0, 0), new V3(3, 0, 0));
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
            log.Visible(next, 8.3, new V3(1, 0, 0), new V3(3, 0, 0));
            log.Clear(8.4);
            T.Check("crossing_ended_early", calls == 8 && result.Outcome == ShotOutcome.Unknown);
            for (int i = 0; i < 65; i++) log.Predict(new object(), player, 10, .3);
            T.Check("crossing_bounded", calls == 9 && result.Outcome == ShotOutcome.Unknown);
            log.Clear(10.1);
            T.Check("crossing_all_closed", calls == 73);
        }
    }
}
