using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using EntityStates;
using HarmonyLib;
using RoR2;
using RoR2.Projectile;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>events.watch (PROTOCOL section 5): the projectile prefabs and entity states a caller watches, and the
    /// two postfixes that report them as projectile.spawned and state.entered. With nothing watched and no autopilot
    /// running each postfix returns after a read or two and allocates nothing. The sets change only on the main thread,
    /// where the postfixes run, and are swapped whole.</summary>
    internal static class WatchSets
    {
        sealed class ProjectileSet
        {
            public static readonly ProjectileSet Empty = new ProjectileSet(new bool[0], new string[0]);
            public readonly bool[] On;
            public readonly string[] Names;

            public ProjectileSet(bool[] on, string[] names)
            {
                On = on;
                Names = names;
            }
        }

        static volatile bool anyProjectile, anyState;
        static ProjectileSet projectiles = ProjectileSet.Empty;
        static HashSet<Type> states = new HashSet<Type>();
        static Func<string, int> findProjectile;
        static string projectileHook, stateHook;   // null when patched, else why not
        static Dictionary<string, Type> stateTypes;
        static int stateTypesSeen;
        static readonly HashSet<System.Reflection.Assembly> stateAssembliesSeen = new HashSet<System.Reflection.Assembly>();

        /// <summary>The position of the last watched projectile, for game.status and spawn's around.</summary>
        public static Vector3? LastProjectile;

        public static void Install(Harmony h)
        {
            NovaWatch.Install(h);
            projectileHook = stateHook = "not installed";
            try
            {
                findProjectile = RunPilot.Bind.Call<Func<string, int>>(PluginRows.FindProjectileIndex);
                h.Patch(RunPilot.Bind.Method(PluginRows.ProjectileStart), postfix: new HarmonyMethod(typeof(WatchSets), nameof(ProjectilePostfix)));
                projectileHook = null;
            }
            catch (Exception e) { projectileHook = e.Message; }
            try
            {
                h.Patch(RunPilot.Bind.Method(PluginRows.StateMachineSetState), postfix: new HarmonyMethod(typeof(WatchSets), nameof(StatePostfix)));
                stateHook = null;
            }
            catch (Exception e) { stateHook = e.Message; }
            bool ok = projectileHook == null && stateHook == null;
            string detail = ok ? "projectile and state postfixes in place"
                : (projectileHook != null ? "projectiles: " + projectileHook + " " : "") + (stateHook != null ? "states: " + stateHook : "");
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("watch_sets", ok, detail.Trim()));
        }

        /// <summary>events.watch: each list given replaces that set (an empty list clears it); a list left out
        /// keeps its set. Every name is checked before either set changes. Main thread.</summary>
        public static IEnumerator<object> Watch(string[] projectileNames, string[] stateNames)
        {
            ProjectileSet nextProjectiles = null;
            HashSet<Type> nextStates = null;
            if (projectileNames != null) nextProjectiles = ResolveProjectiles(projectileNames);
            if (stateNames != null) nextStates = ResolveStates(stateNames);
            if (nextProjectiles != null)
            {
                projectiles = nextProjectiles;
                anyProjectile = nextProjectiles.On.Any(b => b);
            }
            if (nextStates != null)
            {
                states = nextStates;
                anyState = nextStates.Count > 0;
            }
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("projectiles");
            w.BeginArray();
            foreach (var n in projectiles.Names.Where((n, i) => projectiles.On[i])) w.Value(n);
            w.EndArray();
            w.Name("states");
            w.BeginArray();
            foreach (var t in states.Select(t => t.FullName).OrderBy(n => n, StringComparer.Ordinal)) w.Value(t);
            w.EndArray();
            w.EndObject();
            yield return Json.Parse(w.ToString());
        }

        /// <summary>Nothing watched, as at the start of the game.</summary>
        public static void Clear()
        {
            anyProjectile = anyState = false;
            projectiles = ProjectileSet.Empty;
            states = new HashSet<Type>();
            LastProjectile = null;
            Shots = null;
        }

        static ProjectileSet ResolveProjectiles(string[] names)
        {
            if (projectileHook != null) throw new ApiException(ErrorKind.Unavailable, "projectile watching isn't available: " + projectileHook);
            int count = ProjectileCatalog.projectilePrefabCount;
            var on = new bool[count];
            var canonical = new string[count];
            foreach (var name in names)
            {
                int idx = string.IsNullOrEmpty(name) ? -1 : findProjectile(name);
                if (idx < 0 || idx >= count) throw NameMatch.Unknown("projectiles", name, AllProjectileNames(count));
                on[idx] = true;
                canonical[idx] = PrefabName(idx) ?? name;
            }
            return new ProjectileSet(on, canonical);
        }

        static string PrefabName(int idx)
        {
            var prefab = ProjectileCatalog.GetProjectilePrefab(idx);
            return prefab != null ? prefab.name : null;
        }

        static IEnumerable<string> AllProjectileNames(int count)
        {
            var names = new List<string>();
            for (int i = 0; i < count; i++)
            {
                try
                {
                    string n = PrefabName(i);
                    if (n != null) names.Add(n);
                }
                catch (Exception) { }
            }
            return names;
        }

        static HashSet<Type> ResolveStates(string[] names)
        {
            if (stateHook != null) throw new ApiException(ErrorKind.Unavailable, "state watching isn't available: " + stateHook);
            var registered = RegisteredStates();
            var set = new HashSet<Type>();
            foreach (var name in names)
            {
                string full = NameMatch.ResolveType("states", name, registered.Keys, () => StateTypes().Keys);
                set.Add(registered.TryGetValue(full, out var type) ? type : StateTypes()[full]);
            }
            return set;
        }

        /// <summary>The states the game's catalog holds, its own and every mod's, by full name. Reading it costs
        /// nothing; StateTypes() loads every type of every assembly and froze large profiles for seconds.</summary>
        static Dictionary<string, Type> RegisteredStates()
        {
            var map = new Dictionary<string, Type>(StringComparer.Ordinal);
            for (int i = 0; i < EntityStateCatalog.entityStateCount; i++)
            {
                var type = EntityStateCatalog.GetStateType((EntityStateIndex)i);
                if (type != null && type.FullName != null) map[type.FullName] = type;
            }
            return map;
        }

        /// <summary>Every concrete EntityState type in the loaded assemblies, by full name, for a name the catalog
        /// can't settle; built again once more assemblies have loaded.</summary>
        static Dictionary<string, Type> StateTypes()
        {
            var assemblies = AppDomain.CurrentDomain.GetAssemblies();
            if (stateTypes != null && stateTypesSeen == assemblies.Length) return stateTypes;
            var map = stateTypes ?? new Dictionary<string, Type>(StringComparer.Ordinal);
            var root = typeof(EntityState);
            string rootName = root.Assembly.GetName().Name;
            foreach (var asm in assemblies)
            {
                if (!stateAssembliesSeen.Add(asm)) continue;
                if (!CanHoldStates(asm, root, rootName)) continue;
                Type[] types;
                try { types = asm.GetTypes(); }
                catch (System.Reflection.ReflectionTypeLoadException e) { types = e.Types; }
                catch (Exception) { continue; }
                foreach (var t in types)
                {
                    if (t == null || t.IsAbstract || t.ContainsGenericParameters || t.FullName == null) continue;
                    bool isState;
                    try { isState = root.IsAssignableFrom(t); }
                    catch (Exception) { continue; }
                    if (isState && !map.ContainsKey(t.FullName)) map[t.FullName] = t;
                }
            }
            stateTypes = map;
            stateTypesSeen = assemblies.Length;
            return map;
        }

        /// <summary>StateScan's rule for one loaded assembly; one that can't be read is skipped.</summary>
        static bool CanHoldStates(System.Reflection.Assembly asm, Type root, string rootName)
        {
            try
            {
                if (asm == root.Assembly) return true;
                var names = new List<string>();
                foreach (var r in asm.GetReferencedAssemblies()) names.Add(r.Name);
                return StateScan.ShouldScan(asm.GetName().Name, false, names, rootName);
            }
            catch (Exception) { return false; }
        }

        // --- the postfixes ---

        /// <summary>The running autopilot's watch for incoming shots, null when none runs. It guards itself.</summary>
        internal static IncomingShots Shots;

        static void ProjectilePostfix(ProjectileController __instance)
        {
            Shots?.Observe(__instance);
            if (!anyProjectile) return;
            try { Projectile(__instance); }
            catch (Exception e) { EventHooks.Warn("projectile.spawned", e); }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Projectile(ProjectileController pc)
        {
            if (pc == null) return;
            var set = projectiles;
            int idx = pc.catalogIndex;
            if ((uint)idx >= (uint)set.On.Length || !set.On[idx]) return;
            string prefab = set.Names[idx];
            Vector3 pos = pc.transform.position;
            LastProjectile = pos;
            string owner = pc.owner != null ? EventHooks.Clean(pc.owner.name) : null;
            Events.Emit("projectile.spawned", w =>
            {
                w.Name("prefab"); w.Value(prefab);
                w.Name("position"); EventHooks.Vec(w, pos);
                w.Name("owner"); w.Value(owner);
            });
        }

        static void StatePostfix(EntityStateMachine __instance, EntityState __0)
        {
            try
            {
                if (__0 is EntityStates.VagrantMonster.ChargeMegaNova nova) NovaWatch.Start(__instance, nova);
                if (anyState) State(__instance, __0);
            }
            catch (Exception e) { EventHooks.Warn("state.entered", e); }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void State(EntityStateMachine machine, EntityState state)
        {
            if (state == null || machine == null || !states.Contains(state.GetType())) return;
            string name = state.GetType().FullName, machineName = machine.customName;
            var body = machine.GetComponent<CharacterBody>();
            string entity = body != null ? EventHooks.Clean(body.name) : EventHooks.Clean(machine.gameObject.name);
            Vector3 pos = body != null ? body.corePosition : machine.transform.position;
            Events.Emit("state.entered", w =>
            {
                w.Name("machine"); w.Value(machineName);
                w.Name("state"); w.Value(name);
                w.Name("entity"); w.Value(entity);
                w.Name("position"); EventHooks.Vec(w, pos);
            });
        }
    }
}
