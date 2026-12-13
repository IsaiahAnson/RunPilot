using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using BepInEx;
using BepInEx.Bootstrap;
using RoR2;
using RoR2.Skills;
using RunPilot.Core;
using GameConsole = RoR2.Console;

namespace RunPilot
{
    /// <summary>run.start (design 9.8, PROTOCOL section 7): title, single player, body, rules, seed, stage,
    /// loadout, start, then the level and god mode. Each setting is read back from the game into an applied row;
    /// a row that isn't ok fails the command with precondition_failed and the rows. It answers once the player's body
    /// has spawned in and the frames are steady, so the next call can act at once.</summary>
    internal static class RunStart
    {
        const double LobbyWaitS = 60, BallotWaitS = 30, SettleWaitS = 10, StartWaitS = 30, BodyWaitS = 120, ReadyWaitS = 20;

        public static void Register()
        {
            CommandRegistry.Register(new CommandDescriptor
            {
                Name = "run.start",
                Summary = "starts a single-player run with a fixed survivor, seed, stage, rules, loadout, level and god mode; returns the manifest",
                Mutates = true,
                Needs = Needs.Title,
                Args = new[]
                {
                    new ArgSpec { Name = "survivor", Type = "string", Required = true },
                    new ArgSpec { Name = "seed", Type = "integer", Required = true },
                    new ArgSpec { Name = "stage", Type = "string", Required = true },
                    new ArgSpec { Name = "pod", Type = "bool" },
                    new ArgSpec { Name = "difficulty", Type = "string" },
                    new ArgSpec { Name = "loadout", Type = "object" },
                    new ArgSpec { Name = "artifacts", Type = "string[]" },
                    new ArgSpec { Name = "rules", Type = "object" },
                    new ArgSpec { Name = "level", Type = "string", Enum = RunSpec.Levels },
                    new ArgSpec { Name = "god", Type = "string", Enum = RunSpec.GodModes },
                },
            }, args =>
            {
                var spec = RunSpec.Parse(args);
                return UntilOver(Start(spec));
            });
        }

        /// <summary>The game loads the run's survivor ahead only while the run starts, however that ends.</summary>
        static IEnumerator UntilOver(IEnumerator start)
        {
            try
            {
                while (start.MoveNext()) yield return start.Current;
            }
            finally
            {
                (start as IDisposable)?.Dispose();
                Shortcuts.SurvivorDone();
            }
        }

        /// <summary>One applied row: what was set, what was asked for, what the game holds.</summary>
        sealed class Row
        {
            public string What;
            public JsonValue Want, Got;
            public bool Ok { get { return Json.Write(Want) == Json.Write(Got); } }
        }

        sealed class SlotPick
        {
            public string Slot, Name;
            public int SlotIndex;
            public uint Variant;
            public SkillFamily Family;
        }

        static JsonValue S(string s) { return s == null ? (JsonValue)JsonNull.Instance : new JsonString(s); }

        /// <summary>The profile's loadout before the first run in this game. Every run starts from it, so the skills one
        /// run picked aren't still there in the next.</summary>
        static Loadout firstLoadout;

        static readonly OnItsWay lobby = new OnItsWay(LobbyWaitS);

        /// <summary>Whether the game is on its way to a lobby that a run.start sent for, also one that was cancelled since.</summary>
        public static bool LobbyComing() { return lobby.Still(Clock.Ms, Readiness.Alive(PreGameController.instance)); }

