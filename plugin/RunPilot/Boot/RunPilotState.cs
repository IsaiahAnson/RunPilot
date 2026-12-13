using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;
using BepInEx.Logging;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Who drives the game's input. Task 14's health reads it; Task 21's VirtualInput wraps it.</summary>
    public enum InputOwner { Human, Claude, Autopilot }

    /// <summary>One arming layer's result, as hello's layers[] shows it. State is "ok" or "failed".</summary>
    public sealed class LayerStatus
    {
        public readonly string Name, State, Detail;

        public LayerStatus(string name, string state, string detail)
        {
            Name = name;
            State = state;
            Detail = detail;
        }
    }

    /// <summary>One self-test result for hello's selftests[] (later tasks add them).</summary>
    public sealed class SelfTest
    {
        public readonly string Name, Detail;
        public readonly bool Ok;

        public SelfTest(string name, bool ok, string detail)
        {
            Name = name;
            Ok = ok;
            Detail = detail;
        }
    }

    /// <summary>hello.window: what WindowKeeper and the cursor layer did.</summary>
    public sealed class WindowInfo
    {
        public volatile int CursorWritersPatched;
        public volatile bool WasForeground, Demoted;

        /// <summary>The index, in EnumDisplayMonitors order, of the monitor the window was moved to; -1 until then.</summary>
        public volatile int Monitor = -1;
    }

    /// <summary>The plugin's shared state. Arming fills it on the main thread before the server starts; the
    /// server's threads read it.</summary>
    public static class RunPilotState
    {
        /// <summary>The session, token included. The token never leaves memory.</summary>
        public static SessionFile Session;

        /// <summary>The start-up shortcuts this start uses: what the session asked for, then what the pins layer found.</summary>
        public static StartParts Start = StartParts.Parse("{}");

        public static PluginMode Mode = PluginMode.Inert;
        public static volatile bool Armed;

        static int owner;

        public static InputOwner Owner
        {
            get { return (InputOwner)Volatile.Read(ref owner); }
            set { Volatile.Write(ref owner, (int)value); }
        }

        public static readonly List<LayerStatus> Layers = new List<LayerStatus>();
        public static readonly Dictionary<string, string> Pins = new Dictionary<string, string>();
        public static readonly WindowInfo Window = new WindowInfo();
        public static readonly List<SelfTest> SelfTests = new List<SelfTest>();

        /// <summary>boot, title, lobby, run or exiting. Task 14's pump keeps Stage, Ready and Why current.</summary>
        public static volatile string Stage = "boot";
        public static volatile bool Ready;
        public static volatile string Why = "arming";

        /// <summary>Set by the cloud redirect when SteamworksClientManager's constructor returns without a client.</summary>
        public static volatile bool SteamInitFailed;

        /// <summary>The game's identity, read on the main thread at arming (Unity's API is main-thread only).</summary>
        public static string GameVersion, UnityVersion;

        /// <summary>The Steam build id, or -1 until the Steam client exists.</summary>
        public static long BuildId = -1;

        public static int Pid;

        /// <summary>The port the server listens on; 0 until it does.</summary>
        public static volatile int Port;

        /// <summary>hello.lobbyManager: steam, eos, another type's name, or null until the game creates its lobby manager.</summary>
        public static volatile string LobbyManager;

        /// <summary>The command jobs and the session lease, created at arming step 8 (server).</summary>
        public static JobTable Jobs;
        public static LeaseManager Leases;

        /// <summary>The signed-in test profile's name and file system ("lab"); null until the sign-in check runs.</summary>
        public static volatile string TestProfileName, TestProfileFileSystem;

        public static ManualLogSource Log;

        static readonly object helloGate = new object();

        /// <summary>Writes runs\&lt;id&gt;\hello.json from HelloModel: to .tmp, then renamed over the old file.</summary>
        public static void WriteHello()
        {
            var session = Session;
            if (session == null) return;
            lock (helloGate)
            {
                var w = new JsonWriter();
                HelloModel.Write(w);
                WriteAtomic(Path.Combine(session.RunDir, "hello.json"), w.ToString());
            }
        }

        /// <summary>Writes text to path.tmp, then replaces path with it. The bridge may be reading the old file,
        /// so a sharing violation is retried for up to about a second.</summary>
        internal static void WriteAtomic(string path, string text)
        {
            string tmp = path + ".tmp";
            File.WriteAllText(tmp, text, new UTF8Encoding(false));
            for (int attempt = 0; ; attempt++)
            {
                try
                {
                    if (File.Exists(path)) File.Replace(tmp, path, null);
                    else File.Move(tmp, path);
                    return;
                }
                catch (IOException) when (attempt < 50)
                {
                    Thread.Sleep(20);
                }
            }
        }
    }
}
