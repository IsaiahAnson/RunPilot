using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace RunPilot.Guard
{
    public enum BlockKind { Skip, SkipFalse, KillAlways, KillIfWrite, KillUnlessArmedLoad, KillUnlessArmedSave, LocalHost, DenyPeer, DenyListener, KillUnlessArmed }

    /// <summary>One method the guard rewrites. Params are the overload's parameter types as Cecil full names.</summary>
    public sealed class BlockRow
    {
        public readonly string Asm, Type, Method;
        public readonly string[] Params;
        public readonly BlockKind Kind;

        public BlockRow(string asm, string type, string method, string[] parms, BlockKind kind)
        {
            Asm = asm;
            Type = type;
            Method = method;
            Params = parms;
            Kind = kind;
        }

        /// <summary>Type.Method: what reports and end-always kills name the row by.</summary>
        public string Name { get { return Type + "." + Method; } }
    }

    /// <summary>The Steam, save and achievement writers a lab game must never reach, rewritten in the target DLLs
    /// before they load. Every row's name and signature was checked against today's DLLs (Task 13, step 1); a row
    /// that no longer resolves ends the boot, so a game update can't silently reopen a path.</summary>
    public static class CecilBlocks
    {
        static readonly BlockRow[] Ror2Rows =
        {
            new BlockRow("RoR2.dll", "RoR2.Console", "SaveArchiveConVars", new string[0], BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.AchievementSystemSteam", "AddAchievement", new[] { "System.String" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.MorgueManager", "OnClientGameOverGlobal", new[] { "RoR2.Run", "RoR2.RunReport" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.WeeklyRun", "ClientSubmitLeaderboardScore", new[] { "RoR2.RunReport" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.SteamworksRichPresenceManager", "SetKeyValue", new[] { "System.String", "System.String" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.SteamworksInviteManager", "SetKeyValue", new[] { "System.String", "System.String" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.RunReport", "Save", new[] { "RoR2.RunReport", "System.String" }, BlockKind.SkipFalse),
            new BlockRow("RoR2.dll", "RoR2.SteamworksRemoteStorageFileSystem", "OpenFileImpl", new[] { "Zio.UPath", "System.IO.FileMode", "System.IO.FileAccess", "System.IO.FileShare" }, BlockKind.KillIfWrite),
            new BlockRow("RoR2.dll", "RoR2.SteamworksRemoteStorageFileSystem", "DeleteFileImpl", new[] { "Zio.UPath" }, BlockKind.KillAlways),
            new BlockRow("RoR2.dll", "RoR2.SaveSystem", "LoadUserProfiles", new string[0], BlockKind.KillUnlessArmedLoad),
            new BlockRow("RoR2.dll", "RoR2.SaveSystem", "Save", new[] { "RoR2.UserProfile", "System.Boolean" }, BlockKind.KillUnlessArmedSave),
        };

        public static readonly BlockRow[] Table = Ror2Rows.Concat(SteamPacks.FacepunchV1("Facepunch.Steamworks.dll")).ToArray();

        /// <summary>The kind's name in hello's guard.blocks and guard.json.</summary>
        public static string WireName(BlockKind kind)
        {
            switch (kind)
            {
                case BlockKind.Skip: return "skip";
                case BlockKind.SkipFalse: return "skip-false";
                case BlockKind.KillAlways: return "end-always";
                case BlockKind.KillUnlessArmed: return "end-unless-armed";
                case BlockKind.KillIfWrite: return "end-if-write";
                case BlockKind.KillUnlessArmedLoad: return "end-unless-armed-load";
                case BlockKind.KillUnlessArmedSave: return "end-unless-armed-save";
                case BlockKind.LocalHost: return "local-host";
                case BlockKind.DenyPeer: return "deny-peer";
                case BlockKind.DenyListener: return "deny-listener";
                default: throw new ArgumentOutOfRangeException(nameof(kind));
            }
        }

        /// <summary>Inverse of WireName, used by guard-manifest.json.</summary>
        public static BlockKind ParseWireName(string wire)
        {
            switch (wire)
            {
                case "skip": return BlockKind.Skip;
                case "skip-false": return BlockKind.SkipFalse;
                case "end-always": return BlockKind.KillAlways;
                case "end-unless-armed": return BlockKind.KillUnlessArmed;
                case "end-if-write": return BlockKind.KillIfWrite;
                case "end-unless-armed-load": return BlockKind.KillUnlessArmedLoad;
                case "end-unless-armed-save": return BlockKind.KillUnlessArmedSave;
                case "local-host": return BlockKind.LocalHost;
                case "deny-peer": return BlockKind.DenyPeer;
                case "deny-listener": return BlockKind.DenyListener;
                default: throw new FormatException("unknown block kind '" + wire + "'");
            }
        }

        /// <summary>Rewrites every row of this assembly from the default RoR2 Table and returns their names.</summary>
        public static List<string> Apply(AssemblyDefinition asm)
        {
            return Apply(asm, Table);
        }

        /// <summary>Rewrites every row of this assembly (matched by file name) from rows and returns their names.
        /// Throws when a row doesn't resolve or doesn't fit its kind.</summary>
        public static List<string> Apply(AssemblyDefinition asm, IEnumerable<BlockRow> rows)
        {
            string file = asm.Name.Name + ".dll";
            var names = new List<string>();
            foreach (var row in rows.Where(r => string.Equals(r.Asm, file, StringComparison.OrdinalIgnoreCase)))
            {
                ApplyRow(asm, row);
                names.Add(row.Name);
            }
            return names;
        }

        /// <summary>Rewrites one row's method. Skip and SkipFalse replace the body (void and bool methods only); the
        /// other kinds put a prologue in front of the original first instruction.</summary>
        public static void ApplyRow(AssemblyDefinition asm, BlockRow row)
        {
            var module = asm.MainModule;
            var type = module.GetType(row.Type) ?? throw new InvalidOperationException("no type " + row.Type + " in " + row.Asm);
            var method = type.Methods.FirstOrDefault(m => m.Name == row.Method && m.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(row.Params))
                ?? throw new InvalidOperationException("no overload " + row.Name + "(" + string.Join(",", row.Params) + ") in " + row.Asm);
            if (!method.HasBody || method.Body.Instructions.Count == 0) throw new InvalidOperationException(row.Name + " has no body");
            string returns = method.ReturnType.FullName;

            switch (row.Kind)
            {
                case BlockKind.Skip:
                    if (returns != "System.Void") throw new InvalidOperationException(row.Name + " returns " + returns + "; skip needs void");
                    Replace(method, Instruction.Create(OpCodes.Ret));
                    break;

                case BlockKind.SkipFalse:
                    if (returns != "System.Boolean") throw new InvalidOperationException(row.Name + " returns " + returns + "; skip-false needs bool");
                    Replace(method, Instruction.Create(OpCodes.Ldc_I4_0), Instruction.Create(OpCodes.Ret));
                    break;

                case BlockKind.KillUnlessArmed:
                    Prepend(method, Instruction.Create(OpCodes.Ldstr, row.Name),
                        Instruction.Create(OpCodes.Call, HookRef(module, "CheckUnityHost", module.TypeSystem.String)));
                    break;

                case BlockKind.KillAlways:
                    Prepend(method, Instruction.Create(OpCodes.Ldstr, row.Name), Instruction.Create(OpCodes.Call, HookRef(module, "Kill", module.TypeSystem.String)));
                    break;

                case BlockKind.LocalHost:
                case BlockKind.DenyPeer:
                case BlockKind.DenyListener:
                    NetworkBlocks.Apply(method, row);
                    break;

                case BlockKind.KillIfWrite:
                    // ldarg.3 is the FileAccess of an instance OpenFileImpl(UPath, FileMode, FileAccess, FileShare).
                    if (!method.HasThis || row.Params.Length < 3 || row.Params[2] != "System.IO.FileAccess")
                        throw new InvalidOperationException(row.Name + " has no FileAccess as its third parameter");
                    var original = method.Body.Instructions[0];
                    Prepend(method,
                        Instruction.Create(OpCodes.Ldarg_3),
                        Instruction.Create(OpCodes.Ldc_I4_2),
                        Instruction.Create(OpCodes.And),
                        Instruction.Create(OpCodes.Brfalse, original),
                        Instruction.Create(OpCodes.Ldstr, "steam-write"),
                        Instruction.Create(OpCodes.Call, HookRef(module, "Kill", module.TypeSystem.String)));
                    break;

                case BlockKind.KillUnlessArmedLoad:
                    var cloud = module.GetType("RoR2.RoR2Application")?.Fields.FirstOrDefault(f => f.Name == "cloudStorage" && f.IsStatic)
                        ?? throw new InvalidOperationException("no static RoR2.RoR2Application.cloudStorage");
                    Prepend(method,
                        Instruction.Create(OpCodes.Ldsfld, cloud),
                        Instruction.Create(OpCodes.Call, HookRef(module, "CheckLoad", module.TypeSystem.Object)));
                    break;

                case BlockKind.KillUnlessArmedSave:
                    // ldarg.1 is the UserProfile of an instance Save(UserProfile, bool); a null profile checks as null.
                    if (!method.HasThis || row.Params.Length < 1 || row.Params[0] != "RoR2.UserProfile")
                        throw new InvalidOperationException(row.Name + " has no UserProfile as its first parameter");
                    var fileSystem = module.GetType("RoR2.UserProfile")?.Fields.FirstOrDefault(f => f.Name == "fileSystem" && !f.IsStatic)
                        ?? throw new InvalidOperationException("no RoR2.UserProfile.fileSystem field");
                    var load = Instruction.Create(OpCodes.Ldfld, fileSystem);
                    var check = Instruction.Create(OpCodes.Call, HookRef(module, "CheckSave", module.TypeSystem.Object));
                    Prepend(method,
                        Instruction.Create(OpCodes.Ldarg_1),
                        Instruction.Create(OpCodes.Dup),
                        Instruction.Create(OpCodes.Brtrue, load),
                        Instruction.Create(OpCodes.Pop),
                        Instruction.Create(OpCodes.Ldnull),
                        Instruction.Create(OpCodes.Br, check),
                        load,
                        check);
                    break;

                default:
                    throw new InvalidOperationException("unknown block kind " + row.Kind);
            }
        }

        /// <summary>A call target in RunPilot.Guard's Hooks, built by hand: the reference names this guard's assembly
        /// and the module's own core types, so the target DLL gains one assembly reference and nothing else.</summary>
        internal static MethodReference HookRef(ModuleDefinition module, string name, params TypeReference[] parameters)
        {
            TypeReference returns = name == "Pong" ? module.TypeSystem.Int32 : module.TypeSystem.Void;
            var hooks = new TypeReference("RunPilot.Guard", "Hooks", module, GuardScope(module));
            var method = new MethodReference(name, returns, hooks) { HasThis = false };
            foreach (var p in parameters) method.Parameters.Add(new ParameterDefinition(p));
            return method;
        }

        static AssemblyNameReference GuardScope(ModuleDefinition module)
        {
            var name = typeof(Hooks).Assembly.GetName();
            var existing = module.AssemblyReferences.FirstOrDefault(r => r.Name == name.Name);
            if (existing != null) return existing;
            var reference = new AssemblyNameReference(name.Name, name.Version) { PublicKeyToken = name.GetPublicKeyToken() ?? new byte[0] };
            module.AssemblyReferences.Add(reference);
            return reference;
        }

        static void Replace(MethodDefinition method, params Instruction[] body)
        {
            var b = method.Body;
            b.ExceptionHandlers.Clear();
            b.Instructions.Clear();
            b.Variables.Clear();
            b.InitLocals = false;
            foreach (var ins in body) b.Instructions.Add(ins);
        }

        static void Prepend(MethodDefinition method, params Instruction[] prologue)
        {
            var il = method.Body.GetILProcessor();
            var first = method.Body.Instructions[0];
            foreach (var ins in prologue) il.InsertBefore(first, ins);
        }
    }
}
