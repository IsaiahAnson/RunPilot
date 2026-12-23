using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;

namespace RunPilot.Core.Tests
{
    /// <summary>Issue 120: which walks a full meter allows, and what keeps them off a cliff, on one boss and
    /// from being counted twice. The plugin only passes on what the game says, so the last part reads its source.</summary>
    [Suite("core")]
    public static class BossSearchTests
    {
        static int asked;
        static double? metres;
        static double? Route() { asked++; return metres; }

        // Meter full, boss alive and unseen, a last sighting known: the first look.
        static BossSearch Unseen(double? path)
        {
            asked = 0;
            metres = path;
            var s = new BossSearch();
            s.Note(0, 1, true, false, true);
            return s;
        }

        static SearchPoint Look(BossSearch s, double now, bool pause = false, bool inZone = true, bool visible = false,
            bool mayStart = true) => s.Note(now, 1, true, visible, true, mayStart, Route, pause, inZone);

        public static void Run()
        {
            Chase();
            EndOfPath();
            OldPath();
            FreshPath();
            BackToZone();
            OneMember();
            TwoBosses();
            Fruitless();
            Pause();
            InTheAir();
            Ends();
            NoNearer();
            Wiring();
        }

        static void Chase()
        {
            var v = new WorldView { hpFrac = 1, tpState = TpState.Charging, meterFull = true, enemiesInRange = 1, nearestEnemyDist = 45 };
            // A boss in sight 45 m off, across a ravine or over a drop: the ground path to it can be 400 m long, or
            // end at a rim. The fight mover closes in, and checks the ground.
            T.Check("full_meter_seen_enemy_left_to_fight_mover", !Objectives.ChaseEnemy(Goal.Fight, v, 25));
            // Loader with a Vagrant 20 m overhead: a chase has arrived there and stands still, the mover dodges.
            v.nearestEnemyDist = 20;
            T.Check("full_meter_melee_moves_under_flyer", !Objectives.ChaseEnemy(Goal.Fight, v, 14));
            v.nearestEnemyDist = 45;
            T.Check("full_meter_chase_guarded", Objectives.GuardChase(true, v));
            T.Check("full_meter_fixed_walk_keeps_its_rule", !Objectives.GuardChase(false, v));
            v.meterFull = false;
            T.Check("filling_meter_never_chases", !Objectives.ChaseEnemy(Goal.Fight, v, 25));
            v.tpState = TpState.Idle;
            T.Check("chase_without_charge_unchanged", Objectives.ChaseEnemy(Goal.Fight, v, 25) && !Objectives.GuardChase(true, v));
            T.Check("chase_only_far_off_in_a_fight", !Objectives.ChaseEnemy(Goal.Fight, v, 45) && !Objectives.ChaseEnemy(Goal.Retreat, v, 25));

            T.Check("chase_end_checked", LedgeGuard.CheckChaseEnd(true, false, true, 0, false));
            T.Check("chase_on_path_free", !LedgeGuard.CheckChaseEnd(true, true, true, 0, false));
            T.Check("other_chase_end_unchanged", !LedgeGuard.CheckChaseEnd(false, false, true, 0, false));
            T.Check("chase_end_keeps_jump_air_and_drop", !LedgeGuard.CheckChaseEnd(true, false, true, 7, false) &&
                !LedgeGuard.CheckChaseEnd(true, false, false, 0, false) && !LedgeGuard.CheckChaseEnd(true, false, true, 0, true));

            T.Check("bold_route_refused", BossSearch.Walkable(60, RouteProgress.Bold) == null);
            T.Check("careful_route_taken", BossSearch.Walkable(60, RouteProgress.Careful) == 60 &&
                BossSearch.Walkable(null, RouteProgress.Careful) == null);
        }

        // The agent answers with a node, or with the goal once the nodes are used up. Its answer is a tick old.
        static void EndOfPath()
        {
            V3 node = new V3(0, 0, 0), rim = new V3(9, 8, 0), boss = new V3(10, 0, 0), moved = new V3(16, 0, 0), again = new V3(22, 0, 0);
            var end = new PathEnd();
            T.Check("path_node_is_path", !end.Note(boss, node));
            T.Check("path_end_is_the_goal", end.Note(boss, boss) && end.Note(boss, boss));
            // The look moves the goal 6 m. Until the agent's next tick, three frames later, it still gives the old one.
            T.Check("path_end_goal_moved", end.Note(moved, boss));
            T.Check("path_end_until_the_tick", end.Note(moved, boss) && end.Note(moved, boss) && end.Note(moved, moved));
            T.Check("path_end_moved_twice", end.Note(again, moved) && end.Note(boss, moved) && end.Note(boss, moved));
            T.Check("path_end_new_path", !end.Note(boss, node) && !end.Note(boss, node));
            // The nodes ran out in the very frame the look moved the goal: the old goal was never answered before.
            T.Check("path_end_as_the_goal_moves", end.Note(moved, boss) && !end.Note(moved, node));
            // The last node, 1 m short of the boss and 8 m up, is still a step of the path: the guard would refuse it.
            boss = new V3(10, 7, 0);
            T.Check("path_node_by_the_goal_is_path", !end.Note(boss, rim) && !end.Note(boss, rim));
            end = new PathEnd();
            T.Check("path_first_answer", !end.Note(boss, new V3(0, 0, 0)) && end.Note(boss, boss));
        }

