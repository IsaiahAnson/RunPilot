using System;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>The windows a run is cut into: each edge closes the open one and opens the next, with no gap between them.</summary>
    [Suite("core")]
    public static class WindowsTests
    {
        static string content = "[]";

        static Windows New(double t = 1.5)
        {
            content = "[]";
            return new Windows(w => { w.Name("rows"); w.Value(Json.Parse(content)); }, t);
        }

        static JsonObject Read(Windows windows, double now)
        {
            var w = new JsonWriter();
            windows.Write(w, now);
            return (JsonObject)Json.Parse(w.ToString());
        }

        public static void Run()
        {
            var windows = New();
            Equal("windows_before_any_edge", "{\"open\":{\"window\":\"game.start\",\"fromT\":1.5,\"toT\":3,\"rows\":[]},\"closed\":[],\"dropped\":0}",
                Read(windows, 3).ToString());
            content = "[1]";
            Equal("windows_an_edge_closes_the_open_one", "{\"window\":\"game.start\",\"fromT\":1.5,\"toT\":10.25,\"rows\":[1]}",
                windows.Cut("fight", 10.25).ToString());
            content = "[]";
            Equal("windows_one_without_hits_is_there_too", "{\"window\":\"fight\",\"fromT\":10.25,\"toT\":20,\"rows\":[]}",
                windows.Cut(Windows.RunEnd, 20).ToString());
            Equal("windows_read", "{\"open\":{\"window\":\"run.end\",\"fromT\":20,\"toT\":21,\"rows\":[]},\"closed\":["
                + "{\"window\":\"game.start\",\"fromT\":1.5,\"toT\":10.25,\"rows\":[1]},{\"window\":\"fight\",\"fromT\":10.25,\"toT\":20,\"rows\":[]}],\"dropped\":0}",
                Read(windows, 21).ToString());
            // A mark's name has no dot, so the harness's own edges can't be taken for one.
            Check("windows_own_names", new[] { Windows.GameStart, Windows.RunStart, Windows.RunEnd }.All(n => Throws<ApiException>(() => NameRule.Check("name", n))));
            Limits();
            Broken();
            Pauses();
        }

        static void Pauses()
        {
            // A counter that was off opens its next window when it's on again: the time between is in no window.
            var windows = New(0);
            windows.Cut("calls.off", 5);
            windows.Start("calls.watch", 9);
            Equal("windows_start_again", "{\"window\":\"calls.watch\",\"fromT\":9,\"toT\":12,\"rows\":[]}", windows.Cut("fight", 12).ToString());
            var w = new JsonWriter();
            windows.Write(w, 13, false);
            var read = (JsonObject)Json.Parse(w.ToString());
            Check("windows_none_open_while_off", read.Keys.Contains("open") && read["open"].Kind == JsonKind.Null && read.Arr("closed").Count == 2, read["open"].ToString());
        }

        static void Limits()
        {
            var windows = New();
            for (int i = 0; i < Windows.Keep + 3; i++) windows.Cut("w" + i, i + 2);
            var read = Read(windows, 1000);
            Check("windows_memory_is_capped", read.Arr("closed").Count == Windows.Keep && read.Int("dropped") == 3
                && ((JsonObject)read.Arr("closed")[0]).Str("window") == "w2", read.Arr("closed").Count + " kept, " + read.Int("dropped") + " dropped");

            // Big windows push the old ones out sooner, and the newest closed one always stays.
            windows = New();
            content = "[\"" + new string('x', Windows.KeepChars / 2) + "\"]";
            for (int i = 0; i < 4; i++) windows.Cut("big" + i, i + 2);
            read = Read(windows, 1000);
            Check("windows_memory_is_capped_by_size", read.Arr("closed").Count == 1 && read.Int("dropped") == 3
                && ((JsonObject)read.Arr("closed")[0]).Str("window") == "big2", read.Arr("closed").Count + " kept");
        }

        static void Broken()
        {
            // Content that can't be written costs its own window; the next one still starts at the edge, so the gap shows.
            bool broken = true;
            var windows = new Windows(w => { if (broken) throw new InvalidOperationException("no names"); }, 0);
            Check("windows_a_broken_window_throws", Throws<InvalidOperationException>(() => windows.Cut("fight", 5)));
            broken = false;
            Equal("windows_the_next_starts_at_the_edge", "{\"window\":\"fight\",\"fromT\":5,\"toT\":6}", windows.Cut("after", 6).ToString());
        }
    }
}
