using System;
using System.Collections;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Threading;
using RoR2.UI;
using RunPilot.Core;
using Unity.Collections;
using UnityEngine;
using UnityEngine.Experimental.Rendering;
using UnityEngine.Rendering;

namespace RunPilot
{
    /// <summary>What a capture shows: the frame and game time it was taken at and the path that made it.</summary>
    public sealed class CaptureInfo
    {
        public long Frame;
        public double? GameTime;
        public string Path;   // "async" or "sync"
        public int W, H;
        public bool Hud;
    }

    /// <summary>Takes pictures of the game's own frame (design 9.9), so it works while the window is covered or
    /// not in front. One capture at a time, in the order asked.
    /// Default path: at the end of the frame the screen goes into a render texture, is scaled into a pooled one of
    /// the asked size (turned over when calibration found the screen copy upside down), read back without stalling
    /// the GPU, and encoded to JPEG on a worker thread.
    /// Fallback path: the screen as a texture, scaled, read back and encoded on the main thread.
    /// HUD off (the default) hides the HUD the way a photo mode does: a HUD.shouldHudDisplay handler answers false
    /// from two frames before the capture, because the HUD applies a change one frame late. The game's own HUD
    /// setting is never written: it is saved to config.cfg.</summary>
    public sealed class Capturer : MonoBehaviour
    {
        sealed class Ask
        {
            public int W, H, Quality;
            public bool Hud;
            public Action<byte[], CaptureInfo, Exception> Done;
        }

        const int CalW = 64, CalH = 36;
        const double CalMaxDelta = 24;     // mean per-channel difference above which the async path isn't trusted
        const double CalFlat = 2;          // a frame this close to its own mirror says nothing about orientation
        const int CalTries = 30;
        const int QueueCap = 8;

        static readonly ConcurrentQueue<Ask> asks = new ConcurrentQueue<Ask>();
        static int queued;
        static Capturer instance;
        static volatile int hideHud;       // > 0 while a HUD-off capture is in flight

        /// <summary>"ok", "flipped" or "fallback" once calibration has an answer; null before.</summary>
        public static volatile string Calibration;

        readonly Dictionary<long, RenderTexture> pool = new Dictionary<long, RenderTexture>();
        RenderTexture screen;
        bool busy, flip, useSync, calibrated;
        int calTries;
        float nextCal;

        public static void Create(GameObject host)
        {
            if (instance != null) return;
            instance = host.AddComponent<Capturer>();
            HUD.shouldHudDisplay += OnShouldHudDisplay;
        }

        static void OnShouldHudDisplay(HUD hud, ref bool shouldDisplay)
        {
            if (hideHud > 0) shouldDisplay = false;
        }

        /// <summary>Any thread. done runs once, on the main thread or a worker thread, with the JPEG or the error.</summary>
        public static void Request(string size, int quality, bool hud, Action<byte[], CaptureInfo, Exception> done)
        {
            var wh = CaptureSize.Parse(size);
            if (instance == null)
            {
                done(null, null, new ApiException(ErrorKind.Unavailable, "capture isn't running yet", true));
                return;
            }
            if (Interlocked.Increment(ref queued) > QueueCap)
            {
                Interlocked.Decrement(ref queued);
                done(null, null, new ApiException(ErrorKind.Unavailable, "too many captures are waiting", true));
                return;
            }
            asks.Enqueue(new Ask { W = wh.w, H = wh.h, Quality = Math.Max(1, Math.Min(100, quality)), Hud = hud, Done = done });
        }

        void Update()
        {
            if (busy) return;
            if (asks.TryDequeue(out var ask))
            {
                Interlocked.Decrement(ref queued);
                busy = true;
                StartCoroutine(Guard(Take(ask), ask));
                return;
            }
            if (!calibrated && Time.unscaledTime >= nextCal)
            {
                nextCal = Time.unscaledTime + 1f;
                busy = true;
                StartCoroutine(Guard(Calibrate(), null));
            }
        }

        /// <summary>Runs a capture coroutine so that an exception in it still answers the caller and frees the
        /// capturer.</summary>
        IEnumerator Guard(IEnumerator inner, Ask ask)
        {
            while (true)
            {
                object current;
                try
                {
                    if (!inner.MoveNext()) break;
                    current = inner.Current;
                }
                catch (Exception e)
                {
                    if (ask != null)
                    {
                        if (!ask.Hud) hideHud = Math.Max(0, hideHud - 1);
                        Finish(ask, null, null, e);
                    }
                    else calTries++;
                    break;
                }
                yield return current;
            }
            busy = false;
        }

        static void Finish(Ask ask, byte[] jpg, CaptureInfo info, Exception error)
        {
            var done = ask.Done;
            ask.Done = null;
            if (done == null) return;
            try { done(jpg, info, error); }
            catch (Exception) { }
        }

