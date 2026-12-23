using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Runtime.CompilerServices;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>The game's event sources (PROTOCOL section 5), each bound through its GameMembers row in its own
    /// try/catch; a source that doesn't bind is listed in hello's selftests and the rest still work. Every handler
    /// copies what it reports out of the game's arguments before Events.Emit, and its body runs in a guarded,
    /// non-inlined method, so a game update that renames a field fails that handler, not the game's event.</summary>
    internal static class EventHooks
    {
        const double BigHitFraction = 0.2;
        internal static int PlayerZoneTeleports { get; private set; }
        internal static readonly TakeoffHits PlayerHits = new TakeoffHits();

        static readonly object warnGate = new object();
        static readonly HashSet<string> warned = new HashSet<string>(StringComparer.Ordinal);
        static readonly Dictionary<ItemIndex, int> lastItems = new Dictionary<ItemIndex, int>();
        static Func<Inventory, ItemIndex, int> countPermanent;
        static Func<Inventory, List<ItemIndex>> acquisitionOrder;
        static Func<IList<string>> chatLog;
        static Inventory lastInventory;

        /// <summary>The inventory's pickup order (for state.get's items).</summary>
        internal static List<ItemIndex> AcquisitionOrder(Inventory inv) { return acquisitionOrder(inv); }

        /// <summary>A permanent item count (for state.get's items).</summary>
        internal static int ItemCount(Inventory inv, ItemIndex item) { return countPermanent(inv, item); }

        /// <summary>The chat's lines, oldest first, or null.</summary>
        internal static IList<string> ChatLog() { return chatLog != null ? chatLog() : null; }
        static bool playerDied;
        static double dealt, taken, bossDealt;
        static CombatSquad chargingSquad;
        static long hitsDealt, hitsTaken;

        public static void Install()
        {
            var failed = new List<string>();
            Sub(failed, PluginRows.RunStartGlobal, (Action<Run>)OnRunStart);
            Sub(failed, PluginRows.RunDestroyGlobal, (Action<Run>)OnRunEnd);
            Sub(failed, PluginRows.ServerGameOver, (Action<Run, GameEndingDef>)OnGameOver);
            Sub(failed, PluginRows.StageStartGlobal, (Action<Stage>)OnStageStart);
            Sub(failed, PluginRows.ServerStageComplete, (Action<Stage>)OnStageComplete);
            Sub(failed, PluginRows.SceneDefChanged, (Action<SceneDef>)OnSceneChanged);
            AddToField(failed, PluginRows.PauseStart, (Action)OnPauseStart);
            AddToField(failed, PluginRows.PauseEnd, (Action)OnPauseEnd);
            Sub(failed, PluginRows.CharacterDeathServer, (Action<DamageReport>)OnDeath);
            Sub(failed, PluginRows.ServerDamageDealt, (Action<DamageReport>)OnDamage);
            Sub(failed, PluginRows.BlastHits, (Action<BlastAttack.HitPoint[], GameObject>)NovaWatch.Blast);
            Sub(failed, PluginRows.CharacterPickupItem, (Action<CharacterBody, PickupIndex, int>)OnPickup);
            Sub(failed, PluginRows.PurchaseGlobalServer, (Action<CostTypeDef.PayCostContext, CostTypeDef.PayCostResults>)OnPurchase);
            Sub(failed, PluginRows.InteractionsGlobal, (Action<Interactor, IInteractable, GameObject>)OnInteract);
            Sub(failed, PluginRows.EquipmentActivated, (Action<EquipmentSlot, EquipmentIndex>)OnEquipment);
            Sub(failed, PluginRows.BuffFirstStackGained, (Action<CharacterBody, BuffDef>)OnBuffAdded);
            Sub(failed, PluginRows.BuffFinalStackLost, (Action<CharacterBody, BuffDef>)OnBuffRemoved);
            Sub(failed, PluginRows.TeleporterBeginCharging, (Action<TeleporterInteraction>)OnTeleporterCharging);
            Sub(failed, PluginRows.TeleporterCharged, (Action<TeleporterInteraction>)OnTeleporterCharged);
            Sub(failed, PluginRows.TeleporterFinish, (Action<TeleporterInteraction>)OnTeleporterFinished);
            Sub(failed, PluginRows.BossGroupStart, (Action<BossGroup>)OnBossStart);
            Sub(failed, PluginRows.BossGroupDefeated, (Action<BossGroup>)OnBossDefeated);
            Sub(failed, PluginRows.CharacterLevelUp, (Action<CharacterBody>)OnLevelUp);
            Sub(failed, PluginRows.BodyStartGlobal, (Action<CharacterBody>)OnBodyStart);
            Sub(failed, PluginRows.MapZoneTeleport, (Action<CharacterBody>)OnMapTeleport);
            Sub(failed, PluginRows.ChatChanged, (Action)OnChat);
            try
            {
                countPermanent = RunPilot.Bind.Call<Func<Inventory, ItemIndex, int>>(PluginRows.InventoryCountPermanent);
                acquisitionOrder = RunPilot.Bind.Instance<Inventory, List<ItemIndex>>(PluginRows.InventoryAcquisitionOrder);
                Sub(failed, PluginRows.InventoryChangedGlobal, (Action<Inventory>)OnInventory);
            }
            catch (Exception e) { failed.Add("inventory.changed (" + e.Message + ")"); }
            try { chatLog = RunPilot.Bind.Static<IList<string>>(PluginRows.ChatLog); }
            catch (Exception e) { failed.Add("chat text (" + e.Message + ")"); }

            string detail = failed.Count == 0 ? "every event source bound" : "not bound: " + string.Join("; ", failed.ToArray());
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("event_hooks", failed.Count == 0, detail));
        }

        static void OnMapTeleport(CharacterBody body)
        {
            try { NoteMapTeleport(body); }
            catch (Exception e) { Warn("autopilot.relocation", e); }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void NoteMapTeleport(CharacterBody body)
        {
            if (VirtualInput.Owner == InputOwner.Autopilot && body && body == GameReads.PlayerBody())
                ++PlayerZoneTeleports;
        }

        static void Sub(List<string> failed, GameMember row, Delegate handler)
        {
            try
            {
                var evt = RunPilot.Bind.Event(row);
                if (evt.EventHandlerType != handler.GetType())
                    throw new LayerFailed(row.Type + "." + row.Name + " is " + evt.EventHandlerType + ", not " + handler.GetType());
                evt.AddEventHandler(null, handler);
            }
            catch (Exception e) { failed.Add(row.Name + " (" + e.Message + ")"); }
        }

        /// <summary>PauseManager's two hooks are public static Action fields, not events.</summary>
        static void AddToField(List<string> failed, GameMember row, Action handler)
        {
            try
            {
                var f = RunPilot.Bind.Field(row);
                if (!f.IsStatic || f.FieldType != typeof(Action)) throw new LayerFailed(row.Type + "." + row.Name + " isn't a static Action field");
                f.SetValue(null, Delegate.Combine((Delegate)f.GetValue(null), handler));
            }
            catch (Exception e) { failed.Add(row.Name + " (" + e.Message + ")"); }
        }

        /// <summary>player.respawn emits player.respawned itself, so the body start after it isn't reported again.</summary>
        internal static void ForgetDeath()
        {
            playerDied = false;
        }

        internal static void Warn(string source, Exception e)
        {
            lock (warnGate)
                if (!warned.Add(source)) return;
            RunPilotState.Log?.LogWarning("RunPilot: the " + source + " event handler failed: " + e.GetType().Name + ": " + e.Message);
        }

        /// <summary>damage.summary, once a second while the player deals or takes damage. The pump calls it.</summary>
        public static void Second()
        {
            if (hitsDealt == 0 && hitsTaken == 0) return;
            double d = dealt, tk = taken, toBoss = bossDealt;
            bossDealt = 0;
            long hd = hitsDealt, ht = hitsTaken;
            dealt = taken = 0;
            hitsDealt = hitsTaken = 0;
            Events.Emit("damage.summary", w =>
            {
                w.Name("dealt"); w.Value(Math.Round(d, 2));
                w.Name("bossDealt"); w.Value(Math.Round(toBoss, 2));
                w.Name("taken"); w.Value(Math.Round(tk, 2));
                w.Name("hitsDealt"); w.Value(hd);
                w.Name("hitsTaken"); w.Value(ht);
            });
        }

        /// <summary>A position as PROTOCOL writes it: [x,y,z] rounded to 0.01.</summary>
        internal static void Vec(JsonWriter w, Vector3 v)
        {
            w.BeginArray();
            w.Value(Math.Round(v.x, 2));
            w.Value(Math.Round(v.y, 2));
            w.Value(Math.Round(v.z, 2));
            w.EndArray();
        }

        internal static string Clean(string name)
        {
            return name?.Replace("(Clone)", "").Trim();
        }

        static bool IsPlayer(CharacterBody body)
        {
            return body != null && body.isPlayerControlled;
        }

        // --- run and stage ---

        static void OnRunStart(Run run) { try { RunStart(run); } catch (Exception e) { Warn("run.start", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void RunStart(Run run)
        {
            lastInventory = null;
            lastItems.Clear();
            playerDied = false;
            SpawnGroups.Clear();
            Spawner.Reset();
            God.Reset();
            string seed = run != null ? run.seed.ToString(CultureInfo.InvariantCulture) : null;
            Events.Emit("run.start", w => { w.Name("seed"); w.Value(seed); });
        }

        static void OnRunEnd(Run run) { try { Events.Emit("run.end", null); } catch (Exception e) { Warn("run.end", e); } }

        static void OnGameOver(Run run, GameEndingDef ending) { try { GameOver(ending); } catch (Exception e) { Warn("run.gameover", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void GameOver(GameEndingDef ending)
        {
            string name = ending != null ? ending.cachedName : null;
            bool win = ending != null && ending.isWin;
            Events.Emit("run.gameover", w => { w.Name("ending"); w.Value(name); w.Name("win"); w.Value(win); });
        }

        static void OnStageStart(Stage stage) { try { StageEvent("stage.start", stage); } catch (Exception e) { Warn("stage.start", e); } }

        static void OnStageComplete(Stage stage) { try { StageEvent("stage.complete", stage); } catch (Exception e) { Warn("stage.complete", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void StageEvent(string kind, Stage stage)
        {
            if (kind == "stage.start")
            {
                PlayerHits.Clear();
                chargingSquad = null;
                bossDealt = 0;
            }
            string scene = stage != null && stage.sceneDef != null ? stage.sceneDef.cachedName : null;
            Events.Emit(kind, w => { w.Name("scene"); w.Value(scene); });
        }

        static void OnSceneChanged(SceneDef def) { try { SceneChanged(def); } catch (Exception e) { Warn("scene.changed", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void SceneChanged(SceneDef def)
        {
            string scene = def != null ? def.cachedName : null;
            Events.Emit("scene.changed", w => { w.Name("scene"); w.Value(scene); });
        }

        static void OnPauseStart() { try { Events.Emit("pause.changed", w => { w.Name("paused"); w.Value(true); }); } catch (Exception e) { Warn("pause.changed", e); } }

        static void OnPauseEnd() { try { Events.Emit("pause.changed", w => { w.Name("paused"); w.Value(false); }); } catch (Exception e) { Warn("pause.changed", e); } }

        // --- combat ---

        static void OnDeath(DamageReport r) { try { Death(r); } catch (Exception e) { Warn("character.death", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Death(DamageReport r)
        {
            if (r == null) return;
            string victim = BodyCatalog.GetBodyName(r.victimBodyIndex), killer = BodyCatalog.GetBodyName(r.attackerBodyIndex);
            string team = r.victimTeamIndex.ToString();
            string damageType = r.damageInfo != null ? r.damageInfo.damageType.ToString() : null;
            bool player = IsPlayer(r.victimBody);
            bool hasPos = r.victimBody != null;
            Vector3 pos = hasPos ? r.victimBody.corePosition : Vector3.zero;
            if (player) playerDied = true;
            Events.Emit("character.death", w =>
            {
                w.Name("victim"); w.Value(victim);
                w.Name("killer"); w.Value(killer);
                w.Name("team"); w.Value(team);
                w.Name("damageType"); w.Value(damageType);
                w.Name("player"); w.Value(player);
                w.Name("position"); if (hasPos) Vec(w, pos); else w.Null();
            });
        }

        static void OnDamage(DamageReport r) { try { Damage(r); } catch (Exception e) { Warn("damage", e); } }

        /// <summary>Runs on every hit, so it allocates only for a big hit on the player. The ledger comes first: it also
        /// takes the hits that land while the player has no body.</summary>
        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Damage(DamageReport r)
        {
            if (r == null) return;
            NovaWatch.Damage(r);
            CombatLog.Hit(r);
            var player = GameReads.PlayerBody();
            if (player == null) return;
            float amount = r.damageDealt;
            if (r.attackerBody == player)
            {
                NovaWatch.Outgoing(r);
                dealt += amount;
                hitsDealt++;
                if (chargingSquad && r.victimBody && r.victimBody.master &&
                    chargingSquad.ContainsMember(r.victimBody.master)) bossDealt += amount;
            }
            if (r.victimBody != player) return;
            WatchSets.Shots?.Damage(r);
            taken += amount;
            hitsTaken++;
            // Small hits can also launch the player. Keep this optional read
            // separate from the ordinary damage summary and big-hit event.
            if (AutopilotRun.Current != null)
            {
                try { NoteForce(r); }
                catch (Exception e) { Warn("takeoff force", e); }
            }
            var hc = player.healthComponent;
            float full = hc != null ? hc.fullCombinedHealth : 0f;
            if (!(full > 0f) || amount < BigHitFraction * full) return;
            string attacker = BodyCatalog.GetBodyName(r.attackerBodyIndex);
            double fraction = Math.Round(amount / full, 3), left = hc.combinedHealth;
            Events.Emit("damage.player", w =>
            {
                w.Name("damage"); w.Value(Math.Round((double)amount, 2));
                w.Name("fraction"); w.Value(fraction);
                w.Name("attacker"); w.Value(attacker);
                w.Name("health"); w.Value(Math.Round(left, 2));
            });
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void NoteForce(DamageReport r)
        {
            if (r.damageInfo == null) return;
            var f = r.damageInfo.force;
            string attacker = r.attackerBodyIndex == BodyIndex.None ? null : BodyCatalog.GetBodyName(r.attackerBodyIndex);
            PlayerHits.Note(Time.time, attacker, r.damageDealt, new V3(f.x, f.y, f.z));
        }

        // --- items and interactions ---

        static void OnPickup(CharacterBody body, PickupIndex pickup, int count) { try { Pickup(body, pickup, count); } catch (Exception e) { Warn("item.pickup", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Pickup(CharacterBody body, PickupIndex pickup, int count)
        {
            string item = PickupCatalog.GetPickupDef(pickup)?.internalName;
            string who = body != null ? Clean(body.name) : null;
            bool player = IsPlayer(body);
            Events.Emit("item.pickup", w =>
            {
                w.Name("item"); w.Value(item);
                w.Name("count"); w.Value((long)count);
                w.Name("body"); w.Value(who);
                w.Name("player"); w.Value(player);
            });
        }

        static void OnInventory(Inventory inv) { try { InventoryChanged(inv); } catch (Exception e) { Warn("inventory.changed", e); } }

        /// <summary>The player's inventory only: the change in permanent counts since its last change.</summary>
        [MethodImpl(MethodImplOptions.NoInlining)]
        static void InventoryChanged(Inventory inv)
        {
            var player = GameReads.PlayerBody();
            if (inv == null || player == null || player.inventory != inv) return;
            if (!ReferenceEquals(inv, lastInventory))
            {
                lastInventory = inv;
                lastItems.Clear();
            }
            var now = new Dictionary<ItemIndex, int>();
            foreach (var idx in acquisitionOrder(inv).ToArray())
            {
                int n = countPermanent(inv, idx);
                if (n > 0) now[idx] = n;
            }
            var changes = new List<KeyValuePair<string, int[]>>();
            foreach (var kv in now)
            {
                lastItems.TryGetValue(kv.Key, out int before);
                if (kv.Value != before) changes.Add(new KeyValuePair<string, int[]>(ItemCatalog.GetItemDef(kv.Key)?.name, new[] { kv.Value - before, kv.Value }));
            }
            foreach (var kv in lastItems)
                if (!now.ContainsKey(kv.Key)) changes.Add(new KeyValuePair<string, int[]>(ItemCatalog.GetItemDef(kv.Key)?.name, new[] { -kv.Value, 0 }));
            lastItems.Clear();
            foreach (var kv in now) lastItems[kv.Key] = kv.Value;
            if (changes.Count == 0) return;
            Events.Emit("inventory.changed", w =>
            {
                w.Name("changes");
                w.BeginArray();
                foreach (var c in changes)
                {
                    w.BeginObject();
                    w.Name("item"); w.Value(c.Key);
                    w.Name("delta"); w.Value((long)c.Value[0]);
                    w.Name("count"); w.Value((long)c.Value[1]);
                    w.EndObject();
                }
                w.EndArray();
            });
        }

        static void OnPurchase(CostTypeDef.PayCostContext context, CostTypeDef.PayCostResults results) { try { Purchase(context, results); } catch (Exception e) { Warn("purchase", e); } }

        /// <summary>Both arguments are pool rentals, returned right after the invoke: everything is copied here.</summary>
        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Purchase(CostTypeDef.PayCostContext context, CostTypeDef.PayCostResults results)
        {
            if (context == null) return;
            string obj = context.purchasedObject != null ? Clean(context.purchasedObject.name) : null;
            string reward = null;
            try { reward = ChestReward(context.purchasedObject); }
            catch (Exception e) { Warn("purchase.reward", e); }
            string costType = context.costTypeDef?.name;
            long cost = context.cost;
            bool player = IsPlayer(context.activatorBody);
            var items = new List<string>();
            if (results != null)
            {
                var stacks = results.itemStacksTaken;
                for (int i = 0; i < stacks.Count; i++) items.Add(ItemCatalog.GetItemDef(stacks[i].itemIndex)?.name);
            }
            string[] equipment = results != null ? results.equipmentTaken.Select(i => EquipmentCatalog.GetEquipmentDef(i)?.name).ToArray() : new string[0];
            Events.Emit("purchase", w =>
            {
                w.Name("object"); w.Value(obj);
                if (!string.IsNullOrEmpty(reward)) { w.Name("reward"); w.Value(reward); }
                w.Name("costType"); w.Value(costType);
                w.Name("cost"); w.Value(cost);
                w.Name("player"); w.Value(player);
                w.Name("itemsTaken"); Names(w, items.ToArray());
                w.Name("equipmentTaken"); Names(w, equipment);
            });
        }

        // A game update or a modded chest must not suppress the purchase event.
        [MethodImpl(MethodImplOptions.NoInlining)]
        static string ChestReward(GameObject source)
        {
            var chest = source ? source.GetComponent<ChestBehavior>() : null;
            return chest ? PickupCatalog.GetPickupDef(chest.currentPickup.pickupIndex)?.internalName : null;
        }

        static void Names(JsonWriter w, string[] names)
        {
            w.BeginArray();
            foreach (var n in names) w.Value(n);
            w.EndArray();
        }

        static void OnInteract(Interactor interactor, IInteractable interactable, GameObject target) { try { Interact(interactor, target); } catch (Exception e) { Warn("interact", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Interact(Interactor interactor, GameObject target)
        {
            string obj = target != null ? Clean(target.name) : null;
            bool player = interactor != null && IsPlayer(interactor.GetComponent<CharacterBody>());
            bool hasId = target != null;
            long id = hasId ? target.GetInstanceID() : 0;       // the act interact step matches its own target by it
            Events.Emit("interact", w =>
            {
                w.Name("object"); w.Value(obj);
                w.Name("id"); if (hasId) w.Value(id); else w.Null();
                w.Name("player"); w.Value(player);
            });
        }

        static void OnEquipment(EquipmentSlot slot, EquipmentIndex index) { try { Equipment(slot, index); } catch (Exception e) { Warn("equipment.used", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Equipment(EquipmentSlot slot, EquipmentIndex index)
        {
            string equipment = EquipmentCatalog.GetEquipmentDef(index)?.name;
            bool player = slot != null && IsPlayer(slot.characterBody);
            Events.Emit("equipment.used", w => { w.Name("equipment"); w.Value(equipment); w.Name("player"); w.Value(player); });
        }

        // --- buffs (player only) ---

        static void OnBuffAdded(CharacterBody body, BuffDef def) { try { Buff("buff.added", body, def); } catch (Exception e) { Warn("buff.added", e); } }

        static void OnBuffRemoved(CharacterBody body, BuffDef def) { try { Buff("buff.removed", body, def); } catch (Exception e) { Warn("buff.removed", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Buff(string kind, CharacterBody body, BuffDef def)
        {
            if (!IsPlayer(body)) return;
            string buff = def != null ? def.name : null;
            Events.Emit(kind, w => { w.Name("buff"); w.Value(buff); });
        }

        // --- teleporter and boss ---

        static void OnTeleporterCharging(TeleporterInteraction tp) { try { Teleporter("charging", tp); } catch (Exception e) { Warn("teleporter.state", e); } }

        static void OnTeleporterCharged(TeleporterInteraction tp) { try { Teleporter("charged", tp); } catch (Exception e) { Warn("teleporter.state", e); } }

        static void OnTeleporterFinished(TeleporterInteraction tp) { try { Teleporter("finished", tp); } catch (Exception e) { Warn("teleporter.state", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Teleporter(string state, TeleporterInteraction tp)
        {
            double charge;
            try { charge = tp != null ? Math.Round(tp.chargeFraction, 3) : 0; }
            catch (NullReferenceException) { charge = 0; }
            Events.Emit("teleporter.state", w => { w.Name("state"); w.Value(state); w.Name("charge"); w.Value(charge); });
        }

        static void OnBossStart(BossGroup group) { try { Boss("boss.start", group); } catch (Exception e) { Warn("boss.start", e); } }

        static void OnBossDefeated(BossGroup group) { try { Boss("boss.defeated", group); } catch (Exception e) { Warn("boss.defeated", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Boss(string kind, BossGroup group)
        {
            string name = group != null ? group.bestObservedName : null;
            if (group && group.GetComponent<TeleporterInteraction>())
                chargingSquad = kind == "boss.start" ? group.combatSquad : null;
            Events.Emit(kind, w => { w.Name("name"); w.Value(name); });
        }

        // --- player ---

        static void OnLevelUp(CharacterBody body) { try { LevelUp(body); } catch (Exception e) { Warn("player.levelup", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void LevelUp(CharacterBody body)
        {
            if (!IsPlayer(body)) return;
            double level = body.level;
            Events.Emit("player.levelup", w => { w.Name("level"); w.Value(level); });
        }

        static void OnBodyStart(CharacterBody body) { try { BodyStart(body); } catch (Exception e) { Warn("player.respawned", e); } }

        /// <summary>A player body that starts after that player died.</summary>
        [MethodImpl(MethodImplOptions.NoInlining)]
        static void BodyStart(CharacterBody body)
        {
            if (!playerDied || !IsPlayer(body)) return;
            playerDied = false;
            string name = Clean(body.name);
            Vector3 pos = body.transform.position;
            Events.Emit("player.respawned", w => { w.Name("body"); w.Value(name); w.Name("position"); Vec(w, pos); });
        }

        // --- chat ---

        static void OnChat() { try { ChatLine(); } catch (Exception e) { Warn("chat", e); } }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void ChatLine()
        {
            var log = chatLog?.Invoke();
            if (log == null || log.Count == 0) return;
            string text = log[log.Count - 1];
            if (text != null && text.Length > 500) text = text.Substring(0, 500);
            Events.Emit("chat", w => { w.Name("text"); w.Value(text); });
        }
    }
}
