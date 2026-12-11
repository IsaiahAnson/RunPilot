using BepInEx;
using BepInEx.Logging;

namespace RunPilot
{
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