        // The agent keeps its path while nobody walks, and asks for a new one every 2 s. The body is elsewhere by then.
        static void OldPath()
        {
            T.Check("path_old_after_a_pause", PathEnd.Old(true, 45, .75, 0) && PathEnd.Old(true, 3600, 60, 0) && PathEnd.Old(true, 2, .75, 0));
            T.Check("path_old_after_a_shove", PathEnd.Old(true, 15, .25, 6));
            T.Check("path_kept_while_walking", !PathEnd.Old(true, 1, .02, .2) && !PathEnd.Old(true, 15, .25, 3));
            // Speed 3 at 3 frames a second: a second and a 10 m sprint between two steps, with no pause at all. A
            // new agent has its path at the next physics tick, so one in every frame would never have any.
            T.Check("path_kept_on_slow_frames", !PathEnd.Old(true, 1, .6, 0) && !PathEnd.Old(true, 1, 1, 10));
            // The game put it back on the map between two steps.
            T.Check("path_old_after_a_teleport", PathEnd.Old(true, 1, .02, 16));
            T.Check("path_old_only_when_asked", !PathEnd.Old(false, 3600, 60, 60) && !PathEnd.Old(false, 1, .02, 16));
        }

        // The way back to the zone is no chase, but it starts where the walk to the boss ended, and the agent still
        // has that path. At a rim outside the zone its next point can lie over the drop.
        static void FreshPath()
        {
            var full = new WorldView { hpFrac = 1, tpState = TpState.Charging, meterFull = true };
            bool Dropped(BossSearch search) => PathEnd.Old(Objectives.FreshPath(Goal.HoldZone, search.Walking, full), 300, 5, 0);

            var s = Unseen(60);
            Look(s, 5);
            T.Check("fresh_walk_to_boss", Dropped(s));
            Look(s, 45);
            T.Check("fresh_nobody_walks", !Dropped(s));
            Look(s, 50);
            T.Check("fresh_short_walk", s.Walking == SearchPoint.LastSight && Dropped(s));
            Look(s, 58);
            Walk(s, 63, null); Look(s, 108); Look(s, 116); Walk(s, 121, null);
            T.Check("fresh_way_back_after_third_walk", Look(s, 166, inZone: false) == SearchPoint.Center && !s.Chase && Dropped(s));
            Look(s, 170, pause: true, inZone: false);
            T.Check("fresh_not_in_a_fight", !Dropped(s));
            T.Check("fresh_way_back_after_a_fight", Look(s, 175, inZone: false) == SearchPoint.Center && !s.Chase && Dropped(s));
            s = Unseen(null);
            T.Check("fresh_way_back_after_refused_route", Look(s, 5, inZone: false) == SearchPoint.Center && !s.Chase && Dropped(s));
            // Until the new agent has a path, the walk to a fixed place is a guarded one.
            T.Check("fresh_way_back_checks_the_ground", LedgeGuard.CheckWalk(!s.Chase, false, true, 0, false));

            bool filling = false, others = false;
            foreach (Goal goal in Enum.GetValues(typeof(Goal)))
                foreach (SearchPoint point in Enum.GetValues(typeof(SearchPoint)))
                {
                    foreach (TpState state in Enum.GetValues(typeof(TpState)))
                        filling |= Objectives.FreshPath(goal, point, new WorldView { hpFrac = 1, tpState = state });
                    others |= goal != Goal.HoldZone && Objectives.FreshPath(goal, point, full);
                }
            T.Check("fresh_never_below_full_meter", !filling);
            T.Check("fresh_only_for_a_search", !others);
        }

        static void BackToZone()
        {
            var s = Unseen(null);
            T.Check("outside_refused_goes_to_center", Look(s, 5, inZone: false) == SearchPoint.Center && asked == 1);
            T.Check("outside_center_held", Look(s, 14, inZone: false) == SearchPoint.Center &&
                Look(s, 200, inZone: false) == SearchPoint.Center && asked == 1);
            T.Check("outside_center_is_no_chase", !s.Chase);
            T.Check("outside_center_ends_in_zone", Look(s, 201) == SearchPoint.None);
            // The last sighting was out there. Walking back to it would start the same round again. The first walk
            // is the center's turn anyway, the second would be the sighting's.
            T.Check("outside_sighting_spent", Look(s, 206) == SearchPoint.Center && asked == 2);
            T.Check("zone_center_is_a_chase", s.Chase);
            T.Check("outside_sighting_stays_spent", Look(s, 214) == SearchPoint.None && Look(s, 219) == SearchPoint.Center && asked == 3);
            Look(s, 220, visible: true);
            Look(s, 221);
            T.Check("new_sighting_counts_again", Look(s, 226) == SearchPoint.LastSight && s.Chase);
            // On a shelf with no way to the center either: ask for the route again instead of holding on for ever.
            foreach (var why in new[] { "stuck", "no path" })
            {
                s = Unseen(null);
                Look(s, 5, inZone: false);
                T.Check("outside_center_moving_held", !s.Walked(Goal.HoldZone, 9, false, null) && !s.Walked(Goal.HoldZone, 9, true, null));
                T.Check("outside_center_ends_" + why, s.Walked(Goal.HoldZone, 10, false, why) && s.Ended == why &&
                    Look(s, 10, inZone: false) == SearchPoint.None);
                metres = 60;
                T.Check("outside_measures_again_" + why, Look(s, 15, inZone: false) == SearchPoint.Boss && asked == 2);
            }
            s = Unseen(251);
            T.Check("outside_too_far_goes_to_center", Look(s, 5, inZone: false) == SearchPoint.Center &&
                Look(s, 14, inZone: false) == SearchPoint.Center);
            s = Unseen(null);
            s.Note(5, 1, true, false, true, true, null, false, false);
            T.Check("outside_no_body_goes_to_center", s.Note(14, 1, true, false, true, true, null, false, false) == SearchPoint.Center);
            s = Unseen(60);
            T.Check("outside_with_route_walks_it", Look(s, 5, inZone: false) == SearchPoint.Boss && s.Chase);
            Look(s, 45, inZone: false);
            T.Check("outside_after_a_walk_alternates", Look(s, 50, inZone: false) == SearchPoint.LastSight &&
                Look(s, 58, inZone: false) == SearchPoint.None);
        }

