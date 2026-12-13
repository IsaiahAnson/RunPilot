"""The console names that every lab game runs, whatever a scenario's console_allow says: a copy of VanillaAllow and
DebugToolkitAllow in plugin/RunPilot.Core/ConsoleRules.cs, in small letters. A test compares the two."""

VANILLA = frozenset("""
    aarmcd aarmma acolyte_infinite_soul activate_teleporter ai_draw_path ai_update_interval
    aim_stick_assist_max_delta aim_stick_assist_max_input_help aim_stick_assist_max_size
    aim_stick_assist_max_slowdown_scale aim_stick_assist_min_delta aim_stick_assist_min_size
    aim_stick_assist_min_slowdown_scale aim_stick_dual_zone_slope aim_stick_dual_zone_threshold aim_stick_exponent
    aim_stick_global_scale aim_stick_smoothing aim_trajectory_assist_distance_scale
    aim_trajectory_assist_max_change_threshold aim_trajectory_assist_max_radius
    aim_trajectory_assist_min_projectile_speed anisotropic_filtering app_info apply_skin artifact_list
    audio_focused_only auto_simulate_physics bag_disable_breakout body_list body_reload_all body_reload_all_again
    bounce bounce_velocity buff_list champrush_skip character_speech_debug chat_debug chat_max_messages cheats clear
    cmotor_safe_collision_step_threshold console_enabled contact_damage_update_interval corpses_disposal corpses_max
    create_object_from_address create_object_from_resources credits_start cvarlist cyclesortmode
    debug_aim_assist_visual_coefficient debug_scene_draw_nodegraph debugkbusesrewired delay destroy_all_corpses
    director_combat_disable director_combat_enable_internal_logs disable_fade disconnect distpos doppelganger
    dump_all dump_network_ids dump_object_info dump_projectile_map ea_message_skip echo effects_reload
    enable_damage_numbers enable_screen_distortion enable_sprint_sensitivity_slowdown enable_tutorial
    enemies_are_gods entitlement_check_local entitlements_list equipment_list exec exp_and_money_effects
    export_controller_maps export_default_controller_maps find font_clear fps_max gamemode gamma getpos graphy_fps
    graphy_init graphy_specs help hud_enable hud_scale input_list_actions input_list_categories input_list_devices
    input_list_map_categories input_list_maps input_list_players input_map_list_bindings
    input_player_list_controllers input_player_list_maps interactable_angle_penalty intro_skip item_list
    junk_unlimited keyitem_list language language_debug_strings language_dummy_strings language_reload levelup
    local_navigator_debug_draw loccmd log_async_assets logbook_list_unfinished_lore logdamage logging_forensic
    master_texture_limit max_messages memhudbudget minimal_pause minion_dump net_loglevel net_message_handler_list
    net_p2p_debug_transport net_p2p_log_messages net_rtt_smooth_duration net_time_smooth_rate override_run_seed
    parent_volume_music pause pickup_print_all ping pointsoundmanager_timeout position_indicators_enable pp_aa pp_ao
    pp_bloom pp_motionblur pp_screendistortion pp_sobel_outline pregame_set_rule_choice pregame_start_run
    preload_scene_slice_size preload_scenes print_stats projectile_ghost_migration_duration r_foliagewind r_lod_bias
    r_lod_max r_shadows r_softparticles remote_operation resolution resolution_list resolution_scale
    resources_load_async_test rng_test_roll rule_show_items rule_show_karma rules_dump rules_list_choices run_end
    run_prevent_gameover run_print_seed run_print_unlockables run_scene_override run_set_stages_cleared say
    scene_list set_pickup set_scene set_vstr setpos shadow_cascades shadow_distance shadow_resolution
    slipperyhexmult slipperyhexsub spawn_logging spite_bomb_coefficient splash_skip stage1_pod sync_physics
    team_set_level timescale timestep toggleculling tp_out_test transition_command trigger_access user_profile_main
    usesocialiconflag vehicle_seat_debug vfxbudget_low_priority_cost_threshold
    vfxbudget_medium_priority_cost_threshold vfxbudget_particle_cost_bias viewables_list viewables_list_unviewed
    viewables_warn_undefined volume_master volume_music volume_sfx vsync_count wait_ms wake_destroy wake_end
    window_mode wisponkill_give_wisp wwise_log_enabled
""".split())

DEBUG_TOOLKIT = frozenset("""
    add_portal buda budda buddha budha change_team charge_zone clean_inventory create_pickup create_potential dtzoom
    dump_buffs dump_build dump_inventories dump_karma_triggers dump_state dump_stats dump_trial_variants
    evolve_lemurians fixed_time force_family_event force_trial force_wave give_buff give_dot give_equip
    give_equip_extra give_item give_keyitem give_money give_void god goto_boss heal hurt karma kill kill_all
    lategame list_ai list_artifact list_body list_buff list_difficulty list_directorcards list_dot list_drone
    list_elite list_equip list_interactables list_interactibles list_item list_itemtier list_keyitem list_pickup
    list_player list_quest list_scene list_skin list_survivor list_team lock_exp midgame next_boss next_stage
    next_wave no_enemies no_interactables no_interactibles noclip peace post_sound_event random_items reload_stage
    remove_all_buffs remove_all_dots remove_all_items remove_all_minions remove_buff remove_buff_stacks remove_dot
    remove_dot_stacks remove_equip remove_equip_extra remove_item remove_item_stacks remove_keyitem respawn
    restock_equip run_set_waves_cleared scanner seed set_artifact set_difficulty spawn_ai spawn_as spawn_body
    spawn_drone spawn_interactable spawn_interactible spawn_lemurian spawn_portal start_quest stop_timer
    teleport_on_cursor time_scale trial_timer true_kill
""".split())

BUILT_IN = VANILLA | DEBUG_TOOLKIT
