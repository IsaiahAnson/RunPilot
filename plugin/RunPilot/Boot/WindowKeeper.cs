using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Text;

namespace RunPilot
{
    /// <summary>Keeps the game window out of the person's way: gives the foreground back and moves the window to
    /// the bottom of the z-order on the first non-primary monitor. It never minimizes the window (the game must keep
    /// rendering), never runs every frame and never uses Screen.MoveMainWindowTo. Main thread only.</summary>
    public static class WindowKeeper
    {
        const double SearchSeconds = 30;

        static Stopwatch searching;
        const int ClientRectsKept = 4;
        const int GiveBackTries = 10;
        static int giveBacks;

        static IntPtr hwnd;
        static uint pid;
        static readonly List<int[]> clientRects = new List<int[]>();
        static readonly RunPilot.Core.FocusTracker focus = new RunPilot.Core.FocusTracker();
        static readonly Native.EnumWindowsProc findCallback = FindCallback;
        static readonly Native.MonitorEnumProc monitorCallback = MonitorCallback;
        static readonly List<Native.MONITORINFO> monitors = new List<Native.MONITORINFO>();

        /// <summary>Arming step 5: begins a 30 s search for the game window.</summary>
        public static void Start()
        {
            using (var self = Process.GetCurrentProcess()) pid = (uint)self.Id;
            hwnd = IntPtr.Zero;
            searching = Stopwatch.StartNew();
        }

        /// <summary>Every 0.5 s from Task 14's pump: until the window exists (for up to 30 s) it retries Find; once
        /// found, it demotes and moves the window once, and from then on notes where the window's client area is
        /// (the cursor check compares a clip against those places).</summary>
        public static void Tick()
        {
            if (hwnd == IntPtr.Zero)
            {
                if (searching == null) return;
                hwnd = Find();
                if (hwnd == IntPtr.Zero)
                {
                    if (searching.Elapsed.TotalSeconds > SearchSeconds)
                    {
                        searching = null;
                        TakeOverFromGuard();
                        RunPilotState.Log?.LogWarning("RunPilot: window_not_found after " + SearchSeconds + " s");
                    }
                    return;
                }
            }
            NoteClientRect();
            if (searching == null)
            {
                // the last give-back didn't take: try again, for 5 s per steal (each failure logs a warning).
                if (focus.Stolen && giveBacks < GiveBackTries)
                {
                    giveBacks++;
                    DemoteAndMove();
                }
                return;
            }
            searching = null;
            TakeOverFromGuard();
            RunPilotState.Window.WasForeground = Native.GetForegroundWindow() == hwnd;
            DemoteAndMove();
            NoteClientRect();
        }

        /// <summary>The guard's boot focus thread has kept the foreground away since the session claim. From here
        /// Frame does it, and he may click the window to play, so the thread is told to stop.</summary>
        static void TakeOverFromGuard()
        {
            AppDomain.CurrentDomain.SetData("RunPilot.BootFocusStop", "1");
            var report = AppDomain.CurrentDomain.GetData("RunPilot.BootFocus") as string;
            if (AppDomain.CurrentDomain.GetData("RunPilot.BootFocusTiming") is Func<string> timing)
            {
                AppDomain.CurrentDomain.SetData("RunPilot.BootFocusTiming", null);
                RunPilotState.Log?.LogInfo("RunPilot: boot focus timing " + timing());
            }
            if (report != null && report != "0,0")
                RunPilotState.Log?.LogInfo("RunPilot: boot focus given back,refused = " + report);
        }

        /// <summary>The person put the game's window in front himself (his input came within a second before
        /// the switch). Only then may the game keep the foreground and lock the cursor. Main thread only.</summary>
        public static bool ByUser => focus.ByUser;

        /// <summary>The foreground window was this process's at the pump's last frame. Any thread may read it.</summary>
        public static bool InFront => inFront;

        static volatile bool inFront;

        /// <summary>Every frame from the pump: gives the foreground back when the game took it without his
        /// input, whoever owns input. Human is the default owner, so the owner can't switch this off.</summary>
        public static void Frame()
        {
            try
            {
                bool owns = OwnsForeground();
                inFront = owns;
                if (!focus.Update(owns, IdleMs())) return;
                giveBacks = 0;
                if (hwnd != IntPtr.Zero) DemoteAndMove();
            }
            catch (Exception)
            {
                // a failed look must not cost the frame; the next one looks again.
            }
        }

        static long IdleMs()
        {
            var info = new Native.LASTINPUTINFO { Size = (uint)System.Runtime.InteropServices.Marshal.SizeOf(typeof(Native.LASTINPUTINFO)) };
            if (!Native.GetLastInputInfo(ref info)) return -1;
            return unchecked(Native.GetTickCount() - info.Time);
        }

        /// <summary>True when the foreground window is one of this process's. Unity's Application.isFocused can't
        /// answer that: it starts true and stays true for a window that never had the foreground.</summary>
        public static bool OwnsForeground()
        {
            IntPtr front = Native.GetForegroundWindow();
            if (front == IntPtr.Zero) return false;
            Native.GetWindowThreadProcessId(front, out uint owner);
            if (pid == 0)
                using (var self = Process.GetCurrentProcess()) pid = (uint)self.Id;
            return owner == pid;
        }

        /// <summary>The last few places the window's client area has been, in screen pixels as left, top, right,
        /// bottom, oldest first. Any thread may read them.</summary>
        public static int[][] ClientRects()
        {
            lock (clientRects) return clientRects.ToArray();
        }

