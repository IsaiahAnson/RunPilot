using System;
using System.Collections;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>autopilot.start, autopilot.stop and autopilot.status (PROTOCOL section 4).</summary>
    internal static class AutopilotCommands
    {
        public static void Register()
        {
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "autopilot.start",
                Summary = "plays the run by itself until a stage number, a number of game seconds or an event kind: fights, picks up, buys chests, starts the teleporter, holds its zone and leaves. A job; it ends cancelled when its lease or the input is taken",
                Mutates = true,
                Needs = Needs.Body,
                Args = new[] { A("until", "object"), A("loot", "string", AutopilotOptions.LootModes), A("speed", "number") },
            }, args =>
            {
                var options = AutopilotOptions.Parse(args);
                if (AutopilotRun.Current != null)
                    throw new ApiException(ErrorKind.Conflict, "the autopilot is already running; stop it first (autopilot.stop)");
                return options.Speed is double speed ? AtSpeed(speed, Autopilot.Start(options)) : Autopilot.Start(options);
            }, drivesInput: true);

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "autopilot.stop",
                Summary = "asks the running autopilot to end; its job then finishes with the summary",
                Mutates = true,
                Needs = Needs.None,
                Args = new ArgSpec[0],
            }, args =>
            {
                args.Done();
                return Stop();
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "autopilot.status",
                Summary = "whether the autopilot runs, its goal and counters, or the last run's summary",
                Mutates = false,
                Needs = Needs.None,
                Args = new ArgSpec[0],
            }, args =>
            {
                args.Done();
                return Status();
            });
        }

        /// <summary>The round at its speed. Setting the time scale is a setup command's business, so it sits here: the
        /// autopilot itself only presses buttons.</summary>
        static IEnumerator AtSpeed(double speed, IEnumerator round)
        {
            if (Time.timeScale == 0f)
                throw new ApiException(ErrorKind.Conflict, "the game is paused, and a round with a speed would start the clock; resume it first (time.scale 1)");
            var clock = new GameClock();        // first, because a speed that can't be taken back isn't set
            clock.Scale = speed;
            try { while (round.MoveNext()) yield return round.Current; }
            finally
            {
                (round as IDisposable)?.Dispose();
                RoundSpeed.Over(speed, clock);
            }
        }

        static IEnumerator Stop()
        {
            bool was = AutopilotRun.RequestStop();
            var o = Autopilot.Status();
            o["stopping"] = was ? JsonBool.True : JsonBool.False;
            yield return o;
        }

        static IEnumerator Status()
        {
            yield return Autopilot.Status();
        }

        static ArgSpec A(string name, string type, string[] choices = null)
        {
            return new ArgSpec { Name = name, Type = type, Enum = choices };
        }
    }
}
