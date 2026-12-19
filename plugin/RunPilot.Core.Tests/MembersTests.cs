using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace RunPilot.Core.Tests
{
    /// <summary>Checks every GameMembers row against today's game and BepInEx DLLs with Cecil.</summary>
    [Suite("members")]
    public static class MembersTests
    {
        const string Pcmc = "RoR2.PlayerCharacterMasterController";

        public static void Run()
        {
            // The resolver itself first: a resolver that passes every row would hide DLL drift.
            T.Check("members_resolve_finds", Resolve(new GameMember("method", "RoR2.dll", Pcmc, "Update", new string[0], "self-check")) == null,
                Resolve(new GameMember("method", "RoR2.dll", Pcmc, "Update", new string[0], "self-check")));
            T.Check("members_resolve_rejects",
                Resolve(new GameMember("method", "RoR2.dll", Pcmc, "NoSuchMethod", null, "self-check")) != null
                && Resolve(new GameMember("method", "RoR2.dll", Pcmc, "Update", new[] { "System.Int32" }, "self-check")) != null
                && Resolve(new GameMember("field", "RoR2.dll", "RoR2.NoSuchType", "x", null, "self-check")) != null);
            T.Check("members_callcount", CallCount("RoR2.dll", Pcmc, "PollInputToButtonBuffers", "System.Boolean Rewired.Player::GetButton(System.Int32)") > 0);

            foreach (var m in GameMembers.All)
                T.Check(RowName(m), Resolve(m) == null, Resolve(m));

            // What only makes the start faster: a game update that takes one away slows the lab, and must not stop it.
            foreach (var m in PluginRows.Faster)
                T.Note(RowName(m), Resolve(m));
            T.Check("members_faster_rows_stop_nothing", PluginRows.Faster.Length > 0 && !PluginRows.Faster.Any(m => GameMembers.All.Contains(m)),
                string.Join(", ", PluginRows.Faster.Where(m => GameMembers.All.Contains(m)).Select(m => m.Name)));
            T.Note("members_load_handlers_are_the_helpers", LoadHandlersWrong());
            T.Note("members_attribute_scan_asks_as_known", ScanWrong(PluginRows.AttributeScan, OwnMembers.AttributeScan));
            T.Note("members_convar_scan_asks_as_known", ScanWrong(PluginRows.ConVarScan, OwnMembers.ConVarScan));

            // Task 14's readiness, lobby watchdog, pump and console.run read these; each must be one of the rows above.
            var task14 = new[]
            {
                PluginRows.MenuInstance, PluginRows.MenuCurrentScreen, PluginRows.MenuTitleScreen,
                PluginRows.DialogInstances, PluginRows.DialogHeader, PluginRows.DialogDescription,
                PluginRows.AppLoadFinished, PluginRows.AppMainMenuInitialized, PluginRows.AppFixedUpdate, PluginRows.AppSinglePlayer,
                PluginRows.UserSignIn, PluginRows.LobbyIsInLobby, PluginRows.LobbyManagerField,
                PluginRows.RunInstance, PluginRows.RunStopwatch, PluginRows.PreGameInstance, PluginRows.PauseIsPaused, PluginRows.ClientActive,
                PluginRows.ConsoleInstance, PluginRows.ConsoleSubmit, PluginRows.ConsoleLogReceived, PluginRows.ConsoleLogMessage,
                PluginRows.ConsoleSenderCtor, PluginRows.LocalUserBody,
            };
            T.Check("members_task14_rows", task14.All(m => m != null && GameMembers.All.Contains(m)),
                string.Join(", ", task14.Where(m => m == null || !GameMembers.All.Contains(m)).Select(m => m == null ? "null" : m.Name)));
            T.Check("members_console_submit_as_local_user", PluginRows.ConsoleSubmit.Params.SequenceEqual(new[] { "RoR2.Console/CmdSender", "System.String", "System.Boolean" })
                && PluginRows.ConsoleSenderCtor.Type == "RoR2.Console/CmdSender" && PluginRows.ConsoleSenderCtor.Params.SequenceEqual(new[] { "RoR2.LocalUser" }));
            T.Check("members_lobby_isinlobby_base", PluginRows.LobbyIsInLobby.Type == "RoR2.LobbyManager" && PluginRows.LobbyIsInLobby.Kind == "property"
                && PluginRows.LobbyManagerField.Kind == "field" && PluginRows.RunInstance.Kind == "property" && PluginRows.AppSinglePlayer.Kind == "property");

            // Task 17's event sources, watched projectiles and states; each must be one of the rows above.
            var task17 = new[]
            {
                PluginRows.MapZoneTeleport,
                PluginRows.CharacterDeathServer, PluginRows.TeleporterBeginCharging, PluginRows.TeleporterCharged, PluginRows.TeleporterFinish,
                PluginRows.InventoryChangedGlobal, PluginRows.InventoryCountPermanent, PluginRows.InventoryAcquisitionOrder,
                PluginRows.PurchaseGlobalServer, PluginRows.RunStartGlobal, PluginRows.StageStartGlobal, PluginRows.ChatChanged, PluginRows.ChatLog,
                PluginRows.BuffFirstStackGained, PluginRows.BuffFinalStackLost, PluginRows.BossGroupStart, PluginRows.BossGroupDefeated,
                PluginRows.CharacterLevelUp, PluginRows.EquipmentActivated, PluginRows.InteractionsGlobal, PluginRows.CharacterPickupItem,
                PluginRows.PauseStart, PluginRows.PauseEnd, PluginRows.ServerDamageDealt, PluginRows.ServerStageComplete,
                PluginRows.RunDestroyGlobal, PluginRows.ServerGameOver, PluginRows.SceneDefChanged, PluginRows.BodyStartGlobal,
                PluginRows.ProjectileStart, PluginRows.ProjectileCatalogIndex, PluginRows.FindProjectileIndex,
                PluginRows.StateMachineSetState, PluginRows.StateMachineCustomName,
            };
            T.Check("members_task17_rows", task17.All(m => m != null && GameMembers.All.Contains(m)),
                string.Join(", ", task17.Where(m => m == null || !GameMembers.All.Contains(m)).Select(m => m == null ? "null" : m.Name)));
            T.Equal("members_purchase_event_type", "System.Action`2<RoR2.CostTypeDef/PayCostContext,RoR2.CostTypeDef/PayCostResults>",
                MemberType(PluginRows.PurchaseGlobalServer));
            T.Check("members_pause_actions_are_fields", PluginRows.PauseStart.Kind == "field" && PluginRows.PauseEnd.Kind == "field"
                && MemberType(PluginRows.PauseStart) == "System.Action" && MemberType(PluginRows.PauseEnd) == "System.Action",
                MemberType(PluginRows.PauseStart) + " / " + MemberType(PluginRows.PauseEnd));
            T.Equal("members_death_event_type", "System.Action`1<RoR2.DamageReport>", MemberType(PluginRows.CharacterDeathServer));
            T.Equal("members_pickup_event_type", "System.Action`3<RoR2.CharacterBody,RoR2.PickupIndex,System.Int32>",
                MemberType(PluginRows.CharacterPickupItem));

            // Task 18: the snapshot's objectives read the panel's private tracker list; state.sample resolves buff names.
            var task18 = new[] { PluginRows.ObjectiveTrackers, PluginRows.FindBuffIndex };
            T.Check("members_task18_rows", task18.All(m => m != null && GameMembers.All.Contains(m)),
                string.Join(", ", task18.Where(m => m == null || !GameMembers.All.Contains(m)).Select(m => m == null ? "null" : m.Name)));
            T.Equal("members_objective_trackers_type", "System.Collections.Generic.List`1<RoR2.UI.ObjectivePanelController/ObjectiveTracker>",
                MemberType(PluginRows.ObjectiveTrackers));

            // Task 19: run start, setup commands, levels and god mode.
            var task19 = new[]
            {
                PluginRows.MasterGodMode, PluginRows.MasterUpdateBodyGodMode, PluginRows.MasterAiComponents, PluginRows.MasterMoney,
                PluginRows.MasterLoadout, PluginRows.MasterRespawn,
                PluginRows.InventorySetEquipment, PluginRows.InventoryGivePermanent, PluginRows.InventoryRemovePermanent,
                PluginRows.InventoryCountEffective, PluginRows.InventoryCountPermanent,
                PluginRows.SummonMasterPrefab, PluginRows.SummonPosition, PluginRows.SummonRotation, PluginRows.SummonTeam,
                PluginRows.SummonIgnoreLimit, PluginRows.SummonAmbientLevel, PluginRows.SummonPerform, PluginRows.FindMasterPrefab,
                PluginRows.RunStartGlobal, PluginRows.PreGameInstance, PluginRows.PreGameRunSeed,
                PluginRows.VoteFindForUser, PluginRows.VoteSetVote,
                PluginRows.ProfileCopyLoadout, PluginRows.ProfileSetLoadout, PluginRows.UserNetworkLoadout, PluginRows.NetworkLoadoutCopy,
                PluginRows.UserSetBodyPreference, PluginRows.UserBodyPreference,
                PluginRows.BodySkillSlots, PluginRows.SkillVariantIndex, PluginRows.LoadoutSetSkillVariant, PluginRows.LoadoutGetSkillVariant,
                PluginRows.DirectorCombatDisable, PluginRows.PrePopulateScene, PluginRows.InteractableCredit,
                PluginRows.TeleportBody, PluginRows.RunStopwatchShouldUpdate, PluginRows.RunAdvanceStage, PluginRows.FindSceneDef,
                PluginRows.TeamSetLevel, PluginRows.TakeDamage, PluginRows.FindConVar,
            };
            T.Check("members_task19_rows", task19.All(m => m != null && GameMembers.All.Contains(m)),
                string.Join(", ", task19.Where(m => m == null || !GameMembers.All.Contains(m)).Select(m => m == null ? "null" : m.Name)));
            T.Check("members_equipment_location_overload", PluginRows.InventorySetEquipment.Params.SequenceEqual(new[] { "RoR2.EquipmentIndex", "RoR2.EquipmentLocation&" }),
                string.Join(",", PluginRows.InventorySetEquipment.Params));
            T.Check("members_master_privates_are_fields", PluginRows.MasterGodMode.Kind == "field" && PluginRows.MasterAiComponents.Kind == "field"
                && PluginRows.MasterUpdateBodyGodMode.Kind == "method" && PluginRows.MasterMoney.Kind == "property");
            T.Equal("members_ai_components_type", "RoR2.CharacterAI.BaseAI[]", MemberType(PluginRows.MasterAiComponents));
            T.Equal("members_prepopulate_event_type", "System.Action`1<RoR2.SceneDirector>", MemberType(PluginRows.PrePopulateScene));
            T.Check("members_teleport_three_args", PluginRows.TeleportBody.Params.SequenceEqual(new[] { "RoR2.CharacterBody", "UnityEngine.Vector3", "System.Boolean" }));

            // director.set charge after_boss fills the teleporter's zone the way Prismatic Trials does it, through the
            // zone's own public method, when the game says a boss group was defeated.
            var charge = new[] { PluginRows.BossGroupDefeated, PluginRows.TpZone, PluginRows.ZoneFill, PluginRows.RunStartGlobal };
            T.Check("members_charge_rows", charge.All(m => m != null && GameMembers.All.Contains(m)),
                string.Join(", ", charge.Where(m => m == null || !GameMembers.All.Contains(m)).Select(m => m == null ? "null" : m.Name)));
            T.Equal("members_boss_defeated_event_type", "System.Action`1<RoR2.BossGroup>", MemberType(PluginRows.BossGroupDefeated));
            T.Equal("members_prismatic_trials_fills_the_same_zone", 1, CallCount("RoR2.dll", "RoR2.WeeklyRun", "OnServerBossDefeated",
                "System.Void " + PluginRows.ZoneFill.Type + "::" + PluginRows.ZoneFill.Name + "()"));

            // stopwatch.set: the difficulty is worked out from the clock it sets, not from a timer of its own.
            T.Check("members_stopwatch_set_row", PluginRows.SetRunStopwatch != null && GameMembers.All.Contains(PluginRows.SetRunStopwatch));
            T.Equal("members_difficulty_follows_the_stopwatch", 1, CallCount("RoR2.dll", "RoR2.Run", "RecalculateDifficultyCoefficentInternal", "System.Single RoR2.Run::GetEffectiveRunStopwatch()"));
            T.Equal("members_effective_stopwatch_is_the_stopwatch", 1, CallCount("RoR2.dll", "RoR2.Run", "GetEffectiveRunStopwatch", "System.Single RoR2.Run::GetRunStopwatch()"));

            // A round with a speed puts 1 back where the pause control keeps the scale, too. That control reads the clock
            // as a pause begins and sets it twice, for the pause and for its end, and the end also comes when the run is
            // left and when a lobby opens. AutopilotJobTests plays its rounds against a model of it.
            const string pause = "RoR2.PauseStopController", pauseStop = "System.Void RoR2.PauseStopController::ClientPauseStop(System.Boolean)";
            T.Check("members_pause_scale_row", PluginRows.PauseOldTimeScale != null && GameMembers.All.Contains(PluginRows.PauseOldTimeScale));
            T.Equal("members_pause_scale_is_a_float", "System.Single", MemberType(PluginRows.PauseOldTimeScale));
            T.Equal("members_pause_reads_the_clock_once_and_sets_it_twice", "1,2",
                CallCount("RoR2.dll", pause, "ClientPauseStop", "System.Single UnityEngine.Time::get_timeScale()") + ","
                + CallCount("RoR2.dll", pause, "ClientPauseStop", "System.Void UnityEngine.Time::set_timeScale(System.Single)"));
            T.Equal("members_pause_ends_with_the_run_and_with_a_lobby", "1,1,1", CallCount("RoR2.dll", pause, "OnDestroy", pauseStop) + ","
                + CallCount("RoR2.dll", pause, "ForceClientUnpause", pauseStop) + ","
                + CallCount("RoR2.dll", "RoR2.PreGameController", "OnStartClient", "System.Void RoR2.PauseStopController::ForceClientUnpause()"));

            // The vsync_count pin: with VSync on Unity ignores fps_max, and this setting is where the game turns it on.
            T.Check("members_vsync_pin_row", PluginRows.PinVSync != null && GameMembers.All.Contains(PluginRows.PinVSync));
            T.Equal("members_vsync_pin_is_where_the_game_sets_it", 1, CallCount("RoR2.dll", "RoR2.SettingsConVars/VSyncCountConVar", "SetString",
                "System.Void UnityEngine.QualitySettings::set_vSyncCount(System.Int32)"));

            ConsoleChecks();

            // The cursor layer's transpiler replaces exactly one Cursor.lockState write in each method.
            const string setLock = "System.Void UnityEngine.Cursor::set_lockState(UnityEngine.CursorLockMode)";
            T.Equal("cursor_site_mpeventsystem", 1, CallCount("RoR2.dll", "RoR2.MPEventSystemManager", "Update", setLock));
            T.Equal("cursor_site_application", 1, CallCount("RoR2.dll", "RoR2.RoR2Application", "UpdateCursorState", setLock));

            // Task 21: the input shim's call sites, the action map, and the look controller's members.
            const string getButton = "System.Boolean Rewired.Player::GetButton(System.Int32)";
            const string getAxis = "System.Single Rewired.Player::GetAxis(System.Int32)";
            // A Vagrant's fire animation is safe to ignore only while the blast is a one-shot on entry.
            const string nova = "EntityStates.VagrantMonster.FireMegaNova";
            const string blast = "System.Void " + nova + "::Detonate()";
            T.Equal("nova_detonates_on_entry", 1, CallCount("RoR2.dll", nova, "OnEnter", blast));
            T.Equal("nova_no_repeat_in_fire", 0, CallCount("RoR2.dll", nova, "FixedUpdate", blast));
            T.Equal("pcmc_poll_getbutton", 10, CallCount("RoR2.dll", Pcmc, "PollInputToButtonBuffers", getButton));
            T.Equal("pcmc_poll_getaxis", 2, CallCount("RoR2.dll", Pcmc, "PollInputToButtonBuffers", getAxis));
            T.Equal("pcmc_update_getaxis", 4, CallCount("RoR2.dll", Pcmc, "Update", getAxis));
            T.Equal("pcmc_update_getbutton", 0, CallCount("RoR2.dll", Pcmc, "Update", getButton));
            T.Equal("cursor_writers", "1,1", CallCount("RoR2.dll", "RoR2.MPEventSystemManager", "Update", setLock) + ","
                + CallCount("RoR2.dll", "RoR2.RoR2Application", "UpdateCursorState", setLock));
            T.Check("input_sites_are_callvirt", CallOpcodes("RoR2.dll", Pcmc, "PollInputToButtonBuffers", getButton).All(c => c == "callvirt")
                && CallOpcodes("RoR2.dll", Pcmc, "PollInputToButtonBuffers", getAxis).All(c => c == "callvirt")
                && CallOpcodes("RoR2.dll", Pcmc, "Update", getAxis).All(c => c == "callvirt"));
            var buttonIds = CallIntArgs("RoR2.dll", Pcmc, "PollInputToButtonBuffers", getButton);
            var all = (Btn[])Enum.GetValues(typeof(Btn));
            T.Equal("vinput_action_map_covers_buttons", string.Join(",", all.Select(Btns.ActionId).OrderBy(i => i)),
                string.Join(",", buttonIds.OrderBy(i => i)));
            T.Equal("vinput_key_item_axis", "47,47", string.Join(",", CallIntArgs("RoR2.dll", Pcmc, "PollInputToButtonBuffers", getAxis)));
            T.Equal("vinput_update_axes", "0,1,12,13", string.Join(",", CallIntArgs("RoR2.dll", Pcmc, "Update", getAxis)));
            var task21 = new[] { PluginRows.PcmcPoll, PluginRows.PcmcUpdate, PluginRows.PlayerGetButton, PluginRows.PlayerGetAxis,
                PluginRows.LocalUserIsUIFocused, PluginRows.LocalUserPauseScreen, PluginRows.LocalUserRig, PluginRows.CameraRigEarlyUpdate,
                PluginRows.CameraRigGetCameraRay, PluginRows.CameraRigTargetParams, PluginRows.CameraRigModeContext, PluginRows.CameraRigMode, PluginRows.CameraRigLerpTime,
                PluginRows.CameraModeApplyLookInput, PluginRows.TargetParamsPivot, PluginRows.TargetParamsCurrentData };
            T.Check("members_task21_rows", task21.All(m => m != null && GameMembers.All.Contains(m)),
                string.Join(", ", task21.Where(m => m == null || !GameMembers.All.Contains(m)).Select(m => m == null ? "null" : m.Name)));
            T.Equal("members_camera_params_ref_return", "RoR2.CharacterCameraParamsData&", MemberType(PluginRows.TargetParamsCurrentData));
            T.Equal("members_rig_mode_context_type", "RoR2.CameraModes.CameraModeBase/CameraModeContext", MemberType(PluginRows.CameraRigModeContext));
            T.Equal("members_hud_event_type", "RoR2.UI.HUD/ShouldHudDisplayDelegate", MemberType(PluginRows.HudShouldDisplay));
            // What a picture needs: the HUD's event and the game's fade to black.
            var capture = new[] { PluginRows.HudShouldDisplay, PluginRows.FadeAmount };
            T.Check("members_capture_rows", capture.All(m => m != null && GameMembers.All.Contains(m)),
                string.Join(", ", capture.Where(m => m == null || !GameMembers.All.Contains(m)).Select(m => m == null ? "null" : m.Name)));
            T.Equal("members_rig_lerp_time_type", "System.Single", MemberType(PluginRows.CameraRigLerpTime));
            T.Check("members_early_update_private", PluginRows.CameraRigEarlyUpdate.Params.Length == 0 && PluginRows.CameraRigEarlyUpdate.Name == "EarlyUpdate"
                && PluginRows.PlayerGetButton.Assembly == "Rewired_Core.dll");
        }

        /// <summary>Null when every handler the game's load helper installs sits in a closure of the helper itself. That is
        /// how the loads part tells one of those, left behind, from one a mod set.</summary>
        static string LoadHandlersWrong()
        {
            string helper = PluginRows.LoadSteps.Type;
            var type = Load(PluginRows.LoadSteps.Assembly)?.MainModule.GetType(helper);
            if (type == null) return "no type " + helper;
            var homes = AllTypes(new[] { type }).SelectMany(t => t.Methods).Where(m => m.HasBody).SelectMany(m => m.Body.Instructions)
                .Where(i => i.OpCode.Code == Code.Ldftn && i.Next?.Next?.Operand is MethodReference next && next.Name == "set_ExceptionHandler")
                .Select(i => ((MethodReference)i.Operand).DeclaringType.GetElementType().DeclaringType?.FullName ?? "no type").ToList();
            return homes.Count > 0 && homes.All(h => h == helper) ? null : homes.Count + " handlers, in " + string.Join(", ", homes);
        }

        /// <summary>Null when the scans part would change this method of the newest RoR2BepInExPack the mod manager has.</summary>
        static string ScanWrong(GameMember row, string expected)
        {
            string gone = Resolve(row);
            if (gone != null) return gone;
            var code = Load(row.Assembly).MainModule.GetType(row.Type).Methods.Single(m => m.Name == row.Name).Body.Instructions;
            var asks = OwnMembers.Asks(code, i => i.Operand is sbyte small && small == OwnMembers.All || i.Operand is int number && number == OwnMembers.All,
                i => i.Operand is MethodReference called && called.DeclaringType.FullName == "System.Type" ? called.Name : null);
            return OwnMembers.Wrong(asks, expected);
        }

        /// <summary>The opcode name of each call to the callee in type::method, in order.</summary>
        static List<string> CallOpcodes(string asm, string type, string method, string calleeFullName)
        {
            return Calls(asm, type, method, calleeFullName).Select(c => c.ins.OpCode.Name).ToList();
        }

        /// <summary>The ldc.i4 constant pushed just before each call to the callee in type::method, in order.
        /// Throws when a call's last argument isn't a constant.</summary>
        static List<int> CallIntArgs(string asm, string type, string method, string calleeFullName)
        {
            var found = new List<int>();
            foreach (var c in Calls(asm, type, method, calleeFullName))
            {
                var prev = c.ins.Previous ?? throw new InvalidOperationException("a call opens " + type + "::" + method);
                switch (prev.OpCode.Code)
                {
                    case Code.Ldc_I4_0: found.Add(0); break;
                    case Code.Ldc_I4_1: found.Add(1); break;
                    case Code.Ldc_I4_2: found.Add(2); break;
                    case Code.Ldc_I4_3: found.Add(3); break;
                    case Code.Ldc_I4_4: found.Add(4); break;
                    case Code.Ldc_I4_5: found.Add(5); break;
                    case Code.Ldc_I4_6: found.Add(6); break;
                    case Code.Ldc_I4_7: found.Add(7); break;
                    case Code.Ldc_I4_8: found.Add(8); break;
                    case Code.Ldc_I4_S: found.Add((sbyte)prev.Operand); break;
                    case Code.Ldc_I4: found.Add((int)prev.Operand); break;
                    default: throw new InvalidOperationException("the argument of a " + calleeFullName + " call in " + type + "::" + method + " isn't a constant (" + prev.OpCode.Name + ")");
                }
            }
            return found;
        }

        static IEnumerable<(MethodDefinition method, Instruction ins)> Calls(string asm, string type, string method, string calleeFullName)
        {
            var a = Load(asm) ?? throw new InvalidOperationException("no " + asm + " in " + string.Join(" or ", Folders));
            var t = a.MainModule.GetType(type) ?? throw new InvalidOperationException("no type " + type + " in " + asm);
            var methods = t.Methods.Where(x => x.Name == method && x.HasBody).ToList();
            if (methods.Count == 0) throw new InvalidOperationException("no method " + method + " on " + type);
            foreach (var m in methods)
                foreach (var ins in m.Body.Instructions)
                    if ((ins.OpCode.Code == Code.Call || ins.OpCode.Code == Code.Callvirt)
                        && ins.Operand is MethodReference callee && callee.FullName == calleeFullName)
                        yield return (m, ins);
        }

        /// <summary>The console filter's lists against today's RoR2.dll: every vanilla name is classified,
        /// and every list entry names something that exists.</summary>
        static void ConsoleChecks()
        {
            var names = VanillaConsoleNames();
            var none = new string[0];
            var empty = new HashSet<string>();
            T.Check("console_names_found", names.Count > 250 && names.Any(c => c.Name == "quit" && !c.IsConVar)
                && names.Any(c => c.Name == "sv_listen" && c.IsConVar) && names.Any(c => c.Name == "volume_master" && c.IsConVar), names.Count + " names");
            var unclassified = names.Where(c => ConsoleRules.Decide(c.Name, c.IsConVar, "RoR2", none, empty).why == "unclassified")
                .Select(c => c.Name).Distinct().ToList();
            T.Check("console_vanilla_classified", unclassified.Count == 0, unclassified.Count + " unclassified: " + string.Join(", ", unclassified.Take(25)));

            var real = new HashSet<string>(names.Select(c => c.Name), StringComparer.OrdinalIgnoreCase);
            var stale = ConsoleRules.VanillaAllow.Concat(ConsoleRules.VanillaDeny)
                .Where(e => e.EndsWith("*") ? !real.Any(n => n.StartsWith(e.TrimEnd('*'), StringComparison.OrdinalIgnoreCase)) : !real.Contains(e))
                .ToList();
            T.Check("console_lists_real", stale.Count == 0, "no such vanilla name: " + string.Join(", ", stale));
            T.Check("console_host_unlisted", real.Contains("host") && !ConsoleRules.VanillaAllow.Contains("host") && !ConsoleRules.VanillaDeny.Contains("host"));
            var clash = ConsoleRules.DebugToolkitAllow.Where(real.Contains).ToList();
            T.Check("console_dtk_not_vanilla", clash.Count == 0, string.Join(", ", clash));
        }

        /// <summary>Every [ConCommand] name in RoR2.dll, and every ConVar name: the first argument, a string literal,
        /// of each newobj of a BaseConVar subclass. Throws when a ConVar's name isn't a literal.</summary>
        public static List<(string Name, bool IsConVar)> VanillaConsoleNames()
        {
            var asm = Load("RoR2.dll") ?? throw new InvalidOperationException("no RoR2.dll in " + string.Join(" or ", Folders));
            var found = new List<(string, bool)>();
            var isConVar = new Dictionary<string, bool>();
            foreach (var type in AllTypes(asm.MainModule.Types))
                foreach (var method in type.Methods)
                {
                    foreach (var attr in method.CustomAttributes.Where(a => a.AttributeType.FullName == "RoR2.ConCommandAttribute"))
                        found.Add(((string)attr.Fields.First(f => f.Name == "commandName").Argument.Value, false));
                    if (!method.HasBody) continue;
                    var ins = method.Body.Instructions;
                    for (int i = 0; i < ins.Count; i++)
                        if (ins[i].OpCode.Code == Code.Newobj && ins[i].Operand is MethodReference ctor && IsConVar(ctor.DeclaringType, isConVar))
                            found.Add((FirstArgLiteral(ins, i)
                                ?? throw new InvalidOperationException("a ConVar's name isn't a string literal in " + type.FullName + "::" + method.Name), true));
                }
            return found;
        }

        static IEnumerable<TypeDefinition> AllTypes(IEnumerable<TypeDefinition> types)
        {
            foreach (var t in types)
            {
                yield return t;
                foreach (var n in AllTypes(t.NestedTypes)) yield return n;
            }
        }

        static bool IsConVar(TypeReference type, Dictionary<string, bool> cache)
        {
            if (cache.TryGetValue(type.FullName, out var known)) return known;
            bool result = false;
            TypeDefinition t;
            try { t = type.Resolve(); } catch (AssemblyResolutionException) { t = null; }
            for (int depth = 0; t != null && depth < 16; depth++)
            {
                if (t.FullName == "RoR2.ConVar.BaseConVar") { result = true; break; }
                try { t = t.BaseType?.Resolve(); } catch (AssemblyResolutionException) { t = null; }
            }
            return cache[type.FullName] = result;
        }

        /// <summary>The string literal pushed as the constructor's first argument, found by walking the stack back
        /// from the newobj at index i; null when that argument isn't a plain ldstr or the walk meets a branch.</summary>
        static string FirstArgLiteral(IList<Instruction> ins, int i)
        {
            int need = ((MethodReference)ins[i].Operand).Parameters.Count;
            for (int j = i - 1; j >= 0; j--)
            {
                var x = ins[j];
                var flow = x.OpCode.FlowControl;
                if (flow == FlowControl.Branch || flow == FlowControl.Cond_Branch || flow == FlowControl.Return || flow == FlowControl.Throw) return null;
                need -= Pushes(x);
                if (need <= 0) return need == 0 && x.OpCode.Code == Code.Ldstr ? (string)x.Operand : null;
                need += Pops(x);
            }
            return null;
        }

        static int Pushes(Instruction x)
        {
            switch (x.OpCode.StackBehaviourPush)
            {
                case StackBehaviour.Push0: return 0;
                case StackBehaviour.Push1_push1: return 2;
                case StackBehaviour.Varpush: return ((IMethodSignature)x.Operand).ReturnType.FullName == "System.Void" ? 0 : 1;
                default: return 1;
            }
        }

        static int Pops(Instruction x)
        {
            var pop = x.OpCode.StackBehaviourPop;
            if (pop == StackBehaviour.Varpop)
            {
                var sig = (IMethodSignature)x.Operand;
                return sig.Parameters.Count + (sig.HasThis && x.OpCode.Code != Code.Newobj ? 1 : 0);
            }
            if (pop == StackBehaviour.Pop0) return 0;
            return pop.ToString().Split('_').Length;   // Pop1, Popi_pop1, Popref_popi_popi, ...
        }

        static string RowName(GameMember m)
        {
            return "member " + m.Kind + " " + m.Type + "::" + m.Name + (m.Params == null ? "" : "(" + string.Join(",", m.Params) + ")");
        }

        /// <summary>Null when the row resolves in its DLL, otherwise the reason it doesn't.
        /// The member must be declared on the named type; a method row with Params must match one
        /// overload's parameter types (Cecil full names) exactly and in order.</summary>
        public static string Resolve(GameMember m)
        {
            var asm = Load(m.Assembly);
            if (asm == null) return "no " + m.Assembly + " in " + string.Join(" or ", Folders);
            var type = asm.MainModule.GetType(m.Type);
            if (type == null) return "no type " + m.Type + " in " + m.Assembly;
            switch (m.Kind)
            {
                case "type":
                    return null;
                case "field":
                    return type.Fields.Any(f => f.Name == m.Name) ? null : "no field " + m.Name + " on " + m.Type;
                case "property":
                    return type.Properties.Any(p => p.Name == m.Name) ? null : "no property " + m.Name + " on " + m.Type;
                case "event":
                    return type.Events.Any(e => e.Name == m.Name) ? null : "no event " + m.Name + " on " + m.Type;
                case "method":
                    var methods = type.Methods.Where(x => x.Name == m.Name).ToList();
                    if (methods.Count == 0) return "no method " + m.Name + " on " + m.Type;
                    if (m.Params == null || methods.Any(x => x.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(m.Params)))
                        return null;
                    return "no overload " + m.Name + "(" + string.Join(",", m.Params) + ") on " + m.Type
                        + "; it has " + string.Join(" and ", methods.Select(x => m.Name + "(" + string.Join(",", x.Parameters.Select(p => p.ParameterType.FullName)) + ")"));
                default:
                    return "unknown kind '" + m.Kind + "'";
            }
        }

        /// <summary>The Cecil full name of a field's or an event's type (a property's for property rows), or the
        /// reason it can't be read.</summary>
        public static string MemberType(GameMember m)
        {
            var type = Load(m.Assembly)?.MainModule.GetType(m.Type);
            if (type == null) return "no type " + m.Type;
            switch (m.Kind)
            {
                case "field": return type.Fields.FirstOrDefault(f => f.Name == m.Name)?.FieldType.FullName ?? "no field " + m.Name;
                case "event": return type.Events.FirstOrDefault(e => e.Name == m.Name)?.EventType.FullName ?? "no event " + m.Name;
                case "property": return type.Properties.FirstOrDefault(p => p.Name == m.Name)?.PropertyType.FullName ?? "no property " + m.Name;
                default: return "a " + m.Kind + " row has no member type";
            }
        }

        /// <summary>How many call or callvirt instructions in type::method (every overload) target the callee,
        /// written as Cecil's MethodReference.FullName. Throws when the DLL, type or method is missing.</summary>
        public static int CallCount(string asm, string type, string method, string calleeFullName)
        {
            var a = Load(asm) ?? throw new InvalidOperationException("no " + asm + " in " + string.Join(" or ", Folders));
            var t = a.MainModule.GetType(type) ?? throw new InvalidOperationException("no type " + type + " in " + asm);
            var methods = t.Methods.Where(x => x.Name == method).ToList();
            if (methods.Count == 0) throw new InvalidOperationException("no method " + method + " on " + type);
            int count = 0;
            foreach (var body in methods.Where(x => x.HasBody).Select(x => x.Body))
                foreach (var ins in body.Instructions)
                    if ((ins.OpCode.Code == Code.Call || ins.OpCode.Code == Code.Callvirt)
                        && ins.Operand is MethodReference callee && callee.FullName == calleeFullName)
                        count++;
            return count;
        }

        /// <summary>The game's Managed folder, then BepInEx core and the newest RoR2BepInExPack the mod manager has: the
        /// paths the build was given, read from this assembly's metadata.</summary>
        static readonly string[] Folders = new[] { Meta("Managed"), Meta("BepInExCore"), NewestPack(Meta("PackVersions")) }
            .Where(d => !string.IsNullOrEmpty(d)).ToArray();

        /// <summary>The DLL's folder in the highest version there is, or null.</summary>
        static string NewestPack(string versions)
        {
            if (!Directory.Exists(versions)) return null;
            string newest = Directory.GetDirectories(versions).Where(d => Version.TryParse(Path.GetFileName(d), out _))
                .OrderBy(d => Version.Parse(Path.GetFileName(d))).LastOrDefault();
            return newest == null ? null : Path.Combine(newest, "plugins", "RoR2BepInExPack");
        }

        static readonly Dictionary<string, AssemblyDefinition> Loaded = new Dictionary<string, AssemblyDefinition>(StringComparer.OrdinalIgnoreCase);

        internal static string Meta(string key)
        {
            return typeof(MembersTests).Assembly.GetCustomAttributes<AssemblyMetadataAttribute>()
                .FirstOrDefault(a => a.Key == key)?.Value;
        }

        static AssemblyDefinition Load(string file)
        {
            if (Loaded.TryGetValue(file, out var cached)) return cached;
            AssemblyDefinition found = null;
            foreach (var dir in Folders)
            {
                var path = Path.Combine(dir, file);
                if (!File.Exists(path)) continue;
                var resolver = new DefaultAssemblyResolver();
                foreach (var d in Folders) resolver.AddSearchDirectory(d);
                found = AssemblyDefinition.ReadAssembly(path, new ReaderParameters { AssemblyResolver = resolver });
                break;
            }
            Loaded[file] = found;
            return found;
        }
    }
}
