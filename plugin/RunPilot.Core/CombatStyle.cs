using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>Default-loadout movement bands in metres. Unknown or modded bodies keep
    /// the original Commando band. These values are tuning inputs, not skill ranges.</summary>
    public sealed class CombatStyle
    {
        enum Utility { Evade, Engage, Defend, Manual }

        public readonly string Name;
        public readonly double Near, Far, RetreatAt;
        readonly double utilityRange, specialRange;
        readonly bool bossFirst;
        readonly Utility utility;

        CombatStyle(string name, double near, double far, Utility use, double range = 0,
                    bool bossFirst = false, double specialRange = 0, double retreatAt = AutopilotPolicy.RetreatHp)
        {
            Name = name;
            Near = near;
            Far = far;
            utility = use;
            utilityRange = range;
            this.bossFirst = bossFirst;
            this.specialRange = specialRange;
            RetreatAt = retreatAt;
        }

        public static readonly CombatStyle Commando = new CombatStyle("Commando", FightMove.NearM, FightMove.FarM,
            Utility.Evade, FightMove.CloseM);
        public static readonly CombatStyle Huntress = new CombatStyle("Huntress", 16, 28, Utility.Evade, 12,
            bossFirst: true, retreatAt: .45);

        static readonly Dictionary<string, CombatStyle> Bodies = new Dictionary<string, CombatStyle>(StringComparer.Ordinal)
        {
            ["CommandoBody"] = Commando,
            ["HuntressBody"] = Huntress,
            ["MercBody"] = new CombatStyle("Mercenary", 1.5, 4, Utility.Evade, 14, specialRange: 12),
            ["LoaderBody"] = new CombatStyle("Loader", 1, 4, Utility.Engage, 18),
            ["CrocoBody"] = new CombatStyle("Acrid", 2, 5, Utility.Evade, 12, bossFirst: true),
            ["FalseSonBody"] = new CombatStyle("False Son", 2, 5.5, Utility.Engage, 13, bossFirst: true),
            ["DrifterBody"] = new CombatStyle("Drifter", 1, 4.5, Utility.Manual),
            ["AcolyteBody"] = new CombatStyle("Acolyte", 1, 3.5, Utility.Engage, 12, retreatAt: .48),
            ["Bandit2Body"] = new CombatStyle("Bandit", 6, 15, Utility.Evade, 6, specialRange: 25),
            ["CaptainBody"] = new CombatStyle("Captain", 10, 20, Utility.Manual),
            ["EngiBody"] = new CombatStyle("Engineer", 14, 26, Utility.Defend, bossFirst: true),
            ["MageBody"] = new CombatStyle("Artificer", 18, 32, Utility.Manual, specialRange: 15, retreatAt: .45),
            ["ToolbotBody"] = new CombatStyle("MUL-T", 8, 19, Utility.Evade, 5),
            ["TreebotBody"] = new CombatStyle("REX", 13, 26, Utility.Defend, bossFirst: true, retreatAt: .48),
            ["RailgunnerBody"] = new CombatStyle("Railgunner", 22, 38, Utility.Evade, 10, bossFirst: true, retreatAt: .45),
            ["VoidSurvivorBody"] = new CombatStyle("Void Fiend", 10, 23, Utility.Evade, 7),
            ["ChefBody"] = new CombatStyle("CHEF", 7, 17, Utility.Evade, 6),
            ["SeekerBody"] = new CombatStyle("Seeker", 11, 22, Utility.Manual, retreatAt: .45),
            ["DroneTechBody"] = new CombatStyle("Operator", 17, 30, Utility.Evade, 10, bossFirst: true),
            ["Enforcer2Body"] = new CombatStyle("Enforcer", 8, 18, Utility.Engage, 22, specialRange: 8)
        };

        public static CombatStyle For(string body)
        {
            return body != null && Bodies.TryGetValue(body, out var style) ? style : Commando;
        }

        public bool Melee => Far <= 6;

        // The Mercenary replay crossed over 40 m during a single escape. Probe the
        // movement and aim directions before tapping a long travel skill.
        public double UtilityLook => Melee ? 44 : this == Huntress ? 24 : FightMove.EdgeLookM;

        public bool UseUtility(double metres, bool retreat, double hp)
        {
            // Never use an offensive or multi-step utility as an escape.
            if (utility == Utility.Manual) return false;
            bool escape = retreat || hp < FightMove.DodgeHp;
            if (utility == Utility.Defend) return escape;
            if (utility == Utility.Engage) return !escape && metres > Far && metres <= utilityRange;
            if (escape) return true;
            if (Melee) return metres > Far && metres <= utilityRange;
            return metres > 0 && metres < utilityRange;
        }

        public bool SpecialFirst(double metres, bool boss)
        {
            return (specialRange > 0 && metres <= specialRange) || (boss && bossFirst);
        }

        public override string ToString() => Name;
    }
}
