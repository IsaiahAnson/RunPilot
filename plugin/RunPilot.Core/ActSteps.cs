using System;
using System.Collections.Generic;
using System.Globalization;

namespace RunPilot.Core
{
    /// <summary>One act step (PROTOCOL 4.1). Kind says which fields are set; the rest keep their defaults.</summary>
    public sealed class ActStep
    {
        /// <summary>hold, tap, release, move, move_to, look, interact, choose, wait, wait_for or key_item_cycle.</summary>
        public string Kind;

        /// <summary>hold, tap and release, unless ReleaseAll.</summary>
        public Btn Button;

        /// <summary>release "all".</summary>
        public bool ReleaseAll;

        /// <summary>hold and move: seconds. 0 when absent, which keeps it going until a release or the job's end.</summary>
        public double ForS;

        /// <summary>move: camera-relative axes from -1 to 1, x right and y forward.</summary>
        public double X, Y;

        /// <summary>move_to and interact: how close counts as there, and the step's own timeout
        /// (0 when absent: only the job's deadline applies).</summary>
        public double WithinM = ActSteps.DefaultWithinM, TimeoutS;

        /// <summary>key_item_cycle: 1 (next) or -1 (prev).</summary>
        public int Cycle;

        /// <summary>The step's object for look, move_to, interact, wait_for and wait: checked here, resolved by the runner.</summary>
        public JsonObject Look, MoveTo, Interact, WaitFor, Wait;

        /// <summary>wait_for a condition instead of an event (then WaitFor is null).</summary>
        public UntilSpec Until;

        /// <summary>True when the next step may start in the frame this one ended in: it waited, and it left no press,
        /// release or menu choice behind that the game still has to see on a frame of its own.</summary>
        public bool EndsClean
        {
            get { return Kind == "wait" || Kind == "wait_for" || Kind == "look" || Kind == "move_to" || (Kind == "move" && ForS > 0); }
        }

        /// <summary>choose: the option's index.</summary>
        public int Choose;
    }

    /// <summary>Checks an act request's steps. Every refusal is InvalidRequest naming the step's index, with data {step, field?}.</summary>
    public static class ActSteps
    {
        /// <summary>True when an interact event proves the interact step used its own target: the player did it,
        /// and the event's object id is one of the target's (the object itself, or the parent or child that
        /// carries the interaction).</summary>
        public static bool OwnInteract(JsonValue data, ICollection<int> targetIds)
        {
            if (!(data is JsonObject o) || !o.Bool("player") || !(o["id"] is JsonNumber id)) return false;
            return targetIds != null && id.Value == Math.Floor(id.Value) && targetIds.Contains((int)id.Value);
        }

        public const double DefaultWithinM = 2;

        /// <summary>A move_to or interact step's timeout_s when the step gives none, in real seconds. The bridge
        /// adds the same number to the act call's deadline (steps.WALK_TIMEOUT_S; a bridge test compares them).</summary>
        public const double DefaultWalkTimeoutS = 120;

        static readonly string[] Kinds = { "hold", "tap", "release", "move", "move_to", "look", "interact", "choose", "wait", "wait_for", "key_item_cycle" };
        static readonly string KindList = string.Join(", ", Kinds);

        public static List<ActStep> Parse(JsonArray steps)
        {
            if (steps == null) throw new ApiException(ErrorKind.InvalidRequest, "steps must be an array of step objects");
            var list = new List<ActStep>(steps.Count);
            for (int i = 0; i < steps.Count; i++) list.Add(ParseStep(i, steps[i]));
            return list;
        }