        static IEnumerator Start(RunSpec spec)
        {
            BootMarks.Now(BootMoments.Run);

            // 1. Title (the job runner also gates on it before the first step).
            if (!Readiness.Evaluate(out string stage, out string why))
                throw new ApiException(ErrorKind.PreconditionFailed, "the game isn't ready: " + why, true);
            string notTitle = Readiness.TitleWhyNot(stage);
            if (notTitle != null) throw new ApiException(ErrorKind.PreconditionFailed, notTitle, true);

            // Every name resolves before the game leaves the title, so a bad one changes nothing.
            var bodyIndex = BodyCatalog.FindBodyIndex(spec.Survivor);
            if (bodyIndex == BodyIndex.None || SurvivorCatalog.GetSurvivorIndexFromBodyIndex(bodyIndex) == SurvivorIndex.None)
                throw NameMatch.Unknown("survivor", spec.Survivor,
                    SurvivorCatalog.allSurvivorDefs.Where(d => d && d.bodyPrefab).Select(d => d.bodyPrefab.name));
            var scene = SceneCatalog.FindSceneDef(spec.Stage);
            if (!scene) throw NameMatch.Unknown("stage", spec.Stage, SceneCatalog.allSceneDefs.Where(d => d).Select(d => d.cachedName));
            var named = NamedChoices(spec);
            var picks = Picks(spec, bodyIndex);
            RunEnd.Remember();
            Shortcuts.SurvivorFor(SurvivorCatalog.GetSurvivorDef(SurvivorCatalog.GetSurvivorIndexFromBodyIndex(bodyIndex)));

            // 2. Single player: the title menu's own string.
            var console = GameReads.ConsoleInstance();
            BootMarks.Now(BootMoments.Host);
            lobby.Asked(Clock.Ms);
            Submit(console, null, "transition_command \"gamemode ClassicRun; host 0;\"");
            yield return Wait.Until(() => Readiness.Alive(PreGameController.instance) && Readiness.Alive(NetUser()) && GameReads.SinglePlayer(),
                LobbyWaitS, "the single-player lobby");
            LobbyComing();                  // it is there, so it isn't on its way any more
            BootMarks.Now(BootMoments.Lobby);
            var user = NetUser();
            var localUser = GameReads.FirstLocalUser();

            // The ballot is made late, and its Start copies a saved ballot over the votes: wait, then one more frame.
            yield return Wait.Until(() => Readiness.Alive(PreGameRuleVoteController.FindForUser(user)), BallotWaitS, "the rule ballot");
            yield return Wait.Frames(2);

            // 3. Body. Unlocks aren't checked on this path.
            user.CallCmdSetBodyPreference(bodyIndex);

            // 4. Rules: every rule gets a vote, named or default. Never pregame_set_rule_choice.
            var ballot = PreGameRuleVoteController.FindForUser(user);
            for (int r = 0; r < RuleCatalog.ruleCount; r++)
            {
                var def = RuleCatalog.GetRuleDef(r);
                var choice = named.TryGetValue(r, out var c) ? c : def.choices[def.defaultChoiceIndex];
                ballot.SetVote(def.globalIndex, choice.localIndex);
            }

            // 5. Seed, after PreGameController.Start. Never override_run_seed.
            PreGameController.instance.runSeed = (ulong)spec.Seed;

            // 6. Stage, through the Cheat ConVars (SetString skips the cheat gate).
            ConVar(console, "stage1_pod").SetString(spec.Pod ? "1" : "0");
            ConVar(console, "run_scene_override").SetString(scene.cachedName);

            // 7. Loadout: edit a copy, so SetLoadout sees a change and the network loadout follows.
            var profile = localUser.userProfile;
            if (firstLoadout == null)
            {
                firstLoadout = new Loadout();
                profile.CopyLoadout(firstLoadout);
            }
            var loadout = new Loadout();
            firstLoadout.Copy(loadout);
            foreach (var p in picks) loadout.bodyLoadoutManager.SetSkillVariant(bodyIndex, p.SlotIndex, p.Variant);
            profile.SetLoadout(loadout);

            // L1's director goes off before the stage populates; L0 gives the game its director back.
            Director.Reset();
            if (spec.Level == "L1") Director.Set(false, false);

            // Read back until every row holds or the settle time runs out.
            List<Row> rows = null;
            long settle = Clock.Ms + (long)(SettleWaitS * 1000);
            while (true)
            {
                yield return Wait.Frames(1);
                rows = LobbyRows(spec, bodyIndex, scene, named, picks, loadout, user, console);
                if (rows.All(r => r.Ok) || Clock.Ms >= settle) break;
            }
            Fail(rows, "before the start");
            BootMarks.Now(BootMoments.Pregame);

            // 8. Start, as the local user.
            bool started = false;
            Action<Run> onStart = run => started = true;
            Run.onRunStartGlobal += onStart;
            try
            {
                Submit(console, localUser, "pregame_start_run");
                yield return Wait.Until(() => started, StartWaitS, "Run.onRunStartGlobal");
            }
            finally { Run.onRunStartGlobal -= onStart; }
            rows.Add(new Row { What = "run.seed", Want = new JsonNumber(spec.Seed), Got = new JsonNumber((double)Run.instance.seed) });
            Fail(rows, "at the start");
            yield return Wait.Until(() =>
            {
                var b = GameReads.PlayerBody();
                return Readiness.Alive(Stage.instance) && Readiness.Alive(b) && (spec.Pod || !b.currentVehicle);
            }, BodyWaitS, "the stage to start and the player's body to " + (spec.Pod ? "be there" : "stand outside any vehicle"));
            BootMarks.Now(BootMoments.Stage);

            // 9. Level and god.
            int swept = 0;
            if (spec.Level == "L1")
            {
                Director.Pin(true);
                swept = Director.Sweep();
            }
            if (spec.God != "off" || God.Read() != "off") God.Set(spec.God);
            yield return Wait.Ticks(2);
            rows.AddRange(RunRows(spec, bodyIndex, scene, picks));
            Fail(rows, "after the start");
            var manifest = Manifest(spec, rows, picks, named, swept);

            // 10. The body plays its teleport-in for about 1.5 s and reads no input until it's over. A pod comes down first,
            // and then keeps the player until somebody presses interact.
            var ready = Conditions.PlayerReady(manifest, ReadyWaitS);
            while (ready.MoveNext()) yield return ready.Current;
            if (manifest["ready"] == JsonBool.True) BootMarks.Now(BootMoments.Player);
            yield return manifest;
        }

