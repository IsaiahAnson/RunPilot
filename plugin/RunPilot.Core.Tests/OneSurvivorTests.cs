using System;
using System.Collections.Generic;

namespace RunPilot.Core.Tests
{
    /// <summary>Which survivor is loaded before it is shown: the one a run starts with, and only while that run starts.</summary>
    [Suite("core")]
    public static class OneSurvivorTests
    {
        public static void Run()
        {
            var loaded = new List<string>();
            var one = new OneSurvivor<string>((survivor, now) => loaded.Add(survivor + (now ? " now" : "")));

            // The game asks for all of them at the end of loading and on the title. No run starts yet.
            one.All(false);
            one.All(false);
            T.Equal("survivors_none_before_a_run", "", Taken(loaded));

            // run.start names its survivor before it leaves the title, so that one is first in the queue. The lobby asks
            // twice more, and waits for it the second time, as the game has it there.
            one.Starts("Huntress");
            T.Equal("survivors_the_runs_own_before_the_lobby", "Huntress", Taken(loaded));
            one.All(false);
            one.All(true);
            T.Equal("survivors_only_that_one_in_the_lobby", "Huntress, Huntress now", Taken(loaded));

            // The run began, or its start failed: back on the title nothing is loaded again.
            one.Over();
            one.All(false);
            T.Equal("survivors_none_after_the_start", "", Taken(loaded));

            // The next run in the same game has another survivor.
            one.Starts("Commando");
            one.All(true);
            one.Over();
            one.Over();
            T.Equal("survivors_the_next_runs", "Commando, Commando now", Taken(loaded));

            // A mod's survivor that can't be loaded fails at the game's own call in the lobby, where a player's game would
            // show it too. The extra call in front of it must not hide that, nor end the start before it.
            var broken = new OneSurvivor<string>((survivor, now) => throw new NullReferenceException());
            T.Check("survivors_a_broken_one_doesnt_end_the_start_early", !T.Throws<Exception>(() => broken.Starts("Modded")));
            T.Check("survivors_a_broken_one_shows_in_the_lobby", T.Throws<NullReferenceException>(() => broken.All(false)));
        }

        static string Taken(List<string> loaded)
        {
            string said = string.Join(", ", loaded);
            loaded.Clear();
            return said;
        }
    }
}
