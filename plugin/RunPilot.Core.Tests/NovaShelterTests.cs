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
            Arrival();
            BrokenOff();
            WalkTime();
            OnTheFloor();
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
            Check("push_flat_ground", NovaFooting.RoomToPush(spot4, new V3(0, 30, 0), Flat, Open));
            Check("push_every_metre_away_from_the_charge", asked.Count == 12 &&
                asked.Select((p, i) => Math.Abs(p.X - 5 - i) < 1e-9 && p.Y == 2 && p.Z == 0).All(ok => ok), asked.Count.ToString());
            Check("push_drop_at_the_last_metre", !NovaFooting.RoomToPush(spot4, new V3(0, 30, 0), p => p.X < 15.5, Open));
            Check("push_gap_on_the_way", !NovaFooting.RoomToPush(spot4, new V3(0, 30, 0), p => Math.Abs(p.X - 8) > .1, Open));
            Check("push_drop_toward_the_charge_is_no_matter", NovaFooting.RoomToPush(spot4, new V3(0, 30, 0), p => p.X > 4, Open));
            Check("push_way_unknown_right_below_the_charge", !NovaFooting.RoomToPush(spot4, new V3(4, 30, 0), _ => true, Open));
            Check("push_way_unknown_without_an_origin", !NovaFooting.RoomToPush(spot4, new V3(double.NaN, 0, 0), _ => true, Open));
        }

        static bool Open(V3 from, V3 to) => false;

        // The push along x from a spot at x 4 whose floor is at height 2, over ground given by its height at x (none:
        // null). The rays behave as the game's do: a down ray starts at head height, reaches 6 m below the floor and
        // finds nothing when it starts inside the ground.
        static bool PushOver(Func<double, double?> height)
        {
            bool Ground(V3 p) => height(p.X) is double y && y < p.Y + NovaFooting.HeadM && y >= p.Y - FightMove.EdgeDropM;
            bool Blocked(V3 from, V3 to)
            {
                for (int i = 0; i <= 200; i++)          // up to and including the far end
                    if (height(from.X + (to.X - from.X) * i / 200) >= from.Y) return true;
                return false;
            }
            return NovaFooting.RoomToPush(new V3(4, 2, 0), new V3(0, 30, 0), Ground, Blocked);
        }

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
            Check("push_something_overhead_does_not_hide_a_drop", !NovaFooting.RoomToPush(new V3(4, 2, 0), new V3(0, 30, 0),
                p => p.X < 13, (from, to) => from.Y > 4));
        }

        static CoverMove Follow(double planAge = .5, double fromCover = 1, double? sinceSeen = 1.5, bool grounded = true,
            bool other = false, bool blocked = true, int metres = 7, bool brokenOff = false) =>
            NovaShelter.Follow(planAge, metres, fromCover, sinceSeen, brokenOff, grounded, other, blocked);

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

        // A stunned or dead Vagrant leaves the charge, and no blast comes from it.
        static void BrokenOff()
        {
            Equal("cover_no_stay_for_a_broken_off_charge", CoverMove.None, Follow(planAge: 2, brokenOff: true));
            Equal("cover_no_walk_for_a_broken_off_charge", CoverMove.None, Follow(fromCover: 3, brokenOff: true));
            Equal("cover_not_held_in_the_air_for_a_broken_off_charge", CoverMove.None, Follow(planAge: 2, grounded: false, brokenOff: true));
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
            Has("wired_choice", mover, "return NovaShelter.Choose<Vector3>(speed, Passes, point => NovaProbe.RoomToPush(point - at + foot, charge.Origin), out selected);");
            Has("wired_push_for_a_sidestep", probe, "return RoomToPush(foot + offset + Vector3.up * rise, boss);");
            Has("wired_push_from_where_it_stands", probe, "if (choice == NovaMove.Hold) return RoomToPush(foot, boss);");
            Has("wired_push_sees_walls", probe, "NovaFooting.RoomToPush(Point(floor), Point(origin), ground, blocked);");
            Has("wired_cover_point_on_the_floor", mover, "point.y = (float)NovaShelter.StandY(at.y, foot.y, floor); return point;");
            Has("wired_hidden_walk", mover, "var felt = NovaShelter.Felt(danger, follow, shelterCharge != null);");
            Has("wired_hidden_walk_in_the_step", mover, "danger = felt,");
            Has("wired_hidden_walk_in_the_shelter", mover, "step = Escape.Shelter(step, felt);");
            // What is reported or starts a search goes by the visible danger only.
            Has("wired_hidden_charge_is_no_new_warning", mover, "bool warning = retreat && danger == Danger.Nova;");
            Has("wired_hidden_charge_starts_no_search", mover, "Escape.SeekCover(retreat, danger)");
            Has("wired_cover_event_says_what_is_seen", pilot, "w.Name(\"danger\"); w.Value(sight.Danger.ToString());");
            Has("wired_every_new_state", sets, "NovaWatch.Entered(__instance, __0);");
            Has("wired_charge_broken_off", watch, "tracked.Sample.Enter(state is ChargeMegaNova, state is FireMegaNova);");
            Has("wired_follow_knows_the_route_and_the_end", watch, "NovaShelter.Follow(now - plannedAt, Plans[Plans.Count - 1].Metres, metres, now - Sample.SeenAt, Sample.BrokenOff,");
            Has("wired_follow", mover, "shelterCharge.Follow(body, danger != Danger.None && nova != shelterCharge)");
            Has("wired_arrival_does_not_wait_for_a_plan", mover, "danger == plannedDanger && stay == staying)");
            Has("wired_drop_cover", mover, "if (follow == CoverMove.None) refuge = null;");
            Has("wired_stay_no_step", mover, "step = stay ? default : move.Next(view);");
            Has("wired_stay_no_move", mover, "Vector3 mv = stay ? Vector3.zero :");
            Has("wired_blast_ends_the_stay", watch, "if (tracked) charge.Detonated = true;");
            Has("wired_no_follow_after_the_blast", watch, "if (Detonated || !destination.HasValue || !player) return CoverMove.None;");
            Has("wired_head_behind_cover_too", watch, "Blocked(Origin, core) && Blocked(Origin, core + Vector3.up * .5f)");
            Has("wired_same_body_only", pilot, "var priorNova = s.Body == body ? s.Nova : null;");
            Has("wired_charge_kept_out_of_sight", pilot, "s.Danger == Danger.None && priorNova != null && priorNova.Follow(body, false) != CoverMove.None; if (sheltered) s.Nova = priorNova;");
            Has("wired_retreat_goes_on", pilot, "s.Recovery.Note(now, v.hpFrac, sheltered || s.Enemy != null, felt, s.Style)");
            Has("wired_no_way_back_before_the_blast", pilot, "s.Rejoin = s.Recovery.Rejoin(v, felt);");
        }
    }
}
