using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>act's move_to and interact (PROTOCOL 4.1). Both walk with the Navigator; interact then presses the
    /// interact button the way a player does, once the game itself says the button would use the target. Nothing
    /// here calls the game's interaction methods directly.</summary>
    internal static class Walks
    {
        const double ReachWaitS = 2, CreepS = 3, CreepWithinM = 0.5, UsedWaitS = 2;

        public static IEnumerator MoveTo(int i, ActStep s, JsonObject r)
        {
            var body = Body(i);
            string label = "point";
            Func<Vector3?> goal;
            bool vanishes = false;
            if (s.MoveTo.Has("point"))
            {
                var a = (JsonArray)s.MoveTo["point"];
                var p = new Vector3((float)((JsonNumber)a[0]).Value, (float)((JsonNumber)a[1]).Value, (float)((JsonNumber)a[2]).Value);
                goal = () => p;
            }
            else
            {
                var found = SceneTargets.Resolve(s.MoveTo.Str("target"), body);
                var go = found.Object;
                label = found.Info.Name;
                vanishes = found.Info.Kind == "pickup";
                goal = () => go ? go.transform.position : (Vector3?)null;
            }

            long deadline = Deadline(s);
            long began = Clock.Ms;
            var nav = new Navigator();
            try
            {
                while (true)
                {
                    Vector3? g = goal();
                    if (g == null)
                    {
                        // A pickup that is gone was picked up on the way: that is arriving.
                        if (vanishes) { r["pickedUp"] = JsonBool.True; break; }
                        throw ActRunner.Fail(i, ErrorKind.PreconditionFailed, label + " is gone");
                    }
                    var res = nav.Step(GameReads.PlayerBody(), g.Value, s.WithinM);
                    if (res == NavResult.Arrived) break;
                    if (res == NavResult.Stuck || res == NavResult.NoPath)
                        throw ActRunner.Fail(i, ErrorKind.Timeout, (res == NavResult.NoPath ? "no path to " : "stuck on the way to ") + label + ", " + Away(g.Value) + " m away");
                    if (Clock.Ms > deadline)
                        throw ActRunner.Fail(i, ErrorKind.Timeout, "not at " + label + " after " + Num(s.TimeoutS) + " s (" + Away(g.Value) + " m away)");
                    yield return null;
                }
            }
            finally { nav.Dispose(); }
            r["target"] = new JsonString(label);
            r["tookS"] = new JsonNumber(Math.Round((Clock.Ms - began) / 1000.0, 2));
        }

        public static IEnumerator Interact(int i, ActStep s, JsonObject r)
        {
            var body = Body(i);
            var found = SceneTargets.Resolve(s.Interact.Str("target"), body);
            var go = found.Object;
            string label = found.Info.Name;
            long deadline = Deadline(s);
            long began = Clock.Ms;
            var nav = new Navigator();
            try
            {
                LookController.Aim(new LookTarget { Label = label, Point = () => go ? Center(go) : (Vector3?)null });
                // Walk until the walk arrives or the interact button would already use the target.
                bool arrived = false;
                long phaseEnd = long.MaxValue;
                double within = s.WithinM;
                while (true)
                {
                    if (!go) throw ActRunner.Fail(i, ErrorKind.PreconditionFailed, label + " is gone");
                    body = GameReads.PlayerBody();
                    if (InReach(body, go)) break;
                    var res = nav.Step(body, go.transform.position, within);
                    if (res == NavResult.Arrived && !arrived)
                    {
                        arrived = true;
                        phaseEnd = Clock.Ms + (long)(ReachWaitS * 1000);
                    }
                    else if (arrived && Clock.Ms > phaseEnd)
                    {
                        // Close, but the button still wouldn't use it: step in closer for a little while.
                        if (within > CreepWithinM)
                        {
                            within = CreepWithinM;
                            arrived = false;
                            phaseEnd = long.MaxValue;
                            deadline = Math.Min(deadline, Clock.Ms + (long)((CreepS + ReachWaitS) * 1000));
                        }
                        else throw ActRunner.Fail(i, ErrorKind.PreconditionFailed, "next to " + label + " but the interact button wouldn't use it (it would use " + BestName(body) + ")");
                    }
                    if (!arrived && (res == NavResult.Stuck || res == NavResult.NoPath))
                        throw ActRunner.Fail(i, ErrorKind.Timeout, (res == NavResult.NoPath ? "no path to " : "stuck on the way to ") + label + ", " + Away(go.transform.position) + " m away");
                    if (Clock.Ms > deadline)
                        throw ActRunner.Fail(i, ErrorKind.Timeout, "couldn't use " + label + " in time (" + Away(go.transform.position) + " m away; the interact button would use " + BestName(body) + ")");
                    yield return null;
                }
                nav.Stop();

                var interactor = body.GetComponent<InteractionDriver>().interactor;
                var able = go.GetComponent<IInteractable>();
                var state = able != null ? able.GetInteractability(interactor) : Interactability.Available;
                if (state != Interactability.Available)
                    throw ActRunner.Fail(i, ErrorKind.PreconditionFailed, label + " can't be used now (" + state + ")");

                // Only the player using this target counts: another interaction logged meanwhile is no proof. The ids
                // are read before the tap: using the target can destroy it (a pickup that is taken), and a destroyed
                // object can't be asked for its parts.
                var own = new HashSet<int> { go.GetInstanceID() };
                foreach (var part in go.GetComponentsInParent<IInteractable>()) if (part is Component c) own.Add(c.gameObject.GetInstanceID());
                foreach (var part in go.GetComponentsInChildren<IInteractable>()) if (part is Component c) own.Add(c.gameObject.GetInstanceID());
                long seq = Events.Ring.LastSeq;
                var buttons = VirtualInput.Buttons;
                buttons.Tap(Btn.Interact);
                yield return Wait.Until(() => !buttons.Pending(Btn.Interact), 2, "step " + i + ": the game to read the interact tap");
                var kinds = new HashSet<string>(StringComparer.Ordinal) { "interact" };
                long usedBy = Clock.Ms + (long)(UsedWaitS * 1000);
                bool used = false;
                while (!used && Clock.Ms <= usedBy)
                {
                    foreach (var e in Events.Ring.Read(seq, kinds, 16).Items)
                    {
                        seq = e.Seq;
                        if (ActSteps.OwnInteract(e.Data, own)) { used = true; break; }
                    }
                    if (!used) yield return null;
                }
                if (!used) throw ActRunner.Fail(i, ErrorKind.Timeout, "tapped interact at " + label + " but the game logged no interaction in " + Num(UsedWaitS) + " s");
            }
            finally
            {
                LookController.Stop();
                nav.Dispose();
            }
            r["target"] = new JsonString(label);
            r["tookS"] = new JsonNumber(Math.Round((Clock.Ms - began) / 1000.0, 2));
        }

        static CharacterBody Body(int i)
        {
            if (Time.timeScale == 0f) throw ActRunner.Fail(i, ErrorKind.PreconditionFailed, "time is paused");
            var body = GameReads.PlayerBody();
            if (body == null) throw ActRunner.Fail(i, ErrorKind.PreconditionFailed, "the player has no body");
            return body;
        }

        static long Deadline(ActStep s)
        {
            return s.TimeoutS > 0 ? Clock.Ms + (long)(s.TimeoutS * 1000) : long.MaxValue;
        }

        /// <summary>True when pressing interact now would use go: the game's own pick, by its camera ray and range.</summary>
        internal static bool InReach(CharacterBody body, GameObject go)
        {
            var best = Best(body);
            return best != null && (best == go || best.transform.IsChildOf(go.transform) || go.transform.IsChildOf(best.transform));
        }

        static GameObject Best(CharacterBody body)
        {
            var driver = body != null ? body.GetComponent<InteractionDriver>() : null;
            return driver != null ? driver.FindBestInteractableObject() : null;
        }

        static string BestName(CharacterBody body)
        {
            var best = Best(body);
            return best != null ? Snapshot.Clean(best.name) : "nothing";
        }

        internal static Vector3 Center(GameObject go)
        {
            var col = go.GetComponentInChildren<Collider>();
            return col != null ? col.bounds.center : go.transform.position + Vector3.up * 0.5f;
        }

        static string Away(Vector3 goal)
        {
            var body = GameReads.PlayerBody();
            return body != null ? Num(Math.Round(Vector3.Distance(body.footPosition, goal), 1)) : "?";
        }

        static string Num(double n) { return n.ToString("0.###", CultureInfo.InvariantCulture); }
    }
}
