using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;

namespace RunPilot.Core
{
    /// <summary>Picks a method by its parameter types, written as Cecil full names (the form of GameMember.Params).
    /// The names are compared with the candidates' own parameters, so no type is ever searched for by name: a
    /// search walks every type of every loaded assembly, and one mod's generated MMHOOK_RoR2.dll makes that 20 to
    /// 50 seconds a name.</summary>
    public static class Signatures
    {
        /// <summary>The candidate whose parameters carry exactly these names, or null. Names must be equal: no
        /// conversions, and no generic method definitions. Two that fit are an error, not a guess.</summary>
        public static T Pick<T>(IEnumerable<T> candidates, string[] want) where T : MethodBase
        {
            if (want == null) throw new ArgumentNullException(nameof(want));
            T picked = null;
            foreach (var m in candidates)
            {
                if (m.IsGenericMethodDefinition || !Fits(m.GetParameters(), want)) continue;
                if (picked != null) throw new AmbiguousMatchException("two methods named " + m.Name + " take (" + string.Join(", ", want) + ")");
                picked = m;
            }
            return picked;
        }

        static bool Fits(ParameterInfo[] parameters, string[] want)
        {
            if (parameters.Length != want.Length) return false;
            for (int i = 0; i < want.Length; i++)
                if (NameOf(parameters[i].ParameterType) != want[i]) return false;
            return true;
        }

        /// <summary>A type's Cecil full name: Outer/Inner for a nested type, a trailing &amp; for a ref parameter,
        /// List`1&lt;T&gt; for a closed generic type.</summary>
        public static string NameOf(Type t)
        {
            if (t.IsByRef) return NameOf(t.GetElementType()) + "&";
            if (t.IsPointer) return NameOf(t.GetElementType()) + "*";
            if (t.IsArray)
            {
                int rank = t.GetArrayRank();
                return NameOf(t.GetElementType()) + (rank == 1 ? "[]" : "[" + string.Join(",", Enumerable.Repeat("0...", rank)) + "]");
            }
            if (t.IsGenericParameter) return t.Name;
            string name = t.IsNested ? NameOf(t.DeclaringType) + "/" + t.Name
                : string.IsNullOrEmpty(t.Namespace) ? t.Name : t.Namespace + "." + t.Name;
            return t.IsConstructedGenericType ? name + "<" + string.Join(",", t.GetGenericArguments().Select(NameOf)) + ">" : name;
        }
    }
}
