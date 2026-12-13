using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>RoR2BepInExPack goes through the members of every type twice while the game starts: for attributes, and for
    /// console variables. It asks each type for what it inherits too, so a member of a base type comes back once for every
    /// type below it. That is most of the time the two take, and they find the same without it. The flags they ask with are
    /// a number in the middle of the pack's code: it is changed only where it is handed to a call on a type, and only in
    /// a method that asks as it did when this was tried.</summary>
    public static class OwnMembers
    {
        /// <summary>BindingFlags: instance, static, public and non-public; and the same, only what the type itself declares.</summary>
        public const int All = 60, Own = 62;

        /// <summary>What each of the two methods asks a type for with All, in order.</summary>
        public const string AttributeScan = "GetMembers", ConVarScan = "GetFields, GetMethods";

        /// <summary>The steps of a method that put All down for a call on a type, each with the name of that call.</summary>
        /// <param name="all">Whether a step puts the number All down.</param>
        /// <param name="call">The name of the method of System.Type a step calls, or null.</param>
        public static List<KeyValuePair<T, string>> Asks<T>(IEnumerable<T> code, Func<T, bool> all, Func<T, string> call)
        {
            var steps = code.ToList();
            return steps.Zip(steps.Skip(1), (step, next) => new KeyValuePair<T, string>(step, all(step) ? call(next) : null))
                .Where(ask => ask.Value != null).ToList();
        }

        /// <summary>Null when a method asks as expected, otherwise how it does ask.</summary>
        public static string Wrong<T>(List<KeyValuePair<T, string>> asks, string expected)
        {
            string found = string.Join(", ", asks.Select(ask => ask.Value));
            return found == expected ? null : "asks a type for everything with " + (found == "" ? "nothing" : found) + ", not " + expected;
        }
    }
}
