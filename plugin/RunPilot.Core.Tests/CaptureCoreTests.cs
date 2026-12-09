using System;
using System.Collections.Generic;
using System.IO;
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
            var q2 = CaptureArgs.FromQuery(new Dictionary<string, string> { { "size", "s" }, { "hud", "1" }, { "quality", "60" } });
            Equal("capture_query_given", "s,True,60", q2.Size + "," + q2.Hud + "," + q2.Quality);
            Check("capture_query_bad", Bad(() => CaptureArgs.FromQuery(new Dictionary<string, string> { { "hud", "yes" } }))
                && Bad(() => CaptureArgs.FromQuery(new Dictionary<string, string> { { "quality", "0" } }))
                && Bad(() => CaptureArgs.FromQuery(new Dictionary<string, string> { { "quality", "101" } }))
                && Bad(() => CaptureArgs.FromQuery(new Dictionary<string, string> { { "size", "q" } })));

            string runDir = Path.Combine(Path.GetTempPath(), "rp-capture-test", "run1");
            Equal("capture_path_inside_frames", Path.Combine(runDir, "frames", "231502-start-path.jpg"), CaptureArgs.FramePath(runDir, "231502", "start-path"));
            Check("capture_path_escape_throws", Bad(() => CaptureArgs.FramePath(runDir, "231502", "..\\..\\x")) && Bad(() => CaptureArgs.FramePath(runDir, "..\\231502", "x")));

            // RGBA gradients: bright on top, dark at the bottom
            const int w = 8, h = 6;
            var top = Gradient(w, h, false);
            var flipped = Gradient(w, h, true);
            var same = Orientation.Compare(top, top, w, h);
            Check("orientation_same", !same.flipped && same.meanDelta == 0);
            var f = Orientation.Compare(top, flipped, w, h);
            Check("orientation_flipped", f.flipped && f.meanDelta == 0, "delta " + f.meanDelta);
            var tinted = (byte[])top.Clone();
            for (int i = 0; i < tinted.Length; i += 4) tinted[i] = (byte)Math.Min(255, tinted[i] + 8);
            var t = Orientation.Compare(top, tinted, w, h);
            Check("orientation_mean_delta", !t.flipped && t.meanDelta > 1.5 && t.meanDelta < 3, "delta " + t.meanDelta);
            var flat = new byte[w * h * 4];
            Check("orientation_flat_is_not_flipped", !Orientation.Compare(flat, flat, w, h).flipped);
            Check("orientation_bad_length_throws", Throws<ArgumentException>(() => Orientation.Compare(top, new byte[3], w, h)));
            Equal("orientation_top_brighter", true, Orientation.TopBrighter(top, w, h));
            Equal("orientation_top_brighter_flipped", false, Orientation.TopBrighter(flipped, w, h));
        }

        static byte[] Gradient(int w, int h, bool darkOnTop)
        {
            var px = new byte[w * h * 4];
            for (int y = 0; y < h; y++)
            {
                byte v = (byte)(darkOnTop ? 20 + 40 * y : 220 - 40 * y);
                for (int x = 0; x < w; x++)
                {
                    int i = (y * w + x) * 4;
                    px[i] = px[i + 1] = px[i + 2] = v;
                    px[i + 3] = 255;
                }
            }
            return px;
        }

        static ArgReader Reader(string json) { return new ArgReader((JsonObject)Json.Parse(json), "capture.save"); }

        static bool Bad(Action a)
        {
            try { a(); return false; }
            catch (ApiException e) { return e.Kind == ErrorKind.InvalidRequest; }
        }

        static bool Throws<TE>(Action a) where TE : Exception
        {
            try { a(); return false; }
            catch (TE) { return true; }
        }
    }
}
