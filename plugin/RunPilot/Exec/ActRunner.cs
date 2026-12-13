using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Runs an act job's steps in order (PROTOCOL 4.1). The job holds input from its first step to its
    /// finally, which lets go of every button, the move and the look, however the job ends: done, failed, cancelled,
    /// timed out, or its lease gone. move_to and interact walk with the Navigator (Auto/Walks.cs).</summary>
    internal static class ActRunner
    {
        const int MaxSteps = 200;
        const double SeenS = 2;

        sealed class Cursor { public long Seq; }

        /// <summary>Request thread: the checks that need no game state.</summary>
        public static IEnumerator Start(List<ActStep> steps)
        {
            if (steps.Count == 0) throw new ApiException(ErrorKind.InvalidRequest, "steps is empty");
            if (steps.Count > MaxSteps) throw new ApiException(ErrorKind.InvalidRequest, "steps has " + steps.Count + " steps; at most " + MaxSteps);
            var looks = new LookSpec[steps.Count];
            for (int i = 0; i < steps.Count; i++)
            {
                var s = steps[i];
                if (s.Kind == "look")
                {
                    var reader = new ArgReader(s.Look, "act step " + i + " look");
                    looks[i] = LookSpec.Read(reader);
                    reader.Done();
                }
            }
            return Run(steps, looks);
        }

        static IEnumerator Run(List<ActStep> steps, LookSpec[] looks)
        {
            var results = new JsonArray();
            var cursor = new Cursor { Seq = Events.Ring.LastSeq };
            VirtualInput.Take();
            VirtualInput.Hold();
            try
            {
                for (int i = 0; i < steps.Count; i++)
                {
                    var r = new JsonObject();
                    r["step"] = new JsonNumber(i);
                    r["kind"] = new JsonString(steps[i].Kind);
                    // Disposed on every way out, so a step's own finally (a walk's navigation agent) always runs.
                    var step = Step(i, steps[i], looks[i], r, cursor);
                    try { while (step.MoveNext()) yield return step.Current; }
                    finally { (step as IDisposable)?.Dispose(); }
                    results.Add(r);
                    var progress = new JsonObject();
                    progress["done"] = new JsonNumber(i + 1);
                    progress["of"] = new JsonNumber(steps.Count);
                    yield return new JobProgress(progress, goOn: steps[i].EndsClean);
                }
            }
            finally
            {
                VirtualInput.ReleaseAll();
                VirtualInput.Unhold();
            }
            var result = new JsonObject();
            result["steps"] = results;
            yield return result;
        }

        static IEnumerator Step(int i, ActStep s, LookSpec look, JsonObject r, Cursor cursor)
        {
            string at = "step " + i.ToString(CultureInfo.InvariantCulture) + ": ";
            var buttons = VirtualInput.Buttons;
            switch (s.Kind)
            {
                case "hold":
                    buttons.Hold(s.Button);
                    if (s.ForS > 0)
                    {
                        yield return Wait.Game(s.ForS, 3 * s.ForS + 5);
                        buttons.Release(s.Button);
                    }
                    break;

                case "tap":
                    buttons.Tap(s.Button);
                    yield return Wait.Until(() => !buttons.Pending(s.Button), SeenS, at + "the game to read the tap (is the button held, or no player polling input?)");
                    yield return Wait.Frames(1);
                    break;

                case "release":
                    if (s.ReleaseAll) VirtualInput.ReleaseAll();
                    else buttons.Release(s.Button);
                    break;

                case "move":
                    VirtualInput.SetMove(s.X, s.Y);
                    if (s.ForS > 0)
                    {
                        yield return Wait.Game(s.ForS, 3 * s.ForS + 5);
                        VirtualInput.SetMove(0, 0);
                    }
                    break;

                case "look":
                {
                    var settle = InputCommands.Settle(look, r, at);
                    while (settle.MoveNext()) yield return settle.Current;
                    break;
                }

                case "move_to":
                case "interact":
                {
                    var walk = s.Kind == "move_to" ? Walks.MoveTo(i, s, r) : Walks.Interact(i, s, r);
                    try { while (walk.MoveNext()) yield return walk.Current; }
                    finally { (walk as IDisposable)?.Dispose(); }
                    break;
                }

                case "choose":
                    Choose(i, s.Choose, r);
                    yield return Wait.Frames(1);
                    break;

                case "wait":
                    if (s.Wait.Has("s"))
                    {
                        double seconds = s.Wait.Num("s");
                        yield return Wait.Game(seconds, 3 * seconds + 5);
                    }
                    else if (s.Wait.Has("frames")) yield return Wait.Frames((int)s.Wait.Int("frames"));
                    else yield return Wait.Ticks((int)s.Wait.Int("ticks"));
                    break;

                case "wait_for" when s.Until != null:
                {
                    var until = Conditions.Until(s.Until, r, text => Fail(i, ErrorKind.Timeout, text));
                    while (until.MoveNext()) yield return until.Current;
                    break;
                }

                case "wait_for":
                {
                    string kind = s.WaitFor.Str("event");
                    var match = s.WaitFor.Obj("match");
                    double timeoutS = s.WaitFor.Num("timeout_s", 0);
                    long deadline = timeoutS > 0 ? Clock.Ms + (long)(timeoutS * 1000) : long.MaxValue;
                    var kinds = new HashSet<string>(StringComparer.Ordinal) { kind };
                    long seen = -1;
                    EventRecord found = null;
                    while (found == null)
                    {
                        long last = Events.Ring.LastSeq;
                        if (last != seen)
                        {
                            seen = last;
                            foreach (var e in Events.Ring.Read(cursor.Seq, kinds, 256).Items)
                            {
                                cursor.Seq = e.Seq;
                                if (!Matches(e.Data as JsonObject, match)) continue;
                                found = e;
                                break;
                            }
                        }
                        if (found != null) break;
                        if (Clock.Ms > deadline)
                            throw Fail(i, ErrorKind.Timeout, "waited " + timeoutS.ToString("0.###", CultureInfo.InvariantCulture) + " s for event " + kind);
                        yield return null;
                    }
                    r["seq"] = new JsonNumber(found.Seq);
                    r["frame"] = new JsonNumber(found.Frame);
                    r["t"] = new JsonNumber(Math.Round(found.T, 3));
                    break;
                }

                case "key_item_cycle":
                    buttons.CycleKeyItem(s.Cycle);
                    yield return Wait.Until(() => buttons.PendingCycles == 0, SeenS, at + "the game to read the key-item axis");
                    yield return Wait.Frames(1);
                    break;

                default:
                    throw Fail(i, ErrorKind.InvalidRequest, "unknown step kind " + s.Kind);
            }
        }

        /// <summary>True when every member of match equals the event's member of that name (compared as JSON).</summary>
        static bool Matches(JsonObject data, JsonObject match)
        {
            if (match == null) return true;
            if (data == null) return match.Count == 0;
            foreach (string key in match.Keys)
                if (!data.Has(key) || Json.Write(data[key]) != Json.Write(match[key])) return false;
            return true;
        }

        /// <summary>Picks an option of the choice the player has open (a command essence, a void potential).</summary>
        static void Choose(int i, int index, JsonObject r)
        {
            var master = GameReads.FirstLocalUser()?.cachedMaster;
            PickupPickerController open = null;
            foreach (var picker in InstanceTracker.GetInstancesList<PickupPickerController>())
            {
                if (picker == null) continue;
                var prompt = picker.GetComponent<NetworkUIPromptController>();
                if (prompt != null && master != null && prompt.currentParticipantMaster == master)
                {
                    open = picker;
                    break;
                }
            }
            if (open == null) throw Fail(i, ErrorKind.PreconditionFailed, "no choice is open for the player");
            var options = open.options;
            if (index >= options.Length)
                throw Fail(i, ErrorKind.InvalidRequest, "choose.index " + index + " is past the " + options.Length + " options");
            if (!options[index].available) throw Fail(i, ErrorKind.PreconditionFailed, "option " + index + " isn't available");
            var def = PickupCatalog.GetPickupDef(options[index].pickup.pickupIndex);
            open.SubmitChoice(index);
            r["index"] = new JsonNumber(index);
            r["pickup"] = new JsonString(def != null ? def.internalName : "");
            r["options"] = new JsonNumber(options.Length);
        }

        internal static ApiException Fail(int i, ErrorKind kind, string detail)
        {
            var data = new JsonObject();
            data["step"] = new JsonNumber(i);
            return new ApiException(kind, "step " + i.ToString(CultureInfo.InvariantCulture) + ": " + detail, kind == ErrorKind.PreconditionFailed, data);
        }
    }
}
