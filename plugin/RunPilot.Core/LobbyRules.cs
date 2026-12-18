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

        /// <summary>The Unity host's decision. It has no network client of its own to ask, so any state that isn't
        /// single player counts as network play, in a session or between sessions (R.E.P.O.'s truck).</summary>
        public static bool HostShouldExit(bool inLobby, bool singlePlayer)
        {
            return inLobby || !singlePlayer;
        }
    }
}
