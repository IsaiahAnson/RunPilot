using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Threading;
using HarmonyLib;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The console_filter layer: a prefix on the private Console.RunCmd(ConsoleInternalCommandArgs) that
    /// lets a command run only when ConsoleRules allows it. exec, delay and DebugToolkit macros re-submit each line
    /// through RunCmd, so the filter sees every inner command too.</summary>
    public static class ConsoleFilter
    {
        static FieldInfo catalogField, actionField;
        static MethodInfo findConVar;
        static ISet<string> modAllow;

        public static string Apply(Harmony h, SessionFile s)
        {
            // Bound with the explicit parameter type: an obsolete overload has the same name.
            var runCmd = Bind.Method(PluginRows.RunCmd);
            catalogField = Bind.Field(PluginRows.ConCommandCatalog);
            actionField = Bind.Field(PluginRows.ConCommandAction);
            findConVar = (MethodInfo)Bind.Method(PluginRows.FindConVar);
            Bind.Field(PluginRows.ArgsCommandName);
            Bind.Field(PluginRows.ArgsArgs);

            var allow = new HashSet<string>(ConsoleRules.DebugToolkitAllow, StringComparer.OrdinalIgnoreCase);
            if (s.ConsoleAllow != null)
                foreach (var name in s.ConsoleAllow)
                    if (!string.IsNullOrEmpty(name)) allow.Add(name);
            modAllow = allow;

            h.Patch(runCmd, prefix: new HarmonyMethod(typeof(ConsoleFilter), nameof(Prefix)) { priority = Priority.First });
            return ConsoleRules.VanillaAllow.Length + " vanilla names allowed, " + ConsoleRules.VanillaDeny.Length
                + " denied; " + allow.Count + " mod commands allow-listed";
        }

        static bool Prefix(object __instance, RoR2.ConsoleInternalCommandArgs __0)
        {
            string name = __0.commandName;
            try
            {
                if (!Classify(__instance, name, out bool isConVar, out string assembly)) return true;   // unknown: the game only logs it
                var (allow, why) = ConsoleRules.Decide(name, isConVar, assembly, __0.args, modAllow);
                if (allow) return true;
                Blocked(name, why);
                return false;
            }
            catch (Exception e)
            {
                Blocked(name, "filter error: " + e.GetType().Name);
                return false;
            }
        }

        /// <summary>Finds the name the way RunCmd does: the command catalog first, else a ConVar. The declaring
        /// assembly is the command delegate's, or the ConVar type's, so a mod ConVar built from a RoR2 ConVar class
        /// counts as vanilla. False when the name is neither.</summary>
        static bool Classify(object console, string name, out bool isConVar, out string assembly)
        {
            isConVar = false;
            assembly = null;
            if (name == null) return false;
            var catalog = (IDictionary)catalogField.GetValue(console);
            object entry = catalog != null && catalog.Contains(name) ? catalog[name] : null;
            if (entry != null)
            {
                var action = actionField.GetValue(entry) as Delegate;
                assembly = action?.Method?.DeclaringType?.Assembly.GetName().Name;
                return true;
            }
            object convar = findConVar.Invoke(console, new object[] { name });
            if (convar == null) return false;
            isConVar = true;
            assembly = convar.GetType().Assembly.GetName().Name;
            return true;
        }

        static long blockedCount;
        static string lastBlocked;

        /// <summary>How many commands the filter has blocked; console.run compares it around its SubmitCmd.</summary>
        public static long BlockedCount { get { return Interlocked.Read(ref blockedCount); } }

        /// <summary>"command (why)" of the latest block.</summary>
        public static string LastBlocked { get { return Volatile.Read(ref lastBlocked); } }

        static void Blocked(string name, string why)
        {
            string command = name ?? "";
            Volatile.Write(ref lastBlocked, command + " (" + why + ")");
            Interlocked.Increment(ref blockedCount);
            RunPilotState.Log?.LogWarning("RunPilot: console command blocked: " + command + " (" + why + ")");
            Events.Emit("harness.console_blocked", w =>
            {
                w.Name("command"); w.Value(command);
                w.Name("why"); w.Value(why);
            });
        }
    }
}
