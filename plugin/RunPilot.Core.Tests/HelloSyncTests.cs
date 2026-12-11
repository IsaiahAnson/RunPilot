using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class HelloSyncTests
    {
        public static void Run()
        {
            // hello.json is rewritten when ready, why, stage or the lobby manager changes. A write that throws
            // leaves the record of what the file holds unchanged, so the next second writes again.
            var sync = new HelloSync();
            int writes = 0;
            bool fail = false;
            Action write = () => { if (fail) throw new System.IO.IOException("disk"); writes++; };

            T.Check("hello_sync_first_write", sync.Write(HelloSync.Key(false, "loading", "boot", null), write) && writes == 1);
            T.Check("hello_sync_same_is_skipped", !sync.Write(HelloSync.Key(false, "loading", "boot", null), write) && writes == 1);
            fail = true;
            T.Check("hello_sync_failed_write_throws", T.Throws<System.IO.IOException>(() => sync.Write(HelloSync.Key(true, null, "title", "steam"), write)));
            fail = false;
            T.Check("hello_sync_retries_after_a_failed_write", sync.Write(HelloSync.Key(true, null, "title", "steam"), write) && writes == 2);
            T.Check("hello_sync_then_skips", !sync.Write(HelloSync.Key(true, null, "title", "steam"), write) && writes == 2);
            T.Check("hello_sync_key_tells_null_from_empty", HelloSync.Key(true, null, "a", null) != HelloSync.Key(true, "", "a", null)
                && HelloSync.Key(true, "a", "b", null) != HelloSync.Key(true, "a\u0001b", null, null));

            // The plugin list is copied while the chainloader may still be adding to it: any failure gives an
            // empty copy (the next hello has it), and null entries are dropped.
            T.Equal("safe_copy_values", "a,b", string.Join(",", HelloSync.SafeCopy(() => new[] { "a", null, "b" })));
            T.Equal("safe_copy_argument_exception", 0, HelloSync.SafeCopy<string>(() => { throw new ArgumentException("destination array too small"); }).Length);
            T.Equal("safe_copy_changed_mid_copy", 0, HelloSync.SafeCopy<string>(() => Changing()).Length);
            T.Equal("safe_copy_null_source", 0, HelloSync.SafeCopy<string>(() => null).Length);
        }

        static IEnumerable<string> Changing()
        {
            var list = new List<string> { "a", "b" };
            foreach (var item in list)
            {
                list.Add("c");
                yield return item;
            }
        }
    }
}
