using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using RoR2.Audio;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>calls.watch (PROTOCOL section 4): a prefix that only counts, on each of up to 16 methods and on the calls
    /// that ask the sound engine for a sound. The counts go out in windows, calls.window, cut where the damage ledger's
    /// are. The prefixes have a Harmony id of their own, and with nothing watched there are none. They run on whatever
    /// thread the game calls them; everything else is the main thread's.</summary>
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
        static readonly Watched[] watched = new Watched[CallSpec.MaxMethods];            // by slot
        static readonly List<KeyValuePair<string, string>> failed = new List<KeyValuePair<string, string>>();   // name, why
        static readonly List<KeyValuePair<MethodBase, MethodInfo>> patched = new List<KeyValuePair<MethodBase, MethodInfo>>();
        static readonly HashSet<MethodInfo> stuck = new HashSet<MethodInfo>();           // prefixes that wouldn't come off
        static readonly MethodInfo[] slots = Enumerable.Range(0, CallSpec.MaxMethods).Select(i => Prefix("Slot" + i)).ToArray();
        static readonly MethodInfo soundByName = Prefix(nameof(SoundByName)), soundById = Prefix(nameof(SoundById));
        static volatile bool on;
        static bool sounds;
        static string off = "nothing has been watched yet";

        /// <summary>Replaces the whole set: the open window closes, the old counters come off and the new ones go on. A
        /// method that can't be counted doesn't stop the others. It's named with the reason, in the answer and in every
        /// window, so a check on it fails for that.</summary>
        public static JsonValue Watch(CallSpec spec)
        {
            if (Edges.Problem != null)
                throw new ApiException(ErrorKind.Internal, "no windows in this game, so calls can't be counted: " + Edges.Problem);
            Off("another set came");
            off = "the set is empty";
            Array.Clear(watched, 0, watched.Length);
            failed.Clear();
            var assemblies = AppDomain.CurrentDomain.GetAssemblies();
            foreach (var target in spec.Methods) Keep(target.As, CountMethod(target, assemblies));
            if (spec.CountSounds) Keep(CallSpec.Sounds, CountSounds());
            if (spec.Methods.Length > 0 || spec.CountSounds)
            {
                counts.Clear();
                windows.Start(StartedAt, Events.T);
                on = true;
            }
            return Answer();
        }

        /// <summary>calls.read: whether anything is counted and why not, the open window so far, and the closed ones still
        /// in memory.</summary>
        public static JsonValue Read()
        {
            var w = new JsonWriter();
            windows.Write(w, Events.T, on);
            var read = (JsonObject)Json.Parse(w.ToString());
            read["on"] = on ? JsonBool.True : JsonBool.False;
            read["off"] = on ? (JsonValue)JsonNull.Instance : new JsonString(off);
            return read;
        }

        /// <summary>Closes the open window at t: its counts go out as one calls.window event, and the next window starts at 0.
        /// With nothing watched there is no window. A run's end ends the watch.</summary>
        public static void Cut(string name, double t)
        {
            if (!on) return;
            if (name == Windows.RunEnd)
            {
                on = false;                            // a counted method may have ended the run and still be running, so
                off = "the run ended";                 // its counter comes off at the next tick, not here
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

        /// <summary>Ends the watch: the open window closes, so what was counted is on record, and every counter comes off.
        /// Only for callers outside the game's own calls.</summary>
        public static void Off(string why)
        {
            if (on)
            {
                try { Cut(StoppedAt, Events.T); }
                catch (Exception e) { EventHooks.Warn("calls.window", e); }
                on = false;
                off = why;
            }
            TakeOff(0);
        }

        /// <summary>Every fixed tick: takes off what a run's end left on.</summary>
        public static void Tick()
        {
            if (!on && patched.Count > 0) TakeOff(0);
        }

        static void Keep(string name, string why)
        {
            if (why != null) failed.Add(new KeyValuePair<string, string>(name, why));
        }

        /// <summary>Puts a counter on the method a target names. Null when it's on, else why not.</summary>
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
            while (slot < slots.Length && (watched[slot] != null || stuck.Contains(slots[slot]))) slot++;
            if (slot == slots.Length) return "no counter is left: an earlier one couldn't be taken off";
            bool shortOne = CallTargets.MayBeInlined(m);              // asked first: patching it turns inlining off
            int before = patched.Count;
            try { Patch(m, slots[slot]); }
            catch (Exception e)
            {
                TakeOff(before);
                return "Harmony can't patch it: " + FirstLine(e);
            }
            watched[slot] = new Watched { Target = target, Method = m, Short = shortOne };
            return null;
        }

        /// <summary>Puts the counters on every way to ask the sound engine for a sound, or on none. Each of them goes to the
        /// engine itself, so one sound counts once.</summary>
        static string CountSounds()
        {
            if (stuck.Contains(soundByName) || stuck.Contains(soundById))
                return "an earlier counter couldn't be taken off, so each sound would count twice";
            int before = patched.Count;
            try
            {
                var row = PluginRows.SoundPostEvent;
                var posts = RunPilot.Bind.TypeOf(row).GetMethods(BindingFlags.Public | BindingFlags.Static | BindingFlags.DeclaredOnly)
                    .Where(m => m.Name == row.Name).ToList();
                if (posts.Count == 0) throw new LayerFailed("the sound engine has no " + row.Name);
                foreach (var post in posts)
                {
                    var asked = post.GetParameters().Select(p => p.ParameterType).FirstOrDefault();
                    if (asked != typeof(string) && asked != typeof(uint))
                        throw new LayerFailed("one " + row.Name + " takes neither a name nor an id first");
                    Patch(post, asked == typeof(string) ? soundByName : soundById);
                }
                sounds = true;
                return null;
            }
            catch (Exception e)
            {
                TakeOff(before);
                return "the sound engine's calls can't be counted: " + FirstLine(e);
            }
        }

        static void Patch(MethodBase m, MethodInfo prefix)
        {
            patched.Add(new KeyValuePair<MethodBase, MethodInfo>(m, prefix));    // first: half a patch has to come off too
            harmony.Patch(m, prefix: new HarmonyMethod(prefix));
        }

        /// <summary>Takes the counters off, from the given place in the list on. One that won't come off counts nothing from
        /// here on, and its prefix isn't used again: it would add this method's calls to another's.</summary>
        static void TakeOff(int from)
        {
            for (int i = patched.Count - 1; i >= from; i--)
            {
                var p = patched[i];
                patched.RemoveAt(i);
                try { harmony.Unpatch(p.Key, p.Value); }
                catch (Exception e)
                {
                    stuck.Add(p.Value);
                    EventHooks.Warn("calls.watch counter on " + p.Key.Name, e);
                }
            }
            if (from == 0) sounds = false;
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
            w.Name("sounds"); w.Value(sounds);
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
            w.Name("sounds"); if (sounds) counts.WriteSounds(w, SoundName); else w.Null();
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

        /// <summary>The game's own name for a sound that came as an id: it knows the ones it sends over the network.</summary>
        static string SoundName(uint id)
        {
            return NetworkSoundEventCatalog.GetEventNameFromId(id);
        }

        // --- the prefixes ---

        static MethodInfo Prefix(string name)
        {
            return typeof(CallWatch).GetMethod(name, BindingFlags.NonPublic | BindingFlags.Static);
        }

        static void SoundByName(string __0)
        {
            if (on && !string.IsNullOrEmpty(__0)) counts.Sound(__0, Events.T, Events.GameTime ?? double.NaN);
        }

        static void SoundById(uint __0)
        {
            if (on) counts.Sound(__0, Events.T, Events.GameTime ?? double.NaN);
        }

        static void Count(int slot)
        {
            if (on) counts.Call(slot, Events.T, Events.GameTime ?? double.NaN);
        }

        // One per slot: a prefix takes nothing that says which method it's on without an allocation per call.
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
