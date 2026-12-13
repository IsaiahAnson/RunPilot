using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>state.sample (PROTOCOL section 4): one series per entity and field, on the event clock, kept in the
    /// result and written to trace.jsonl. A member that dies or vanishes keeps its series and gets one alive=false
    /// point. The enumerator runs on the main thread.</summary>
    internal static class Sampler
    {
        /// <summary>Points kept in the result; trace.jsonl keeps every point.</summary>
        public const int MaxResultPoints = 50000;

        static JsonlWriter trace;
        static Func<string, BuffIndex> findBuff;

        public static void Install(string runDir)
        {
            findBuff = Bind.Call<Func<string, BuffIndex>>(PluginRows.FindBuffIndex);
            trace = new JsonlWriter(System.IO.Path.Combine(runDir, "trace.jsonl"), "trace.jsonl");
        }

        internal sealed class Entity
        {
            public string Key;
            public bool Ended;
            public JsonObject Fields = new JsonObject();
        }

        internal sealed class Target
        {
            public string Name;
            public Func<IEnumerable<CharacterBody>> Bodies;
            public readonly Dictionary<CharacterBody, Entity> Seen = new Dictionary<CharacterBody, Entity>();
            public readonly JsonObject Series = new JsonObject();
        }

        public static IEnumerator Sample(SampleSpec spec)
        {
            var buffs = new Dictionary<string, BuffIndex>(StringComparer.Ordinal);
            foreach (var name in spec.BuffNames) buffs[name] = Buff("fields", name);
            var targets = spec.Targets.Select(name => Resolve(name)).ToArray();

            double start = Events.T, end = start + spec.ForS, next = start, nextProgress = start + 1;
            long points = 0;
            bool truncated = false;
            while (true)
            {
                double t = Math.Round(Events.T, 3);
                foreach (var target in targets)
                {
                    var present = new HashSet<CharacterBody>();
                    foreach (var body in target.Bodies())
                    {
                        if (body == null) continue;
                        present.Add(body);
                        if (!target.Seen.TryGetValue(body, out var e))
                        {
                            e = new Entity { Key = Key(body) };
                            target.Seen[body] = e;
                            target.Series[e.Key] = e.Fields;
                        }
                        if (e.Ended) continue;
                        bool alive = body.healthComponent != null && body.healthComponent.alive;
                        if (!alive) { End(spec, target, e, t, ref points, ref truncated); continue; }
                        foreach (var field in spec.Fields)
                            Add(spec, target, e, field, t, Read(body, field, buffs), ref points, ref truncated);
                    }
                    foreach (var kv in target.Seen)
                        if (!kv.Value.Ended && !present.Contains(kv.Key)) End(spec, target, kv.Value, t, ref points, ref truncated);
                }
                if (Events.T >= end) break;
                if (Events.T >= nextProgress)
                {
                    nextProgress += 1;
                    var p = new JsonObject();
                    p["elapsedS"] = new JsonNumber(Math.Round(Events.T - start, 1));
                    p["forS"] = new JsonNumber(spec.ForS);
                    p["points"] = new JsonNumber(points);
                    yield return new JobProgress(p);
                }
                next = Math.Max(next + spec.EveryS, Events.T);
                double due = Math.Min(next, end);
                yield return Wait.Until(() => Events.T >= due, spec.EveryS + 30, "the next sample");
            }

            var result = new JsonObject();
            var series = new JsonObject();
            foreach (var target in targets) series[target.Name] = target.Series;
            result["series"] = series;
            result["points"] = new JsonNumber(points);
            if (truncated) result["truncated"] = JsonBool.True;
            if (spec.As != null) result["as"] = new JsonString(spec.As);
            yield return result;
        }

        static void End(SampleSpec spec, Target target, Entity e, double t, ref long points, ref bool truncated)
        {
            e.Ended = true;
            Add(spec, target, e, "alive", t, JsonBool.False, ref points, ref truncated);
        }

        static void Add(SampleSpec spec, Target target, Entity e, string field, double t, JsonValue value, ref long points, ref bool truncated)
        {
            points++;
            if (points <= MaxResultPoints)
            {
                if (!(e.Fields[field] is JsonArray list)) e.Fields[field] = list = new JsonArray();
                var pair = new JsonArray();
                pair.Add(new JsonNumber(t));
                pair.Add(value);
                list.Add(pair);
            }
            else truncated = true;
            if (trace == null) return;
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("as"); if (spec.As != null) w.Value(spec.As); else w.Null();
            w.Name("t"); w.Value(t);
            w.Name("target"); w.Value(target.Name);
            w.Name("entity"); w.Value(e.Key);
            w.Name("field"); w.Value(field);
            w.Name("value"); w.Value(value);
            w.EndObject();
            trace.Append(w.ToString());
        }

        static JsonValue Read(CharacterBody body, string field, Dictionary<string, BuffIndex> buffs)
        {
            var hc = body.healthComponent;
            switch (field)
            {
                case "hp": return new JsonNumber(Math.Round(hc.health, 2));
                case "hpFrac": return new JsonNumber(Snapshot.Frac(hc));
                case "shield": return new JsonNumber(Math.Round(hc.shield, 2));
                case "barrier": return new JsonNumber(Math.Round(hc.barrier, 2));
                case "alive": return JsonBool.True;
                case "pos": return Vec(body.corePosition);
                case "velocity": return Vec(Velocity(body));
                case "buffs":
                    var w = new JsonWriter();
                    Snapshot.Buffs(w, body);
                    return Json.Parse(w.ToString());
                default:
                    return new JsonNumber(body.GetBuffCount(buffs[field.Substring(SampleSpec.BuffPrefix.Length)]));
            }
        }

        internal static Vector3 Velocity(CharacterBody body)
        {
            return body.characterMotor != null ? body.characterMotor.velocity
                : body.rigidbody != null ? body.rigidbody.velocity : Vector3.zero;
        }

        static JsonValue Vec(Vector3 v)
        {
            var w = new JsonWriter();
            EventHooks.Vec(w, v);
            return Json.Parse(w.ToString());
        }

        static string Key(CharacterBody body)
        {
            string name = BodyCatalog.GetBodyName(body.bodyIndex);
            if (string.IsNullOrEmpty(name)) name = EventHooks.Clean(body.name);
            return name + "#" + body.netId.Value;
        }

        /// <summary>player, enemies, allies, a spawn group or a body catalog name (groups first).</summary>
        internal static Target Resolve(string name, string arg = "targets")
        {
            var target = new Target { Name = name };
            switch (name)
            {
                case "player":
                    target.Bodies = () => { var b = GameReads.PlayerBody(); return b != null ? new[] { b } : new CharacterBody[0]; };
                    return target;
                case "enemies":
                    target.Bodies = () => Director.EnemyTeams.SelectMany(TeamBodies);
                    return target;
                case "allies":
                    target.Bodies = () => { var player = GameReads.PlayerBody(); return TeamBodies(TeamIndex.Player).Where(b => b != player); };
                    return target;
            }
            if (SpawnGroups.Has(name))
            {
                target.Bodies = () => SpawnGroups.Members(name).Select(m => m.GetBody()).Where(b => b != null);
                return target;
            }
            var index = BodyCatalog.FindBodyIndex(name);
            if (index != BodyIndex.None)
            {
                target.Bodies = () => CharacterBody.readOnlyInstancesList.Where(b => b != null && b.bodyIndex == index);
                return target;
            }
            var candidates = new List<string> { "player", "enemies", "allies" };
            candidates.AddRange(SpawnGroups.Names);
            for (int i = 0; i < BodyCatalog.bodyCount; i++) candidates.Add(BodyCatalog.GetBodyName((BodyIndex)i));
            throw NameMatch.Unknown(arg, name, candidates.Where(c => !string.IsNullOrEmpty(c)));
        }

        static IEnumerable<CharacterBody> TeamBodies(TeamIndex team)
        {
            return TeamComponent.GetTeamMembers(team).Where(tc => tc != null && tc.body != null).Select(tc => tc.body).ToArray();
        }

        /// <summary>A buff by its catalog name; arg names the argument in the error.</summary>
        internal static BuffIndex Buff(string arg, string name)
        {
            var idx = findBuff(name);
            if (idx == BuffIndex.None) throw NameMatch.Unknown(arg, name, BuffNames());
            return idx;
        }

        static IEnumerable<string> BuffNames()
        {
            for (int i = 0; i < BuffCatalog.buffCount; i++)
            {
                var def = BuffCatalog.GetBuffDef((BuffIndex)i);
                if (def != null && !string.IsNullOrEmpty(def.name)) yield return def.name;
            }
        }
    }
}
