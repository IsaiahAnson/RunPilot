using System;
using System.Collections.Generic;

namespace RunPilot.Core.Tests
{
    /// <summary>Issue 120: the walk to a hidden boss stood at a wall because every new path began at a node behind it.
    /// The ground here is a wall along z = -3 with its open end past x = 9.</summary>
    [Suite("core")]
    public static class PathStartTests
    {
        static readonly V3 Foot = new V3(0, 0, 0), Goal = new V3(-20, 0, -9);
        static readonly V3 Behind = new V3(3, 0, -9), A = new V3(6, 0, 1), B = new V3(12, 0, 0), C = new V3(12, 0, -6);
        static int looks, paths;

        static List<V3> L(params V3[] at) => new List<V3>(at);

        static bool Open(V3 to)
        {
            looks++;
            if (to.Z > -3) return true;
            return Foot.X + -3 / to.Z * (to.X - Foot.X) > 9;
        }

        static List<V3> Round(V3 from)
        {
            paths++;
            return L(from, B, C, Behind, Goal);
        }

        static bool Is(V3? at, V3 want) =>
            at.HasValue && at.Value.X == want.X && at.Value.Y == want.Y && at.Value.Z == want.Z;

        static bool Pick(PathStart s, List<V3> nodes, double now = 0) => s.Choose(Foot, nodes, Open, Round, now);

