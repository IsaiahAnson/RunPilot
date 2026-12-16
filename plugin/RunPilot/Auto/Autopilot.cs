using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>The autopilot (design 9.10): every frame it looks at the world, asks AutopilotPolicy for a goal and
    /// plays that goal through VirtualInput (owner Autopilot) and the look controller. It fights what it can see,
    /// picks up what lies near, buys chests it can pay for, starts the teleporter, stays in its zone and leaves.
    /// It calls no game method that changes state: it walks, aims and presses buttons like a player.</summary>
    internal static class Autopilot
    {
        static string VisibleItem(GameObject source)
        {
            var shop = source.GetComponent<ShopTerminalBehavior>();
            if (!shop || shop.pickupIndexIsHidden) return null;
            var item = PickupCatalog.GetPickupDef(shop.CurrentPickup().pickupIndex)?.internalName;
            return item != null && item.StartsWith("ItemIndex.", StringComparison.Ordinal) ? item : null;
        }

        /// <summary>What a dropped pickup is, by the game's internal name ("ItemIndex.Mushroom"), or "".</summary>
        static string PickupName(GameObject pickup)
        {
            var g = pickup ? pickup.GetComponent<GenericPickupController>() : null;
            var def = g != null ? PickupCatalog.GetPickupDef(g.pickup.pickupIndex) : null;
            return def != null ? def.internalName : "";
        }

        /// <summary>Whether touching this dropped pickup gets it, by the game's own rule. A read that throws counts as yes.</summary>
        static bool TakenOnContact(GameObject pickup, CharacterBody body)
        {
            try { return ContactPickup.Taken(ContactFacts(pickup, body)); }
            catch (Exception e)
            {
                // A read that fails is no reason to stop fetching items: walk to it as before, and standing on
                // one the game doesn't give still ends in a give-up. Said once, or it would fill the log.
                if (!contactWarned)
                {
                    contactWarned = true;
                    RunPilotState.Log?.LogWarning("RunPilot: the pickup rule could not be read, so every dropped pickup counts as fetchable: " + e.GetType().Name + ": " + e.Message);
                }
                return true;
            }
        }

        static bool contactWarned;

        /// <summary>The facts GenericPickupController.OnTriggerStay decides on. Its rarer reasons (an exclusive item
        /// group, the junk item) are not read: such a pickup is still found out by standing on it.</summary>
        static ContactPickup.Facts ContactFacts(GameObject pickup, CharacterBody body)
        {
            var f = new ContactPickup.Facts();
            var g = pickup ? pickup.GetComponent<GenericPickupController>() : null;
            var def = g != null ? PickupCatalog.GetPickupDef(g.pickup.pickupIndex) : null;
            if (def == null) { f.Unknown = true; return f; }
            var inv = body != null ? body.inventory : null;
            f.CoinValue = (int)def.coinValue;
            if (def.itemIndex != ItemIndex.None)
            {
                f.IsItem = true;
                var item = ItemCatalog.GetItemDef(def.itemIndex);
                var tier = item != null ? ItemTierCatalog.GetItemTierDef(item.tier) : null;
                if (tier != null)
                    f.Rule = tier.pickupRules == ItemTierDef.PickupRules.ConfirmAll ? ContactPickup.ConfirmAll
                        : tier.pickupRules == ItemTierDef.PickupRules.ConfirmFirst ? ContactPickup.ConfirmFirst : ContactPickup.Default;
                f.Held = inv != null ? inv.GetItemCountEffective(def.itemIndex) : 0;
            }
            if (def.equipmentIndex != EquipmentIndex.None)
            {
                f.IsEquipment = true;
                var equipment = EquipmentCatalog.GetEquipmentDef(def.equipmentIndex);
                f.LunarEquipment = equipment != null && equipment.isLunar;
                f.SlotsFull = inv != null && inv.EquipmentSetFull();
            }
            f.Refused = def.keyItemIndex != KeyItemIndex.None && inv != null && inv.keyItemIndex != KeyItemIndex.None;
            return f;
        }

        const float SenseEveryS = 0.25f, LootEveryS = 1f, EnemyRangeM = 60f, LookAtWithinM = 12f;
        const double TargetPatienceS = 30;
        /// <summary>Saving up, it stands this close to the chest: near enough to buy at once, with room to fight.</summary>
        const double SaveUpWithinM = 4;
        /// <summary>Path measurements for the chest survey per look (four looks a second).</summary>
        const int LegsPerLook = 2;
        const float TapEveryS = 1f, ProgressEveryS = 2f, ArrivedNoUseS = 4f, WhereEveryS = 10f;
        static readonly HashSet<string> Counted = new HashSet<string>(StringComparer.Ordinal) { "purchase", "item.pickup", "character.death" };

        /// <summary>What the loop knows about the world, refreshed a few times a second.</summary>
        sealed class Sight
        {
            public WorldView View;
            public readonly EquippedStyle Equipped = new EquippedStyle();
            public CombatStyle Style;
            public bool TargetBoss, AirTarget;
            public HurtBox LastTarget, Boss;
            public Collider Shape;
            public double ContactRange()
            {
                if (!Body || !Enemy) return 0;
                var at = Body.corePosition;
                double center = Vector3.Distance(at, Enemy.transform.position);
                if (!Shape || !Shape.enabled) return center;
                return Style.Contact(center, Vector3.Distance(at, Shape.ClosestPoint(at)));
            }
            public bool LastBossVisible;
            public float NextCombat;
            public readonly Reward Reward = new Reward();
            public readonly ShopFocus ShopFocus = new ShopFocus();
            public BossSearch Search = new BossSearch();
            public Vector3? Vantage;
            public readonly List<Vector3> Contacts = new List<Vector3>(12);
            public SearchPoint SearchPoint;
            public CharacterBody Body;
            public Recovery Recovery = new Recovery();
            public Danger Danger;
            public bool Rejoin;
            public Vector3 LastThreat;
            public HurtBox Enemy;
            public SceneTargets.Found Chest, Pickup, SaveChest;
            /// <summary>How the distance to Chest was read: RouteProgress.Line, Careful or Bold.</summary>
            public int ChestKind;
            public ChestPick Opportunity;
            public int Affordable, ChanceAttempts;
            public readonly List<SceneTargets.Found> Chances = new List<SceneTargets.Found>();
            /// <summary>The same for Pickup.</summary>
            public int PickupKind;
            /// <summary>The items in sight this look, by id.</summary>
            public readonly Dictionary<string, SceneTargets.Found> Items = new Dictionary<string, SceneTargets.Found>(StringComparer.Ordinal);
            /// <summary>The pickups in reach this look that it leaves, because the game only gives them for the
            /// interact button: id to the pickup's internal name.</summary>
            public readonly Dictionary<string, string> Left = new Dictionary<string, string>(StringComparer.Ordinal);
            /// <summary>Paid item sources including candidates for saving up, by id.</summary>
            public readonly Dictionary<string, SceneTargets.Found> Offers = new Dictionary<string, SceneTargets.Found>(StringComparer.Ordinal);
            public readonly List<SceneTargets.Found> Short = new List<SceneTargets.Found>();
            public readonly List<double> ShortCosts = new List<double>(), ShortDists = new List<double>();
            public TeleporterInteraction Teleporter;
            public float NextSense, NextLoot;
            public bool Surveyed, Scouted;
            public readonly List<SceneTargets.Found> Funds = new List<SceneTargets.Found>();
            public List<SceneTargets.Found> Loot = new List<SceneTargets.Found>();
        }

        public static IEnumerator Start(AutopilotOptions options)
        {
            return Run(options);
        }

        static IEnumerator Run(AutopilotOptions options)
        {
            // Take first: when input control is off it throws, and no run may be left behind to block the next start.
            VirtualInput.Take();
            var run = AutopilotRun.Begin(options, Time.time);
            run.Speed = Math.Round(Time.timeScale, 2);
            var nav = new Navigator();
            var mover = new FightMover();
            var skip = new SkipList();
            var patience = new Patience(TargetPatienceS);
            var tpProgress = new RouteProgress(TargetPatienceS);
            var errand = new ChestErrand();
            var survey = new ChestSurvey();
            var chestPatience = new ChestPatience(TargetPatienceS);
            var items = new ItemErrand();
            var zoneReturn = new ZoneReturn();
            var ledge = new LedgeFall();
            string leftAs = null, leftStep = null;
            Vector3 leftVel = Vector3.zero, leftIntent = Vector3.zero;
            bool leftRedirected = false, wasCovering = false, leftFallback = false, leftDrop = false;
            bool? shootingBoss = null;
            float retreatAt = -1;
            bool leftJump = false, leftDodge = false, leftEdge = false, wasGrounded = true;
            CharacterBody ledgeBody = null;
            string lootSaid = null, fetchSaid = null;
            var leftSaid = new HashSet<string>(StringComparer.Ordinal);
            var sight = new Sight();
            object aimed = null;
            int aimChanges = 0;
            float nextSkill = 0f, nextTap = 0f, nextProgress = 0f, arrivedAt = -1f, nextWhere = 0f;
            string usingId = null;
            // The stage the player is on: it moves on only when the next stage has started, not when this one completes.
            int stage = Stage();
            run.OnStage(stage, Time.time);
            float stageBegan = Time.time;
            ApEnd end = ApEnd.None;
            var still = new Standstill(Time.time, options.Until.Timed);
            string hopeless = null;
            string lastTarget = null;
            VirtualInput.Owner = InputOwner.Autopilot;
            VirtualInput.Hold();
            try
            {
                Events.Emit("autopilot.begin", w =>
                {
                    w.Name("stage"); w.Value(stage);
                    options.Write(w);
                    w.Name("speed"); w.Value(run.Speed);
                    w.Name("charge"); w.Value(Director.Charge);
                });
                // The benchmark expands "all" from the live catalog, including newly added survivors.
                Events.Emit("autopilot.roster", w =>
                {
                    w.Name("bodies"); w.BeginArray();
                    foreach (var survivor in SurvivorCatalog.allSurvivorDefs)
                        if (survivor && survivor.bodyPrefab && !survivor.hidden) w.Value(survivor.bodyPrefab.name);
                    w.EndArray();
                });
                long cursor = Events.Ring.LastSeq;
                while (true)
                {
                    string lastEvent = null;
                    foreach (var e in Events.Ring.Read(cursor, null, 256).Items)
                    {
                        cursor = e.Seq;
                        int opened = run.StageChests;
                        run.Count(e.Kind, e.Data);
                        if (run.StageChests > opened && options.Loot != LootMode.None)
                        {
                            EndReward(sight, "next purchase", Time.time);
                            sight.Reward.Paid(Time.time, (e.Data as JsonObject)?.Str("reward"));
                            sight.NextLoot = sight.NextSense = 0;
                        }
                        if (e.Kind == "purchase" && e.Data is JsonObject payment && payment.Bool("player") &&
                            payment.Str("costType") == "Money" && Objectives.ChanceName(payment.Str("object")) &&
                            options.Loot == LootMode.Full)
                        {
                            sight.ChanceAttempts++;
                            EndReward(sight, "next purchase", Time.time);
                            sight.Reward.Paid(Time.time, chance: true);
                            sight.NextLoot = sight.NextSense = 0;
                        }
                        if (e.Kind == "item.pickup" && e.Data is JsonObject pickup && pickup.Bool("player") && sight.Reward.Accepts(pickup.Str("item")))
                        {
                            EndReward(sight, "pickup", Time.time);
                            sight.NextSense = 0;
                        }
                        still.Note(e.Kind, e.Data, Time.time);
                        if (e.Kind == "stage.start")
                        {
                            EndReward(sight, "stage changed", Time.time);
                            stage = Stage();
                            run.OnStage(stage, Time.time);
                            stageBegan = Time.time;
                            nav.Release();
                            mover.Release();
                            retreatAt = -1;
                            wasCovering = false;
                            shootingBoss = null;
                            sight = new Sight();
                            zoneReturn.Drop();
                            tpProgress.Reset();
                            errand.Reset();
                            survey.Reset();
                            chestPatience.Reset();
                            items.Reset();
                            lootSaid = fetchSaid = null;
                            leftSaid.Clear();
                        }
                        if (e.Kind != "autopilot.goal" && e.Kind != "autopilot.stuck") lastEvent = e.Kind;
                        end = run.Check(VirtualInput.Owner == InputOwner.Autopilot, Time.time, stage, e.Kind, e.Data);
                        if (end != ApEnd.None) break;
                    }
                    if (end == ApEnd.None) end = run.Check(VirtualInput.Owner == InputOwner.Autopilot, Time.time, stage, lastEvent);
                    if (end == ApEnd.None && RoR2.Run.instance == null) end = ApEnd.RunOver;
                    if (end == ApEnd.None && (hopeless = still.Why(Time.time, Clock.Ms / 1000.0, GameSpeed.PausedByOthers())) != null)
                    {
                        end = ApEnd.Hopeless;
                        Events.Emit("autopilot.hopeless", w => { w.Name("goal"); w.Value(run.Goal.ToString()); w.Name("stage"); w.Value(stage); w.Name("why"); w.Value(hopeless); });
                    }
                    if (end != ApEnd.None) break;

                    var body = GameReads.PlayerBody();
                    if (body == null) { nav.Release(); mover.Release(); }
                    float now = Time.time;
                    if (Time.timeScale == 0f) { yield return null; continue; }
                    // A run that starts in the drop pod (run.start pod): until it is out, nothing else it could do works.
                    var pod = Conditions.Pod(body);
                    if (pod)
                    {
                        if (pod.exitAllowed && now >= nextTap && !VirtualInput.Buttons.Pending(Btn.Interact))
                        {
                            VirtualInput.Buttons.Tap(Btn.Interact);
                            nextTap = now + TapEveryS;
                        }
                        yield return null;
                        continue;
                    }
                    if (now >= sight.NextSense)
                    {
                        sight.NextSense = now + SenseEveryS;
                        Sense(body, sight, skip, now, nav, survey, items, StageSeconds(now - stageBegan), options.Loot, run.StageChests);
                        foreach (var kv in sight.Left)
                        {
                            if (!leftSaid.Add(kv.Key)) continue;        // once per pickup and stage
                            string leftId = kv.Key, leftItem = kv.Value;
                            Events.Emit("autopilot.skip", w => { w.Name("target"); w.Value(leftId); w.Name("item"); w.Value(leftItem); w.Name("why"); w.Value("needs the interact button"); });
                        }
                    }
                    sight.View.stageSeconds = StageSeconds(now - stageBegan);
                    errand.Note(run.Goal);
                    sight.View.saving = errand.Saving;
                    sight.View.returning = zoneReturn.Note(sight.View.tpState == TpState.Charging, sight.View.inZone, sight.View.zoneFrac);
                    if (sight.Reward.Expired(now)) EndReward(sight, "deadline", now);
                    else if (!AutopilotPolicy.ChestsCount(sight.View.tpState)) EndReward(sight, "teleporter active", now);
                    sight.Reward.Update(ref sight.View, now);
                    var goal = AutopilotPolicy.Choose(sight.View);
                    object priorAim = aimed;
                    if (run.SetGoal(goal, now))
                    {
                        Events.Emit("autopilot.goal", w =>
                        {
                            w.Name("goal"); w.Value(goal.ToString());
                            // Counters describe the interval ending just before this decision.
                            if (body)
                            {
                                w.Name("pos"); EventHooks.Vec(w, body.footPosition);
                                w.Name("visible"); w.Value(sight.View.enemiesInRange > 0);
                                w.Name("aimChanges"); w.Value(aimChanges);
                                w.Name("walkStops"); w.Value(nav.WalkStops);
                                w.Name("pathResets"); w.Value(nav.PathResets);
                            }
                            if (goal == Goal.Retreat)
                            {
                                retreatAt = now;
                                w.Name("why"); w.Value(sight.Recovery.Reason ?? "health");
                                w.Name("hp"); w.Value(Math.Round(sight.View.hpFrac, 3));
                            }
                            else if (retreatAt >= 0)
                            {
                                w.Name("retreatSeconds"); w.Value(Math.Round(now - retreatAt, 2));
                                w.Name("retreatEnd"); w.Value(sight.View.noBody ? "body lost" :
                                    sight.View.hpFrac >= .60 ? "recovered" : "lost sight");
                                w.Name("exitHp"); w.Value(Math.Round(sight.View.hpFrac, 3));
                                retreatAt = -1;
                            }
                            if (goal == Goal.Prepare || goal == Goal.StartTeleporter)
                            {
                                w.Name("hp"); w.Value(Math.Round(sight.View.hpFrac, 2));
                                w.Name("level"); w.Value(sight.View.level);
                                w.Name("noGear"); w.Value(sight.View.noGear);
                            }
                        });
                        arrivedAt = -1f;
                        usingId = null;
                    }

                    bool fire = false;
                    SceneTargets.Found use = null;
                    Vector3? walkTo = null, fightAt = null;
                    bool chasing = false;
                    HurtBox aimEnemy = null;
                    double within = 2;
                    switch (goal)
                    {
                        case Goal.Fight:
                        case Goal.Retreat:
                            if (goal == Goal.Retreat && sight.Rejoin) goto case Goal.HoldZone;
                            if (sight.Enemy != null)
                            {
                                var enemy = sight.Enemy;
                                aimEnemy = enemy;
                                fire = true;
                                // Far off, it walks the ground graph toward the enemy. In range it never stands
                                // still: the fight mover circles, backs off, dodges and stays in the zone.
                                if (goal == Goal.Fight && sight.View.tpState != TpState.Charging && sight.View.nearestEnemyDist > Math.Max(sight.AirTarget ? 20 : 14, sight.Style.Far))
                                {
                                    walkTo = enemy.transform.position;
                                    chasing = true;
                                    within = sight.Style.Far;
                                }
                                else fightAt = goal == Goal.Retreat ? sight.LastThreat : enemy.transform.position;
                            }
                            else if (goal == Goal.Retreat) fightAt = sight.LastThreat;
                            break;
                        case Goal.Prepare: break;
                        case Goal.WaitForDrop:
                        case Goal.Pickup:
                            if (sight.Enemy) { fire = true; aimEnemy = sight.Enemy; }
                            if (goal == Goal.Pickup && sight.Pickup != null && sight.Pickup.Object) { walkTo = sight.Pickup.Object.transform.position; within = 0.4; usingId = sight.Pickup.Info.Id; }
                            break;
                        case Goal.Loot:
                            use = sight.Chest;
                            break;
                        case Goal.SaveUp:           // head for an inexpensive chest while earning the price
                            if (sight.SaveChest != null && sight.SaveChest.Object)
                            {
                                walkTo = sight.SaveChest.Object.transform.position;
                                within = SaveUpWithinM;
                                usingId = sight.SaveChest.Info.Id;
                            }
                            break;
                        case Goal.GoToTeleporter:       // walks there aiming at it, and taps as soon as it is in reach
                        case Goal.StartTeleporter:
                        case Goal.Leave:
                            if (sight.Teleporter) use = new SceneTargets.Found { Object = sight.Teleporter.gameObject, Info = new Candidate { Id = "teleporter", Name = "Teleporter", Kind = "teleporter" } };
                            break;
                        case Goal.HoldZone:
                            if (sight.Enemy && Objectives.EvadeInZone(sight.View))
                            {
                                aimEnemy = sight.Enemy;
                                fightAt = sight.Enemy.transform.position;
                                break;
                            }
                            if (sight.Teleporter && Objectives.WalkToZone(sight.View)) { walkTo = sight.Teleporter.transform.position; within = 3; }
                            else if (goal == Goal.HoldZone && sight.Teleporter && sight.SearchPoint != SearchPoint.None)
                            {
                                walkTo = sight.SearchPoint == SearchPoint.LastSight ? sight.Vantage : sight.Teleporter.transform.position;
                                within = 3;
                                chasing = true;
                            }
                            // On the way back into the zone it still shoots what it can see.
                            if (sight.Enemy != null)
                            {
                                var seen = sight.Enemy;
                                Aim(ref aimed, seen, () => seen ? seen.transform.position : (Vector3?)null, "enemy");
                                fire = true;
                            }
                            break;
                    }

                    // Keep interacting by camera ray at close range. Further away
                    // let the walker set direction while the player aims at threats.
                    if (sight.Enemy && body && (goal == Goal.SaveUp ||
                        (goal == Goal.Loot && use != null && use.Object &&
                         Vector3.Distance(body.footPosition, use.Object.transform.position) > LookAtWithinM)))
                    {
                        aimEnemy = sight.Enemy;
                        fire = true;
                    }

                    bool shopInReach = false;
                    if (use != null && use.Object && body != null)
                    {
                        var go = use.Object;
                        usingId = use.Info.Id;
                        // The interact button picks by the camera ray, so close up it looks at the thing itself.
                        if (Vector3.Distance(body.footPosition, go.transform.position) <= LookAtWithinM)
                            Aim(ref aimed, go, () => go ? Walks.Center(go) : (Vector3?)null, use.Info.Name);
                        if (Walks.InReach(body, go))
                        {
                            nav.Stop();
                            arrivedAt = -1f;
                            // The walker can enter reach between two looks. Do not tap on
                            // the stale GoToTeleporter goal before checking readiness (#107).
                            shopInReach = use.Info.Name == "MultiShopTerminal";
                            if (use.Info.Id == "teleporter" && Objectives.Prepare(sight.View, inReach: true))
                                sight.NextSense = 0;
                            else if (shopInReach && VisibleItem(go) == null)
                                sight.NextSense = 0;
                            else if ((!shopInReach || sight.ShopFocus.Ready(use.Info.Id, now)) &&
                                now >= nextTap && !VirtualInput.Buttons.Pending(Btn.Interact))
                            {
                                if (shopInReach)
                                    EventHooks.LastOffer.Remember(go.GetInstanceID(), VisibleItem(go), now);
                                VirtualInput.Buttons.Tap(Btn.Interact);
                                nextTap = now + TapEveryS;
                                if (use.Info.Id == "teleporter" && sight.View.tpState == TpState.Idle)
                                    Events.Emit("autopilot.activate", w =>
                                    {
                                        w.Name("hp"); w.Value(Math.Round(sight.View.hpFrac, 3));
                                        w.Name("level"); w.Value(sight.View.level);
                                        w.Name("noGear"); w.Value(sight.View.noGear);
                                        w.Name("bought"); w.Value(run.StageChests);
                                        w.Name("money"); w.Value(sight.View.money);
                                        w.Name("affordable"); w.Value(sight.Affordable);
                                        w.Name("chanceAttempts"); w.Value(sight.ChanceAttempts);
                                    });
                            }
                        }
                        else { walkTo = go.transform.position; within = 1; }
                    }

                    if (!shopInReach) sight.ShopFocus.Ready(null, now);

                    // A new chest or item starts with a clean slate, even under the same goal.
                    string target = use != null ? use.Info.Id : goal == Goal.Pickup && sight.Pickup != null ? sight.Pickup.Info.Id
                        : goal == Goal.SaveUp && sight.SaveChest != null ? sight.SaveChest.Info.Id : null;
                    if (target != lastTarget)
                    {
                        lastTarget = target;
                        arrivedAt = -1f;
                        nav.Stop();
                        // Coming back to an item from further away, "closer" counts from here: the nearest point
                        // of the last try may not be beaten in the time that is left.
                        if (goal == Goal.Pickup && sight.Pickup != null && sight.Pickup.Object && body != null)
                            patience.Rebase(target, Vector3.Distance(body.footPosition, sight.Pickup.Object.transform.position));
                    }
                    // Which chest it goes for, once per chest: how far it is and how that was read, and how much
                    // longer the way to the teleporter gets through it.
                    if (goal == Goal.Loot && use != null && use == sight.Chest && use.Info.Id != lootSaid)
                    {
                        lootSaid = use.Info.Id;
                        string chest = use.Info.Id, chestName = use.Info.Name;
                        double path = Math.Round(sight.View.LootPath), detour = Math.Round(sight.View.chestDetourM);
                        bool known = sight.View.chestDetourM > 0;
                        string how = sight.ChestKind == RouteProgress.Bold ? "bold" : sight.ChestKind == RouteProgress.Careful ? "careful" : "line";
                        Events.Emit("autopilot.loot", w =>
                        {
                            w.Name("target"); w.Value(chest); w.Name("name"); w.Value(chestName);
                            w.Name("dist"); w.Value(path); w.Name("how"); w.Value(how);
                            w.Name("paired"); w.Value(sight.View.nearbyPair);
                            // 0 is a chest that lies on the way; null is a detour nobody measured.
                            w.Name("detour"); if (known) w.Value(detour); else w.Null();
                        });
                    }
                    // The same for an item, and the seconds it gets in all run while it is the goal.
                    if (goal == Goal.Pickup && sight.Pickup != null)
                    {
                        string item = sight.Pickup.Info.Id, itemName = sight.Pickup.Info.Name;
                        if (item != fetchSaid)
                        {
                            fetchSaid = item;
                            string pickupIs = PickupName(sight.Pickup.Object);
                            double path = Math.Round(sight.View.pickupDist);
                            string how = sight.PickupKind == RouteProgress.Bold ? "bold" : sight.PickupKind == RouteProgress.Careful ? "careful" : "line";
                            Events.Emit("autopilot.fetch", w =>
                            {
                                w.Name("target"); w.Value(item); w.Name("name"); w.Value(itemName);
                                w.Name("dist"); w.Value(path); w.Name("how"); w.Value(how);
                                w.Name("item"); w.Value(pickupIs);
                            });
                        }
                        if (items.Spend(item, Time.deltaTime))
                        {
                            run.Stucks++;
                            Events.Emit("autopilot.stuck", w => { w.Name("goal"); w.Value("Pickup"); w.Name("target"); w.Value(itemName); w.Name("id"); w.Value(item); w.Name("why"); w.Value("out of time"); });
                            sight.NextSense = 0f;
                        }
                    }
                    if (walkTo == null) nav.Stop();
                    // Before the walker runs: the two share the sprint button, and the one that lets go last wins.
                    if (fightAt == null || body == null) mover.Stop();

                    if (walkTo != null && body != null)
                    {
                        // On a long leg it looks where it walks: the game only lets a body sprint the way it looks.
                        if (!fire && Vector3.Distance(body.footPosition, walkTo.Value) > LookAtWithinM) Aim(ref aimed, nav, nav.Ahead, "path");
                        bool shootingOnRoute = fire && (goal == Goal.SaveUp || goal == Goal.Loot || goal == Goal.Pickup);
                        var res = nav.Step(body, walkTo.Value, within, !chasing, guardFallback: true,
                            allowSprint: !shootingOnRoute);
                        bool gaveUp = res == NavResult.Stuck || res == NavResult.NoPath;
                        string gaveUpWhy = res == NavResult.Stuck ? "stuck" : res == NavResult.NoPath ? "no path" : null;
                        if (res == NavResult.Arrived && (use != null || goal == Goal.Pickup))
                        {
                            // Next to it, but the interact button still doesn't pick it, or standing on a pickup the
                            // game doesn't grant: give it a few seconds, then move on.
                            if (arrivedAt < 0f) arrivedAt = now;
                            else if (now - arrivedAt > ArrivedNoUseS) { gaveUp = true; gaveUpWhy = "there, not taken"; }
                        }
                        if (gaveUp)
                        {
                            run.Stucks++;
                            // No way to the middle of the zone: better to fight where it stands than to walk at a cliff.
                            if (goal == Goal.HoldZone) zoneReturn.Drop();
                            string what = usingId ?? goal.ToString();
                            string why = gaveUpWhy;
                            Vector3 stoodAt = body.footPosition, headedTo = nav.LastNext;
                            Events.Emit("autopilot.stuck", w =>
                            {
                                w.Name("goal"); w.Value(goal.ToString()); w.Name("target"); w.Value(what); w.Name("why"); w.Value(why);
                                w.Name("pos"); EventHooks.Vec(w, stoodAt); w.Name("next"); EventHooks.Vec(w, headedTo);
                            });
                            if (usingId != null && usingId != "teleporter") skip.Skip(usingId, now);
                            if (goal == Goal.Pickup) { items.GaveUp(usingId); patience.Reset(usingId); }
                            arrivedAt = -1f;
                            sight.NextSense = 0f;
                        }
                    }

                    double metres = body && body == sight.Body ? sight.ContactRange() : 0;
                    // After the walker has had its say: in a fight the mover sets the move, every frame.
                    if (fightAt != null && body != null)
                    {
                        var zone = sight.View.tpState == TpState.Charging && sight.Teleporter ? sight.Teleporter.holdoutZoneController : null;
                        var step = mover.Step(body, fightAt.Value, goal == Goal.Retreat, zone, sight.Style, sight.Danger,
                            sight.Contacts, sight.Recovery.Reason == "pressure" || sight.Recovery.Reason == "burst", sight.Style.Melee ? metres : 0,
                            sight.AirTarget && goal == Goal.Fight && sight.Enemy ? sight.Enemy : null);
                        fire = step.fire && aimEnemy != null;
                        // The game only lets a body sprint the way it looks, so running away looks away.
                        if (step.sprint) { Aim(ref aimed, mover, mover.Ahead, "away"); aimEnemy = null; }
                    }
                    bool covering = fightAt.HasValue && mover.SeekingCover;
                    if (covering != wasCovering)
                    {
                        wasCovering = covering;
                        Events.Emit("autopilot.cover", w =>
                        {
                            w.Name("seeking"); w.Value(covering);
                            w.Name("danger"); w.Value(sight.Danger.ToString());
                        });
                    }
                    if (aimEnemy != null)
                    {
                        var enemy = aimEnemy;
                        Aim(ref aimed, enemy, () => enemy ? enemy.transform.position : (Vector3?)null, "enemy");
                    }

                    string after = goal == Goal.Pickup && sight.Pickup != null ? sight.Pickup.Info.Id
                        : use != null && use.Info.Id != "teleporter" ? use.Info.Id : null;
                    GameObject afterObject = goal == Goal.Pickup && sight.Pickup != null ? sight.Pickup.Object : use != null ? use.Object : null;
                    double afterDist = afterObject && body != null ? Vector3.Distance(body.footPosition, afterObject.transform.position) : double.NaN;
                    // For a chest "closer" is the survey's reading, path where there is one: the straight line
                    // grows for half a minute on a path that leads around. ChestPatience keeps the three ways of
                    // reading apart and knows a fight on the way from a new errand.
                    bool lootChest = goal == Goal.Loot && use != null && use == sight.Chest && after != null;
                    bool onTheWay = goal == Goal.Fight || goal == Goal.Retreat || goal == Goal.Pickup;
                    bool outOfPatience = lootChest
                        ? chestPatience.Spend(after, false, Time.deltaTime, sight.ChestKind, sight.View.LootPath)
                        : chestPatience.Spend(null, onTheWay, Time.deltaTime, RouteProgress.Line, 0) | patience.Spend(after, Time.deltaTime, afterDist);
                    if (outOfPatience)
                    {
                        // Half a minute after one chest or item without getting it: leave it for a while.
                        run.Stucks++;
                        string name = goal == Goal.Pickup ? sight.Pickup.Info.Name : use.Info.Name, gaveUpOn = after;
                        Events.Emit("autopilot.stuck", w => { w.Name("goal"); w.Value(goal.ToString()); w.Name("target"); w.Value(name); w.Name("id"); w.Value(gaveUpOn); w.Name("why"); w.Value("out of patience"); });
                        skip.Skip(after, now);
                        if (goal == Goal.Pickup) items.GaveUp(after);
                        patience.Reset(after);
                        sight.NextSense = 0f;
                    }

                    // The teleporter is never skipped, but half a minute without getting closer is worth a line.
                    if (use != null && use.Info.Id == "teleporter" && use.Object && body != null)
                    {
                        double tpDist = Vector3.Distance(body.footPosition, use.Object.transform.position);
                        // Progress is path left, when there is a path: the straight line says nothing on a winding
                        // map. Without one the straight line counts, in a band of its own so the two never mix.
                        // RouteProgress keeps the three ways of reading the distance apart.
                        double? onPath = nav.PathLeftTo(use.Object.transform.position);
                        double left = onPath ?? tpDist;
                        int kind = onPath == null ? RouteProgress.Line : nav.Bold ? RouteProgress.Bold : RouteProgress.Careful;
                        if (!nav.PathLeftPending && tpProgress.Spend(now, Time.deltaTime, kind, left))
                        {
                            run.Stucks++;
                            bool agent = nav.HasAgent, reach = nav.LastReachable;
                            double gap = Math.Round(nav.LastHeightGap, 1), d = Math.Round(tpDist, 1);
                            Vector3 at = body.footPosition, headedTo = nav.LastNext;
                            // Half a minute and no closer: whatever the walker holds, it isn't working.
                            nav.Refresh();
                            Events.Emit("autopilot.stuck", w =>
                            {
                                w.Name("goal"); w.Value(goal.ToString()); w.Name("target"); w.Value("teleporter");
                                w.Name("pos"); EventHooks.Vec(w, at); w.Name("next"); EventHooks.Vec(w, headedTo);
                                w.Name("why"); w.Value("no closer in 30 s"); w.Name("dist"); w.Value(d);
                                w.Name("pathLeft"); if (onPath != null) w.Value(Math.Round(left, 1)); else w.Null(); w.Name("heightGap"); w.Value(gap); w.Name("navAgent"); w.Value(agent); w.Name("reachable"); w.Value(reach);
                            });
                        }
                    }

                    var buttons = VirtualInput.Buttons;
                    bool primary = fire && sight.Style.UsePrimary(metres);
                    if (primary) buttons.Hold(Btn.Primary); else buttons.Release(Btn.Primary);
                    bool chargingNow = sight.View.tpState == TpState.Charging;
                    bool firingAtBoss = chargingNow && primary && sight.TargetBoss;
                    if (shootingBoss != firingAtBoss && (chargingNow || shootingBoss == true))
                    {
                        Events.Emit("autopilot.bossFire", w => { w.Name("held"); w.Value(firingAtBoss); });
                        shootingBoss = firingAtBoss;
                    }
                    if (fire && body && sight.Enemy && now >= nextSkill)
                    {
                        nextSkill = now + (float)sight.Style.TapInterval;
                        var skills = body.skillLocator;
                        if (skills != null)
                        {
                            bool special = skills.special != null && sight.Style.SpecialInReach(metres)
                                && skills.special.IsReady() && !buttons.Pending(Btn.Special);
                            if (special && sight.Equipped.DashSpecial)
                            {
                                bool clear = mover.ClearForDash(body, sight.Enemy.transform.position, sight.Style.UtilityLook);
                                special = goal == Goal.Retreat
                                    ? Escape.CounterDash(sight.Style, metres, sight.Danger, clear) : clear;
                            }
                            bool secondary = skills.secondary != null && sight.Style.SecondaryInReach(metres)
                                && skills.secondary.IsReady() && !buttons.Pending(Btn.Secondary);
                            if (secondary || special)
                            {
                                var slot = special && (!secondary || sight.Style.SpecialFirst(metres, sight.TargetBoss))
                                    ? Btn.Special : Btn.Secondary;
                                buttons.Tap(slot);
                                if (sight.Style.Melee) Events.Emit("autopilot.melee", w =>
                                {
                                    w.Name("tap"); w.Value(slot.ToString());
                                    w.Name("metres"); w.Value(Math.Round(metres, 1));
                                    w.Name("retreat"); w.Value(goal == Goal.Retreat);
                                    w.Name("boss"); w.Value(sight.TargetBoss);
                                });
                            }
                        }
                    }
                    if (!fire && use == null && fightAt == null && walkTo == null && aimed != null) { LookController.Stop(); aimed = null; }

                    if (!ReferenceEquals(priorAim, aimed)) aimChanges++;

                    // Off a ledge: where it stood, and what it was doing when it left the ground. Rounds kept ending
                    // up under the teleporter's plateau in the middle of a charge, and nothing said how.
                    // Another body, or none: where the last one stood, on this stage or the one before, is not
                    // where this one fell from.
                    if (body != ledgeBody)
                    {
                        ledgeBody = body;
                        ledge.Reset();
                        wasGrounded = true;
                        leftAs = leftStep = null;
                        leftJump = leftDodge = leftEdge = false;
                    }
                    if (body != null)
                    {
                        var m = body.characterMotor;
                        bool onGround = m == null || m.isGrounded;
                        Vector3 foot = body.footPosition;
                        if (wasGrounded && !onGround)
                        {
                            leftAs = goal.ToString();
                            leftVel = m.velocity;
                            leftIntent = fightAt.HasValue
                                ? new Vector3((float)mover.LastMove.X, 0, (float)mover.LastMove.Z) : nav.LastMove;
                            leftRedirected = fightAt.HasValue ? mover.Redirected : nav.Redirected;
                            leftFallback = walkTo.HasValue && nav.Fallback;
                            leftDrop = walkTo.HasValue && nav.PlannedDrop;
                            leftJump = mover.JumpAt >= 0f && now - mover.JumpAt < 0.5f;
                            leftDodge = mover.DodgeAt >= 0f && now - mover.DodgeAt < 1.5f;
                            leftEdge = fightAt.HasValue ? mover.LastEdge : nav.Redirected;
                            var st = mover.LastStep;
                            leftStep = fightAt == null ? "walk" : st.toZone ? "toZone" : (st.radial > 0 ? "in" : st.radial < 0 ? "out" : "hold") + (st.strafe != 0 ? "+strafe" : "");
                        }
                        wasGrounded = onGround;
                        if (ledge.Note(onGround, foot.x, foot.y, foot.z, now))
                        {
                            var from = new Vector3((float)ledge.FromX, (float)ledge.FromY, (float)ledge.FromZ);
                            string fellAs = leftAs ?? goal.ToString(), how = leftStep ?? "walk";
                            Vector3 vel = leftVel;
                            bool sawEdge = leftEdge, jumped = leftJump, dodged = leftDodge, dodgedInAir = mover.DodgeAt >= ledge.LeftAt;
                            double airS = Math.Round(now - ledge.LeftAt, 1);
                            double zoneAt = sight.View.tpState == TpState.Charging ? Math.Round(sight.View.zoneFrac, 2) : 0;
                            Events.Emit("autopilot.fall", w =>
                            {
                                w.Name("goal"); w.Value(fellAs); w.Name("from"); EventHooks.Vec(w, from); w.Name("pos"); EventHooks.Vec(w, foot);
                                w.Name("move"); w.Value(how); w.Name("vel"); EventHooks.Vec(w, vel);
                                w.Name("intent"); EventHooks.Vec(w, leftIntent);
                                w.Name("redirected"); w.Value(leftRedirected);
                                w.Name("fallback"); w.Value(leftFallback);
                                w.Name("plannedDrop"); w.Value(leftDrop);
                                w.Name("jumped"); w.Value(jumped); w.Name("dodged"); w.Value(dodged); w.Name("dodgedInAir"); w.Value(dodgedInAir); w.Name("sawEdge"); w.Value(sawEdge); w.Name("airS"); w.Value(airS);
                                if (zoneAt > 0) { w.Name("zone"); w.Value(zoneAt); }
                            });
                        }
                    }

                    // A breadcrumb every ten seconds: where it is, what it is after and whether a path leads there.
                    if (now >= nextWhere && body != null)
                    {
                        nextWhere = now + WhereEveryS;
                        Vector3 at = body.footPosition;
                        double hp = Math.Round(sight.View.hpFrac, 2);
                        bool charging = sight.View.tpState == TpState.Charging && sight.Teleporter;
                        double zoneFrac = charging ? Math.Round(sight.View.zoneFrac, 2) : 0, charge = charging ? Math.Round(sight.Teleporter.chargeFraction, 2) : 0;
                        bool walking = walkTo != null, reach = nav.LastReachable, boldPlan = nav.Bold;
                        double? pathLeft = walking ? nav.PathLeftTo(walkTo.Value) : null;
                        Events.Emit("autopilot.where", w =>
                        {
                            w.Name("pos"); EventHooks.Vec(w, at); w.Name("goal"); w.Value(goal.ToString()); w.Name("hp"); w.Value(hp);
                            if (sight.View.tpState == TpState.Idle)
                            {
                                w.Name("money"); w.Value(sight.View.money);
                                w.Name("affordable"); w.Value(sight.Affordable);
                                w.Name("chestPath"); w.Value(Math.Round(sight.View.affordableChestDist));
                                w.Name("chanceOffers"); w.Value(sight.Chances.Count);
                                w.Name("chancePath"); w.Value(Math.Round(sight.View.sparePath));
                                var offer = sight.Opportunity;
                                if (offer.id != null)
                                {
                                    w.Name("nearestPath"); w.Value(Math.Round(offer.dist));
                                    if (offer.detour > 0) { w.Name("detour"); w.Value(Math.Round(offer.detour)); }
                                    w.Name("how"); w.Value(offer.kind == RouteProgress.Careful ? "careful" :
                                        offer.kind == RouteProgress.Bold ? "bold" : "line");
                                }
                                w.Name("enemies"); w.Value(sight.View.enemiesInRange);
                            }
                            if (zoneFrac > 0) { w.Name("zone"); w.Value(zoneFrac); }
                            if (charging) { w.Name("charge"); w.Value(charge); }
                            if (walking) { w.Name("reachable"); w.Value(reach); w.Name("bold"); w.Value(boldPlan); if (pathLeft != null) { w.Name("pathLeft"); w.Value(Math.Round(pathLeft.Value)); } }
                        });
                    }

                    if (now >= nextProgress)
                    {
                        nextProgress = now + ProgressEveryS;
                        yield return new JobProgress(Summary(run, sight, null));
                    }
                    yield return null;
                }
            }
            finally
            {
                run.End();
                nav.Release(letGo: VirtualInput.Owner != InputOwner.Claude);
                if (VirtualInput.Owner != InputOwner.Claude) mover.Release();
                // When another job took the input (owner Claude), its buttons and look are not this run's to let go.
                if (VirtualInput.Owner != InputOwner.Claude)
                {
                    LookController.Stop();
                    VirtualInput.ReleaseAll();
                }
                VirtualInput.Unhold();
            }
            if (end == ApEnd.Cancelled)
            {
                LastSummary = Summary(run, sight, "cancelled");
                throw new ApiException(ErrorKind.Cancelled, "the autopilot lost the input (a person or a lapsed lease took it)");
            }
            if (end == ApEnd.Hopeless)
            {
                LastSummary = Summary(run, sight, "hopeless");
                LastSummary["why"] = new JsonString(hopeless);
                throw new ApiException(ErrorKind.Timeout, "the round got nowhere any more (" + run.Goal + " on stage " + stage + "): " + hopeless, data: LastSummary);
            }
            LastSummary = Summary(run, sight, end == ApEnd.Stopped ? "stopped" : end == ApEnd.RunOver ? "run over" : "done");
            yield return LastSummary;
        }

        /// <summary>The last finished run's summary, for autopilot.status and autopilot.stop.</summary>
        public static JsonObject LastSummary;

        public static JsonObject Status()
        {
            var run = AutopilotRun.Current;
            var o = new JsonObject();
            o["running"] = run != null ? JsonBool.True : JsonBool.False;
            if (run != null)
            {
                o["goal"] = new JsonString(run.Goal.ToString());
                o["since"] = new JsonNumber(Math.Round(run.Since, 2));
            }
            o["summary"] = run != null ? Summary(run, null, null) : (JsonValue)LastSummary ?? JsonNull.Instance;
            return o;
        }

        static JsonObject Summary(AutopilotRun run, Sight sight, string ended)
        {
            var o = new JsonObject();
            if (ended != null) o["ended"] = new JsonString(ended);
            o["goal"] = new JsonString(run.Goal.ToString());
            o["stage"] = new JsonNumber(Stage());
            o["loot"] = new JsonString(run.Options.LootName);
            o["speed"] = new JsonNumber(run.Speed);
            o["kills"] = new JsonNumber(run.Kills);
            o["items"] = new JsonNumber(run.Items);
            o["purchases"] = new JsonNumber(run.Purchases);
            o["stucks"] = new JsonNumber(run.Stucks);
            o["goalChanges"] = new JsonNumber(run.GoalChanges);
            o["seconds"] = new JsonNumber(Math.Round(Time.time - run.Began, 1));
            if (sight != null) o["money"] = new JsonNumber(sight.View.money);
            if (ended != null) o["stages"] = run.Stages(Time.time);
            return o;
        }

        /// <summary>The run's stage number, from 1.</summary>
        /// <summary>Game seconds since this stage started; the fallback counts from the autopilot's own start.</summary>
        static double StageSeconds(float fallback)
        {
            var st = RoR2.Stage.instance;
            return st ? st.entryTime.timeSince : fallback;
        }

        static int Stage()
        {
            var run = RoR2.Run.instance;
            return run != null ? run.stageClearCount + 1 : 0;
        }

        static void Aim(ref object aimed, object key, Func<Vector3?> point, string label)
        {
            if (ReferenceEquals(aimed, key) && VirtualInput.Look != null) return;
            aimed = key;
            LookController.Aim(new LookTarget { Label = label, Point = point });
        }

        static void EndReward(Sight sight, string reason, float now)
        {
            if (!sight.Reward.Pending) return;
            sight.Reward.Close();
            if (sight.Reward.Chance)
            {
                // A shrine can pay nothing. Keep these waits out of chest
                // reward counts even if a different item was picked up.
                Events.Emit("autopilot.chance", w =>
                {
                    w.Name("why"); w.Value(reason);
                    w.Name("seconds"); w.Value(Math.Round(sight.Reward.Age(now), 2));
                });
                return;
            }
            Events.Emit("autopilot.reward", w =>
            {
                w.Name("why"); w.Value(reason);
                if (!string.IsNullOrEmpty(sight.Reward.Expected)) { w.Name("expected"); w.Value(sight.Reward.Expected); }
                w.Name("seconds"); w.Value(Math.Round(sight.Reward.Age(now), 2));
            });
        }

        static bool HasGear(Inventory inv)
        {
            if (!inv) return false;
            if (inv.currentEquipmentIndex != EquipmentIndex.None) return true;
            foreach (var index in inv.itemAcquisitionOrder)
            {
                var def = ItemCatalog.GetItemDef(index);
                if (def && !def.hidden && inv.GetItemCountEffective(index) > 0) return true;
            }
            return false;
        }

        // Target changes plus a heartbeat allow a benchmark to distinguish an unseen boss
        // from a visible one the pilot passed up. Selection is not proof of damage.
        static void NoteCombat(Sight s, WorldView v, float now)
        {
            bool visible = s.Boss != null;
            if (ReferenceEquals(s.Enemy, s.LastTarget) && visible == s.LastBossVisible && now < s.NextCombat) return;
            s.LastTarget = s.Enemy;
            s.LastBossVisible = visible;
            s.NextCombat = now + 2;
            var target = s.Enemy && s.Enemy.healthComponent ? s.Enemy.healthComponent.body : null;
            Events.Emit("autopilot.combat", w =>
            {
                w.Name("target"); w.Value(target ? BodyCatalog.GetBodyName(target.bodyIndex) : "");
                w.Name("bossVisible"); w.Value(visible);
                w.Name("bossTarget"); w.Value(s.TargetBoss);
                if (s.Enemy && s.Body && s.Style.Melee)
                {
                    w.Name("aimDistance"); w.Value(Math.Round(Vector3.Distance(s.Body.corePosition, s.Enemy.transform.position), 2));
                    w.Name("contactDistance"); w.Value(Math.Round(s.ContactRange(), 2));
                }
                if (visible) { w.Name("bossHp"); w.Value(Math.Round(s.Boss.healthComponent.combinedHealthFraction, 3)); }
                w.Name("danger"); w.Value(s.Danger.ToString());
                w.Name("hp"); w.Value(Math.Round(v.hpFrac, 2));
                w.Name("style"); w.Value(s.Style.ToString());
            });
        }

        static Danger Telegraph(CharacterBody body)
        {
            foreach (var machine in body.GetComponents<EntityStateMachine>())
            {
                if (machine.state is EntityStates.VagrantMonster.ChargeMegaNova ||
                    machine.state is EntityStates.VagrantMonster.FireMegaNova) return Danger.Nova;
                if (machine.state is EntityStates.TitanMonster.ChargeMegaLaser ||
                    machine.state is EntityStates.TitanMonster.FireMegaLaser) return Danger.Laser;
            }
            return Danger.None;
        }

        static void Sense(CharacterBody body, Sight s, SkipList skip, float now, Navigator nav, ChestSurvey survey, ItemErrand items, double stageSeconds, LootMode loot, int bought)
        {
            var v = new WorldView { loot = loot, bought = bought };
            double itemRange = AutopilotPolicy.ItemRangeM(loot);
            s.Enemy = null;
            var savingFor = s.SaveChest != null ? s.SaveChest.Object : null;
            s.Chest = s.Pickup = s.SaveChest = null;
            s.Short.Clear();
            s.Funds.Clear();
            s.Chances.Clear();
            s.ShortCosts.Clear();
            s.ShortDists.Clear();
            s.Offers.Clear();
            s.Affordable = 0;
            s.Items.Clear();
            s.Left.Clear();
            s.Teleporter = TeleporterInteraction.instance;
            if (body == null || body.healthComponent == null || !body.healthComponent.alive)
            {
                v.noBody = true;
                s.View = v;
                return;
            }
            if (s.Body != body)
            {
                s.Body = body;
                s.Recovery = new Recovery();
                s.Search = new BossSearch();
                s.Vantage = null;
                s.SearchPoint = SearchPoint.None;
            }
            v.hpFrac = body.healthComponent.combinedHealthFraction;
            v.money = body.master != null ? body.master.money : 0;
            v.level = body.level;
            s.Style = s.Equipped.Read(body);

            var group = s.Teleporter && s.Teleporter.isCharging ? s.Teleporter.GetComponent<BossGroup>() : null;
            var squad = group ? group.combatSquad : null;
            bool bossAlive = squad && squad.readOnlyMembersList.Count > 0;
            var search = new BullseyeSearch
            {
                viewer = body,
                searchOrigin = body.corePosition,
                searchDirection = Vector3.forward,
                maxAngleFilter = 180f,
                maxDistanceFilter = BossSearch.Range(s.Teleporter ? s.Teleporter.chargeFraction : 0, bossAlive, EnemyRangeM),
                teamMaskFilter = TeamMask.GetEnemyTeams(body.teamComponent.teamIndex),
                filterByLoS = true,
                filterByDistinctEntity = true,
                sortMode = BullseyeSearch.SortMode.Distance,
            };
            search.RefreshCandidates();
            search.FilterOutGameObject(body.gameObject);
            s.Danger = Danger.None;
            s.Boss = null;
            s.TargetBoss = false;
            HurtBox threat = null;
            s.Contacts.Clear();
            foreach (var hurt in search.GetResults())
            {
                if (hurt == null) continue;
                var other = hurt.healthComponent ? hurt.healthComponent.body : null;
                bool member = other && squad && other.master && squad.ContainsMember(other.master);
                float range = Vector3.Distance(body.corePosition, hurt.transform.position);
                if (range > EnemyRangeM && !member) continue;
                if (s.Enemy == null)
                {
                    s.Enemy = hurt;
                    v.nearestEnemyDist = range;
                }
                if (range < 24 && s.Contacts.Count < 12) s.Contacts.Add(hurt.transform.position);
                v.enemiesInRange++;
                if (!other) continue;
                if (!s.Boss && member) s.Boss = hurt;
                if (!other.isBoss && hurt != s.Boss) continue;
                var warning = Telegraph(other);
                if (warning == Danger.None) continue;
                threat = hurt;
                s.Danger = warning;
            }

            v.recovering = s.Recovery.Note(now, v.hpFrac, s.Enemy != null, s.Danger, s.Style);
            if (threat) s.Enemy = threat;
            if (s.Enemy) s.LastThreat = s.Enemy.transform.position;
            // A ranged opening during recovery changes only aim. The nearest threat
            // still determines escape direction, spacing, and when to sprint.
            if (v.recovering && s.Boss && !threat)
            {
                var skills = body.skillLocator;
                bool canAnswer = s.Style.CanAnswer(Vector3.Distance(body.corePosition, s.Boss.transform.position),
                    skills && skills.secondary && skills.secondary.IsReady(),
                    skills && skills.special && skills.special.IsReady());
                if (Objectives.RecoveryTarget(v.recovering, true, v.nearestEnemyDist, s.Danger, canAnswer))
                    s.Enemy = s.Boss;
            }
            else if (!threat && Objectives.PreferBoss(group != null, s.Boss != null, v.nearestEnemyDist, v.hpFrac, v.recovering))
                s.Enemy = s.Boss;
            s.TargetBoss = s.Boss && s.Enemy == s.Boss;
            var candidate = s.Equipped.MercDash && s.Style.Melee && s.Enemy && s.Enemy.healthComponent
                ? s.Enemy.healthComponent.body : null;
            s.AirTarget = candidate && candidate.isFlying;
            // Use the selected hurtbox only, without seeking targets through obstacles.
            // ClosestPoint is supported on primitive and convex collision shapes.
            var shape = s.Style.Melee && s.Enemy ? s.Enemy.GetComponent<Collider>() : null;
            s.Shape = shape is BoxCollider || shape is SphereCollider || shape is CapsuleCollider ||
                (shape is MeshCollider mesh && mesh.convex) ? shape : null;
            v.noGear = !HasGear(body.inventory);

            if (now >= s.NextLoot)
            {
                s.NextLoot = now + LootEveryS;
                s.Loot = SceneTargets.Loot(body, loot == LootMode.Full && stageSeconds < AutopilotPolicy.FreeLootS);
                if (!s.Surveyed && stageSeconds >= 5 && loot == LootMode.Full)
                {
                    s.Surveyed = true;
                    foreach (var groupByName in s.Loot.Where(f => f.Info.Usable && (f.Info.Paid || f.Info.Kind == "barrel"))
                        .GroupBy(f => f.Info.Name))
                        Events.Emit("autopilot.supplies", w =>
                        {
                            w.Name("object"); w.Value(groupByName.Key);
                            w.Name("count"); w.Value(groupByName.Count());
                            w.Name("eligible"); w.Value(groupByName.Count(x => Objectives.ItemOffer(x.Info, loot) &&
                                (x.Info.Name != "MultiShopTerminal" || VisibleItem(x.Object) != null)));
                        });
                }
            }
            Vector3 foot = body.footPosition;
            var tp = s.Teleporter;
            if (tp)
            {
                v.tpState = tp.isInFinalSequence ? TpState.Finished : tp.isCharged ? TpState.Charged
                    : tp.isCharging || tp.isIdleToCharging ? TpState.Charging : tp.isIdle ? TpState.Idle : TpState.Unknown;
                double d = Vector3.Distance(foot, tp.transform.position);
                // Within reach of the interact button counts as there, however wide the teleporter's base is.
                v.tpDist = Walks.InReach(body, tp.gameObject) ? Math.Min(d, 1) : Math.Max(d, AutopilotPolicy.StartRangeM + 0.5);
                var zone = tp.holdoutZoneController;
                v.inZone = zone != null && zone.IsBodyInChargingRadius(body);
                // The game's own measure: from the middle of the body to the middle of the zone, height included.
                if (zone != null && zone.currentRadius > 0)
                    v.zoneFrac = Vector3.Distance(body.corePosition, zone.transform.position) / zone.currentRadius;
            }

            // Remember the player's grounded location, never the position of an invisible boss.
            if (s.Boss && v.inZone && body.characterMotor && body.characterMotor.isGrounded)
                s.Vantage = foot;
            bossAlive &= v.tpState == TpState.Charging;
            var searchPoint = s.Search.Note(now, tp ? tp.chargeFraction : 0, bossAlive,
                s.Boss != null, s.Vantage.HasValue);
            if (s.Enemy || v.recovering || !v.inZone || v.hpFrac < .60) searchPoint = SearchPoint.None;
            if (searchPoint != SearchPoint.None)
            {
                // Skip the last vantage when it is right here or across a ravine.
                // Recheck each sense in case the path has started to lead away.
                if (searchPoint == SearchPoint.LastSight && !ShortWalk(s.Vantage.Value)) searchPoint = SearchPoint.None;
                if (searchPoint == SearchPoint.Center && !ShortWalk(tp.transform.position)) searchPoint = SearchPoint.None;
                bool ShortWalk(Vector3 target)
                {
                    double? path = nav.Measure(body, foot, target, out int kind);
                    return BossSearch.Walkable(Vector3.Distance(foot, target), path, kind == RouteProgress.Bold);
                }
            }
            if (s.SearchPoint != searchPoint)
            {
                s.SearchPoint = searchPoint;
                Events.Emit("autopilot.search", w => { w.Name("point"); w.Value(searchPoint.ToString()); });
            }
            s.Rejoin = s.Recovery.Rejoin(v, s.Danger);
            if (v.tpState == TpState.Charging) NoteCombat(s, v, now);
            survey.Begin(tp);
            items.Begin();
            double reserve = double.PositiveInfinity;
            foreach (var f in s.Loot)
            {
                if (!f.Object || skip.IsSkipped(f.Info.Id, now)) continue;
                double d = Vector3.Distance(foot, f.Object.transform.position);
                if (f.Info.Kind == "pickup")
                {
                    // An item comes into question within itemRange; the one it has set out for stays in
                    // question wherever the way to it leads. While the teleporter charges none is fetched.
                    if (itemRange > 0 && v.tpState != TpState.Charging && (d <= itemRange || f.Info.Id == items.Current))
                    {
                        // One the game only gives for the interact button is not the autopilot's to fetch: it
                        // would stand on it, get nothing and give up. A lunar coin would also change the profile.
                        if (!TakenOnContact(f.Object, body))
                        {
                            items.Refuse(f.Info.Id, "needs the interact button");
                            s.Left[f.Info.Id] = PickupName(f.Object);
                        }
                        else
                        {
                            items.Offer(f.Info.Id, d);
                            s.Items[f.Info.Id] = f;
                        }
                    }
                }
                else if (f.Info.Kind == "barrel" && f.Info.Name == "Barrel1" && loot == LootMode.Full &&
                    v.tpState == TpState.Idle && stageSeconds < AutopilotPolicy.FreeLootS &&
                    v.level < AutopilotPolicy.ReadyLevel && d <= 120)
                {
                    s.Funds.Add(f);
                    survey.Offer(f.Info.Id, d, saving: true);
                    s.Offers[f.Info.Id] = f;
                }
                else if (Objectives.ItemOffer(f.Info, loot))
                {
                    var p = f.Object.GetComponent<PurchaseInteraction>();
                    if (p == null || !p.available) continue;
                    if (loot == LootMode.None || !AutopilotPolicy.ChestsCount(v.tpState)) continue;
                    if (f.Info.Name == "MultiShopTerminal" && VisibleItem(f.Object) == null) continue;
                    reserve = Math.Min(reserve, p.cost);
                    bool saving = p.cost > v.money;
                    if (saving)
                    {
                        if (loot != LootMode.Full || stageSeconds >= AutopilotPolicy.ReadyS ||
                            v.level >= AutopilotPolicy.ReadyLevel) continue;
                        s.Short.Add(f);
                        s.ShortCosts.Add(p.cost);
                        s.ShortDists.Add(d);
                    }
                    else s.Affordable++;
                    Vector3 at = f.Object.transform.position;
                    survey.Offer(f.Info.Id, d, saving, p.cost, new V3(at.x, at.y, at.z));
                    s.Offers[f.Info.Id] = f;
                }
                else if (v.tpState == TpState.Idle && stageSeconds < AutopilotPolicy.LootBudgetS &&
                    Objectives.ChanceOffer(f.Info, loot) && s.ChanceAttempts < Objectives.MaxAttempts && d <= 350)
                {
                    var p = f.Object.GetComponent<PurchaseInteraction>();
                    if (!p || !p.available || p.costType != CostTypeIndex.Money || p.cost <= 0 || p.cost > v.money) continue;
                    s.Chances.Add(f);
                    survey.Offer(f.Info.Id, d, saving: true);
                    s.Offers[f.Info.Id] = f;
                }
            }

            // The item to fetch is the errand's pick: close enough by path, and kept once it has set out. One run
            // of the path finder per look goes to the items, the rest to the chests.
            bool canMeasure = (s.Offers.Count > 0 || s.Items.Count > 0) && nav.CanMeasure(body);
            int legs = 0;
            string askItem = s.Items.Count > 0 ? items.Next(now) : null;
            SceneTargets.Found item;
            if (askItem != null)
            {
                int kind = RouteProgress.Line;
                double metres = double.PositiveInfinity;
                if (s.Items.TryGetValue(askItem, out item) && item.Object)
                {
                    Vector3 at = item.Object.transform.position;
                    // No ground graph or no agent: the straight line stands in, as before.
                    metres = canMeasure ? nav.Measure(body, foot, at, out kind) ?? double.PositiveInfinity : Vector3.Distance(foot, at);
                    // Only a search that ran counts, and it counts once: the chests always get a leg.
                    if (canMeasure) legs = 1;
                }
                items.Put(askItem, metres, kind, now);
            }
            var fetch = items.Pick();
            if (items.Dropped != null)
            {
                string dropped = items.Dropped, why = items.DroppedWhy;
                Events.Emit("autopilot.drop", w => { w.Name("target"); w.Value(dropped); w.Name("why"); w.Value(why); });
            }
            if (fetch.id != null && s.Items.TryGetValue(fetch.id, out item))
            {
                s.Pickup = item;
                s.PickupKind = fetch.kind;
                v.pickupDist = Math.Max(fetch.dist, 0.01);
            }

            // The chest to buy is the survey's pick: worth the walk and the least of it, by path and not in a
            // straight line. It gets a few runs of the path finder per look, never one per chest per frame.
            for (int i = legs; i < LegsPerLook && s.Offers.Count > 0; i++)
            {
                var ask = survey.Next(now);
                if (ask.leg == SurveyLeg.None) break;
                Vector3 from = foot, to;
                SceneTargets.Found asked = null;
                if (ask.leg != SurveyLeg.HereToTeleporter && (!s.Offers.TryGetValue(ask.id, out asked) || !asked.Object))
                {
                    survey.Put(ask, double.PositiveInfinity, RouteProgress.Line, now);
                    continue;
                }
                if (ask.leg == SurveyLeg.HereToChest) to = asked.Object.transform.position;
                else
                {
                    if (!tp) break;
                    to = tp.transform.position;
                    if (ask.leg == SurveyLeg.ChestToTeleporter) from = asked.Object.transform.position;
                }
                int kind = RouteProgress.Line;
                // No ground graph or no agent: the straight lines stand in, which still makes a detour of
                // "to the chest and on from there" and not of "no further off than the teleporter".
                double metres = canMeasure ? nav.Measure(body, from, to, out kind) ?? double.PositiveInfinity : Vector3.Distance(from, to);
                survey.Put(ask, metres, kind, now);
                // A leg the careful search didn't find took a second, bold search, and a search that finds
                // nothing walks the whole graph: that is enough path finding for one frame.
                if (canMeasure && (kind == RouteProgress.Bold || double.IsInfinity(metres))) break;
            }
            // The survey estimates a careful route. Once moving, the walker
            // may have a shorter one. Only use it to time this same trip.
            double left = survey.Current != null && s.Offers.TryGetValue(survey.Current, out var currentChest) &&
                currentChest.Object ? nav.WalkingLeft(currentChest.Object.transform.position) : 0;
            var pick = survey.Pick(v.tpState == TpState.Idle && v.tpDist > 0, stageSeconds, loot, bought, spend: v.money > 0, cash: v.money, walkingLeft: left);
            s.Opportunity = survey.Nearest;
            SceneTargets.Found picked;
            if (pick.id != null && s.Offers.TryGetValue(pick.id, out picked))
            {
                s.Chest = picked;
                s.ChestKind = pick.kind;
                v.nearbyPair = pick.paired;
                v.chestRoute = pick.kind == RouteProgress.Careful && v.money > 0;
                v.affordableChestDist = Math.Max(pick.dist, 0.01);
                v.chestDetourM = pick.detour;
                v.looting = pick.kept;
                v.walkingLeft = pick.kept ? left : 0;
            }

            // A chance shrine is a fallback. Never take a chest's place or
            // its money, and do not interrupt the previous collection window.
            if (s.Chest == null && (!s.Reward.Pending || s.Reward.Age(now) >= 4))
            {
                if (double.IsInfinity(reserve)) reserve = 0;
                foreach (var shrine in s.Chances)
                {
                    var p = shrine.Object.GetComponent<PurchaseInteraction>();
                    if (!Objectives.SpareGold(v.money, p.cost, reserve, s.ChanceAttempts)) continue;
                    double path = survey.SparePath(shrine.Info.Id, now, stageSeconds, s.ChanceAttempts);
                    if (path <= 0 || (v.sparePath > 0 && path >= v.sparePath)) continue;
                    s.Chest = shrine;
                    s.ChestKind = RouteProgress.Careful;
                    v.sparePath = path;
                }
            }
            int current = -1;
            if (savingFor) for (int i = 0; i < s.Short.Count; i++) if (s.Short[i].Object == savingFor) { current = i; break; }
            for (int i = 0; i < s.Short.Count; i++)
            {
                double path = survey.SavingDistance(s.Short[i].Info.Id, s.ShortDists[i]);
                if (double.IsInfinity(path)) s.ShortCosts[i] = 0;
                else s.ShortDists[i] = path;
            }
            int save = SaveUpChest.Pick(s.ShortCosts, s.ShortDists, v.money, current);
            if (save >= 0)
            {
                s.SaveChest = s.Short[save];
                v.saveUpChestDist = Math.Max(s.ShortDists[save], 0.01);
                if (s.Chest == null)
                {
                    foreach (var barrel in s.Funds)
                    {
                        double path = survey.Funding(barrel.Info.Id, now);
                        if (path <= 0 || (v.fundingPath > 0 && path >= v.fundingPath)) continue;
                        s.Chest = barrel;
                        s.ChestKind = RouteProgress.Careful;
                        v.fundingPath = path;
                    }
                }
            }
            string scout = survey.Scout(now, s.SaveChest?.Info.Id, s.Chest == null && v.pickupDist <= 0 &&
                v.enemiesInRange == 0 && !v.recovering && v.hpFrac >= .75 && v.tpState == TpState.Idle &&
                stageSeconds < AutopilotPolicy.FreeLootS - 20);
            if (scout != null && s.Offers.TryGetValue(scout, out var otherChest))
            {
                if (!s.Scouted)
                {
                    s.Scouted = true;
                    Events.Emit("autopilot.scout", w =>
                    {
                        w.Name("from"); w.Value(s.SaveChest.Info.Id);
                        w.Name("to"); w.Value(scout);
                        w.Name("money"); w.Value(v.money);
                    });
                }
                s.SaveChest = otherChest;
                v.saveUpChestDist = survey.SavingDistance(scout, otherChest.Info.Dist);
            }

            s.View = v;
        }
    }
}
