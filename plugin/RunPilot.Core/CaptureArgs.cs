using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;

namespace RunPilot.Core
{
    /// <summary>The three capture sizes: s 960x540, m 1280x720, l 1920x1080.</summary>
    public static class CaptureSize
    {
        public const string Want = "one of s, m, l";

        public static (int w, int h) Parse(string size)
        {
            switch (size)
            {
                case "s": return (960, 540);
                case "m": return (1280, 720);
                case "l": return (1920, 1080);
                default: throw ArgReader.Invalid("size", Want);
            }
        }
    }

    /// <summary>What a capture was asked for. The HUD is off unless asked for, on both /v1/capture and
    /// capture.save.</summary>
    public sealed class CaptureArgs
    {
        public const int DefaultQuality = 80;

        public string Name;
        public string Size = "m";
        public int W = 1280, H = 720;
        public bool Hud;
        public int Quality = DefaultQuality;

        /// <summary>capture.save's args: {name, size?, hud?}.</summary>
        public static CaptureArgs Parse(ArgReader args)
        {
            var a = new CaptureArgs();
            a.Name = NameRule.Check("name", args.Str("name", required: true));
            a.SetSize(args.Str("size", def: "m"));
            a.Hud = args.Bool("hud");
            return a;
        }

        /// <summary>/v1/capture's query: size=s|m|l, hud=0|1, q=1..100.</summary>
        public static CaptureArgs FromQuery(IDictionary<string, string> query)
        {
            var a = new CaptureArgs();
            if (query.TryGetValue("size", out string size)) a.SetSize(size);
            if (query.TryGetValue("hud", out string hud))
            {
                if (hud != "0" && hud != "1") throw ArgReader.Invalid("hud", "0 or 1");
                a.Hud = hud == "1";
            }
            if (query.TryGetValue("q", out string quality))
            {
                if (!int.TryParse(quality, NumberStyles.None, CultureInfo.InvariantCulture, out int q) || q < 1 || q > 100)
                    throw ArgReader.Invalid("q", "a whole number from 1 to 100");
                a.Quality = q;
            }
            return a;
        }

        void SetSize(string size)
        {
            var wh = CaptureSize.Parse(size);
            Size = size;
            W = wh.w;
            H = wh.h;
        }

        /// <summary>runDir\frames\hhmmss-name.jpg. Throws InvalidRequest unless the full path lies inside
        /// runDir\frames\, whatever the name holds.</summary>
        public static string FramePath(string runDir, string hhmmss, string name)
        {
            string frames = Path.GetFullPath(Path.Combine(runDir, "frames"));
            string leaf = hhmmss + "-" + name + ".jpg";
            string full;
            try
            {
                full = Path.GetFullPath(Path.Combine(frames, leaf));
            }
            catch (Exception e) when (e is ArgumentException || e is NotSupportedException || e is PathTooLongException)
            {
                throw ArgReader.Invalid("name", NameRule.Want);
            }
            string root = frames.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
            if (!full.StartsWith(root, StringComparison.OrdinalIgnoreCase) || Path.GetDirectoryName(full) + Path.DirectorySeparatorChar != root
                || !string.Equals(Path.GetFileName(full), leaf, StringComparison.Ordinal))
                throw ArgReader.Invalid("name", NameRule.Want, "the frame would land outside the run's frames folder");
            return full;
        }
    }

    /// <summary>When a saved picture is taken: once the game's fade to black is gone. After a scene unloads the game
    /// keeps the screen black for a second and needs another to clear it, so a picture taken right after stage.start
    /// would show nothing.</summary>
    public sealed class FadeWait
    {
        /// <summary>A picture is clear with this much of the fade left: 0 is none, 1 and more is black.</summary>
        public const double Clear = 0.02;

        /// <summary>The longest wait in real time, twice what a fade takes. The picture's own fade says when it
        /// wasn't enough.</summary>
        public const long LimitMs = 4000;

        readonly long fromMs;

        public FadeWait(long nowMs) { fromMs = nowMs; }

        /// <summary>How long it had waited when Over was last asked, in seconds.</summary>
        public double WaitedS { get; private set; }

        /// <summary>Ask once a frame. True when the picture can be taken: the fade is gone, the game can't fade yet
        /// (null, in its first seconds), or the limit has passed.</summary>
        public bool Over(double? fade, long nowMs)
        {
            WaitedS = (nowMs - fromMs) / 1000.0;
            return fade == null || fade <= Clear || nowMs - fromMs >= LimitMs;
        }
    }

    /// <summary>What a picture says about itself. capture.save's answer and /v1/capture's headers both come from
    /// here, so they can't say different things.</summary>
    public sealed class CaptureInfo
    {
        /// <summary>There is one way to take a picture. A run from before that can also say "async".</summary>
        const string TakenBy = "sync";

        public long Frame;
        public double? GameTime;
        public bool Hud;

        /// <summary>The picture's mean, 0 (black) to 255.</summary>
        public double Brightness;

        /// <summary>What was left of the game's fade to black: 0 is none, 1 and more is black. Null before the game
        /// can fade.</summary>
        public double? Fade;

        /// <summary>How long a saved picture waited for that fade, in seconds.</summary>
        public double WaitedS;

        /// <summary>How long the main thread worked on the picture, in milliseconds.</summary>
        public double MainMs;

        /// <summary>capture.save's answer for a picture written to path.</summary>
        public JsonObject Result(string path, int bytes)
        {
            var r = new JsonObject();
            r["path"] = new JsonString(path);
            r["frame"] = new JsonNumber(Frame);
            r["gameTime"] = Number(GameTime, 3);
            r["hud"] = Hud ? JsonBool.True : JsonBool.False;
            r["capturePath"] = new JsonString(TakenBy);
            r["brightness"] = Number(Brightness, 2);
            r["fade"] = Number(Fade, 3);
            r["waitedS"] = Number(WaitedS, 3);
            r["mainMs"] = Number(MainMs, 1);
            r["bytes"] = new JsonNumber(bytes);
            return r;
        }

        /// <summary>/v1/capture's headers. One without a value is there and empty.</summary>
        public IEnumerable<KeyValuePair<string, string>> Headers()
        {
            yield return Header("X-Frame", Frame.ToString(CultureInfo.InvariantCulture));
            yield return Header("X-Game-Time", Text(GameTime, 3));
            yield return Header("X-Capture-Path", TakenBy);
            yield return Header("X-Brightness", Text(Brightness, 2));
            yield return Header("X-Fade", Text(Fade, 3));
            yield return Header("X-Main-Ms", Text(MainMs, 1));
        }

        /// <summary>The mean of every pixel's red, green and blue; alpha isn't seen.</summary>
        public static double MeanBrightness(byte[] rgba)
        {
            if (rgba == null || rgba.Length == 0 || rgba.Length % 4 != 0) throw new ArgumentException("a picture has 4 bytes for every pixel");
            long sum = 0;
            for (int i = 0; i < rgba.Length; i += 4) sum += rgba[i] + rgba[i + 1] + rgba[i + 2];
            return sum / (rgba.Length * 0.75);
        }

        static KeyValuePair<string, string> Header(string name, string value) { return new KeyValuePair<string, string>(name, value); }

        static JsonValue Number(double? v, int digits) { return v == null ? (JsonValue)JsonNull.Instance : new JsonNumber(Math.Round(v.Value, digits)); }

        static string Text(double? v, int digits) { return v == null ? "" : Math.Round(v.Value, digits).ToString("0.###", CultureInfo.InvariantCulture); }
    }
}
