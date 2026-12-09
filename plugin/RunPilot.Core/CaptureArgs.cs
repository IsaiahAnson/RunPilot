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

        /// <summary>/v1/capture's query: size=s|m|l, hud=0|1, quality=1..100.</summary>
        public static CaptureArgs FromQuery(IDictionary<string, string> query)
        {
            var a = new CaptureArgs();
            if (query.TryGetValue("size", out string size)) a.SetSize(size);
            if (query.TryGetValue("hud", out string hud))
            {
                if (hud != "0" && hud != "1") throw ArgReader.Invalid("hud", "0 or 1");
                a.Hud = hud == "1";
            }
            if (query.TryGetValue("quality", out string quality))
            {
                if (!int.TryParse(quality, NumberStyles.None, CultureInfo.InvariantCulture, out int q) || q < 1 || q > 100)
                    throw ArgReader.Invalid("quality", "a whole number from 1 to 100");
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

    /// <summary>Compares two RGBA32 images of the same size, rows top first: is the second the first upside down,
    /// and how far apart are they once turned the right way.</summary>
    public static class Orientation
    {
        public static (bool flipped, double meanDelta) Compare(byte[] a, byte[] b, int w, int h)
        {
            int n = checked(w * h * 4);
            if (a == null || b == null || a.Length != n || b.Length != n) throw new ArgumentException("both images must hold w*h*4 bytes");
            long straight = 0, turned = 0;
            for (int y = 0; y < h; y++)
            {
                int rowA = y * w * 4, rowB = y * w * 4, rowF = (h - 1 - y) * w * 4;
                for (int x = 0; x < w * 4; x++)
                {
                    if ((x & 3) == 3) continue;   // alpha says nothing
                    int va = a[rowA + x];
                    straight += Math.Abs(va - b[rowB + x]);
                    turned += Math.Abs(va - b[rowF + x]);
                }
            }
            bool flipped = turned < straight;
            double samples = (double)w * h * 3;
            return (flipped, (flipped ? turned : straight) / samples);
        }

        /// <summary>True when the upper half is brighter than the lower half (the sky is on top).</summary>
        public static bool TopBrighter(byte[] rgba, int w, int h)
        {
            if (rgba == null || rgba.Length != checked(w * h * 4)) throw new ArgumentException("the image must hold w*h*4 bytes");
            long top = 0, bottom = 0;
            for (int y = 0; y < h / 2; y++)
                for (int x = 0; x < w; x++)
                {
                    int i = (y * w + x) * 4, j = ((h - 1 - y) * w + x) * 4;
                    top += rgba[i] + rgba[i + 1] + rgba[i + 2];
                    bottom += rgba[j] + rgba[j + 1] + rgba[j + 2];
                }
            return top > bottom;
        }
    }
}
