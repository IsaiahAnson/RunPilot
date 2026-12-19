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
        bool fighting, fallback, plannedDrop, sawEdge;
        EdgeAction correction;
        Vector3 requested, intent;
        Vector3? waypoint, dropLanding;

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
            waypoint = !fight && walking ? nav.Waypoint : null;
            dropLanding = plannedDrop ? nav.DropLanding : null;
            sawEdge = fight ? mover.LastEdge : correction != EdgeAction.Clear;
        }

        public bool Redirected => correction != EdgeAction.Clear;

        public void WriteDeparture(JsonWriter w, string source, Vector3? linkEnd)
        {
            w.Name("jumpSource"); w.Value(source);
            if (linkEnd.HasValue) { w.Name("linkEnd"); EventHooks.Vec(w, linkEnd.Value); }
            // The agent may have advanced by takeoff. A jump uses the target at
            // the tap. A verified descent uses the ground found by the probe.
            var expected = source == "link" ? linkEnd : dropLanding ?? waypoint;
            if (expected.HasValue) { w.Name("expectedY"); w.Value(System.Math.Round(expected.Value.y, 2)); }
        }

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
            if (waypoint.HasValue) { w.Name("waypoint"); EventHooks.Vec(w, waypoint.Value); }
            if (!fighting)
            {
                w.Name("fallback"); w.Value(fallback);
                w.Name("plannedDrop"); w.Value(plannedDrop);
            }
        }
    }
}
