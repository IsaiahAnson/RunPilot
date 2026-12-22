using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>The step behind cover during a Nova: which point, whether the push from there stays on the ground,
    /// and when to stand still.</summary>
    [Suite("core")]
    public static class NovaShelterTests
    {
        public static void Run()
        {
            Choice();
            Push();
            PushIntoTerrain();
            PushPastARise();
            PushPastSomethingNarrow();
            PushInTheOpen();
            Arrival();
            KnockedAway();
            BrokenOff();
            WalkTime();
            OnTheFloor();
            TenMetres();
            HiddenWalk();
            Wiring();
        }

        // Every spot is (metres, degrees from the straight retreat). Only the named ones pass the survey.
        static (int, double)? Pick(double speed, (int, double)[] safe, out int metres, out List<(int, double)> asked,
            Func<(int, double), bool> room = null)
        {
            var all = asked = new List<(int, double)>();
            return NovaShelter.Choose<(int, double)>(speed, (ring, degrees) =>
            {
                all.Add((ring, degrees));
                return safe == null || safe.Contains((ring, degrees)) ? (ring, degrees) : ((int, double)?)null;
            }, room ?? (_ => true), out metres);
        }

        static void Choice()
        {
            var first = Pick(7, null, out int metres, out var asked);
            Check("shelter_straight_back_first", first == (4, 0) && metres == 4, first + " " + metres);
            Equal("shelter_nearest_to_the_retreat_first", "0 -22.5 22.5 -45 45 -67.5 67.5 -90 90 -112.5 112.5 -135 135 -157.5 157.5 -180",
                string.Join(" ", asked.Take(16).Select(a => a.Item2.ToString(System.Globalization.CultureInfo.InvariantCulture))));
            Check("shelter_same_sixteen_ways_on_each_ring", asked.Count == 48 &&
                new[] { 4, 7, 10 }.All(ring => asked.Where(a => a.Item1 == ring)
                    .Select(a => (a.Item2 + 360) % 360).Distinct().Count() == 16));

            // One step left of the retreat beats a quarter turn right of it.
            var near = Pick(7, new (int, double)[] { (4, 90), (4, -22.5) }, out _, out _);
            Check("shelter_small_turn_beats_large", near == (4, -22.5), near.ToString());

            var shorter = Pick(7, new (int, double)[] { (7, 0), (4, 157.5) }, out metres, out _);
            Check("shelter_four_before_seven", shorter == (4, 157.5) && metres == 4, shorter + " " + metres);
            var longer = Pick(7, new (int, double)[] { (7, 45), (10, 0) }, out metres, out _);
            Check("shelter_seven_when_no_four", longer == (7, 45) && metres == 7, longer + " " + metres);

            var none = Pick(7, new (int, double)[] { (10, 0) }, out metres, out asked);
            Check("shelter_no_safe_short_step", none == null && metres == 10, none + " " + metres);
            Check("shelter_nothing_safe", Pick(7, new (int, double)[0], out metres, out _) == null && metres == 10);
            Check("shelter_no_step_too_slow_to_finish", Pick(5, new (int, double)[] { (7, 0) }, out metres, out _) == null && metres == 10);
            Check("shelter_no_step_at_unknown_speed", Pick(0, null, out metres, out _) == null && metres == 10);
            Equal("shelter_survey_finishes_after_a_pick", 48, asked.Count);
        }

        static void Push()
        {
            // Next spot when the push from the first one ends over a drop.
            var tried = new List<(int, double)>();
            bool Room((int, double) spot) { tried.Add(spot); return spot == (4, 22.5); }
            var next = Pick(7, null, out int metres, out _, Room);
            Check("shelter_skip_a_spot_with_a_drop_behind", next == (4, 22.5) && metres == 4, next + " " + metres);
            Check("shelter_push_asked_for_short_steps_until_one_fits", tried.SequenceEqual(new (int, double)[] { (4, 0), (4, -22.5), (4, 22.5) }),
                string.Join(" ", tried));
            next = Pick(7, null, out metres, out _, _ => false);
            Check("shelter_no_short_step_without_push_room", next == null && metres == 10, next + " " + metres);

            // The charge is at the origin and the spot 4 m along x: the push goes on along x.
            var spot4 = new V3(4, 2, 0);
            var asked = new List<V3>();
            bool Flat(V3 p) { asked.Add(p); return true; }
            Check("push_flat_ground", NovaFooting.RoomToPush(spot4, new V3(0, 30, 0), Flat));
            Check("push_every_metre_away_from_the_charge", asked.Count == 12 &&
                asked.Select((p, i) => Math.Abs(p.X - 5 - i) < 1e-9 && p.Y == 2 && p.Z == 0).All(ok => ok), asked.Count.ToString());
            Check("push_drop_at_the_last_metre", !NovaFooting.RoomToPush(spot4, new V3(0, 30, 0), p => p.X < 15.5));
            Check("push_gap_on_the_way", !NovaFooting.RoomToPush(spot4, new V3(0, 30, 0), p => Math.Abs(p.X - 8) > .1));
            Check("push_drop_toward_the_charge_is_no_matter", NovaFooting.RoomToPush(spot4, new V3(0, 30, 0), p => p.X > 4));
            Check("push_way_unknown_right_below_the_charge", !NovaFooting.RoomToPush(spot4, new V3(4, 30, 0), _ => true));
            Check("push_way_unknown_without_an_origin", !NovaFooting.RoomToPush(spot4, new V3(double.NaN, 0, 0), _ => true));
        }

        static int rays;

        // The push from a spot over ground where rock(way, side, up) says what is solid: way metres behind the spot,
        // side metres beside that line, up metres above its floor. The push goes toward degrees. The rays behave as the
        // game's do: each gives the first rock it enters, not one that it starts in, and a down ray starts at head
        // height and ends 6 m below the point it is asked for.
        static bool Behind(Func<double, double, double, bool> rock, double degrees = 0, bool cover = true, double aside = 0)
        {
            double x = Math.Cos(degrees * Math.PI / 180), z = Math.Sin(degrees * Math.PI / 180);
            double? First(V3 from, double dx, double dy, double dz, double length)
            {
                rays++;
                int steps = (int)Math.Round(length * 100);
                bool inside = true;
                for (int i = 0; i <= steps; i++)
                {
                    double d = i / 100.0, px = from.X + dx * d, pz = from.Z + dz * d;
                    bool solid = rock(px * x + pz * z, pz * x - px * z, from.Y + dy * d);
                    if (solid && !inside) return d;
                    inside = solid;
                }
                return null;
            }
            double? Floor(V3 p) => p.Y + NovaFooting.HeadM -
                First(new V3(p.X, p.Y + NovaFooting.HeadM, p.Z), 0, -1, 0, NovaFooting.HeadM + FightMove.EdgeDropM);
            double? Hit(V3 a, V3 b)
            {
                double length = Math.Sqrt((b.X - a.X) * (b.X - a.X) + (b.Z - a.Z) * (b.Z - a.Z));
                return First(a, (b.X - a.X) / length, 0, (b.Z - a.Z) / length, length);
            }
            rays = 0;
            V3 spot = new V3(-aside * z, 0, aside * x), charge = new V3(-25 * x, 28, -25 * z);
            return cover ? NovaFooting.RoomBehindCover(spot, charge, Floor, Hit)
                : NovaFooting.RoomToPush(spot, charge, p => Floor(p).HasValue);
        }

        // Ground as wide as the push, by its height at each metre behind the spot (none: null).
        static Func<double, double, double, bool> Land(Func<double, double?> height) => (way, side, up) => up <= height(way);

        // The same for a spot at x 4 whose floor is at height 2.
        static bool PushOver(Func<double, double?> height) => Behind(Land(way => height(way + 4) - 2));

        static void PushIntoTerrain()
        {
            Check("push_level_ground", PushOver(x => 2));
            // About 18 degrees: more than head height above the spot within the push.
            Check("push_a_hill_behind_stops_the_body", PushOver(x => 2 + Math.Max(0, x - 4) * .32));
            Check("push_a_cliff_behind_stops_the_body", PushOver(x => x < 10 ? 2 : 14));
            Check("push_a_cliff_hides_the_drop_beyond", PushOver(x => x < 10 ? 2 : x < 11 ? 14 : (double?)null));
            Check("push_a_low_rock_does_not_hide_a_drop", !PushOver(x => x > 6 && x < 7 ? 3.5 : x < 13 ? 2 : (double?)null));
            Check("push_a_drop_before_a_cliff", !PushOver(x => x > 7.5 && x < 8.5 ? (double?)null : x < 10 ? 2 : 14));
            Check("push_a_drop_past_the_hilltop", !PushOver(x => x < 12 ? 2 + Math.Max(0, x - 4) * .32 : (double?)null));
            // A branch or a roof's edge: the body passes below it.
            Check("push_something_overhead_does_not_hide_a_drop", !Behind((way, side, up) =>
                way < 9 && up <= 0 || way > 2.4 && way < 3.6 && up > 2.5));
            Check("push_behind_cover_way_unknown_right_below_the_charge", !NovaFooting.RoomBehindCover(new V3(4, 2, 0),
                new V3(4, 30, 0), p => p.Y, (from, to) => null));
            Check("push_behind_cover_unknown_height_is_no_ground", !NovaFooting.RoomBehindCover(new V3(4, 2, 0),
                new V3(0, 30, 0), p => double.NaN, (from, to) => null));
        }

        // Ground one can walk up does not stop a body, however high it gets.
        static void PushPastARise()
        {
            Check("push_a_drop_past_a_walkable_rise", !Behind(Land(way => way <= 8 ? .4 * way : (double?)null)));
            Check("push_a_drop_past_a_steep_rise", !Behind(Land(way => way <= 4 ? 0 : way <= 9 ? 1.2 * (way - 4) : (double?)null)));
            // 56 degrees: knee and head line both end on it within 2 m, but 1.3 m apart.
            Check("push_a_drop_past_a_slope_that_meets_both_lines", !Behind(Land(way => way <= 4 ? 0 : way <= 9 ? 1.5 * (way - 4) : (double?)null)));
            Check("push_a_walkable_rise_to_the_end", Behind(Land(way => .4 * way)));
            Check("push_the_steepest_walk_to_the_end", Behind(Land(way => way)));
            Check("push_level_ground_past_a_rise", Behind(Land(way => Math.Min(3.2, .4 * way))));
            Check("push_down_again_past_a_rise", Behind(Land(way => way <= 6 ? .4 * way : 4.8 - .4 * way)));
            // Only 4 m below the spot, but 7.2 m below the crest.
            Check("push_a_fall_counts_from_the_crest", !Behind(Land(way => way <= 8 ? .4 * way : -4)));
            Check("push_a_step_down_is_no_drop", Behind(Land(way => way <= 8 ? 0 : -4)));
            // A body thrown over a pit passes the top of its far side.
            Check("push_the_side_of_a_pit_is_no_wall", !Behind(Land(way => way <= 3 ? 0 : way < 5 ? -3 : way <= 8 ? .5 : (double?)null)));
        }

        // A face counts only where knee and head, the middle and both sides of the body meet it together.
        static void PushPastSomethingNarrow()
        {
            foreach (double degrees in new[] { 0.0, 90, 215 })
            {
                string at = "_toward_" + degrees;
                bool Ends(double way, double up) => way <= 5 && up <= 0;
                Check("push_a_thin_pillar_stops_nothing" + at, !Behind((way, side, up) => Ends(way, up) ||
                    way >= 4 && way <= 4.3 && Math.Abs(side) <= .15, degrees));
                Check("push_a_thin_pillar_between_two_rays_stops_nothing" + at, !Behind((way, side, up) => Ends(way, up) ||
                    way >= 4.4 && way <= 4.7 && Math.Abs(side) <= .15, degrees));
                Check("push_past_the_end_of_a_wall_on_one_side" + at, !Behind((way, side, up) => Ends(way, up) ||
                    way >= 4.4 && way <= 4.9 && side >= -.3, degrees));
                Check("push_past_the_end_of_a_wall_on_the_other_side" + at, !Behind((way, side, up) => Ends(way, up) ||
                    way >= 4.4 && way <= 4.9 && side <= .3, degrees));
                Check("push_a_wall_as_wide_as_the_body" + at, Behind((way, side, up) => Ends(way, up) ||
                    way >= 4.4 && way <= 4.9 && Math.Abs(side) <= .6, degrees));
            }
            Check("push_a_thin_pillar_on_open_ground", Behind((way, side, up) => up <= 0 ||
                way >= 4.4 && way <= 4.7 && Math.Abs(side) <= .15));
            bool RockAndRoof(double way, double up) => way >= 3.2 && way <= 3.7 && up <= 1.5 || way >= 5.5 && way <= 7 && up >= 2.5;
            Check("push_a_low_rock_and_an_overhang_are_no_wall", !Behind((way, side, up) => way <= 9 && up <= 0 || RockAndRoof(way, up)));
            Check("push_a_low_rock_and_an_overhang_close_behind_are_no_wall", !Behind((way, side, up) => way <= 9 && up <= 0 ||
                way >= 3.2 && way <= 3.7 && up <= 1.5 || way >= 4.6 && way <= 7 && up >= 2.5));
            Check("push_a_low_rock_and_an_overhang_on_open_ground", Behind((way, side, up) => up <= 0 || RockAndRoof(way, up)));
            // The lines see the cliff from 1.5 m off, but the ground ends before it.
            Check("push_a_narrow_drop_right_before_a_cliff", !Behind(Land(way => way <= 3.5 ? 0 : way < 4.5 ? (double?)null : 12)));
            // 70 degrees, and a cliff that runs 30 degrees off square: both stop the body.
            Check("push_a_leaning_cliff_stops_the_body", Behind(Land(way => way <= 4.5 ? 0 : way < 9 ? 2.75 * (way - 4.5) : (double?)null)));
            Check("push_a_slanting_cliff_stops_the_body", Behind((way, side, up) =>
                way <= 6 && up <= 0 || way >= 4.5 + .577 * side && way <= 5.5 + .577 * side));
            // A distance a hair over the metre, as rounding gives it, while the down ray there already starts in the wall.
            Check("push_a_wall_right_at_a_metre_mark", NovaFooting.RoomBehindCover(new V3(4, 2, 0), new V3(0, 30, 0),
                p => p.X < 7.5 ? 2 : (double?)null, (from, to) => to.X >= 8 ? 8.0000001 - from.X : (double?)null));
            Behind(Land(way => 0));
            Equal("push_two_rays_a_metre_on_level_ground", 24, rays);
        }

        // Without cover the blast does push, and nothing but ground all the way is counted on. Here a spur 3 m behind
        // the pilot has a drop on its far side, and the way back is clear 1.5 m to the left.
        static void PushInTheOpen()
        {
            bool Spur(double way, double side, double up) => up <= 0 && (way <= 3 || side >= 1) ||
                way >= 3 && way <= 4 && Math.Abs(side) <= .8 && up <= 9;
            Check("push_a_spur_behind_cover_stops_the_body", Behind(Spur));
            Check("push_a_spur_in_the_open_is_no_ground", !Behind(Spur, cover: false));
            var choice = NovaFooting.Pick(Danger.Nova, true, true, false, 25, move => Behind(Spur, cover: false,
                aside: move == NovaMove.Left ? NovaFooting.StepM : move == NovaMove.Right ? -NovaFooting.StepM : 0));
            Equal("push_in_the_open_step_aside_from_a_spur", NovaMove.Left, choice);
        }

        static CoverMove Follow(double planAge = .5, double fromCover = 1, double? sinceSeen = 1.5, bool grounded = true,
            bool other = false, bool blocked = true, int metres = 7, bool over = false) =>
            NovaShelter.Follow(planAge, metres, fromCover, false, sinceSeen, over, grounded, other, blocked);

        static void Arrival()
        {
            Check("arrived_at_the_edge", NovaShelter.Arrived(1.5) && NovaShelter.Arrived(0));
            Check("not_arrived_past_the_edge", !NovaShelter.Arrived(1.51));
            Check("not_arrived_at_an_unknown_distance", !NovaShelter.Arrived(double.NaN) && !NovaShelter.Arrived(-1));

            Equal("cover_walk_until_there", CoverMove.Walk, Follow(fromCover: 2.6));
            Equal("cover_stay_once_there", CoverMove.Stay, Follow());
            Equal("cover_stay_past_the_walk_window", CoverMove.Stay, Follow(planAge: 2.9, sinceSeen: 3.4));
            // The longest of 104 recorded charges went off 4.01 s after it was first seen.
            Equal("cover_stay_through_the_longest_charge", CoverMove.Stay, Follow(planAge: 3.5, sinceSeen: 4.01));
            Equal("cover_leave_when_no_blast_comes", CoverMove.None, Follow(planAge: 4, sinceSeen: 4.5));
            Equal("cover_walk_ends_with_its_window", CoverMove.None, Follow(planAge: 1.2, fromCover: 2.6));
            // The last metre often leads into the shadow of the rock, so the point's edge is not yet a reason to turn.
            Equal("cover_walk_on_when_close_but_exposed", CoverMove.Walk, Follow(blocked: false));
            Equal("cover_look_again_when_a_line_opens", CoverMove.None, Follow(planAge: 2, blocked: false));
            Equal("cover_blocked_on_the_way_is_not_there", CoverMove.Walk, Follow(fromCover: 3, blocked: true));
            Equal("cover_no_stay_in_the_air", CoverMove.Walk, Follow(grounded: false));
            // A knock lifts the body for a moment, also long after the walk: the cover is still the place to be.
            Equal("cover_a_knock_does_not_end_the_wait", CoverMove.Walk, Follow(planAge: 2, sinceSeen: 2.5, grounded: false));
            Equal("cover_stay_again_after_the_landing", CoverMove.Stay, Follow(planAge: 2.1, sinceSeen: 2.6));
            Equal("cover_in_the_air_another_warning_ends_it", CoverMove.None, Follow(planAge: 2, grounded: false, other: true));
            Equal("cover_in_the_air_an_open_line_ends_it", CoverMove.None, Follow(planAge: 2, grounded: false, blocked: false));
            Equal("cover_in_the_air_an_old_charge_ends_it", CoverMove.None, Follow(planAge: 4, sinceSeen: 4.5, grounded: false));
            Equal("cover_another_warning_ends_the_stay", CoverMove.None, Follow(planAge: 2, other: true));
            Equal("cover_no_stay_for_an_unseen_charge", CoverMove.None, Follow(planAge: 2, sinceSeen: null));
            Equal("cover_no_stay_on_a_stale_clock", CoverMove.None, Follow(planAge: 2, sinceSeen: -1));
            Equal("cover_no_walk_on_a_stale_clock", CoverMove.None, Follow(planAge: -1, fromCover: 3));
            Equal("cover_no_walk_at_an_unknown_time", CoverMove.None, Follow(planAge: double.NaN, fromCover: 3));
        }

        // A 7 m route chosen at 10 s for a charge first seen then. The pilot arrives and waits until 12.5 s.
        static NovaRoute Waiting()
        {
            var route = new NovaRoute(7, 10);
            Equal("knock_on_the_way", CoverMove.Walk, At(route, 10.5, 4));
            Equal("knock_waiting", CoverMove.Stay, At(route, 10.9, 1.4, blocked: true));
            Equal("knock_still_waiting", CoverMove.Stay, At(route, 12.5, .3, blocked: true));
            return route;
        }

        static CoverMove At(NovaRoute route, double now, double metres, bool blocked = false, bool grounded = true,
            bool other = false, bool over = false) =>
            route.Follow(now, metres, now - 10, over, grounded, other, blocked);

        // A hit throws the pilot off the point after the walk's own time is long over.
        static void KnockedAway()
        {
            var route = Waiting();
            Equal("knock_away_walk_back", CoverMove.Walk, At(route, 12.6, 3, grounded: false));
            Equal("knock_away_still_on_the_way_back", CoverMove.Walk, At(route, 13.2, 2));
            Equal("knock_away_wait_again", CoverMove.Stay, At(route, 13.4, 1.2, blocked: true));
            Equal("knock_away_again_a_new_walk", CoverMove.Walk, At(route, 14.3, 2.5));

            // The last metre back often leads into the shadow of the rock too.
            route = Waiting();
            At(route, 12.6, 3);
            Equal("knock_back_but_still_exposed", CoverMove.Walk, At(route, 13.2, 1.3));
            Equal("knock_back_in_the_shadow", CoverMove.Stay, At(route, 13.3, .8, blocked: true));
            route = Waiting();
            At(route, 12.6, 3);
            At(route, 13.2, 1.3);
            Equal("knock_back_and_exposed_ends_with_its_time", CoverMove.None, At(route, 13.75, 1));

            route = Waiting();
            Equal("knock_no_way_back_walk", CoverMove.Walk, At(route, 13.65, 4));
            Equal("knock_no_way_back_ends_with_its_time", CoverMove.None, At(route, 13.75, 4));

            // The longest short step is 7 m. A pilot thrown farther is in the open: drop the cover at once, on the
            // ground or in the air, and don't take it up again on the way.
            route = Waiting();
            Equal("knock_as_far_as_a_short_step", CoverMove.Walk, At(route, 12.9, 7));
            Equal("knock_as_far_as_a_short_step_gets_no_more_time", CoverMove.None, At(route, 13.75, 2));
            Equal("knock_farther_than_a_short_step", CoverMove.None, At(Waiting(), 12.9, 7.1));
            route = Waiting();
            Equal("knock_farther_than_a_short_step_in_the_air", CoverMove.None, At(route, 12.9, 7.1, grounded: false));
            Equal("knock_too_far_stays_dropped", CoverMove.None, At(route, 13.1, 5));
            route = new NovaRoute(7, 10);
            Equal("knock_early_arrival", CoverMove.Stay, At(route, 10.7, 1, blocked: true));
            Equal("knock_too_far_within_the_first_walk", CoverMove.None, At(route, 11, 7.1));

            Equal("knock_away_another_warning_ends_it", CoverMove.None, At(Waiting(), 12.6, 3, other: true));
            Equal("knock_away_a_charge_that_is_over_ends_it", CoverMove.None, At(Waiting(), 12.6, 3, over: true));
            Equal("knock_away_on_a_stale_clock", CoverMove.None, At(Waiting(), 12.4, 3));
            Equal("knock_away_an_open_line_at_the_point_ends_it", CoverMove.None, At(Waiting(), 12.6, 1));

            // Knock after knock: the charge's own 4.5 s end it.
            route = Waiting();
            double last = 0;
            for (int i = 126; i < 200; i++)
                if (At(route, i / 10.0, i % 4 == 0 ? 1 : 2, blocked: i % 4 == 0) != CoverMove.None) last = i / 10.0;
            Equal("knock_after_knock_ends_with_the_charge", 14.4, last);

            // A pilot that never got there has no way back.
            route = new NovaRoute(7, 10);
            At(route, 10.5, 4);
            Equal("knock_before_the_arrival_is_no_way_back", CoverMove.None, At(route, 11.3, 2));
            // Nor has one that ran past the point while the charge saw it there.
            route = new NovaRoute(7, 10);
            Equal("knock_past_an_exposed_point", CoverMove.Walk, At(route, 11, 1));
            Equal("knock_past_an_exposed_point_is_no_way_back", CoverMove.None, At(route, 11.3, 2));
            // A pilot that was never covered there counts from the closest it came: 7 m back is a knock too far.
            route = new NovaRoute(10, 10);
            Equal("halfway_there", CoverMove.Walk, At(route, 10.5, 6));
            Equal("knock_of_7_m_on_the_way_there", CoverMove.Walk, At(route, 10.7, 13));
            Equal("knock_past_7_m_on_the_way_there", CoverMove.None, At(route, 10.8, 13.1));
            route = new NovaRoute(10, 10);
            Equal("flying_toward_the_point", CoverMove.Walk, At(route, 10.4, 1));
            Equal("flying_past_the_point", CoverMove.Walk, At(route, 10.7, 8));
            Equal("flying_7_m_past_the_point", CoverMove.None, At(route, 10.8, 8.1));
            // Walking straight there from farther than 7 m off is no knock.
            route = new NovaRoute(10, 10);
            Equal("start_10_m_off", CoverMove.Walk, At(route, 10, 10));
            Equal("still_on_the_way", CoverMove.Walk, At(route, 11, 3));
        }

        // A stunned or dead Vagrant leaves the charge, and no blast comes from it.
        static void BrokenOff()
        {
            Equal("cover_no_stay_for_a_broken_off_charge", CoverMove.None, Follow(planAge: 2, over: true));
            Equal("cover_no_walk_for_a_broken_off_charge", CoverMove.None, Follow(fromCover: 3, over: true));
            Equal("cover_not_held_in_the_air_for_a_broken_off_charge", CoverMove.None, Follow(planAge: 2, grounded: false, over: true));
            Check("charge_goes_on", !NovaShelter.Over(false, false, true));
            Check("charge_over_after_the_blast", NovaShelter.Over(true, false, true));
            Check("charge_over_when_broken_off", NovaShelter.Over(false, true, true));
            // Taken out of the game, the Vagrant enters no other state first.
            Check("charge_over_without_its_vagrant", NovaShelter.Over(false, false, false));
        }

        static void WalkTime()
        {
            // At 7 m/s without a sprint, every ring's point is within reach before its walk is over.
            foreach (int ring in new[] { 4, 7, 10 })
            {
                double there = (ring - NovaShelter.ArriveM) / 7;
                Equal("cover_time_to_arrive_from_" + ring, CoverMove.Walk,
                    Follow(planAge: there, metres: ring, fromCover: NovaShelter.ArriveM + .01));
            }
            Equal("cover_short_walk_keeps_its_window", CoverMove.None, Follow(planAge: 1.2, metres: 7, fromCover: 2.6));
            Equal("cover_long_walk_ends_too", CoverMove.None, Follow(planAge: 1.45, metres: 10, fromCover: 2.6));
        }

        // Arrival is a 3D distance, so the point has to be where the body's centre is once it stands there.
        static void OnTheFloor()
        {
            double foot = 20, core = 20.9;
            foreach (double floor in new[] { 17.0, 20.0, 20.8 })
            {
                double point = NovaShelter.StandY(core, foot, floor), standing = floor + (core - foot);
                Check("cover_point_can_be_reached_at_" + floor.ToString(System.Globalization.CultureInfo.InvariantCulture),
                    NovaShelter.Arrived(Math.Abs(point - standing)) && Math.Abs(point - standing) < 1e-9, point + " " + standing);
            }
            Equal("cover_point_without_a_floor_stays", core, NovaShelter.StandY(core, foot, null));
        }

        // The 10 m search: hidden is asked about the very point that is taken, as it lies on the floor.
        static void TenMetres()
        {
            string Seek(Func<double, (double, double)?> standing, Func<(double, double), bool> hidden, Func<double, bool> edge = null,
                Func<(double, double), bool> room = null) =>
                NovaShelter.Fallback(standing, hidden, edge ?? (_ => false), room)?.ToString() ?? "none";
            var asked = new List<double>();
            Equal("ten_metres_nothing_hidden", "none", Seek(d => (d, 0), p => { asked.Add(p.Item1); return false; }));
            Equal("ten_metres_ways", "0 -45 45 -90 90 -135 135 -180 180", string.Join(" ", asked));
            // Downhill straight back: the boss sees the floor there, over the rock that hides the pilot's own height.
            Equal("ten_metres_next_way_when_the_floor_is_seen", "(-45, 0)", Seek(d => (d, d == 0 ? -4 : 0), p => p.Item2 == 0));
            Equal("ten_metres_no_point_that_way", "(45, 0)", Seek(d => d <= 0 ? ((double, double)?)null : (d, 0), p => true));
            var ways = new List<double>();
            Equal("ten_metres_not_over_an_edge", "(90, 0)", Seek(d => (d, 0), p => Math.Abs(p.Item1) == 90, d => { ways.Add(d); return d < 0; }));
            Equal("ten_metres_edge_asked_for_hidden_points_only", "-90 90", string.Join(" ", ways));
            // For a tracked Nova the point needs room for the push too, as a short step does.
            Equal("ten_metres_next_way_without_room_to_push", "(45, 0)", Seek(d => (d, 0), p => true, room: p => p.Item1 > 0));
            Equal("ten_metres_no_way_with_room_to_push", "none", Seek(d => (d, 0), p => true, room: p => false));
        }

        // On the way to cover the Vagrant goes out of sight, and the charge goes on.
        static void HiddenWalk()
        {
            Equal("hidden_walk_is_still_a_nova", Danger.Nova, NovaShelter.Felt(Danger.None, CoverMove.Walk, true));
            Equal("hidden_wait_is_not_a_warning", Danger.None, NovaShelter.Felt(Danger.None, CoverMove.Stay, true));
            Equal("hidden_and_dropped_is_not_a_warning", Danger.None, NovaShelter.Felt(Danger.None, CoverMove.None, true));
            Equal("hidden_walk_without_a_charge_is_not_a_warning", Danger.None, NovaShelter.Felt(Danger.None, CoverMove.Walk, false));
            Equal("a_visible_laser_stays_a_laser", Danger.Laser, NovaShelter.Felt(Danger.Laser, CoverMove.Walk, true));
            Equal("a_visible_nova_stays_a_nova", Danger.Nova, NovaShelter.Felt(Danger.Nova, CoverMove.None, false));

            // The mover's own steps, with the nearest enemy past the 20 m where a retreat sprints anyway.
            foreach (var style in new[] { CombatStyle.Commando, CombatStyle.Huntress, CombatStyle.For("MercBody") })
            {
                var felt = NovaShelter.Felt(Danger.None, CoverMove.Walk, true);
                var step = Escape.Shelter(new FightMove().Next(new FightView
                    { style = style, danger = felt, dist = 30, targetDistance = 30, hpFrac = .5, now = 1, retreat = true }), felt);
                Check("hidden_walk_sprints_and_holds_fire_" + style.Name, step.sprint && !step.fire && !step.dodge && !step.jump,
                    "sprint " + step.sprint + " fire " + step.fire);
            }
        }

        // The mover and the senses need the game, so this reads their source. Comments are dropped first: a line that
        // is commented out is not wired.
        static string Source(params string[] file)
        {
            string text = System.IO.File.ReadAllText(System.IO.Path.Combine(
                new[] { MembersTests.Meta("PluginSource"), "RunPilot" }.Concat(file).ToArray()));
            return Regex.Replace(Regex.Replace(text, "//[^\n]*", ""), @"\s+", " ");
        }

        static void Wiring()
        {
            string mover = Source("Auto", "FightMover.cs"), pilot = Source("Auto", "Autopilot.cs"),
                probe = Source("Auto", "NovaProbe.cs"), watch = Source("Watch", "NovaWatch.cs"),
                sets = Source("Watch", "WatchSets.cs");
            void Has(string name, string source, string part) => Check(name, source.Contains(part));
            Has("wired_choice", mover, "return NovaShelter.Choose<Vector3>(speed, Passes, point => NovaProbe.RoomBehindCover(point - at + foot, charge.Origin), out selected);");
            Has("wired_push_for_a_sidestep", probe, "return RoomToPush(foot + offset + Vector3.up * rise, boss); }");
            Has("wired_push_from_where_it_stands", probe, "if (choice == NovaMove.Hold) return RoomToPush(foot, boss);");
            // Only a spot behind cover counts on a wall. In the open the blast does push.
            Has("wired_push_in_the_open_needs_ground", probe, "bool RoomToPush(Vector3 floor, Vector3 origin) => NovaFooting.RoomToPush(Point(floor), Point(origin), ground);");
            Has("wired_push_behind_cover_sees_walls", probe, "bool RoomBehindCover(Vector3 floor, Vector3 origin) => NovaFooting.RoomBehindCover(Point(floor), Point(origin), floorAt, terrain);");
            // What the rays hit, and where they start and end. A miss is no floor and no wall.
            const string terrainOnly = "LayerIndex.world.mask, QueryTriggerInteraction.Ignore)";
            Has("wired_down_ray", probe, "static bool Ground(Vector3 at, out RaycastHit floor) => Physics.Raycast(at + Vector3.up * (float)NovaFooting.HeadM, " +
                "Vector3.down, out floor, (float)(NovaFooting.HeadM + FightMove.EdgeDropM), " + terrainOnly + ";");
            Has("wired_ground", probe, "Func<V3, bool> ground = p => Ground(Point(p), out _);");
            Has("wired_floor_height", probe, "Func<V3, double?> floorAt = p => Ground(Point(p), out var hit) ? hit.point.y : (double?)null;");
            Has("wired_wall_distance", probe, "Func<V3, V3, double?> terrain = (from, to) => Physics.Linecast(Point(from), Point(to), out var hit, " +
                terrainOnly + " ? hit.distance : (double?)null;");
            Equal("wired_push_behind_cover_for_cover_only", "FightMover 2 NovaProbe 2",
                "FightMover " + Regex.Matches(mover, @"RoomBehindCover\(").Count + " NovaProbe " + Regex.Matches(probe, @"RoomBehindCover\(").Count);
            Has("wired_cover_point_on_the_floor", mover, "point.y = (float)NovaShelter.StandY(at.y, foot.y, floor); return ");
            Has("wired_cover_point_hidden_where_it_lies", mover, "return NovaShelter.Fallback<Vector3>(Standing, point => Physics.Linecast(boss, point, mask, ignore), degrees => EdgeAhead(body, Way(degrees), 10), room);");
            // A chosen cover switches the footing check off, so the 10 m point needs room for the push as well. A laser
            // pushes nobody, and without a tracked charge nothing says where the push comes from.
            Has("wired_ten_metres_room_to_push", mover, "Func<Vector3, bool> room = null; if (charge != null) room = point => NovaProbe.RoomBehindCover(point - at + foot, charge.Origin);");
            Has("wired_ten_metres_room_for_a_tracked_nova_only", mover, "if (!refuge.HasValue) refuge = Cover(body, enemyAt, dir, warning ? nova : null);");
            Has("wired_hidden_walk", mover, "var felt = NovaShelter.Felt(danger, follow, shelterCharge != null);");
            Has("wired_hidden_walk_in_the_step", mover, "danger = felt,");
            Has("wired_hidden_walk_in_the_shelter", mover, "step = Escape.Shelter(step, felt);");
            // What is reported or starts a search goes by the visible danger only.
            Has("wired_hidden_charge_is_no_new_warning", mover, "bool warning = retreat && danger == Danger.Nova;");
            Has("wired_hidden_charge_starts_no_search", mover, "Escape.SeekCover(retreat, danger, ");
            // Without a tracked charge the warning alone is reason enough.
            Has("wired_a_charge_that_is_over_starts_no_search", mover, "if (!refuge.HasValue && Escape.SeekCover(retreat, danger, nova != null && nova.Over))");
            Has("wired_cover_event_says_what_is_seen", pilot, "w.Name(\"danger\"); w.Value(sight.Danger.ToString());");
            // Also when no scenario watches any state.
            Has("wired_every_new_state", sets, "EntityState __0) { try { NovaWatch.Entered(__instance, __0); if (anyState) State(__instance, __0); }");
            Has("wired_every_new_charge", watch, "if (tracked.Sample.BrokenOff) charges.Remove(machine); } if (state is ChargeMegaNova charge) Start(machine, charge); }");
            Has("wired_charge_broken_off", watch, "tracked.Sample.Enter(state is ChargeMegaNova, state is FireMegaNova);");
            Has("wired_follow_knows_the_route_and_the_end", watch, "Plans[Plans.Count - 1].Follow(now, metres, now - Sample.SeenAt, Over, motor && motor.isGrounded, otherWarning, blocked);");
            Has("wired_charge_over_without_its_vagrant", watch, "public bool Over => NovaShelter.Over(Detonated, Sample.BrokenOff, State.outer);");
            Has("wired_follow", mover, "shelterCharge.Follow(body, danger != Danger.None && nova != shelterCharge)");
            Has("wired_arrival_does_not_wait_for_a_plan", mover, "danger == plannedDanger && stay == staying)");
            Has("wired_drop_cover", mover, "if (follow == CoverMove.None) refuge = null;");
            // A cover that is given up steers no longer, not even until the next plan is due.
            Has("wired_drop_cover_at_once", mover, "bool dropped = shelterCharge != null && refuge.HasValue && follow == CoverMove.None; if (!dropped && now < nextPlan &&");
            // The danger the new plan goes by may be a whole look old.
            Has("wired_drop_is_told", mover, "float now = Time.time; DroppedCover = false;");
            Has("wired_drop_is_told_once", mover, "DroppedCover = dropped;");
            Has("wired_drop_looks_again", pilot, "if (mover.DroppedCover) sight.NextSense = 0f;");
            Has("wired_stay_no_step", mover, "step = stay ? default : move.Next(view);");
            Has("wired_stay_no_move", mover, "Vector3 mv = stay ? Vector3.zero :");
            Has("wired_blast_ends_the_stay", watch, "if (tracked) charge.Detonated = true;");
            Has("wired_no_follow_without_a_point", watch, "if (!destination.HasValue || !player) return CoverMove.None;");
            Has("wired_head_behind_cover_too", watch, "Blocked(Origin, core) && Blocked(Origin, core + Vector3.up * .5f)");
            Has("wired_same_body_only", pilot, "var priorNova = s.Body == body ? s.Nova : null;");
            Has("wired_charge_kept_out_of_sight", pilot, "s.Danger == Danger.None && priorNova != null && priorNova.Follow(body, false) != CoverMove.None; if (sheltered) s.Nova = priorNova;");
            Has("wired_retreat_goes_on", pilot, "s.Recovery.Note(now, v.hpFrac, sheltered || s.Enemy != null, felt, s.Style)");
            Has("wired_no_way_back_before_the_blast", pilot, "s.Rejoin = s.Recovery.Rejoin(v, felt);");
        }
    }
}
