using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Keep the last grounded command. A new goal or in-air input on the first
    /// airborne frame cannot explain the step which took us over the edge.</summary>
    internal struct GroundTrace
    {
        Goal goal;
        FightStep step;
        bool fighting, fallback, plannedDrop, sawEdge, pursuit, keptSide;
        EdgeAction correction;
        Vector3 requested, intent;

        public void Capture(Goal current, bool fight, bool walking, FightMover mover, Navigator nav)
        {
            goal = current;
            fighting = fight;
            step = mover.LastStep;
            correction = fight ? mover.Correction : nav.Correction;
            requested = fight ? mover.Requested : nav.Requested;
            intent = fight ? new Vector3((float)mover.LastMove.X, 0, (float)mover.LastMove.Z) : nav.LastMove;
            fallback = !fight && walking && nav.Fallback;
            plannedDrop = !fight && walking && nav.PlannedDrop;
            pursuit = !fight && walking && nav.GuardedPursuit;
            keptSide = pursuit && nav.KeptSide;
            sawEdge = fight ? mover.LastEdge : correction != EdgeAction.Clear;
        }

        public bool Redirected => correction != EdgeAction.Clear;

        public void Write(JsonWriter w)
        {
            string how = !fighting ? "walk" : step.toZone ? "toZone" :
                (step.radial > 0 ? "in" : step.radial < 0 ? "out" : "hold") + (step.strafe != 0 ? "+strafe" : "");
            w.Name("goal"); w.Value(goal.ToString());
            w.Name("move"); w.Value(how);
            w.Name("requested"); EventHooks.Vec(w, requested);
            w.Name("intent"); EventHooks.Vec(w, intent);
            w.Name("redirected"); w.Value(Redirected);
            w.Name("correction"); w.Value(correction.ToString());
            w.Name("sawEdge"); w.Value(sawEdge);
            if (!fighting)
            {
                w.Name("fallback"); w.Value(fallback);
                w.Name("plannedDrop"); w.Value(plannedDrop);
                w.Name("pursuit"); w.Value(pursuit);
                if (pursuit) { w.Name("keptSide"); w.Value(keptSide); }
            }
        }
    }
}