        // --- resolving names ---

        /// <summary>{rule index: choice} for difficulty, artifacts and rules. A rule named twice is refused.</summary>
        static Dictionary<int, RuleChoiceDef> NamedChoices(RunSpec spec)
        {
            var named = new Dictionary<int, RuleChoiceDef>();
            void Put(RuleChoiceDef c, string arg)
            {
                int index = c.ruleDef.globalIndex;
                if (named.TryGetValue(index, out var prior) && !ReferenceEquals(prior, c))
                    throw ArgReader.Invalid(arg, "one choice per rule", "rule " + c.ruleDef.globalName + " is named twice");
                named[index] = c;
            }
            if (spec.Difficulty != null)
            {
                var c = RuleCatalog.FindChoiceDef("Difficulty." + spec.Difficulty);
                if (c == null) throw NameMatch.Unknown("difficulty", spec.Difficulty, Choices("Difficulty"));
                Put(c, "difficulty");
            }
            foreach (var a in spec.Artifacts)
            {
                var def = RuleCatalog.FindRuleDef("Artifacts." + a);
                var on = def?.FindChoice("On");
                if (on == null)
                    throw NameMatch.Unknown("artifacts", a, Enumerable.Range(0, ArtifactCatalog.artifactCount)
                        .Select(i => ArtifactCatalog.GetArtifactDef((ArtifactIndex)i)).Where(d => d).Select(d => d.cachedName));
                Put(on, "artifacts");
            }
            foreach (var kv in spec.Rules)
            {
                var def = RuleCatalog.FindRuleDef(kv.Key);
                if (def == null)
                    throw NameMatch.Unknown("rules", kv.Key, Enumerable.Range(0, RuleCatalog.ruleCount).Select(i => RuleCatalog.GetRuleDef(i).globalName));
                var c = def.FindChoice(kv.Value);
                if (c == null) throw NameMatch.Unknown("rules", kv.Value, def.choices.Select(x => x.localName));
                Put(c, "rules");
            }
            return named;
        }

