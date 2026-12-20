using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;
using RunPilot.Core;

namespace RunPilot.Guard
{
    /// <summary>Runs Core's BootFocus on a background thread from the session claim until the plugin's window
    /// keeper takes over (it sets the AppDomain value RunPilot.BootFocusStop) or MaxSeconds pass. Unity's window
    /// comes up in front about 2 s after the guard runs and long before the plugin loads; only this process can
    /// hand the foreground on at once. It only ever calls SetForegroundWindow on someone else's window: it never
    /// hides, moves or minimizes anything. A failure here never ends the boot; the bridge's watcher and the
    /// plugin still give the foreground back, only later.</summary>
    internal static class BootFocusThread
    {
        public const string StopKey = "RunPilot.BootFocusStop", ReportKey = "RunPilot.BootFocus";
        internal const int MaxSeconds = 120;
        const int EveryMs = 15, BelowLimit = 64;

        internal static void Start(long returnFocusHwnd, bool preventActivation)
        {
            uint pid = Native.GetCurrentProcessId();
            long startMs = Math.Max(0L, (long)(DateTime.UtcNow - Native.ProcessStart().ToUniversalTime()).TotalMilliseconds);
            var clock = Stopwatch.StartNew();
            long Elapsed() => startMs + clock.ElapsedMilliseconds;
            var keeper = new BootFocus(returnFocusHwnd,
                () => Win.GetForegroundWindow().ToInt64(),
                h => Owner(h) == pid,
                Usable,
                Below,
                h => AppDomain.CurrentDomain.GetData(StopKey) == null && Win.SetForegroundWindow(new IntPtr(h)), Elapsed);
            // The game plugin cannot reference the preloader assembly. Expose a snapshot at handoff.
            AppDomain.CurrentDomain.SetData("RunPilot.BootFocusTiming", (Func<string>)(() =>
                "guardMs=" + startMs + " " + keeper.Snapshot(Elapsed())
                + (preventActivation ? " " + BootActivation.Report() : "")));
            var thread = new Thread(() => Loop(keeper, clock)) { IsBackground = true, Name = "RunPilot boot focus" };
            if (preventActivation) BootActivation.Start(pid, clock, startMs);
            try { thread.Start(); }
            catch
            {
                BootActivation.Stop();
                throw;
            }
        }

        static void Loop(BootFocus keeper, Stopwatch clock)
        {
            string last = null;
            try
            {
                while (clock.Elapsed.TotalSeconds < MaxSeconds && AppDomain.CurrentDomain.GetData(StopKey) == null)
                {
                    keeper.Step();
                    string now = keeper.Report();
                    if (now != last) AppDomain.CurrentDomain.SetData(ReportKey, last = now);
                    // The main window typically appears within a second of guard completion. Keep
                    // the fast interval bounded even if a mod pack spends minutes loading.
                    Thread.Sleep(clock.ElapsedMilliseconds < 8000 ? 1 : EveryMs);
                }
            }
            catch (Exception)
            {
                // nothing to do: the watcher and the plugin are the later nets.
            }
            finally { BootActivation.Stop(); }
        }

        static uint Owner(long h)
        {
            Win.GetWindowThreadProcessId(new IntPtr(h), out uint owner);
            return owner;
        }

        static bool Usable(long h)
        {
            var w = new IntPtr(h);
            if (!Win.IsWindow(w) || !Win.IsWindowVisible(w) || Win.IsIconic(w)) return false;
            if (Win.DwmGetWindowAttribute(w, Win.DWMWA_CLOAKED, out int cloaked, sizeof(int)) == 0 && cloaked != 0) return false;
            long ex = Win.GetWindowLongPtr(w, Win.GWL_EXSTYLE).ToInt64();
            if ((ex & (Win.WS_EX_TOOLWINDOW | Win.WS_EX_NOACTIVATE)) != 0) return false;
            return Win.GetWindow(w, Win.GW_OWNER) == IntPtr.Zero;
        }

        static IEnumerable<long> Below(long h)
        {
            var w = new IntPtr(h);
            for (int i = 0; i < BelowLimit; i++)
            {
                w = Win.GetWindow(w, Win.GW_HWNDNEXT);
                if (w == IntPtr.Zero) yield break;
                yield return w.ToInt64();
            }
        }

        /// <summary>Kept apart from Native, which Initialize prelinks: a missing export here must not end the boot.</summary>
        static class Win
        {
            public const uint GW_HWNDNEXT = 2, GW_OWNER = 4;
            public const int GWL_EXSTYLE = -20, DWMWA_CLOAKED = 14;
            public const long WS_EX_TOOLWINDOW = 0x80, WS_EX_NOACTIVATE = 0x08000000;

            [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
            [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] public static extern bool SetForegroundWindow(IntPtr hwnd);
            [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
            [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] public static extern bool IsWindow(IntPtr hwnd);
            [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] public static extern bool IsWindowVisible(IntPtr hwnd);
            [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)] public static extern bool IsIconic(IntPtr hwnd);
            [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hwnd, uint cmd);
            [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")] public static extern IntPtr GetWindowLongPtr(IntPtr hwnd, int index);
            [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr hwnd, int attribute, out int value, int size);
        }
    }
}
