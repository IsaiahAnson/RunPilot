using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class CaptureCoreTests
    {
        public static void Run()
        {
            var m = CaptureSize.Parse("m");
            Equal("capture_size_m", "1280x720", m.w + "x" + m.h);
            var s = CaptureSize.Parse("s");
            var l = CaptureSize.Parse("l");
            Equal("capture_size_s_l", "960x540,1920x1080", s.w + "x" + s.h + "," + l.w + "x" + l.h);
            Check("capture_size_bad_throws", Bad(() => CaptureSize.Parse("xl")) && Bad(() => CaptureSize.Parse("")) && Bad(() => CaptureSize.Parse("M")));

            var a = CaptureArgs.Parse(Reader("{\"name\":\"start-path\"}"));
            Equal("capture_args_defaults", "start-path,m,False,80", a.Name + "," + a.Size + "," + a.Hud + "," + a.Quality);
            var b = CaptureArgs.Parse(Reader("{\"name\":\"x\",\"size\":\"l\",\"hud\":true}"));
            Equal("capture_args_given", "l,True,1920", b.Size + "," + b.Hud + "," + b.W);
            Check("capture_args_bad_name", Bad(() => CaptureArgs.Parse(Reader("{\"name\":\"..\\\\x\"}"))) && Bad(() => CaptureArgs.Parse(Reader("{\"name\":\"Has Space\"}"))) && Bad(() => CaptureArgs.Parse(Reader("{}"))));
            Check("capture_args_bad_size", Bad(() => CaptureArgs.Parse(Reader("{\"name\":\"x\",\"size\":\"huge\"}"))));

            var q = CaptureArgs.FromQuery(new Dictionary<string, string>());
            Equal("capture_query_defaults", "m,False,80", q.Size + "," + q.Hud + "," + q.Quality);
            var q2 = CaptureArgs.FromQuery(new Dictionary<string, string> { { "size", "s" }, { "hud", "1" }, { "q", "60" } });
            Equal("capture_query_given", "s,True,60", q2.Size + "," + q2.Hud + "," + q2.Quality);
            Check("capture_query_bad", Bad(() => CaptureArgs.FromQuery(new Dictionary<string, string> { { "hud", "yes" } }))
                && Bad(() => CaptureArgs.FromQuery(new Dictionary<string, string> { { "q", "0" } }))
                && Bad(() => CaptureArgs.FromQuery(new Dictionary<string, string> { { "q", "101" } }))
                && Bad(() => CaptureArgs.FromQuery(new Dictionary<string, string> { { "size", "q" } })));

            string runDir = Path.Combine(Path.GetTempPath(), "rp-capture-test", "run1");
            Equal("capture_path_inside_frames", Path.Combine(runDir, "frames", "231502-start-path.jpg"), CaptureArgs.FramePath(runDir, "231502", "start-path"));
            Check("capture_path_escape_throws", Bad(() => CaptureArgs.FramePath(runDir, "231502", "..\\..\\x")) && Bad(() => CaptureArgs.FramePath(runDir, "..\\231502", "x")));

            // What a picture says about itself: capture.save's answer and /v1/capture's headers agree.
            var info = new CaptureInfo { Frame = 8051, GameTime = 41.30049, Hud = true, MainMs = 6.3471, Fade = 0.01249, WaitedS = 1.9844, Brightness = 117.256 };
            Equal("capture_result", "{\"path\":\"f.jpg\",\"frame\":8051,\"gameTime\":41.3,\"hud\":true,\"capturePath\":\"sync\",\"brightness\":117.26,\"fade\":0.012,\"waitedS\":1.984,"
                + "\"mainMs\":6.3,\"bytes\":1234}", Json.Write(info.Result("f.jpg", 1234)));
            Equal("capture_headers", "X-Frame=8051;X-Game-Time=41.3;X-Capture-Path=sync;X-Brightness=117.26;X-Fade=0.012;X-Main-Ms=6.3", Headers(info));
            var title = new CaptureInfo { Frame = 9 };
            Check("capture_outside_a_run_has_no_game_time", title.Result("f.jpg", 1).Has("gameTime") && title.Result("f.jpg", 1)["gameTime"] is JsonNull
                && Headers(title).Contains("X-Game-Time=;"), Headers(title));
            Check("capture_before_the_game_can_fade", title.Result("f.jpg", 1).Has("fade") && title.Result("f.jpg", 1)["fade"] is JsonNull
                && Headers(title).Contains("X-Fade=;"), Headers(title));

            // Brightness is what the eye gets: red, green and blue, never alpha.
            Equal("brightness_of_black", 0.0, CaptureInfo.MeanBrightness(new byte[] { 0, 0, 0, 255, 0, 0, 0, 255 }));
            Equal("brightness_of_white", 255.0, CaptureInfo.MeanBrightness(new byte[] { 255, 255, 255, 0 }));
            Equal("brightness_is_the_mean", 40.0, CaptureInfo.MeanBrightness(new byte[] { 10, 20, 30, 255, 40, 60, 80, 255 }));
            Check("brightness_of_no_picture_throws", Bad<ArgumentException>(() => CaptureInfo.MeanBrightness(new byte[0])) && Bad<ArgumentException>(() => CaptureInfo.MeanBrightness(null))
                && Bad<ArgumentException>(() => CaptureInfo.MeanBrightness(new byte[7])));

            // A scene that unloads leaves the screen black for a second and needs another to clear: the fade reads 2, then
            // falls by 1 a second.
            var fresh = new FadeWait(10000);
            Check("fade_holds_a_saved_picture", !fresh.Over(2, 10000) && !fresh.Over(1, 11000) && !fresh.Over(0.021, 11979));
            Check("fade_gone", fresh.Over(0.02, 11980) && fresh.WaitedS == 1.98, "waited " + fresh.WaitedS);
            Check("fade_came_back", !fresh.Over(2, 12500) && fresh.Over(0, 13900));
            var clear = new FadeWait(10000);
            Check("no_fade_costs_no_time", clear.Over(0, 10000) && clear.WaitedS == 0);
            var early = new FadeWait(1000);
            Check("no_fade_image_yet_costs_no_time", early.Over(null, 1000) && early.WaitedS == 0);
            var stuck = new FadeWait(10000);
            Check("fade_that_stays_up_ends_the_wait", !stuck.Over(2, 13999) && stuck.Over(2, 14000) && stuck.WaitedS == 4);
        }

        static string Headers(CaptureInfo info) { return string.Join(";", info.Headers().Select(h => h.Key + "=" + h.Value)); }

        static ArgReader Reader(string json) { return new ArgReader((JsonObject)Json.Parse(json), "capture.save"); }

        static bool Bad(Action a)
        {
            try { a(); return false; }
            catch (ApiException e) { return e.Kind == ErrorKind.InvalidRequest; }
        }

        static bool Bad<TE>(Action a) where TE : Exception
        {
            try { a(); return false; }
            catch (TE) { return true; }
        }
    }
}