        static void NoteClientRect()
        {
            if (!Native.GetClientRect(hwnd, out var r) || r.Right <= 0 || r.Bottom <= 0) return;   // minimized
            var origin = new Native.POINT();
            if (!Native.ClientToScreen(hwnd, ref origin)) return;
            var now = new[] { origin.X, origin.Y, origin.X + r.Right, origin.Y + r.Bottom };
            lock (clientRects)
            {
                foreach (var seen in clientRects)
                    if (seen[0] == now[0] && seen[1] == now[1] && seen[2] == now[2] && seen[3] == now[3]) return;
                clientRects.Add(now);
                if (clientRects.Count > ClientRectsKept) clientRects.RemoveAt(0);
            }
        }

        /// <summary>From the plugin's OnApplicationFocus: looks at once instead of on the next frame.</summary>
        public static void OnFocus(bool focused)
        {
            if (focused) Frame();
        }

        static void DemoteAndMove()
        {
            try
            {
                Demote();
                Move();
            }
            catch (Exception e)
            {
                RunPilotState.Log?.LogWarning("RunPilot: window keeping failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        /// <summary>The game's top-level Unity window, found by process id and class.</summary>
        static IntPtr Find()
        {
            found = IntPtr.Zero;
            Native.EnumWindows(findCallback, IntPtr.Zero);
            return found;
        }

        static IntPtr found;

        static bool FindCallback(IntPtr candidate, IntPtr data)
        {
            Native.GetWindowThreadProcessId(candidate, out uint owner);
            if (owner != pid) return true;
            var name = new StringBuilder(64);
            Native.GetClassName(candidate, name, name.Capacity);
            if (name.ToString() != "UnityWndClass") return true;
            found = candidate;
            return false;
        }

        /// <summary>Only when the game is the foreground window: give the foreground to the session's
        /// returnFocusHwnd if it is still a valid, visible, uncloaked window; else to the next eligible window in
        /// z-order; else leave focus alone and log focus_not_returned.</summary>
        static void Demote()
        {
            if (Native.GetForegroundWindow() != hwnd) return;
            IntPtr target = IntPtr.Zero;
            long back = RunPilotState.Session?.ReturnFocusHwnd ?? 0;
            if (back != 0)
            {
                var h = new IntPtr(back);
                if (h != hwnd && Native.IsWindow(h) && Native.IsWindowVisible(h) && !Native.IsCloaked(h)) target = h;
            }
            if (target == IntPtr.Zero) target = NextInZOrder();
            if (target == IntPtr.Zero)
            {
                RunPilotState.Log?.LogWarning("RunPilot: focus_not_returned (no eligible window)");
                return;
            }
            if (Native.SetForegroundWindow(target)) RunPilotState.Window.Demoted = true;
            else RunPilotState.Log?.LogWarning("RunPilot: focus_not_returned (SetForegroundWindow refused)");
        }

        static IntPtr NextInZOrder()
        {
            for (IntPtr h = Native.GetWindow(hwnd, Native.GW_HWNDNEXT); h != IntPtr.Zero; h = Native.GetWindow(h, Native.GW_HWNDNEXT))
                if (Eligible(h)) return h;
            return IntPtr.Zero;
        }

        static bool Eligible(IntPtr h)
        {
            if (!Native.IsWindowVisible(h) || Native.IsCloaked(h)) return false;
            Native.GetWindowThreadProcessId(h, out uint owner);
            if (owner == pid) return false;
            long ex = Native.GetWindowLongPtr(h, Native.GWL_EXSTYLE).ToInt64();
            if ((ex & (Native.WS_EX_TOOLWINDOW | Native.WS_EX_NOACTIVATE)) != 0) return false;
            if (Native.GetWindow(h, Native.GW_OWNER) != IntPtr.Zero) return false;
            return Native.GetWindowRect(h, out var r) && r.Right > r.Left && r.Bottom > r.Top;
        }

        /// <summary>To the bottom of the z-order, into the first non-primary monitor's work area. With one monitor
        /// it stays where it is on the primary.</summary>
        static void Move()
        {
            monitors.Clear();
            Native.EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, monitorCallback, IntPtr.Zero);
            int index = monitors.FindIndex(m => (m.Flags & Native.MONITORINFOF_PRIMARY) == 0);
            bool ok;
            if (index >= 0)
            {
                var work = monitors[index].Work;
                ok = Native.SetWindowPos(hwnd, Native.HWND_BOTTOM, work.Left, work.Top, 0, 0, Native.SWP_NOACTIVATE | Native.SWP_NOSIZE);
            }
            else
            {
                index = monitors.FindIndex(m => (m.Flags & Native.MONITORINFOF_PRIMARY) != 0);
                ok = Native.SetWindowPos(hwnd, Native.HWND_BOTTOM, 0, 0, 0, 0, Native.SWP_NOACTIVATE | Native.SWP_NOSIZE | Native.SWP_NOMOVE);
            }
            if (ok) RunPilotState.Window.Monitor = index;
            else RunPilotState.Log?.LogWarning("RunPilot: window_move_failed");
        }

        static bool MonitorCallback(IntPtr monitor, IntPtr hdc, ref Native.RECT rect, IntPtr data)
        {
            var info = new Native.MONITORINFO { Size = System.Runtime.InteropServices.Marshal.SizeOf(typeof(Native.MONITORINFO)) };
            if (Native.GetMonitorInfo(monitor, ref info)) monitors.Add(info);
            return true;
        }
    }
}
