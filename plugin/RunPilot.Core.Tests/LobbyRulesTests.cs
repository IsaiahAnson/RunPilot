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
            // a run with no active client (torn down) and a client with no run (character select) both stay.
            T.Check("lobby_rules_run_without_client_stays", !LobbyRules.ShouldExit(false, true, false, false));
            T.Check("lobby_rules_client_without_run_stays", !LobbyRules.ShouldExit(false, false, true, false));
        }
    }
}
