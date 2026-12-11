namespace RunPilot.Core
{
    /// <summary>How an autopilot job ended, or None while it runs.</summary>
    public enum ApEnd { None, Done, Stopped, Cancelled, RunOver }

    /// <summary>The one autopilot run: its goal, counters and when it ends. One at a time; a second start is a
    /// Conflict. The plugin's loop drives it every frame.</summary>
    public sealed class AutopilotRun
    {
        static readonly object gate = new object();
        static AutopilotRun current;

        readonly UntilClock until;
        bool stop;

        public Goal Goal { get; private set; }

        /// <summary>The game time the goal was last changed at.</summary>
        public double Since { get; private set; }

        public double Began { get; private set; }
        public int GoalChanges { get; private set; }
        public int Kills { get; private set; }
        public int Items { get; private set; }
        public int Purchases { get; private set; }
        public int Stucks;

        AutopilotRun(UntilClock until, double now)
        {
            this.until = until;
            Began = Since = now;
        }

        public static AutopilotRun Current { get { lock (gate) return current; } }

        public static AutopilotRun Begin(UntilClock until, double now)
        {
            lock (gate)
            {
                if (current != null) throw new ApiException(ErrorKind.Conflict, "the autopilot is already running; stop it first (autopilot.stop)");
                current = new AutopilotRun(until, now);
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
            if (kind == "purchase") Purchases++;
            else if (kind == "item.pickup") Items++;
            else if (kind == "character.death" && EnemyDeath(data)) Kills++;
        }

        static bool EnemyDeath(JsonValue data)
        {
            if (!(data is JsonObject o) || o.Bool("player")) return false;
            string team = o.Str("team");
            return team == "Monster" || team == "Lunar" || team == "Void";
        }

        /// <summary>Every frame. Losing the input owner (a person or a lapsed lease took it) cancels; then a stop
        /// request; then the until clock; then the run being over.</summary>
        public ApEnd Check(bool ownerIsAutopilot, double gameTime, int stage, string lastEvent)
        {
            if (!ownerIsAutopilot) return ApEnd.Cancelled;
            bool stopping;
            lock (gate) stopping = stop;
            if (stopping) return ApEnd.Stopped;
            if (until.Done(gameTime, stage, lastEvent)) return ApEnd.Done;
            // The run ended under it (the player died for good, or the run was closed): nothing left to play.
            return lastEvent == "run.gameover" || lastEvent == "run.end" ? ApEnd.RunOver : ApEnd.None;
        }
    }
}
