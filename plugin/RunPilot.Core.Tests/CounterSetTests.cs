using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>The counters of calls.watch, on a stand-in for Harmony that fails the way Harmony does: it changes its books
    /// first and builds the method anew after that, and the building is what throws.</summary>
    [Suite("core")]
    public static class CounterSetTests
    {
        sealed class Patcher
        {
            public readonly List<(MethodBase, MethodInfo)> Books = new List<(MethodBase, MethodInfo)>();
            public readonly List<string> Warned = new List<string>();
            public bool PatchFails, UnpatchFails, BooksAreShut;

            public CounterSet Counters()
            {
                return new CounterSet((m, p) =>
                {
                    Books.Add((m, p));
                    if (PatchFails) throw new InvalidOperationException("can't build it");
                }, (m, p) =>
                {
                    if (BooksAreShut) throw new InvalidOperationException("can't open the books");
                    Books.Remove((m, p));
                    if (UnpatchFails) throw new InvalidOperationException("can't build it without either");
                }, (m, p) => Books.Contains((m, p)), (m, e) => Warned.Add(m.Name + ": " + e.Message));
            }
        }

        static void A() { }
        static void B() { }
        static void First() { }
        static void Second() { }

        static MethodInfo M(string name) { return typeof(CounterSetTests).GetMethod(name, BindingFlags.NonPublic | BindingFlags.Static); }

        static string Error(Action act)
        {
            try { act(); return null; }
            catch (Exception e) { return e.Message; }
        }

        public static void Run()
        {
            MethodInfo first = M("First"), second = M("Second");
            var harmony = new Patcher();
            var set = harmony.Counters();
            set.Put(M("A"), first);
            set.Put(M("B"), second);
            set.TakeOff(1);
            Check("counters_come_off_from_a_place_on", set.Count == 1 && harmony.Books.Single() == (M("A"), first));
            set.TakeOff(0);
            Check("counters_come_off", set.Count == 0 && harmony.Books.Count == 0 && !set.Stuck(first) && !set.Stuck(second) && harmony.Warned.Count == 0);

            // A method of a mod that names a type from a DLL that isn't there can't be built anew, with the counter or without.
            // The counter never got onto it, so the next method can have it.
            harmony = new Patcher { PatchFails = true, UnpatchFails = true };
            set = harmony.Counters();
            string error = Error(() => set.Put(M("A"), first));
            Check("counters_that_never_got_on_are_free", !set.Stuck(first) && set.Count == 0 && harmony.Books.Count == 0);
            Check("counters_failure_says_why", error == "can't build it" && harmony.Warned.Count == 0, error + " / " + string.Join(", ", harmony.Warned));

            // Still in the books, it would come with the next patch that anyone puts on that method.
            harmony = new Patcher { PatchFails = true, BooksAreShut = true };
            set = harmony.Counters();
            Error(() => set.Put(M("A"), first));
            Check("counters_left_in_the_books_are_stuck", set.Stuck(first) && !set.Stuck(second) && set.Count == 0);

            harmony = new Patcher();
            set = harmony.Counters();
            set.Put(M("A"), first);
            harmony.UnpatchFails = true;
            set.TakeOff(0);
            Check("counters_that_were_on_and_stay_are_stuck", set.Stuck(first) && set.Count == 0 && harmony.Warned.SequenceEqual(new[] { "A: can't build it without either" }),
                string.Join(", ", harmony.Warned));
        }
    }
}
