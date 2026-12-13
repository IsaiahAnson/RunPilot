using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core.Tests
{
    /// <summary>Each of the game's loads swaps the one handler for failed loads and puts back what it found. Side by side
    /// that leaves one of theirs behind, and the start has to end with the handler it began with. The loads here are the
    /// game's as far as the handler goes (AddressablesLoadHelper.AddLoadOperation and its Coroutine).</summary>
    [Suite("core")]
    public static class PutBackTests
    {
        const string Games = "the game's";

        static string handler;

        public static void Run()
        {
            // As it is today: the order in which the loads end decides what is left.
            T.Check("loads_two_at_once_leave_one_behind", Left(2, false).Any(h => h != Games), "this test would prove nothing");
            T.Check("loads_all_at_once_leave_one_behind", Left(32, false).Any(h => h != Games), "this test would prove nothing");

            T.Equal("loads_two_at_once_end_as_they_began", Games, string.Join(",", Left(2, true).Distinct()));
            T.Equal("loads_all_at_once_end_as_they_began", Games, string.Join(",", Left(32, true).Distinct()));

            // Until the last helper is through, nothing is touched: the others' loads still count on what they set.
            int differ = 0;
            for (int seed = 0; seed < 50; seed++)
            {
                var plain = Trace(seed, 32, false);
                var kept = Trace(seed, 32, true);
                if (!plain.Take(plain.Count - 1).SequenceEqual(kept.Take(kept.Count - 1))) differ++;
            }
            T.Equal("loads_are_stepped_as_before", 0, differ);

            // One helper after the other: each begins with the game's own.
            handler = Games;
            var keeper = Keeper();
            for (int i = 0; i < 2; i++)
            {
                Drain(keeper.Around(Helper(Loads(new Random(i), "pack " + i), 32)));
                T.Equal("loads_helper_" + i + "_puts_it_back", Games, handler);
            }

            // A mod that sets a handler of its own while the game loads wants it there.
            var steps = keeper.Around(Helper(new Queue<IEnumerator>(new[] { Load("a", 3, 20) }), 2));
            for (int i = 0; i < 10; i++) steps.MoveNext();
            handler = "a mod's";
            T.Check("loads_still_under_way", steps.MoveNext());
            Drain(steps);
            T.Equal("loads_a_mods_handler_stays", "a mod's", handler);

            // A load that throws ends the helper, as it does in the game, and the handler is back all the same.
            handler = Games;
            var failing = keeper.Around(Helper(new Queue<IEnumerator>(new[] { Load("a", 9, 0), Failing() }), 32));
            T.Check("loads_an_error_goes_through", T.Throws<InvalidOperationException>(() => Drain(failing)));
            T.Equal("loads_an_error_puts_it_back", Games, handler);
        }

        static PutBack<string> Keeper() { return new PutBack<string>(() => handler, h => handler = h, h => h.StartsWith("load ")); }

        static IEnumerable<string> Left(int atOnce, bool kept)
        {
            return Enumerable.Range(0, 200).Select(seed => Trace(seed, atOnce, kept).Last()).ToList();
        }

        /// <summary>Four content packs loaded next to each other, one step of each in turn: the handler after every step.</summary>
        static List<string> Trace(int seed, int atOnce, bool kept)
        {
            handler = Games;
            var keeper = Keeper();
            var random = new Random(seed);
            var packs = Enumerable.Range(0, 4).Select(p => Helper(Loads(random, "pack " + p), atOnce))
                .Select(h => kept ? keeper.Around(h) : h).ToList();
            var trace = new List<string>();
            while (packs.Count > 0)
                for (int i = 0; i < packs.Count; i++)
                {
                    if (!packs[i].MoveNext()) packs.RemoveAt(i--);
                    trace.Add(handler);
                }
            return trace;
        }

        static Queue<IEnumerator> Loads(Random random, string pack)
        {
            return new Queue<IEnumerator>(Enumerable.Range(0, random.Next(1, 40))
                .Select(i => Load(pack + " " + i, random.Next(0, 12), random.Next(0, 30))).ToList());
        }

        /// <summary>One load: it notes the handler, sets its own, asks for a slice a step, puts back what it noted, and
        /// waits for its assets.</summary>
        static IEnumerator Load(string name, int slices, int wait)
        {
            yield return null;
            string found = handler;
            handler = "load " + name;
            try
            {
                for (int i = 0; i < slices; i++) yield return null;
            }
            finally
            {
                handler = found;
            }
            for (int i = 0; i < wait; i++) yield return null;
        }

        static IEnumerator Failing()
        {
            yield return null;
            yield return null;
            throw new InvalidOperationException("no such asset");
        }

        /// <summary>The helper's loop: as many loads under way as it may have, one step of each in turn.</summary>
        static IEnumerator Helper(Queue<IEnumerator> pending, int atOnce)
        {
            var running = new List<IEnumerator>();
            while (pending.Count > 0 || running.Count > 0)
            {
                while (pending.Count > 0 && running.Count < atOnce) running.Add(pending.Dequeue());
                for (int i = 0; i < running.Count; i++)
                {
                    if (running[i].MoveNext()) yield return running[i].Current;
                    else running.RemoveAt(i--);
                }
            }
        }

        static void Drain(IEnumerator steps)
        {
            while (steps.MoveNext()) { }
        }
    }
}
