using System.Collections.Generic;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class BootFocusTests
    {
        sealed class Desk
        {
            public long Front;
            public readonly HashSet<long> Ours = new HashSet<long> { 10 };
            public readonly HashSet<long> Usable = new HashSet<long> { 50, 60, 70 };
            public readonly List<long> Below = new List<long> { 99, 60, 70 };   // 99: a tool window, not usable
            public readonly List<long> Given = new List<long>();
            public bool Refuse;

            public BootFocus Keeper(long back)
            {
                return new BootFocus(back, () => Front, h => Ours.Contains(h), h => Usable.Contains(h), h => Below,
                                     h => { if (Refuse) return false; Given.Add(h); Front = h; return true; });
            }
        }

        public static void Run()
        {
            T.Check("auto_unity_activation", BootFocus.SuppressActivation(5, true, "UnityWndClass", false, true));
            T.Check("pass_other_notification", !BootFocus.SuppressActivation(3, true, "UnityWndClass", false, true));
            T.Check("pass_negative_code", !BootFocus.SuppressActivation(-1, true, "UnityWndClass", false, true));
            T.Check("pass_unknown_window", !BootFocus.SuppressActivation(5, true, null, false, true));
            T.Check("pass_other_owner", !BootFocus.SuppressActivation(5, false, "UnityWndClass", false, true));
            T.Check("pass_dialog", !BootFocus.SuppressActivation(5, true, "#32770", false, true));
            T.Check("pass_mouse_activation", !BootFocus.SuppressActivation(5, true, "UnityWndClass", true, true));
            T.Check("pass_after_boot", !BootFocus.SuppressActivation(5, true, "UnityWndClass", false, false));

            // LIVE A: Unity's new window takes the foreground about 5 s into the boot and kept it for 5.4 s, until
            // the plugin loaded. The bridge can't take it back while the game isn't pumping messages, so the guard
            // gives it back from inside the process, where SetForegroundWindow is always allowed.
            var d = new Desk { Front = 50 };
            var k = d.Keeper(50);
            T.Check("bootfocus_behind_does_nothing", !k.Step() && d.Given.Count == 0 && k.GivenBack == 0);

            d.Front = 10;
            T.Check("bootfocus_in_front_gives_it_back", k.Step() && d.Front == 50 && k.GivenBack == 1);
            T.Check("bootfocus_then_rests", !k.Step() && k.GivenBack == 1);
            d.Front = 10;
            T.Check("bootfocus_gives_back_every_time", k.Step() && k.GivenBack == 2);

            d = new Desk { Front = 10 };
            d.Usable.Remove(50);                                     // the window he was in is gone
            k = d.Keeper(50);
            T.Check("bootfocus_falls_to_the_next_usable_window_below", k.Step() && d.Front == 60);

            d = new Desk { Front = 10 };
            k = d.Keeper(0);                                         // the session named no window
            T.Check("bootfocus_no_back_window_uses_the_next_below", k.Step() && d.Front == 60);

            d = new Desk { Front = 10 };
            d.Ours.Add(60);                                          // never hand it to another of the game's windows
            k = d.Keeper(10);                                        // nor back to the window that took it
            T.Check("bootfocus_never_picks_the_games_own_window", k.Step() && d.Front == 70);

            d = new Desk { Front = 10 };
            d.Usable.Clear();
            k = d.Keeper(50);
            T.Check("bootfocus_no_window_to_give_to_counts_as_refused", !k.Step() && d.Front == 10 && k.Refused == 1 && k.GivenBack == 0);

            d = new Desk { Front = 10, Refuse = true };
            k = d.Keeper(50);
            T.Check("bootfocus_a_refusal_is_counted_and_tried_again", !k.Step() && !k.Step() && k.Refused == 2);
            d.Refuse = false;
            T.Check("bootfocus_succeeds_after_a_refusal", k.Step() && d.Front == 50 && k.GivenBack == 1);

            d = new Desk { Front = 0 };                              // no foreground window at all
            k = d.Keeper(50);
            T.Check("bootfocus_no_foreground_does_nothing", !k.Step() && d.Given.Count == 0);

            T.Check("bootfocus_report", k.Report() == "0,0" && new Desk { Front = 10 }.Keeper(50) is BootFocus one && one.Step() && one.Report() == "1,0");

            d = new Desk { Front = 10 };
            k = new BootFocus(50, () => d.Front, h => h == 10,
                h => { d.Front = 70; return true; }, h => d.Below, h => { d.Given.Add(h); return true; });
            T.Check("bootfocus_abandon_return_when_person_switched", !k.Step() && d.Given.Count == 0);

            long ms = 3871;
            d.Front = 10;
            k = new BootFocus(50, () => d.Front, h => h == 10, h => true, h => d.Below,
                h => ms > 3871, () => ms);
            k.Step();
            ms += 2;
            k.Step();
            T.Check("bootfocus_accepted_is_not_observed_return",
                k.Timing() == "frontMs=3871 firstAttemptMs=3871 lastAttemptMs=3873 awayMs=-1");
            ms += 1;
            d.Front = 0;
            k.Step();
            d.Front = 50;
            k.Step();
            T.Check("bootfocus_elapsed_after_retry",
                k.Report() == "1,1" && k.Timing() == "frontMs=3871 firstAttemptMs=3871 lastAttemptMs=3873 awayMs=3874");
            T.Check("retries_one_episode", k.Episodes() == "episodes=1 closed=1 longestMs=3 lastFrontMs=3871 lastRequestMs=3873 lastAwayMs=3874");

            // A foreground change during target selection ends the first episode
            // without a return attempt. Never pair it with a later request.
            d.Front = 10;
            ms = 7317;
            k = new BootFocus(50, () => d.Front, h => h == 10,
                h => { if (ms == 7317) { ms = 7332; d.Front = 50; } return true; },
                h => d.Below, h => { ms += 2; d.Front = h; return true; }, () => ms);
            T.Check("activation_returned_during_selection", !k.Step() && k.GivenBack == 0 &&
                k.Episodes() == "episodes=1 closed=1 longestMs=15 lastFrontMs=7317 lastRequestMs=-1 lastAwayMs=7332");
            d.Front = 10;
            ms = 7360;
            T.Check("activation_second_attempt_paired", k.Step() &&
                k.Episodes() == "episodes=2 closed=2 longestMs=15 lastFrontMs=7360 lastRequestMs=7360 lastAwayMs=7362");
            d.Front = 10;
            ms = 7400;
            d.Usable.Clear();
            k = new BootFocus(0, () => d.Front, h => h == 10, d.Usable.Contains,
                h => d.Below, h => false, () => ms);
            k.Step();
            d.Front = 0;
            k.Step();
            T.Check("activation_unknown_does_not_close",
                k.Episodes() == "episodes=1 closed=0 longestMs=-1 lastFrontMs=7400 lastRequestMs=-1 lastAwayMs=-1");
        }
    }
}