        static List<BossMember> Squad(double a, double b, bool aLives = true, bool bLives = true) =>
            new List<BossMember> { new BossMember(11, aLives, a), new BossMember(22, bLives, b) };

        static void OneMember()
        {
            var s = Unseen(60);
            T.Check("member_nearest", s.Pick(1, Squad(40, 60)) == 0 && s.Pick(2, Squad(60, 40)) == 1);
            T.Check("member_living", s.Pick(3, Squad(10, 60, aLives: false)) == 1);
            T.Check("member_none", s.Pick(4, Squad(10, 60, false, false)) == -1 && s.Pick(4, new List<BossMember>()) == -1);
            s.Pick(5, Squad(40, 60));
            Look(s, 5);
            T.Check("member_kept_on_the_walk", s.Pick(6, Squad(90, 30)) == 0 && Look(s, 6) == SearchPoint.Boss);
            int next = s.Pick(20, Squad(90, 30, aLives: false));
            T.Check("member_gone_ends_the_walk", next == 1 && Look(s, 20) == SearchPoint.None && s.Ended == "gone");
            s.Pick(25, Squad(90, 30, aLives: false));
            T.Check("member_gone_next_one_at_once", Look(s, 25) == SearchPoint.Boss && asked == 2 && s.Ended == null);

            s = Unseen(null);
            s.Pick(5, Squad(40, 60));
            T.Check("member_refused", Look(s, 5) == SearchPoint.LastSight && asked == 1);
            T.Check("member_refused_next_one", s.Pick(18, Squad(40, 60)) == 1);
            Look(s, 18);
            T.Check("member_all_refused_starts_over", asked == 2 && s.Pick(31, Squad(40, 60)) == 0);
            // Any walk that never saw it sends the next one to another member. At a rim it mostly ends by time.
            foreach (var why in new[] { "stuck", "no path", "arrived", null })
            {
                s = Unseen(60);
                s.Pick(5, Squad(40, 60));
                Walk(s, 5, why);
                T.Check("member_next_one_after_" + (why ?? "time up"), s.Pick(46, Squad(40, 60)) == 1);
            }
            // A walk that a fight held open until its end is not counted, but the next one is another member's too:
            // two of them on the same one take the 300 s that the run may stand still.
            s = Unseen(60);
            s.Pick(5, Squad(40, 60));
            Look(s, 5); Look(s, 6, pause: true);
            T.Check("member_kept_in_a_fight", s.Pick(124, Squad(60, 40)) == 0);
            Look(s, 125, pause: true);
            T.Check("member_next_one_after_a_fight", s.Pick(130, Squad(40, 60)) == 1);
            Look(s, 130); Look(s, 138);
            metres = null;
            T.Check("member_next_one_refused", s.Pick(143, Squad(40, 60)) == 1 && Look(s, 143) == SearchPoint.Center && asked == 2);
            T.Check("member_walked_then_refused_starts_over", s.Pick(156, Squad(40, 60)) == 0);
            // Seen, then lost again: a new search. It starts with the nearest one and holds nothing against any.
            s = Unseen(null);
            s.Pick(5, Squad(40, 60));
            Look(s, 5);
            Look(s, 6, visible: true);
            T.Check("member_sight_forgets_refusal", s.Pick(7, Squad(40, 60)) == 0);
            s = Unseen(60);
            s.Pick(5, Squad(40, 60));
            Look(s, 5);
            Look(s, 6, visible: true);
            T.Check("member_sight_forgets_member", s.Pick(7, Squad(60, 40)) == 1);
            s = Unseen(null);
            s.Pick(1, Squad(40, 60));
            Look(s, 1, visible: true);
            Look(s, 2); Look(s, 7);
            T.Check("member_sight_forgets_candidate", asked == 1 && s.Pick(8, Squad(40, 60)) == 0);
        }

