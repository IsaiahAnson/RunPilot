using System;
using System.Collections;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Threading;
using RunPilot.Core;
using UnityEngine;
using UnityEngine.Experimental.Rendering;

namespace RunPilot
{
    /// <summary>Generic Unity frame capturer using ScreenCapture.CaptureScreenshotAsTexture(), a pooled
    /// RenderTexture, and worker-thread JPEG encoding. Delegates optional HUD hiding and fade-to-black reading to
    /// HostRuntime.Adapter so every Unity game gets /v1/capture and capture.save out of the box.</summary>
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
        static volatile int hideHud;

        readonly Dictionary<long, RenderTexture> pool = new Dictionary<long, RenderTexture>();
        bool busy;

        public static void Create(GameObject host)
        {
            if (instance != null) return;
            instance = host.AddComponent<Capturer>();
        }

        /// <summary>Any thread. done runs once with the JPEG bytes or error.</summary>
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

        public static double? Fade()
        {
            try { return HostRuntime.Adapter?.FadeReader?.GetFadeAmount(); }
            catch (Exception) { return null; }
        }

        void Update()
        {
            if (busy || !asks.TryDequeue(out var ask)) return;
            Interlocked.Decrement(ref queued);
            busy = true;
            StartCoroutine(Guard(Take(ask), ask));
        }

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
                    if (!ask.Hud && hideHud > 0)
                    {
                        hideHud--;
                        SetHudHidden(hideHud > 0);
                    }
                    Finish(ask, null, null, e);
                    break;
                }
                yield return current;
            }
            busy = false;
        }

        static void SetHudHidden(bool hidden)
        {
            try { HostRuntime.Adapter?.HudHider?.SetHudHidden(hidden); }
            catch (Exception) { }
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
            bool hasHider = HostRuntime.Adapter?.HudHider != null;
            if (!ask.Hud && hasHider)
            {
                hideHud++;
                SetHudHidden(true);
                yield return new WaitForEndOfFrame();
                yield return new WaitForEndOfFrame();
            }
            yield return new WaitForEndOfFrame();

            var info = new CaptureInfo { Frame = Events.Frame, GameTime = Events.GameTime, Hud = ask.Hud || !hasHider, Fade = Fade() };
            var clock = System.Diagnostics.Stopwatch.StartNew();
            byte[] rgba = Pixels(Pooled(ask.W, ask.H));
            info.MainMs = clock.Elapsed.TotalMilliseconds;
            if (!ask.Hud && hasHider)
            {
                hideHud = Math.Max(0, hideHud - 1);
                SetHudHidden(hideHud > 0);
            }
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
                return read.GetRawTextureData();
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
            if (hideHud > 0) SetHudHidden(false);
            foreach (var rt in pool.Values) if (rt != null) rt.Release();
            instance = null;
        }
    }
}
