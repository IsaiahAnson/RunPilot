using System;
using System.Linq;
using Mono.Cecil;

namespace RunPilot.Guard
{
    /// <summary>Checks one GameMembers row against a DLL read with Cecil (read only), as MembersTests.Resolve does
    /// offline: the guard ends a boot whose game no longer has a member RunPilot binds by name.</summary>
    public static class MemberCheck
    {
        /// <summary>Null when the row resolves, otherwise the reason it doesn't. The member must be declared on the
        /// named type (nested types are written Outer/Inner); a method row's Params must match one overload's
        /// parameter types (Cecil full names) exactly and in order, and null Params accept any overload.</summary>
        public static string Resolve(GameMember row, Func<string, AssemblyDefinition> load)
        {
            AssemblyDefinition asm;
            try { asm = load(row.Assembly); }
            catch (Exception e) { return "can't read " + row.Assembly + ": " + e.GetType().Name + ": " + e.Message; }
            if (asm == null) return "no " + row.Assembly;
            var type = asm.MainModule.GetType(row.Type);
            if (type == null) return "no type " + row.Type + " in " + row.Assembly;
            switch (row.Kind)
            {
                case "type":
                    return null;
                case "field":
                    return type.Fields.Any(f => f.Name == row.Name) ? null : "no field " + row.Name + " on " + row.Type;
                case "property":
                    return type.Properties.Any(p => p.Name == row.Name) ? null : "no property " + row.Name + " on " + row.Type;
                case "event":
                    return type.Events.Any(e => e.Name == row.Name) ? null : "no event " + row.Name + " on " + row.Type;
                case "method":
                    var methods = type.Methods.Where(m => m.Name == row.Name).ToList();
                    if (methods.Count == 0) return "no method " + row.Name + " on " + row.Type;
                    if (row.Params == null || methods.Any(m => m.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(row.Params)))
                        return null;
                    return "no overload " + row.Name + "(" + string.Join(",", row.Params) + ") on " + row.Type;
                default:
                    return "unknown kind '" + row.Kind + "'";
            }
        }
    }
}