        // Four looks a second, as the pilot takes them. The nearer boss stands past a rim, so each walk to it ends
        // by time and out of sight. The other one is in reach, and has to get its turn before the walks are used up.
        static void TwoBosses()
        {
            string Walks(List<BossMember> squad, double until = 400, bool fights = false)
            {
                var s = Unseen(60);
                string order = "";
                for (double now = .25; now < until; now += .25)
                {
                    int to = s.Pick(now, squad), before = asked;
                    if (Look(s, now, pause: fights && now % 10 >= 2) == SearchPoint.Boss && asked > before) order += "AB"[to];
                }
                return order;
            }
            T.Check("two_bosses_take_turns", Walks(Squad(40, 60)) == "ABA");
            T.Check("one_boss_gets_all_walks", Walks(Squad(40, 60, bLives: false)) == "AAA");
            // 8 of 10 s are a fight, so every walk is cut 120 s after it began. None is counted: there are more than three.
            T.Check("two_bosses_take_turns_in_fights", Walks(Squad(40, 60), 300, true) == "AB" && Walks(Squad(40, 60), 800, true) == "ABABA");
            T.Check("one_boss_gets_all_walks_in_fights", Walks(Squad(40, 60, bLives: false), 800, true) == "AAAAA");
        }

        // One walk to the boss from the look at `at`, ended as `why` says. Null: its time runs out.
        static SearchPoint Walk(BossSearch s, double at, string why)
        {
            var point = Look(s, at);
            if (why == null) Look(s, at + 40);
            else s.Walked(Goal.HoldZone, at + 40, why == "arrived", why == "arrived" ? null : why);
            return point;
        }

        // Three walks to the boss that never saw it are enough. Then only the short walks, until it is seen.
        static void Fruitless()
        {
            foreach (var why in new[] { "stuck", "no path", "no nearer", "arrived", null })
            {
                string name = (why ?? "time up").Replace(' ', '_');
                var s = Unseen(60);
                bool three = true;
                for (int i = 0; i < 3; i++)
                {
                    double at = 5 + i * 58;
                    three &= Walk(s, at, why) == SearchPoint.Boss;
                    if (i < 2) three &= Look(s, at + 45) != SearchPoint.Boss && Look(s, at + 53) == SearchPoint.None;
                }
                T.Check("walks_three_" + name, three && asked == 3);
                T.Check("walks_capped_" + name, Look(s, 166) == SearchPoint.LastSight && Look(s, 174) == SearchPoint.None &&
                    Look(s, 179) == SearchPoint.Center && Look(s, 187) == SearchPoint.None &&
                    Look(s, 192) == SearchPoint.LastSight && asked == 3);
                Look(s, 193, visible: true);
                Look(s, 194);
                T.Check("walks_again_after_sight_" + name, Look(s, 199) == SearchPoint.Boss && asked == 4);
            }
            var outside = Unseen(60);
            for (int i = 0; i < 3; i++) { Walk(outside, 5 + i * 58, "stuck"); if (i < 2) { Look(outside, 50 + i * 58); Look(outside, 58 + i * 58); } }
            T.Check("walks_capped_outside_goes_back", Look(outside, 166, inZone: false) == SearchPoint.Center && !outside.Chase &&
                Look(outside, 190, inZone: false) == SearchPoint.Center && asked == 3);
            // Walks a fight held open until their end say nothing about the way.
            var fought = Unseen(60);
            for (int i = 0; i < 4; i++)
            {
                double at = 5 + i * 138;
                Look(fought, at); Look(fought, at + 1, pause: true); Look(fought, at + 120, pause: true);
                Look(fought, at + 125); Look(fought, at + 133);
            }
            T.Check("walks_cut_by_a_fight_not_counted", asked == 4);
        }

        static void Pause()
        {
            var s = Unseen(60);
            Look(s, 5);
            T.Check("pause_keeps_the_walk", Look(s, 15, pause: true) == SearchPoint.Boss && Look(s, 60, pause: true) == SearchPoint.Boss);
            T.Check("pause_does_not_walk", s.Walking == SearchPoint.None);
            // 10 s walked before the fight: 30 s are left after it.
            T.Check("pause_resumes_same_walk", Look(s, 65) == SearchPoint.Boss && s.Walking == SearchPoint.Boss && asked == 1);
            T.Check("pause_keeps_remaining_time", Look(s, 94) == SearchPoint.Boss && Look(s, 95) == SearchPoint.None);
            s = Unseen(60);
            Look(s, 5);
            Look(s, 15, pause: true);
            T.Check("pause_bounded", Look(s, 124, pause: true) == SearchPoint.Boss && Look(s, 125, pause: true) == SearchPoint.None);
            T.Check("pause_starts_nothing", Look(s, 140, pause: true) == SearchPoint.None && asked == 1);
            T.Check("airborne_starts_nothing", Look(s, 141, mayStart: false) == SearchPoint.None);
            T.Check("free_starts_again", Look(s, 142) == SearchPoint.LastSight);

            var v = new WorldView { hpFrac = .60, tpState = TpState.Charging, meterFull = true };
            T.Check("search_runs_when_free", !Objectives.SearchPaused(v));
            v.hpFrac = .59;
            T.Check("search_paused_when_hurt", Objectives.SearchPaused(v));
            v.hpFrac = 1; v.recovering = true;
            T.Check("search_paused_in_recovery", Objectives.SearchPaused(v));
            v.recovering = false; v.enemiesInRange = 1;
            T.Check("search_paused_by_enemy", Objectives.SearchPaused(v));
        }

