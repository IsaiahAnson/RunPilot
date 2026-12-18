using System;
using System.Collections.Generic;
using BepInEx.Logging;
using HarmonyLib;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot.Adapter
{
    /// <summary>Assembly-level attribute declaring an IGameAdapter entry point inside a RunPilot.Adapter.*.dll.
    /// Allows AdapterLoader to discover adapters in O(1) without calling Assembly.GetTypes().</summary>
    [AttributeUsage(AttributeTargets.Assembly, AllowMultiple = true)]
    public sealed class RunPilotAdapterAttribute : Attribute
    {
        public string GameId { get; }
        public Type AdapterType { get; }

        public RunPilotAdapterAttribute(string gameId, Type adapterType)
        {
            GameId = gameId ?? throw new ArgumentNullException(nameof(gameId));
            AdapterType = adapterType ?? throw new ArgumentNullException(nameof(adapterType));
        }
    }

    /// <summary>Optional hook for HUD-off captures on games that manage a dedicated HUD root.</summary>
    public interface IHudHider
    {
        void SetHudHidden(bool hidden);
    }

    /// <summary>Optional hook reading a game's fade-to-black overlay amount (0 = clear, >= 1 = black).</summary>
    public interface IFadeReader
    {
        double? GetFadeAmount();
    }

    /// <summary>Optional hook resolving game-specific state.peek targets (e.g. "player") and custom component keys.</summary>
    public interface IPeekAdapter
    {
        bool TryResolveTarget(string of, out GameObject[] objects, out bool singleRow, out string whyMissing);
        string ComponentKey(object component);
    }

    /// <summary>Pluggable virtual input backend (Harmony Legacy Input, Input System, Rewired, etc.).</summary>
    public interface IInputBackend
    {
        string Name { get; }
        void PressKey(KeyCode key, long holdMs, long nowMs);
        void ReleaseKey(KeyCode key);
        void PressButton(string name, long holdMs, long nowMs);
        void ReleaseButton(string name);
        void SetAxis(string name, float value, long holdMs, long nowMs);
        void ClearAxis(string name);
        void OnFrame(long nowMs);
        void ReleaseAll();
    }

    /// <summary>Services handed to an IGameAdapter during Arming.</summary>
    public sealed class AdapterContext
    {
        public SessionFile Session { get; }
        public Harmony Harmony { get; }
        public ManualLogSource Log { get; }
        public IInputBackend Input { get; }

        public AdapterContext(SessionFile session, Harmony harmony, ManualLogSource log, IInputBackend input)
        {
            Session = session;
            Harmony = harmony;
            Log = log;
            Input = input;
        }
    }

    /// <summary>Extension point implemented by per-game Tier 2/3 adapters (e.g. RunPilot.Adapter.REPO.dll).
    /// Games without an adapter automatically run on NullGameAdapter (full Tier 0/1 support).</summary>
    public interface IGameAdapter
    {
        string GameId { get; }
        string Version { get; }
        int Tier { get; }
        string SaveMode { get; }
        IReadOnlyList<string> Capabilities { get; }

        /// <summary>Optional game-specific safety layers run during Arming step 4.</summary>
        IEnumerable<LayerStatus> ApplyLayers(Harmony harmony, SessionFile session);

        /// <summary>Registers game-specific commands and hooks during Arming step 8.</summary>
        void Initialize(AdapterContext ctx);

        bool IsSinglePlayer();
        bool IsInLobby();
        string LobbyManagerName();
        bool IsPaused();
        bool IsInSession();
        double? SessionTime();
        bool HasPlayerBody();
        string PlayerBodyName();
        bool EvaluateReadiness(out string stage, out string why);

        IReadOnlyList<string> ExtraSnapshotSections { get; }
        void WriteSnapshotSection(string section, JsonWriter w, bool full);

        IHudHider HudHider { get; }
        IFadeReader FadeReader { get; }
        IPeekAdapter PeekAdapter { get; }
        IInputBackend InputBackend { get; }

        void OnFrame(long nowMs);
        void OnFixedTick(long tick);
        void OnSecond();
        void OnLeaseExpired();
    }

    /// <summary>Default adapter used when no game-specific adapter DLL is installed: provides full Tier 0/1
    /// lifecycle, logs, events, captures, config, state.peek, calls.watch, and legacy virtual input.</summary>
    public sealed class NullGameAdapter : IGameAdapter
    {
        static readonly string[] Empty = new string[0];

        public string GameId { get; }
        public string Version { get { return Plugin.Version; } }
        public int Tier { get { return 1; } }
        public string SaveMode { get { return "persist-redirect"; } }
        public IReadOnlyList<string> Capabilities { get { return Empty; } }
        public IReadOnlyList<string> ExtraSnapshotSections { get { return Empty; } }

        public IHudHider HudHider { get { return null; } }
        public IFadeReader FadeReader { get { return null; } }
        public IPeekAdapter PeekAdapter { get { return null; } }
        public IInputBackend InputBackend { get { return null; } }

        public NullGameAdapter(string gameId)
        {
            GameId = string.IsNullOrEmpty(gameId) ? "unknown" : gameId;
        }

        public IEnumerable<LayerStatus> ApplyLayers(Harmony harmony, SessionFile session) { return new LayerStatus[0]; }
        public void Initialize(AdapterContext ctx) { }
        public bool IsSinglePlayer() { return true; }
        public bool IsInLobby() { return false; }
        public string LobbyManagerName() { return null; }
        public bool IsPaused() { return Time.timeScale == 0f; }
        public bool IsInSession() { return false; }
        public double? SessionTime() { return null; }
        public bool HasPlayerBody() { return false; }
        public string PlayerBodyName() { return null; }

        public bool EvaluateReadiness(out string stage, out string why)
        {
            if (Events.Frame <= 0)
            {
                stage = "boot";
                why = "waiting for first frame";
                return false;
            }
            string scene = FrameSnapshot.Current.Scene;
            stage = string.IsNullOrEmpty(scene) ? "boot" : "title";
            why = null;
            return !string.IsNullOrEmpty(scene);
        }

        public void WriteSnapshotSection(string section, JsonWriter w, bool full)
        {
            throw new ArgumentException("unknown section " + section);
        }

        public void OnFrame(long nowMs) { }
        public void OnFixedTick(long tick) { }
        public void OnSecond() { }
        public void OnLeaseExpired() { }
    }
}