        static IEnumerable<string> Choices(string rule)
        {
            var def = RuleCatalog.FindRuleDef(rule);
            return def == null ? Enumerable.Empty<string>() : def.choices.Select(c => c.localName);
        }

        /// <summary>The loadout's slots and variants, found on the body prefab: SkillLocator's own slot helpers don't
        /// work on a prefab, so a slot's index is its place in GetBodyPrefabSkillSlots.</summary>
        static List<SlotPick> Picks(RunSpec spec, BodyIndex bodyIndex)
        {
            var picks = new List<SlotPick>();
            if (spec.Loadout.Count == 0) return picks;
            var prefab = BodyCatalog.GetBodyPrefab(bodyIndex);
            var locator = prefab ? prefab.GetComponent<SkillLocator>() : null;
            var slots = BodyCatalog.GetBodyPrefabSkillSlots(bodyIndex);
            foreach (var slot in RunSpec.Slots)
            {
                if (!spec.Loadout.TryGetValue(slot, out var name)) continue;
                GenericSkill skill = null;
                if (locator)
                    switch (slot)
                    {
                        case "primary": skill = locator.primary; break;
                        case "secondary": skill = locator.secondary; break;
                        case "utility": skill = locator.utility; break;
                        case "special": skill = locator.special; break;
                    }
                int slotIndex = skill && slots != null ? Array.IndexOf(slots, skill) : -1;
                if (slotIndex < 0 || !skill.skillFamily)
                    throw ArgReader.Invalid("loadout", "slots the survivor has", spec.Survivor + " has no " + slot + " skill slot");
                var family = skill.skillFamily;
                int variant = family.GetVariantIndex(name);
                if (variant < 0) throw NameMatch.Unknown("loadout", name, Enumerable.Range(0, family.variants.Length).Select(family.GetVariantName));
                picks.Add(new SlotPick { Slot = slot, Name = name, SlotIndex = slotIndex, Variant = (uint)variant, Family = family });
            }
            return picks;
        }

        // --- reading back ---

        static List<Row> LobbyRows(RunSpec spec, BodyIndex bodyIndex, SceneDef scene, Dictionary<int, RuleChoiceDef> named,
            List<SlotPick> picks, Loadout loadout, NetworkUser user, GameConsole console)
        {
            var rows = new List<Row>
            {
                new Row { What = "survivor", Want = S(spec.Survivor), Got = S(BodyCatalog.GetBodyName(user.bodyIndexPreference)) },
            };
            var book = PreGameController.instance.readOnlyRuleBook;
            foreach (var kv in named.OrderBy(k => k.Key))
                rows.Add(new Row { What = "rule " + kv.Value.ruleDef.globalName, Want = S(kv.Value.localName), Got = S(book.GetRuleChoice(kv.Key)?.localName) });
            rows.Add(new Row { What = "seed", Want = new JsonNumber(spec.Seed), Got = new JsonNumber((double)PreGameController.instance.runSeed) });
            rows.Add(new Row { What = "stage1_pod", Want = S(spec.Pod ? "1" : "0"), Got = S(ConVar(console, "stage1_pod").GetString()) });
            rows.Add(new Row { What = "run_scene_override", Want = S(scene.cachedName), Got = S(ConVar(console, "run_scene_override").GetString()) });
            var net = new Loadout();
            user.networkLoadout.CopyLoadout(net);
            foreach (var p in picks)
                rows.Add(new Row { What = "loadout " + p.Slot, Want = S(p.Name), Got = S(VariantName(p, net.bodyLoadoutManager.GetSkillVariant(bodyIndex, p.SlotIndex))) });
            rows.Add(new Row { What = "loadout slots", Want = S(Slots(loadout, bodyIndex)), Got = S(Slots(net, bodyIndex)) });
            rows.Add(new Row { What = "director combat", Want = S(spec.Level == "L1" ? "off" : "on"), Got = S(Director.CombatOff ? "off" : "on") });
            rows.Add(new Row { What = "director interactables", Want = S(spec.Level == "L1" ? "off" : "on"), Got = S(Director.InteractablesOff ? "off" : "on") });
            return rows;
        }

