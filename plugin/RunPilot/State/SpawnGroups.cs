using System;
using System.Collections.Generic;
using System.Linq;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Named groups of spawned masters (spawn's as, Task 19), for state.sample targets and look.at. Main
    /// thread only. A new run clears them.</summary>
    internal static class SpawnGroups
    {
        static readonly Dictionary<string, List<CharacterMaster>> groups = new Dictionary<string, List<CharacterMaster>>(StringComparer.Ordinal);

        public static IEnumerable<string> Names { get { return groups.Keys; } }

        public static void Add(string name, IEnumerable<CharacterMaster> masters)
        {
            NameRule.Check("as", name);
            if (!groups.TryGetValue(name, out var list)) groups[name] = list = new List<CharacterMaster>();
            foreach (var m in masters ?? Enumerable.Empty<CharacterMaster>())
                if (m != null && !list.Contains(m)) list.Add(m);
        }

        public static bool Has(string name)
        {
            return name != null && groups.ContainsKey(name);
        }

        /// <summary>The group's masters that still exist, in the order they were added; empty for an unknown name.</summary>
        public static IReadOnlyList<CharacterMaster> Members(string name)
        {
            if (name == null || !groups.TryGetValue(name, out var list)) return new CharacterMaster[0];
            return list.Where(m => m != null).ToArray();
        }

        /// <summary>The mean position of the living members' bodies, or null when none is alive.</summary>
        public static Vector3? Center(string name)
        {
            Vector3 sum = Vector3.zero;
            int n = 0;
            foreach (var m in Members(name))
            {
                var body = m.GetBody();
                if (body == null || body.healthComponent == null || !body.healthComponent.alive) continue;
                sum += body.corePosition;
                n++;
            }
            return n == 0 ? (Vector3?)null : sum / n;
        }

        public static void Clear()
        {
            groups.Clear();
        }
    }
}