        static ActStep ParseStep(int i, JsonValue value)
        {
            var o = value as JsonObject;
            if (o == null) throw Fail(i, "a step is an object such as {\"tap\": \"jump\"}", null);

            string kind = null;
            foreach (string key in o.Keys)
            {
                if (Array.IndexOf(Kinds, key) >= 0)
                {
                    if (kind != null) throw Fail(i, "one kind per step, but it has '" + kind + "' and '" + key + "'", key);
                    kind = key;
                }
                else if (key != "for_s" && key != "within_m" && key != "timeout_s")
                {
                    throw Fail(i, "unknown step kind or field '" + Shown(key) + "'; kinds: " + KindList, Shown(key));
                }
            }
            if (kind == null) throw Fail(i, "no step kind; kinds: " + KindList, null);

            bool timed = kind == "hold" || kind == "move";
            bool walks = kind == "move_to" || kind == "interact";
            foreach (string key in o.Keys)
            {
                if (key == "for_s" && !timed)
                    throw Fail(i, "'for_s' is not a field of a " + kind + " step (only hold and move take it)", key);
                if ((key == "within_m" || key == "timeout_s") && !walks)
                    throw Fail(i, "'" + key + "' is not a field of a " + kind + " step (only move_to and interact take it)", key);
            }

            var step = new ActStep { Kind = kind };
            if (timed && o.Has("for_s")) step.ForS = Positive(i, o, null, "for_s");
            if (walks && o.Has("within_m")) step.WithinM = Positive(i, o, null, "within_m");
            if (walks) step.TimeoutS = o.Has("timeout_s") ? Positive(i, o, null, "timeout_s") : DefaultWalkTimeoutS;

            JsonValue v = o[kind];
            switch (kind)
            {
                case "hold":
                case "tap":
                    step.Button = Button(i, kind, v);
                    break;

                case "release":
                    if (v is JsonString all && string.Equals(all.Value, "all", StringComparison.OrdinalIgnoreCase)) step.ReleaseAll = true;
                    else step.Button = Button(i, kind, v);
                    break;

                case "move":
                {
                    var m = Fields(i, kind, v, "x", "y");
                    step.X = Axis(i, m, "x");
                    step.Y = Axis(i, m, "y");
                    break;
                }

                case "move_to":
                {
                    var m = Fields(i, kind, v, "target", "point");
                    if (m.Has("target") == m.Has("point")) throw Fail(i, "move_to takes one of target or point", kind);
                    if (m.Has("target")) NonEmpty(i, m, kind, "target");
                    else Point(i, m, kind);
                    step.MoveTo = m;
                    break;
                }

                case "look":
                {
                    var l = Fields(i, kind, v, "target", "point", "yaw", "pitch", "track");
                    int sources = (l.Has("target") ? 1 : 0) + (l.Has("point") ? 1 : 0) + (l.Has("yaw") || l.Has("pitch") ? 1 : 0);
                    if (sources != 1) throw Fail(i, "look takes one of target, point, or yaw and pitch", kind);
                    if (l.Has("target")) NonEmpty(i, l, kind, "target");
                    if (l.Has("point")) Point(i, l, kind);
                    if (l.Has("yaw")) Number(i, l, kind, "yaw");
                    if (l.Has("pitch")) Number(i, l, kind, "pitch");
                    if (l.Has("track") && !(l["track"] is JsonBool)) throw Fail(i, "look.track must be true or false", "look.track");
                    step.Look = l;
                    break;
                }

                case "interact":
                {
                    var t = Fields(i, kind, v, "target");
                    NonEmpty(i, t, kind, "target");
                    step.Interact = t;
                    break;
                }

                case "choose":
                {
                    var c = Fields(i, kind, v, "index");
                    step.Choose = (int)Whole(i, c, kind, "index", 0);
                    break;
                }

                case "wait":
                {
                    var w = Fields(i, kind, v, "s", "frames", "ticks");
                    int units = (w.Has("s") ? 1 : 0) + (w.Has("frames") ? 1 : 0) + (w.Has("ticks") ? 1 : 0);
                    if (units != 1) throw Fail(i, "wait takes one of s, frames or ticks", kind);
                    if (w.Has("s")) Positive(i, w, kind, "s");
                    else Whole(i, w, kind, w.Has("frames") ? "frames" : "ticks", 1);
                    step.Wait = w;
                    break;
                }

                case "wait_for":
                {
                    if (v is JsonObject until && UntilSpec.Is(until))
                    {
                        try { step.Until = UntilSpec.Parse(until); }
                        catch (ApiException e)
                        {
                            string arg = (e.Data as JsonObject)?.Str("arg");
                            throw Fail(i, e.Message, arg == null || arg == kind ? kind : kind + "." + arg);
                        }
                        break;
                    }
                    var w = Fields(i, kind, v, "event", "match", "timeout_s");
                    NonEmpty(i, w, kind, "event");
                    if (w.Has("match") && !(w["match"] is JsonObject)) throw Fail(i, "wait_for.match must be an object", "wait_for.match");
                    if (w.Has("timeout_s")) Positive(i, w, kind, "timeout_s");
                    step.WaitFor = w;
                    break;
                }

                case "key_item_cycle":
                    if (!(v is JsonNumber n) || (n.Value != 1 && n.Value != -1))
                        throw Fail(i, "key_item_cycle is 1 (next) or -1 (prev)", kind);
                    step.Cycle = (int)n.Value;
                    break;
            }
            return step;
        }