        // Without steering a jump over a gap ends in the gap. Time ends a walk on the ground.
        static void InTheAir()
        {
            var s = Unseen(60);
            Look(s, 5);
            T.Check("air_time_up_goes_on", Look(s, 45, mayStart: false) == SearchPoint.Boss && s.Walking == SearchPoint.Boss &&
                Look(s, 45.25, mayStart: false) == SearchPoint.Boss && Look(s, 45.5, mayStart: false) == SearchPoint.Boss);
            T.Check("air_ends_on_landing", Look(s, 45.75) == SearchPoint.None);
            // The wait counts from when the time was up, and three looks in the air are still one walk.
            T.Check("air_wait_unchanged", Look(s, 49.75) == SearchPoint.None && Look(s, 50) == SearchPoint.LastSight);
            T.Check("air_counts_one_walk", Look(s, 58) == SearchPoint.None && Look(s, 63) == SearchPoint.Boss && asked == 2);
            s = Unseen(60);
            Look(s, 5);
            T.Check("air_bounded", Look(s, 48.75, mayStart: false) == SearchPoint.Boss && Look(s, 49, mayStart: false) == SearchPoint.None);
            s = Unseen(null);
            Look(s, 5);
            T.Check("air_short_walk_too", Look(s, 13, mayStart: false) == SearchPoint.LastSight && Look(s, 13.25) == SearchPoint.None);
            // A fight held it open until its 120 s were over, and it goes on in the air.
            s = Unseen(60);
            Look(s, 5); Look(s, 6, pause: true); Look(s, 124);
            T.Check("air_open_limit_goes_on", Look(s, 125, mayStart: false) == SearchPoint.Boss && Look(s, 128.75, mayStart: false) == SearchPoint.Boss);
            T.Check("air_open_limit_bounded", Look(s, 129, mayStart: false) == SearchPoint.None);
            // The walker does not steer in a pause, and a boss in sight ends the walk wherever the body is.
            s = Unseen(60);
            Look(s, 5);
            T.Check("air_paused_ends", Look(s, 45, pause: true, mayStart: false) == SearchPoint.None);
            s = Unseen(60);
            Look(s, 5);
            T.Check("air_sight_ends", Look(s, 45, visible: true, mayStart: false) == SearchPoint.None);
        }

        // Off the path it walks straight at the boss. Pacing there is not being stuck, so the walk had its 40 s.
        static void NoNearer()
        {
            // Half seconds off the path until it says so, at the distances the stuck walk had.
            double Paced(BossSearch search, bool grounded = true)
            {
                for (int i = 1; i <= 80; i++)
                    if (search.NoNearer(.5, 45 + 3 * Math.Cos(i), grounded)) return i * .5;
                return -1;
            }
            var s = Unseen(60);
            Look(s, 5);
            double said = Paced(s);
            T.Check("no_nearer_ends_pacing", said >= BossSearch.NoNearerS && said <= BossSearch.NoNearerS + 3);
            T.Check("no_nearer_in_the_air_goes_on", Paced(s, grounded: false) < 0 && s.NoNearer(.02, 45, true));
            s.Walked(Goal.HoldZone, 20, false, "no nearer");
            Look(s, 25); Look(s, 33);
            T.Check("no_nearer_new_walk_starts_over", Look(s, 38) == SearchPoint.Boss && !s.NoNearer(.5, 60, true) && !s.NoNearer(9, 60, true));

            s = Unseen(60);
            Look(s, 5);
            bool ended = false;
            for (int i = 0; i < 38; i++) ended |= s.NoNearer(1, 60 - i * .2, true);
            T.Check("no_nearer_slow_gain_goes_on", !ended);
            // A fight took it 20 m back: the old nearest point can't be beaten in the time that was left.
            s = Unseen(60);
            Look(s, 5);
            s.NoNearer(8, 24, true);
            Look(s, 13, pause: true); Look(s, 20);
            T.Check("no_nearer_starts_over_after_a_fight", !s.NoNearer(6, 45, true) && s.NoNearer(6, 45, true));
            // Neither can it after a detour on the path. A moment on the path is none, or pacing would go on.
            double Left(double onPath)
            {
                s = Unseen(60);
                Look(s, 5);
                s.NoNearer(8, 24, true);
                for (double t = 0; t < onPath; t += .5) s.NoNearer(.5, 45, true, onPath: true);
                for (int i = 1; i <= 20; i++)
                    if (s.NoNearer(.5, 45 - i * 2, true)) return i * .5;
                return -1;
            }
            T.Check("no_nearer_measures_from_a_detour", Left(15) < 0);
            T.Check("no_nearer_a_moment_on_the_path_is_none", Left(1) > 0 && Left(1) <= 3);
            // A new route starts with a frame that has none. The detour is still one.
            double Broken(double gap, int parts)
            {
                s = Unseen(60);
                Look(s, 5);
                s.NoNearer(8, 24, true);
                for (int p = 0; p < parts; p++)
                {
                    if (p > 0 && s.NoNearer(gap, 45, true)) return 0;
                    for (double t = 0; t < 8.0 / parts; t += .5) s.NoNearer(.5, 45, true, onPath: true);
                }
                for (int i = 1; i <= 20; i++)
                    if (s.NoNearer(.5, 45 - i * 2, true)) return i * .5;
                return -1;
            }
            T.Check("no_nearer_detour_outlasts_a_new_route", Broken(.05, 2) < 0);
            T.Check("no_nearer_a_second_off_the_path_undoes_it", Broken(1, 2) > 0);
            // Five seconds of it for each second off the path: 4 s, less 2.5 or 3.5, and 4 s more.
            T.Check("no_nearer_wears_down_at_five_to_one", Broken(.5, 2) < 0 && Broken(.7, 2) > 0);
            // The time on the path before a fight says nothing about the way after it.
            s = Unseen(60);
            Look(s, 5);
            for (double t = 0; t < 4.5; t += .5) s.NoNearer(.5, 45, true, onPath: true);
            Look(s, 9.5, pause: true); Look(s, 10);
            s.NoNearer(.05, 24, true);
            for (double t = 0; t < 1; t += .5) s.NoNearer(.5, 45, true, onPath: true);
            bool walkOver = false;
            for (int i = 1; i <= 20; i++) walkOver |= s.NoNearer(.5, 45 - i * .9, true);
            T.Check("no_nearer_pause_forgets_the_path", walkOver);
            // On and off the path in turns is pacing, not a detour.
            s = Unseen(60);
            Look(s, 5);
            bool paced = false;
            for (int i = 0; i < 60; i++) paced |= s.NoNearer(.5, 45, true, onPath: i % 2 == 0);
            T.Check("no_nearer_in_turns_is_pacing", paced);
            // A detour that ends nearer than ever is a gain like any other.
            s = Unseen(60);
            Look(s, 5);
            s.NoNearer(8, 60, true);
            s.NoNearer(10, 20, true, onPath: true);
            T.Check("no_nearer_gain_on_the_path_counts", !s.NoNearer(6, 20, true) && s.NoNearer(6, 20, true));
            // Nothing is said in a pause, nor on the short walks, which end by themselves.
            Look(s, 43, pause: true);
            T.Check("no_nearer_not_in_a_pause", !s.NoNearer(30, 60, true));
            s = Unseen(null);
            Look(s, 5);
            T.Check("no_nearer_only_to_the_boss", s.Walking == SearchPoint.LastSight && !s.NoNearer(30, 60, true));
        }

