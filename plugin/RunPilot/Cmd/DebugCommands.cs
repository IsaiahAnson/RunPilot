using System.Collections;
using System.Threading;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>The lab self-test's commands, registered only when the session sets selftest: debug.hang blocks the
    /// main thread to prove /v1/quit and the orphan exit work during a hang, and debug.app_quit proves the
    /// wantsToQuit handler turns Application.Quit into LabExit "quit-intercepted".</summary>
    internal static class DebugCommands
    {
        public static void Register()
        {
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "debug.hang",
                Summary = "lab self-test only: blocks the main thread for s seconds",
                Mutates = true,
                Needs = Needs.None,
                Args = new[] { new ArgSpec { Name = "s", Type = "number", Required = true } },
            }, args =>
            {
                double s = args.Num("s", required: true, min: 1, max: 120);
                return Hang(s);
            });

            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "debug.app_quit",
                Summary = "lab self-test only: calls Application.Quit, which the game must turn into a lab exit",
                Mutates = true,
                Needs = Needs.None,
                Args = new ArgSpec[0],
            }, args => AppQuit());
        }

        static IEnumerator Hang(double s)
        {
            Thread.Sleep((int)(s * 1000));
            yield return new JsonObject();
        }

        static IEnumerator AppQuit()
        {
            Application.Quit();   // the only Application.Quit in RunPilot; wantsToQuit answers false and runs LabExit
            yield return new JsonObject();
        }
    }
}
