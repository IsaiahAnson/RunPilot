using System;

namespace RunPilot.Core
{
    /// <summary>What the autopilot knows about a fight this tick. Distances are metres, now is game seconds.
    /// zoneRadius is 0 when no teleporter zone holds the body.</summary>
    public struct FightView
    {
        public CombatStyle style;
        public Danger danger;
        public double dist, hpFrac, now;
        // Distance including height, to the visible surface for melee when available.
        public double targetDistance;
        public bool obstructed, utilityReady, retreat, specialReady, secondaryReady;
        public double zoneRadius, zoneDist;
        /// <summary>The ground drops away within FightMove.EdgeLookM along the way it is moving.</summary>
        public bool edgeAhead;
        public bool airTarget;
        public double height, alignment;
    }

    /// <summary>How to move in a fight. strafe is -1 or 1 (sideways around the enemy) or 0; radial is 1 toward
    /// the enemy, -1 away, 0 hold. toZone means the only move is back to the middle of the teleporter zone.</summary>
    public struct FightStep
    {
        public int strafe, radial;
        public bool toZone, jump, dodge, sprint, fire, airDash;
    }

    /// <summary>The autopilot's fight movement (issue 37): never stand still. It circles the enemy at a middle
    /// range, turns round at walls and cliffs, jumps when something is close, dodges with the utility skill,
    /// and runs when it is badly hurt. One object per autopilot run; it remembers its strafe side.</summary>
    public sealed class FightMove
    {
        /// <summary>The range band it holds: closer than NearM it backs off, farther than FarM it closes in.</summary>
        public const double NearM = 12, FarM = 25;
        /// <summary>An enemy this close is worth the dodge.</summary>
        public const double CloseM = 8;
        /// <summary>Upper limit for an ordinary sprint away from a nearby enemy.</summary>
        public const double FleeM = 20;
        /// <summary>Below this health the dodge is used whenever it is ready.</summary>
        public const double DodgeHp = 0.5;
        public const double FlipEveryS = 6, BlockedFlipS = 0.75, JumpEveryS = 1.5, DodgeEveryS = 1;
        /// <summary>Past this share of the teleporter zone's radius it goes back toward the middle.</summary>
        public const double ZoneEdge = 0.7;
        /// <summary>How far ahead it looks for a ledge before a jump or a dodge, and the drop that counts as one.
        /// A dodge left the ground at 34 m/s and a jump carries a strafe 10 m: both took it off the stage 2
        /// teleporter's plateau in the middle of a charge.</summary>
        public const double EdgeLookM = 16, EdgeDropM = 6;

        int side = 1;
        double lastFlip, lastJump = double.NegativeInfinity, lastDodge = double.NegativeInfinity;
        bool started;

        public FightStep Next(in FightView v)
        {
            if (!started) { started = true; lastFlip = v.now; }
            var s = new FightStep();
            var style = v.style ?? CombatStyle.Commando;

            // A wall or a cliff turns it round at once, but not back and forth every tick.
            if (v.now - lastFlip >= (v.obstructed ? BlockedFlipS : FlipEveryS))
            {
                side = -side;
                lastFlip = v.now;
            }

            double reach = v.targetDistance > 0 ? v.targetDistance : v.dist;
            bool overhead = style.Melee && reach > style.Far && v.dist < style.Far;
            double utilityDistance = style.Melee && !v.retreat ? reach : v.dist;
            // Use Shift toward an elevated flyer only after the aim catches up.
            // For a tall grounded enemy keep the ordinary contact-range rule.
            bool flyer = v.airTarget && style.Name == "Mercenary" && style.Melee && v.height >= 2.5 && !v.retreat;
            bool engage = flyer
                ? v.hpFrac >= .60 && v.danger == Danger.None && v.alignment >= .985 &&
                    reach > style.Far && reach <= 20 && (v.zoneRadius <= 0 || v.zoneDist <= v.zoneRadius * ZoneEdge)
                : !overhead && style.UseUtility(utilityDistance, v.retreat, v.hpFrac);
            if (!v.edgeAhead && v.utilityReady && engage && v.now - lastDodge >= DodgeEveryS)
            {
                s.dodge = true;
                s.airDash = flyer;
                lastDodge = v.now;
            }
            if (!s.airDash && !v.edgeAhead && !overhead && v.dist > 0 && v.dist < style.Near && v.now - lastJump >= JumpEveryS)
            {
                s.jump = true;
                lastJump = v.now;
            }

            if (v.retreat)
            {
                // Cross a Titan beam. Open distance from a Vagrant charging its nova.
                // Once a mobile ranged survivor has room to shoot, kite sideways.
                // Running farther makes the primary lose its target during recovery.
                bool hasRoom = style.FireRetreat && !style.Melee && v.dist >= style.Far * .85;
                s.radial = v.danger == Danger.Laser || (v.danger == Danger.None && hasRoom) ? 0 : -1;
                s.strafe = v.danger == Danger.Nova ? 0 : side;
                // Huntress can keep moving while attacking. Facing away for the whole
                // retreat used up the boss windup without returning fire. A route to
                // actual cover can still ask for a sprint in the game adapter.
                // A melee survivor cannot shake a close pursuer by withholding every
                // attack. Strike while backing away, without chasing or interrupting a warning.
                // An equipped ranged skill can answer a pursuer beyond the primary
                // band. Resume sprinting as soon as that skill goes on cooldown.
                bool ranged = style.RangedReady(v.secondaryReady, v.specialReady);
                bool counter = style.Melee && reach > 0 && (reach <= style.Far || ranged) && v.danger == Danger.None;
                double flee = !style.Melee && style.Band == AttackRange.Ranged ? Math.Min(FleeM, style.Near) : FleeM;
                s.sprint = !style.FireRetreat && !counter && (v.danger != Danger.None || v.dist < flee);
                s.fire = !s.sprint;
                return s;
            }

            s.fire = true;
            if (v.zoneRadius > 0 && v.zoneDist > v.zoneRadius * ZoneEdge)
            {
                s.toZone = true;
                return s;
            }
            s.strafe = side;
            s.radial = v.dist < style.Near ? -1 : v.dist > style.Far ? 1 : 0;
            // A melee survivor closes straight in instead of orbiting just out of reach.
            if (s.radial > 0 && style.Melee)
            {
                if (reach <= style.Far) s.radial = 0;
                else s.strafe = 0;
            }
            return s;
        }
    }
}