        IEnumerator Take(Ask ask)
        {
            if (!ask.Hud)
            {
                hideHud++;
                // The HUD asks at the end of each frame and applies the answer then: two frames to be sure.
                yield return new WaitForEndOfFrame();
                yield return new WaitForEndOfFrame();
            }
            yield return new WaitForEndOfFrame();

            var info = new CaptureInfo { Frame = Events.Frame, GameTime = Events.GameTime, W = ask.W, H = ask.H, Hud = ask.Hud };
            var target = Pooled(ask.W, ask.H);
            if (useSync)
            {
                byte[] jpg = SyncJpg(target, ask.Quality);
                if (!ask.Hud) hideHud--;
                info.Path = "sync";
                Finish(ask, jpg, info, null);
                yield break;
            }

            ScreenInto(target);
            if (!ask.Hud) hideHud--;
            var req = AsyncGPUReadback.Request(target, 0, TextureFormat.RGBA32);
            while (!req.done) yield return null;
            if (req.hasError)
            {
                Finish(ask, null, null, new ApiException(ErrorKind.Unavailable, "the GPU readback failed", true));
                yield break;
            }
            byte[] rgba = req.GetData<byte>().ToArray();   // the native array lives one frame
            info.Path = "async";
            int w = ask.W, h = ask.H, quality = ask.Quality;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                try
                {
                    byte[] jpg = ImageConversion.EncodeArrayToJPG(rgba, GraphicsFormat.R8G8B8A8_SRGB, (uint)w, (uint)h, (uint)(w * 4), quality);
                    Finish(ask, jpg, info, null);
                }
                catch (Exception e)
                {
                    Finish(ask, null, null, e);
                }
            });
        }

        /// <summary>Compares the two paths on a 64x36 capture: the screen copy can come out upside down, depending on
        /// the graphics API. Tries once a second until a frame with a top and a bottom shows, at most 30 times.</summary>
        IEnumerator Calibrate()
        {
            yield return new WaitForEndOfFrame();
            var target = Pooled(CalW, CalH);
            byte[] sync = SyncPixels(target);

            flip = false;
            ScreenInto(target);
            var req = AsyncGPUReadback.Request(target, 0, TextureFormat.RGBA32);
            while (!req.done) yield return null;
            calTries++;
            if (req.hasError)
            {
                Decide("fallback", "the GPU readback failed");
                yield break;
            }
            byte[] async = req.GetData<byte>().ToArray();

            var both = Orientation.Compare(sync, async, CalW, CalH);
            if (MeanDeltaStraight(sync, FlipRows(sync)) < CalFlat)
            {
                if (calTries >= CalTries) Decide("ok", "unverified: every frame tried was flat");
                yield break;   // try again on a later frame
            }
            if (both.meanDelta > CalMaxDelta) Decide("fallback", "the two paths differ by " + both.meanDelta.ToString("0.0") + " per channel");
            else if (both.flipped) Decide("flipped", "the screen copy is upside down; captures are turned over (delta " + both.meanDelta.ToString("0.0") + ")");
            else Decide("ok", "delta " + both.meanDelta.ToString("0.0"));
        }

        void Decide(string result, string detail)
        {
            calibrated = true;
            flip = result == "flipped";
            useSync = result == "fallback";
            Calibration = result;
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("capture_async", result != "fallback", result + ": " + detail));
        }

        static double MeanDeltaStraight(byte[] a, byte[] b)
        {
            long sum = 0;
            for (int i = 0; i < a.Length; i++)
                if ((i & 3) != 3) sum += Math.Abs(a[i] - b[i]);
            return sum / (a.Length * 0.75);
        }

        static byte[] FlipRows(byte[] rgba)
        {
            var o = new byte[rgba.Length];
            int row = CalW * 4;
            for (int y = 0; y < CalH; y++) Buffer.BlockCopy(rgba, y * row, o, (CalH - 1 - y) * row, row);
            return o;
        }

        /// <summary>The frame on screen, scaled into target. Call at the end of a frame.</summary>
        void ScreenInto(RenderTexture target)
        {
            int sw = Screen.width, sh = Screen.height;
            if (screen == null || screen.width != sw || screen.height != sh)
            {
                if (screen != null) screen.Release();
                screen = new RenderTexture(sw, sh, 0, RenderTextureFormat.ARGB32) { name = "RunPilot screen" };
            }
            ScreenCapture.CaptureScreenshotIntoRenderTexture(screen);
            if (flip) Graphics.Blit(screen, target, new Vector2(1f, -1f), new Vector2(0f, 1f));
            else Graphics.Blit(screen, target);
        }

        /// <summary>The fallback path's pixels at target's size, RGBA32. Call at the end of a frame.</summary>
        byte[] SyncPixels(RenderTexture target)
        {
            var tex = SyncTexture(target);
            try { return tex.GetRawTextureData(); }
            finally { Destroy(tex); }
        }

        byte[] SyncJpg(RenderTexture target, int quality)
        {
            var tex = SyncTexture(target);
            try { return ImageConversion.EncodeToJPG(tex, quality); }
            finally { Destroy(tex); }
        }

        Texture2D SyncTexture(RenderTexture target)
        {
            Texture2D shot = ScreenCapture.CaptureScreenshotAsTexture();
            var prev = RenderTexture.active;
            try
            {
                Graphics.Blit(shot, target);
                RenderTexture.active = target;
                var tex = new Texture2D(target.width, target.height, TextureFormat.RGBA32, false);
                tex.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0, false);
                tex.Apply(false);
                return tex;
            }
            finally
            {
                RenderTexture.active = prev;
                Destroy(shot);
            }
        }

        RenderTexture Pooled(int w, int h)
        {
            long key = ((long)w << 32) | (uint)h;
            if (pool.TryGetValue(key, out var rt) && rt != null) return rt;
            rt = new RenderTexture(w, h, 0, RenderTextureFormat.ARGB32) { name = "RunPilot capture " + w + "x" + h };
            pool[key] = rt;
            return rt;
        }

        void OnDestroy()
        {
            HUD.shouldHudDisplay -= OnShouldHudDisplay;
            foreach (var rt in pool.Values) if (rt != null) rt.Release();
            if (screen != null) screen.Release();
            instance = null;
        }
    }
}
