using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>The 10 buttons the game reads in PollInputToButtonBuffers. There is no Info button.</summary>
    public enum Btn { Primary, Secondary, Utility, Special, Jump, Sprint, Interact, Equipment, Ping, KeyItem }

    /// <summary>Button names and the game's Rewired action ids.</summary>
    public static class Btns
    {
        /// <summary>The action both key-item cycle reads use: the game's first read tests &gt; 0 (next),
        /// its second &lt; 0 (prev), so there is no second axis id.</summary>
        public const int KeyItemCycleAxis = 47;

        /// <summary>The names Parse takes, for error messages.</summary>
        public const string NameList = "primary, secondary, utility, special, jump, sprint, interact, equipment, ping, key_item"
            + " (or m1, m2, shift, r, space, e, q, ctrl)";

        const string Want = "primary|secondary|utility|special|jump|sprint|interact|equipment|ping|key_item";

        // Indexed by Btn.
        static readonly int[] ActionIds = { 7, 8, 9, 10, 4, 18, 5, 6, 28, 44 };

        // A table rather than Enum.Parse, which would also take "3" and "Primary, Jump".
        static readonly Dictionary<string, Btn> Names = new Dictionary<string, Btn>(StringComparer.OrdinalIgnoreCase)
        {
            ["primary"] = Btn.Primary, ["secondary"] = Btn.Secondary, ["utility"] = Btn.Utility, ["special"] = Btn.Special,
            ["jump"] = Btn.Jump, ["sprint"] = Btn.Sprint, ["interact"] = Btn.Interact, ["equipment"] = Btn.Equipment,
            ["ping"] = Btn.Ping, ["key_item"] = Btn.KeyItem, ["keyitem"] = Btn.KeyItem,
            ["m1"] = Btn.Primary, ["m2"] = Btn.Secondary, ["shift"] = Btn.Utility, ["r"] = Btn.Special,
            ["space"] = Btn.Jump, ["e"] = Btn.Interact, ["q"] = Btn.Equipment, ["ctrl"] = Btn.Sprint,
        };

        public static int ActionId(Btn b)
        {
            Check(b);
            return ActionIds[(int)b];
        }

        /// <summary>The button an action id belongs to; null for any other action, the key-item axis (47) included.</summary>
        public static Btn? FromActionId(int actionId)
        {
            int i = Array.IndexOf(ActionIds, actionId);
            return i < 0 ? (Btn?)null : (Btn)i;
        }

        /// <summary>A button by name or alias, in any case. Never throws.</summary>
        public static bool TryParse(string name, out Btn b)
        {
            b = default;
            return name != null && Names.TryGetValue(name, out b);
        }

        /// <summary>A button by name or alias, in any case; anything else is InvalidRequest listing the names.</summary>
        public static Btn Parse(string name)
        {
            if (TryParse(name, out var b)) return b;
            var data = new JsonObject();
            data["want"] = new JsonString(Want);
            throw new ApiException(ErrorKind.InvalidRequest, UnknownMessage(name), data: data);
        }

        /// <summary>The message for a name Parse refuses.</summary>
        public static string UnknownMessage(string name)
        {
            if (name == null) return "a button name is required; buttons: " + NameList;
            string shown = name.Length > 40 ? name.Substring(0, 40) + "..." : name;
            return "unknown button '" + shown + "'; buttons: " + NameList;
        }

        internal static void Check(Btn b)
        {
            if ((uint)b >= (uint)ActionIds.Length) throw new ArgumentOutOfRangeException(nameof(b), b, "not a button");
        }
    }

    /// <summary>
    /// The buttons RunPilot presses for the game. The input shim asks IsDown each time the game polls a button,
    /// reports its answer with Observe, calls Tick once per fixed tick, and answers the game's reads of
    /// action 47 with KeyItemAxis. Ticks only go up. Main thread only.
    /// </summary>
    public sealed class VirtualButtons
    {
        // A tap's phases are Idle, DownUntilSeen, then UpUntilTick(t). UpUntilTick is not stored: t is the last tick
        // the game saw the button down plus UpTicks, so a whole tick of up separates two presses. A press the game
        // buffers across its polls would otherwise merge with the next one at high frame rates. The same rule spaces
        // a tap after a hold, and one key-item cycle after another.
        const long UpTicks = 2;

        sealed class State
        {
            public bool Held;
            public long HoldUntil;
            public bool DownUntilSeen;
            public int QueuedTaps;
            public long LastSeenDown = long.MinValue / 2;
        }

        readonly State[] states = new State[10];
        readonly Queue<int> cycles = new Queue<int>();
        long tick;
        long lastLatchTick = long.MinValue / 2;
        int latchFrame = int.MinValue;
        int latchValue;

        public VirtualButtons()
        {
            for (int i = 0; i < states.Length; i++) states[i] = new State();
        }

        /// <summary>Holds a button until tick untilTick (the first tick it is up), or until Release.</summary>
        public void Hold(Btn b, long untilTick = long.MaxValue)
        {
            var s = Get(b);
            s.Held = true;
            s.HoldUntil = untilTick;
        }

        /// <summary>Lets go of a button and drops its pending taps.</summary>
        public void Release(Btn b)
        {
            Clear(Get(b));
        }

        /// <summary>One press the game sees: down until the shim has answered it down once, then up for at least
        /// one whole tick. A tap made while the button is held or still busy waits its turn.</summary>
        public void Tap(Btn b)
        {
            var s = Get(b);
            if (s.QueuedTaps == 0 && CanStart(s)) s.DownUntilSeen = true;
            else s.QueuedTaps++;
        }

        /// <summary>Queues one move of the key-item axis: 1 is next, -1 is prev.</summary>
        public void CycleKeyItem(int dir)
        {
            if (dir != 1 && dir != -1) throw new ArgumentOutOfRangeException(nameof(dir), dir, "1 (next) or -1 (prev)");
            cycles.Enqueue(dir);
        }

        /// <summary>Releases every button and drops every pending tap and key-item cycle.</summary>
        public void ReleaseAll()
        {
            foreach (var s in states) Clear(s);
            cycles.Clear();
        }

        public bool IsDown(Btn b)
        {
            var s = Get(b);
            return s.DownUntilSeen || HeldNow(s);
        }

        /// <summary>True while a tap of this button is still to be read by the game: down and unseen, or queued.
        /// A hold is not pending.</summary>
        public bool Pending(Btn b)
        {
            var s = Get(b);
            return s.DownUntilSeen || s.QueuedTaps > 0;
        }

        /// <summary>Key-item cycles the game hasn't been handed yet.</summary>
        public int PendingCycles { get { return cycles.Count; } }

        /// <summary>True while anything is held, a tap is down or waiting, or a key-item cycle waits.</summary>
        public bool AnyActive
        {
            get
            {
                if (cycles.Count > 0) return true;
                foreach (var s in states)
                    if (s.DownUntilSeen || s.QueuedTaps > 0 || HeldNow(s)) return true;
                return false;
            }
        }

        /// <summary>The shim's answer to one of the game's polls of this button.</summary>
        public void Observe(Btn b, bool answeredDown)
        {
            var s = Get(b);
            if (!answeredDown) return;
            s.LastSeenDown = tick;
            s.DownUntilSeen = false;
        }

        /// <summary>The value for the game's reads of action 47. The first read in a frame latches the next pending
        /// cycle (when its tick may start one); every read in that frame returns it, since the game reads the axis
        /// twice in one poll; later frames return 0 until the next cycle latches.</summary>
        public float KeyItemAxis(int frame)
        {
            if (frame != latchFrame)
            {
                latchFrame = frame;
                latchValue = 0;
                if (cycles.Count > 0 && tick >= lastLatchTick + UpTicks)
                {
                    latchValue = cycles.Dequeue();
                    lastLatchTick = tick;
                }
            }
            return latchValue;
        }

        /// <summary>Moves to a new fixed tick: ends holds that run out and starts a waiting tap where it may.</summary>
        public void Tick(long t)
        {
            tick = t;
            foreach (var s in states)
            {
                if (s.Held && t >= s.HoldUntil) s.Held = false;
                if (s.QueuedTaps > 0 && CanStart(s))
                {
                    s.QueuedTaps--;
                    s.DownUntilSeen = true;
                }
            }
        }

        bool CanStart(State s)
        {
            return !s.DownUntilSeen && !HeldNow(s) && tick >= s.LastSeenDown + UpTicks;
        }

        bool HeldNow(State s)
        {
            return s.Held && tick < s.HoldUntil;
        }

        static void Clear(State s)
        {
            s.Held = false;
            s.DownUntilSeen = false;
            s.QueuedTaps = 0;
        }

        State Get(Btn b)
        {
            Btns.Check(b);
            return states[(int)b];
        }
    }
}
