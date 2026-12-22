using System.IO;
using System.Text.RegularExpressions;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class LobbyRulesTests
    {
        public static void Run()
        {
            // ShouldExit(inLobby, runStarted, clientActive, singlePlayer)
            T.Check("lobby_rules_lobby_exits", LobbyRules.ShouldExit(true, false, false, false));
            T.Check("lobby_rules_lobby_exits_in_single_player", LobbyRules.ShouldExit(true, true, true, true));
            T.Check("lobby_rules_multiplayer_run_exits", LobbyRules.ShouldExit(false, true, true, false));
            T.Check("lobby_rules_single_player_run_stays", !LobbyRules.ShouldExit(false, true, true, true));
            T.Check("lobby_rules_title_stays", !LobbyRules.ShouldExit(false, false, false, false));
            // HostShouldExit(inLobby, singlePlayer): the Unity host has no client of its own to ask, so any state
            // that isn't single player is network play, R.E.P.O.'s truck between levels included.
            T.Check("lobby_rules_host_lobby_exits", LobbyRules.HostShouldExit(true, true));
            T.Check("lobby_rules_host_networked_exits", LobbyRules.HostShouldExit(false, false));
            T.Check("lobby_rules_host_single_player_stays", !LobbyRules.HostShouldExit(false, true));
            var watchdog = new HostWatchdog();
            int checks = 0, failedFrames = 0;
            bool lobby = false;
            bool Safe() { checks++; return !LobbyRules.HostShouldExit(lobby, true); }
            for (int time = 0; time < 1000; time += 10)
            {
                if (!watchdog.AllowsFrame(time, Safe)) break;
                try { throw new System.InvalidOperationException("adapter frame failed"); }
                catch (System.InvalidOperationException) { failedFrames++; }
            }
            T.Check("host_checks_without_spinning", checks == 1 && failedFrames == 100);
            lobby = true;
            T.Check("host_lobby_after_broken_frames", !watchdog.AllowsFrame(1000, Safe) && checks == 2);
            T.Check("host_unreadable_session_exits",
                !watchdog.AllowsFrame(1001, () => throw new System.InvalidOperationException()));
            T.Check("host_multiplayer_first_frame_exits",
                !new HostWatchdog().AllowsFrame(0, () => !LobbyRules.HostShouldExit(false, false)));
            // a run with no active client (torn down) and a client with no run (character select) both stay.
            T.Check("lobby_rules_run_without_client_stays", !LobbyRules.ShouldExit(false, true, false, false));
            T.Check("lobby_rules_client_without_run_stays", !LobbyRules.ShouldExit(false, false, true, false));

            // The Risk of Rain 2 pump needs the game to compile, so its order is read from the source. Its lobby check
            // came last in the once-a-second work, behind the job sweep and the event hooks: a part of the frame that
            // threw every time was logged once a minute, and the game went on with no lobby check at all.
            string pump = File.ReadAllText(Path.Combine(MembersTests.Meta("PluginSource"), "RunPilot", "Pump.cs"));
            int update = pump.IndexOf("void Update()"), frame = pump.IndexOf("void Frame()");
            string body = update >= 0 && frame > update ? pump.Substring(update, frame - update) : "";
            int check = body.IndexOf("watchdog.AllowsFrame("), guarded = Regex.Match(body, @"\btry\b").Index;
            T.Check("pump_lobby_check_precedes_the_fallible_frame", check >= 0 && check < guarded, "check at " + check + ", try at " + guarded);
            T.Check("pump_lobby_ends_the_game", check >= 0 && Regex.IsMatch(body.Substring(check, System.Math.Max(0, guarded - check)), @"LabExit\.Now\(""lobby"", 1\)"));
            // What can't be read is said and handed on, so that HostWatchdog decides, whose rows above hold it to "no".
            int reads = pump.IndexOf("SessionSafe = () =>");
            string safe = reads >= 0 && update > reads ? pump.Substring(reads, update - reads) : "";
            T.Check("pump_unreadable_lobby_is_handed_on", Regex.IsMatch(safe, @"catch \(Exception e\)\s*\{[^}]*\bthrow;\s*\}"));
            T.Check("pump_lobby_check_is_not_in_the_frame", frame >= 0 && !pump.Substring(frame).Contains("LobbyRules."));
        }
    }
}
