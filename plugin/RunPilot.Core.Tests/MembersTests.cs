using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace RunPilot.Core.Tests
{
    /// <summary>Checks every GameMembers row against today's game and BepInEx DLLs with Cecil.</summary>
    [Suite("members")]
    public static class MembersTests
    {
        const string Pcmc = "RoR2.PlayerCharacterMasterController";

        public static void Run()
        {
            // The resolver itself first: a resolver that passes every row would hide DLL drift.
            T.Check("members_resolve_finds", Resolve(new GameMember("method", "RoR2.dll", Pcmc, "Update", new string[0], "self-check")) == null,
                Resolve(new GameMember("method", "RoR2.dll", Pcmc, "Update", new string[0], "self-check")));
            T.Check("members_resolve_rejects",
                Resolve(new GameMember("method", "RoR2.dll", Pcmc, "NoSuchMethod", null, "self-check")) != null
                && Resolve(new GameMember("method", "RoR2.dll", Pcmc, "Update", new[] { "System.Int32" }, "self-check")) != null
                && Resolve(new GameMember("field", "RoR2.dll", "RoR2.NoSuchType", "x", null, "self-check")) != null);
            T.Check("members_callcount", CallCount("RoR2.dll", Pcmc, "PollInputToButtonBuffers", "System.Boolean Rewired.Player::GetButton(System.Int32)") > 0);

            foreach (var m in GameMembers.All)
                T.Check(RowName(m), Resolve(m) == null, Resolve(m));
        }

        static string RowName(GameMember m)
        {
            return "member " + m.Kind + " " + m.Type + "::" + m.Name + (m.Params == null ? "" : "(" + string.Join(",", m.Params) + ")");
        }

        /// <summary>Null when the row resolves in its DLL, otherwise the reason it doesn't.
        /// The member must be declared on the named type; a method row with Params must match one
        /// overload's parameter types (Cecil full names) exactly and in order.</summary>
        public static string Resolve(GameMember m)
        {
            var asm = Load(m.Assembly);
            if (asm == null) return "no " + m.Assembly + " in " + string.Join(" or ", Folders);
            var type = asm.MainModule.GetType(m.Type);
            if (type == null) return "no type " + m.Type + " in " + m.Assembly;
            switch (m.Kind)
            {
                case "type":
                    return null;
                case "field":
                    return type.Fields.Any(f => f.Name == m.Name) ? null : "no field " + m.Name + " on " + m.Type;
                case "property":
                    return type.Properties.Any(p => p.Name == m.Name) ? null : "no property " + m.Name + " on " + m.Type;
                case "event":
                    return type.Events.Any(e => e.Name == m.Name) ? null : "no event " + m.Name + " on " + m.Type;
                case "method":
                    var methods = type.Methods.Where(x => x.Name == m.Name).ToList();
                    if (methods.Count == 0) return "no method " + m.Name + " on " + m.Type;
                    if (m.Params == null || methods.Any(x => x.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(m.Params)))
                        return null;
                    return "no overload " + m.Name + "(" + string.Join(",", m.Params) + ") on " + m.Type
                        + "; it has " + string.Join(" and ", methods.Select(x => m.Name + "(" + string.Join(",", x.Parameters.Select(p => p.ParameterType.FullName)) + ")"));
                default:
                    return "unknown kind '" + m.Kind + "'";
            }
        }

        /// <summary>How many call or callvirt instructions in type::method (every overload) target the callee,
        /// written as Cecil's MethodReference.FullName. Throws when the DLL, type or method is missing.</summary>
        public static int CallCount(string asm, string type, string method, string calleeFullName)
        {
            var a = Load(asm) ?? throw new InvalidOperationException("no " + asm + " in " + string.Join(" or ", Folders));
            var t = a.MainModule.GetType(type) ?? throw new InvalidOperationException("no type " + type + " in " + asm);
            var methods = t.Methods.Where(x => x.Name == method).ToList();
            if (methods.Count == 0) throw new InvalidOperationException("no method " + method + " on " + type);
            int count = 0;
            foreach (var body in methods.Where(x => x.HasBody).Select(x => x.Body))
                foreach (var ins in body.Instructions)
                    if ((ins.OpCode.Code == Code.Call || ins.OpCode.Code == Code.Callvirt)
                        && ins.Operand is MethodReference callee && callee.FullName == calleeFullName)
                        count++;
            return count;
        }

        /// <summary>The game's Managed folder, then BepInEx core: the paths Directory.Build.props
        /// gave the build, read from this assembly's metadata.</summary>
        static readonly string[] Folders = new[] { Meta("Managed"), Meta("BepInExCore") }
            .Where(d => !string.IsNullOrEmpty(d)).ToArray();

        static readonly Dictionary<string, AssemblyDefinition> Loaded = new Dictionary<string, AssemblyDefinition>(StringComparer.OrdinalIgnoreCase);

        internal static string Meta(string key)
        {
            return typeof(MembersTests).Assembly.GetCustomAttributes<AssemblyMetadataAttribute>()
                .FirstOrDefault(a => a.Key == key)?.Value;
        }

        static AssemblyDefinition Load(string file)
        {
            if (Loaded.TryGetValue(file, out var cached)) return cached;
            AssemblyDefinition found = null;
            foreach (var dir in Folders)
            {
                var path = Path.Combine(dir, file);
                if (!File.Exists(path)) continue;
                var resolver = new DefaultAssemblyResolver();
                foreach (var d in Folders) resolver.AddSearchDirectory(d);
                found = AssemblyDefinition.ReadAssembly(path, new ReaderParameters { AssemblyResolver = resolver });
                break;
            }
            Loaded[file] = found;
            return found;
        }
    }
}
