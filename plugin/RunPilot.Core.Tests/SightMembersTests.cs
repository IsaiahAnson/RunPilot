using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.Loader;
using System.Text.RegularExpressions;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace RunPilot.Core.Tests
{
    /// <summary>What calls.watch and state.peek take for granted about today's game: which types are off limits, and that
    /// each sound is asked for in one place.</summary>
    [Suite("members")]
    public static class SightMembersTests
    {
        // The layers that keep the lab safe, by how their rows' Why starts.
        static readonly string[] Safety = { "guard", "cloud_redirect", "prefs_block", "bad_file_report", "persist_redirect", "lobby_block", "console_filter", "cursor", "arming" };

        public static void Run()
        {
            var guarded = GameMembers.All.Where(m => Safety.Contains(m.Why.Split(':')[0])).ToList();
            T.Check("offlimits_safety_rows_found", guarded.Count > 100 && Safety.All(s => guarded.Any(m => m.Why.StartsWith(s + ":"))), guarded.Count + " rows");
            var open = guarded.Where(m => OffLimits.Why(Path.GetFileNameWithoutExtension(m.Assembly), m.Type) == null)
                .Select(m => m.Type).Distinct().ToList();
            T.Check("offlimits_covers_every_safety_layer", open.Count == 0, "a patch could go into " + string.Join(", ", open));

            var types = All(Load("RoR2.dll").MainModule.Types).Select(t => t.FullName).ToList();
            var states = types.Where(t => t.StartsWith("EntityStates.", StringComparison.Ordinal)).ToList();
            var refused = states.Where(t => OffLimits.Why("RoR2", t) != null).ToList();
            T.Check("offlimits_leaves_the_states", states.Count > 1000 && refused.Count == 0, states.Count + " states; refused: " + string.Join(", ", refused.Take(10)));

            // A ticket, a password, a mail address or the player's name, kept as text or bytes, by what the game calls the field.
            var secrets = All(Load("RoR2.dll").MainModule.Types).SelectMany(t => t.Fields).Where(f => !f.IsLiteral
                && Regex.IsMatch(f.Name, "password|ticket|email|username|^nameoverride$", RegexOptions.IgnoreCase)
                && Regex.IsMatch(f.FieldType.FullName, @"System\.String|System\.Byte\[\]|StringConVar")).ToList();
            var told = secrets.Where(f => OffLimits.Why("RoR2", f.DeclaringType.FullName) == null).Select(f => f.FullName).ToList();
            T.Check("offlimits_covers_every_secret", secrets.Count > 5 && told.Count == 0, secrets.Count + " fields; open: " + string.Join(", ", told));

            var row = PluginRows.SoundPostEvent;
            T.Check("sounds_row", GameMembers.All.Contains(row) && OffLimits.Why(Path.GetFileNameWithoutExtension(row.Assembly), row.Type) == null);
            var posts = Load(row.Assembly).MainModule.GetType(row.Type).Methods.Where(m => m.Name == row.Name).ToList();
            T.Check("sounds_sixteen_ways_to_ask", posts.Count == 16 && posts.All(m => m.IsStatic && m.HasBody)
                && posts.Count(m => m.Parameters[0].ParameterType.FullName == "System.String") == 8
                && posts.Count(m => m.Parameters[0].ParameterType.FullName == "System.UInt32") == 8, posts.Count + " overloads");
            // Each goes to the engine itself, so one sound is never counted twice.
            var twice = posts.Where(m => Calls(m, row.Name).Any() || Calls(m, "CSharp_PostEvent__SWIG_").Count() != 1).ToList();
            T.Check("sounds_asked_for_once", twice.Count == 0, string.Join("; ", twice.Select(m => m.FullName)));
            DocumentedPaths(Load("RoR2.dll").MainModule);
            InTheRealDlls();
        }

        /// <summary>The fields and methods of the examples in PROTOCOL and the README. state.peek answers "computed, not read"
        /// for a property without a field behind it, so each has to be a real field.</summary>
        static void DocumentedPaths(ModuleDefinition game)
        {
            foreach (var (type, field) in new[]
            {
                ("RoR2.EntityStateMachine", "<state>k__BackingField"), ("RoR2.ModelLocator", "_modelTransform"), ("RoR2.CharacterModel", "baseRendererInfos"),
            })
                T.Check("documented_field " + type + "." + field, game.GetType(type)?.Fields.Any(f => f.Name == field && !f.IsStatic) == true);
            const string barrage = "EntityStates.Commando.CommandoWeapon.FireBarrage";
            T.Check("documented_method " + barrage, game.GetType(barrage)?.Methods.Count(m => m.Name == "OnEnter" && m.HasBody) == 1);
        }

        /// <summary>The running game has both of these DLLs loaded, and both answer for the types of RoR2.dll. Asked for here
        /// the way calls.watch and state.peek do it. And what state.peek makes of the engine's own numbers.</summary>
        static void InTheRealDlls()
        {
            string At(string dll) { return Path.Combine(MembersTests.Meta("Managed"), dll); }
            var game = new AssemblyLoadContext("game");
            game.Resolving += (context, name) => File.Exists(At(name.Name + ".dll")) ? context.LoadFromAssemblyPath(At(name.Name + ".dll")) : null;
            var both = new[] { "Assembly-CSharp.dll", "RoR2.dll" }.Select(dll => game.LoadFromAssemblyPath(At(dll))).ToList();
            foreach (var name in new[] { "RoR2.Run", "EntityStates.Commando.CommandoWeapon.FirePistol2", "EntityStates.Commando.CommandoWeapon.FireBarrage" })
                T.Check("found_once " + name, CallTargets.FindType(name, both, OffLimits.Why, out string why)?.Assembly == both[1], why);
            // scenarios/sight-proof.yaml says how often these two run at most, and only a method that is never copied can tell.
            foreach (var name in new[] { "EntityStates.Commando.CommandoWeapon.FirePistol2", "EntityStates.Commando.CommandoWeapon.FireBarrage" })
            {
                var m = CallTargets.Find(new CallTarget { As = "x", Type = name, Method = "OnEnter" }, both, OffLimits.Why, out string why);
                T.Check("counted_in_full " + name, m != null && !CallTargets.MayBeInlined(m), why ?? "it's short");
            }
            // The engine's own vectors and colors, of which state.peek tells the numbers.
            var engine = game.LoadFromAssemblyPath(At("UnityEngine.CoreModule.dll"));
            foreach (var (name, want) in new[] { ("Vector2", 2), ("Vector3", 3), ("Vector4", 4), ("Vector2Int", 2), ("Vector3Int", 3), ("Quaternion", 4), ("Color", 4), ("Color32", 4) })
            {
                var parts = new[] { Activator.CreateInstance(engine.GetType("UnityEngine." + name, true)) };
                var answer = new Peeker(new OneOfEach(), "", "").Read(parts, PeekPath.Parse(name));
                T.Check("engine_numbers " + name, answer.Arr("value")?.Count == want, answer.ToString());
            }
        }

        /// <summary>A game object whose components are the values at hand.</summary>
        sealed class OneOfEach : IPeekWorld
        {
            public object[] Parts(object value) { return value as object[]; }
            public bool Named(object value, out string name) { name = null; return false; }
            public string Called(object part) { return null; }
            public string OffLimits(Type type) { return Core.OffLimits.Why(type); }
            public string NotReady(Type type) { return null; }
        }

        static IEnumerable<string> Calls(MethodDefinition m, string name)
        {
            return m.Body.Instructions.Where(i => i.OpCode.Code == Code.Call || i.OpCode.Code == Code.Callvirt)
                .Select(i => ((MethodReference)i.Operand).Name).Where(n => n.StartsWith(name, StringComparison.Ordinal));
        }

        static IEnumerable<TypeDefinition> All(IEnumerable<TypeDefinition> types)
        {
            return types.SelectMany(t => new[] { t }.Concat(All(t.NestedTypes)));
        }

        static AssemblyDefinition Load(string file)
        {
            return AssemblyDefinition.ReadAssembly(Path.Combine(MembersTests.Meta("Managed"), file));
        }
    }
}
