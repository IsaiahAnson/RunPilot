using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    public enum AttackRange { Unknown, Melee, Close, Ranged, Long }
    public enum MovementSkill { Default, Evade, Engage, Unknown }

    /// <summary>Preferred movement bands in metres, not hard limits on a skill's reach.</summary>
    public sealed class CombatStyle
    {
        enum Utility { Evade, Engage, Defend, Manual }

        public readonly string Name;
        public readonly double Near, Far, RetreatAt;
        public readonly string Source;
        public readonly AttackRange Secondary, Special;
        public readonly bool FireRetreat;
        readonly double utilityLook;
        readonly double utilityRange, specialRange;
        readonly bool bossFirst;
        readonly Utility utility;

        CombatStyle(string name, double near, double far, Utility use, double range = 0,
                    bool bossFirst = false, double specialRange = 0, double retreatAt = AutopilotPolicy.RetreatHp,
                    bool fireRetreat = false, double look = FightMove.EdgeLookM, string source = "survivor",
                    AttackRange secondary = AttackRange.Unknown, AttackRange special = AttackRange.Unknown)
        {
            Name = name;
            Near = near;
            Far = far;
            utility = use;
            utilityRange = range;
            this.bossFirst = bossFirst;
            this.specialRange = specialRange;
            RetreatAt = retreatAt;
            Source = source;
            Secondary = secondary;
            Special = special;
            FireRetreat = fireRetreat;
            utilityLook = look;
        }

        public static readonly CombatStyle Commando = new CombatStyle("Commando", FightMove.NearM, FightMove.FarM,
            Utility.Evade, FightMove.CloseM);
        public static readonly CombatStyle Huntress = new CombatStyle("Huntress", 16, 28, Utility.Evade, 12,
            bossFirst: true, retreatAt: .45, fireRetreat: true, look: 24);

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

        public static bool Known(string body) => body != null && Bodies.ContainsKey(body);
        public string UtilityUse => utility.ToString();

        public bool Melee => Far <= 6;
        public AttackRange Band => Melee ? AttackRange.Melee : Far <= 16 ? AttackRange.Close :
            Near >= 20 ? AttackRange.Long : AttackRange.Ranged;

        // Only the primary sets the distance. A short secondary should wait for an opening,
        // not pull a ranged survivor into contact. Re-evaluate on a loadout change.
        public static CombatStyle Resolve(string body, AttackRange primary, AttackRange secondary = AttackRange.Unknown,
            AttackRange special = AttackRange.Unknown, double driverMax = 0, bool defaultPrimary = true,
            MovementSkill movement = MovementSkill.Default)
        {
            var preset = For(body);
            bool known = Known(body);
            double near = preset.Near, far = preset.Far;
            string source = known ? "survivor" : "fallback";
            // A long AI pursuit radius is not the reach of a melee attack. Only use a bounded
            // distance for an unidentified primary without a tuned default.
            bool useHint = primary == AttackRange.Unknown && (!known || !defaultPrimary) && driverMax >= 2 && driverMax <= 60;
            if (useHint)
            {
                source = "game distance";
                primary = driverMax <= 7 ? AttackRange.Melee : driverMax <= 16 ? AttackRange.Close :
                    driverMax >= 40 ? AttackRange.Long : AttackRange.Ranged;
            }
            else if (primary != AttackRange.Unknown) source = "primary";
            // A temporary override such as Huntress taking aim may replace the primary for
            // a few seconds without changing its role. Keep the tuned spacing in that case.
            bool compatible = primary == preset.Band || (primary == AttackRange.Ranged && !preset.Melee && defaultPrimary);
            if (primary != AttackRange.Unknown && (!known || useHint || !compatible))
            {
                (near, far) = primary switch
                {
                    AttackRange.Melee => (1.5, 4.0),
                    AttackRange.Close => (5.0, 14.0),
                    AttackRange.Long => (20.0, 36.0),
                    _ => (FightMove.NearM, FightMove.FarM)
                };
                if (useHint)
                {
                    far = Math.Min(far, driverMax);
                    near = Math.Min(near, far * .6);
                }
            }
            var (use, range, look) = movement switch
            {
                MovementSkill.Evade => (Utility.Evade, FightMove.CloseM, 24.0),
                MovementSkill.Engage => (Utility.Engage, 14.0, 44.0),
                MovementSkill.Default when known => (preset.utility, preset.utilityRange, preset.utilityLook),
                _ => (Utility.Manual, 0.0, FightMove.EdgeLookM)
            };
            return new CombatStyle(known ? preset.Name : "Adaptive", near, far, use, range, preset.bossFirst,
                preset.specialRange, preset.RetreatAt, preset.FireRetreat, look, source, secondary, special);
        }

        static bool InReach(AttackRange range, double metres) =>
            range == AttackRange.Melee ? metres <= 6 : range != AttackRange.Close || metres <= 16;
        // Keep the primary free on approach so an equipped ranged opener can start.
        // Check the next slot sooner for the brief period in contact.
        // A boss can be in contact while its aim point is several metres away.
        // Zero means no target to the input planner, so preserve actual overlap.
        public double Contact(double center, double? surface) =>
            Melee && surface >= 0 && surface < center ? Math.Max(.01, surface.Value) : center;

        public bool UsePrimary(double metres) => !Melee || (metres > 0 && metres <= Far);
        static bool Ranged(AttackRange skill) => skill == AttackRange.Ranged || skill == AttackRange.Long;
        public bool RangedReady(bool secondary, bool special) =>
            (secondary && Ranged(Secondary)) || (special && Ranged(Special));

        public bool CanAnswer(double metres, bool secondary, bool special) =>
            metres > 0 && (metres <= Far || (metres <= 40 && RangedReady(secondary, special)));

        public double TapInterval => Melee ? .3 : 1;
        public bool SecondaryInReach(double metres) => InReach(Secondary, metres);
        public bool SpecialInReach(double metres) => InReach(Special, metres);

        // The Mercenary replay crossed over 40 m during a single escape. Probe the
        // movement and aim directions before tapping a long travel skill.
        public double UtilityLook => Melee ? (Name == "Mercenary" ? 52 : 44) : utilityLook;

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
            // Spend a short opening on the contact skill. The ranged follow-up
            // is still usable as the target pulls away or the secondary cools down.
            if (Melee && Secondary == AttackRange.Melee && metres <= Far &&
                (Special == AttackRange.Ranged || Special == AttackRange.Long)) return false;
            return SpecialInReach(metres) && (Special == AttackRange.Melee ||
                (specialRange > 0 && metres <= specialRange) || (boss && bossFirst));
        }

        public override string ToString() => Name;
    }
}
