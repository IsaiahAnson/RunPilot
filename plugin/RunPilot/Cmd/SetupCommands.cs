using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using BepInEx;
using BepInEx.Bootstrap;
using BepInEx.Configuration;
using RoR2;
using RunPilot.Core;
using UnityEngine;
using UnityEngine.Networking;

namespace RunPilot
{
    /// <summary>The setup commands of PROTOCOL section 4 (design 9.9). Each one returns what the game holds after the
    /// change, read back, never the value it was asked for.</summary>
    internal static class SetupCommands
    {
        public static readonly string[] Slots = RunSpec.Slots;

        /// <summary>How long a new body may take to spawn in and the frames to steady before the answer says it isn't
        /// ready. The spawn itself takes 1.5 s.</summary>
        const double ReadyWaitS = 20;

        static readonly string[] OnOff = { "on", "off" };

        static ArgSpec A(string name, string type, bool required = false, string[] choices = null)
        {
            return new ArgSpec { Name = name, Type = type, Required = required, Enum = choices };
        }

        static void Add(string name, string summary, bool mutates, Needs needs, ArgSpec[] args, Func<ArgReader, IEnumerator> run)
        {
            CommandRegistry.Register(new CommandDescriptor { Name = name, Summary = summary, Mutates = mutates, Needs = needs, Args = args }, run);
        }

