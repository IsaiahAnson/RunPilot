using System;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace RunPilot.Guard
{
    /// <summary>Apply checks at the framework's transport boundary, after game setup
    /// has selected the transport. Unsupported framework layouts fail preflight.</summary>
    internal static class NetworkBlocks
    {
        public static void Apply(MethodDefinition method, BlockRow row)
        {
            var module = method.Module;
            var il = method.Body.GetILProcessor();
            var kill = CecilBlocks.HookRef(module, "Kill", module.TypeSystem.String);
            if (row.Kind == BlockKind.DenyPeer)
            {
                // The in-process host connects internally. Any transport connection
                // or data event is a peer, even if it originated on this machine.
                var events = module.GetType("Unity.Netcode.NetworkEvent");
                if (!method.HasThis || events == null || !events.IsEnum || method.Parameters.Count == 0 ||
                    method.Parameters[0].ParameterType.FullName != events.FullName)
                    throw new InvalidOperationException("unknown Netcode transport event signature");
                var first = method.Body.Instructions[0];
                var deny = Instruction.Create(OpCodes.Ldstr, row.Name);
                int Value(string name) => Convert.ToInt32(events.Fields.Single(f => f.Name == name && f.HasConstant).Constant);
                il.InsertBefore(first, Instruction.Create(OpCodes.Ldarg_1));
                il.InsertBefore(first, Instruction.Create(OpCodes.Ldc_I4, Value("Connect")));
                il.InsertBefore(first, Instruction.Create(OpCodes.Beq, deny));
                il.InsertBefore(first, Instruction.Create(OpCodes.Ldarg_1));
                il.InsertBefore(first, Instruction.Create(OpCodes.Ldc_I4, Value("Data")));
                il.InsertBefore(first, Instruction.Create(OpCodes.Bne_Un, first));
                il.InsertBefore(first, deny);
                il.InsertBefore(first, Instruction.Create(OpCodes.Call, kill));
                return;
            }

            bool mirror = row.Kind == BlockKind.DenyListener;
            string type = mirror ? "Mirror.Transport" : "Unity.Netcode.NetworkTransport";
            string name = mirror ? "ServerStart" : "StartServer";
            var calls = method.Body.Instructions.Where(i =>
                (i.OpCode == OpCodes.Call || i.OpCode == OpCodes.Callvirt) &&
                i.Operand is MethodReference m && m.HasThis && m.DeclaringType.FullName == type &&
                m.Name == name && m.Parameters.Count == 0 &&
                m.ReturnType.MetadataType == (mirror ? MetadataType.Void : MetadataType.Boolean)).ToArray();
            if (calls.Length != 1) throw new InvalidOperationException(row.Name + " needs one verified " + type + "." + name);
            var start = calls[0];
            // Replace one call with one call. Inserting instructions inline here
            // could put a short branch in the game's method out of range.
            var dispatch = (MethodReference)start.Operand;
            string guardName = mirror ? "RunPilotNoListener" : "RunPilotLocalHost";
            if (method.DeclaringType.Methods.Any(m => m.Name == guardName))
                throw new InvalidOperationException("duplicate network guard on " + row.Name);
            var wrapper = new MethodDefinition(guardName, MethodAttributes.Private | MethodAttributes.Static, dispatch.ReturnType);
            wrapper.Parameters.Add(new ParameterDefinition(dispatch.DeclaringType));
            method.DeclaringType.Methods.Add(wrapper);
            var body = wrapper.Body.GetILProcessor();
            if (mirror)
            {
                // The local branch in Listen never calls Transport.ServerStart.
                body.Emit(OpCodes.Ldstr, row.Name);
                body.Emit(OpCodes.Call, kill);
                body.Emit(OpCodes.Ret);
            }
            else
            {
                var transport = module.GetType("Unity.Netcode.Transports.UTP.UnityTransport")
                    ?? throw new InvalidOperationException("no standard Unity Transport in the Netcode assembly");
                var check = CecilBlocks.HookRef(module, "LocalTransport", module.TypeSystem.Object);
                check.ReturnType = module.TypeSystem.Boolean;
                var allow = Instruction.Create(OpCodes.Ldarg_0);
                body.Emit(OpCodes.Ldarg_0);
                body.Emit(OpCodes.Isinst, transport);
                body.Emit(OpCodes.Call, check);
                body.Emit(OpCodes.Brtrue, allow);
                body.Emit(OpCodes.Ldstr, row.Name);
                body.Emit(OpCodes.Call, kill);
                body.Emit(OpCodes.Ldc_I4_0);
                body.Emit(OpCodes.Ret);
                body.Append(allow);
                body.Emit(start.OpCode, dispatch);
                body.Emit(OpCodes.Ret);
            }
            start.OpCode = OpCodes.Call;
            start.Operand = wrapper;
        }
    }
}
