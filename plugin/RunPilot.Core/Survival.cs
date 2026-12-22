namespace RunPilot.Core
{
    public enum Danger { None, Nova, Laser }

    /// <summary>State lives for one body on one stage. All clocks are game seconds.</summary>
    public sealed class Recovery
    {
        const double SightGraceS = 2, RecoveredHp = 0.60;
        double lastSeen, previousHp, previousAt, holdUntil;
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
            bool burst = previousHp - hp >= 0.18 && now - previousAt <= 0.6 && hp < 0.70;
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
            else if (enemy && (burst || hp < (style ?? CombatStyle.Commando).RetreatAt))
            {
                active = true;
                Reason = burst ? "burst" : "health";
                holdUntil = now + 1.5;
            }
            else if (hp >= RecoveredHp && now >= holdUntil) active = false;
            if (!active) Reason = null;
            return active;
        }
    }

    public static class Escape
    {
        // Allow two planning intervals and a body-length margin for momentum.
        public static double Probe(double speed) => System.Math.Clamp(2 + .30 * speed, 4, FightMove.EdgeLookM);
        public static bool Brake(double speed, bool driftingOff, bool grounded) => grounded && speed > 1 && driftingOff;
        public static bool CounterDash(CombatStyle style, double metres, Danger danger, bool clear) =>
            clear && danger == Danger.None && style.Melee && metres > 0 && metres <= style.Far;
        // The warning can be older than the end of its charge. over: that Nova will not go off any more.
        public static bool SeekCover(bool retreat, Danger danger, bool over = false) =>
            retreat && (danger == Danger.Nova && !over || danger == Danger.Laser);

        // Ordinary shelter changes the route, not the attack decision. During a
        // warning turn toward the refuge to sprint. A dash could overshoot either.
        public static FightStep Shelter(FightStep step, Danger danger)
        {
            if (danger != Danger.None)
            {
                step.sprint = true;
                step.fire = false;
            }
            step.airDash = step.dodge = step.jump = false;
            return step;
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