        public static void Register()
        {
            Add("items.give", "gives the player permanent items; returns the effective and permanent counts after", true, Needs.Run,
                new[] { A("item", "string", true), A("count", "integer"), A("to", "string", false, new[] { "player" }) },
                args =>
                {
                    string item = args.Str("item", required: true);
                    int count = (int)args.Int("count", def: 1, min: 1, max: 10000);
                    args.Enum("to", new[] { "player" }, "player");
                    args.Done();
                    return Items(item, count, true);
                });
            Add("items.remove", "removes permanent items from the player; returns the counts after", true, Needs.Run,
                new[] { A("item", "string", true), A("count", "integer") },
                args =>
                {
                    string item = args.Str("item", required: true);
                    int count = (int)args.Int("count", def: 1, min: 1, max: 10000);
                    args.Done();
                    return Items(item, count, false);
                });
            Add("equipment.give", "puts an equipment in the player's active slot; returns the equipment there after", true, Needs.Run,
                new[] { A("equipment", "string", true) },
                args =>
                {
                    string name = args.Str("equipment", required: true);
                    args.Done();
                    return Equipment(name);
                });
            Add("money.set", "sets the player's money", true, Needs.Run,
                new[] { A("amount", "integer", true) },
                args =>
                {
                    long amount = args.Int("amount", required: true, min: 0, max: uint.MaxValue);
                    args.Done();
                    return Money((uint)amount);
                });
            Add("level.set", "sets the player team's level", true, Needs.Run,
                new[] { A("level", "integer", true) },
                args =>
                {
                    long level = args.Int("level", required: true, min: 1, max: 10000);
                    args.Done();
                    return Level((uint)level);
                });
            Add("spawn", "summons masters at fixed, ground-snapped positions; as names the group for state.sample", true, Needs.Run,
                new[]
                {
                    A("master", "string", true), A("count", "integer"), A("at", "number[3]"), A("distance", "number"), A("bearing", "number"),
                    A("around", "last_projectile|number[3]"), A("spread", "number"), A("team", "string", false, SpawnSpec.Teams),
                    A("elite", "string"), A("braindead", "bool"), A("god", "bool"), A("as", "string"),
                },
                args =>
                {
                    var spec = SpawnSpec.Parse(args);
                    return Later(() => Spawner.Spawn(spec));
                });
            Add("enemies.kill_all", "kills every living monster, lunar and void team body; force also kills those in god mode. left counts the ones still standing", true, Needs.Run,
                new[] { A("force", "bool") },
                args =>
                {
                    bool force = args.Bool("force");
                    args.Done();
                    return KillAll(force);
                });
            Add("director.set", "turns combat (with the spawn gate) and interactable spawns on or off; interactables apply at the next populate. charge after_boss fills the teleporter's zone when its own boss dies", true, Needs.Run,
                new[] { A("combat", "string", false, OnOff), A("interactables", "string", false, OnOff), A("charge", "string", false, ChargeEnd.Modes) },
                args =>
                {
                    string combat = args.Enum("combat", OnOff), interactables = args.Enum("interactables", OnOff);
                    string charge = args.Enum("charge", ChargeEnd.Modes);
                    args.Done();
                    return DirectorSet(combat, interactables, charge);
                });
            Add("player.god", "off, master (CharacterMaster god mode) or buddha (no lethal damage)", true, Needs.Run,
                new[] { A("mode", "string", true, God.Modes) },
                args =>
                {
                    string mode = args.Enum("mode", God.Modes, required: true);
                    args.Done();
                    return Later(() => Obj(w => { w.Name("mode"); w.Value(God.Set(mode)); }));
                });
            Add("player.respawn", "respawns the player at the current or a given foot position with a fixed yaw; the camera keeps its yaw. Answers once the new body reads input, or at once with wait_ready false", true, Needs.Run,
                new[] { A("at", "number[3]"), A("yaw", "number"), A("wait_ready", "bool") },
                args =>
                {
                    double[] at = args.Vec3("at");
                    double? yaw = Yaw(args);
                    bool waitReady = args.Bool("wait_ready", def: true);
                    args.Done();
                    return Respawn(at, yaw, waitReady);
                });
            Add("player.teleport", "moves the player's body to a point, the teleporter or a spawn group's center", true, Needs.Body,
                new[] { A("to", "number[3]"), A("target", "string"), A("yaw", "number") },
                args =>
                {
                    double[] to = args.Vec3("to");
                    string target = args.Str("target");
                    double? yaw = Yaw(args);
                    args.Done();
                    if ((to == null) == (target == null)) throw ArgReader.Invalid("to", "[x, y, z] or target, exactly one of them");
                    return Teleport(to, target, yaw);
                });
            Add("skills.ready", "waits up to wait_s for a skill to have a stock and the body to have spawned in; never restocks", false, Needs.Body,
                new[] { A("skill", "string", true, Slots), A("wait_s", "number") },
                args =>
                {
                    string slot = args.Enum("skill", Slots, required: true);
                    double waitS = args.Num("wait_s", def: 10, min: 0, max: 300);
                    args.Done();
                    return SkillReady(slot, waitS);
                });
            Add("stage.set", "advances the run to a scene and waits until the player's new body there reads input", true, Needs.Run,
                new[] { A("scene", "string", true) },
                args =>
                {
                    string scene = args.Str("scene", required: true);
                    args.Done();
                    return StageSet(scene);
                });
            Add("time.scale", "sets the time scale, 0 to 4 (0 pauses)", true, Needs.Run,
                new[] { A("value", "number", true) },
                args =>
                {
                    double value = args.Num("value", required: true, min: 0, max: 4);
                    args.Done();
                    return TimeScale(value);
                });
            Add("stopwatch.set", "sets the run's clock in seconds; the difficulty follows it. A clock that level L1 pins stays pinned at the new value", true, Needs.Run,
                new[] { A("seconds", "number", true) },
                args =>
                {
                    double seconds = args.Num("seconds", required: true, min: 0, max: 86400);
                    args.Done();
                    return Later(() => Stopwatch((float)seconds));
                });
            Add("config.get", "reads one BepInEx config entry of a loaded plugin", false, Needs.None,
                new[] { A("file", "string"), A("guid", "string"), A("section", "string", true), A("key", "string", true) },
                args => ConfigCall(args, false));
            Add("config.set", "writes one BepInEx config entry of a loaded plugin, then reads it back", true, Needs.None,
                new[] { A("file", "string"), A("guid", "string"), A("section", "string", true), A("key", "string", true), A("value", "string", true) },
                args => ConfigCall(args, true));
        }

        /// <summary>A job that does its work on the main thread: a factory runs on the HTTP thread and may only read
        /// its arguments.</summary>
        static IEnumerator Later(Func<JsonValue> work)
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

        static double? Yaw(ArgReader args)
        {
            return args.Raw("yaw") != null ? args.Num("yaw", min: -360, max: 360) : (double?)null;
        }

        static CharacterMaster Master()
        {
            var master = GameReads.FirstLocalUser()?.cachedMaster;
            if (!Readiness.Alive(master)) throw new ApiException(ErrorKind.PreconditionFailed, "no player master", true);
            return master;
        }

