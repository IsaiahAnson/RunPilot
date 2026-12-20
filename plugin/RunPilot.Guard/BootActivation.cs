using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using RunPilot.Core;

namespace RunPilot.Guard
{
    // Only the lab game's preloader thread, and only until WindowKeeper takes
    // over. The existing foreground-return thread remains the fallback.
    internal static class BootActivation
    {
        const int WhCbt = 5;
        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate IntPtr HookProc(int code, IntPtr window, IntPtr info);

        // Keep the callback alive even during removal or a failed detach.
        static readonly HookProc callback = Dispatch;
        static readonly object cleanup = new object();
        static IntPtr hook;
        static uint pid, threadId;
        static Stopwatch clock;
        static long startMs, firstBlocked = -1;
        static volatile bool stopped;
        static int installed, blocked, removed;

        internal static void Start(uint owner, Stopwatch elapsed, long origin)
        {
            try
            {
                threadId = GetCurrentThreadId();
                if (owner == 0 || threadId == 0) return; // Never register a desktop-wide hook.
                pid = owner;
                clock = elapsed;
                startMs = origin;
                hook = SetWindowsHookExW(WhCbt, callback, IntPtr.Zero, threadId);
                if (hook != IntPtr.Zero) installed = 1;
            }
            catch (Exception) { stopped = true; }
        }

        static IntPtr Dispatch(int code, IntPtr window, IntPtr info)
        {
            try
            {
                if (code == BootFocus.Activate && !stopped && window != IntPtr.Zero && info != IntPtr.Zero &&
                    GetWindowThreadProcessId(window, out uint owner) == threadId && owner == pid)
                {
                    var name = new StringBuilder(64);
                    // CBTACTIVATESTRUCT starts with the BOOL fMouse.
                    bool mouse = Marshal.ReadInt32(info) != 0;
                    bool booting = clock.Elapsed.TotalSeconds < BootFocusThread.MaxSeconds &&
                        AppDomain.CurrentDomain.GetData(BootFocusThread.StopKey) == null;
                    if (GetClassNameW(window, name, name.Capacity) > 0 &&
                        BootFocus.SuppressActivation(code, owner == pid, name.ToString(), mouse, booting) && !stopped)
                    {
                        if (blocked++ == 0) firstBlocked = startMs + clock.ElapsedMilliseconds;
                        return new IntPtr(1);
                    }
                }
            }
            catch (Exception) { } // An uncertain window is always passed through.
            return CallNextHookEx(IntPtr.Zero, code, window, info);
        }

        internal static void Stop()
        {
            stopped = true;
            lock (cleanup)
            {
                if (hook == IntPtr.Zero) return;
                try
                {
                    if (UnhookWindowsHookEx(hook)) { removed = 1; hook = IntPtr.Zero; }
                }
                catch (Exception) { } // Disabled even if native cleanup fails.
            }
        }

        internal static string Report()
        {
            Stop();
            return "activationInstalled=" + installed + " blocked=" + blocked
                + " firstBlockedMs=" + firstBlocked + " activationRemoved=" + removed;
        }

        [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
        [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
        static extern int GetClassNameW(IntPtr hwnd, StringBuilder name, int count);
        [DllImport("user32.dll", ExactSpelling = true)]
        static extern IntPtr SetWindowsHookExW(int id, HookProc proc, IntPtr module, uint thread);
        [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr handle, int code, IntPtr w, IntPtr l);
        [DllImport("user32.dll")] [return: MarshalAs(UnmanagedType.Bool)]
        static extern bool UnhookWindowsHookEx(IntPtr handle);
    }
}
