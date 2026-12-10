using System.Collections.Generic;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class TargetsTests
    {
        static Candidate C(string name, string kind, double dist, bool usable = true, bool paid = true)
        {
            return new Candidate { Id = name + "@" + dist, Name = name, Kind = kind, Dist = dist, Usable = usable, Paid = paid && kind == "purchase" };
        }

        public static void Run()
        {
            var all = new List<Candidate>
            {
                C("Chest1", "purchase", 30), C("Chest2", "purchase", 12, false), C("Chest1", "purchase", 18),
                C("HollowChestFree", "purchase", 3, true, false),
                C("ShrineChance", "purchase", 5), C("GenericPickup", "pickup", 40), C("GenericPickup", "pickup", 7),
                C("Teleporter1", "teleporter", 90), C("Barrel1", "other", 60),
            };
            string why;
            var chest = Targets.Pick("nearest_chest", all, out why);
            T.Check("target_nearest_affordable_chest", chest != null && chest.Value.Dist == 18 && why == null, why);
            var pickup = Targets.Pick("nearest_pickup", all, out why);
            T.Check("target_nearest_pickup", pickup != null && pickup.Value.Dist == 7);
            var tp = Targets.Pick("teleporter", all, out why);
            T.Check("target_teleporter", tp != null && tp.Value.Name == "Teleporter1");
            var named = Targets.Pick("shrinechance", all, out why);
            var free = Targets.Pick("HollowChestFree", all, out why);
            T.Check("target_free_chest_only_by_name", free != null && free.Value.Dist == 3);
            T.Check("target_by_object_name_any_case", named != null && named.Value.Dist == 5);
            var barrel = Targets.Pick("Barrel1", all, out why);
            T.Check("target_by_name_far_away", barrel != null && barrel.Value.Dist == 60);

            var none = Targets.Pick("nearest_printer", all, out why);
            T.Check("target_unknown_lists_what_is_near", none == null && why != null && why.Contains("ShrineChance (5 m)")
                && why.Contains("Chest1 (18 m)") && !why.Contains("Barrel1") && !why.Contains("Teleporter1"), why);
            T.Check("target_unknown_lists_nearest_first", why.IndexOf("ShrineChance") < why.IndexOf("Chest1"), why);
            var noChest = Targets.Pick("nearest_chest", new List<Candidate> { C("Chest1", "purchase", 9, false) }, out why);
            T.Check("target_no_usable_chest", noChest == null && why.Contains("nearest_chest") && why.Contains("Chest1 (9 m)"), why);
            var empty = Targets.Pick("teleporter", new List<Candidate>(), out why);
            T.Check("target_nothing_near", empty == null && why.Contains("nothing"), why);
        }
    }
}