        static Btn Button(int i, string kind, JsonValue v)
        {
            if (!(v is JsonString s)) throw Fail(i, kind + " takes a button name; buttons: " + Btns.NameList, kind);
            if (!Btns.TryParse(s.Value, out var b)) throw Fail(i, Btns.UnknownMessage(s.Value), kind);
            return b;
        }

        /// <summary>The step's object, refusing any key but the allowed ones.</summary>
        static JsonObject Fields(int i, string kind, JsonValue v, params string[] allowed)
        {
            if (!(v is JsonObject o)) throw Fail(i, kind + " takes an object with " + string.Join(", ", allowed), kind);
            foreach (string key in o.Keys)
                if (Array.IndexOf(allowed, key) < 0)
                    throw Fail(i, "unknown field '" + Shown(key) + "' in " + kind + "; it takes " + string.Join(", ", allowed), kind + "." + Shown(key));
            return o;
        }

        static double Positive(int i, JsonObject o, string path, string key)
        {
            if (o[key] is JsonNumber n && n.Value > 0) return n.Value;
            string name = path == null ? key : path + "." + key;
            throw Fail(i, name + " must be a positive number", name);
        }

        static void Number(int i, JsonObject o, string path, string key)
        {
            if (!(o[key] is JsonNumber)) throw Fail(i, path + "." + key + " must be a number", path + "." + key);
        }

        static double Axis(int i, JsonObject m, string key)
        {
            if (!m.Has(key)) return 0;
            if (m[key] is JsonNumber n && n.Value >= -1 && n.Value <= 1) return n.Value;
            throw Fail(i, "move." + key + " must be a number from -1 to 1", "move." + key);
        }

        static long Whole(int i, JsonObject o, string path, string key, long min)
        {
            if (o[key] is JsonNumber n && n.Value == Math.Floor(n.Value) && n.Value >= min && n.Value <= int.MaxValue) return (long)n.Value;
            throw Fail(i, path + "." + key + " must be a whole number" + (min > 0 ? " above 0" : " from 0 up"), path + "." + key);
        }

        static void NonEmpty(int i, JsonObject o, string path, string key)
        {
            if (!(o[key] is JsonString s) || s.Value.Length == 0)
                throw Fail(i, path + "." + key + " must be a non-empty string", path + "." + key);
        }

        static void Point(int i, JsonObject o, string path)
        {
            bool ok = o["point"] is JsonArray a && a.Count == 3;
            if (ok)
                foreach (JsonValue x in (JsonArray)o["point"])
                    ok &= x is JsonNumber;
            if (!ok) throw Fail(i, path + ".point must be three numbers [x, y, z]", path + ".point");
        }

        static string Shown(string key)
        {
            return key.Length > 40 ? key.Substring(0, 40) + "..." : key;
        }

        static ApiException Fail(int i, string detail, string field)
        {
            var data = new JsonObject();
            data["step"] = new JsonNumber(i);
            if (field != null) data["field"] = new JsonString(field);
            return new ApiException(ErrorKind.InvalidRequest, "step " + i.ToString(CultureInfo.InvariantCulture) + ": " + detail, data: data);
        }
    }
}
