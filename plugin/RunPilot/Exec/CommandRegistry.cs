using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>A registered command: its metadata and the factory that starts it.</summary>
    public sealed class CommandEntry
    {
        public readonly CommandDescriptor Descriptor;

        /// <summary>Reads and checks every argument before it returns (on the request thread, so it must not touch
        /// Unity), then returns the enumerator the main thread runs.</summary>
        public readonly Func<ArgReader, IEnumerator> Factory;

        /// <summary>The job drives input: it ends cancelled once the lease it was called under is released or lapses.</summary>
        public readonly bool DrivesInput;

        public CommandEntry(CommandDescriptor descriptor, Func<ArgReader, IEnumerator> factory, bool drivesInput)
        {
            Descriptor = descriptor;
            Factory = factory;
            DrivesInput = drivesInput;
        }
    }

    /// <summary>The commands GET /v1/commands lists and POST /v1/call runs. Thread-safe.</summary>
    public static class CommandRegistry
    {
        static readonly object gate = new object();
        static readonly Dictionary<string, CommandEntry> byName = new Dictionary<string, CommandEntry>(StringComparer.Ordinal);
        static CommandEntry[] sorted = new CommandEntry[0];

        public static void Register(CommandDescriptor d, Func<ArgReader, IEnumerator> factory, bool drivesInput = false)
        {
            if (d == null) throw new ArgumentNullException(nameof(d));
            if (factory == null) throw new ArgumentNullException(nameof(factory));
            if (string.IsNullOrEmpty(d.Name)) throw new ArgumentException("a command needs a name", nameof(d));
            lock (gate)
            {
                if (byName.ContainsKey(d.Name)) throw new InvalidOperationException("command " + d.Name + " is already registered");
                byName[d.Name] = new CommandEntry(d, factory, drivesInput);
                sorted = byName.Values.OrderBy(e => e.Descriptor.Name, StringComparer.Ordinal).ToArray();
            }
        }

        public static CommandEntry Get(string name)
        {
            if (name == null) return null;
            lock (gate) return byName.TryGetValue(name, out var e) ? e : null;
        }

        /// <summary>Every command, by name.</summary>
        public static IReadOnlyList<CommandEntry> All()
        {
            lock (gate) return sorted;
        }
    }
}