        static void Ends()
        {
            foreach (var why in new[] { "arrived", "stuck", "no path", "no nearer" })
            {
                var s = Unseen(60);
                Look(s, 5);
                bool arrived = why == "arrived";
                T.Check("walker_moving_keeps_walk", !s.Walked(Goal.HoldZone, 9, false, null) && s.Walking == SearchPoint.Boss);
                T.Check("walker_ends_walk_" + why, s.Walked(Goal.HoldZone, 10, arrived, arrived ? null : why) &&
                    s.Ended == why && Look(s, 10) == SearchPoint.None && Look(s, 14.9) == SearchPoint.None);
                T.Check("walker_end_waits_" + why, Look(s, 15) == SearchPoint.LastSight && s.Ended == null);
            }
            var other = Unseen(60);
            Look(other, 5);
            T.Check("fight_walk_ends_nothing", !other.Walked(Goal.Fight, 6, true, null));
            Look(other, 7, pause: true);
            T.Check("paused_walk_not_ended", !other.Walked(Goal.HoldZone, 8, true, null) && Look(other, 9) == SearchPoint.Boss);
            other = Unseen(null);
            Look(other, 5);
            T.Check("arrived_at_sighting_waits_there", !other.Walked(Goal.HoldZone, 6, true, null) && Look(other, 7) == SearchPoint.LastSight);

            var v = new WorldView { tpState = TpState.Charging, inZone = true };
            T.Check("sighting_in_zone", Objectives.RecordVantage(v, true, true));
            T.Check("sighting_needs_boss_and_ground", !Objectives.RecordVantage(v, false, true) && !Objectives.RecordVantage(v, true, false));
            v.inZone = false;
            T.Check("sighting_outside_filling", !Objectives.RecordVantage(v, true, true));
            v.meterFull = true;
            T.Check("sighting_outside_full", Objectives.RecordVantage(v, true, true));
        }

        // Without its comments: a line that is commented out is not wired.
        static string Code(string source) => Regex.Replace(Regex.Replace(source, "//[^\n]*", ""), @"\s+", " ");

        static string Source(string file) => Code(System.IO.File.ReadAllText(
            System.IO.Path.Combine(MembersTests.Meta("PluginSource"), "RunPilot", "Auto", file)));

