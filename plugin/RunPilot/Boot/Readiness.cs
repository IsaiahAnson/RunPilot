namespace RunPilot
{
    /// <summary>The game's stage and readiness (PROTOCOL section 3), read on the main thread. Ready turns true once
    /// the game is armed, Steam started, loading, its last steps and the main menu finished, the test profile is signed in on the lab
    /// file system, and the title screen is up with no dialog open. After that first time, leaving the title for a
    /// lobby or a run, or the scene loads between them, keeps it true; the other conditions, an open dialog and
    /// the exit still clear it.</summary>
    internal static class Readiness
    {
        static bool reachedTitle;

        /// <summary>True when o is set and, for a Unity object, not destroyed.</summary>
        public static bool Alive(object o)
        {
            return o != null && (!(o is UnityEngine.Object u) || u);
        }

        /// <summary>exiting, run, lobby (character select or a lobby), title, or boot.</summary>
        public static string Stage()
        {
            if (LabExit.Exiting) return "exiting";
            if (Alive(GameReads.RunInstance())) return "run";
            if (Alive(GameReads.PreGameInstance()) || Pump.InLobby) return "lobby";
            return AtTitle() ? "title" : "boot";
        }

        public static bool Evaluate(out string stage, out string why)
        {
            stage = Stage();
            why = WhyNot(stage);
            if (why == null) reachedTitle = true;
            return why == null;
        }

        /// <summary>The first condition not met, in PROTOCOL order, or null.</summary>
        static string WhyNot(string stage)
        {
            if (!RunPilotState.Armed) return "arming";
            if (RunPilotState.SteamInitFailed) return "steam init failed";
            if (!GameReads.LoadFinished()) return "loading";
            if (!Shortcuts.Settled) return "start-up steps";
            if (!GameReads.MainMenuInitialized()) return "main menu";
            if (!Shortcuts.AssetsIn) return "asset loads";
            if (RunPilotState.TestProfileFileSystem != "lab") return "test profile not signed in";
            if (stage == "exiting") return "exiting";
            if (reachedTitle) return Dialog();   // scene loads between title, lobby and run pass through boot
            return TitleWhyNot(stage);
        }

        /// <summary>Why a command that needs the title can't start: the title screen must be up with no dialog.</summary>
        public static string TitleWhyNot(string stage)
        {
            if (stage != "title") return "not at title";
            return Dialog();
        }

        static string Dialog()
        {
            var open = GameReads.DialogInstances();
            if (open == null || open.Count == 0) return null;
            string text = GameReads.DialogText(open[open.Count - 1]);
            return string.IsNullOrEmpty(text) ? "a dialog is open" : "dialog: " + text;
        }

        static bool AtTitle()
        {
            object menu = GameReads.MenuInstance();
            if (!Alive(menu)) return false;
            object current = GameReads.MenuCurrentScreen(menu);
            return Alive(current) && ReferenceEquals(current, GameReads.MenuTitleScreen(menu));
        }
    }
}