        /// <summary>The variant of every skill slot the survivor has, such as "0 0 1 0".</summary>
        static string Slots(Loadout loadout, BodyIndex bodyIndex)
        {
            var slots = BodyCatalog.GetBodyPrefabSkillSlots(bodyIndex);
            return string.Join(" ", Enumerable.Range(0, slots == null ? 0 : slots.Length)
                .Select(i => loadout.bodyLoadoutManager.GetSkillVariant(bodyIndex, i).ToString(System.Globalization.CultureInfo.InvariantCulture)));
        }

        static IEnumerable<Row> RunRows(RunSpec spec, BodyIndex bodyIndex, SceneDef scene, List<SlotPick> picks)
        {
            var now = Stage.instance ? Stage.instance.sceneDef : null;
            yield return new Row { What = "scene", Want = S(scene.cachedName), Got = S(now ? now.cachedName : null) };
            var body = GameReads.PlayerBody();
            yield return new Row { What = "body", Want = S(spec.Survivor), Got = S(Readiness.Alive(body) ? BodyCatalog.GetBodyName(body.bodyIndex) : null) };
            var master = Readiness.Alive(body) ? body.master : null;
            foreach (var p in picks)
                yield return new Row
                {
                    What = "master loadout " + p.Slot,
                    Want = S(p.Name),
                    Got = S(master ? VariantName(p, master.loadout.bodyLoadoutManager.GetSkillVariant(bodyIndex, p.SlotIndex)) : null),
                };
            yield return new Row { What = "stopwatch", Want = S(spec.Level == "L1" ? "pinned" : "running"), Got = S(Director.Pinned ? "pinned" : "running") };
            yield return new Row { What = "god", Want = S(spec.God), Got = S(God.Read()) };
        }

        static string VariantName(SlotPick p, uint variant)
        {
            return variant < p.Family.variants.Length ? p.Family.GetVariantName((int)variant) : "variant " + variant;
        }

        static void Fail(List<Row> rows, string when)
        {
            var bad = rows.Where(r => !r.Ok).ToList();
            if (bad.Count == 0) return;
            var data = new JsonObject();
            data["applied"] = RowsJson(rows);
            throw new ApiException(ErrorKind.PreconditionFailed,
                "run.start: " + string.Join("; ", bad.Select(r => r.What + " wanted " + Json.Write(r.Want) + ", got " + Json.Write(r.Got))) + " (" + when + ")",
                false, data);
        }

        static JsonArray RowsJson(List<Row> rows)
        {
            var a = new JsonArray();
            foreach (var r in rows)
            {
                var o = new JsonObject();
                o["what"] = new JsonString(r.What);
                o["want"] = r.Want;
                o["got"] = r.Got;
                o["ok"] = r.Ok ? JsonBool.True : JsonBool.False;
                a.Add(o);
            }
            return a;
        }

        // --- the manifest ---

