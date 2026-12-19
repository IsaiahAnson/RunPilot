using System;
using EntityStates.Huntress;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    internal static class HuntressTrace
    {
        // Read the player's active states. A button tap may have been rejected, and
        // a long flight can include a second skill well after the last ground input.
        public static void Observe(this ref HuntressFlight flight, LedgeFall ledge, CharacterBody body,
            EntityStateMachine[] machines, Vector3 foot, float now)
        {
            bool ballista = false, blink = false;
            foreach (var machine in machines)
            {
                if (!machine) continue;
                var state = machine.state;
                ballista |= state is BeginArrowSnipe || state is AimArrowSnipe;
                blink |= state is BlinkState;
            }
            V3? aim = null;
            if (ballista && !flight.BallistaAt.HasValue && body.inputBank)
            {
                var v = body.inputBank.aimDirection;
                aim = new V3(v.x, v.y, v.z);
            }
            flight.Sample(ledge, new V3(foot.x, foot.y, foot.z), now, ballista, blink, aim);
        }

        public static void WriteTimes(this HuntressFlight flight, JsonWriter w)
        {
            if (flight.BallistaAt.HasValue) { w.Name("ballistaAtS"); w.Value(Math.Round(flight.BallistaAt.Value, 3)); }
            if (flight.BlinkAt.HasValue) { w.Name("blinkAtS"); w.Value(Math.Round(flight.BlinkAt.Value, 3)); }
        }

        static Vector3 Vec(V3 v) => new Vector3((float)v.X, (float)v.Y, (float)v.Z);

        public static void ReportContact(this HuntressFlight flight, LedgeFall ledge, Vector3 foot, float now)
        {
            Events.Emit("autopilot.flight", w =>
            {
                flight.WriteTimes(w);
                w.Name("from"); EventHooks.Vec(w, Vec(flight.From));
                w.Name("peak"); EventHooks.Vec(w, Vec(flight.Peak));
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("airS"); w.Value(Math.Round(now - ledge.LeftAt, 2));
                w.Name("displaced"); w.Value(ledge.Displaced);
                if (ledge.ActiveFall > 0) { w.Name("fallId"); w.Value(ledge.ActiveFall); }
                if (flight.BallistaAt.HasValue)
                {
                    w.Name("ballistaFrom"); EventHooks.Vec(w, Vec(flight.BallistaFrom));
                    w.Name("ballistaLast"); EventHooks.Vec(w, Vec(flight.BallistaLast));
                    if (flight.Aim.HasValue) { w.Name("aim"); EventHooks.Vec(w, Vec(flight.Aim.Value)); }
                }
            });
        }
    }
}
