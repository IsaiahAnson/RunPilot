using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using BindingFlags = System.Reflection.BindingFlags;
using Assembly = System.Reflection.Assembly;
using System.Runtime.InteropServices;
using System.Text;
using BepInEx;
using BepInEx.Logging;
using Mono.Cecil;
using Mono.Cecil.Cil;
using RunPilot.Core;

namespace RunPilot.Guard
{
    /// <summary>The BepInEx preloader patcher that only lab profiles carry. It checks the session before any game code
    /// runs, blocks the registry writes, rewrites the Steam/save/achievement writers in RoR2.dll and
    /// Facepunch.Steamworks.dll, checks every member RunPilot binds by name, and ends the process (TerminateProcess)
    /// on any failure, so a lab profile never plays unguarded (PROTOCOL section 1).</summary>
    public static class GuardPatcher
    {
        public const string Version = "0.2.0";
        public const string MarkerTypeName = "RunPilot.Injected.RunPilotGuardMarker";

        /// <summary>BepInEx's patcher scan wants exactly a public static IEnumerable&lt;string&gt; property; it skips a
        /// field or an array-typed property without a warning, and then the guard would never run. Reads the optional
        /// guard-manifest.json beside RunPilot.Guard.dll (defaulting to Risk of Rain 2 when absent); a malformed
        /// manifest is held until Initialize so BepInEx still invokes Initialize and fails dead cleanly.</summary>
        public static IEnumerable<string> TargetDLLs
        {
            get
            {
                EnsureManifest();
                return manifest != null ? manifest.TargetDlls : Array.Empty<string>();
            }
        }

        static readonly object Sync = new object();
        static bool manifestLoaded;
        static GuardManifest manifest;
        static Exception manifestError;
        static bool initialized;
        static string runDir;
        static List<GameMember> rows;
        static readonly HashSet<string> Patched = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        static readonly List<BlockRow> Applied = new List<BlockRow>();
        static int registrySlots, localLowSlots, membersChecked;

        // The claim's fields, kept so Finish can rewrite guard.json with finished: true.
        static int claimPid;
        static DateTime claimStart;
        static string claimRunId;

        static void EnsureManifest()
        {
            lock (Sync)
            {
                if (manifestLoaded) return;
                manifestLoaded = true;
                try
                {
                    manifest = GuardManifest.LoadNextTo(typeof(GuardPatcher).Assembly.Location);
                }
                catch (Exception e)
                {
                    manifest = null;
                    manifestError = e;
                }
            }
        }

        // A missing Unity host also means a missing persistentDataPath redirect. Reject it before the
        // game loads. The original RoR2 connector has its own guarded LoadUserProfiles entry point.
        public static bool HostPresent(string game, string bepinexRoot, Func<string, bool> exists)
        {
            if (game == "ror2") return true;
            string plugins = Path.Combine(bepinexRoot, "plugins", "RunPilot");
            return exists(Path.Combine(plugins, "RunPilot.Unity.Host.dll"))
                && exists(Path.Combine(plugins, "RunPilot.Core.dll"));
        }

