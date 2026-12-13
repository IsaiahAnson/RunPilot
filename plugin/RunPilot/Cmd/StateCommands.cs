using System.Collections;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>state.get, state.sample and state.wait (PROTOCOL sections 4 and 8).</summary>
    internal static class StateCommands
    {
        public static void Register()
        {
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "state.get",
                Summary = "a snapshot of the game: meta, scene, run, director, player, teleporter, holdouts, enemies, allies, interactables, pickups, objectives, chat, perf, logs (brief under 2 KB, full under 12 KB)",
                Mutates = false,
                Needs = Needs.None,
                Args = new[]
                {
                    new ArgSpec { Name = "sections", Type = "string[]", Required = false },
                    new ArgSpec { Name = "detail", Type = "string", Required = false },
                },
            }, args =>
            {
                string[] sections = Snapshot.Check(args.List("sections"));
                string detail = args.Str("detail", def: "brief");
                if (detail != "brief" && detail != "full")
                    throw new ApiException(ErrorKind.InvalidRequest, "arg 'detail' must be brief or full", data: Arg("detail"));
                return Get(sections, detail == "full");
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "state.sample",
                Summary = "samples fields of player, enemies, allies, body names or spawn groups every everyS seconds for forS seconds; one series per entity, also written to trace.jsonl",
                Mutates = false,
                Needs = Needs.Run,
                Args = new[]
                {
                    new ArgSpec { Name = "targets", Type = "string[]", Required = true },
                    new ArgSpec { Name = "fields", Type = "string[]", Required = true },
                    new ArgSpec { Name = "everyS", Type = "number", Required = true },
                    new ArgSpec { Name = "forS", Type = "number", Required = true },
                    new ArgSpec { Name = "as", Type = "string", Required = false },
                },
            }, args =>
            {
                var spec = SampleSpec.Parse(args.List("targets", required: true), args.List("fields", required: true),
                    args.Num("everyS", required: true), args.Num("forS", required: true), args.Str("as"));
                return Sampler.Sample(spec);
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "state.wait",
                Summary = "waits until conditions hold for the player, enemies, allies, a spawn group or a body name, such as {riding: true, still: true, for_s: 0.5}; says what was missing when it times out",
                Mutates = false,
                Needs = Needs.Run,
                Args = UntilSpec.Args,
            }, args => Conditions.Command(UntilSpec.Parse(args.TakeAll())));
        }

        static IEnumerator Get(string[] sections, bool full)
        {
            yield return Snapshot.Build(sections, full);
        }

        static JsonObject Arg(string name)
        {
            var d = new JsonObject();
            d["arg"] = new JsonString(name);
            return d;
        }
    }
}
