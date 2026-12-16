using System;

namespace RunPilot.Core
{
    public enum Danger { None, Nova, Laser }

    /// <summary>State lives for one body on one stage. All clocks are game seconds.</summary>
    public sealed class Recovery
    {
        const double SightGraceS = 2, RecoveredHp = 0.60;
        double lastSeen, previousHp, previousAt, holdUntil, lastLoss, lastInterval;
        bool active;

        public string Reason { get; private set; }
        bool rejoining;

        // On snowyforest the pilot fled to 3.58 radii while the charge sat at 26%.
        // Bound the retreat and shoot on the way back. An active windup still wins.
        public bool Rejoin(in WorldView v, Danger danger)
        {
            if (v.tpState != TpState.Charging || v.inZone || !v.recovering) rejoining = false;
            else if (v.zoneFrac > 1.15) rejoining = true;
            return rejoining && danger == Danger.None;
        }

        public bool Note(double now, double hp, bool enemy, Danger danger, CombatStyle style)
        {
            // Two consecutive health drops predict only the next half second.
            // A heal, a pause, or a gap in sight invalidates the earlier sample.
            double interval = now - previousAt;
            double loss = enemy && interval > 0 && interval <= .6 ? previousHp - hp : 0;
            double threshold = (style ?? CombatStyle.Commando).RetreatAt;
            bool burst = loss >= .18 && hp < .70;
            bool pressure = loss > 0 && lastLoss > 0 && hp < .70 && loss + lastLoss >= .12 &&
                hp - .5 * (loss + lastLoss) / System.Math.Max(.5, interval + lastInterval) < threshold;
            lastLoss = loss;
            lastInterval = interval;
            previousAt = now;
            previousHp = hp;
            if (enemy) lastSeen = now;
            if (!enemy && now - lastSeen > SightGraceS) active = false;
            else if (enemy && danger != Danger.None)
            {
                active = true;
                Reason = danger.ToString();
                holdUntil = now + 0.75;
            }
            else if (enemy && (burst || pressure || hp < threshold))
            {
                active = true;
                Reason = burst ? "burst" : pressure ? "pressure" : "health";
                holdUntil = now + 1.5;
            }
            else if (hp >= RecoveredHp && now >= holdUntil) active = false;
            if (!active) Reason = null;
            return active;
        }
    }

    public static class Escape
    {
        // A roll meets the wall. An upward dash can clear it, so a long
        // dash still needs floor samples on the far side.
        public static bool WallEndsProbe(double distance) => distance < 40;
        // Allow two planning intervals and a body-length margin for momentum.
        public static double Probe(double speed) => Math.Clamp(2 + .30 * speed, 4, FightMove.EdgeLookM);
        // A fixed destination is not proof of a usable route. At Wetland Aspect
        // the unplanned walk lost ground even while slowing to 1.67 m/s (#131).
        public static bool GuardWalk(bool fixedGoal, bool grounded, double jump, bool routed = true, bool dropping = false) =>
            grounded && jump <= 0 && !dropping && (!fixedGoal || !routed);
        public static bool CanSprint(bool fallback, bool dropping, double jump) => !fallback || dropping || jump > 0;
        public const double MinDrift = 1;
        public static bool Brake(double speed, bool driftingOff, bool grounded) =>
            grounded && speed > MinDrift && driftingOff;
        public static bool CounterDash(CombatStyle style, double metres, Danger danger, bool clear) =>
            clear && danger == Danger.None && style.Melee && metres > 0 && metres <= style.Far;
        public static bool SeekCover(bool retreat, Danger danger) =>
            retreat && (danger == Danger.Nova || danger == Danger.Laser);

        // Ordinary shelter changes the route, not the attack decision. During a
        // warning turn toward the refuge to sprint. A dash could overshoot either.
        public static FightStep Shelter(FightStep step, Danger danger)
        {
            if (danger != Danger.None)
            {
                step.sprint = true;
                step.fire = false;
            }
            step.dodge = step.jump = false;
            return step;
        }

        // Compare short walks on the same floor. Positive alignment follows the planned
        // dodge. Room is distance to the nearest other enemy at the destination.
        public static double Score(Danger danger, bool sheltered, double alignment, double gain, double room, double zone)
        {
            if (danger == Danger.None && (alignment < 0 || gain < -1)) return double.NegativeInfinity;
            if (room < 2 || (!sheltered && (alignment < .25 || (danger == Danger.Nova && gain <= 0))))
                return double.NegativeInfinity;
            double cover = danger == Danger.None ? 3 : 12;
            return (sheltered ? cover : 0) + 4 * alignment + Math.Clamp(gain, -6, 6) * .3
                - Math.Max(0, 10 - room) - 10 * Math.Max(0, zone - .8);
        }

        // A flat or gently sloping alternative is better than continuing over a known drop.
        public static int Turn(bool aheadClear, bool leftClear, bool rightClear, bool backClear, double leftBias = 0)
        {
            if (aheadClear) return 0;
            if (rightClear && (!leftClear || leftBias < 0)) return -90;
            return leftClear ? 90 : backClear ? 180 : -1;
        }
    }
}