        static CharacterBody Body()
        {
            var body = GameReads.PlayerBody();
            if (!Readiness.Alive(body)) throw new ApiException(ErrorKind.PreconditionFailed, "no player body", true);
            return body;
        }

        // --- items, equipment, money, level ---

        static IEnumerator Items(string name, int count, bool give)
        {
            var inv = Master().inventory;
            var index = ItemCatalog.FindItemIndex(name);
            if (index == ItemIndex.None) throw NameMatch.Unknown("item", name, ItemCatalog.itemNames);
            if (give) inv.GiveItemPermanent(index, count);
            else inv.RemoveItemPermanent(index, count);
            yield return Wait.Frames(1);
            string itemName = ItemCatalog.GetItemDef(index).name;
            yield return Obj(w =>
            {
                w.Name("item"); w.Value(itemName);
                w.Name("effective"); w.Value((long)inv.GetItemCountEffective(index));
                w.Name("permanent"); w.Value((long)inv.GetItemCountPermanent(index));
            });
        }

        static IEnumerator Equipment(string name)
        {
            var inv = Master().inventory;
            var index = EquipmentCatalog.FindEquipmentIndex(name);
            if (index == EquipmentIndex.None)
                throw NameMatch.Unknown("equipment", name,
                    Enumerable.Range(0, EquipmentCatalog.equipmentCount).Select(i => EquipmentCatalog.GetEquipmentDef((EquipmentIndex)i)).Where(d => d).Select(d => d.name));
            var location = inv.activeEquipmentLocation;
            inv.SetEquipmentIndex(index, in location);
            yield return Wait.Frames(1);
            var now = EquipmentCatalog.GetEquipmentDef(inv.currentEquipmentIndex);
            yield return Obj(w => { w.Name("equipment"); if (now) w.Value(now.name); else w.Null(); });
        }

        static IEnumerator Money(uint amount)
        {
            var master = Master();
            master.money = amount;
            yield return Wait.Frames(1);
            yield return Obj(w => { w.Name("money"); w.Value((long)master.money); });
        }

        static IEnumerator Level(uint level)
        {
            var teams = TeamManager.instance;
            if (!Readiness.Alive(teams)) throw new ApiException(ErrorKind.PreconditionFailed, "no team manager", true);
            teams.SetTeamLevel(TeamIndex.Player, level);
            yield return Wait.Frames(1);
            yield return Obj(w => { w.Name("level"); w.Value((long)teams.GetTeamLevel(TeamIndex.Player)); });
        }

        // --- enemies and the director ---

        static IEnumerator KillAll(bool force)
        {
            var hit = new List<HealthComponent>();
            foreach (var body in new List<CharacterBody>(CharacterBody.readOnlyInstancesList))
            {
                if (!Readiness.Alive(body) || !Readiness.Alive(body.teamComponent) || !Director.IsEnemyTeam(body.teamComponent.teamIndex)) continue;
                var health = body.healthComponent;
                if (!Readiness.Alive(health) || !health.alive) continue;
                if (force) health.godMode = false;
                health.Suicide();
                hit.Add(health);
            }
            yield return Wait.Frames(1);
            // Suicide does nothing to a body in god mode, so the count is what the game says a frame later.
            int left = hit.Count(h => Readiness.Alive(h) && h.alive);
            yield return Obj(w =>
            {
                w.Name("killed"); w.Value((long)(hit.Count - left));
                w.Name("left"); w.Value((long)left);
            });
        }

        static IEnumerator DirectorSet(string combat, string interactables, string charge)
        {
            if (charge != null) Director.SetCharge(charge);
            int swept = Director.Set(combat == null ? (bool?)null : combat == "on", interactables == null ? (bool?)null : interactables == "on");
            yield return Wait.Frames(1);
            var w = new JsonWriter();
            Director.Write(w);
            var state = (JsonObject)Json.Parse(w.ToString());
            state["swept"] = new JsonNumber(swept);
            yield return state;
        }

        // --- player ---

