using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.CompilerServices;
using RoR2;
using RoR2.UI;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>state.get (PROTOCOL section 8): an on-demand snapshot built on the main thread. Each section is
    /// written on its own, so one that throws becomes {"error": ...} and the rest still answer; the whole is then
    /// cut to its cap (brief 2 KB, full 12 KB) by JsonFit.</summary>
    internal static class Snapshot
    {
        public const int BriefBytes = 2048, FullBytes = 12288;
        public const int NearestEnemies = 8, NearestInteractables = 12, NearestPickups = 10;
        public const float InteractableRangeM = 60f;

        public static readonly string[] Sections =
            { "meta", "scene", "run", "director", "player", "teleporter", "holdouts", "enemies", "allies", "interactables", "pickups", "objectives", "chat", "perf", "logs" };

        /// <summary>Checks a sections list against Sections: unknown names fail with the closest ones.</summary>
        public static string[] Check(string[] sections)
        {
            if (sections == null || sections.Length == 0) return Sections;
            foreach (var s in sections)
                if (!Sections.Contains(s, StringComparer.Ordinal)) throw NameMatch.Unknown("sections", s, Sections);
            return Sections.Where(s => sections.Contains(s, StringComparer.Ordinal)).ToArray();
        }

        public static JsonObject Build(string[] sections, bool full)
        {
            var doc = new JsonObject();
            var ctx = new Ctx(full);
            foreach (var name in sections)
            {
                JsonValue value;
                try
                {
                    var w = new JsonWriter();
                    Section(name, w, ctx);
                    value = Json.Parse(w.ToString());
                }
                catch (Exception e)
                {
                    var err = new JsonObject();
                    err["error"] = new JsonString(e.GetType().Name + ": " + Clip(e.Message, 200));
                    value = err;
                }
                doc[name] = value;
            }
            JsonFit.Fit(doc, full ? FullBytes : BriefBytes);
            return doc;
        }

        /// <summary>What every section shares: the player's body, where it stands and which way the camera faces.</summary>
        sealed class Ctx
        {
            public readonly bool Full;
            public readonly CharacterBody Player;
            public readonly Vector3? Origin;
            public readonly Vector3 Forward;

            public Ctx(bool full)
            {
                Full = full;
                try { Player = GameReads.PlayerBody(); } catch { Player = null; }
                if (Player != null)
                {
                    Origin = Player.corePosition;
                    Forward = Player.inputBank != null ? Player.inputBank.aimDirection : Player.transform.forward;
                }
                else Forward = Vector3.forward;
            }

            /// <summary>Writes distance and bearing from the player, when there is one, and in full the position.</summary>
            public void Where(JsonWriter w, Vector3 at)
            {
                if (Origin is Vector3 o)
                {
                    var d = at - o;
                    w.Name("distance"); w.Value(Round(d.magnitude));
                    w.Name("bearing"); w.Value(Math.Round(AimMath.Bearing(V(Forward), V(d)), 1));
                }
                if (Full) { w.Name("position"); EventHooks.Vec(w, at); }
            }

            public float Distance(Vector3 at)
            {
                return Origin is Vector3 o ? (at - o).magnitude : 0f;
            }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Section(string name, JsonWriter w, Ctx ctx)
        {
            switch (name)
            {
                case "meta": Meta(w, ctx); break;
                case "scene": Scene(w); break;
                case "run": RunSection(w); break;
                case "director": Director.Write(w); break;
                case "player": Player(w, ctx); break;
                case "teleporter": Teleporter(w, ctx); break;
                case "holdouts": Holdouts(w, ctx); break;
                case "enemies": Team(w, ctx, Director.EnemyTeams); break;
                case "allies": Team(w, ctx, TeamIndex.Player); break;
                case "interactables": Interactables(w, ctx); break;
                case "pickups": Pickups(w, ctx); break;
                case "objectives": Objectives(w); break;
                case "chat": Chat(w, ctx); break;
                case "perf": Perf(w); break;
                case "logs": LogCapture.Store.WriteSummary(w); break;
                default: throw new ArgumentException("unknown section " + name);
            }
        }

        static void Meta(JsonWriter w, Ctx ctx)
        {
            w.BeginObject();
            w.Name("plugin"); w.Value(Plugin.Version);
            w.Name("game"); w.Value(RunPilotState.GameVersion ?? "");
            w.Name("t"); w.Value(Math.Round(Events.T, 3));
            w.Name("frame"); w.Value(Events.Frame);
            w.Name("detail"); w.Value(ctx.Full ? "full" : "brief");
            w.EndObject();
        }

        static void Scene(JsonWriter w)
        {
            var def = SceneCatalog.mostRecentSceneDef;
            w.BeginObject();
            w.Name("name"); w.Value(def != null ? def.cachedName : FrameSnapshot.Current.Scene);
            w.Name("title"); w.Value(def != null ? English(def.nameToken) : "");
            w.Name("paused"); w.Value(FrameSnapshot.Current.Paused);
            w.Name("timeScale"); w.Value(Math.Round(Time.timeScale, 3));
            w.EndObject();
        }

        static void RunSection(JsonWriter w)
        {
            var run = Run.instance;
            if (run == null) { w.Null(); return; }
            w.BeginObject();
            w.Name("seed"); w.Value(run.seed.ToString(System.Globalization.CultureInfo.InvariantCulture));
            w.Name("stage"); w.Value(run.stageClearCount + 1);
            w.Name("loops"); w.Value(run.loopClearCount);
            w.Name("difficulty"); w.Value(run.selectedDifficulty.ToString());
            w.Name("coefficient"); w.Value(Math.Round(run.difficultyCoefficient, 3));
            w.Name("time"); w.Value(Math.Round(run.GetRunStopwatch(), 1));
            w.Name("ambientLevel"); w.Value(Math.Round(run.ambientLevel, 2));
            w.EndObject();
        }

        static void Player(JsonWriter w, Ctx ctx)
        {
            var body = ctx.Player;
            if (body == null) { w.Null(); return; }
            var hc = body.healthComponent;
            w.BeginObject();
            w.Name("body"); w.Value(Clean(body.name));
            w.Name("name"); w.Value(English(body.baseNameToken));
            w.Name("level"); w.Value(Math.Round(body.level, 0));
            if (hc != null)
            {
                w.Name("hp"); w.Value(Round(hc.health));
                w.Name("maxHp"); w.Value(Round(hc.fullHealth));
                w.Name("hpFrac"); w.Value(Frac(hc));
                w.Name("shield"); w.Value(Round(hc.shield));
                w.Name("barrier"); w.Value(Round(hc.barrier));
                w.Name("alive"); w.Value(hc.alive);
            }
            if (body.master != null) { w.Name("money"); w.Value((long)body.master.money); }
            w.Name("position"); EventHooks.Vec(w, body.corePosition);
            if (ctx.Full)
            {
                w.Name("stats"); w.BeginObject();
                w.Name("damage"); w.Value(Round(body.damage));
                w.Name("attackSpeed"); w.Value(Round(body.attackSpeed));
                w.Name("moveSpeed"); w.Value(Round(body.moveSpeed));
                w.Name("armor"); w.Value(Round(body.armor));
                w.Name("crit"); w.Value(Round(body.crit));
                w.Name("regen"); w.Value(Round(body.regen));
                w.EndObject();
                if (body.characterMotor != null) { w.Name("velocity"); EventHooks.Vec(w, body.characterMotor.velocity); }
                Skills(w, body);
            }
            Equipment(w, body);
            w.Name("buffs"); Buffs(w, body);
            w.Name("items"); Items(w, body);
            w.EndObject();
        }

        static void Skills(JsonWriter w, CharacterBody body)
        {
            var loc = body.skillLocator;
            if (loc == null) return;
            w.Name("skills"); w.BeginArray();
            Skill(w, "primary", loc.primary);
            Skill(w, "secondary", loc.secondary);
            Skill(w, "utility", loc.utility);
            Skill(w, "special", loc.special);
            w.EndArray();
        }

        static void Skill(JsonWriter w, string slot, GenericSkill skill)
        {
            if (skill == null) return;
            w.BeginObject();
            w.Name("slot"); w.Value(slot);
            w.Name("skill"); w.Value(skill.skillDef != null ? skill.skillDef.skillName : "");
            w.Name("stock"); w.Value(skill.stock);
            w.Name("maxStock"); w.Value(skill.maxStock);
            w.Name("cooldown"); w.Value(Round(skill.cooldownRemaining));
            w.EndObject();
        }

        static void Equipment(JsonWriter w, CharacterBody body)
        {
            var inv = body.inventory;
            if (inv == null || inv.currentEquipmentIndex == EquipmentIndex.None) return;
            w.Name("equipment"); w.BeginObject();
            w.Name("id"); w.Value(EquipmentCatalog.GetEquipmentDef(inv.currentEquipmentIndex)?.name ?? "");
            if (body.equipmentSlot != null) { w.Name("stock"); w.Value(body.equipmentSlot.stock); }
            w.EndObject();
        }

        /// <summary>{"bdName": count} for every active buff.</summary>
        internal static void Buffs(JsonWriter w, CharacterBody body)
        {
            w.BeginObject();
            for (int i = 0; i < BuffCatalog.buffCount; i++)
            {
                int n = body.GetBuffCount((BuffIndex)i);
                if (n <= 0) continue;
                w.Name(BuffCatalog.GetBuffDef((BuffIndex)i)?.name ?? ("buff" + i)); w.Value(n);
            }
            w.EndObject();
        }

        /// <summary>[{id, count}] in pickup order, permanent counts.</summary>
        static void Items(JsonWriter w, CharacterBody body)
        {
            w.BeginArray();
            var inv = body.inventory;
            if (inv != null)
                foreach (var idx in EventHooks.AcquisitionOrder(inv))
                {
                    int n = EventHooks.ItemCount(inv, idx);
                    if (n <= 0) continue;
                    w.BeginObject();
                    w.Name("id"); w.Value(ItemCatalog.GetItemDef(idx)?.name ?? "");
                    w.Name("count"); w.Value(n);
                    w.EndObject();
                }
            w.EndArray();
        }

        static void Teleporter(JsonWriter w, Ctx ctx)
        {
            var tp = TeleporterInteraction.instance;
            if (tp == null) { w.Null(); return; }
            w.BeginObject();
            w.Name("state"); w.Value(tp.isInFinalSequence ? "finished" : tp.isCharged ? "charged" : tp.isCharging ? "charging" : "idle");
            w.Name("charge"); w.Value(Math.Round(tp.chargeFraction, 3));
            ctx.Where(w, tp.transform.position);
            w.EndObject();
        }

        static void Holdouts(JsonWriter w, Ctx ctx)
        {
            w.BeginArray();
            foreach (var h in InstanceTracker.GetInstancesList<HoldoutZoneController>().Where(h => h != null)
                .OrderBy(h => ctx.Distance(h.transform.position)))
            {
                w.BeginObject();
                w.Name("name"); w.Value(Clean(h.name));
                w.Name("charge"); w.Value(Math.Round(h.charge, 3));
                w.Name("radius"); w.Value(Round(h.currentRadius));
                w.Name("charging"); w.Value(h.isAnyoneCharging);
                ctx.Where(w, h.transform.position);
                w.EndObject();
            }
            w.EndArray();
        }

        /// <summary>{count, nearest:[...]}: living bodies of the team, the player left out.</summary>
        static void Team(JsonWriter w, Ctx ctx, params TeamIndex[] teams)
        {
            var bodies = new List<CharacterBody>();
            foreach (var tc in teams.SelectMany(TeamComponent.GetTeamMembers))
            {
                var b = tc != null ? tc.body : null;
                if (b == null || b == ctx.Player || b.healthComponent == null || !b.healthComponent.alive) continue;
                bodies.Add(b);
            }
            w.BeginObject();
            w.Name("count"); w.Value(bodies.Count);
            w.Name("nearest"); w.BeginArray();
            foreach (var b in bodies.OrderBy(b => ctx.Distance(b.corePosition)).Take(NearestEnemies))
            {
                var hc = b.healthComponent;
                w.BeginObject();
                w.Name("body"); w.Value(Clean(b.name));
                w.Name("hp"); w.Value(Round(hc.combinedHealth));
                w.Name("hpFrac"); w.Value(Frac(hc));
                if (b.isElite) { w.Name("elite"); w.Value(true); }
                if (ctx.Full) { w.Name("netId"); w.Value((long)b.netId.Value); }
                ctx.Where(w, b.corePosition);
                w.EndObject();
            }
            w.EndArray();
            w.EndObject();
        }

        static void Interactables(JsonWriter w, Ctx ctx)
        {
            var interactor = ctx.Player != null ? ctx.Player.GetComponent<Interactor>() : null;
            w.BeginArray();
            var near = InstanceTracker.GetInstancesList<PurchaseInteraction>()
                .Where(p => p != null && p.available && (ctx.Origin == null || ctx.Distance(p.transform.position) <= InteractableRangeM))
                .OrderBy(p => ctx.Distance(p.transform.position)).Take(NearestInteractables);
            foreach (var p in near)
            {
                w.BeginObject();
                w.Name("object"); w.Value(Clean(p.name));
                w.Name("name"); w.Value(English(p.displayNameToken));
                w.Name("costType"); w.Value(p.costType.ToString());
                w.Name("cost"); w.Value(p.cost);
                if (interactor != null) { w.Name("affordable"); w.Value(p.CanBeAffordedByInteractor(interactor)); }
                ctx.Where(w, p.transform.position);
                w.EndObject();
            }
            w.EndArray();
        }

        static void Pickups(JsonWriter w, Ctx ctx)
        {
            w.BeginArray();
            foreach (var g in InstanceTracker.GetInstancesList<GenericPickupController>().Where(g => g != null)
                .OrderBy(g => ctx.Distance(g.transform.position)).Take(NearestPickups))
            {
                var def = PickupCatalog.GetPickupDef(g.pickup.pickupIndex);
                w.BeginObject();
                w.Name("id"); w.Value(def != null ? def.internalName : "");
                w.Name("name"); w.Value(def != null ? English(def.nameToken) : "");
                ctx.Where(w, g.transform.position);
                w.EndObject();
            }
            w.EndArray();
        }

        static void Objectives(JsonWriter w)
        {
            w.BeginArray();
            var panel = UnityEngine.Object.FindObjectOfType<ObjectivePanelController>();
            var trackers = panel != null ? Trackers(panel) : null;
            if (trackers != null)
                foreach (var t in trackers)
                {
                    string text = t != null ? t.GetString() : null;
                    if (!string.IsNullOrEmpty(text)) w.Value(Clip(StripTags(text), 200));
                }
            w.EndArray();
        }

        static Func<ObjectivePanelController, List<ObjectivePanelController.ObjectiveTracker>> trackersField;

        static List<ObjectivePanelController.ObjectiveTracker> Trackers(ObjectivePanelController panel)
        {
            if (trackersField == null)
                trackersField = Bind.Instance<ObjectivePanelController, List<ObjectivePanelController.ObjectiveTracker>>(PluginRows.ObjectiveTrackers);
            return trackersField(panel);
        }

        static void Chat(JsonWriter w, Ctx ctx)
        {
            var log = EventHooks.ChatLog();
            int keep = ctx.Full ? 10 : 3;
            w.BeginArray();
            if (log != null)
                for (int i = Math.Max(0, log.Count - keep); i < log.Count; i++) w.Value(Clip(StripTags(log[i] ?? ""), 300));
            w.EndArray();
        }

        static void Perf(JsonWriter w)
        {
            w.BeginObject();
            w.Name("fps"); w.Value(FrameSnapshot.Fps);
            w.Name("timeScale"); w.Value(Math.Round(Time.timeScale, 3));
            w.Name("frameMs"); w.Value(Math.Round(Time.unscaledDeltaTime * 1000.0, 1));
            w.EndObject();
        }

        // ---- helpers ------------------------------------------------------------------------------------------

        internal static string English(string token)
        {
            if (string.IsNullOrEmpty(token)) return "";
            try { return StripTags(Language.GetString(token, "en")); } catch { return token; }
        }

        internal static string Clean(string name)
        {
            return EventHooks.Clean(name);
        }

        internal static double Frac(HealthComponent hc)
        {
            return Math.Round(hc.fullCombinedHealth > 0 ? hc.combinedHealth / hc.fullCombinedHealth : 0, 3);
        }

        static string StripTags(string s)
        {
            var sb = new System.Text.StringBuilder(s.Length);
            bool tag = false;
            foreach (char c in s)
            {
                if (c == '<') tag = true;
                else if (c == '>' && tag) tag = false;
                else if (!tag) sb.Append(c);
            }
            return sb.ToString().Trim();
        }

        static string Clip(string s, int max)
        {
            return s == null ? "" : s.Length <= max ? s : s.Substring(0, max);
        }

        static double Round(float v)
        {
            return Math.Round(v, 2);
        }

        static V3 V(Vector3 v)
        {
            return new V3(v.x, v.y, v.z);
        }
    }
}
