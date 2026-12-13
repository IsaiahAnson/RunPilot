using System;

namespace RunPilot.Core
{
    /// <summary>How an autopilot job ended, or None while it runs.</summary>
    public enum ApEnd { None, Done, Stopped, Cancelled, RunOver }

    /// <summary>What autopilot.start was asked for. With none of it the autopilot plays as it always has.</summary>
    public sealed class AutopilotOptions
    {
        /// <summary>The wire names of LootMode, in its order.</summary>
        public static readonly string[] LootModes = { "full", "near", "none" };

        /// <summary>Args it took and never used, so a caller could think they did something.</summary>
        static readonly string[] Gone = { "goals", "seed" };

        public UntilClock Until = new UntilClock(null, null, null);
        public LootMode Loot;

        public string LootName { get { return LootModes[(int)Loot]; } }

        /// <summary>Reads autopilot.start's args. It runs on the request's thread, so it looks at nothing else.</summary>
        public static AutopilotOptions Parse(ArgReader args)
        {
            foreach (string name in Gone)
                if (args.All.Has(name))
                    throw ArgReader.Invalid(name, "left out", "the autopilot never used it; loot (full, near or none) says how much it collects");
            var o = new AutopilotOptions { Until = ParseUntil(args.Obj("until")) };
            o.Loot = (LootMode)Array.IndexOf(LootModes, args.Enum("loot", LootModes, LootModes[0]));
            args.Done();
            return o;
        }

        static UntilClock ParseUntil(JsonObject until)
        {
            if (until == null) return new UntilClock(null, null, null);
            var u = new ArgReader(until, "autopilot.start until");
            double? seconds = u.Raw("seconds") != null ? u.Num("seconds", min: 1, max: 7200) : (double?)null;
            int? stage = u.Raw("stage") != null ? (int)u.Int("stage", min: 1, max: 99) : (int?)null;
            string ev = u.Str("event");
            var match = u.Obj("match");
            u.Done();
            if (match != null && ev == null) throw ArgReader.Invalid("match", "given with an event", "match compares the fields of the event until waits for");
            return new UntilClock(seconds, stage, ev, match);
        }
    }

    /// <summary>The one autopilot run: its goal, counters and when it ends. One at a time; a second start is a
    /// Conflict. The plugin's loop drives it every frame.</summary>
    public sealed class AutopilotRun
    {
        static readonly object gate = new object();
        static AutopilotRun current;

        readonly UntilClock until;
        bool stop;

        public AutopilotOptions Options { get; private set; }

        public Goal Goal { get; private set; }

        /// <summary>The game time the goal was last changed at.</summary>
        public double Since { get; private set; }

        public double Began { get; private set; }
        public int GoalChanges { get; private set; }
        public int Kills { get; private set; }
        public int Items { get; private set; }
        public int Purchases { get; private set; }
        /// <summary>Chests the player opened on this stage.</summary>
        public int StageChests { get; private set; }
        public int Stucks;

        AutopilotRun(AutopilotOptions options, double now)
        {
            Options = options;
            until = options.Until;
            Began = Since = now;
        }

        public static AutopilotRun Current { get { lock (gate) return current; } }

        /// <summary>A run with nothing but an end.</summary>
        public static AutopilotRun Begin(UntilClock until, double now) { return Begin(new AutopilotOptions { Until = until }, now); }

        public static AutopilotRun Begin(AutopilotOptions options, double now)
        {
            lock (gate)
            {
                if (current != null) throw new ApiException(ErrorKind.Conflict, "the autopilot is already running; stop it first (autopilot.stop)");
                current = new AutopilotRun(options, now);
                return current;
            }
        }

        /// <summary>Asks the running autopilot to end. False when none runs.</summary>
        public static bool RequestStop()
        {
            lock (gate)
            {
                if (current == null) return false;
                current.stop = true;
                return true;
            }
        }

        /// <summary>For tests: no run.</summary>
        public static void Reset() { lock (gate) current = null; }

        public void End() { lock (gate) if (current == this) current = null; }

        /// <summary>True when the goal changed, which is when autopilot.goal is emitted.</summary>
        public bool SetGoal(Goal goal, double now)
        {
            if (goal == Goal) return false;
            Goal = goal;
            Since = now;
            GoalChanges++;
            return true;
        }

        /// <summary>Counts an event the run saw: purchases, pickups and kills. A kill is the death of an enemy
        /// (team Monster, Lunar or Void), not of the player, an ally, a drone or a neutral thing.</summary>
        public void Count(string kind, JsonValue data)
        {
            if (kind == "purchase") { Purchases++; if (OwnChest(data)) StageChests++; }
            else if (kind == "stage.start") StageChests = 0;
            else if (kind == "item.pickup") Items++;
            else if (kind == "character.death" && EnemyDeath(data)) Kills++;
        }

        static bool OwnChest(JsonValue data)
        {
            return data is JsonObject o && o.Bool("player") && (o.Str("object") ?? "").IndexOf("Chest", StringComparison.OrdinalIgnoreCase) >= 0;
        }

        static bool EnemyDeath(JsonValue data)
        {
            if (!(data is JsonObject o) || o.Bool("player")) return false;
            string team = o.Str("team");
            return team == "Monster" || team == "Lunar" || team == "Void";
        }

        /// <summary>Every frame and for every event, then with the event's data. Losing the input owner (a person or a lapsed lease took it) cancels; then a stop
        /// request; then the until clock; then the run being over.</summary>
        public ApEnd Check(bool ownerIsAutopilot, double gameTime, int stage, string lastEvent, JsonValue data = null)
        {
            if (!ownerIsAutopilot) return ApEnd.Cancelled;
            bool stopping;
            lock (gate) stopping = stop;
            if (stopping) return ApEnd.Stopped;
            if (until.Done(gameTime, stage, lastEvent, data)) return ApEnd.Done;
            // The run ended under it (the player died for good, or the run was closed): nothing left to play.
            return lastEvent == "run.gameover" || lastEvent == "run.end" ? ApEnd.RunOver : ApEnd.None;
        }
    }
}
