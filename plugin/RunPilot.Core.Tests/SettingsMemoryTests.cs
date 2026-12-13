using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core.Tests
{
    /// <summary>A run's settings as they were when it started, and the way back to them.</summary>
    [Suite("core")]
    public static class SettingsMemoryTests
    {
        sealed class Entry
        {
            public string Name, Value;
            public Action<string> OnSet;
            public bool Unreadable, Refuses;
        }

        static SettingsMemory<Entry> Remember(params Entry[] entries)
        {
            return new SettingsMemory<Entry>(entries,
                e => e.Unreadable ? throw new InvalidOperationException("no") : e.Value,
                (e, v) =>
                {
                    if (e.Refuses) throw new InvalidOperationException("no");
                    e.Value = v;
                    e.OnSet?.Invoke(v);
                });
        }

        static string Names(IEnumerable<Entry> entries) { return string.Join(",", entries.Select(e => e.Name)); }

        public static void Run()
        {
            var leash = new Entry { Name = "leash", Value = "40" };
            var blink = new Entry { Name = "blink", Value = "60" };
            var roar = new Entry { Name = "roar", Value = "1" };
            var memory = Remember(leash, blink, roar);
            T.Check("settings_untouched_nothing_to_do", memory.PutBack(out var stuck).Count == 0 && stuck.Count == 0);
            leash.Value = "60";
            roar.Value = "2";
            var back = memory.PutBack(out stuck);
            T.Equal("settings_changed_ones_go_back", "leash,roar", Names(back));
            T.Check("settings_hold_their_first_values", leash.Value == "40" && blink.Value == "60" && roar.Value == "1" && stuck.Count == 0);
            T.Check("settings_a_second_run_starts_from_the_same_place", memory.PutBack(out stuck).Count == 0);

            // A mod may react to one setting by writing another: that one goes back as well.
            var main = new Entry { Name = "main", Value = "off" };
            var linked = new Entry { Name = "linked", Value = "0" };
            main.OnSet = v => linked.Value = "7";
            memory = Remember(linked, main);
            main.Value = "on";
            back = memory.PutBack(out stuck);
            T.Equal("settings_a_linked_one_goes_back_too", "main,linked", Names(back));
            T.Check("settings_linked_value", linked.Value == "0" && main.Value == "off" && stuck.Count == 0);

            // Two that push each other never settle: it ends, and says which ones it couldn't put back.
            var a = new Entry { Name = "a", Value = "0" };
            var b = new Entry { Name = "b", Value = "0" };
            a.OnSet = v => b.Value = "1";
            b.OnSet = v => a.Value = "1";
            memory = Remember(a, b);
            a.Value = "1";
            memory.PutBack(out stuck);
            T.Check("settings_that_fight_are_named", stuck.Count >= 1 && stuck.All(e => e.Value != "0"), Names(stuck));

            // One bad entry doesn't keep the others from going back.
            var bad = new Entry { Name = "bad", Value = "x", Unreadable = true };
            var stubborn = new Entry { Name = "stubborn", Value = "1", Refuses = true };
            var fine = new Entry { Name = "fine", Value = "1" };
            memory = Remember(bad, stubborn, fine);
            stubborn.Value = "2";
            fine.Value = "2";
            back = memory.PutBack(out stuck);
            T.Check("settings_one_bad_entry_stops_nothing", fine.Value == "1" && Names(back) == "fine" && Names(stuck) == "stubborn", Names(back) + " / " + Names(stuck));
        }
    }
}
