using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using HarmonyLib;
using Photon.Pun;
using RunPilot.Adapter;
using RunPilot.Core;
using RunPilot.Input;
using UnityEngine;

[assembly: RunPilotAdapter("repo", typeof(RunPilot.Adapter.REPO.RepoAdapter))]

namespace RunPilot.Adapter.REPO
{
    /// <summary>Tier 2 RunPilot adapter for R.E.P.O. (Unity Mono + BepInEx 5 + Facepunch.Steamworks v2 +
    /// Photon PUN + Easy Save 3). Loaded automatically by RunPilot.Unity.Host when session.game == "repo".</summary>
    public sealed class RepoAdapter : IGameAdapter
    {
        static readonly string[] Caps = { "session.control", "setup", "hud.hide", "fade.read", "input.repo" };
        static readonly string[] Sections = { "session", "player", "extractions" };

        static readonly FieldInfo HealthVal = typeof(PlayerHealth).GetField("health", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        static readonly FieldInfo HealthMax = typeof(PlayerHealth).GetField("maxHealth", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        static readonly FieldInfo HealthGod = typeof(PlayerHealth).GetField("godMode", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        static readonly FieldInfo AvatarDead = typeof(PlayerAvatar).GetField("deadSet", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        static readonly FieldInfo EpState = typeof(ExtractionPoint).GetField("currentState", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        static readonly FieldInfo RoundExtractions = typeof(RoundDirector).GetField("extractionPointList", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);

        readonly RepoInput input = new RepoInput(new LegacyInputBackend());
        readonly RepoHudHider hud = new RepoHudHider();
        readonly RepoFadeReader fade = new RepoFadeReader();
        readonly RepoPeekAdapter peek = new RepoPeekAdapter();

        public string GameId { get { return "repo"; } }
        public string Version { get { return "0.1.0"; } }
        public int Tier { get { return 2; } }
        public string SaveMode { get { return "persist-redirect"; } }
        public IReadOnlyList<string> Capabilities { get { return Caps; } }
        public IReadOnlyList<string> ExtraSnapshotSections { get { return Sections; } }

        public IHudHider HudHider { get { return hud; } }
        public IFadeReader FadeReader { get { return fade; } }
        public IPeekAdapter PeekAdapter { get { return peek; } }
        public IInputBackend InputBackend { get { return input; } }

        public IEnumerable<LayerStatus> ApplyLayers(Harmony harmony, SessionFile session)
        {
            return RepoHooks.ApplySafetyLayers(harmony, session);
        }

        public void Initialize(AdapterContext ctx)
        {
            RepoHooks.InstallEventAndSessionHooks(ctx.Harmony);
            RepoCommands.Register();
        }

        /// <summary>False in a Photon room or lobby, or in the game's multiplayer mode. A state that can't be read
        /// counts as networked (fails closed). Before GameManager exists nothing of the game's is networked.</summary>
        public bool IsSinglePlayer()
        {
            try
            {
                if (PhotonNetwork.InRoom || PhotonNetwork.InLobby) return false;
                return GameManager.instance == null || !SemiFunc.IsMultiplayer();
            }
            catch (Exception) { return false; }
        }

        /// <summary>True on the multiplayer lobby menu or in a Photon lobby (the server list). RunIsLobby is not a
        /// lobby: it is the truck between levels, which single player visits too. A state that can't be read counts
        /// as a lobby (fails closed); before RunManager exists there is no level yet.</summary>
        public bool IsInLobby()
        {
            try
            {
                if (PhotonNetwork.InLobby) return true;
                return RunManager.instance != null && SemiFunc.RunIsLobbyMenu();
            }
            catch (Exception) { return true; }
        }

        public string LobbyManagerName()
        {
            try { return PhotonNetwork.InRoom ? "photon" : null; }
            catch (Exception) { return null; }
        }

        public bool IsPaused()
        {
            return Time.timeScale == 0f;
        }

        public bool IsInSession()
        {
            try
            {
                if (RunManager.instance == null || SemiFunc.IsMainMenu() || SemiFunc.IsSplashScreen()) return false;
                return SemiFunc.RunIsLevel() || SemiFunc.RunIsShop() || SemiFunc.RunIsArena() || SemiFunc.RunIsTutorial();
            }
            catch (Exception)
            {
                return false;
            }
        }

        public double? SessionTime()
        {
            try
            {
                if (!IsInSession() || NetworkManager.instance == null) return null;
                return Math.Round((double)NetworkManager.instance.gameTime, 2);
            }
            catch (Exception)
            {
                return null;
            }
        }

        public bool HasPlayerBody()
        {
            return PlayerController.instance != null && PlayerAvatar.instance != null;
        }

        public string PlayerBodyName()
        {
            return PlayerAvatar.instance != null ? "Semibot" : null;
        }

        public bool EvaluateReadiness(out string stage, out string why)
        {
            var rm = RunManager.instance;
            if (rm == null)
            {
                stage = "boot";
                why = "waiting for RunManager";
                return false;
            }
            if (SemiFunc.IsSplashScreen())
            {
                try { SemiFunc.SplashScreenSkip(true); } catch (Exception) { }
                stage = "boot";
                why = "splash screen";
                return false;
            }
            if (SemiFunc.IsMainMenu())
            {
                stage = "title";
                bool done = SemiFunc.LevelGenDone() && RepoHooks.LastLoadedLevel == rm.levelMainMenu;
                why = done ? null : "main menu loading";
                return done;
            }
            if (IsInLobby())
            {
                stage = "lobby";
                why = null;
                return true;
            }
            if (IsInSession())
            {
                stage = "run";
                bool done = SemiFunc.LevelGenDone()
                    && (GameDirector.instance == null || GameDirector.instance.currentState == GameDirector.gameState.Main);
                why = done ? null : "level generating";
                return done;
            }
            stage = "boot";
            why = "loading";
            return false;
        }

        public void WriteSnapshotSection(string section, JsonWriter w, bool full)
        {
            switch (section)
            {
                case "session": WriteSession(w); break;
                case "player": WritePlayer(w); break;
                case "extractions": WriteExtractions(w); break;
                default: throw new ArgumentException("unknown section " + section);
            }
        }

        static void WriteSession(JsonWriter w)
        {
            var rm = RunManager.instance;
            if (rm == null) { w.Null(); return; }
            var cur = rm.levelCurrent;
            var gd = GameDirector.instance;
            w.BeginObject();
            w.Name("level"); w.Value(cur != null ? (string.IsNullOrEmpty(cur.NarrativeName) ? cur.name : cur.NarrativeName) : "");
            w.Name("levelsCompleted"); w.Value((long)rm.levelsCompleted);
            w.Name("gameState"); w.Value(gd != null ? gd.currentState.ToString() : "none");
            w.Name("levelGenDone"); w.Value(SemiFunc.LevelGenDone());
            w.Name("isShop"); w.Value(SemiFunc.RunIsShop());
            w.Name("isArena"); w.Value(SemiFunc.RunIsArena());
            w.Name("seed"); w.Value((long)(gd != null ? gd.Seed : 0));
            w.Name("currency"); w.Value((long)SafeInt(() => SemiFunc.StatGetRunCurrency()));
            w.Name("totalHaul"); w.Value((long)SafeInt(() => SemiFunc.StatGetRunTotalHaul()));
            w.EndObject();
        }

        static void WritePlayer(JsonWriter w)
        {
            var pc = PlayerController.instance;
            var av = PlayerAvatar.instance;
            if (pc == null || av == null) { w.Null(); return; }
            var pos = pc.transform.position;
            var vel = pc.Velocity;
            var ph = av.playerHealth;
            int hp = ph != null && HealthVal != null ? (int)HealthVal.GetValue(ph) : 0;
            int maxHp = ph != null && HealthMax != null ? (int)HealthMax.GetValue(ph) : 0;
            bool god = ph != null && HealthGod != null && (bool)HealthGod.GetValue(ph);
            bool dead = AvatarDead != null && (bool)AvatarDead.GetValue(av);

            w.BeginObject();
            w.Name("pos"); Vec3(w, pos);
            w.Name("velocity"); Vec3(w, vel);
            w.Name("hp"); w.Value((long)hp);
            w.Name("maxHp"); w.Value((long)maxHp);
            w.Name("stamina"); w.Value(Math.Round(pc.EnergyCurrent, 1));
            w.Name("staminaMax"); w.Value(Math.Round(pc.EnergyStart, 1));
            w.Name("alive"); w.Value(!dead);
            w.Name("godMode"); w.Value(god);
            w.Name("crouching"); w.Value(pc.Crouching);
            w.Name("sprinting"); w.Value(pc.sprinting);
            w.Name("grabbing"); w.Value(pc.physGrabActive);
            w.EndObject();
        }

        static void WriteExtractions(JsonWriter w)
        {
            var rd = RoundDirector.instance;
            var list = rd != null && RoundExtractions != null
                ? RoundExtractions.GetValue(rd) as List<GameObject>
                : null;
            w.BeginArray();
            if (list != null)
            {
                foreach (var go in list)
                {
                    if (go == null) continue;
                    var ep = go.GetComponent<ExtractionPoint>();
                    if (ep == null) continue;
                    var state = EpState != null ? EpState.GetValue(ep)?.ToString() : "Unknown";
                    w.BeginObject();
                    w.Name("state"); w.Value(state ?? "Unknown");
                    w.Name("haulGoal"); w.Value((long)ep.haulGoal);
                    w.Name("isLocked"); w.Value(ep.isLocked);
                    w.Name("pos"); Vec3(w, ep.transform.position);
                    w.EndObject();
                }
            }
            w.EndArray();
        }

        static void Vec3(JsonWriter w, Vector3 v)
        {
            w.BeginArray();
            w.Value(Math.Round(v.x, 2));
            w.Value(Math.Round(v.y, 2));
            w.Value(Math.Round(v.z, 2));
            w.EndArray();
        }

        static int SafeInt(Func<int> fn)
        {
            try { return fn(); }
            catch (Exception) { return 0; }
        }

        public void OnFrame(long nowMs) { }
        public void OnFixedTick(long tick) { }
        public void OnSecond() { }
        public void OnLeaseExpired() { }

        sealed class RepoHudHider : IHudHider
        {
            public void SetHudHidden(bool hidden)
            {
                var h = HUD.instance;
                if (h == null) return;
                if (hidden) h.Hide();
                else h.Show();
            }
        }

        sealed class RepoFadeReader : IFadeReader
        {
            public double? GetFadeAmount()
            {
                float a = 0f;
                var loading = LoadingUI.instance;
                if (loading != null && loading.fadeImage != null && loading.fadeImage.gameObject.activeInHierarchy)
                    a = Math.Max(a, loading.fadeImage.color.a);
                var overlay = FadeOverlay.Instance;
                if (overlay != null && overlay.Image != null && overlay.Image.gameObject.activeInHierarchy)
                    a = Math.Max(a, overlay.Image.color.a);
                return (double)a;
            }
        }

        sealed class RepoPeekAdapter : IPeekAdapter
        {
            public bool TryResolveTarget(string of, out GameObject[] objects, out bool singleRow, out string whyMissing)
            {
                objects = null;
                singleRow = true;
                whyMissing = null;
                if (string.Equals(of, "player", StringComparison.OrdinalIgnoreCase))
                {
                    var pc = PlayerController.instance;
                    var av = PlayerAvatar.instance;
                    var go = pc != null ? pc.gameObject : av?.gameObject;
                    objects = go != null ? new[] { go } : new GameObject[0];
                    whyMissing = "there is no local player";
                    return true;
                }
                if (string.Equals(of, "extractions", StringComparison.OrdinalIgnoreCase))
                {
                    singleRow = false;
                    var rd = RoundDirector.instance;
                    var list = rd != null && RoundExtractions != null ? RoundExtractions.GetValue(rd) as List<GameObject> : null;
                    objects = list != null ? list.Where(x => x != null).ToArray() : new GameObject[0];
                    return true;
                }
                return false;
            }

            public string ComponentKey(object component)
            {
                return null;
            }
        }
    }
}
