using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot.Adapter.REPO
{
    /// <summary>Tier 2 R.E.P.O. commands matching games/repo/schema.yaml:
    /// session.start, session.end, level.set, player.god, player.teleport, and act.</summary>
    internal static class RepoCommands
    {
        static readonly string[] Modes = { "singleplayer" };
        static readonly string[] GodModes = { "off", "on" };

        static readonly FieldInfo HealthGodMode = typeof(PlayerHealth).GetField("godMode", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);

        static ArgSpec A(string name, string type, bool required = false, string[] choices = null)
        {
            return new ArgSpec { Name = name, Type = type, Required = required, Enum = choices };
        }

        static void Add(string name, string summary, bool mutates, Needs needs, ArgSpec[] args, Func<ArgReader, IEnumerator> run, bool drivesInput = false)
        {
            CommandRegistry.Register(new CommandDescriptor { Name = name, Summary = summary, Mutates = mutates, Needs = needs, Args = args }, run, drivesInput);
        }

        public static void Register()
        {
            Add("session.start", "starts an isolated singleplayer R.E.P.O. run from the main menu, with optional level and seed", true, Needs.SinglePlayer,
                new[] { A("mode", "string", true, Modes), A("level", "string"), A("seed", "integer"), A("saveSlot", "string") },
                args =>
                {
                    string mode = args.Enum("mode", Modes, required: true);
                    string level = args.Str("level");
                    long? seed = args.Raw("seed") != null ? args.Int("seed", min: int.MinValue, max: int.MaxValue) : (long?)null;
                    string saveSlot = args.Str("saveSlot");
                    args.Done();
                    return SessionStart(mode, level, seed.HasValue ? (int?)seed.Value : null, saveSlot);
                });

            Add("session.end", "ends the current R.E.P.O. run and returns cleanly to the main menu", true, Needs.None,
                new ArgSpec[0],
                args =>
                {
                    args.Done();
                    return SessionEnd();
                });

            Add("level.set", "transitions the active singleplayer R.E.P.O. run to a named level (e.g. Manor, Academy, Station, Shop, Arena)", true, Needs.Run,
                new[] { A("level", "string", true) },
                args =>
                {
                    string level = args.Str("level", required: true);
                    args.Done();
                    return LevelSet(level);
                });

            Add("player.god", "enables or disables PlayerHealth.godMode on the local player", true, Needs.Body,
                new[] { A("mode", "string", true, GodModes) },
                args =>
                {
                    string mode = args.Enum("mode", GodModes, required: true);
                    args.Done();
                    return Once(() => SetGod(mode == "on"));
                });

            Add("player.teleport", "moves the local player to [x,y,z] or target (truck, extraction)", true, Needs.Body,
                new[] { A("to", "number[3]"), A("target", "string"), A("yaw", "number") },
                args =>
                {
                    double[] to = args.Vec3("to");
                    string target = args.Str("target");
                    double? yaw = args.Raw("yaw") != null ? args.Num("yaw", min: -360, max: 360) : (double?)null;
                    args.Done();
                    if ((to == null) == (target == null))
                        throw ArgReader.Invalid("to", "[x, y, z] or target, exactly one of them");
                    return Teleport(to, target, yaw);
                });

            Add("act", "runs a sequence of R.E.P.O. input steps (tap, hold, release, move, wait, wait_for) via inside-game virtual input", true, Needs.None,
                new[] { A("steps", "object[]", true) },
                args =>
                {
                    var steps = args.Arr("steps", required: true);
                    args.Done();
                    return Act(steps);
                }, drivesInput: true);
        }

        static IEnumerator Once(Func<JsonValue> work)
        {
            yield return work();
        }

        static JsonValue Obj(Action<JsonWriter> fill)
        {
            var w = new JsonWriter();
            w.BeginObject();
            fill(w);
            w.EndObject();
            return Json.Parse(w.ToString());
        }

        // --- session.start / session.end / level.set ---

        static IEnumerator SessionStart(string mode, string levelName, int? seed, string saveSlot)
        {
            var rm = RunManager.instance;
            if (rm == null) throw new ApiException(ErrorKind.PreconditionFailed, "RunManager isn't up yet", true);
            if (SemiFunc.IsMultiplayer()) throw new ApiException(ErrorKind.PreconditionFailed, "multiplayer is active");

            Level chosen = null;
            if (!string.IsNullOrWhiteSpace(levelName))
                chosen = ResolveLevel(rm, levelName);

            RepoHooks.PendingLevel = chosen;
            RepoHooks.PendingSeed = seed;
            if (seed.HasValue && GameDirector.instance != null)
            {
                GameDirector.instance.RandomSeed = false;
                GameDirector.instance.Seed = seed.Value;
            }

            // Always start a fresh singleplayer lab session (writes only to runs\<id>\persist\saves\).
            int beforeScene = RepoHooks.MainSceneSeq;
            int beforeGen = RepoHooks.LevelGenSeq;
            SemiFunc.MenuActionSingleplayerGame(null, null);

            yield return Wait.Until(() =>
                RepoHooks.MainSceneSeq > beforeScene
                && RepoHooks.LevelGenSeq > beforeGen
                && RepoHooks.LastLoadedAtScene == RepoHooks.MainSceneSeq
                && RunManager.instance != null && !SemiFunc.IsMainMenu() && !SemiFunc.IsSplashScreen()
                && SemiFunc.LevelGenDone() && PlayerController.instance != null
                && GameDirector.instance != null && GameDirector.instance.currentState == GameDirector.gameState.Main,
                120, "R.E.P.O. singleplayer level generation");

            yield return Wait.Frames(10);

            var cur = RunManager.instance?.levelCurrent;
            string activeLevel = cur != null ? (string.IsNullOrEmpty(cur.NarrativeName) ? cur.name : cur.NarrativeName) : "";
            int actualSeed = GameDirector.instance != null ? GameDirector.instance.Seed : (seed ?? 0);
            bool canAct = PlayerController.instance != null && PlayerAvatar.instance != null;

            Events.Emit("session.start", w =>
            {
                w.Name("mode"); w.Value(mode);
                w.Name("level"); w.Value(activeLevel);
                w.Name("seed"); w.Value((long)actualSeed);
            });

            yield return Obj(w =>
            {
                w.Name("mode"); w.Value(mode);
                w.Name("level"); w.Value(activeLevel);
                w.Name("seed"); w.Value((long)actualSeed);
                w.Name("ready"); w.Value(canAct);
                if (!canAct) { w.Name("notReady"); w.Value("no player controller"); }
            });
        }

        static IEnumerator SessionEnd()
        {
            var rm = RunManager.instance;
            if (rm == null) throw new ApiException(ErrorKind.PreconditionFailed, "RunManager isn't up yet", true);

            HostRuntime.Input?.ReleaseAll();
            RepoHooks.PendingLevel = null;
            RepoHooks.PendingSeed = null;

            if (!SemiFunc.IsMainMenu())
            {
                int beforeScene = RepoHooks.MainSceneSeq;
                int beforeGen = RepoHooks.LevelGenSeq;
                rm.StartCoroutine(rm.LeaveToMainMenu());
                yield return Wait.Until(() =>
                    RepoHooks.MainSceneSeq > beforeScene
                    && RepoHooks.LevelGenSeq > beforeGen
                    && RepoHooks.LastLoadedAtScene == RepoHooks.MainSceneSeq
                    && SemiFunc.IsMainMenu() && SemiFunc.LevelGenDone(),
                    60, "return to main menu");
                yield return Wait.Frames(5);
            }

            Events.Emit("session.end", null);
            yield return Obj(w => { w.Name("stage"); w.Value("title"); });
        }

        static IEnumerator LevelSet(string levelName)
        {
            var rm = RunManager.instance;
            if (rm == null) throw new ApiException(ErrorKind.PreconditionFailed, "RunManager isn't up yet", true);
            Level target = ResolveLevel(rm, levelName);

            var kind = RunManager.ChangeLevelType.RunLevel;
            if (rm.levelShop != null && rm.levelShop.Contains(target)) kind = RunManager.ChangeLevelType.Shop;
            else RepoHooks.PendingLevel = target;

            int beforeScene = RepoHooks.MainSceneSeq;
            int beforeGen = RepoHooks.LevelGenSeq;
            if (kind == RunManager.ChangeLevelType.Shop)
            {
                rm.ChangeLevel(true, false, RunManager.ChangeLevelType.Shop);
            }
            else if (rm.levelArena != null && rm.levelArena.Contains(target))
            {
                rm.levelCurrent = target;
                rm.ChangeLevel(true, false, RunManager.ChangeLevelType.Normal);
            }
            else
            {
                rm.ChangeLevel(true, false, RunManager.ChangeLevelType.RunLevel);
            }

            yield return Wait.Until(() =>
                RepoHooks.MainSceneSeq > beforeScene
                && RepoHooks.LevelGenSeq > beforeGen
                && RepoHooks.LastLoadedAtScene == RepoHooks.MainSceneSeq
                && SemiFunc.LevelGenDone() && PlayerController.instance != null
                && GameDirector.instance != null && GameDirector.instance.currentState == GameDirector.gameState.Main,
                120, "level transition to " + levelName);
            yield return Wait.Frames(10);

            var cur = RunManager.instance?.levelCurrent;
            string actual = cur != null ? (string.IsNullOrEmpty(cur.NarrativeName) ? cur.name : cur.NarrativeName) : "";
            yield return Obj(w => { w.Name("level"); w.Value(actual); });
        }

        static Level ResolveLevel(RunManager rm, string wanted)
        {
            var pool = new List<Level>();
            if (rm.levels != null) pool.AddRange(rm.levels.Where(l => l != null));
            if (rm.levelShop != null) pool.AddRange(rm.levelShop.Where(l => l != null));
            if (rm.levelArena != null) pool.AddRange(rm.levelArena.Where(l => l != null));
            if (rm.levelTutorial != null) pool.Add(rm.levelTutorial);

            string q = wanted.Trim();
            var exact = pool.FirstOrDefault(l =>
                string.Equals(l.name, q, StringComparison.OrdinalIgnoreCase)
                || string.Equals(l.NarrativeName, q, StringComparison.OrdinalIgnoreCase));
            if (exact != null) return exact;

            var partial = pool.FirstOrDefault(l =>
                (l.name != null && l.name.IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0)
                || (l.NarrativeName != null && l.NarrativeName.IndexOf(q, StringComparison.OrdinalIgnoreCase) >= 0));
            if (partial != null) return partial;

            var names = pool.Select(l => string.IsNullOrEmpty(l.NarrativeName) ? l.name : l.NarrativeName).Distinct();
            throw NameMatch.Unknown("level", wanted, names);
        }

        // --- player.god & player.teleport ---

        static JsonValue SetGod(bool on)
        {
            var avatar = PlayerAvatar.instance;
            if (avatar == null || avatar.playerHealth == null)
                throw new ApiException(ErrorKind.PreconditionFailed, "no player health component", true);
            if (HealthGodMode == null)
                throw new ApiException(ErrorKind.Internal, "PlayerHealth.godMode field missing");
            HealthGodMode.SetValue(avatar.playerHealth, on);
            bool actual = (bool)HealthGodMode.GetValue(avatar.playerHealth);
            return Obj(w => { w.Name("mode"); w.Value(actual ? "on" : "off"); });
        }

        static IEnumerator Teleport(double[] to, string target, double? yaw)
        {
            var pc = PlayerController.instance;
            if (pc == null) throw new ApiException(ErrorKind.PreconditionFailed, "no player controller", true);

            Vector3 dest;
            if (to != null)
            {
                dest = new Vector3((float)to[0], (float)to[1], (float)to[2]);
            }
            else if (string.Equals(target, "truck", StringComparison.OrdinalIgnoreCase))
            {
                var truck = LevelGenerator.Instance?.LevelPathTruck;
                if (truck == null) throw new ApiException(ErrorKind.PreconditionFailed, "no truck point in this level");
                dest = truck.transform.position + Vector3.up * 0.5f;
            }
            else if (string.Equals(target, "extraction", StringComparison.OrdinalIgnoreCase))
            {
                var ep = SemiFunc.ExtractionPointGetNearest(pc.transform.position);
                if (ep == null) throw new ApiException(ErrorKind.PreconditionFailed, "no extraction point in this level");
                dest = ep.transform.position + Vector3.up * 0.5f;
            }
            else
            {
                throw ArgReader.Invalid("target", "truck or extraction");
            }

            pc.transform.position = dest;
            if (pc.rb != null)
            {
                pc.rb.position = dest;
                pc.rb.linearVelocity = Vector3.zero;
            }
            if (yaw.HasValue)
            {
                var e = pc.transform.eulerAngles;
                pc.transform.eulerAngles = new Vector3(e.x, (float)yaw.Value, e.z);
            }
            yield return Wait.Frames(2);

            var pos = pc.transform.position;
            yield return Obj(w =>
            {
                w.Name("pos");
                w.BeginArray();
                w.Value(Math.Round(pos.x, 2));
                w.Value(Math.Round(pos.y, 2));
                w.Value(Math.Round(pos.z, 2));
                w.EndArray();
            });
        }

        // --- act ---

        static IEnumerator Act(JsonArray steps)
        {
            if (RunPilotState.Owner != InputOwner.Claude)
            {
                RunPilotState.Owner = InputOwner.Claude;
                Events.Emit("input.owner", w => { w.Name("owner"); w.Value("Claude"); });
            }
            long startTick = Pump.Tick;
            try
            {
                for (int i = 0; i < steps.Count; i++)
                {
                    if (!(steps[i] is JsonObject step))
                        throw ArgReader.Invalid("steps", "step " + (i + 1) + " must be an object");

                    if (step.Has("tap"))
                    {
                        string btn = step.Str("tap");
                        if (string.IsNullOrEmpty(btn)) throw ArgReader.Invalid("tap", "button name");
                        HostRuntime.Input?.PressButton(btn, 0, HostRuntime.NowMs);
                        yield return Wait.Frames(2);
                    }
                    else if (step.Has("hold"))
                    {
                        string btn = null;
                        double forS = 0.25;
                        if (step["hold"] is JsonString hs) btn = hs.Value;
                        else if (step["hold"] is JsonObject ho)
                        {
                            btn = ho.Str("btn") ?? ho.Str("button") ?? ho.Str("key");
                            forS = ho.Num("for_s", 0.25);
                        }
                        if (string.IsNullOrEmpty(btn)) throw ArgReader.Invalid("hold", "button name");
                        if (step.Has("for_s")) forS = step.Num("for_s", forS);
                        long ms = (long)Math.Round(Math.Max(0.01, Math.Min(30.0, forS)) * 1000.0);
                        HostRuntime.Input?.PressButton(btn, ms, HostRuntime.NowMs);
                        yield return Wait.Real(ms / 1000.0);
                    }
                    else if (step.Has("release"))
                    {
                        string btn = step.Str("release");
                        if (string.IsNullOrEmpty(btn) || btn == "all") HostRuntime.Input?.ReleaseAll();
                        else HostRuntime.Input?.ReleaseButton(btn);
                        yield return Wait.Frames(1);
                    }
                    else if (step.Has("move") && step["move"] is JsonObject mv)
                    {
                        float x = (float)mv.Num("x", 0);
                        float y = (float)mv.Num("y", 0);
                        double forS = step.Num("for_s", mv.Num("for_s", 0.25));
                        long ms = (long)Math.Round(Math.Max(0.01, Math.Min(30.0, forS)) * 1000.0);
                        HostRuntime.Input?.SetAxis("Horizontal", x, ms, HostRuntime.NowMs);
                        HostRuntime.Input?.SetAxis("Vertical", y, ms, HostRuntime.NowMs);
                        yield return Wait.Real(ms / 1000.0);
                    }
                    else if (step.Has("wait") && step["wait"] is JsonNumber wn)
                    {
                        yield return Wait.Real(Math.Max(0, wn.Value));
                    }
                    else if (step.Has("wait") && step["wait"] is JsonObject w)
                    {
                        if (w.Has("frames")) yield return Wait.Frames((int)w.Int("frames", 1));
                        else if (w.Has("ticks")) yield return Wait.Ticks((int)w.Int("ticks", 1));
                        else yield return Wait.Real(Math.Max(0, w.Num("s", 0.1)));
                    }
                    else if (step.Has("wait_for") && step["wait_for"] is JsonObject wf)
                    {
                        string kind = wf.Str("event");
                        double timeoutS = wf.Num("timeout_s", 10);
                        if (string.IsNullOrEmpty(kind)) throw ArgReader.Invalid("wait_for", "event name");
                        long after = Events.Ring.LastSeq;
                        var match = wf.Obj("match");
                        yield return Wait.Until(() => EventMatched(after, kind, match), timeoutS, "event " + kind);
                    }
                    else
                    {
                        throw ArgReader.Invalid("steps", "unsupported R.E.P.O. act step at index " + (i + 1));
                    }
                }
            }
            finally
            {
                HostRuntime.Input?.ReleaseAll();
            }

            yield return Obj(w => { w.Name("ticks"); w.Value(Math.Max(0, Pump.Tick - startTick)); });
        }

        static bool EventMatched(long after, string kind, JsonObject match)
        {
            var read = Events.Ring.Read(after, new HashSet<string>(StringComparer.Ordinal) { kind }, 64);
            foreach (var ev in read.Items)
            {
                if (match == null || match.Count == 0) return true;
                if (!(ev.Data is JsonObject d)) continue;
                bool all = true;
                foreach (var k in match.Keys)
                {
                    if (Json.Write(d[k]) != Json.Write(match[k])) { all = false; break; }
                }
                if (all) return true;
            }
            return false;
        }
    }
}
