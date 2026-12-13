using System;
using System.Collections.Generic;

namespace RunPilot.Core.Tests
{
    /// <summary>The marks of a start: each told once, and never a reason for the start to fail.</summary>
    [Suite("core")]
    public static class BootMomentsTests
    {
        public static void Run()
        {
            var told = new List<string>();
            var moments = new BootMoments(told.Add);
            bool loaded = false;
            for (int frame = 0; frame < 5; frame++)
            {
                if (frame == 2) loaded = true;
                moments.Once(BootMoments.Loaded, () => loaded);
                moments.Once(BootMoments.Title, () => frame == 4);
            }
            T.Equal("mark_once_in_the_order_they_came", "loaded,title", string.Join(",", told));

            // run.start's own moments are told at every run, so a second run in one game can be timed too.
            moments.Now(BootMoments.Host);
            moments.Now(BootMoments.Host);
            T.Equal("mark_every_run", "loaded,title,host,host", string.Join(",", told));

            // A full disk, or a mod that broke what a mark reads, must not cost the start.
            int asked = 0;
            var broken = new BootMoments(name =>
            {
                if (name == BootMoments.Loaded) throw new InvalidOperationException("the disk is full");
                told.Add(name);
            });
            told.Clear();
            bool threw = T.Throws<Exception>(() =>
            {
                for (int frame = 0; frame < 3; frame++)
                {
                    broken.Once(BootMoments.Loaded, () => true);
                    broken.Once(BootMoments.Logbook, () => { asked++; throw new NullReferenceException(); });
                    broken.Once(BootMoments.Title, () => true);
                }
                broken.Now(BootMoments.Loaded);
            });
            T.Check("mark_that_fails_to_write_fails_nothing", !threw);
            T.Equal("mark_after_a_failed_one_is_still_told", "title", string.Join(",", told));
            T.Equal("mark_that_cant_be_read_is_asked_for_once", 1, asked);
        }
    }
}