        // What is left in the plugin: that it asks the rules above and acts on the answer.
        static void Wiring()
        {
            string pilot = Source("Autopilot.cs"), walker = Source("Navigator.cs");
            void Has(string name, string source, string part) => T.Check(name, source.Contains(part));
            T.Check("wired_not_by_a_comment", Code("a();\r\n    // b();\r\n    c(); // d();\r\n    e();") == "a(); c(); e();");
            Has("wired_chase", pilot, "if (Objectives.ChaseEnemy(goal, sight.View, Math.Max(canReach ? FightMove.AirReachM : 14, sight.Style.Far)))");
            Has("wired_full_meter", pilot, "v.meterFull = v.tpState == TpState.Charging && tp && tp.chargeFraction >= 1;");
            Has("wired_fight_zone", pilot, "var zone = Objectives.ZoneCounts(sight.View) && sight.Teleporter ? sight.Teleporter.holdoutZoneController : null;");
            Has("wired_walk_point", pilot, "var point = sight.Search.Walking;");
            Has("wired_walk_to_boss", pilot, ": point == SearchPoint.Boss ? sight.BossAt : sight.Teleporter.transform.position;");
            Has("wired_search_chase", pilot, "chasing = sight.Search.Chase;");
            Has("wired_guard_passed_on", pilot, "guardChase: Objectives.GuardChase(chasing, sight.View),");
            // A progress report that ended the step would cost the walker a frame, and a slow frame then reads as a pause.
            T.Check("wired_progress_keeps_the_frame", Regex.Matches(pilot, @"new JobProgress\(").Count == 1 &&
                pilot.Contains("yield return new JobProgress(Summary(run, sight, null), goOn: true);"));
            Has("wired_fresh_path_passed_on", pilot, "freshPath: Objectives.FreshPath(goal, sight.Search.Walking, sight.View));");
            Has("wired_path_end", walker, "bool ended = pathEnd.Note(new V3(goal.x, goal.y, goal.z), new V3(next.x, next.y, next.z));");
            Has("wired_guard_checked", walker, "bool onPath = routed && !ended;");
            // A chase refuses a route on the floor overhead too, unless the path has run out: then the point is the
            // boss itself. A refused route is no route, so the ground is checked, and a hop out of a corner stays.
            Has("wired_chase_floor", walker, "if (hasAgent && autopilot && (fixedGoal || guardChase))");
            Has("wired_chase_floor_asked", walker, "wrongFloor = !(routed && ended) && height.RejectChase(routed, grounded, offset.x, offset.y, offset.z, " +
                "jump > 0, agent.maxJumpHeight, agent.maxSlopeAngle, routed && grounded && height.Look(now) && ShelfProbe.WayUp(foot, next, agent.maxSlopeAngle), now);");
            int read = walker.IndexOf("jump = o.desiredJumpVelocity;"), end = walker.IndexOf("bool ended = pathEnd.Note(");
            T.Check("wired_chase_floor_order", read > 0 && read < end && end < walker.IndexOf("height.RejectChase(") &&
                walker.IndexOf("height.RejectChase(") < walker.IndexOf("reachable = routed = false;") &&
                walker.IndexOf("reachable = routed = false;") < walker.IndexOf("LedgeGuard.CheckChaseEnd("));
            // The boss moves and the floor overhead stays: only a new path is judged afresh. The refusal ends with
            // the chase, or the walk to a fixed place after it would start with one.
            Has("wired_chase_floor_kept", walker, "if (!guardChase) height = default;");
            Has("wired_chase_floor_ends_with_it", walker, "if (guardChase != guarded) { guarded = guardChase; height = default; }");
            Has("wired_chase_hop", walker, "if (!rejoined && (!wrongFloor || guardChase) && grounded && !VirtualInput.Buttons.Pending(Btn.Jump))");
            Has("wired_falls_at_a_walk_off_route", walker, "bool blindFall = guarded && !grounded && !onPath;");
            Has("wired_no_sprint_in_a_blind_fall", walker, "!check && !blindFall &&");
            Has("wired_no_nearer", pilot, "if (res == NavResult.Moving && sight.Search.NoNearer(nav.Joining ? 0 : Time.deltaTime, " +
                "Vector3.Distance(body.footPosition, walkTo.Value), body.characterMotor && body.characterMotor.isGrounded, nav.OnPath)) gaveUpWhy = \"no nearer\";");
            // Before the walker notes this step's time and place, and before it reads the agent's answer. The time
            // without a path starts over with it.
            int old = walker.IndexOf("if (PathEnd.Old(freshPath, Time.frameCount - lastFrame, now - lastStep, (foot - lastFoot).magnitude)) " +
                "{ Replan(body); if (guardChase) height = default; start.Reset(); unreachableSince = -1f; }");
            T.Check("wired_old_path_dropped", old > 0 && old < walker.IndexOf("lastStep = now; lastFrame = Time.frameCount; lastFoot = foot;") &&
                old < walker.IndexOf("agent.goalPosition = goal; var o = agent.output;"));
            Has("wired_guarded_stays_careful", walker, "else if (!guardChase && !bold && falls.Allowed(goal.x, goal.y, goal.z) && now - unreachableSince > BoldAfterS)");
            Has("wired_guarded_starts_careful", walker, "if ((goal - lastGoal).sqrMagnitude > 25f || (guardChase && bold))");
            Has("wired_guard_used", walker, "LedgeGuard.CheckWalk(fixedGoal, routed, grounded, jump, dropping) || LedgeGuard.CheckChaseEnd(guardChase, onPath, grounded, jump, dropping)");
            Has("wired_walk_end", pilot, "if (sight.Search.Walked(goal, now, res == NavResult.Arrived, gaveUpWhy)) sight.NextSense = 0f;");
            // The rows that follow the walk. The agent still says reachable when its path has run out, so the row tells
            // that apart. A step that arrives has stopped the walker: its row would show reset or older values.
            Has("wired_row_path_end", walker, "Fallback = !routed; OnPath = onPath; Joining = joining;");
            Has("wired_row_path_end_told", pilot, @"w.Name(""onPath""); w.Value(nav.OnPath);");
            T.Check("wired_row_path_end_cleared", Regex.Matches(walker, "Fallback = PlannedDrop = OnPath = false;").Count == 2);
            Has("wired_row_not_on_arrival", pilot, "if (toHiddenBoss && res != NavResult.Arrived && walkTrace.Due(now, ");
            Has("wired_sighting", pilot, "if (Objectives.RecordVantage(v, s.Boss, grounded)) s.Vantage = foot;");
            Has("wired_member_lives", pilot, "s.Members.Add(new BossMember(bossBody.GetInstanceID(), bossBody.healthComponent && bossBody.healthComponent.alive, Vector3.Distance(foot, bossBody.footPosition)));");
            Has("wired_member_picked", pilot, "int chosen = s.Search.Pick(now, s.Members); if (chosen >= 0) s.BossAt = s.MemberFeet[chosen];");
            Has("wired_careful_only", pilot, "return BossSearch.Walkable(s.BossPath, kind);");
            Has("wired_look", pilot, "s.Search.Note(now, tp ? tp.chargeFraction : 0, bossAlive, s.Boss != null, s.Vantage.HasValue, grounded, route, Objectives.SearchPaused(v), v.inZone);");
            Has("wired_row_per_walk", pilot, "if (s.SearchPoint != searchPoint || s.BossAsked)");
            // Only the search itself says what the row gets, so a pause can't: no other line sets it.
            Has("wired_row_from_search", pilot, "var searchPoint = s.Search.Note(");
            T.Check("wired_pause_writes_no_row", Regex.Matches(pilot, @"\bsearchPoint = ").Count == 1);
            Has("wired_row_why", pilot, "string ended = searchPoint == SearchPoint.None ? s.Search.Ended : null;");
            // The rows of the walk itself: on no other walk, and before the search hears how the step went, so the
            // step that ends a walk is told too.
            Has("wired_trace_boss_only", pilot, "toHiddenBoss = point == SearchPoint.Boss;");
            Has("wired_trace_starts_over", pilot, "if (!toHiddenBoss) walkTrace.Reset();");
            int row = pilot.IndexOf("if (toHiddenBoss && res != NavResult.Arrived && walkTrace.Due(now, nav.LastReachable, nav.WrongFloor, nav.Bold, " +
                "nav.PathResets, nav.WalkJumpAt)) ReportWalk(nav, body, walkTo.Value, now);");
            T.Check("wired_trace_after_step", row > pilot.IndexOf("var res = nav.Step(") && row < pilot.IndexOf("sight.Search.Walked("));
            // Every path thrown away has a reason: nothing else counts one.
            T.Check("wired_reset_has_reason", Regex.Matches(walker, @"PathResets\+\+").Count == 1 &&
                walker.Contains("PathResets++; LastReset = why;"));
            Has("wired_reset_stuck", walker, "if (!rejoined && hasAgent && reachable) { Replan(body, PathReset.Stuck); if (guardChase) TellGoal(foot, goal); } " +
                "else if (!rejoined && hasAgent && !wrongFloor) { agent.InvalidatePath(); CountReset(PathReset.Stuck); }");
            // A wall can stand between the pilot and the first point of its path: walk to a start it can reach.
            Has("wired_start_when_stuck", walker, "bool rejoined = guardChase && grounded && Rejoin(body, foot, goal, ahead, joining, ended, routed, jump, now);");
            Has("wired_start_behind_a_wall", walker, "if (guardChase && !joining && grounded && routed && jump <= 0 && !ended && " +
                "start.Look(new V3(next.x, next.y, next.z), now) && !ShelfProbe.WayUp(foot, next, agent.maxSlopeAngle)) " +
                "joining = FindStart(body, foot, goal, next, now);");
            Has("wired_start_is_the_way", walker, "if (joining) { next = Place(start.Target.Value); reachable = true; routed = wrongFloor = false; jump = 0; boostAt = -1f; }");
            Has("wired_start_reached", walker, "Replan(body, PathReset.Other); TellGoal(foot, goal);");
            Has("wired_start_other_walk", walker, "if (guardChase != guarded) start.Reset();");
            Has("wired_start_ends_with_it", walker, "contour.Reset(); start.Reset(); verifiedUntil = 0f;");
            Has("wired_start_not_at_the_paths_end", walker, "else if (PathStart.WayAhead(routed, ended, jump > 0) || (routed && ShelfProbe.WayUp(foot, next, agent.maxSlopeAngle))) return false;");
            Has("wired_start_keeps_the_walk", walker, "if (stuck.InARow >= GiveUpAfter && (dropToCome || rejoined)) stuck.Reset();");
            T.Check("wired_start_joining_cleared", Regex.Matches(walker, "OnPath = false; Joining = false;").Count == 2);
            Has("wired_start_step_back", walker, "Vector3 eye = Place(PathStart.Back(feet, new V3(blocked.x, blocked.y, blocked.z))); " +
                "if (ShelfProbe.WayUp(foot, eye, slope, out float ground)) eye.y = ground; else eye = foot;");
            Has("wired_start_back_from_the_way", walker, "var ahead = next; if (joining) { next = Place(start.Target.Value);");
            Has("wired_start_ground_there", Source("ShelfProbe.cs"), "ground = hit.point.y; return ground - foot.y; }); height = ground; return way;");
            Has("wired_start_seen_from_there", walker, "to => ShelfProbe.WayUp(eye, Place(to), slope)");
            Has("wired_start_tries", walker, "if (!hasAgent || start.Spent) return false;");
            Has("wired_goal_told", walker, "agent.currentPosition = foot; agent.goalPosition = goal; }");
        }
    }
}
