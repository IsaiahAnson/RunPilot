namespace RunPilot.Core
{
    /// <summary>The lobby watchdog's decision: a lab game never joins a lobby or a networked run.</summary>
    public static class LobbyRules
    {
        /// <summary>True in a lobby, or once a run has started with an active network client that isn't single
        /// player; the plugin then ends the game through LabExit ("lobby").</summary>
        public static bool ShouldExit(bool inLobby, bool runStarted, bool clientActive, bool singlePlayer)
        {
            return inLobby || (runStarted && clientActive && !singlePlayer);
        }
    }
}
