using System;
using System.Collections;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Threading;
using RoR2.UI;
using RunPilot.Core;
using UnityEngine;
using UnityEngine.Experimental.Rendering;

namespace RunPilot
{
    /// <summary>Takes pictures of the game's own frame (design 9.9), so it works while the window is covered or
    /// not in front. One capture at a time, in the order asked.
    /// At the end of the frame the screen is taken as a texture, scaled into a pooled render texture of the asked
    /// size and read back; a worker thread makes the JPEG. Reading back without waiting for the GPU
    /// (CaptureScreenshotIntoRenderTexture and AsyncGPUReadback) is cheaper for the main thread, but that copy holds
    /// linear colours, which are far too dark in a JPEG.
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

        const int QueueCap = 8;

        static readonly ConcurrentQueue<Ask> asks = new ConcurrentQueue<Ask>();
        static int queued;
        static Capturer instance;
        static volatile int hideHud;       // > 0 while a HUD-off capture is in flight

        readonly Dictionary<long, RenderTexture> pool = new Dictionary<long, RenderTexture>();
        bool busy;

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

        /// <summary>How much of the game's fade to black lies over the picture: 0 is none, 1 and more is black. Null
        /// in the first seconds, before the game has made the image it fades with. Main thread.</summary>
        public static double? Fade()
        {
            try { return RoR2.FadeToBlackManager.GetFadeAmount(); }
            catch (NullReferenceException) { return null; }
        }

        void Update()
        {
            if (busy || !asks.TryDequeue(out var ask)) return;
            Interlocked.Decrement(ref queued);
            busy = true;
            StartCoroutine(Guard(Take(ask), ask));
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
                    if (!ask.Hud) hideHud = Math.Max(0, hideHud - 1);
                    Finish(ask, null, null, e);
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

            var info = new CaptureInfo { Frame = Events.Frame, GameTime = Events.GameTime, Hud = ask.Hud, Fade = Fade() };
            var clock = System.Diagnostics.Stopwatch.StartNew();
            byte[] rgba = Pixels(Pooled(ask.W, ask.H));
            info.MainMs = clock.Elapsed.TotalMilliseconds;
            if (!ask.Hud) hideHud--;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                try
                {
                    info.Brightness = CaptureInfo.MeanBrightness(rgba);
                    byte[] jpg = ImageConversion.EncodeArrayToJPG(rgba, GraphicsFormat.R8G8B8A8_SRGB, (uint)ask.W, (uint)ask.H, (uint)(ask.W * 4), ask.Quality);
                    Finish(ask, jpg, info, null);
                }
                catch (Exception e)
                {
                    Finish(ask, null, null, e);
                }
            });
        }

        /// <summary>The frame on screen at target's size, as RGBA bytes. Call at the end of a frame.</summary>
        static byte[] Pixels(RenderTexture target)
        {
            Texture2D shot = ScreenCapture.CaptureScreenshotAsTexture();
            if (shot == null) throw new ApiException(ErrorKind.Unavailable, "the game gave no picture of its screen", true);
            Texture2D read = null;
            var prev = RenderTexture.active;
            try
            {
                Graphics.Blit(shot, target);
                RenderTexture.active = target;
                read = new Texture2D(target.width, target.height, TextureFormat.RGBA32, false);
                read.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0, false);
                return read.GetRawTextureData();   // the bytes ReadPixels just wrote; only drawing it would need Apply
            }
            finally
            {
                RenderTexture.active = prev;
                Destroy(shot);
                if (read != null) Destroy(read);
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
            instance = null;
        }
    }
}
