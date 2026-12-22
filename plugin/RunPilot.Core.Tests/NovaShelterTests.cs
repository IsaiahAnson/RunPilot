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
            Arrival();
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

        static CoverMove Follow(double planAge = .5, double fromCover = 1, double? sinceSeen = 1.5, bool grounded = true,
            bool other = false, bool blocked = true) =>
            NovaShelter.Follow(planAge, fromCover, sinceSeen, grounded, other, blocked);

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
            Equal("cover_another_warning_ends_the_stay", CoverMove.None, Follow(planAge: 2, other: true));
            Equal("cover_no_stay_for_an_unseen_charge", CoverMove.None, Follow(planAge: 2, sinceSeen: null));
            Equal("cover_no_stay_on_a_stale_clock", CoverMove.None, Follow(planAge: 2, sinceSeen: -1));
            Equal("cover_no_walk_on_a_stale_clock", CoverMove.None, Follow(planAge: -1, fromCover: 3));
            Equal("cover_no_walk_at_an_unknown_time", CoverMove.None, Follow(planAge: double.NaN, fromCover: 3));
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
                probe = Source("Auto", "NovaProbe.cs"), watch = Source("Watch", "NovaWatch.cs");
            void Has(string name, string source, string part) => Check(name, source.Contains(part));
            Has("wired_choice", mover, "return NovaShelter.Choose<Vector3>(speed, Passes, point => NovaProbe.RoomToPush(point - at + foot, charge.Origin), out selected);");
            Has("wired_push_for_a_sidestep", probe, "return RoomToPush(foot + offset + Vector3.up * rise, boss);");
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