        public static void Run()
        {
            // Which nodes count.
            var s = new PathStart();
            T.Check("start_not_behind_a_wall", !Pick(s, L(Behind)) && s.Target == null && s.Picks == 0 &&
                s.Nodes == 1 && s.Walkable == 0);
            T.Check("start_not_underfoot", !Pick(s, L(new V3(1, 0, 1.5))) && s.Nodes == 0);
            T.Check("start_not_on_another_floor", !Pick(s, L(new V3(6, 2.1, 1), new V3(6, -2.1, 1))) && s.Nodes == 0);
            T.Check("start_a_slope_is_the_same_floor", Pick(new PathStart(), L(new V3(6, 1.9, 1))));
            T.Check("start_not_out_of_range", !Pick(s, L(new V3(35.1, 0, 0))) && s.Nodes == 0);
            T.Check("start_needs_a_path", !s.Choose(Foot, L(A), Open, at => null, 0) && s.Target == null && s.Walkable == 1);

            // Where it joins the path.
            s = new PathStart();
            T.Check("start_joins_at_the_furthest_point_it_can_walk_to", Pick(s, L(Behind, A)) && Is(s.Target, B));
            T.Check("start_tells_what_it_took", s.Picks == 1 && s.Nodes == 2 && s.Walkable == 1 && s.WalkM == 12 &&
                s.PathM > 40 && s.PathM < 60);
            s = new PathStart();
            T.Check("start_is_the_node_when_the_rest_is_out_of_sight",
                s.Choose(Foot, L(A), Open, at => L(at, Behind, Goal), 0) && Is(s.Target, A));
            s = new PathStart();
            T.Check("start_never_at_the_enemy_itself",
                s.Choose(Foot, L(A), Open, at => L(at, new V3(20, 0, 5)), 0) && Is(s.Target, A));
            s = new PathStart();
            var other = new V3(-7, 0, 1);
            T.Check("start_takes_the_shorter_way", s.Choose(Foot, L(A, other), Open,
                at => at.X > 0 ? L(at, new V3(90, 0, 0), Goal) : L(at, Goal), 0) && Is(s.Target, other));
            s = new PathStart();
            T.Check("start_no_way_too_long", !s.Choose(Foot, L(A), Open, at => L(at, new V3(200, 0, 0), Goal), 0));

            // Against the wall at z -3 (its corner at x 9) no line along it is clear. From a step back one is.
            V3 tight = new V3(0, 0, -2.9), along = new V3(20, 0, -3.2);
            bool Clear(V3 from, V3 to) => from.X + (-3 - from.Z) / (to.Z - from.Z) * (to.X - from.X) > 9;
            V3 back = PathStart.Back(tight, Goal);
            T.Check("start_seen_from_a_step_back", !Clear(tight, along) && Clear(back, along));
            T.Check("start_steps_straight_back", Math.Abs(back.X * (Goal.Z - tight.Z) - (back.Z - tight.Z) * Goal.X) < 1e-9 &&
                Math.Abs(back.X * back.X + (back.Z - tight.Z) * (back.Z - tight.Z) - PathStart.BackM * PathStart.BackM) < 1e-9 && back.Y == 0 && back.Z > tight.Z);
            T.Check("start_step_back_looked_at_to_its_end", (int)((PathStart.BackM - 1e-4) / ShelfRoute.SampleM) == 3 &&
                (int)((PathStart.BackM + 1e-4) / ShelfRoute.SampleM) == 3);
            T.Check("start_no_step_back_from_overhead", Is(PathStart.Back(Foot, new V3(0, 9, 0)), Foot));

            // What it may cost.
            var many = new List<V3>();
            for (int i = 0; i < 60; i++) many.Add(new V3(3 + i * 0.1, 0, 1));
            paths = 0;
            Pick(new PathStart(), many);
            T.Check("start_three_paths_at_most", paths == PathStart.MostPaths);
            looks = 0;
            new PathStart().Choose(Foot, many, at => { looks++; return false; }, Round, 0);
            T.Check("start_looks_for_a_node_at_most", looks == PathStart.MostLooks - PathStart.JoinLooks);
            s = new PathStart();
            T.Check("start_keeps_looks_for_the_way", s.Choose(Foot, many, at => Is(at, many[0]) || Is(at, B), Round, 0) &&
                Is(s.Target, B));
            T.Check("start_looked_for_without_a_route", !PathStart.WayAhead(false, true, false) && !PathStart.WayAhead(false, false, false) &&
                !PathStart.WayAhead(true, false, false));
            T.Check("start_not_looked_for_with_a_way_ahead", PathStart.WayAhead(true, true, false) && PathStart.WayAhead(true, false, true) &&
                PathStart.WayAhead(false, false, true));
            s = new PathStart();
            for (int i = 0; i < PathStart.MostTries; i++) Pick(s, L(A));
            looks = 0;
            T.Check("start_a_walk_takes_so_many", s.Picks == PathStart.MostTries && !Pick(s, L(A)) && looks == 0 &&
                s.Target == null);
            T.Check("start_no_look_when_the_tries_are_gone", !s.Look(Behind, 1000));
            s = new PathStart();
            for (int i = 0; i < PathStart.MostTries; i++) s.Choose(Foot, L(A), at => false, Round, 0);
            looks = 0;
            T.Check("start_a_try_that_finds_nothing_counts", s.Picks == 0 && s.Spent && !Pick(s, L(A)) && looks == 0);
            // The looks along the way count too. When they run out, the node itself will do.
            var way = new List<V3>(many) { Goal };
            looks = 0;
            s = new PathStart();
            T.Check("start_looks_along_the_way_count", s.Choose(Foot, L(other), at => { looks++; return Is(at, other); }, at => way, 0) &&
                looks == PathStart.MostLooks && Is(s.Target, other));

            // The walk to it.
            s = new PathStart();
            T.Check("start_nothing_to_do", s.Update(Foot, 0) == PathStart.Step.None);
            Pick(s, L(A), 100);
            T.Check("start_on_its_way", s.Update(new V3(10, 0, 0), 101) == PathStart.Step.Going && Is(s.Target, B));
            T.Check("start_not_there_on_another_floor", s.Update(new V3(12, -3, 0), 101) == PathStart.Step.Going);
            T.Check("start_there", s.Update(new V3(10.6, 0, 0), 102) == PathStart.Step.Arrived && s.Target == null &&
                s.Update(new V3(10.6, 0, 0), 102) == PathStart.Step.None);
            s = new PathStart();
            Pick(s, L(A), 100);
            T.Check("start_gets_time_for_the_walk", s.Update(Foot, 105.9) == PathStart.Step.Going);
            T.Check("start_runs_out_of_time", s.Update(Foot, 106.1) == PathStart.Step.Failed && s.Target == null);
            T.Check("start_a_failed_point_is_left_out", Pick(s, L(A), 107) && Is(s.Target, A));
            s.Fail();
            T.Check("start_a_failed_node_is_left_out", !Pick(s, L(A), 108) && s.Nodes == 0);

            // Once a wall has been met, the path's next point is checked before it walks at it.
            s = new PathStart();
            T.Check("start_no_look_before_a_wall", !s.Look(Behind, 10));
            Pick(s, L(A), 10);
            T.Check("start_looks_after_a_wall", s.Look(Behind, 11));
            T.Check("start_looks_now_and_then", !s.Look(C, 11.4) && s.Look(C, 11.5));
            T.Check("start_looks_once_at_a_point", !s.Look(new V3(12.9, 0, -6), 13) && s.Look(new V3(13.1, 0, -6), 13));
            Pick(s, L(A), 14);
            T.Check("start_looks_again_after_a_new_one", s.Look(new V3(13.1, 0, -6), 15));

            s.Fail();
            s.Reset();
            T.Check("start_a_new_walk_forgets", s.Target == null && s.Picks == 0 && s.Tries == 0 && !s.Look(Behind, 30) &&
                Pick(s, L(A), 30) && Is(s.Target, B));
        }
    }
}