        public static void Initialize()
        {
            try
            {
                Marshal.PrelinkAll(typeof(Native));
                Kill.Log = Logger.CreateLogSource("RunPilot.Guard");
                string self = typeof(GuardPatcher).Assembly.Location;

                // 1. The session check.
                var gate = SessionGate.ForGuard(Environment.GetCommandLineArgs(), self, File.Exists, File.ReadAllText, DateTimeOffset.Now);
                Kill.ProfileDir = gate.ProfileDir;
                if (!gate.Ok) Kill.Now(gate.Reason);

                // 2. Claim the session; until this passes, a kill writes nothing into the run folder.
                string dir = Path.GetDirectoryName(gate.SessionPath);
                string used = Claim(dir, (int)Native.GetCurrentProcessId(), Native.ProcessStart());
                if (used != null) Kill.Now(used);
                runDir = dir;
                Kill.RunDir = dir;

                // 2b. Verify the active guard manifest matches the session's game (fail-dead if malformed or mismatched).
                EnsureManifest();
                if (manifestError != null || manifest == null)
                    Kill.Now("guard-manifest.json: " + (manifestError?.Message ?? "failed to load"));
                if (!string.Equals(manifest.Game, gate.Session.Game, StringComparison.OrdinalIgnoreCase))
                    Kill.Now("guard manifest game '" + manifest.Game + "' doesn't match session game '" + gate.Session.Game + "'");
                if (!HostPresent(manifest.Game, gate.BepInExRoot, File.Exists))
                    Kill.Now("Unity host: not armed");

                // 3. What the plugin and the hooks read.
                AppDomain.CurrentDomain.SetData("RunPilot.Nonce", gate.Session.Nonce);
                AppDomain.CurrentDomain.SetData("RunPilot.RunDir", dir);

                // 3b. Unity's window comes up in front before the plugin exists; give the foreground back from
                // here until the plugin's window keeper takes over. Never a reason to end the boot.
                try
                {
                    BootFocusThread.Start(gate.Session.ReturnFocusHwnd, manifest.Game == "ror2");
                }
                catch (Exception e)
                {
                    Kill.Log.LogWarning("RunPilot guard: boot focus keeper didn't start: " + e.GetType().Name + ": " + e.Message);
                }

                // 4. Refuse startup unless both engine and managed file checks for the declared save root install.
                registrySlots = manifest.RegistryBlock ? RegistryBlock.Install() : 0;
                if (!string.IsNullOrEmpty(manifest.LocalLowRel))
                {
                    string saves = LocalLowBlock.ResolveLocalLowPath(manifest.LocalLowRel);
                    localLowSlots = LocalLowBlock.Install(saves);
                    ManagedFileBlock.Install(saves);
                }

                // 5. A target that loads without the marker (a patcher threw, or it loaded too early) ends the boot.
                AppDomain.CurrentDomain.AssemblyLoad += OnAssemblyLoad;
                foreach (var loaded in AppDomain.CurrentDomain.GetAssemblies()) CheckLoaded(loaded);

                // 6. Every member row outside the targets, read only from the game's and BepInEx's folders.
                rows = manifest.Members.ToList();
                string extra = Path.Combine(Path.GetDirectoryName(self), "extra-members.txt");
                if (File.Exists(extra)) rows.AddRange(ParseExtraMembers(File.ReadAllText(extra)));
                CheckMembers(rows.Where(r => !IsTargetFile(r.Assembly)), new[] { Paths.ManagedPath, Paths.BepInExAssemblyDirectory });

                initialized = true;
                Kill.Log.LogInfo("RunPilot guard armed for " + manifest.Game + " run " + claimRunId + ": " + registrySlots + " registry slots, " + localLowSlots + " localLow slots, " + membersChecked + " members checked");
            }
            catch (Exception e)
            {
                Kill.Now("Initialize failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        /// <summary>Never throws: BepInEx would swallow it and load the target unpatched. Any failure ends the game.</summary>
        public static void Patch(AssemblyDefinition asm)
        {
            string file = "?";
            try
            {
                file = asm.Name.Name + ".dll";
                if (!initialized) Kill.Now("Patch ran before Initialize finished");
                if (!IsTargetFile(file)) Kill.Now("asked to patch " + file);
                CecilBlocks.Apply(asm, manifest.Blocks);
                foreach (var row in rows.Where(r => string.Equals(r.Assembly, file, StringComparison.OrdinalIgnoreCase)))
                {
                    string why = MemberCheck.Resolve(row, f => string.Equals(f, file, StringComparison.OrdinalIgnoreCase) ? asm : null);
                    if (why != null) Kill.Now("member check: " + why);
                    membersChecked++;
                }
                AddMarker(asm);
                lock (Sync)
                {
                    Patched.Add(file);
                    Applied.AddRange(manifest.Blocks.Where(r => string.Equals(r.Asm, file, StringComparison.OrdinalIgnoreCase)));
                }
                Kill.Log.LogInfo("RunPilot guard patched " + file);
            }
            catch (Exception e)
            {
                Kill.Now("patching " + file + " failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        public static void Finish()
        {
            try
            {
                if (!initialized) Kill.Now("Finish ran before Initialize finished");
                foreach (var target in TargetDLLs)
                    if (!Patched.Contains(target)) Kill.Now(target + " was never patched");

                foreach (var loaded in AppDomain.CurrentDomain.GetAssemblies())
                {
                    string name = loaded.GetName().Name;
                    if (!IsTargetName(name)) continue;
                    var marker = loaded.GetType(MarkerTypeName, false);
                    string why = MarkerMissing(name, marker != null);
                    if (why != null) Kill.Now(why);
                    // The marker must call into this loaded guard, not a second copy with none of this state.
                    long before = Hooks.PongCount;
                    object answer = marker.GetMethod("Ping", BindingFlags.Public | BindingFlags.Static)?.Invoke(null, null);
                    if (!(answer is int value) || value != Hooks.Magic || Hooks.PongCount <= before)
                        Kill.Now(name + "'s guard marker doesn't reach this guard");
                }

                AppDomain.CurrentDomain.SetData("RunPilot.GuardReport", ReportJson(registrySlots, membersChecked, Applied));
                AppDomain.CurrentDomain.SetData("RunPilot.RegCounters", RegistryBlock.CounterAddresses);
                AppDomain.CurrentDomain.SetData("RunPilot.LocalLowSlots", localLowSlots);
                AppDomain.CurrentDomain.SetData("RunPilot.LocalLowCounter", LocalLowBlock.CounterAddress);
                MarkFinished(runDir);
                Kill.Log.LogInfo("RunPilot guard finished: " + Applied.Count + " blocks in place, " + membersChecked + " members checked");
            }
            catch (Exception e)
            {
                Kill.Now("Finish failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        /// <summary>Creates runDir\guard.json with create-new. Returns null when the claim is made, or
        /// "the session was already used" when the file exists. Other IO failures throw.</summary>
        public static string Claim(string runDir, int pid, DateTime start)
        {
            string path = Path.Combine(runDir, "guard.json");
            string runId = Path.GetFileName(runDir.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar));
            byte[] bytes = Utf8(GuardJson(pid, start, runId, false));
            try
            {
                using (var fs = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    fs.Write(bytes, 0, bytes.Length);
                    fs.Flush(true);
                }
            }
            catch (IOException) when (File.Exists(path))
            {
                return "the session was already used";
            }
            claimPid = pid;
            claimStart = start;
            claimRunId = runId;
            return null;
        }

        /// <summary>Replaces runDir\guard.json with the claim's fields plus finished: true, through guard.json.tmp.
        /// The bridge or a virus scanner may be reading the old file, so that is tried again for about two seconds.</summary>
        public static void MarkFinished(string runDir)
        {
            string path = Path.Combine(runDir, "guard.json"), tmp = path + ".tmp";
            byte[] bytes = Utf8(GuardJson(claimPid, claimStart, claimRunId, true));
            using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                fs.Write(bytes, 0, bytes.Length);
                fs.Flush(true);
            }
            for (int attempt = 0; ; attempt++)
            {
                try
                {
                    File.Replace(tmp, path, null);
                    return;
                }
                catch (Exception e) when (attempt < 100 && (e is IOException || e is UnauthorizedAccessException))
                {
                    System.Threading.Thread.Sleep(20);
                }
            }
        }

        /// <summary>"&lt;name&gt; loaded without the guard's patches" for a target assembly without the marker type;
        /// null for anything else.</summary>
        public static string MarkerMissing(string asmName, bool hasMarker)
        {
            return MarkerMissing(asmName, hasMarker, TargetDLLs);
        }

        /// <summary>Pure target-list form of MarkerMissing for arbitrary guard manifests.</summary>
        public static string MarkerMissing(string asmName, bool hasMarker, IEnumerable<string> targetDlls)
        {
            string file = asmName + ".dll";
            bool isTarget = targetDlls != null && targetDlls.Any(t => string.Equals(t, file, StringComparison.OrdinalIgnoreCase));
            return isTarget && !hasMarker ? asmName + " loaded without the guard's patches" : null;
        }

        /// <summary>Adds RunPilot.Injected.RunPilotGuardMarker with static int Ping() { return Hooks.Pong(); }, once.</summary>
        public static void AddMarker(AssemblyDefinition asm)
        {
            var module = asm.MainModule;
            if (module.GetType(MarkerTypeName) != null) return;
            var type = new TypeDefinition("RunPilot.Injected", "RunPilotGuardMarker",
                TypeAttributes.Public | TypeAttributes.Abstract | TypeAttributes.Sealed | TypeAttributes.Class | TypeAttributes.BeforeFieldInit,
                module.TypeSystem.Object);
            var ping = new MethodDefinition("Ping", MethodAttributes.Public | MethodAttributes.Static | MethodAttributes.HideBySig, module.TypeSystem.Int32);
            ping.Body.Instructions.Add(Instruction.Create(OpCodes.Call, CecilBlocks.HookRef(module, "Pong")));
            ping.Body.Instructions.Add(Instruction.Create(OpCodes.Ret));
            type.Methods.Add(ping);
            module.Types.Add(type);
        }

        /// <summary>AppDomain RunPilot.GuardReport: {version, registrySlots, membersChecked, blocks:[{name, kind}]}.</summary>
        public static string ReportJson(int registrySlots, int membersChecked, IEnumerable<BlockRow> blocks)
        {
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("version"); w.Value(Version);
            w.Name("registrySlots"); w.Value((long)registrySlots);
            w.Name("membersChecked"); w.Value((long)membersChecked);
            w.Name("blocks");
            w.BeginArray();
            foreach (var b in blocks)
            {
                w.BeginObject();
                w.Name("name"); w.Value(b.Name);
                w.Name("kind"); w.Value(CecilBlocks.WireName(b.Kind));
                w.EndObject();
            }
            w.EndArray();
            w.EndObject();
            return w.ToString();
        }

        /// <summary>patchers\RunPilot\extra-members.txt (lab-only; the selftest writes it to force a miss): one row per
        /// line, kind|assembly|type|name|params, where params is a comma list of Cecil full names, * for any overload
        /// and empty for none. Blank lines and lines starting with # are skipped; anything else malformed throws.</summary>
        public static List<GameMember> ParseExtraMembers(string text)
        {
            var result = new List<GameMember>();
            string[] lines = (text ?? "").Replace("\r\n", "\n").Split('\n');
            for (int i = 0; i < lines.Length; i++)
            {
                string line = lines[i].Trim();
                if (line.Length == 0 || line[0] == '#') continue;
                string[] f = line.Split('|');
                if (f.Length != 5 || f.Take(4).Any(string.IsNullOrWhiteSpace))
                    throw new FormatException("extra-members.txt line " + (i + 1) + " isn't kind|assembly|type|name|params");
                string[] parms = f[4] == "*" ? null : f[4].Length == 0 ? new string[0] : f[4].Split(',').Select(p => p.Trim()).ToArray();
                result.Add(new GameMember(f[0].Trim(), f[1].Trim(), f[2].Trim(), f[3].Trim(), parms, "extra-members.txt"));
            }
            return result;
        }

        static void OnAssemblyLoad(object sender, AssemblyLoadEventArgs args)
        {
            try { CheckLoaded(args.LoadedAssembly); }
            catch (Exception e) { Kill.Now("checking a loaded assembly failed: " + e.GetType().Name + ": " + e.Message); }
        }

        static void CheckLoaded(Assembly loaded)
        {
            string name = loaded.GetName().Name;
            if (!IsTargetName(name)) return;
            string why = MarkerMissing(name, loaded.GetType(MarkerTypeName, false) != null);
            if (why != null) Kill.Now(why);
        }

        static void CheckMembers(IEnumerable<GameMember> members, string[] folders)
        {
            var cache = new Dictionary<string, AssemblyDefinition>(StringComparer.OrdinalIgnoreCase);
            var resolver = new DefaultAssemblyResolver();
            foreach (var d in folders.Where(d => !string.IsNullOrEmpty(d))) resolver.AddSearchDirectory(d);
            AssemblyDefinition Load(string file)
            {
                if (cache.TryGetValue(file, out var cached)) return cached;
                AssemblyDefinition found = null;
                foreach (var dir in folders.Where(d => !string.IsNullOrEmpty(d)))
                {
                    string path = Path.Combine(dir, file);
                    if (!File.Exists(path)) continue;
                    found = AssemblyDefinition.ReadAssembly(path, new ReaderParameters { AssemblyResolver = resolver, ReadWrite = false, InMemory = true });
                    break;
                }
                cache[file] = found;
                return found;
            }
            try
            {
                foreach (var row in members)
                {
                    string why = MemberCheck.Resolve(row, Load);
                    if (why != null) Kill.Now("member check: " + why);
                    membersChecked++;
                }
            }
            finally
            {
                foreach (var asm in cache.Values) asm?.Dispose();
                resolver.Dispose();
            }
        }

        static bool IsTargetFile(string file)
        {
            return TargetDLLs.Any(t => string.Equals(t, file, StringComparison.OrdinalIgnoreCase));
        }

        static bool IsTargetName(string asmName)
        {
            return IsTargetFile(asmName + ".dll");
        }

        static string GuardJson(int pid, DateTime start, string runId, bool finished)
        {
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("pid"); w.Value((long)pid);
            w.Name("processStart"); w.Value(new DateTimeOffset(start).ToString("yyyy-MM-dd'T'HH:mm:ss.fffzzz", CultureInfo.InvariantCulture));
            w.Name("guard"); w.Value(Version);
            w.Name("runId"); w.Value(runId);
            if (finished) { w.Name("finished"); w.Value(true); }
            w.EndObject();
            return w.ToString();
        }

        static byte[] Utf8(string s)
        {
            return new UTF8Encoding(false).GetBytes(s);
        }
    }
}
