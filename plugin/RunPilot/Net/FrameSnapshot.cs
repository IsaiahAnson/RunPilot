using System.Threading;

namespace RunPilot
{
    /// <summary>The frame state health reads off the main thread. The pump replaces Current only when one of its
    /// fields changes (a scene load, a pause, a time scale or focus change), so an idle frame allocates nothing; the
    /// frame time and the fps, which change every frame, live beside it as atomics. Task 18's State/Snapshot is a
    /// different class.</summary>
    public sealed class FrameSnapshot
    {
        public readonly string Scene;
        public readonly bool Paused, Focused;
        public readonly float TimeScale;

        public FrameSnapshot(string scene, bool paused, float timeScale, bool focused)
        {
            Scene = scene ?? "";
            Paused = paused;
            TimeScale = timeScale;
            Focused = focused;
        }

        public bool Same(string scene, bool paused, float timeScale, bool focused)
        {
            return ReferenceEquals(Scene, scene ?? "") && Paused == paused && TimeScale == timeScale && Focused == focused;
        }

        static FrameSnapshot current = new FrameSnapshot("", false, 1f, false);
        static long lastFrameMs;
        static int fps;

        public static FrameSnapshot Current
        {
            get { return Volatile.Read(ref current); }
            internal set { Volatile.Write(ref current, value); }
        }

        /// <summary>Clock.Ms at the latest frame (at the pump's creation before the first one).</summary>
        public static long LastFrameMs
        {
            get { return Interlocked.Read(ref lastFrameMs); }
            internal set { Interlocked.Exchange(ref lastFrameMs, value); }
        }

        /// <summary>Frames in the latest full second.</summary>
        public static int Fps
        {
            get { return Volatile.Read(ref fps); }
            internal set { Volatile.Write(ref fps, value); }
        }
    }
}
