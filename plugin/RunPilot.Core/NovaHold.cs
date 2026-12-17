using System;

namespace RunPilot.Core
{
    /// <summary>A brief stop after reaching a selected shelter. A later sighting cannot renew it.</summary>
    public sealed class NovaHold
    {
        public const float WalkSeconds = 1.2f;
        public bool Active { get; private set; }
        double arriveBy, leaveBy, hp;

        public void Plan(double now, double expectedEnd)
        {
            Active = false;
            arriveBy = now + WalkSeconds;
            leaveBy = expectedEnd;
        }

        public void Clear() { Active = false; arriveBy = leaveBy = 0; }

        public bool Hold(double now, bool safe, in WorldView view, Goal goal, Danger warning)
        {
            if (!Active && now >= arriveBy) return false;
            if (!safe || !(now < leaveBy) || warning != Danger.None || view.tpState != TpState.Charging ||
                (goal != Goal.Retreat && goal != Goal.Fight && goal != Goal.HoldZone) ||
                (view.enemiesInRange > 0 && view.nearestEnemyDist <= FightMove.CloseM) ||
                !(view.hpFrac > 0) || (Active && view.hpFrac < hp - .05))
            {
                if (Active) Clear();
                return false;
            }
            if (!Active)
            {
                leaveBy = Math.Min(leaveBy, now + 2);
                hp = view.hpFrac;
                Active = true;
            }
            return true;
        }
    }
}