        static IEnumerator Respawn(double[] at, double? yaw, bool waitReady)
        {
            var master = Master();
            var old = GameReads.PlayerBody();
            bool oldAlive = Readiness.Alive(old) && Readiness.Alive(old.healthComponent) && old.healthComponent.alive;
            if (at == null && !Readiness.Alive(old)) throw new ApiException(ErrorKind.PreconditionFailed, "the player has no body to respawn at; give at", true);
            Vector3 foot = at != null ? new Vector3((float)at[0], (float)at[1], (float)at[2]) : old.footPosition;
            float y = yaw.HasValue ? (float)yaw.Value : CurrentYaw(old);
            string oldName = Readiness.Alive(old) ? EventHooks.Clean(old.name) : null;
            EventHooks.ForgetDeath();
            var body = master.Respawn(foot, Quaternion.Euler(0f, y, 0f), false);
            if (!Readiness.Alive(body)) throw new ApiException(ErrorKind.Internal, "CharacterMaster.Respawn made no body");
            yield return Wait.Until(() => Readiness.Alive(GameReads.PlayerBody()) && ReferenceEquals(GameReads.PlayerBody(), body), 10, "the new body");
            yield return Wait.Ticks(1);
            string newName = EventHooks.Clean(body.name);
            Vector3 pos = body.footPosition;
            float newYaw = CurrentYaw(body);
            Events.Emit("player.respawned", w =>
            {
                w.Name("body"); w.Value(newName);
                w.Name("oldBody"); if (oldName != null) w.Value(oldName); else w.Null();
                w.Name("oldAlive"); w.Value(oldAlive);
                w.Name("position"); EventHooks.Vec(w, pos);
                w.Name("by"); w.Value("player.respawn");
            });
            var result = (JsonObject)Obj(w =>
            {
                w.Name("body"); w.Value(newName);
                w.Name("position"); EventHooks.Vec(w, pos);
                w.Name("yaw"); w.Value(Math.Round(newYaw, 2));
            });
            if (waitReady)
            {
                var ready = Conditions.PlayerReady(result, ReadyWaitS);
                while (ready.MoveNext()) yield return ready.Current;
            }
            yield return result;
        }

        static IEnumerator Teleport(double[] to, string target, double? yaw)
        {
            var body = Body();
            Vector3 pos;
            if (to != null) pos = new Vector3((float)to[0], (float)to[1], (float)to[2]);
            else if (target == "teleporter")
            {
                var tp = TeleporterInteraction.instance;
                if (!Readiness.Alive(tp)) throw new ApiException(ErrorKind.PreconditionFailed, "this stage has no teleporter", true);
                pos = tp.transform.position;
            }
            else if (SpawnGroups.Has(target))
                pos = SpawnGroups.Center(target) ?? throw new ApiException(ErrorKind.PreconditionFailed, "group " + target + " has no living body", true);
            else throw NameMatch.Unknown("target", target, new[] { "teleporter" }.Concat(SpawnGroups.Names));
            TeleportHelper.TeleportBody(body, pos, true);
            if (yaw.HasValue && Readiness.Alive(body.characterDirection))
                body.characterDirection.forward = Quaternion.Euler(0f, (float)yaw.Value, 0f) * Vector3.forward;
            yield return Wait.Ticks(2);
            if (!Readiness.Alive(body)) throw new ApiException(ErrorKind.PreconditionFailed, "the body died during the teleport");
            Vector3 now = body.footPosition;
            float nowYaw = CurrentYaw(body);
            yield return Obj(w =>
            {
                w.Name("position"); EventHooks.Vec(w, now);
                w.Name("yaw"); w.Value(Math.Round(nowYaw, 2));
            });
        }

        static float CurrentYaw(CharacterBody body)
        {
            if (!Readiness.Alive(body)) return 0f;
            if (Readiness.Alive(body.characterDirection)) return (float)AimMath.Normalize(body.characterDirection.yaw);
            return body.transform.eulerAngles.y;
        }

        internal static GenericSkill Slot(CharacterBody body, string slot)
        {
            var locator = body.skillLocator;
            if (!Readiness.Alive(locator)) return null;
            switch (slot)
            {
                case "primary": return locator.primary;
                case "secondary": return locator.secondary;
                case "utility": return locator.utility;
                case "special": return locator.special;
                default: return null;
            }
        }

