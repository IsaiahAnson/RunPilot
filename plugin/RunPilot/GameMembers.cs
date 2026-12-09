using System.Collections.Generic;

namespace RunPilot
{
    /// <summary>One game or BepInEx member RunPilot binds by name. The guard, the plugin and the tests
    /// all compile this file, so it holds strings only.</summary>
    public sealed class GameMember
    {
        /// <summary>method, field, property, event or type.</summary>
        public readonly string Kind;

        /// <summary>The DLL's file name, such as RoR2.dll.</summary>
        public readonly string Assembly;

        /// <summary>The declaring type's full name; nested types are written Outer/Inner.</summary>
        public readonly string Type;

        public readonly string Name;

        /// <summary>Each parameter type's Cecil full name (System.String, System.UInt64, RoR2.PlatformID).
        /// Null means any overload.</summary>
        public readonly string[] Params;

        /// <summary>What RunPilot uses the member for.</summary>
        public readonly string Why;

        public GameMember(string Kind, string Assembly, string Type, string Name, string[] Params, string Why)
        {
            this.Kind = Kind;
            this.Assembly = Assembly;
            this.Type = Type;
            this.Name = Name;
            this.Params = Params;
            this.Why = Why;
        }
    }

    /// <summary>Every member RunPilot binds by name, checked against today's DLLs by the members suite.</summary>
    public static class GameMembers
    {
        public static readonly IReadOnlyList<GameMember> All = new GameMember[]
        {
        };
    }
}
