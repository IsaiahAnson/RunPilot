using System;
using System.Collections.Generic;
using System.Linq;
using RunPilot.Core;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace RunPilot
{
    /// <summary>Generic state.get snapshot: always provides meta, scene, perf and logs, plus any extra sections
    /// exposed by HostRuntime.Adapter.</summary>
    internal static class Snapshot
    {
        public const int BriefBytes = 2048, FullBytes = 12288;

        public static readonly string[] BaseSections = { "meta", "scene", "perf", "logs" };

        public static string[] AvailableSections()
        {
            var extra = HostRuntime.Adapter?.ExtraSnapshotSections;
            if (extra == null || extra.Count == 0) return BaseSections;
            var all = new List<string>(BaseSections);
            foreach (var s in extra)
                if (!all.Contains(s, StringComparer.Ordinal)) all.Add(s);
            return all.ToArray();
        }

        public static string[] Check(string[] sections)
        {
            var known = AvailableSections();
            if (sections == null || sections.Length == 0) return known;
            foreach (var s in sections)
                if (!known.Contains(s, StringComparer.Ordinal)) throw NameMatch.Unknown("sections", s, known);
            return known.Where(s => sections.Contains(s, StringComparer.Ordinal)).ToArray();
        }

        public static JsonObject Build(string[] sections, bool full)
        {
            var doc = new JsonObject();
            foreach (var name in sections)
            {
                JsonValue value;
                try
                {
                    var w = new JsonWriter();
                    Section(name, w, full);
                    value = Json.Parse(w.ToString());
                }
                catch (Exception e)
                {
                    var err = new JsonObject();
                    string msg = e.Message ?? "";
                    err["error"] = new JsonString(e.GetType().Name + ": " + (msg.Length > 200 ? msg.Substring(0, 200) : msg));
                    value = err;
                }
                doc[name] = value;
            }
            JsonFit.Fit(doc, full ? FullBytes : BriefBytes);
            return doc;
        }

        static void Section(string name, JsonWriter w, bool full)
        {
            switch (name)
            {
                case "meta": Meta(w, full); break;
                case "scene": SceneSection(w); break;
                case "perf": Perf(w); break;
                case "logs": LogCapture.Store.WriteSummary(w); break;
                default:
                    if (HostRuntime.Adapter != null) HostRuntime.Adapter.WriteSnapshotSection(name, w, full);
                    else throw new ArgumentException("unknown section " + name);
                    break;
            }
        }

        static void Meta(JsonWriter w, bool full)
        {
            var adapter = HostRuntime.Adapter;
            w.BeginObject();
            w.Name("plugin"); w.Value(Plugin.Version);
            w.Name("game"); w.Value(RunPilotState.GameVersion ?? "");
            w.Name("gameId"); w.Value(adapter?.GameId ?? RunPilotState.Session?.Game ?? "unknown");
            w.Name("tier"); w.Value((long)(adapter?.Tier ?? 1));
            w.Name("t"); w.Value(Math.Round(Events.T, 3));
            w.Name("frame"); w.Value(Events.Frame);
            w.Name("detail"); w.Value(full ? "full" : "brief");
            w.EndObject();
        }

        static void SceneSection(JsonWriter w)
        {
            var active = SceneManager.GetActiveScene();
            w.BeginObject();
            w.Name("name"); w.Value(active.name ?? FrameSnapshot.Current.Scene);
            w.Name("buildIndex"); w.Value((long)active.buildIndex);
            w.Name("rootCount"); w.Value((long)active.rootCount);
            w.Name("paused"); w.Value(FrameSnapshot.Current.Paused);
            w.Name("timeScale"); w.Value(Math.Round(Time.timeScale, 3));
            w.EndObject();
        }

        static void Perf(JsonWriter w)
        {
            w.BeginObject();
            w.Name("fps"); w.Value((long)FrameSnapshot.Fps);
            w.Name("deltaMs"); w.Value(Math.Round(Time.unscaledDeltaTime * 1000.0, 2));
            w.Name("managedMb"); w.Value(Math.Round(GC.GetTotalMemory(false) / (1024.0 * 1024.0), 1));
            w.Name("gcGen0"); w.Value((long)GC.CollectionCount(0));
            w.Name("gcGen1"); w.Value((long)GC.CollectionCount(1));
            w.Name("gcGen2"); w.Value((long)GC.CollectionCount(2));
            w.EndObject();
        }
    }
}