        static IEnumerator SkillReady(string slot, double waitS)
        {
            long deadline = Clock.Ms + (long)(waitS * 1000);
            GenericSkill skill;
            string spawning;
            while (true)
            {
                var body = Body();
                skill = Slot(body, slot);
                if (!Readiness.Alive(skill)) throw new ApiException(ErrorKind.PreconditionFailed, "the player's body has no " + slot + " skill");
                spawning = Conditions.Spawning(body);
                if ((skill.stock > 0 && spawning == null) || Clock.Ms >= deadline) break;
                yield return Wait.Frames(1);
            }
            var s = skill;
            yield return Obj(w =>
            {
                w.Name("ready"); w.Value(s.stock > 0 && spawning == null);
                if (spawning != null) { w.Name("notReady"); w.Value(spawning); }
                w.Name("stock"); w.Value((long)s.stock);
                w.Name("cooldown"); w.Value(Math.Round(s.cooldownRemaining, 3));
                w.Name("skill"); if (s.skillDef) w.Value(s.skillDef.skillName); else w.Null();
            });
        }

        // --- stage and time ---

        static IEnumerator StageSet(string scene)
        {
            var def = SceneCatalog.FindSceneDef(scene);
            if (!def) throw NameMatch.Unknown("scene", scene, SceneCatalog.allSceneDefs.Where(d => d).Select(d => d.cachedName));
            var run = Run.instance;
            var before = Stage.instance;
            var oldBody = GameReads.PlayerBody();
            run.AdvanceStage(def);
            yield return Wait.Until(() => Readiness.Alive(Stage.instance) && !ReferenceEquals(Stage.instance, before) && Stage.instance.sceneDef,
                120, "stage " + scene + " to start");
            var now = Stage.instance.sceneDef;
            var result = new JsonObject();
            result["scene"] = new JsonString(now.cachedName);
            if (!now.suppressPlayerEntry)
            {
                // The stage exists a moment before it starts and puts the player on it.
                yield return Wait.Until(() =>
                {
                    var body = GameReads.PlayerBody();
                    return Readiness.Alive(body) && !ReferenceEquals(body, oldBody);
                }, 60, "the player's body on " + scene);
                var ready = Conditions.PlayerReady(result, ReadyWaitS);
                while (ready.MoveNext()) yield return ready.Current;
            }
            yield return result;
        }

        static IEnumerator TimeScale(double value)
        {
            GameSpeed.Set(value);
            yield return Wait.Frames(1);
            yield return Obj(w => { w.Name("timeScale"); w.Value(Math.Round(Time.timeScale, 4)); });
        }

        /// <summary>Through the game's own method, which leaves a paused clock paused. Level L1 pins it that way, and
        /// some stages (the bazaar) have no running clock.</summary>
        static JsonValue Stopwatch(float seconds)
        {
            if (!NetworkServer.active) throw new ApiException(ErrorKind.PreconditionFailed, "only the host of a run can set its clock");
            var run = Run.instance;
            run.SetRunStopwatch(seconds);
            return Obj(w =>
            {
                w.Name("seconds"); w.Value(Math.Round(run.GetRunStopwatch(), 2));
                w.Name("stopwatch"); w.Value(Director.Pinned ? "pinned" : run.isRunStopwatchPaused ? "paused" : "running");
            });
        }

        // --- config ---

        static IEnumerator ConfigCall(ArgReader args, bool set)
        {
            string file = args.Str("file"), guid = args.Str("guid");
            string section = args.Str("section", required: true), key = args.Str("key", required: true);
            string value = set ? args.Str("value", required: true) : null;
            args.Done();
            if ((file == null) == (guid == null)) throw ArgReader.Invalid("file", "a .cfg file or a guid, exactly one of them");
            return Later(() => Config(file, guid, section, key, value, set));
        }

        static JsonValue Config(string file, string guid, string section, string key, string value, bool set)
        {
            ConfigFile cfg = guid != null ? ByGuid(guid) : ByFile(file);
            var definition = new ConfigDefinition(section, key);
            if (!cfg.ContainsKey(definition))
            {
                var keys = cfg.Keys.ToList();
                if (!keys.Any(d => d.Section == section)) throw NameMatch.Unknown("section", section, keys.Select(d => d.Section).Distinct());
                throw NameMatch.Unknown("key", key, keys.Where(d => d.Section == section).Select(d => d.Key));
            }
            var entry = cfg[definition];
            string appliesAt = null;
            if (set)
            {
                entry.SetSerializedValue(value);
                appliesAt = Listened(entry) || Listened(cfg) ? "now" : "restart";
            }
            string read = entry.GetSerializedValue();
            return Obj(w =>
            {
                w.Name("value"); w.Value(read);
                w.Name("type"); w.Value(entry.SettingType.Name);
                if (appliesAt != null) { w.Name("appliesAt"); w.Value(appliesAt); }
            });
        }

