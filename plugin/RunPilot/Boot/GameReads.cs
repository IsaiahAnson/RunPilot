using System;
using System.Collections;
using System.Reflection;
using RoR2;
using GameConsole = RoR2.Console;

namespace RunPilot
{
    /// <summary>The game members the pump, readiness, the lobby watchdog and the commands read, bound once at arming
    /// (step 8) through their GameMembers rows. A member that a game update removed ends the game at arming
    /// ("arming:server") instead of failing later on the main thread. Readers are compiled: no reflection and no
    /// allocation per frame.</summary>
    internal static class GameReads
    {
        public static Func<object> MenuInstance;
        public static Func<object, object> MenuCurrentScreen, MenuTitleScreen, DialogHeader, DialogDescription;
        public static Func<IList> DialogInstances;
        public static Func<bool> LoadFinished, MainMenuInitialized, SinglePlayer, ClientActive, Paused;
        public static Func<object> LobbyManager, RunInstance, PreGameInstance;
        public static Func<object, bool> IsInLobby;
        public static Func<object, float> RunStopwatch;
        public static Func<GameConsole> ConsoleInstance;
        public static Action<GameConsole, GameConsole.CmdSender, string, bool> ConsoleSubmit;
        public static ConstructorInfo ConsoleSender;
        public static Func<GameConsole.Log, string> LogMessage;
        public static Func<LocalUser> FirstLocalUser;
        public static Func<LocalUser, CharacterBody> LocalBody;
        public static EventInfo FixedUpdate, LogReceived;

        public static void Bind()
        {
            MenuInstance = RunPilot.Bind.Static<object>(PluginRows.MenuInstance);
            MenuCurrentScreen = RunPilot.Bind.Instance<object, object>(PluginRows.MenuCurrentScreen);
            MenuTitleScreen = RunPilot.Bind.Instance<object, object>(PluginRows.MenuTitleScreen);
            DialogInstances = RunPilot.Bind.Static<IList>(PluginRows.DialogInstances);
            DialogHeader = RunPilot.Bind.Instance<object, object>(PluginRows.DialogHeader);
            DialogDescription = RunPilot.Bind.Instance<object, object>(PluginRows.DialogDescription);
            LoadFinished = RunPilot.Bind.Static<bool>(PluginRows.AppLoadFinished);
            MainMenuInitialized = RunPilot.Bind.Static<bool>(PluginRows.AppMainMenuInitialized);
            SinglePlayer = RunPilot.Bind.Static<bool>(PluginRows.AppSinglePlayer);
            ClientActive = RunPilot.Bind.Static<bool>(PluginRows.ClientActive);
            Paused = RunPilot.Bind.Static<bool>(PluginRows.PauseIsPaused);
            LobbyManager = RunPilot.Bind.Static<object>(PluginRows.LobbyManagerField);
            IsInLobby = RunPilot.Bind.Instance<object, bool>(PluginRows.LobbyIsInLobby);
            RunInstance = RunPilot.Bind.Static<object>(PluginRows.RunInstance);
            RunStopwatch = RunPilot.Bind.Instance<object, float>(PluginRows.RunStopwatch);
            PreGameInstance = RunPilot.Bind.Static<object>(PluginRows.PreGameInstance);
            ConsoleInstance = RunPilot.Bind.Static<GameConsole>(PluginRows.ConsoleInstance);
            ConsoleSubmit = RunPilot.Bind.Call<Action<GameConsole, GameConsole.CmdSender, string, bool>>(PluginRows.ConsoleSubmit);
            ConsoleSender = RunPilot.Bind.Method(PluginRows.ConsoleSenderCtor) as ConstructorInfo
                ?? throw new LayerFailed("RoR2.Console/CmdSender(LocalUser) isn't a constructor");
            LogMessage = RunPilot.Bind.Instance<GameConsole.Log, string>(PluginRows.ConsoleLogMessage);
            FirstLocalUser = RunPilot.Bind.Static<LocalUser>(PluginRows.FirstLocalUser);
            LocalBody = RunPilot.Bind.Instance<LocalUser, CharacterBody>(PluginRows.LocalUserBody);
            FixedUpdate = RunPilot.Bind.Event(PluginRows.AppFixedUpdate);
            LogReceived = RunPilot.Bind.Event(PluginRows.ConsoleLogReceived);
        }

        /// <summary>The console sender for a local user (null before sign-in), as the game's console makes it.</summary>
        public static GameConsole.CmdSender Sender(LocalUser user)
        {
            return (GameConsole.CmdSender)ConsoleSender.Invoke(new object[] { user });
        }

        /// <summary>The first local user's body, or null.</summary>
        public static CharacterBody PlayerBody()
        {
            var user = FirstLocalUser();
            return user == null ? null : LocalBody(user);
        }

        /// <summary>A dialog's header and description text, read through TextMeshPro's text property; at most 200
        /// characters.</summary>
        public static string DialogText(object dialog)
        {
            string header = LabelText(DialogHeader(dialog)), body = LabelText(DialogDescription(dialog));
            string text = string.IsNullOrEmpty(header) ? body : string.IsNullOrEmpty(body) ? header : header + ": " + body;
            text = (text ?? "").Replace('\n', ' ').Trim();
            return text.Length > 200 ? text.Substring(0, 200) : text;
        }

        static string LabelText(object label)
        {
            if (label == null || (label is UnityEngine.Object u && !u)) return null;
            return label.GetType().GetProperty("text", BindingFlags.Public | BindingFlags.Instance)?.GetValue(label) as string;
        }
    }
}
