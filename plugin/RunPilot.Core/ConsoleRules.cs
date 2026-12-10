using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>Which console commands and ConVars the lab runs (design section 9.3, the console_filter layer).
    /// Every vanilla name is classified by hand: a name a game update adds answers "unclassified" and is blocked until
    /// someone classifies it (the members suite fails meanwhile). Allow entries are exact names; deny entries are exact
    /// names or prefixes ending in *. Names match without case, as the game's ConVar lookup does.</summary>
    public static class ConsoleRules
    {
        /// <summary>Vanilla names that leave the process, write files, quit, or touch the profile, unlocks or stats.</summary>
        public static readonly string[] VanillaDeny =
        {
            "connect*",                                // joins a server
            "steam_*",                                 // Steam lobbies, quickplay, servers, ids and remote storage
            "steamworks_*",                            // Steam P2P
            "lobby_*",                                 // lobby invite overlay
            "sv_*",                                    // hosting settings, ConVars included (sv_listen, sv_port, sv_net_log_object_ids writes a file)
            "eos_*",                                   // Epic account linking
            "cl_password",                             // server password
            "client_set_players",                      // adds network players (debug only)
            "dump_lobbies",                            // lobby listing
            "ban_steam",                               // bans a Steam user
            "kick_steam",                              // kicks a Steam user
            "egsToggle",                               // switches the platform to Epic, stored in PlayerPrefs
            "entitlement_force_refresh",               // platform entitlement queries
            "PlatformStore_ShowAll",                   // opens the platform store
            "PlatformStore_ShowItem",                  // opens the platform store
            "quit",                                    // closes the game
            "quit_confirmed_command",                  // runs a command on quit
            "user_profile_save",                       // saves a profile
            "user_profile_copy",                       // copies a profile
            "user_profile_delete",                     // deletes a profile
            "user_profile_set_pickup_discovered",      // changes the profile
            "user_profile_stats_stress_test",          // maxes profile stats and saves
            "create_corrupted_profiles",               // writes corrupt profiles
            "userprofile_test_buffer_overflow",        // Steam remote storage test
            "loadout_set_skill_variant",               // changes the profile loadout
            "localuser_binding_delete_action",         // changes the profile bindings
            "empty_rebirth_items",                     // changes the profile
            "give_rebirth_reward",                     // grants unlocks and saves
            "revert_chef_achievement_tracking_bools",  // achievement tracking
            "viewables_clear_viewed",                  // changes the profile
            "logbook_override",                        // overrides unlock display
            "remove_all_local_users",                  // signs the user out
            "remove_all_local_users_menu",             // signs the user out
            "test_splitscreen",                        // signs in guest users
            "print_local_users",                       // prints user and profile names
            "print_connections",                       // prints the names of connected players (build 27247517)
            "morgue_history_limit",                    // deletes old run reports
            "dump_content_indices",                    // writes files
            "csv_export_*",                            // writes CSV files
            "language_dump_*",                         // writes JSON files
            "language_generate_tokens",                // writes token files
            "body_generate_portraits",                 // writes image files
            "body_generate_stat_spreadsheets",         // writes CSV files
            "elites_migrate",                          // generates assets
            "equipment_migrate",                       // generates assets
            "items_migrate",                           // generates assets
            "unlockable_migrate",                      // generates assets
            "migrate_death_rewards_unlockables",       // generates assets
            "idrs_generate_runtime_values",            // regenerates asset values
            "timer_resolution",                        // changes the Windows timer resolution
            "benchmark",                               // its own scene and host flow
        };

        /// <summary>Every other vanilla name, each read from today's RoR2.dll: 97 ConCommands, then 114 ConVars.
        /// host is in neither list: it passes only as "host 0".</summary>
        public static readonly string[] VanillaAllow =
        {
            "aarmcd", "aarmma", "activate_teleporter", "ai_draw_path", "app_info", "apply_skin", "artifact_list",
            "body_list", "body_reload_all", "body_reload_all_again", "bounce", "buff_list", "clear",
            "create_object_from_address", "create_object_from_resources", "credits_start", "cvarlist",
            "cycleSortMode", "debug_scene_draw_nodegraph", "delay", "destroy_all_corpses", "disconnect", "distpos",
            "doppelganger", "dump_network_ids", "dump_object_info", "dump_projectile_map", "echo", "effects_reload",
            "enemies_are_gods", "entitlement_check_local", "entitlements_list", "equipment_list", "exec",
            "export_controller_maps", "export_default_controller_maps", "find", "font_clear", "getpos", "graphy_fps",
            "graphy_init", "graphy_specs", "help", "input_list_actions", "input_list_categories",
            "input_list_devices", "input_list_map_categories", "input_list_maps", "input_list_players",
            "input_map_list_bindings", "input_player_list_controllers", "input_player_list_maps", "item_list",
            "keyitem_list", "language_debug_strings", "language_dummy_strings", "language_reload", "levelup",
            "locCmd", "logbook_list_unfinished_lore", "logdamage", "minimal_pause", "minion_dump",
            "net_message_handler_list", "pause", "pickup_print_all", "ping", "pregame_set_rule_choice",
            "pregame_start_run", "print_stats", "remote_operation", "resolution_list", "resources_load_async_test",
            "rng_test_roll", "rules_dump", "rules_list_choices", "run_end", "run_prevent_gameover", "run_print_seed",
            "run_print_unlockables", "run_set_stages_cleared", "say", "scene_list", "set_pickup", "set_scene",
            "set_vstr", "setpos", "team_set_level", "toggleculling", "tp_out_test", "transition_command",
            "trigger_access", "viewables_list", "viewables_list_unviewed", "wake_destroy", "wake_end",
            "wisponkill_give_wisp",
            "acolyte_infinite_soul", "ai_update_interval", "aim_stick_assist_max_delta",
            "aim_stick_assist_max_input_help", "aim_stick_assist_max_size", "aim_stick_assist_max_slowdown_scale",
            "aim_stick_assist_min_delta", "aim_stick_assist_min_size", "aim_stick_assist_min_slowdown_scale",
            "aim_stick_dual_zone_slope", "aim_stick_dual_zone_threshold", "aim_stick_exponent",
            "aim_stick_global_scale", "aim_stick_smoothing", "aim_trajectory_assist_distance_scale",
            "aim_trajectory_assist_max_change_threshold", "aim_trajectory_assist_max_radius",
            "aim_trajectory_assist_min_projectile_speed", "anisotropic_filtering", "audio_focused_only",
            "auto_simulate_physics", "bag_disable_breakout", "bounce_velocity", "champrush_skip",
            "character_speech_debug", "chat_debug", "chat_max_messages", "cheats",
            "cmotor_safe_collision_step_threshold", "console_enabled", "contact_damage_update_interval",
            "corpses_disposal", "corpses_max", "debug_aim_assist_visual_coefficient", "debugkbusesrewired",
            "director_combat_disable", "director_combat_enable_internal_logs", "disable_fade", "dump_all",
            "ea_message_skip", "enable_damage_numbers", "enable_screen_distortion",
            "enable_sprint_sensitivity_slowdown", "enable_tutorial", "exp_and_money_effects", "fps_max", "gamemode",
            "gamma", "hud_enable", "hud_scale", "interactable_angle_penalty", "intro_skip", "junk_unlimited",
            "language", "local_navigator_debug_draw", "log_async_assets", "logging_forensic", "master_texture_limit",
            "max_messages", "memhudbudget", "net_loglevel", "net_p2p_debug_transport", "net_p2p_log_messages",
            "net_rtt_smooth_duration", "net_time_smooth_rate", "override_run_seed", "parent_volume_music",
            "pointsoundmanager_timeout", "position_indicators_enable", "pp_aa", "pp_ao", "pp_bloom", "pp_motionblur",
            "pp_screendistortion", "pp_sobel_outline", "preload_scene_slice_size", "preload_scenes",
            "projectile_ghost_migration_duration", "r_foliagewind", "r_lod_bias", "r_lod_max", "r_shadows",
            "r_softparticles", "resolution", "resolution_scale", "rule_show_items", "rule_show_karma",
            "run_scene_override", "shadow_cascades", "shadow_distance", "shadow_resolution", "slipperyHexMult",
            "slipperyHexSub", "spawn_logging", "spite_bomb_coefficient", "splash_skip", "stage1_pod", "sync_physics",
            "timescale", "timestep", "user_profile_main", "UseSocialIconFlag", "vehicle_seat_debug",
            "vfxbudget_low_priority_cost_threshold", "vfxbudget_medium_priority_cost_threshold",
            "vfxbudget_particle_cost_bias", "viewables_warn_undefined", "volume_master", "volume_music",
            "volume_sfx", "vsync_count", "wait_ms", "window_mode", "wwise_log_enabled",
        };

        /// <summary>DebugToolkit 3.24.2's 120 ConCommands minus the 12 that kick or ban, change the profile or write
        /// config files: kick, ban, give_lunar, loadout_set_skin_variant, prevent_profile_writing, dt_bind, dt_bind_delete, dt_bind_reload, perm_enable, perm_mod, perm_reload, reload_all_config.</summary>
        public static readonly ISet<string> DebugToolkitAllow = new HashSet<string>(new[]
        {
            "add_portal", "buda", "budda", "buddha", "budha", "change_team", "charge_zone", "clean_inventory",
            "create_pickup", "create_potential", "dtzoom", "dump_buffs", "dump_build", "dump_inventories",
            "dump_karma_triggers", "dump_state", "dump_stats", "dump_trial_variants", "evolve_lemurians",
            "fixed_time", "force_family_event", "force_trial", "force_wave", "give_buff", "give_dot", "give_equip",
            "give_equip_extra", "give_item", "give_keyitem", "give_money", "give_void", "god", "goto_boss", "heal",
            "hurt", "karma", "kill", "kill_all", "lategame", "list_ai", "list_artifact", "list_body", "list_buff",
            "list_difficulty", "list_directorcards", "list_dot", "list_drone", "list_elite", "list_equip",
            "list_interactables", "list_interactibles", "list_item", "list_itemtier", "list_keyitem", "list_pickup",
            "list_player", "list_quest", "list_scene", "list_skin", "list_survivor", "list_team", "lock_exp",
            "midgame", "next_boss", "next_stage", "next_wave", "no_enemies", "no_interactables", "no_interactibles",
            "noclip", "peace", "post_sound_event", "random_items", "reload_stage", "remove_all_buffs",
            "remove_all_dots", "remove_all_items", "remove_all_minions", "remove_buff", "remove_buff_stacks",
            "remove_dot", "remove_dot_stacks", "remove_equip", "remove_equip_extra", "remove_item",
            "remove_item_stacks", "remove_keyitem", "respawn", "restock_equip", "run_set_waves_cleared", "scanner",
            "seed", "set_artifact", "set_difficulty", "spawn_ai", "spawn_as", "spawn_body", "spawn_drone",
            "spawn_interactable", "spawn_interactible", "spawn_lemurian", "spawn_portal", "start_quest",
            "stop_timer", "teleport_on_cursor", "time_scale", "trial_timer", "true_kill",
        }, StringComparer.OrdinalIgnoreCase);

        /// <summary>Allow or block one console line's command. declaringAssembly is the simple name of the assembly
        /// that declares the command's method, or the ConVar's class; "RoR2" means vanilla. Vanilla names are decided by
        /// the two lists (deny first) and never by modAllow; every other name passes only when modAllow holds it.
        /// why is "denied", "unclassified" or "not allow-listed" when blocked.</summary>
        public static (bool allow, string why) Decide(string name, bool isConVar, string declaringAssembly, IList<string> args, ISet<string> modAllow)
        {
            if (string.IsNullOrEmpty(name)) return (false, "no name");
            if (declaringAssembly == "RoR2")
            {
                if (Matches(VanillaDeny, name)) return (false, "denied");
                if (!isConVar && string.Equals(name, "host", StringComparison.OrdinalIgnoreCase))
                    return args != null && args.Count > 0 && args[0] == "0" ? (true, "allowed") : (false, "denied");
                return Matches(VanillaAllow, name) ? (true, "allowed") : (false, "unclassified");
            }
            return modAllow != null && modAllow.Contains(name) ? (true, "allow-listed") : (false, "not allow-listed");
        }

        static bool Matches(string[] list, string name)
        {
            foreach (var entry in list)
            {
                bool hit = entry.EndsWith("*", StringComparison.Ordinal)
                    ? name.StartsWith(entry.Substring(0, entry.Length - 1), StringComparison.OrdinalIgnoreCase)
                    : string.Equals(name, entry, StringComparison.OrdinalIgnoreCase);
                if (hit) return true;
            }
            return false;
        }
    }
}
