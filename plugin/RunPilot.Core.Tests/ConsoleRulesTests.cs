using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class ConsoleRulesTests
    {
        static readonly ISet<string> Empty = new HashSet<string>();
        static readonly IList<string> None = new string[0];

        static (bool allow, string why) Decide(string name, bool isConVar, string asm, IList<string> args, ISet<string> modAllow)
            => ConsoleRules.Decide(name, isConVar, asm, args, modAllow);

        public static void Run()
        {
            // The plan's rows.
            T.Check("host0_ok", Decide("host", false, "RoR2", new[] { "0" }, Empty).allow);
            T.Check("host1_denied", !Decide("host", false, "RoR2", new[] { "1" }, Empty).allow);
            T.Check("connect_denied", !Decide("connect", false, "RoR2", new[] { "127.0.0.1:1" }, Empty).allow);
            T.Check("steam_lobby_denied", !Decide("steam_lobby_join", false, "RoR2", new[] { "1" }, Empty).allow);
            T.Check("lobby_denied", !Decide("lobby_open_invite_overlay", false, "RoR2", None, Empty).allow);
            T.Check("quickplay_denied", !Decide("steam_quickplay_start", false, "RoR2", None, Empty).allow);
            T.Check("quit_denied", !Decide("quit", false, "RoR2", None, Empty).allow);
            T.Check("profile_save_denied", !Decide("user_profile_save", false, "RoR2", None, Empty).allow);
            foreach (var n in new[] { "steam_quickplay_stop", "kick_steam", "ban_steam", "user_profile_copy", "user_profile_delete", "create_corrupted_profiles",
                                      "userprofile_test_buffer_overflow", "dump_content_indices", "steam_remote_storage_list_files", "csv_export_projectiles", "language_dump_to_json" })
                T.Check(n + "_denied", !Decide(n, false, "RoR2", None, Empty).allow);
            T.Check("vanilla_other_ok", Decide("transition_command", false, "RoR2", new[] { "gamemode ClassicRun; host 0;" }, Empty).allow);
            T.Check("exec_ok", Decide("exec", false, "RoR2", new[] { "config" }, Empty).allow);
            foreach (var n in new[] { "user_profile_main", "intro_skip", "splash_skip", "volume_master", "audio_focused_only", "fps_max", "window_mode", "resolution" })
                T.Check(n + "_ok", Decide(n, true, "RoR2", new[] { "1" }, Empty).allow);
            T.Equal("vanilla_unclassified_denied", (false, "unclassified"), Decide("no_such_vanilla_cmd", false, "RoR2", None, Empty));
            T.Check("mod_unlisted_denied", !Decide("some_mod_cmd", false, "SomeMod", None, Empty).allow);
            T.Check("mod_listed_ok", Decide("give_item", false, "DebugToolkit", new[] { "Syringe" }, new HashSet<string> { "give_item" }).allow);
            foreach (var n in new[] { "kick", "ban", "give_lunar", "loadout_set_skin_variant", "prevent_profile_writing", "dt_bind",
                                      "dt_bind_delete", "dt_bind_reload", "perm_enable", "perm_mod", "perm_reload", "reload_all_config" })
                T.Check("dtk_" + n + "_denied", !Decide(n, false, "DebugToolkit", None, ConsoleRules.DebugToolkitAllow).allow);
            T.Equal("dtk_allow_count", 108, ConsoleRules.DebugToolkitAllow.Count);
            T.Check("sv_listen_denied", !Decide("sv_listen", true, "RoR2", new[] { "1" }, Empty).allow);
            T.Check("sv_net_log_object_ids_denied", !Decide("sv_net_log_object_ids", true, "RoR2", new[] { "1" }, Empty).allow);

            // The why each block reports (harness.console_blocked {command, why}).
            T.Equal("denied_why", (false, "denied"), Decide("quit", false, "RoR2", None, Empty));
            T.Equal("host1_why", (false, "denied"), Decide("host", false, "RoR2", new[] { "1" }, Empty));
            T.Equal("mod_unlisted_why", (false, "not allow-listed"), Decide("some_mod_cmd", false, "SomeMod", None, Empty));

            // host passes only with exactly "0" as its first argument.
            T.Equal("host_no_args_denied", (false, "denied"), Decide("host", false, "RoR2", None, Empty));
            T.Equal("host_null_args_denied", (false, "denied"), Decide("host", false, "RoR2", null, Empty));
            T.Check("host_00_denied", !Decide("host", false, "RoR2", new[] { "00" }, Empty).allow);
            T.Check("host_0_extra_ok", Decide("host", false, "RoR2", new[] { "0", "x" }, Empty).allow);
            // The host rule is for the ConCommand only: a ConVar named host on a RoR2 ConVar class is unclassified.
            T.Equal("host_convar_unclassified", (false, "unclassified"), Decide("host", true, "RoR2", new[] { "0" }, Empty));

            // modAllow never applies to a vanilla name, denied or unclassified.
            T.Equal("modallow_not_for_denied_vanilla", (false, "denied"), Decide("quit", false, "RoR2", None, new HashSet<string> { "quit" }));
            T.Equal("modallow_not_for_unclassified_vanilla", (false, "unclassified"),
                Decide("no_such_vanilla_cmd", false, "RoR2", None, new HashSet<string> { "no_such_vanilla_cmd" }));
            // A mod ConVar built from a RoR2 ConVar class arrives with "RoR2" as its assembly: unclassified.
            T.Equal("mod_convar_on_vanilla_class", (false, "unclassified"), Decide("mymod_speed", true, "RoR2", new[] { "2" }, new HashSet<string> { "mymod_speed" }));
            // A mod's own ConVar class goes through modAllow like a mod ConCommand.
            T.Check("mod_convar_listed_ok", Decide("mymod_speed", true, "MyMod", new[] { "2" }, new HashSet<string> { "mymod_speed" }).allow);
            T.Equal("mod_null_allow_list", (false, "not allow-listed"), Decide("some_mod_cmd", false, "SomeMod", None, null));

            // Names match without case, as the game's ConVar lookup does.
            T.Equal("case_deny_prefix", (false, "denied"), Decide("SV_LISTEN", true, "RoR2", new[] { "1" }, Empty));
            T.Equal("case_deny_exact", (false, "denied"), Decide("Quit", false, "RoR2", None, Empty));
            T.Check("case_allow", Decide("Volume_Master", true, "RoR2", new[] { "0" }, Empty).allow);
            T.Check("dtk_allow_case", ConsoleRules.DebugToolkitAllow.Contains("GIVE_ITEM"));
            T.Check("null_name_denied", !Decide(null, false, "RoR2", None, Empty).allow && !Decide("", false, "SomeMod", None, new HashSet<string> { "" }).allow);

            // Shape of the lists: allow entries are exact names, so a name a game update adds is never allowed by a pattern;
            // no allow entry is shadowed by a deny entry; the DebugToolkit set holds what the game would run.
            T.Check("allow_exact_only", !ConsoleRules.VanillaAllow.Any(n => n.Contains("*")), ConsoleRules.VanillaAllow.FirstOrDefault(n => n.Contains("*")));
            var shadowed = ConsoleRules.VanillaAllow.Where(n => !Decide(n, false, "RoR2", None, Empty).allow).ToList();
            T.Check("allow_not_shadowed", shadowed.Count == 0, string.Join(", ", shadowed));
            T.Check("deny_patterns_end_star", ConsoleRules.VanillaDeny.All(n => n.IndexOf('*') < 0 || n.IndexOf('*') == n.Length - 1));
            T.Check("lists_no_dupes", ConsoleRules.VanillaAllow.Distinct(System.StringComparer.OrdinalIgnoreCase).Count() == ConsoleRules.VanillaAllow.Length
                && ConsoleRules.VanillaDeny.Distinct(System.StringComparer.OrdinalIgnoreCase).Count() == ConsoleRules.VanillaDeny.Length);
            T.Check("dtk_allow_has_give_item", ConsoleRules.DebugToolkitAllow.Contains("give_item") && ConsoleRules.DebugToolkitAllow.Contains("spawn_ai"));
        }
    }
}
