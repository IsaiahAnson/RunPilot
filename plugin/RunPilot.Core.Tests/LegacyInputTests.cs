using System;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class LegacyInputTests
    {
        public static void Run()
        {
            var s = new LegacyInputState();
            T.Check("legacy_input_starts_idle", !s.AnyActive && !s.GetKey(32) && !s.GetButton("Jump") && !s.TryGetAxis("Horizontal", out _));

            // One-frame tap (holdMs = 0): Down + Held on frame 0, Up on frame 1, idle on frame 2.
            s.PressKey(32, 0, 1000);
            T.Check("legacy_input_tap_frame0", s.AnyActive && s.GetKey(32) && s.GetKeyDown(32) && !s.GetKeyUp(32));
            s.AdvanceFrame(1016);
            T.Check("legacy_input_tap_frame1", !s.GetKey(32) && !s.GetKeyDown(32) && s.GetKeyUp(32));
            s.AdvanceFrame(1032);
            T.Check("legacy_input_tap_frame2", !s.AnyActive && !s.GetKey(32) && !s.GetKeyDown(32) && !s.GetKeyUp(32));

            // Timed hold: Down only on first frame, stays Held until expiresMs, then Up on expiry frame.
            s.PressKey(284, 200, 2000);   // F3 = 284
            T.Check("legacy_input_hold_start", s.GetKey(284) && s.GetKeyDown(284) && !s.GetKeyUp(284));
            s.AdvanceFrame(2100);
            T.Check("legacy_input_hold_mid", s.GetKey(284) && !s.GetKeyDown(284) && !s.GetKeyUp(284));
            // Re-pressing while held extends deadline without re-firing Down.
            s.PressKey(284, 200, 2100);
            T.Check("legacy_input_hold_extend", s.GetKey(284) && !s.GetKeyDown(284));
            s.AdvanceFrame(2250);
            T.Check("legacy_input_hold_still_on", s.GetKey(284));
            s.AdvanceFrame(2300);
            T.Check("legacy_input_hold_expired", !s.GetKey(284) && s.GetKeyUp(284));
            s.AdvanceFrame(2316);
            T.Check("legacy_input_hold_done", !s.GetKeyUp(284) && !s.AnyActive);

            // Dead-man cap: huge holdMs is clamped to MaxHoldMs (30s).
            s.PressKey(101, 9999999, 5000);
            s.AdvanceFrame(5000 + LegacyInputState.MaxHoldMs - 1);
            T.Check("legacy_input_cap_before", s.GetKey(101));
            s.AdvanceFrame(5000 + LegacyInputState.MaxHoldMs);
            T.Check("legacy_input_cap_at", !s.GetKey(101) && s.GetKeyUp(101));
            s.AdvanceFrame(5000 + LegacyInputState.MaxHoldMs + 16);

            // Named buttons and manual release
            s.PressButton("Grab", 500, 6000);
            T.Check("legacy_input_btn_down", s.GetButton("Grab") && s.GetButtonDown("Grab") && !s.GetButtonUp("Grab"));
            s.AdvanceFrame(6050);
            T.Check("legacy_input_btn_held", s.GetButton("Grab") && !s.GetButtonDown("Grab"));
            s.ReleaseButton("Grab");
            T.Check("legacy_input_btn_release", !s.GetButton("Grab") && s.GetButtonUp("Grab"));
            s.AdvanceFrame(6066);
            T.Check("legacy_input_btn_idle", !s.GetButtonUp("Grab") && !s.AnyActive);

            // Axes: clamped to [-1, 1], expire automatically
            s.SetAxis("Horizontal", 2.5f, 100, 7000);
            T.Check("legacy_input_axis_clamp_hi", s.TryGetAxis("Horizontal", out float hi) && hi == 1f);
            s.SetAxis("Vertical", -4f, 100, 7000);
            T.Check("legacy_input_axis_clamp_lo", s.TryGetAxis("Vertical", out float lo) && lo == -1f);
            s.AdvanceFrame(7100);
            T.Check("legacy_input_axis_expired", !s.TryGetAxis("Horizontal", out _) && !s.TryGetAxis("Vertical", out _));

            // ReleaseAll (lease lapse / human takeover): clears held keys/buttons/axes and fires Up edges
            s.PressKey(32, 5000, 8000);
            s.PressButton("Fire", 5000, 8000);
            s.SetAxis("Horizontal", 0.5f, 5000, 8000);
            s.ReleaseAll();
            T.Check("legacy_input_release_all", !s.GetKey(32) && s.GetKeyUp(32)
                && !s.GetButton("Fire") && s.GetButtonUp("Fire")
                && !s.TryGetAxis("Horizontal", out _));
            s.AdvanceFrame(8016);
            T.Check("legacy_input_release_all_clean", !s.AnyActive);
        }
    }
}
