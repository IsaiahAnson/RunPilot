using System;
using System.Collections;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The commands that show what a mod did (PROTOCOL section 4): combat.read, calls.watch, calls.read and
    /// state.peek.</summary>
    internal static class SightCommands
    {
        public static void Register()
        {
            Edges.Install();
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "combat.read",
                Summary = "who hit whom with what: the open damage window so far and the closed ones still in memory, with each row's hits, damage, crit, dot, proc coefficients and kills",
                Mutates = false,
                Needs = Needs.None,
                Args = new ArgSpec[0],
            }, args => Once(CombatLog.Read));

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "calls.watch",
                Summary = "counts the calls of up to 16 methods of the game or a mod, each {as, type, method, params?}, and with the preset sounds every sound the game asks for; the set is replaced whole, and an empty list clears it; what can't be counted is listed in failed with the reason",
                Mutates = true,
                Needs = Needs.None,
                Args = new[]
                {
                    new ArgSpec { Name = "methods", Type = "object[]", Required = false },
                    new ArgSpec { Name = "presets", Type = "string[]", Required = false },
                },
            }, args =>
            {
                var spec = CallSpec.Parse(args.Arr("methods"), args.List("presets"));
                return Once(() => CallWatch.Watch(spec));
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "calls.read",
                Summary = "what calls.watch counted: each name's calls with the first and the last time, in the open window so far and in the closed ones still in memory, and why nothing is counted when it's off",
                Mutates = false,
                Needs = Needs.None,
                Args = new ArgSpec[0],
            }, args => Once(CallWatch.Read));

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "state.peek",
                Summary = "reads one field, public or private: of is player, enemies, allies, a spawn group, a body name or a type's full name, path names components and fields, such as EntityStateMachine[Body].state, or starts at a static field of the type; it runs no property, method or static constructor, and says why when there is no value",
                Mutates = false,
                Needs = Needs.None,
                Args = new[]
                {
                    new ArgSpec { Name = "of", Type = "string", Required = true },
                    new ArgSpec { Name = "path", Type = "string", Required = true },
                },
            }, args =>
            {
                string of = args.Str("of", required: true);
                var path = PeekPath.Parse(args.Str("path", required: true));
                return Once(() => Peek.Read(of, path));
            });
        }

        /// <summary>A command that answers in the frame it starts.</summary>
        static IEnumerator Once(Func<JsonValue> answer)
        {
            yield return answer();
        }
    }
}
