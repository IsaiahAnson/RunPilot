using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;

namespace RunPilot.Core.Tests
{
    /// <summary>Runs the suites "core", "members" and "guard"; --only picks one, otherwise all run. A build without the
    /// game knows "core" only, so that a suite it can't run is refused and never passes with no rows.
    /// Exits 1 if any row failed.</summary>
    public static class Program
    {
#if NO_GAME
        static readonly string[] Suites = { "core" };
#else
        static readonly string[] Suites = { "core", "members", "guard" };
#endif

        public static int Main(string[] args)
        {
            string only = null;
            for (int i = 0; i < args.Length; i++)
            {
                if (args[i] == "--only" && i + 1 < args.Length) only = args[++i];
#if !NO_GAME
                else if (args[i] == "--verify-manifest" && i + 2 < args.Length)
                {
                    string manifestPath = args[++i];
                    string managedDir = args[++i];
                    string bepCore = i + 1 < args.Length && !args[i + 1].StartsWith("--") ? args[++i] : null;
                    int errs = T.RunSuite("manifest", new[]
                    {
                        new KeyValuePair<string, Action>("GuardManifestVerify", () =>
                            GuardTests.VerifyManifestAgainstInstall(manifestPath, managedDir, bepCore))
                    });
                    return errs > 0 ? 1 : 0;
                }
#endif
                else { Console.WriteLine("unknown argument: " + args[i]); return 1; }
            }
            if (only != null && !Suites.Contains(only))
            {
                Console.WriteLine("unknown suite: " + only + " (known: " + string.Join(", ", Suites) + ")");
                return 1;
            }

            int failed = 0;
            foreach (var suite in Suites)
                if (only == null || only == suite) failed += T.RunSuite(suite, Parts(suite));
            return failed > 0 ? 1 : 0;
        }

        /// <summary>Every [Suite(name)] class's Run(), in class-name order.</summary>
        static IEnumerable<KeyValuePair<string, Action>> Parts(string suite)
        {
            return typeof(Program).Assembly.GetTypes()
                .Where(t => t.GetCustomAttribute<SuiteAttribute>()?.Name == suite)
                .OrderBy(t => t.Name, StringComparer.Ordinal)
                .Select(t => new KeyValuePair<string, Action>(t.Name,
                    (Action)Delegate.CreateDelegate(typeof(Action), t.GetMethod("Run", BindingFlags.Public | BindingFlags.Static))));
        }
    }

    [Suite("core")]
    public static class CoreInfoTests
    {
        public static void Run()
        {
            T.Equal("core_version", "0.2.0", CoreInfo.Version);
            T.Equal("core_protocol", 1, CoreInfo.Protocol);
        }
    }
}
