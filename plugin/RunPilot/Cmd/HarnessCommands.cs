using System.Collections;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>harness.mark and events.watch (PROTOCOL section 4).</summary>
    internal static class HarnessCommands
    {
        public static void Register()
        {
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "harness.mark",
                Summary = "emits harness.mark {name} and returns its {seq, frame, t}, an edge for checks; closes the open damage window and opens the next one under this name",
                Mutates = true,
                Needs = Needs.None,
                Args = new[] { new ArgSpec { Name = "name", Type = "string", Required = true } },
            }, args =>
            {
                string name = NameRule.Check("name", args.Str("name", required: true));
                return Mark(name);
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "events.watch",
                Summary = "sets the projectile prefabs and state types that raise projectile.spawned and state.entered; a list left out stays as it is",
                Mutates = true,
                Needs = Needs.None,
                Args = new[]
                {
                    new ArgSpec { Name = "projectiles", Type = "string[]", Required = false },
                    new ArgSpec { Name = "states", Type = "string[]", Required = false },
                },
            }, args =>
            {
                string[] projectiles = args.List("projectiles"), states = args.List("states");
                return WatchSets.Watch(projectiles, states);
            });
        }

        static IEnumerator Mark(string name)
        {
            Events.Emit("harness.mark", w => { w.Name("name"); w.Value(name); }, out long seq, out long frame, out double t);
            Edges.Cut(name, t);                // the windows end and begin at the mark's own t
            var w2 = new JsonWriter();
            w2.BeginObject();
            w2.Name("seq"); w2.Value(seq);
            w2.Name("frame"); w2.Value(frame);
            w2.Name("t"); w2.Value(t);
            w2.EndObject();
            yield return Json.Parse(w2.ToString());
        }
    }
}
