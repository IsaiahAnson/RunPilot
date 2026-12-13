using System;
using System.Collections;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The commands that show what a mod did (PROTOCOL section 4): combat.read.</summary>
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
        }

        /// <summary>A command that answers in the frame it starts.</summary>
        static IEnumerator Once(Func<JsonValue> answer)
        {
            yield return answer();
        }
    }
}
