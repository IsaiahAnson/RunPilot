using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Generic Harmony method-call counter (calls.watch, calls.read, calls.window) for any Unity Mono
    /// game. Same wire format and OffLimits protection as RoR2's CallWatch, without RoR2 Wwise dependencies.</summary>
    internal static class CallWatch
    {
        const string StartedAt = "calls.watch", StoppedAt = "calls.off";

        sealed class Watched
        {
            public CallTarget Target;
            public MethodBase Method;
            public bool Short;
        }

        static readonly Harmony harmony = new Harmony(Plugin.Guid + ".calls");
        static readonly CallCounts counts = new CallCounts();
        static readonly Windows windows = new Windows(WriteContent, Events.T);
        static readonly Watched[] watched = new Watched[CallSpec.MaxMethods];
        static readonly List<KeyValuePair<string, string>> failed = new List<KeyValuePair<string, string>>();
        static readonly CounterSet counters = new CounterSet(
            (m, prefix) => harmony.Patch(m, prefix: new HarmonyMethod(prefix)),
            (m, prefix) => harmony.Unpatch(m, prefix),
            (m, prefix) => Harmony.GetPatchInfo(m)?.Prefixes.Any(p => p.PatchMethod == prefix) == true,
            (m, e) => RunPilotState.Log?.LogWarning("RunPilot: calls.watch counter on " + m.Name + " failed: " + e.GetType().Name));
        static readonly MethodInfo[] slots = Enumerable.Range(0, CallSpec.MaxMethods).Select(i => Prefix("Slot" + i)).ToArray();
        static volatile bool on;
        static string off = "nothing has been watched yet";

        public static JsonValue Watch(CallSpec spec)
        {
            Off("another set came");
            off = "the set is empty";
            Array.Clear(watched, 0, watched.Length);
            failed.Clear();
            var assemblies = AppDomain.CurrentDomain.GetAssemblies();
            foreach (var target in spec.Methods) Keep(target.As, CountMethod(target, assemblies));
            if (spec.CountSounds) Keep(CallSpec.Sounds, "the sounds preset is only available with a sound-engine adapter");
            if (spec.Methods.Length > 0)
            {
                counts.Clear();
                windows.Start(StartedAt, Events.T);
                on = true;
            }
            return Answer();
        }

        public static JsonValue Read()
        {
            var w = new JsonWriter();
            windows.Write(w, Events.T, on);
            var read = (JsonObject)Json.Parse(w.ToString());
            read["on"] = on ? JsonBool.True : JsonBool.False;
            read["off"] = on ? (JsonValue)JsonNull.Instance : new JsonString(off);
            return read;
        }

        public static void Cut(string name, double t)
        {
            if (!on) return;
            if (name == Windows.RunEnd)
            {
                on = false;
                off = "the session ended";
            }
            JsonObject closed;
            lock (counts.Gate)
            {
                try { closed = windows.Cut(name, t); }
                finally { counts.Clear(); }
            }
            Events.Emit("calls.window", w =>
            {
                foreach (var key in closed.Keys)
                {
                    w.Name(key);
                    w.Value(closed[key]);
                }
            });
        }

        public static void Off(string why)
        {
            if (on)
            {
                try { Cut(StoppedAt, Events.T); }
                catch (Exception e) { RunPilotState.Log?.LogWarning("RunPilot: calls.window failed: " + e.GetType().Name); }
                on = false;
                off = why;
            }
            counters.TakeOff(0);
        }

        public static void Tick()
        {
            if (!on && counters.Count > 0) counters.TakeOff(0);
        }

        static void Keep(string name, string why)
        {
            if (why != null) failed.Add(new KeyValuePair<string, string>(name, why));
        }

        static string CountMethod(CallTarget target, Assembly[] assemblies)
        {
            var m = CallTargets.Find(target, assemblies, OffLimits.Why, out string why);
            if (m == null) return why;
            var same = watched.FirstOrDefault(x => x != null && x.Method.Equals(m));
            if (same != null) return "it's the method that " + same.Target.As + " counts";
            var info = Harmony.GetPatchInfo(m);
            if (info != null && info.Owners.Any(o => o.StartsWith(Plugin.Guid, StringComparison.Ordinal)))
                return "RunPilot has a patch of its own on it";
            int slot = 0;
            while (slot < slots.Length && (watched[slot] != null || counters.Stuck(slots[slot]))) slot++;
            if (slot == slots.Length) return "no counter is left: an earlier one couldn't be taken off";
            bool shortOne = CallTargets.MayBeInlined(m);
            try { counters.Put(m, slots[slot]); }
            catch (Exception e) { return "Harmony can't patch it: " + FirstLine(e); }
            watched[slot] = new Watched { Target = target, Method = m, Short = shortOne };
            return null;
        }

        static string FirstLine(Exception e)
        {
            e = e.GetBaseException();
            string line = (e.Message ?? "").Split('\n')[0].Trim();
            return e.GetType().Name + ": " + (line.Length > 300 ? line.Substring(0, 300) : line);
        }

        static JsonValue Answer()
        {
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("methods");
            w.BeginArray();
            foreach (var x in watched)
            {
                if (x == null) continue;
                w.BeginObject();
                WriteName(w, x);
                w.Name("type"); w.Value(x.Target.Type);
                w.Name("method"); w.Value(x.Target.Method);
                w.Name("params");
                w.BeginArray();
                foreach (var p in x.Method.GetParameters()) w.Value(Signatures.NameOf(p.ParameterType));
                w.EndArray();
                w.EndObject();
            }
            w.EndArray();
            w.Name("sounds"); w.Value(false);
            WriteFailed(w);
            w.EndObject();
            return Json.Parse(w.ToString());
        }

        static void WriteContent(JsonWriter w)
        {
            w.Name("methods");
            w.BeginArray();
            for (int i = 0; i < watched.Length; i++)
            {
                if (watched[i] == null) continue;
                w.BeginObject();
                WriteName(w, watched[i]);
                counts.WriteCall(w, i);
                w.EndObject();
            }
            w.EndArray();
            WriteFailed(w);
            w.Name("sounds"); w.Null();
            w.Name("truncated"); w.Value(counts.Truncated);
        }

        static void WriteName(JsonWriter w, Watched x)
        {
            w.Name("as"); w.Value(x.Target.As);
            w.Name("short"); w.Value(x.Short);
        }

        static void WriteFailed(JsonWriter w)
        {
            w.Name("failed");
            w.BeginArray();
            foreach (var f in failed)
            {
                w.BeginObject();
                w.Name("as"); w.Value(f.Key);
                w.Name("why"); w.Value(f.Value);
                w.EndObject();
            }
            w.EndArray();
        }

        static MethodInfo Prefix(string name)
        {
            return typeof(CallWatch).GetMethod(name, BindingFlags.NonPublic | BindingFlags.Static);
        }

        static void Count(int slot)
        {
            if (on) counts.Call(slot, Events.T, Events.GameTime ?? double.NaN);
        }

        static void Slot0() { Count(0); }
        static void Slot1() { Count(1); }
        static void Slot2() { Count(2); }
        static void Slot3() { Count(3); }
        static void Slot4() { Count(4); }
        static void Slot5() { Count(5); }
        static void Slot6() { Count(6); }
        static void Slot7() { Count(7); }
        static void Slot8() { Count(8); }
        static void Slot9() { Count(9); }
        static void Slot10() { Count(10); }
        static void Slot11() { Count(11); }
        static void Slot12() { Count(12); }
        static void Slot13() { Count(13); }
        static void Slot14() { Count(14); }
        static void Slot15() { Count(15); }
    }
}