        static JsonObject Manifest(RunSpec spec, List<Row> rows, List<SlotPick> picks, Dictionary<int, RuleChoiceDef> named, int swept)
        {
            var plugins = PluginLines();
            var m = new JsonObject();
            m["runId"] = S(RunPilotState.Session?.RunId);
            m["level"] = S(spec.Level);
            m["seed"] = new JsonNumber(spec.Seed);
            m["runSeedRead"] = new JsonNumber((double)Run.instance.seed);
            var game = new JsonObject();
            game["version"] = S(RunPilotState.GameVersion);
            game["buildId"] = S(RunPilotState.BuildId >= 0 ? RunPilotState.BuildId.ToString(System.Globalization.CultureInfo.InvariantCulture) : null);
            game["unity"] = S(RunPilotState.UnityVersion);
            m["game"] = game;
            var profile = new JsonObject();
            profile["name"] = S(LabProfileName());
            profile["pluginsHash"] = S(Sha256(string.Join("\n", plugins)));
            m["profile"] = profile;
            var list = new JsonArray();
            foreach (var line in plugins) list.Add(new JsonString(line));
            m["plugins"] = list;
            m["survivor"] = S(spec.Survivor);
            var picked = new JsonObject();
            foreach (var p in picks) picked[p.Slot] = S(p.Name);
            m["loadout"] = picked;
            m["stage"] = S(spec.Stage);
            m["pod"] = spec.Pod ? JsonBool.True : JsonBool.False;
            m["difficulty"] = S(spec.Difficulty);
            var artifacts = new JsonArray();
            foreach (var a in spec.Artifacts) artifacts.Add(new JsonString(a));
            m["artifacts"] = artifacts;
            var ruleMap = new JsonObject();
            foreach (var kv in named.OrderBy(k => k.Key)) ruleMap[kv.Value.ruleDef.globalName] = S(kv.Value.localName);
            m["rules"] = ruleMap;
            var w = new JsonWriter();
            Director.Write(w);
            var director = (JsonObject)Json.Parse(w.ToString());
            director["swept"] = new JsonNumber(swept);
            m["director"] = director;
            m["god"] = S(God.Read());
            m["unlocks"] = RunEnd.Unlocks();
            m["applied"] = RowsJson(rows);
            return m;
        }

        /// <summary>"guid@version" for every loaded plugin, sorted by GUID.</summary>
        static List<string> PluginLines()
        {
            PluginInfo[] infos;
            try { infos = Chainloader.PluginInfos.Values.ToArray(); }
            catch (InvalidOperationException) { infos = new PluginInfo[0]; }
            return infos.Select(i => i.Metadata.GUID + "@" + i.Metadata.Version)
                .OrderBy(s => s, StringComparer.Ordinal).ToList();
        }

        /// <summary>The lab profile's folder name: BepInEx sits in lab\profiles\&lt;name&gt;\BepInEx.</summary>
        static string LabProfileName()
        {
            string root = Paths.BepInExRootPath.TrimEnd(System.IO.Path.DirectorySeparatorChar, System.IO.Path.AltDirectorySeparatorChar);
            return System.IO.Path.GetFileName(System.IO.Path.GetDirectoryName(root));
        }

        static string Sha256(string text)
        {
            using (var sha = SHA256.Create())
            {
                var hash = sha.ComputeHash(Encoding.UTF8.GetBytes(text));
                var sb = new StringBuilder(hash.Length * 2);
                foreach (var b in hash) sb.Append(b.ToString("x2"));
                return sb.ToString();
            }
        }

        // --- the game ---

        static NetworkUser NetUser()
        {
            var user = GameReads.FirstLocalUser()?.currentNetworkUser;
            return Readiness.Alive(user) ? user : null;
        }

        static RoR2.ConVar.BaseConVar ConVar(GameConsole console, string name)
        {
            return console.FindConVar(name) ?? throw new ApiException(ErrorKind.Internal, "the " + name + " ConVar isn't there");
        }

        /// <summary>One console line through the filter, as the local user (or no user, as the title menu sends).</summary>
        internal static void Submit(GameConsole console, LocalUser user, string line)
        {
            if (!Readiness.Alive(console)) throw new ApiException(ErrorKind.PreconditionFailed, "the console isn't up yet", true);
            long blocked = ConsoleFilter.BlockedCount;
            GameReads.ConsoleSubmit(console, GameReads.Sender(user), line, false);
            if (ConsoleFilter.BlockedCount != blocked)
                throw new ApiException(ErrorKind.Internal, "the console filter blocked RunPilot's own line: " + ConsoleFilter.LastBlocked);
        }
    }
}
