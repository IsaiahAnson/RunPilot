using BepInEx;
using BepInEx.Logging;

namespace RunPilot
{
    /// <summary>Universal Unity Mono + BepInEx 5 RunPilot host plugin. Shares the same GUID as the dedicated
    /// Risk of Rain 2 plugin so lab profiles, load-order checks, and session.json expectPlugins work identically.</summary>
    [BepInPlugin(Guid, "RunPilot", Version)]
    public class Plugin : BaseUnityPlugin
    {
        public const string Guid = "com.Mentalize.RunPilot";
        public const string Version = "0.2.0";

        internal ManualLogSource Log { get { return Logger; } }

        void Awake()
        {
            Arming.Run(this);
        }

        void OnApplicationFocus(bool focused)
        {
            if (RunPilotState.Armed) WindowKeeper.OnFocus(focused);
        }
    }
}
