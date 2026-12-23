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
            public double TargetDistance;
            public HurtBox LastTarget, Boss;
            public bool LastBossVisible;
            public float NextCombat;
            public readonly Reward Reward = new Reward();
            public BossSearch Search = new BossSearch();
            public Vector3? Vantage;
            /// <summary>The point the last autopilot.search row gave.</summary>
            public SearchPoint SearchPoint;
            /// <summary>At a full meter with the boss unseen: the squad, where each member stands, and the feet of
            /// the one to walk to, else null.</summary>
            public readonly List<BossMember> Members = new List<BossMember>();
            public readonly List<Vector3> MemberFeet = new List<Vector3>();
            public Vector3? BossAt;
            /// <summary>The route measured for the walk that starts now: metres (null: no path), how, and the
            /// straight line. Asked: a route was measured this look.</summary>
            public bool BossAsked;
            public double? BossPath;
            public int BossHow;
            public double BossLine;
            public CharacterBody Body;
            public Recovery Recovery = new Recovery();
            public Danger Danger;
            public NovaWatch.Charge Nova;
            public bool Rejoin;
            public Vector3 LastThreat;
            public HurtBox Enemy, EscapeFrom;
            public SceneTargets.Found Chest, Pickup, SaveChest;
            /// <summary>How the distance to Chest was read: RouteProgress.Line, Careful or Bold.</summary>
            public int ChestKind;
            public int MeasuredChests;
            public ChestPick Nearest;
            /// <summary>The same for Pickup.</summary>
            public int PickupKind;
            /// <summary>The items in sight this look, by id.</summary>
            public readonly Dictionary<string, SceneTargets.Found> Items = new Dictionary<string, SceneTargets.Found>(StringComparer.Ordinal);
            /// <summary>The pickups in reach this look that it leaves, because the game only gives them for the
            /// interact button: id to the pickup's internal name.</summary>
            public readonly Dictionary<string, string> Left = new Dictionary<string, string>(StringComparer.Ordinal);
            /// <summary>The closed chests it can pay for this look, by id.</summary>
            public readonly Dictionary<string, SceneTargets.Found> Offers = new Dictionary<string, SceneTargets.Found>(StringComparer.Ordinal);
            public readonly List<SceneTargets.Found> Short = new List<SceneTargets.Found>();
            public readonly List<double> ShortCosts = new List<double>(), ShortDists = new List<double>();
            public TeleporterInteraction Teleporter;
            public float NextSense, NextLoot;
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
            var pickupRoute = new PickupRoute();
            var tpProgress = new RouteProgress(TargetPatienceS);
            var errand = new ChestErrand();
            var survey = new ChestSurvey();
            var chestPatience = new ChestPatience(TargetPatienceS);
            var items = new ItemErrand();
            var zoneReturn = new ZoneReturn();
            var ledge = new LedgeFall();
            var flight = new HuntressFlight();
            EntityStateMachine[] huntress = null;
            var reloc = new RelocationTrace();
            var ground = new GroundTrace();
            float nextGuardSample = 0;
            Vector3 leftVel = Vector3.zero;
            TakeoffHits.Hit? takeoffHit = null;
            bool wasCovering = false;
            bool wasShootingOnRoute = false;
            bool? shootingBoss = null;
            float retreatAt = -1;
            bool leftDodge = false, wasGrounded = true;
            string jumpSource = "none";
            Vector3? linkEnd = null;
            CharacterBody ledgeBody = null;
            string lootSaid = null, fetchSaid = null;
            var leftSaid = new HashSet<string>(StringComparer.Ordinal);
            var sight = new Sight();
            object aimed = null;
            int aimChanges = 0;
            float nextTap = 0f, nextProgress = 0f, arrivedAt = -1f, nextWhere = 0f;
            var walkTrace = new WalkTrace();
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
                WatchSets.Shots = mover.Shots;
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
                    mover.Shots.Tick();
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
                            nav.BeginStage(stageBegan);
                            ledgeBody = null;
                            reloc.Reset();
                            mover.Release();
                            retreatAt = -1;
                            wasCovering = false;
                            wasShootingOnRoute = false;
                            shootingBoss = null;
                            sight = new Sight();
                            zoneReturn.Drop();
                            tpProgress.Reset();
                            pickupRoute = new PickupRoute();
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
                        reloc.Reset();
                        if (pod.exitAllowed && now >= nextTap && !VirtualInput.Buttons.Pending(Btn.Interact))
                        {
                            VirtualInput.Buttons.Tap(Btn.Interact);
                            nextTap = now + TapEveryS;
                        }
                        yield return null;
                        continue;
                    }
                    bool alive = body && body.healthComponent && body.healthComponent.alive;
                    if (AutopilotPolicy.SenseDue(sight.View, alive, sight.Body != body, now, sight.NextSense))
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
                    sight.View.returning = zoneReturn.Note(Objectives.ZoneCounts(sight.View), sight.View.inZone, sight.View.zoneFrac);
                    if (sight.Reward.Expired(now)) EndReward(sight, "deadline", now);
                    else if (!AutopilotPolicy.ChestsCount(sight.View.tpState)) EndReward(sight, "teleporter active", now);
                    sight.Reward.Update(ref sight.View, now);
                    var goal = nav.LandingGoal(body, AutopilotPolicy.Choose(sight.View),
                        sight.View.tpState == TpState.Idle, sight.Danger, now);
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
                    bool chasing = false, toHiddenBoss = false;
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
                                var utility = sight.AirTarget && body && body.skillLocator ? body.skillLocator.utility : null;
                                bool canReach = utility && utility.IsReady() && sight.View.hpFrac >= .60 &&
                                    sight.Danger == Danger.None && EquippedStyle.MercDash(utility);
                                if (Objectives.ChaseEnemy(goal, sight.View,
                                    Math.Max(canReach ? FightMove.AirReachM : 14, sight.Style.Far)))
                                {
                                    walkTo = enemy.transform.position;
                                    chasing = true;
                                    within = sight.Style.Far;
                                }
                                else fightAt = enemy.transform.position;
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
                        case Goal.SaveUp:           // waits by the chest it can't pay for yet; what it fights there pays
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
                            var point = sight.Search.Walking;
                            if (sight.Teleporter && Objectives.WalkToZone(sight.View)) { walkTo = sight.Teleporter.transform.position; within = 3; }
                            else if (goal == Goal.HoldZone && sight.Teleporter && point != SearchPoint.None)
                            {
                                walkTo = point == SearchPoint.LastSight ? sight.Vantage
                                    : point == SearchPoint.Boss ? sight.BossAt : sight.Teleporter.transform.position;
                                within = 3;
                                chasing = sight.Search.Chase;
                                toHiddenBoss = point == SearchPoint.Boss;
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
                            if (use.Info.Id == "teleporter" && Objectives.Prepare(sight.View, inReach: true))
                                sight.NextSense = 0;
                            else if (now >= nextTap && !VirtualInput.Buttons.Pending(Btn.Interact))
                            {
                                VirtualInput.Buttons.Tap(Btn.Interact);
                                nextTap = now + TapEveryS;
                            }
                        }
                        else { walkTo = go.transform.position; within = 1; }
                    }

                    // A new chest or item starts with a clean slate, even under the same goal.
                    string target = use != null ? use.Info.Id : goal == Goal.Pickup && sight.Pickup != null ? sight.Pickup.Info.Id
                        : goal == Goal.SaveUp && sight.SaveChest != null ? sight.SaveChest.Info.Id : null;
                    if (target != lastTarget)
                    {
                        lastTarget = target;
                        arrivedAt = -1f;
                        nav.Stop();
                    }
                    // Which chest it goes for, once per chest: how far it is and how that was read, and how much
                    // longer the way to the teleporter gets through it.
                    if (goal == Goal.Loot && use != null && use == sight.Chest && use.Info.Id != lootSaid)
                    {
                        lootSaid = use.Info.Id;
                        string chest = use.Info.Id, chestName = use.Info.Name;
                        double path = Math.Round(sight.View.affordableChestDist), detour = Math.Round(sight.View.chestDetourM);
                        bool known = sight.View.chestDetourM > 0;
                        string how = sight.ChestKind == RouteProgress.Bold ? "bold" : sight.ChestKind == RouteProgress.Careful ? "careful" : "line";
                        Events.Emit("autopilot.loot", w =>
                        {
                            w.Name("target"); w.Value(chest); w.Name("name"); w.Value(chestName);
                            w.Name("dist"); w.Value(path); w.Name("how"); w.Value(how);
                            w.Name("money"); w.Value(sight.View.money);
                            w.Name("affordable"); w.Value(sight.Offers.Count);
                            w.Name("measured"); w.Value(sight.MeasuredChests);
                            w.Name("carefulTrip"); w.Value(sight.View.carefulTrip);
                            // 0 is a chest that lies on the way; null is a detour nobody measured.
                            w.Name("detour"); if (known) w.Value(detour); else w.Null();
                        });
                    }
                    // The same for an item, and the seconds it gets in all run while it is the goal.
                    bool pickupEnded = false;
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
                            pickupEnded = true;
                            run.Stucks++;
                            Events.Emit("autopilot.stuck", w => { w.Name("goal"); w.Value("Pickup"); w.Name("target"); w.Value(itemName); w.Name("id"); w.Value(item); w.Name("why"); w.Value("out of time"); });
                            sight.NextSense = 0f;
                        }
                    }
                    if (walkTo == null) nav.Stop();
                    // Before the walker runs: the two share the sprint button, and the one that lets go last wins.
                    if (fightAt == null || body == null) mover.Stop();
                    if (!toHiddenBoss) walkTrace.Reset();

                    if (walkTo != null && body != null)
                    {
                        // On a long leg it looks where it walks: the game only lets a body sprint the way it looks.
                        bool far = Vector3.Distance(body.footPosition, walkTo.Value) > LookAtWithinM;
                        bool shoot = far && goal == Goal.Loot && sight.Enemy && !sight.Style.Melee;
                        bool approach = goal == Goal.GoToTeleporter && sight.View.tpState == TpState.Idle;
                        var res = nav.Step(body, walkTo.Value, within, !chasing, approach, autopilot: true,
                            allowSlide: sight.Danger == Danger.None && now - mover.JumpAt >= 2 && now - mover.DodgeAt >= 2,
                            shootOnRoute: shoot, saving: goal == Goal.SaveUp, guardChase: Objectives.GuardChase(chasing, sight.View),
                            freshPath: Objectives.FreshPath(goal, sight.Search.Walking, sight.View));
                        // A step that arrives has stopped the walker: no row, or it would show reset or older values.
                        if (toHiddenBoss && res != NavResult.Arrived &&
                            walkTrace.Due(now, nav.LastReachable, nav.WrongFloor, nav.Bold, nav.PathResets, nav.WalkJumpAt))
                            ReportWalk(nav, body, walkTo.Value, now);
                        if (nav.ShootingOnRoute && res == NavResult.Moving)
                        {
                            fire = true;
                            aimEnemy = sight.Enemy;
                        }
                        else if (!fire && far) Aim(ref aimed, nav, nav.Ahead, "path");
                        bool gaveUp = res == NavResult.Stuck || res == NavResult.NoPath;
                        string gaveUpWhy = res == NavResult.Stuck ? "stuck" : res == NavResult.NoPath ? "no path" : null;
                        // Off the path it heads straight for the boss, so the straight distance says whether it gets on.
                        if (res == NavResult.Moving && sight.Search.NoNearer(nav.Joining ? 0 : Time.deltaTime,
                            Vector3.Distance(body.footPosition, walkTo.Value), body.characterMotor && body.characterMotor.isGrounded, nav.OnPath))
                            gaveUpWhy = "no nearer";
                        // A walk to the boss or back to the zone ends when the walker is done with it.
                        if (sight.Search.Walked(goal, now, res == NavResult.Arrived, gaveUpWhy)) sight.NextSense = 0f;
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
                            if (goal == Goal.Pickup) { items.GaveUp(usingId); pickupEnded = true; }
                            arrivedAt = -1f;
                            sight.NextSense = 0f;
                        }
                    }

                    // After the walker has had its say: in a fight the mover sets the move, every frame.
                    if (fightAt != null && body != null)
                    {
                        var zone = Objectives.ZoneCounts(sight.View) && sight.Teleporter ? sight.Teleporter.holdoutZoneController : null;
                        // Changing aim must not turn a retreat toward the nearest pursuer.
                        if (goal == Goal.Retreat)
                            fightAt = sight.EscapeFrom ? sight.EscapeFrom.transform.position : sight.LastThreat;
                        var step = mover.Step(body, fightAt.Value, goal == Goal.Retreat, zone, sight.Style, sight.Danger, sight.Nova,
                            goal == Goal.Fight && sight.AirTarget ? aimEnemy : null);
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

                    // A fight pauses this clock. The item budget above still covers every
                    // second of pickup duty, including path changes and this one retry.
                    var pickupGoal = sight.Pickup;
                    string liveItem = pickupGoal != null && pickupGoal.Object ? items.Current : null;
                    bool fetching = goal == Goal.Pickup && liveItem != null && body && !pickupEnded;
                    Vector3 destination = fetching ? pickupGoal.Object.transform.position : default;
                    double? pickupLeft = fetching ? nav.PathLeftTo(destination) : null;
                    int route = !pickupLeft.HasValue ? RouteProgress.Line : nav.Bold ? RouteProgress.Bold : RouteProgress.Careful;
                    double direct = fetching ? Vector3.Distance(body.footPosition, destination) : 0;
                    var action = pickupRoute.Note(liveItem, fetching, fetching && nav.CurrentReading(destination),
                        now, Time.deltaTime, route, pickupLeft ?? 0, direct);
                    if (action != PickupAction.None)
                    {
                        bool retry = action == PickupAction.Refresh;
                        if (retry) nav.Refresh();
                        else
                        {
                            run.Stucks++;
                            items.GaveUp(liveItem);
                            skip.Skip(liveItem, now);
                            sight.NextSense = 0f;
                        }
                        Events.Emit("autopilot.stuck", w =>
                        {
                            w.Name("goal"); w.Value("Pickup"); w.Name("target"); w.Value(pickupGoal.Info.Name);
                            w.Name("id"); w.Value(liveItem);
                            w.Name("why"); w.Value(retry ? "pickup route refresh" : "pickup route stalled twice");
                            w.Name("how"); w.Value(route == RouteProgress.Careful ? "careful" : route == RouteProgress.Bold ? "bold" : "line");
                            w.Name("progressM"); w.Value(Patience.CloserM);
                            w.Name("lastProgressAgoS");
                            if (pickupRoute.LastProgressAt is double at) w.Value(Math.Round(now - at, 2)); else w.Null();
                            w.Name("dist"); w.Value(Math.Round(direct, 1));
                            w.Name("pathLeft"); if (pickupLeft.HasValue) w.Value(Math.Round(pickupLeft.Value, 1)); else w.Null();
                        });
                    }

                    string after = use != null && use.Info.Id != "teleporter" ? use.Info.Id : null;
                    bool lootChest = goal == Goal.Loot && use != null && use == sight.Chest && after != null;
                    bool onTheWay = goal == Goal.Fight || goal == Goal.Retreat || goal == Goal.Pickup;
                    if (chestPatience.Spend(lootChest ? after : null, onTheWay, Time.deltaTime,
                        sight.ChestKind, sight.View.affordableChestDist))
                    {
                        run.Stucks++;
                        Events.Emit("autopilot.stuck", w => { w.Name("goal"); w.Value(goal.ToString()); w.Name("target"); w.Value(use.Info.Name); w.Name("id"); w.Value(after); w.Name("why"); w.Value("out of patience"); });
                        skip.Skip(after, now);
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
                    if (fire) buttons.Hold(Btn.Primary); else buttons.Release(Btn.Primary);
                    bool shootingOnRoute = fire && goal == Goal.Loot;
                    if (shootingOnRoute != wasShootingOnRoute)
                    {
                        wasShootingOnRoute = shootingOnRoute;
                        Events.Emit("autopilot.lootFire", w => { w.Name("held"); w.Value(shootingOnRoute); });
                    }
                    bool chargingNow = sight.View.tpState == TpState.Charging;
                    bool firingAtBoss = chargingNow && fire && sight.TargetBoss;
                    if (shootingBoss != firingAtBoss && (chargingNow || shootingBoss == true))
                    {
                        Events.Emit("autopilot.bossFire", w => { w.Name("held"); w.Value(firingAtBoss); });
                        shootingBoss = firingAtBoss;
                    }
                    if (fire && !shootingOnRoute && body != null && now >= nextTap)
                    {
                        nextTap = now + TapEveryS;
                        var skills = body.skillLocator;
                        if (skills != null)
                        {
                            bool special = skills.special != null && sight.Style.SpecialInReach(sight.TargetDistance)
                                && skills.special.IsReady() && !buttons.Pending(Btn.Special);
                            if (special && goal == Goal.Retreat && sight.Equipped.DashSpecial)
                                special = sight.Enemy && Escape.CounterDash(sight.Style, sight.TargetDistance,
                                    sight.Danger, mover.ClearForDash(body, sight.Enemy.transform.position, sight.Style.UtilityLook));
                            bool secondary = skills.secondary != null && sight.Style.SecondaryInReach(sight.TargetDistance)
                                && skills.secondary.IsReady() && !buttons.Pending(Btn.Secondary);
                            bool preferSpecial = special && sight.Style.SpecialFirst(sight.TargetDistance, sight.TargetBoss);
                            if (special && (preferSpecial || !secondary) && skills.special.skillDef &&
                                skills.special.skillDef.activationState.stateType == typeof(EntityStates.Huntress.BeginArrowSnipe))
                                special = CheckBallista(body, sight.Enemy, buttons.Pending(Btn.Jump) || buttons.Pending(Btn.Utility));
                            if (secondary || special)
                            {
                                var slot = special && (preferSpecial || !secondary) ? Btn.Special : Btn.Secondary;
                                buttons.Tap(slot);
                                if (sight.Style.Melee) Events.Emit("autopilot.melee", w =>
                                {
                                    w.Name("tap"); w.Value(slot.ToString());
                                    w.Name("metres"); w.Value(Math.Round(sight.TargetDistance, 1));
                                    w.Name("retreat"); w.Value(goal == Goal.Retreat);
                                    w.Name("boss"); w.Value(sight.TargetBoss);
                                });
                            }
                        }
                    }
                    if (fire && sight.Nova != null && aimEnemy && aimEnemy.healthComponent &&
                        sight.Nova.Matches(aimEnemy.healthComponent.body)) sight.Nova.Sample.RequestPrimary();
                    if (!fire && use == null && fightAt == null && walkTo == null && aimed != null) { LookController.Stop(); aimed = null; }
                    if (!ReferenceEquals(priorAim, aimed)) aimChanges++;
                    mover.PreserveDashAim(body);

                    // Off a ledge: where it stood, and what it was doing when it left the ground. Rounds kept ending
                    // up under the teleporter's plateau in the middle of a charge, and nothing said how.
                    // Another body, or none: where the last one stood, on this stage or the one before, is not
                    // where this one fell from.
                    if (body != ledgeBody || (body && !body.characterMotor))
                    {
                        ledgeBody = body;
                        ledge.Reset();
                        EventHooks.PlayerHits.Clear();
                        takeoffHit = null;
                        flight = default;
                        huntress = body && body.characterMotor && BodyCatalog.GetBodyName(body.bodyIndex) == "HuntressBody"
                            ? body.GetComponents<EntityStateMachine>() : null;
                        reloc.Reset();
                        wasGrounded = true;
                        ground = default;
                        nextGuardSample = 0;
                        leftDodge = false;
                        jumpSource = "none";
                        linkEnd = null;
                    }
                    if (body && body.characterMotor)
                    {
                        var m = body.characterMotor;
                        bool onGround = m.isGrounded;
                        Vector3 foot = body.footPosition;
                        if (onGround)
                        {
                            ground.Capture(goal, fightAt.HasValue, walkTo.HasValue, mover, nav);
                            if (ground.Redirected && now >= nextGuardSample)
                            {
                                nextGuardSample = now + .5f;
                                var velocity = m ? m.velocity : Vector3.zero;
                                Events.Emit("autopilot.ledge", w =>
                                {
                                    ground.Write(w);
                                    w.Name("pos"); EventHooks.Vec(w, foot);
                                    w.Name("vel"); EventHooks.Vec(w, velocity);
                                });
                            }
                        }
                        else if (wasGrounded)
                        {
                            leftVel = m.velocity;
                            takeoffHit = EventHooks.PlayerHits.At(now);
                            EventHooks.PlayerHits.Clear();
                            jumpSource = LedgeFall.JumpSource(now, mover.JumpAt, nav.WalkJumpAt, nav.LinkJump);
                            linkEnd = jumpSource == "link" ? nav.LinkEnd : null;
                            leftDodge = mover.DodgeAt >= 0f && now - mover.DodgeAt < 1.5f;
                        }
                        wasGrounded = onGround;
                        bool fell = ledge.Note(onGround, foot.x, foot.y, foot.z, now);
                        if (huntress != null)
                        {
                            if (ledge.InAir) flight.Observe(ledge, body, huntress, foot, now);
                            else
                            {
                                if (flight.Tracked) flight.ReportContact(ledge, foot, now);
                                flight = default;
                            }
                        }
                        if (fell)
                        {
                            var from = new Vector3((float)ledge.FromX, (float)ledge.FromY, (float)ledge.FromZ);
                            Vector3 vel = leftVel;
                            bool jumped = jumpSource != "none", dodged = leftDodge, dodgedInAir = mover.DodgeAt >= ledge.LeftAt;
                            double airS = Math.Round(now - ledge.LeftAt, 1);
                            double zoneAt = sight.View.tpState == TpState.Charging ? Math.Round(sight.View.zoneFrac, 2) : 0;
                            Events.Emit("autopilot.fall", w =>
                            {
                                ground.Write(w);
                                ground.WriteDeparture(w, jumpSource, linkEnd);
                                flight.WriteTimes(w);
                                w.Name("fallId"); w.Value(ledge.Number);
                                w.Name("from"); EventHooks.Vec(w, from); w.Name("pos"); EventHooks.Vec(w, foot);
                                w.Name("vel"); EventHooks.Vec(w, vel);
                                w.Name("takeoffHitAgeS");
                                if (takeoffHit is TakeoffHits.Hit hit)
                                {
                                    w.Value(Math.Round(ledge.LeftAt - hit.At, 4));
                                    w.Name("takeoffAttacker"); w.Value(hit.Attacker);
                                    w.Name("takeoffDamage"); w.Value(Math.Round(hit.Damage, 2));
                                    w.Name("takeoffForce"); EventHooks.Vec(w, new Vector3(
                                        (float)hit.Force.X, (float)hit.Force.Y, (float)hit.Force.Z));
                                }
                                else w.Null();
                                w.Name("jumped"); w.Value(jumped); w.Name("dodged"); w.Value(dodged); w.Name("dodgedInAir"); w.Value(dodgedInAir); w.Name("airS"); w.Value(airS);
                                if (zoneAt > 0) { w.Name("zone"); w.Value(zoneAt); }
                            });
                        }
                        else if (ledge.Landed)
                        {
                            Events.Emit("autopilot.landed", w =>
                            {
                                w.Name("fallId"); w.Value(ledge.Number);
                                w.Name("pos"); EventHooks.Vec(w, foot);
                                w.Name("airS"); w.Value(Math.Round(now - ledge.LeftAt, 2));
                                w.Name("displaced"); w.Value(ledge.Displaced);
                                w.Name("goal"); w.Value(goal.ToString());
                                if (walkTo.HasValue && !fightAt.HasValue && nav.Waypoint.HasValue)
                                {
                                    w.Name("waypoint"); EventHooks.Vec(w, nav.Waypoint.Value);
                                }
                            });
                        }
                        if (reloc.Note(onGround, new V3(foot.x, foot.y, foot.z), now, EventHooks.PlayerZoneTeleports))
                        {
                            var from = new Vector3((float)reloc.From.X, (float)reloc.From.Y, (float)reloc.From.Z);
                            Events.Emit("autopilot.relocation", w =>
                            {
                                w.Name("relocationId"); w.Value(reloc.Last);
                                w.Name("from"); EventHooks.Vec(w, from);
                                w.Name("pos"); EventHooks.Vec(w, foot);
                                w.Name("metres"); w.Value(Math.Round(reloc.Metres, 2));
                                w.Name("dt"); w.Value(Math.Round(reloc.Seconds, 4));
                                w.Name("wasGrounded"); w.Value(reloc.WasGrounded);
                                w.Name("grounded"); w.Value(onGround);
                                w.Name("mapZone"); w.Value(reloc.MapZone);
                                w.Name("goal"); w.Value(goal.ToString());
                                if (ledge.ActiveFall > 0) { w.Name("fallId"); w.Value(ledge.ActiveFall); }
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
                                w.Name("affordable"); w.Value(sight.Offers.Count);
                                w.Name("measured"); w.Value(sight.MeasuredChests);
                                if (sight.Nearest.id != null)
                                {
                                    var nearest = sight.Nearest;
                                    w.Name("nearestChest"); w.Value(nearest.id);
                                    w.Name("nearestPath"); w.Value(Math.Round(nearest.dist));
                                    w.Name("nearestDetour"); if (nearest.detour > 0) w.Value(Math.Round(nearest.detour)); else w.Null();
                                    w.Name("nearestCareful"); w.Value(nearest.carefulTrip);
                                }
                                if (sight.Chest != null)
                                {
                                    w.Name("chest"); w.Value(sight.Chest.Info.Id);
                                    w.Name("chestDist"); w.Value(Math.Round(sight.View.affordableChestDist));
                                    w.Name("carefulTrip"); w.Value(sight.View.carefulTrip);
                                }
                            }
                            if (ledge.LastLanding > 0) { w.Name("lastLanding"); w.Value(ledge.LastLanding); }
                            if (reloc.Last > 0) { w.Name("lastRelocation"); w.Value(reloc.Last); }
                            if (zoneFrac > 0) { w.Name("zone"); w.Value(zoneFrac); }
                            if (charging) { w.Name("charge"); w.Value(charge); }
                            if (walking) { w.Name("reachable"); w.Value(reach); w.Name("bold"); w.Value(boldPlan); if (pathLeft != null) { w.Name("pathLeft"); w.Value(Math.Round(pathLeft.Value)); } }
                        });
                    }

                    if (now >= nextProgress)
                    {
                        nextProgress = now + ProgressEveryS;
                        yield return new JobProgress(Summary(run, sight, null), goOn: true);
                    }
                    yield return null;
                }
            }
            finally
            {
                // Whoever has the input now: the hooks must not keep this run's watch.
                WatchSets.Shots = null;
                mover.Shots.End();
                NovaWatch.Clear();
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

        /// <summary>One look at the walk to a boss out of sight: what the walker was told and what it did with it.
        /// A method of its own, so the row's closure is only made when there is a row.</summary>
        static void ReportWalk(Navigator nav, CharacterBody body, Vector3 goal, float now)
        {
            Vector3 foot = body.footPosition;
            bool grounded = body.characterMotor && body.characterMotor.isGrounded;
            Events.Emit("autopilot.walk", w =>
            {
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("grounded"); w.Value(grounded);
                w.Name("next"); EventHooks.Vec(w, nav.LastNext);
                w.Name("goal"); EventHooks.Vec(w, goal);
                w.Name("dist"); w.Value(Math.Round(Vector3.Distance(foot, goal), 1));
                w.Name("reachable"); w.Value(nav.LastReachable);
                w.Name("routed"); w.Value(!nav.Fallback);
                w.Name("onPath"); w.Value(nav.OnPath);
                w.Name("wrongFloor"); w.Value(nav.WrongFloor);
                w.Name("bold"); w.Value(nav.Bold);
                w.Name("move"); EventHooks.Vec(w, nav.LastMove);
                w.Name("correction"); w.Value(nav.Correction.ToString());
                // As a height, to compare with a step in the ground.
                w.Name("jumpM"); w.Value(Math.Round(nav.JumpAsked * nav.JumpAsked / (2 * Math.Abs(Physics.gravity.y)), 2));
                if (nav.WalkJumpAt >= 0)
                {
                    w.Name("lastJump"); w.Value(nav.LinkJump ? "link" : "hop");
                    w.Name("jumpAgoS"); w.Value(Math.Round(now - nav.WalkJumpAt, 2));
                }
                w.Name("dropping"); w.Value(nav.PlannedDrop);
                w.Name("stuckWindows"); w.Value(nav.Stucks);
                w.Name("pathResets"); w.Value(nav.PathResets);
                w.Name("resetWhy"); w.Value(nav.LastReset.ToString());
            });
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

        static bool CheckBallista(CharacterBody body, HurtBox enemy, bool pending)
        {
            var foot = body.footPosition;
            var aim = body.inputBank ? body.inputBank.aimDirection : Vector3.zero;
            var target = enemy ? enemy.transform.position - body.corePosition : Vector3.zero;
            Vector3 probe = foot;
            bool Ground(V3 offset)
            {
                probe = foot + new Vector3((float)offset.X, 0, (float)offset.Z);
                return Physics.Raycast(probe + Vector3.up * 4, Vector3.down, out var hit,
                    4 + (float)FightMove.EdgeDropM, LayerIndex.world.mask, QueryTriggerInteraction.Ignore)
                    && hit.normal.y >= .65f;
            }
            var decision = BallistaLanding.Check(body.characterMotor && body.characterMotor.isGrounded,
                pending, new V3(aim.x, 0, aim.z), new V3(target.x, 0, target.z), Ground);
            Events.Emit("autopilot.ballista", w =>
            {
                w.Name("decision"); w.Value(decision.ToString());
                w.Name("pos"); EventHooks.Vec(w, foot);
                w.Name("aim"); EventHooks.Vec(w, aim);
                w.Name("target"); EventHooks.Vec(w, target.normalized);
                if (decision == BallistaDecision.Drop) { w.Name("probe"); EventHooks.Vec(w, probe); }
            });
            return decision == BallistaDecision.Clear;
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
                if (visible) { w.Name("bossHp"); w.Value(Math.Round(s.Boss.healthComponent.combinedHealthFraction, 3)); }
                w.Name("danger"); w.Value(s.Danger.ToString());
                w.Name("hp"); w.Value(Math.Round(v.hpFrac, 2));
                w.Name("style"); w.Value(s.Style.ToString());
            });
        }

        static Danger Telegraph(CharacterBody body, out NovaWatch.Charge nova)
        {
            nova = null;
            foreach (var machine in body.GetComponents<EntityStateMachine>())
            {
                if (machine.state is EntityStates.VagrantMonster.ChargeMegaNova)
                {
                    nova = NovaWatch.See(machine);
                    return Danger.Nova;
                }
                // FireMegaNova detonates on entry. Only the laser remains dangerous through its firing state.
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
            s.AirTarget = false;
            var savingFor = s.SaveChest != null ? s.SaveChest.Object : null;
            s.Chest = s.Pickup = s.SaveChest = null;
            s.Short.Clear();
            s.ShortCosts.Clear();
            s.ShortDists.Clear();
            s.Offers.Clear();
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
                s.BossAt = null;
                s.BossAsked = false;
                s.BossPath = null;
            }
            v.hpFrac = body.healthComponent.combinedHealthFraction;
            v.money = body.master != null ? body.master.money : 0;
            v.level = body.level;
            s.Style = s.Equipped.Read(body);

            var search = new BullseyeSearch
            {
                viewer = body,
                searchOrigin = body.corePosition,
                searchDirection = Vector3.forward,
                maxAngleFilter = 180f,
                maxDistanceFilter = EnemyRangeM,
                teamMaskFilter = TeamMask.GetEnemyTeams(body.teamComponent.teamIndex),
                filterByLoS = true,
                filterByDistinctEntity = true,
                sortMode = BullseyeSearch.SortMode.Distance,
            };
            search.RefreshCandidates();
            search.FilterOutGameObject(body.gameObject);
            s.Danger = Danger.None;
            s.Nova = null;
            s.Boss = null;
            s.TargetBoss = false;
            HurtBox threat = null;
            var group = s.Teleporter && s.Teleporter.isCharging ? s.Teleporter.GetComponent<BossGroup>() : null;
            var squad = group ? group.combatSquad : null;
            foreach (var hurt in search.GetResults())
            {
                if (hurt == null) continue;
                if (s.Enemy == null)
                {
                    s.Enemy = hurt;
                    v.nearestEnemyDist = Vector3.Distance(body.corePosition, hurt.transform.position);
                }
                v.enemiesInRange++;
                var other = hurt.healthComponent ? hurt.healthComponent.body : null;
                if (!other) continue;
                if (!s.Boss && squad && other.master && squad.ContainsMember(other.master)) s.Boss = hurt;
                // A visible Vagrant can charge outside a boss squad. Keep
                // boss targeting and all other warning eligibility unchanged.
                bool boss = other.isBoss || hurt == s.Boss;
                if (!boss && BodyCatalog.GetBodyName(other.bodyIndex) != "VagrantBody") continue;
                var warning = Telegraph(other, out var nova);
                if (warning == Danger.None || (!boss && warning != Danger.Nova)) continue;
                threat = hurt;
                s.Danger = warning;
                s.Nova = nova;
            }

            v.recovering = s.Recovery.Note(now, v.hpFrac, s.Enemy != null, s.Danger, s.Style);
            if (threat) s.Enemy = threat;
            else if (Objectives.PreferBoss(group != null, s.Boss != null, v.nearestEnemyDist, v.hpFrac, v.recovering))
                s.Enemy = s.Boss;
            s.EscapeFrom = s.Enemy;
            if (s.EscapeFrom) s.LastThreat = s.EscapeFrom.transform.position;
            // During recovery the movement target stays on the pursuer or the
            // warning. A visible boss may be a better target for a ready attack.
            if (v.recovering && s.Boss && !threat && s.Enemy != s.Boss)
            {
                var skills = body.skillLocator;
                bool canAnswer = s.Style.CanAnswer(Vector3.Distance(body.corePosition, s.Boss.transform.position),
                    skills && skills.secondary && skills.secondary.IsReady(),
                    skills && skills.special && skills.special.IsReady());
                if (Objectives.RecoveryTarget(v.recovering, true, v.nearestEnemyDist, s.Danger, canAnswer))
                    s.Enemy = s.Boss;
            }
            s.TargetBoss = s.Boss && s.Enemy == s.Boss;
            s.TargetDistance = s.Enemy ? Vector3.Distance(body.corePosition, s.Enemy.transform.position) : 0;
            var flyer = s.Style.Name == "Mercenary" && s.Style.Melee && s.Enemy && s.Enemy.healthComponent
                ? s.Enemy.healthComponent.body : null;
            s.AirTarget = flyer && flyer.isFlying && s.Enemy.transform.position.y - body.corePosition.y >= 2.5;
            v.noGear = !HasGear(body.inventory);

            if (now >= s.NextLoot)
            {
                s.NextLoot = now + LootEveryS;
                s.Loot = SceneTargets.Loot(body);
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

            v.meterFull = v.tpState == TpState.Charging && tp && tp.chargeFraction >= 1;
            // Remember the player's grounded location, never the position of an invisible boss.
            bool grounded = body.characterMotor && body.characterMotor.isGrounded;
            if (Objectives.RecordVantage(v, s.Boss, grounded)) s.Vantage = foot;
            bool bossAlive = v.tpState == TpState.Charging && squad && squad.readOnlyMembersList.Count > 0;
            // The game's marker shows a player the boss through walls, so where it stands is read every look.
            s.BossAt = null;
            if (v.meterFull && bossAlive && s.Boss == null)
            {
                s.Members.Clear();
                s.MemberFeet.Clear();
                foreach (var member in squad.readOnlyMembersList)
                {
                    var bossBody = member ? member.GetBody() : null;
                    if (!bossBody) continue;
                    s.Members.Add(new BossMember(bossBody.GetInstanceID(), bossBody.healthComponent && bossBody.healthComponent.alive,
                        Vector3.Distance(foot, bossBody.footPosition)));
                    s.MemberFeet.Add(bossBody.footPosition);
                }
                int chosen = s.Search.Pick(now, s.Members);
                if (chosen >= 0) s.BossAt = s.MemberFeet[chosen];
            }
            s.BossAsked = false;
            Func<double?> route = null;
            if (s.BossAt.HasValue)
            {
                Vector3 bossAt = s.BossAt.Value;
                route = () =>
                {
                    s.BossAsked = true;
                    s.BossLine = Vector3.Distance(foot, bossAt);
                    int kind = RouteProgress.Line;
                    s.BossPath = nav.CanMeasure(body) ? nav.Measure(body, foot, bossAt, out kind) : null;
                    s.BossHow = kind;
                    return BossSearch.Walkable(s.BossPath, kind);
                };
            }
            // A paused walk is still the same walk: no row for the pause or for going on.
            var searchPoint = s.Search.Note(now, tp ? tp.chargeFraction : 0, bossAlive,
                s.Boss != null, s.Vantage.HasValue, grounded, route, Objectives.SearchPaused(v), v.inZone);
            if (s.SearchPoint != searchPoint || s.BossAsked)
            {
                s.SearchPoint = searchPoint;
                bool asked = s.BossAsked;
                double? path = s.BossPath.HasValue ? Math.Round(s.BossPath.Value) : (double?)null;
                string how = s.BossHow == RouteProgress.Bold ? "bold" : "careful";
                double line = Math.Round(s.BossLine);
                string ended = searchPoint == SearchPoint.None ? s.Search.Ended : null;
                Events.Emit("autopilot.search", w =>
                {
                    w.Name("point"); w.Value(searchPoint.ToString());
                    if (asked)
                    {
                        w.Name("bossPath"); if (path.HasValue) w.Value(path.Value); else w.Null();
                        if (path.HasValue) { w.Name("bossHow"); w.Value(how); }
                        w.Name("bossLine"); w.Value(line);
                    }
                    if (ended != null) { w.Name("why"); w.Value(ended); }
                });
            }
            s.Rejoin = s.Recovery.Rejoin(v, s.Danger);
            if (v.tpState == TpState.Charging) NoteCombat(s, v, now);
            survey.Begin(tp);
            items.Begin();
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
                else if (f.Info.Kind == "purchase" && f.Info.Paid && f.Info.Name.IndexOf("Chest", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    var p = f.Object.GetComponent<PurchaseInteraction>();
                    if (p == null || !p.available) continue;
                    if (p.cost > v.money)
                    {
                        if (loot != LootMode.Full) continue;        // only full looting saves up
                        s.Short.Add(f);
                        s.ShortCosts.Add(p.cost);
                        s.ShortDists.Add(d);
                        continue;
                    }
                    // Once the teleporter is started no chest is bought on this stage: nothing to measure.
                    if (loot == LootMode.None || !AutopilotPolicy.ChestsCount(v.tpState)) continue;
                    survey.Offer(f.Info.Id, d);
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
            var pick = survey.Pick(v.tpState == TpState.Idle && v.tpDist > 0, stageSeconds, loot, bought);
            s.MeasuredChests = survey.Measured;
            s.Nearest = survey.Nearest;
            v.warned = s.Danger != Danger.None;
            SceneTargets.Found picked;
            if (pick.id != null && s.Offers.TryGetValue(pick.id, out picked))
            {
                s.Chest = picked;
                s.ChestKind = pick.kind;
                v.carefulTrip = pick.carefulTrip;
                v.affordableChestDist = Math.Max(pick.dist, 0.01);
                v.chestDetourM = pick.detour;
                v.looting = pick.kept;
            }

            int current = -1;
            if (savingFor) for (int i = 0; i < s.Short.Count; i++) if (s.Short[i].Object == savingFor) { current = i; break; }
            int save = SaveUpChest.Pick(s.ShortCosts, s.ShortDists, v.money, current);
            if (save >= 0)
            {
                s.SaveChest = s.Short[save];
                v.saveUpChestDist = Math.Max(s.ShortDists[save], 0.01);
            }

            s.View = v;
        }
    }
}
