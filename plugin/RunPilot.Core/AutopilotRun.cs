using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>How an autopilot job ended, or None while it runs. Hopeless: it got nowhere any more (Standstill).</summary>
    public enum ApEnd { None, Done, Stopped, Cancelled, RunOver, Hopeless }

    /// <summary>What autopilot.start was asked for. With none of it the autopilot plays as it always has.</summary>
    public sealed class AutopilotOptions
    {
        /// <summary>The wire names of LootMode, in its order.</summary>
        public static readonly string[] LootModes = { "full", "near", "none" };

        /// <summary>Args it took and never used, so a caller could think they did something.</summary>
        static readonly string[] Gone = { "goals", "seed" };

        public UntilClock Until = new UntilClock(null, null, null);

        /// <summary>until as the caller wrote it, or null.</summary>
        JsonObject asked;

        public LootMode Loot;

        /// <summary>The time scale the round is played at, or null: it plays at the one the game has.</summary>
        public double? Speed;

        public string LootName { get { return LootModes[(int)Loot]; } }

        /// <summary>until (when there is one) and loot, as names in the object that is open: what autopilot.begin says.</summary>
        public void Write(JsonWriter w)
        {
            if (asked != null) { w.Name("until"); w.Value(asked); }
            w.Name("loot"); w.Value(LootName);
        }

        /// <summary>Reads autopilot.start's args. It runs on the request's thread, so it looks at nothing else.</summary>
        public static AutopilotOptions Parse(ArgReader args)
        {
            foreach (string name in Gone)
                if (args.All.Has(name))
                    throw ArgReader.Invalid(name, "left out", "the autopilot never used it; loot (full, near or none) says how much it collects");
            var o = new AutopilotOptions { asked = args.Obj("until") };
            o.Until = ParseUntil(o.asked);
            o.Loot = (LootMode)Array.IndexOf(LootModes, args.Enum("loot", LootModes, LootModes[0]));
            if (args.Raw("speed") != null) o.Speed = args.Num("speed", min: 1, max: RoundSpeed.Max);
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

    /// <summary>The two places the game has a time scale in.</summary>
    public interface IGameClock
    {
        /// <summary>The scale the game runs at; 0 is a pause.</summary>
        double Scale { get; set; }

        /// <summary>The scale the game's pause control saw as the last pause began, or NaN without such a control. It
        /// sets that one again when the pause ends, and also, however long after, when the run is left. The next run in
        /// the same game starts at it.</summary>
        double AfterPause { get; set; }
    }

    /// <summary>How a round that was asked to run faster ends: 1 goes back wherever the game still has the round's own
    /// speed, so that nothing brings it back later. A paused or held game stays paused, and a scale somebody chose
    /// meanwhile stays theirs.</summary>
    public static class RoundSpeed
    {
        /// <summary>At 60 frames a second, 3 is 50 ms of game in a frame. A recorded round cleared both stages at 83 ms.</summary>
        public const double Max = 3;

        /// <summary>The round that was asked to run at speed is over.</summary>
        public static void Over(double speed, IGameClock clock)
        {
            if (speed == 1) return;
            if (Same(clock.AfterPause, speed)) clock.AfterPause = 1;
            if (Same(clock.Scale, speed)) clock.Scale = 1;
        }

        /// <summary>The game keeps the scale as a float.</summary>
        static bool Same(double a, double b) { return Math.Abs(a - b) < 0.0001; }
    }

    /// <summary>Whether an autopilot round still gets anywhere. Three recorded rounds didn't and ran on to the job's
    /// limit of 1,700 s: a key pressed elsewhere had paused the game, the teleporter didn't take it along, or it
    /// went after chests it couldn't get for 20 minutes.
    ///
    /// A step forward is a chest, an item, a level, anything the teleporter or its boss does, a charge that grows,
    /// or a way to the teleporter that is shorter than ever on this stage. A kill is none: monsters come for ever,
    /// and the level they bring counts. Nor is a shorter way to a chest: every new one starts with a long way.
    ///
    /// It lives on events alone, so a recorded round can be played through it.</summary>
    public sealed class Standstill
    {
        /// <summary>Real seconds in one pause. Game time stands still in it, so no other clock would end it.</summary>
        public const double PausedS = 60;

        /// <summary>Game seconds without a step forward. In the 134 recorded runs that finished the longest such stretch
        /// is 222 s: a walk to the teleporter with 27 kills on the way, at 12 frames a second.</summary>
        public const double StillS = 300;

        /// <summary>Game seconds on a stage without its teleporter started: chests and levels alone don't end a stage.
        /// The slowest run that finished needed 687 s, when loot had no budget yet.</summary>
        public const double StageS = 900;

        /// <summary>How much shorter a way has to be, and how much a charge has to grow, to count.</summary>
        const double NearerM = 10, ChargeStep = 0.01;

        readonly bool timed;
        double movedAt, stageAt, pausedAt = double.NaN, nearest = double.NaN, charge;
        bool started;

        /// <summary>timed: the round ends by itself after a number of seconds (until: {seconds}). It may be meant to
        /// stand still, so only a pause ends it early.</summary>
        public Standstill(double now, bool timed = false)
        {
            movedAt = stageAt = now;
            this.timed = timed;
        }

        /// <summary>Every event of the round, at the game time it was seen.</summary>
        public void Note(string kind, JsonValue data, double now)
        {
            var o = data as JsonObject;
            switch (kind)
            {
                case "stage.start":
                    stageAt = now;
                    nearest = double.NaN;
                    charge = 0;
                    started = false;
                    break;
                case "teleporter.state":
                    started = true;
                    break;
                case "boss.start":
                case "boss.defeated":
                case "stage.complete":
                case "player.levelup":
                    break;
                case "purchase":
                case "item.pickup":
                    if (o == null || !o.Bool("player")) return;
                    break;
                case "autopilot.where":
                    if (o == null) return;
                    bool nearer = Nearer(o), charged = Charged(o);      // each keeps its own mark
                    if (!nearer && !charged) return;
                    break;
                default:
                    return;
            }
            movedAt = now;
        }

        /// <summary>The first way on a stage is only the mark the next ones are held against.</summary>
        bool Nearer(JsonObject where)
        {
            string goal = where.Str("goal");
            if (goal != "GoToTeleporter" && goal != "StartTeleporter" && goal != "Leave" || !(where["pathLeft"] is JsonNumber left)) return false;
            bool first = double.IsNaN(nearest);
            if (!first && left.Value > nearest - NearerM) return false;
            nearest = left.Value;
            return !first;
        }

        bool Charged(JsonObject where)
        {
            if (!(where["charge"] is JsonNumber now)) return false;
            started = true;
            if (now.Value < charge + ChargeStep) return false;
            charge = now.Value;
            return true;
        }

        /// <summary>Why the round is hopeless, or null while it isn't. now: game seconds; real: real seconds; paused:
        /// the game stands still and the harness didn't ask for it.</summary>
        public string Why(double now, double real, bool paused)
        {
            if (!paused) pausedAt = double.NaN;
            else if (double.IsNaN(pausedAt)) pausedAt = real;
            if (real - pausedAt >= PausedS) return "the game has been paused for " + PausedS + " s, and not by the harness";
            if (timed) return null;
            if (now - movedAt >= StillS)
                return "nothing moved forward for " + StillS + " game seconds: no chest, item, level, boss or charge, and no shorter way to the teleporter";
            return !started && now - stageAt >= StageS ? "the teleporter isn't started after " + StageS + " game seconds on this stage" : null;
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

        /// <summary>The time scale it began at.</summary>
        public double Speed = 1;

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

        /// <summary>Game seconds on one stage, by goal.</summary>
        sealed class StageTime
        {
            public readonly int Stage;
            public readonly double[] Goals = new double[Enum.GetValues(typeof(Goal)).Length];

            public StageTime(int stage) { Stage = stage; }
        }

        readonly List<StageTime> stages = new List<StageTime>();
        double bookedTo;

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

        /// <summary>The stage it plays from now on.</summary>
        public void OnStage(int stage, double now)
        {
            Book(now);
            if (stages.Count == 0 || stages[stages.Count - 1].Stage != stage) stages.Add(new StageTime(stage));
        }

        /// <summary>Puts the time since the last booking under the stage and the goal it has had since then.</summary>
        void Book(double now)
        {
            if (stages.Count > 0) stages[stages.Count - 1].Goals[(int)Goal] += now - bookedTo;
            bookedTo = now;
        }

        /// <summary>Where its game seconds went: [{stage, seconds, goals: {goal: seconds}}], the longest goal first. A
        /// stage it only just reached (until: {stage}) isn't one it played.</summary>
        public JsonArray Stages(double now)
        {
            Book(now);
            var all = new JsonArray();
            foreach (var s in stages.Where(x => Math.Round(x.Goals.Sum(), 1) > 0))
            {
                var goals = new JsonObject();
                foreach (int g in Enumerable.Range(0, s.Goals.Length).Where(i => Math.Round(s.Goals[i], 1) > 0).OrderByDescending(i => s.Goals[i]))
                    goals[((Goal)g).ToString()] = new JsonNumber(Math.Round(s.Goals[g], 1));
                var o = new JsonObject();
                o["stage"] = new JsonNumber(s.Stage);
                o["seconds"] = new JsonNumber(Math.Round(s.Goals.Sum(), 1));
                o["goals"] = goals;
                all.Add(o);
            }
            return all;
        }

        /// <summary>True when the goal changed, which is when autopilot.goal is emitted.</summary>
        public bool SetGoal(Goal goal, double now)
        {
            if (goal == Goal) return false;
            Book(now);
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
            return data is JsonObject o && o.Bool("player") &&
                (o.Str("object") == "MultiShopTerminal" || (o.Str("object") ?? "").IndexOf("Chest", StringComparison.OrdinalIgnoreCase) >= 0);
        }

        static bool EnemyDeath(JsonValue data)
        {
            if (!(data is JsonObject o) || o.Bool("player")) return false;
            string team = o.Str("team");
            return team == "Monster" || team == "Lunar" || team == "Void";
        }

        /// <summary>Every frame and for every event, then with the event's data. Losing the input owner (a person or a
        /// lapsed lease took it) cancels; then a stop request; then the until clock; then the run being over.</summary>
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
