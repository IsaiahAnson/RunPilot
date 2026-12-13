namespace RunPilot.Core.Tests
{
    /// <summary>run.end can come right after run.start sent for the lobby. The title still shows then, but it isn't where
    /// the game stays.</summary>
    [Suite("core")]
    public static class OnItsWayTests
    {
        public static void Run()
        {
            var lobby = new OnItsWay(60);
            T.Check("on_its_way_not_before_it_is_asked_for", !lobby.Still(0, false) && !lobby.Still(70000, false), "nobody asked");
            lobby.Asked(100000);
            T.Check("on_its_way_from_the_first_moment", lobby.Still(100000, false), "asked for this very moment");
            T.Check("on_its_way_until_its_time_is_up", lobby.Still(160000, false), "60 s are its time");
            T.Check("on_its_way_no_longer_than_that", !lobby.Still(160001, false), "it isn't coming any more");

            lobby.Asked(200000);
            T.Check("on_its_way_not_when_it_is_there", !lobby.Still(201300, true), "it is there");
            T.Check("on_its_way_not_when_it_has_been_there", !lobby.Still(205000, false), "it came and went");
            lobby.Asked(210000);
            T.Check("on_its_way_each_time_it_is_asked_for", lobby.Still(210500, false), "asked for once more");
        }
    }
}
