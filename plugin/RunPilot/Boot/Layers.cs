using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using BepInEx;
using BepInEx.Bootstrap;
using HarmonyLib;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>A layer that can't be applied; its message is the layer's detail in hello.</summary>
    public sealed class LayerFailed : Exception
    {
        public LayerFailed(string message) : base(message) { }
    }

    /// <summary>Binds GameMembers rows to reflection members, strictly: the type comes from the row's own
    /// assembly and a method's parameter types must match the row's Params exactly.</summary>
    internal static class Bind
    {
        const BindingFlags All = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly;

        public static Type TypeOf(GameMember row)
        {
            string asmName = Path.GetFileNameWithoutExtension(row.Assembly);
            var asm = AppDomain.CurrentDomain.GetAssemblies().FirstOrDefault(a => a.GetName().Name == asmName);
            if (asm == null) throw new LayerFailed(row.Assembly + " isn't loaded");
            var type = asm.GetType(row.Type.Replace('/', '+'), false);
            if (type == null) throw new LayerFailed("no type " + row.Type + " in " + row.Assembly);
            return type;
        }

        public static MethodBase Method(GameMember row)
        {
            var type = TypeOf(row);
            MethodBase m = row.Name == ".ctor"
                ? (MethodBase)Signatures.Pick(type.GetConstructors(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance), row.Params)
                : Signatures.Pick(type.GetMethods(All).Where(c => c.Name == row.Name), row.Params);
            if (m == null) throw new LayerFailed("no method " + row.Type + "." + row.Name + "(" + string.Join(", ", row.Params) + ")");
            return m;
        }

        public static FieldInfo Field(GameMember row)
        {
            var f = TypeOf(row).GetField(row.Name, All);
            if (f == null) throw new LayerFailed("no field " + row.Type + "." + row.Name);
            return f;
        }

        public static PropertyInfo Property(GameMember row)
        {
            var p = TypeOf(row).GetProperty(row.Name, All);
            if (p == null) throw new LayerFailed("no property " + row.Type + "." + row.Name);
            return p;
        }

        public static EventInfo Event(GameMember row)
        {
            var e = TypeOf(row).GetEvent(row.Name, All);
            if (e == null) throw new LayerFailed("no event " + row.Type + "." + row.Name);
            return e;
        }

        /// <summary>A compiled reader of a static field, a static property or a static method without parameters:
        /// no reflection and no allocation per call, except that a value read as object is boxed.</summary>
        public static Func<T> Static<T>(GameMember row)
        {
            var dm = new DynamicMethod("rp_read_" + row.Name, typeof(T), Type.EmptyTypes, typeof(Bind).Module, true);
            var il = dm.GetILGenerator();
            Convert(il, EmitRead(il, row, true), typeof(T), row);
            il.Emit(OpCodes.Ret);
            return (Func<T>)dm.CreateDelegate(typeof(Func<T>));
        }

        /// <summary>The same for an instance field, property or method without parameters, called virtually, so an
        /// abstract property (LobbyManager.isInLobby) reads the override. The argument is cast to the declaring type.</summary>
        public static Func<TIn, T> Instance<TIn, T>(GameMember row)
        {
            var dm = new DynamicMethod("rp_read_" + row.Name, typeof(T), new[] { typeof(TIn) }, typeof(Bind).Module, true);
            var il = dm.GetILGenerator();
            il.Emit(OpCodes.Ldarg_0);
            var declaring = TypeOf(row);
            if (!declaring.IsAssignableFrom(typeof(TIn))) il.Emit(OpCodes.Castclass, declaring);
            Convert(il, EmitRead(il, row, false), typeof(T), row);
            il.Emit(OpCodes.Ret);
            return (Func<TIn, T>)dm.CreateDelegate(typeof(Func<TIn, T>));
        }

        /// <summary>A delegate over a method row, open over its instance for an instance method.</summary>
        public static TDelegate Call<TDelegate>(GameMember row) where TDelegate : Delegate
        {
            if (row.Kind != "method") throw new LayerFailed(row.Type + "." + row.Name + " isn't a method row");
            var m = Method(row) as MethodInfo ?? throw new LayerFailed(row.Type + "." + row.Name + " is a constructor");
            return (TDelegate)Delegate.CreateDelegate(typeof(TDelegate), m);
        }

        static Type EmitRead(ILGenerator il, GameMember row, bool wantStatic)
        {
            switch (row.Kind)
            {
                case "field":
                    var f = Field(row);
                    Expect(f.IsStatic, wantStatic, row);
                    il.Emit(f.IsStatic ? OpCodes.Ldsfld : OpCodes.Ldfld, f);
                    return f.FieldType;
                case "property":
                    var g = Property(row).GetGetMethod(true) ?? throw new LayerFailed("no getter " + row.Type + "." + row.Name);
                    Expect(g.IsStatic, wantStatic, row);
                    il.Emit(g.IsStatic ? OpCodes.Call : OpCodes.Callvirt, g);
                    return g.ReturnType;
                case "method":
                    var m = Method(row) as MethodInfo;
                    if (m == null || m.GetParameters().Length != 0) throw new LayerFailed(row.Type + "." + row.Name + " isn't a method without parameters");
                    Expect(m.IsStatic, wantStatic, row);
                    il.Emit(m.IsStatic ? OpCodes.Call : OpCodes.Callvirt, m);
                    return m.ReturnType;
                default:
                    throw new LayerFailed("can't read a " + row.Kind + " row (" + row.Type + "." + row.Name + ")");
            }
        }

        static void Expect(bool isStatic, bool wantStatic, GameMember row)
        {
            if (isStatic != wantStatic) throw new LayerFailed(row.Type + "." + row.Name + (isStatic ? " is static" : " isn't static"));
        }

        static void Convert(ILGenerator il, Type from, Type to, GameMember row)
        {
            if (from == to) return;
            if (from.IsValueType && to == typeof(object))
            {
                il.Emit(OpCodes.Box, from);
                return;
            }
            if (!from.IsValueType && !to.IsValueType && to.IsAssignableFrom(from)) return;
            throw new LayerFailed(row.Type + "." + row.Name + " is " + from.FullName + ", not " + to.FullName);
        }
    }

    /// <summary>harness.guard_blocked's firstPlugin: the plugin nearest the top of the stack.</summary>
    internal static class Blame
    {
        static readonly object gate = new object();
        static Dictionary<string, string> guidByLocation;
        static int seen = -1;

        public static string FirstPlugin()
        {
            try
            {
                var frames = new StackTrace(2, false).GetFrames();
                if (frames == null) return null;
                var names = new List<string>();
                var locations = new Dictionary<string, string>();
                foreach (var frame in frames)
                {
                    var type = frame.GetMethod()?.DeclaringType;
                    if (type == null) continue;
                    string name = type.FullName ?? type.Name;
                    names.Add(name);
                    if (!locations.ContainsKey(name)) locations[name] = Location(type.Assembly);
                }
                var map = GuidByLocation();
                return Attribution.Pick(names, n => locations.TryGetValue(n, out var loc) && loc != null && map.TryGetValue(loc, out var guid) ? guid : null);
            }
            catch (Exception)
            {
                return null;
            }
        }

        /// <summary>Plugin DLL path → GUID, from Chainloader.PluginInfos (rebuilt when more plugins load). Keyed
        /// by path, because a plugin's Instance is still null while its own Awake runs.</summary>
        internal static Dictionary<string, string> GuidByLocation()
        {
            var infos = Chainloader.PluginInfos;
            lock (gate)
            {
                if (guidByLocation != null && seen == infos.Count) return guidByLocation;
                var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                foreach (var info in infos.Values.ToArray())
                    if (!string.IsNullOrEmpty(info.Location) && !map.ContainsKey(info.Location)) map[info.Location] = info.Metadata.GUID;
                guidByLocation = map;
                seen = infos.Count;
                return map;
            }
        }

        internal static string Location(Assembly a)
        {
            try { return a.IsDynamic ? null : a.Location; }
            catch (Exception) { return null; }
        }
    }

    /// <summary>The arming layers (design §9.3). Each is applied in its own try/catch and records its status;
    /// Arming ends the game if any failed. RoR2 is reached only through the GameMembers rows, so a missing member
    /// fails its layer instead of the plugin's Awake.</summary>
    public static class Layers
    {
        static Harmony harmony;
        static SessionFile session;

        public static List<LayerStatus> Apply(Harmony h, SessionFile s)
        {
            harmony = h;
            session = s;
            var list = new List<LayerStatus>();
            Run(list, "cloud_redirect", CloudRedirect);
            Run(list, "pins", Pins);
            Run(list, "prefs_block", PrefsBlock);
            Run(list, "bad_file_report", BadFileReport);
            Run(list, "persist_redirect", PersistRedirect);
            Run(list, "lobby_block", LobbyBlock);
            Run(list, "console_filter", () => ConsoleFilter.Apply(h, s));
            Run(list, "cursor", CursorLayer);
            return list;
        }

        static void Run(List<LayerStatus> list, string name, Func<string> apply)
        {
            try
            {
                list.Add(new LayerStatus(name, "ok", apply()));
            }
            catch (LayerFailed e)
            {
                list.Add(new LayerStatus(name, "failed", e.Message));
            }
            catch (Exception e)
            {
                list.Add(new LayerStatus(name, "failed", e.GetType().Name + ": " + e.Message));
            }
        }

        static HarmonyMethod First(string method)
        {
            return new HarmonyMethod(typeof(Layers), method) { priority = Priority.First };
        }

        internal static void GuardBlocked(string what, string key, string firstPlugin)
        {
            Events.Emit("harness.guard_blocked", w =>
            {
                w.Name("what"); w.Value(what);
                if (key != null) { w.Name("key"); w.Value(key); }
                w.Name("firstPlugin");
                if (firstPlugin == null) w.Null(); else w.Value(firstPlugin);
            });
        }

        // ---- cloud_redirect ---------------------------------------------------------------------------------

        static PropertyInfo steamClient, buildId;
        static FieldInfo cloudStorage;

        static string CloudRedirect()
        {
            var ctor = Bind.Method(PluginRows.SteamClientCtor);
            steamClient = Bind.Property(PluginRows.SteamClient);
            buildId = Bind.Property(PluginRows.SteamBuildId);
            cloudStorage = Bind.Field(GameMembers.CloudStorage);
            if (Bind.Property(PluginRows.SteamClientInstance).GetValue(null) != null)
                throw new LayerFailed("the Steam client was created before RunPilot loaded");
            harmony.Patch(ctor, postfix: new HarmonyMethod(typeof(Layers), nameof(CloudPostfix)));
            harmony.Patch(Bind.Method(GameMembers.LoadUserProfiles), prefix: First(nameof(LoadUserProfilesPrefix)));
            return "cloud storage is the run's cloud folder";
        }

        /// <summary>Runs on every return of SteamworksClientManager's constructor, the early ones after a failed
        /// Steam init included, so the lab file system is installed either way.</summary>
        static void CloudPostfix(object __instance)
        {
            try
            {
                object fs = MakeLabFileSystem(session.CloudDir);
                cloudStorage.SetValue(null, fs);
                AppDomain.CurrentDomain.SetData("RunPilot.LabFs", fs);
                object client = steamClient.GetValue(__instance);
                RunPilotState.SteamInitFailed = client == null;
                if (client != null) RunPilotState.BuildId = Convert.ToInt64(buildId.GetValue(client));
            }
            catch (Exception)
            {
                LabExit.Now("arming:cloud_redirect", 1);
            }
        }

        // Kept apart so a Zio mismatch throws inside CloudPostfix's try, not while the postfix is compiled.
        static object MakeLabFileSystem(string cloudDir)
        {
            var pfs = new Zio.FileSystems.PhysicalFileSystem();
            return new Zio.FileSystems.SubFileSystem(pfs, pfs.ConvertPathFromInternal(cloudDir), true);
        }

        static void LoadUserProfilesPrefix()
        {
            object lab = AppDomain.CurrentDomain.GetData("RunPilot.LabFs");
            if (lab == null || !ReferenceEquals(cloudStorage.GetValue(null), lab)) LabExit.Now("arming:cloud_redirect", 1);
        }

        // ---- pins -------------------------------------------------------------------------------------------

        static string resolution;
        static MethodInfo introFinish;
        static object intro;
        static readonly TitleOnce title = new TitleOnce();
        static Func<bool> logbookBuilt;
        static bool lateStepsDone;

        /// <summary>The intro cutscene's scene, as RoR2Application asks for it.</summary>
        const string IntroScene = "330d792ae1727574e969e68ce8e966d2";

        static string Pins()
        {
            resolution = session.Width + "x" + session.Height + "x60";
            harmony.Patch(Bind.Method(PluginRows.PinProfileMain), prefix: First(nameof(PinProfileMain)));
            harmony.Patch(Bind.Method(PluginRows.PinWindowMode), prefix: First(nameof(PinWindowMode)));
            harmony.Patch(Bind.Method(PluginRows.PinResolution), prefix: First(nameof(PinResolution)));
            harmony.Patch(Bind.Method(PluginRows.PinFpsMax), prefix: First(nameof(PinFpsMax)));
            harmony.Patch(Bind.Method(PluginRows.PinVSync), prefix: First(nameof(PinVSync)));
            // The game sets VSync only when the config has a line for it, so Unity's own default has to go too.
            QualitySettings.vSyncCount = 0;
            Bind.Field(PluginRows.ConVarName);
            harmony.Patch(Bind.Method(PluginRows.PinVolume), prefix: First(nameof(PinVolume)));
            harmony.Patch(Bind.Method(PluginRows.PinAudioFocused), prefix: First(nameof(PinAudioFocused)));

            harmony.Patch(Bind.Method(PluginRows.SplashStart), prefix: First(nameof(HoldSplash)));
            harmony.Patch(Bind.Method(PluginRows.SplashFinish), prefix: First(nameof(HoldSplash)));
            harmony.Patch(Bind.Method(PluginRows.StartLoadScene), prefix: First(nameof(SkipIntroLoad)));
            introFinish = (MethodInfo)Bind.Method(PluginRows.IntroFinish);
            harmony.Patch(Bind.Method(PluginRows.IntroStart), postfix: new HarmonyMethod(typeof(Layers), nameof(IntroStarted)));
            harmony.Patch(Bind.Method(PluginRows.StartupSteps), prefix: First(nameof(LateStepsFaster)),
                postfix: new HarmonyMethod(typeof(Layers), nameof(LateStepsWatched)));
            logbookBuilt = Bind.Static<bool>(PluginRows.LogbookBuilt);

            var pins = RunPilotState.Pins;
            lock (pins)
            {
                pins["user_profile_main"] = session.TestProfileGuid;
                pins["volume_master"] = "0";
                pins["audio_focused_only"] = "1";
                pins["window_mode"] = "Window";
                pins["resolution"] = resolution;
                pins["fps_max"] = "60";
                pins["vsync_count"] = "0";
            }
            return "7 ConVars pinned; no intro, and one title, after loading";
        }

        static void PinProfileMain(ref string newValue) { newValue = session.TestProfileGuid; }

        static void PinWindowMode(ref string newValue) { newValue = "Window"; }

        static void PinResolution(ref string newValue) { newValue = resolution; }

        static void PinFpsMax(ref string newValue) { newValue = "60"; }

        /// <summary>With VSync on, Unity ignores fps_max and follows the screen.</summary>
        static void PinVSync(ref string newValue) { newValue = "0"; }

        static void PinVolume(RoR2.ConVar.BaseConVar __instance, ref string newValue)
        {
            if (__instance.name == "volume_master") newValue = "0";
        }

        static void PinAudioFocused(ref string newValue) { newValue = "1"; }

        /// <summary>The splash stays up until LoadTitle: its own clock (and splash_skip) would leave it for the intro
        /// or for a title with nobody signed in, while the game still loads behind it.</summary>
        static bool HoldSplash() { return false; }

        /// <summary>A skipped load answers the default handle, which counts as done, so the start-up goes on.</summary>
        static bool SkipIntroLoad(string __0) { return __0 != IntroScene; }

        static void IntroStarted(object __instance) { intro = __instance; }

        /// <summary>The steps after loading run one a frame; the game runs the earlier ones five a frame.</summary>
        static void LateStepsFaster(RoR2.GameInitPhase __0, ref int __1)
        {
            if (__0 == RoR2.GameInitPhase.PostProgressBar && __1 < 5) __1 = 5;
        }

        static void LateStepsWatched(RoR2.GameInitPhase __0, ref IEnumerator __result)
        {
            if (__0 == RoR2.GameInitPhase.PostProgressBar) __result = ThenDone(__result);
        }

        static IEnumerator ThenDone(IEnumerator steps)
        {
            try
            {
                while (steps.MoveNext()) yield return steps.Current;
            }
            finally
            {
                lateStepsDone = true;
            }
        }

        /// <summary>True once the game has nothing left to start up, or has had its time for it.</summary>
        internal static bool StartupSettled { get { return title.Settled; } }

        /// <summary>Called every frame by the pump: goes to the title once the game is ready for a run, as the end of
        /// the intro would. An intro that came up after all (a game update can move its scene) is ended instead.</summary>
        internal static void LoadTitle()
        {
            if (title.Settled) return;
            bool loaded = GameReads.LoadFinished();
            bool logbook = loaded && logbookBuilt();
            bool go = title.Frame(Clock.Ms / 1000.0, loaded, lateStepsDone && logbook, GameReads.MainMenuInitialized());
            if (title.GaveUp)
                Events.Emit("harness.startup_unfinished", w =>
                {
                    w.Name("steps"); w.Value(lateStepsDone);
                    w.Name("logbook"); w.Value(logbook);
                    w.Name("waitedS"); w.Value(TitleOnce.LateLimitS);
                });
            if (!go) return;
            if (Readiness.Alive(intro)) introFinish.Invoke(intro, null);
            else ToTitle();
        }

        static void ToTitle() { RoR2.Console.instance.SubmitCmd(null, "set_scene title"); }

        // ---- prefs_block ------------------------------------------------------------------------------------

        static string PrefsBlock()
        {
            harmony.Patch(Bind.Method(PluginRows.PrefsSetInt), prefix: First(nameof(SkipSetInt)));
            harmony.Patch(Bind.Method(PluginRows.PrefsSetFloat), prefix: First(nameof(SkipSetFloat)));
            harmony.Patch(Bind.Method(PluginRows.PrefsSetString), prefix: First(nameof(SkipSetString)));
            return "SetInt, SetFloat and SetString skipped; Save, DeleteKey and DeleteAll have no managed body, so the guard's registry slots cover their writes";
        }

        static bool SkipSetInt(string key) { GuardBlocked("PlayerPrefs.SetInt", key ?? "", Blame.FirstPlugin()); return false; }

        static bool SkipSetFloat(string key) { GuardBlocked("PlayerPrefs.SetFloat", key ?? "", Blame.FirstPlugin()); return false; }

        static bool SkipSetString(string key) { GuardBlocked("PlayerPrefs.SetString", key ?? "", Blame.FirstPlugin()); return false; }

        // ---- bad_file_report --------------------------------------------------------------------------------

        static FieldInfo badFileResults, badFileName;

        static string BadFileReport()
        {
            badFileResults = Bind.Field(PluginRows.BadFileResults);
            badFileName = Bind.Field(PluginRows.BadFileName);
            harmony.Patch(Bind.Method(PluginRows.BadFileOutput), prefix: First(nameof(SkipBadFileOutput)));
            return "OutputBadFileResults skipped";
        }

        static bool SkipBadFileOutput(object __instance)
        {
            if (badFileResults.GetValue(__instance) is IList results && results.Count > 0)
            {
                var files = new List<string>();
                foreach (var r in results) files.Add(badFileName.GetValue(r) as string ?? "");
                Events.Emit("harness.guard_blocked", w =>
                {
                    w.Name("what"); w.Value("OutputBadFileResults");
                    w.Name("files");
                    w.BeginArray();
                    foreach (var f in files) w.Value(f);
                    w.EndArray();
                });
            }
            return false;
        }

        // ---- persist_redirect -------------------------------------------------------------------------------

        static string persistDir;

        static string PersistRedirect()
        {
            persistDir = session.PersistDir;
            var writers = OutsideWriters.StillOn(Paths.BepInExRootPath);

            // Backstop for Task 10's load-order model: a writer that already loaded may have cached the real path.
            foreach (var writer in writers)
                foreach (var guid in writer.Guids)
                    if (Chainloader.PluginInfos.ContainsKey(guid))
                        throw new LayerFailed(guid + " (" + writer.Package + ") loaded before RunPilot and may have cached the real persistent path");

            string notApplied = null;
            try
            {
                // A prefix, never a postfix: HarmonyX patches this icall through a NativeDetour whose
                // call-original trampoline isn't thread-safe.
                harmony.Patch(Bind.Method(PluginRows.PersistentDataPath), prefix: First(nameof(PersistPrefix)));
                if (Application.persistentDataPath != persistDir) notApplied = "persistentDataPath still answers another folder";
            }
            catch (Exception e)
            {
                notApplied = e.GetType().Name + ": " + e.Message;
            }
            if (notApplied == null) return "persistentDataPath answers the run's persist folder";
            if (writers.Count > 0) throw new LayerFailed("not applied (" + notApplied + ") while " + writers[0].Package + " is on");
            return "not applied; no outside writer is on";
        }

        static bool PersistPrefix(ref string __result)
        {
            __result = persistDir;
            return false;
        }

        // ---- lobby_block ------------------------------------------------------------------------------------

        static string LobbyBlock()
        {
            foreach (var row in PluginRows.LobbyBlock)
                harmony.Patch(Bind.Method(row), prefix: First(nameof(SkipLobby)));
            return PluginRows.LobbyBlock.Length + " lobby and invite members skipped";
        }

        static bool SkipLobby(MethodBase __originalMethod)
        {
            string what = (__originalMethod?.DeclaringType?.Name ?? "?") + "." + (__originalMethod?.Name ?? "?");
            GuardBlocked(what, null, Blame.FirstPlugin());
            return false;
        }

        // ---- cursor -----------------------------------------------------------------------------------------

        static MethodInfo setLockState, shim;
        static int replaced;

        static string CursorLayer()
        {
            setLockState = (MethodInfo)Bind.Method(PluginRows.CursorSetLock);
            shim = typeof(CursorShim).GetMethod(nameof(CursorShim.SetLockState), BindingFlags.Public | BindingFlags.Static);
            foreach (var row in new[] { PluginRows.CursorEventSystem, PluginRows.CursorApplication })
            {
                replaced = 0;
                harmony.Patch(Bind.Method(row), transpiler: new HarmonyMethod(typeof(Layers), nameof(CursorTranspiler)));
                if (replaced != 1)
                    throw new LayerFailed(row.Type + "." + row.Name + ": " + replaced + " lockState writes replaced, expected 1");
            }
            RunPilotState.Window.CursorWritersPatched = 2;
            return "2 lockState writers go through CursorShim";
        }

        static IEnumerable<CodeInstruction> CursorTranspiler(IEnumerable<CodeInstruction> instructions)
        {
            var list = instructions.ToList();
            foreach (var ins in list)
            {
                if (ins.Calls(setLockState))
                {
                    ins.operand = shim;
                    replaced++;
                }
            }
            return list;
        }
    }

    /// <summary>runpilot.profile.json's outsideWriters (Task 10's shape: {package, guids, why, before}) whose
    /// package still has a live DLL in the profile.</summary>
    internal static class OutsideWriters
    {
        public sealed class Writer
        {
            public string Package, Why;
            public List<string> Guids = new List<string>();
        }

        static readonly string[] Roots = { "plugins", "patchers", "monomod", "core" };

        public static List<Writer> StillOn(string bepinexRoot)
        {
            string profileDir = Path.GetDirectoryName(bepinexRoot.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
            var marker = Json.Parse(File.ReadAllText(Path.Combine(profileDir, "runpilot.profile.json"))) as JsonObject;
            if (marker == null) throw new LayerFailed("runpilot.profile.json isn't a JSON object");
            var on = new List<Writer>();
            var entries = marker.Arr("outsideWriters");
            if (entries == null) return on;
            foreach (var entry in entries.OfType<JsonObject>())
            {
                var writer = new Writer { Package = entry.Str("package"), Why = entry.Str("why") };
                if (string.IsNullOrEmpty(writer.Package)) throw new LayerFailed("an outsideWriters entry has no package");
                var guids = entry.Arr("guids");
                if (guids != null)
                    foreach (var g in guids.OfType<JsonString>()) writer.Guids.Add(g.Value);
                if (HasLiveDll(bepinexRoot, writer.Package)) on.Add(writer);
            }
            return on;
        }

        /// <summary>True when any *.dll (not *.dll.old, the toggled-off name) sits under the package's folder in
        /// plugins, patchers, monomod or core.</summary>
        static bool HasLiveDll(string bepinexRoot, string package)
        {
            foreach (var root in Roots)
            {
                string dir = Path.Combine(bepinexRoot, root, package);
                if (!Directory.Exists(dir)) continue;
                foreach (var file in Directory.EnumerateFiles(dir, "*", SearchOption.AllDirectories))
                    if (file.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)) return true;
            }
            return false;
        }
    }
}