        static ConfigFile ByGuid(string guid)
        {
            ConfigRules.Guid(guid, Chainloader.PluginInfos.Keys.ToList());
            var config = Chainloader.PluginInfos[guid].Instance?.Config;
            if (config == null) throw new ApiException(ErrorKind.PreconditionFailed, "plugin " + guid + " has no config file");
            return config;
        }

        /// <summary>The ConfigFile whose file is this one (BepInEx's own core config or a loaded plugin's), after
        /// both are resolved through reparse points and checked to stay inside BepInEx\config.</summary>
        static ConfigFile ByFile(string file)
        {
            const string want = "a .cfg file inside this lab profile's BepInEx\\config folder that BepInEx or a loaded plugin owns";
            string lexical = ConfigRules.File(Paths.ConfigPath, file);
            string dir = FinalPath(Paths.ConfigPath) ?? throw ArgReader.Invalid("file", want, "the config folder can't be resolved");
            string final = FinalPath(lexical) ?? throw ArgReader.Invalid("file", want, "no such file");
            final = ConfigRules.File(dir, final);
            foreach (var config in Owners())
            {
                string owned = FinalPath(config.ConfigFilePath);
                if (owned != null && string.Equals(owned, final, StringComparison.OrdinalIgnoreCase)) return config;
            }
            throw ArgReader.Invalid("file", want, "neither BepInEx nor a loaded plugin owns it");
        }

        /// <summary>BepInEx.cfg (ConfigFile.CoreConfig, internal in BepInEx 5.4), then every loaded plugin's config.</summary>
        /// <summary>The config files of BepInEx and of every loaded plugin. What config.set takes from here, run.end puts
        /// back.</summary>
        internal static IEnumerable<ConfigFile> Owners()
        {
            var core = typeof(ConfigFile).GetProperty("CoreConfig", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
            if (core?.GetValue(null) is ConfigFile coreConfig) yield return coreConfig;
            foreach (var info in Chainloader.PluginInfos.Values.ToArray())
            {
                var config = info.Instance?.Config;
                if (config != null) yield return config;
            }
        }

        /// <summary>True when something subscribed to the object's SettingChanged event, so a set reaches the plugin
        /// now. A plugin that reads the value only at startup has none: appliesAt is then "restart".</summary>
        static bool Listened(object o)
        {
            for (var t = o.GetType(); t != null; t = t.BaseType)
            {
                var f = t.GetField("SettingChanged", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.DeclaredOnly);
                if (f != null) return f.GetValue(o) is Delegate d && d.GetInvocationList().Length > 0;
            }
            return false;
        }

        // --- final paths ---

        const uint FileShareAll = 7, OpenExisting = 3, BackupSemantics = 0x02000000;

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern IntPtr CreateFileW(string path, uint access, uint share, IntPtr security, uint disposition, uint flags, IntPtr template);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern uint GetFinalPathNameByHandleW(IntPtr handle, StringBuilder path, uint capacity, uint flags);

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool CloseHandle(IntPtr handle);

        /// <summary>The path with every reparse point resolved, or null when it doesn't exist.</summary>
        internal static string FinalPath(string path)
        {
            var handle = CreateFileW(path, 0, FileShareAll, IntPtr.Zero, OpenExisting, BackupSemantics, IntPtr.Zero);
            if (handle == new IntPtr(-1)) return null;
            try
            {
                var sb = new StringBuilder(1024);
                uint n = GetFinalPathNameByHandleW(handle, sb, (uint)sb.Capacity, 0);
                if (n == 0 || n >= sb.Capacity) return null;
                string s = sb.ToString();
                if (s.StartsWith(@"\\?\UNC\", StringComparison.Ordinal)) return @"\\" + s.Substring(8);
                if (s.StartsWith(@"\\?\", StringComparison.Ordinal)) return s.Substring(4);
                return s;
            }
            finally { CloseHandle(handle); }
        }
    }
}
