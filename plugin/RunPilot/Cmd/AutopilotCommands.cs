using System.Collections;
using RunPilot.Core;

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
                Args = new[] { A("until", "object"), A("goals", "string[]"), A("seed", "number") },
            }, args =>
            {
                var until = args.Obj("until");
                double? seconds = null;
                int? stage = null;
                string ev = null;
                if (until != null)
                {
                    var u = new ArgReader(until, "autopilot.start until");
                    if (u.Raw("seconds") != null) seconds = u.Num("seconds", min: 1, max: 7200);
                    if (u.Raw("stage") != null) stage = (int)u.Int("stage", min: 1, max: 99);
                    ev = u.Str("event");
                    u.Done();
                }
                // goals and seed are accepted for the protocol's sake; v0.2 plays every goal and draws no random picks.
                args.List("goals");
                if (args.Raw("seed") != null) args.Int("seed");
                args.Done();
                if (AutopilotRun.Current != null)
                    throw new ApiException(ErrorKind.Conflict, "the autopilot is already running; stop it first (autopilot.stop)");
                return Autopilot.Start(new UntilClock(seconds, stage, ev));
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

        static ArgSpec A(string name, string type, bool required = false)
        {
            return new ArgSpec { Name = name, Type = type, Required = required };
        }
    }
}
