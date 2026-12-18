extern alias guard;

using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using Mono.Cecil;
using Mono.Cecil.Cil;
using guard::RunPilot.Guard;

namespace RunPilot.Core.Tests
{
    /// <summary>The guard preloader, offline: its PE import reader against today's UnityPlayer.dll, its Cecil blocks
    /// written to copies of RoR2.dll and Facepunch.Steamworks.dll in a temp folder (the game's files are only read),
    /// its member check, its BepInEx contract and its pure decisions. Nothing here calls Kill.Now, which would end
    /// this process.</summary>
    [Suite("guard")]
    public static class GuardTests
    {
        const string MarkerType = "RunPilot.Injected.RunPilotGuardMarker";
        static readonly string[] Targets = { "RoR2.dll", "Facepunch.Steamworks.dll" };

        public static void Run()
        {
            PeRows();
            CecilRows();
            ContractRows();
            DecisionRows();
            ManifestRows();
        }

        // ---- the registry block's import reader ----------------------------------------------------------------

        static void PeRows()
        {
            var disk = File.ReadAllBytes(Path.Combine(GameDir, "UnityPlayer.dll"));
            var slots = RegistryBlock.FindImports(disk, false);
            var wanted = new[] { "RegSetValueExA", "RegDeleteValueA", "SHDeleteKeyW" };
            T.Check("guard_pe_imports", wanted.All(n => slots.Count(s => s.Name == n) == 1 && !slots.First(s => s.Name == n).Delay),
                string.Join(", ", wanted.Select(n => n + " x" + slots.Count(s => s.Name == n))));
            T.Check("guard_pe_import_dlls",
                Dll(slots, "RegSetValueExA") == "advapi32.dll" && Dll(slots, "RegDeleteValueA") == "advapi32.dll" && Dll(slots, "SHDeleteKeyW") == "shlwapi.dll",
                string.Join(", ", wanted.Select(n => n + " from " + Dll(slots, n))));
            T.Check("guard_pe_many_imports", slots.Count > 100 && slots.Select(s => s.Dll.ToLowerInvariant()).Distinct().Count() > 5, slots.Count + " slots");
            T.Check("guard_pe_mapped_layout", SameSlots(slots, RegistryBlock.FindImports(MapSections(disk), true)));
            T.Check("guard_pe_rejects_non_pe", T.Throws<InvalidOperationException>(() => RegistryBlock.FindImports(new byte[4096], false)));

            // A normal import's slot is its IAT entry (the loader writes there), not its lookup-table entry: on disk both
            // hold the same bytes, so check the slots against the image's own IAT directory (data directory 12).
            var (iatStart, iatSize) = DataDir(disk, 12);
            var outside = slots.Where(s => !s.Delay && (s.SlotRva < iatStart || s.SlotRva + 8 > iatStart + iatSize)).ToList();
            T.Check("guard_pe_slots_in_iat", iatSize > 0 && outside.Count == 0, outside.Count + " slots outside the IAT, first " + outside.FirstOrDefault()?.Name);

            // UnityPlayer.dll has no delay-load imports; the game's xaudio2_9redist.dll has some (read only here).
            var xaudio = File.ReadAllBytes(Path.Combine(Managed, "..", "Plugins", "x86_64", "xaudio2_9redist.dll"));
            var xslots = RegistryBlock.FindImports(xaudio, false);
            var delayed = xslots.Where(s => s.Delay).ToList();
            var (xIat, xIatSize) = DataDir(xaudio, 12);
            T.Check("guard_pe_delay_imports", delayed.Count > 0 && delayed.All(s => s.Dll.EndsWith(".dll", StringComparison.OrdinalIgnoreCase) && s.Name.Length > 0)
                && delayed.All(s => s.SlotRva + 8 <= xIat || s.SlotRva >= xIat + xIatSize) && xslots.Any(s => !s.Delay)
                && SameSlots(xslots, RegistryBlock.FindImports(MapSections(xaudio), true)),
                delayed.Count + " delay slots of " + xslots.Count);
        }

        /// <summary>A PE32+ data directory's (RVA, size), read straight from the headers.</summary>
        static (uint, uint) DataDir(byte[] file, int index)
        {
            int opt = BitConverter.ToInt32(file, 0x3C) + 24;
            return (BitConverter.ToUInt32(file, opt + 112 + index * 8), BitConverter.ToUInt32(file, opt + 112 + index * 8 + 4));
        }

        static string Dll(List<ImportSlot> slots, string name)
        {
            return slots.FirstOrDefault(s => s.Name == name)?.Dll?.ToLowerInvariant();
        }

        static bool SameSlots(List<ImportSlot> a, List<ImportSlot> b)
        {
            return a.Count == b.Count && a.Zip(b, (x, y) => x.Dll == y.Dll && x.Name == y.Name && x.SlotRva == y.SlotRva && x.Delay == y.Delay).All(ok => ok);
        }

        /// <summary>The image as the loader lays it out: headers at 0, each section's raw data at its VirtualAddress.</summary>
        static byte[] MapSections(byte[] file)
        {
            int pe = BitConverter.ToInt32(file, 0x3C);
            int sections = BitConverter.ToUInt16(file, pe + 6);
            int optSize = BitConverter.ToUInt16(file, pe + 20);
            int opt = pe + 24;
            var image = new byte[BitConverter.ToUInt32(file, opt + 56)];
            Array.Copy(file, image, (int)BitConverter.ToUInt32(file, opt + 60));
            for (int i = 0; i < sections; i++)
            {
                int s = opt + optSize + i * 40;
                int va = (int)BitConverter.ToUInt32(file, s + 12);
                int raw = (int)BitConverter.ToUInt32(file, s + 16);
                int ptr = (int)BitConverter.ToUInt32(file, s + 20);
                Array.Copy(file, ptr, image, va, Math.Min(raw, image.Length - va));
            }
            return image;
        }

        // ---- the Cecil blocks, the marker and the member check -------------------------------------------------

        static void CecilRows()
        {
            string temp = TempDir();
            int applied = 0;
            foreach (var file in Targets)
            {
                using (var asm = ReadManaged(file))
                {
                    applied += CecilBlocks.Apply(asm).Count;
                    GuardPatcher.AddMarker(asm);
                    asm.Write(Path.Combine(temp, file));
                }
            }
            T.Equal("guard_cecil_applied_all", CecilBlocks.Table.Length, applied);

            var bad = new List<string>();
            foreach (var file in Targets)
            {
                using (var original = ReadManaged(file))
                using (var asm = AssemblyDefinition.ReadAssembly(Path.Combine(temp, file), Reader()))
                {
                    foreach (var row in CecilBlocks.Table.Where(r => r.Asm == file))
                    {
                        var method = FindMethod(asm, row);
                        var want = Expected(row, FindMethod(original, row));
                        string got = method == null ? "(missing)" : string.Join("|", method.Body.Instructions.Take(want.Length).Select(x => Render(x, method.Body.Instructions)));
                        if (got != string.Join("|", want)) bad.Add(row.Type + "." + row.Method + ": got " + got + "; want " + string.Join("|", want));
                    }
                }
            }
            T.Check("guard_cecil_blocks", bad.Count == 0, bad.Count + " bad, first: " + bad.FirstOrDefault());
            T.Check("guard_marker_ping", Targets.All(a => MarkerIl(temp, a) == "call System.Int32 RunPilot.Guard.Hooks::Pong()|ret"),
                string.Join("; ", Targets.Select(a => a + ": " + MarkerIl(temp, a))));
            T.Check("guard_marker_once", Targets.All(a =>
            {
                using (var asm = AssemblyDefinition.ReadAssembly(Path.Combine(temp, a), Reader()))
                {
                    GuardPatcher.AddMarker(asm);
                    return asm.MainModule.Types.Count(t => t.FullName == MarkerType) == 1;
                }
            }));

            var missed = guard::RunPilot.GameMembers.All.Where(r => MemberCheck.Resolve(r, LoadFromManaged) != null)
                .Select(r => r.Type + "::" + r.Name + ": " + MemberCheck.Resolve(r, LoadFromManaged)).ToList();
            T.Check("guard_member_check_ok", missed.Count == 0, missed.Count + " miss, first: " + missed.FirstOrDefault());
            T.Check("guard_member_check_miss",
                MemberCheck.Resolve(new guard::RunPilot.GameMember("method", "RoR2.dll", "RoR2.Console", "NoSuchMethod", null, "test"), LoadFromManaged) != null
                && MemberCheck.Resolve(new guard::RunPilot.GameMember("method", "RoR2.dll", "RoR2.Console", "SaveArchiveConVars", new[] { "System.Int32" }, "test"), LoadFromManaged) != null
                && MemberCheck.Resolve(new guard::RunPilot.GameMember("field", "RoR2.dll", "RoR2.NoSuchType", "x", null, "test"), LoadFromManaged) != null
                && MemberCheck.Resolve(new guard::RunPilot.GameMember("method", "NoSuch.dll", "X", "Y", null, "test"), LoadFromManaged) != null);
            // A missing member on a type that exists (RoR2.UserProfile has fields, properties and events).
            T.Check("guard_member_check_miss_on_real_type", new[] { "field", "property", "event" }.All(kind =>
                MemberCheck.Resolve(new guard::RunPilot.GameMember(kind, "RoR2.dll", "RoR2.UserProfile", "noSuchMember", null, "test"), LoadFromManaged) == "no " + kind + " noSuchMember on RoR2.UserProfile")
                && MemberCheck.Resolve(new guard::RunPilot.GameMember("field", "RoR2.dll", "RoR2.UserProfile", "fileSystem", null, "test"), LoadFromManaged) == null);
            T.Check("guard_member_check_nested",
                MemberCheck.Resolve(new guard::RunPilot.GameMember("type", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Leaderboard/AddScoreCallback", "", null, "test"), LoadFromManaged) == null);

            using (var ror2 = ReadManaged("RoR2.dll"))
            {
                T.Check("guard_skip_rejects_nonbool_returns", T.Throws<InvalidOperationException>(() => CecilBlocks.ApplyRow(ror2,
                    new BlockRow("RoR2.dll", "RoR2.BodyCatalog", "FindBodyIndex", new[] { "System.String" }, BlockKind.SkipFalse))));
                T.Check("guard_skip_rejects_nonvoid_returns", T.Throws<InvalidOperationException>(() => CecilBlocks.ApplyRow(ror2,
                    new BlockRow("RoR2.dll", "RoR2.RunReport", "Save", new[] { "RoR2.RunReport", "System.String" }, BlockKind.Skip))));
                T.Check("guard_row_must_resolve", T.Throws<InvalidOperationException>(() => CecilBlocks.ApplyRow(ror2,
                    new BlockRow("RoR2.dll", "RoR2.Console", "SaveArchiveConVars", new[] { "System.Int32" }, BlockKind.Skip))));
            }

            // Every block is also a members row, so the members suite reports a renamed blocked member on its own.
            var rows = guard::RunPilot.GameMembers.All;
            var unlisted = CecilBlocks.Table.Where(b => !rows.Any(r => r.Kind == "method" && r.Assembly == b.Asm && r.Type == b.Type && r.Name == b.Method
                && r.Params != null && r.Params.SequenceEqual(b.Params))).Select(b => b.Type + "." + b.Method).ToList();
            T.Check("guard_table_rows_in_members", unlisted.Count == 0, string.Join(", ", unlisted));
            T.Check("guard_injected_fields_in_members",
                rows.Any(r => r.Kind == "field" && r.Type == "RoR2.RoR2Application" && r.Name == "cloudStorage")
                && rows.Any(r => r.Kind == "field" && r.Type == "RoR2.UserProfile" && r.Name == "fileSystem"));
        }

        /// <summary>Each kind's prologue, written out here independently of CecilBlocks. The prologues that fall through
        /// to the original body end with the original method's first instruction.</summary>
        static string[] Expected(BlockRow row, MethodDefinition original)
        {
            const string kill = "call System.Void RunPilot.Guard.Hooks::Kill(System.String)";
            string first = original == null ? "(original missing)" : Render(original.Body.Instructions[0], null);
            switch (row.Kind)
            {
                case BlockKind.Skip: return new[] { "ret" };
                case BlockKind.SkipFalse: return new[] { "ldc.i4.0", "ret" };
                case BlockKind.KillAlways: return new[] { "ldstr \"" + row.Type + "." + row.Method + "\"", kill };
                case BlockKind.KillIfWrite: return new[] { "ldarg.3", "ldc.i4.2", "and", "brfalse @6", "ldstr \"steam-write\"", kill, first };
                case BlockKind.KillUnlessArmedLoad:
                    return new[] { "ldsfld Zio.FileSystems.FileSystem RoR2.RoR2Application::cloudStorage", "call System.Void RunPilot.Guard.Hooks::CheckLoad(System.Object)", first };
                case BlockKind.KillUnlessArmedSave:
                    return new[] { "ldarg.1", "dup", "brtrue @6", "pop", "ldnull", "br @7", "ldfld Zio.IFileSystem RoR2.UserProfile::fileSystem",
                        "call System.Void RunPilot.Guard.Hooks::CheckSave(System.Object)", first };
                default: return new[] { "(unknown kind)" };
            }
        }

        /// <summary>One instruction as text. A branch shows its target's index in body (or @? without a body).</summary>
        static string Render(Instruction x, IList<Instruction> body)
        {
            string op = x.OpCode.Name;
            if (x.Operand is Instruction target) return op + " @" + (body == null ? "?" : body.IndexOf(target).ToString());
            if (x.Operand is string s) return op + " \"" + s + "\"";
            if (x.Operand is MethodReference m) return op + " " + m.FullName;
            if (x.Operand is FieldReference f) return op + " " + f.FullName;
            if (x.Operand is TypeReference t) return op + " " + t.FullName;
            return x.Operand == null ? op : op + " " + x.Operand;
        }

        static MethodDefinition FindMethod(AssemblyDefinition asm, BlockRow row)
        {
            var type = asm.MainModule.GetType(row.Type);
            return type?.Methods.FirstOrDefault(m => m.Name == row.Method && m.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(row.Params));
        }

        static string MarkerIl(string dir, string file)
        {
            using (var asm = AssemblyDefinition.ReadAssembly(Path.Combine(dir, file), Reader()))
            {
                var ping = asm.MainModule.GetType(MarkerType)?.Methods.FirstOrDefault(m => m.Name == "Ping" && m.IsStatic && m.Parameters.Count == 0);
                return ping == null ? "(no marker)" : string.Join("|", ping.Body.Instructions.Select(i => Render(i, ping.Body.Instructions)));
            }
        }

        // ---- the BepInEx contract ------------------------------------------------------------------------------

        static void ContractRows()
        {
            using (var asm = AssemblyDefinition.ReadAssembly(typeof(GuardPatcher).Assembly.Location, Reader()))
            {
                var patcher = asm.MainModule.GetType("RunPilot.Guard.GuardPatcher");
                var get = patcher?.Methods.FirstOrDefault(m => m.Name == "get_TargetDLLs");
                var patch = patcher?.Methods.FirstOrDefault(m => m.Name == "Patch");
                T.Check("guard_patcher_contract",
                    get != null && get.IsPublic && get.IsStatic && get.ReturnType.FullName == "System.Collections.Generic.IEnumerable`1<System.String>"
                    && patch != null && patch.IsPublic && patch.IsStatic && patch.ReturnType.FullName == "System.Void"
                    && patch.Parameters.Count == 1 && patch.Parameters[0].ParameterType.FullName == "Mono.Cecil.AssemblyDefinition",
                    "get_TargetDLLs " + get?.ReturnType.FullName + "; Patch " + patch?.FullName);
                T.Check("guard_patcher_hooks_public", new[] { "Initialize", "Finish" }.All(n => patcher?.Methods.Any(m => m.Name == n && m.IsPublic && m.IsStatic && m.Parameters.Count == 0) == true));
                // The guard must never reference a target: either would then load before BepInEx patches it.
                T.Check("guard_references_no_target", asm.MainModule.AssemblyReferences.All(r => r.Name != "RoR2" && r.Name != "Facepunch.Steamworks"),
                    string.Join(", ", asm.MainModule.AssemblyReferences.Select(r => r.Name)));
            }
            T.Check("guard_targets", GuardPatcher.TargetDLLs.SequenceEqual(Targets));
        }

        // ---- pure decisions --------------------------------------------------------------------------------------

        static void DecisionRows()
        {
            string root = Path.Combine("lab", "BepInEx");
            string host = Path.Combine(root, "plugins", "RunPilot", "RunPilot.Unity.Host.dll");
            string core = Path.Combine(root, "plugins", "RunPilot", "RunPilot.Core.dll");
            T.Check("guard_missing_host", !GuardPatcher.HostPresent("repo", root, f => f == core));
            T.Check("guard_missing_core", !GuardPatcher.HostPresent("repo", root, f => f == host));
            T.Check("guard_host_present", GuardPatcher.HostPresent("repo", root, f => f == host || f == core));
            T.Check("guard_original_connector", GuardPatcher.HostPresent("ror2", root, _ => false));
            T.Check("guard_unarmed_unity", !Hooks.UnityArmed(null, null) && !Hooks.UnityArmed("", "")
                && !Hooks.UnityArmed(null, "current") && !Hooks.UnityArmed("previous", "current"));
            T.Check("guard_current_unity_session", Hooks.UnityArmed("current", "current"));
            var run = TempDir();
            T.Check("guard_session_used", GuardPatcher.Claim(run, 1234, DateTime.Now) == null && GuardPatcher.Claim(run, 1234, DateTime.Now) == "the session was already used");
            string text = File.ReadAllText(Path.Combine(run, "guard.json"));
            var claim = (JsonObject)Json.Parse(text);
            T.Check("guard_claim_fields", claim.Count == 4 && claim["pid"] is JsonNumber pid && pid.Value == 1234 && claim.Str("guard") == "0.2.0"
                && claim.Str("runId") == Path.GetFileName(run) && DateTimeOffset.TryParse(claim.Str("processStart"), out _), text);
            T.Check("guard_claim_missing_dir_throws", T.Throws<IOException>(() => GuardPatcher.Claim(Path.Combine(run, "no-such-run"), 1, DateTime.Now)));

            // Finish rewrites guard.json through guard.json.tmp with the claim's fields plus finished: true.
            GuardPatcher.MarkFinished(run);
            string done = File.ReadAllText(Path.Combine(run, "guard.json"));
            var fin = (JsonObject)Json.Parse(done);
            T.Check("guard_finished_rewrite", fin.Count == 5 && fin["finished"] is JsonBool b && b.Value && fin["pid"] is JsonNumber p2 && p2.Value == 1234
                && fin.Str("runId") == Path.GetFileName(run) && fin.Str("processStart") == claim.Str("processStart") && !File.Exists(Path.Combine(run, "guard.json.tmp")), done);

            // The bridge reads guard.json while it waits for it. A reader that is in the way for a moment is waited out.
            var reader = new FileStream(Path.Combine(run, "guard.json"), FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
            var gone = System.Threading.Tasks.Task.Run(() => { System.Threading.Thread.Sleep(300); reader.Dispose(); });
            T.Check("guard_finish_waits_out_a_reader", !T.Throws<IOException>(() => GuardPatcher.MarkFinished(run)));
            gone.Wait();

            // Exit files: the run folder once the claim passed, the lab profile (it has runpilot.profile.json) before, else nowhere.
            Func<string, bool> marker = p => p == Path.Combine("P", "runpilot.profile.json");
            T.Equal("guard_exit_path_run", Path.Combine("R", "exit.json"), Kill.ExitPath("R", "P", marker));
            T.Equal("guard_exit_path_profile", Path.Combine("P", "runpilot-guard-exit.json"), Kill.ExitPath(null, "P", marker));
            T.Equal("guard_exit_path_unmarked_profile", null, Kill.ExitPath(null, "Q", marker));
            T.Equal("guard_exit_path_none", null, Kill.ExitPath(null, null, marker));
            T.Equal("guard_exit_json", "{\"reason\":\"guard:steam-write\",\"code\":1,\"frame\":-1,\"utc\":\"2026-12-09T04:16:40.101Z\"}",
                Kill.ExitJson("steam-write", new DateTime(2026, 12, 9, 4, 16, 40, 101, DateTimeKind.Utc)));

            T.Equal("guard_report_json",
                "{\"version\":\"0.2.0\",\"registrySlots\":3,\"membersChecked\":92,\"blocks\":[{\"name\":\"A.B\",\"kind\":\"skip\"},{\"name\":\"C.D\",\"kind\":\"end-if-write\"}]}",
                GuardPatcher.ReportJson(3, 92, new[] { new BlockRow("x.dll", "A", "B", new string[0], BlockKind.Skip), new BlockRow("x.dll", "C", "D", new string[0], BlockKind.KillIfWrite) }));
            T.Equal("guard_wire_names", "skip,skip-false,end-always,end-if-write,end-unless-armed-load,end-unless-armed-save",
                string.Join(",", new[] { BlockKind.Skip, BlockKind.SkipFalse, BlockKind.KillAlways, BlockKind.KillIfWrite, BlockKind.KillUnlessArmedLoad, BlockKind.KillUnlessArmedSave }.Select(CecilBlocks.WireName)));

            // extra-members.txt (lab-only): kind|assembly|type|name|params, params * = any overload, empty = none.
            var extra = GuardPatcher.ParseExtraMembers("# forced miss\n\nmethod|RoR2.dll|RoR2.Console|NoSuchMethod|*\r\nmethod|RoR2.dll|RoR2.RunReport|Save|RoR2.RunReport,System.String\nmethod|RoR2.dll|RoR2.Console|SaveArchiveConVars|\n");
            T.Check("guard_extra_members_parse", extra.Count == 3 && extra[0].Name == "NoSuchMethod" && extra[0].Params == null
                && extra[1].Params.SequenceEqual(new[] { "RoR2.RunReport", "System.String" }) && extra[2].Params.Length == 0 && extra[0].Kind == "method",
                extra.Count + " rows");
            T.Check("guard_extra_members_malformed", T.Throws<FormatException>(() => GuardPatcher.ParseExtraMembers("method|RoR2.dll|RoR2.Console\n")));

            // The test process has no UnityPlayer.dll: Install must refuse, never patch some other module.
            T.Check("guard_registry_install_needs_unityplayer",
                T.Throws<InvalidOperationException>(() => RegistryBlock.Install(), e => e.Message == "UnityPlayer.dll isn't loaded"));

            T.Equal("guard_marker_missing_ror2", "RoR2 loaded without the guard's patches", GuardPatcher.MarkerMissing("RoR2", false));
            T.Equal("guard_marker_missing_facepunch", "Facepunch.Steamworks loaded without the guard's patches", GuardPatcher.MarkerMissing("Facepunch.Steamworks", false));
            T.Equal("guard_marker_present", null, GuardPatcher.MarkerMissing("RoR2", true));
            T.Equal("guard_marker_other_assembly", null, GuardPatcher.MarkerMissing("Zio", false));

            var lab = new object();
            T.Equal("hooks_unarmed", "not armed", Hooks.Reason(null, "n", lab, lab));
            T.Equal("hooks_wrong_nonce", "armed with another nonce", Hooks.Reason("x", "n", lab, lab));
            T.Equal("hooks_null_fs", "no file system", Hooks.Reason("n", "n", null, lab));
            T.Equal("hooks_other_fs", "not the lab file system", Hooks.Reason("n", "n", new object(), lab));
            T.Equal("hooks_armed_lab_fs", null, Hooks.Reason("n", "n", lab, lab));
            // The order matters when several apply: not armed, then the nonce, then the file system.
            T.Equal("hooks_reason_order_unarmed", "not armed", Hooks.Reason(null, "n", null, null));
            T.Equal("hooks_reason_order_nonce", "armed with another nonce", Hooks.Reason("x", "n", null, lab));
            long pongs = Hooks.PongCount;
            T.Equal("hooks_pong", 0x52554E50, Hooks.Pong());
            // Finish proves a marker reaches this loaded guard by this count growing.
            T.Equal("hooks_pong_counts", pongs + 1, Hooks.PongCount);
        }

        // ---- guard-manifest.json and Steam packs ---------------------------------------------------------------

        static void ManifestRows()
        {
            var ror2 = GuardManifest.DefaultRor2();
            T.Equal("manifest_default_ror2_game", "ror2", ror2.Game);
            T.Check("manifest_default_ror2_targets", ror2.TargetDlls.SequenceEqual(Targets) && ror2.RegistryBlock && ror2.Blocks.Length == CecilBlocks.Table.Length);

            // Round-trip WireName <-> ParseWireName
            foreach (BlockKind k in new[] { BlockKind.Skip, BlockKind.SkipFalse, BlockKind.KillAlways, BlockKind.KillIfWrite, BlockKind.KillUnlessArmedLoad, BlockKind.KillUnlessArmedSave })
                T.Equal("manifest_wire_roundtrip_" + k, k, CecilBlocks.ParseWireName(CecilBlocks.WireName(k)));
            T.Check("manifest_wire_unknown", T.Throws<FormatException>(() => CecilBlocks.ParseWireName("allow-all")));

            // SteamPacks resolution and custom assembly override
            var fp1 = SteamPacks.Resolve("facepunch");
            T.Check("manifest_pack_fp1", fp1.assembly == "Facepunch.Steamworks.dll" && fp1.rows.Length > 70 && fp1.rows.All(r => r.Asm == "Facepunch.Steamworks.dll"));
            var fp2 = SteamPacks.Resolve("facepunch-v2");
            T.Check("manifest_pack_fp2", fp2.assembly == "Facepunch.Steamworks.Win64.dll" && fp2.rows.Any(r => r.Type == "Steamworks.SteamRemoteStorage" && r.Method == "FileWrite"));
            var swn = SteamPacks.Resolve("steamworks-net:Assembly-CSharp-firstpass.dll");
            T.Check("manifest_pack_swn_override", swn.assembly == "Assembly-CSharp-firstpass.dll" && swn.rows.Length > 15 && swn.rows.All(r => r.Asm == "Assembly-CSharp-firstpass.dll"));
            T.Check("manifest_pack_unknown", T.Throws<FormatException>(() => SteamPacks.Resolve("epic-eos")));
            T.Check("manifest_pack_bad_asm", T.Throws<FormatException>(() => SteamPacks.Resolve("facepunch:..\\evil.dll")));

            // Reusable networkPacks (photon-pun, unity-ngo, mirror)
            var pun = SteamPacks.ResolveNetwork("photon-pun");
            T.Equal("manifest_netpack_pun", ("PhotonUnityNetworking.dll", 11), (pun.asm, pun.rows.Length));
            var ngo = SteamPacks.ResolveNetwork("unity-ngo:CustomNetcode.dll");
            T.Equal("manifest_netpack_ngo", ("CustomNetcode.dll", 4), (ngo.asm, ngo.rows.Length));
            var mir = SteamPacks.ResolveNetwork("mirror");
            T.Equal("manifest_netpack_mirror", ("Mirror.dll", 3), (mir.asm, mir.rows.Length));
            T.Check("manifest_netpack_unknown", T.Throws<FormatException>(() => SteamPacks.ResolveNetwork("bogus-net")));
            var netManifest = GuardManifest.Parse(@"{""version"":1,""game"":""coop"",""registryBlock"":true,""localLowRel"":null,""steamPacks"":[],""networkPacks"":[""photon-pun""]}");
            T.Equal("manifest_parse_netpacks", 11, netManifest.Blocks.Length);

            // Parse a custom game manifest with custom blocks, members, and a Steam pack
            string customJson = @"{
                ""version"": 1,
                ""game"": ""demo"",
                ""registryBlock"": false,
                ""localLowRel"": null,
                ""networkPacks"": [],
                ""targetDlls"": [""DemoGame.dll""],
                ""steamPacks"": [""steamworks-net""],
                ""blocks"": [
                    {""asm"": ""DemoGame.dll"", ""type"": ""Demo.Saver"", ""method"": ""SaveSlot"", ""params"": [""System.String""], ""kind"": ""end-always""},
                    {""asm"": ""DemoGame.dll"", ""type"": ""Demo.Saver"", ""method"": ""TryAward"", ""params"": [], ""kind"": ""skip-false""},
                    {""asm"": ""DemoGame.dll"", ""type"": ""Demo.Saver"", ""method"": ""FlushConfig"", ""params"": [], ""kind"": ""skip""}
                ],
                ""members"": [
                    {""kind"": ""method"", ""assembly"": ""DemoGame.dll"", ""type"": ""Demo.Saver"", ""name"": ""SaveSlot"", ""params"": [""System.String""]},
                    {""kind"": ""type"", ""assembly"": ""DemoGame.dll"", ""type"": ""Demo.Saver""}
                ]
            }";
            var m = GuardManifest.Parse(customJson);
            T.Equal("manifest_parse_game", "demo", m.Game);
            T.Check("manifest_parse_fields", !m.RegistryBlock
                && m.TargetDlls.SequenceEqual(new[] { "DemoGame.dll", "com.rlabrecque.steamworks.net.dll" })
                && m.Blocks.Length == 3 + SteamPacks.SteamworksNet().Length
                && m.Members.Length == 2);

            // Fail-closed validation checks
            T.Check("manifest_rejects_bad_version", T.Throws<FormatException>(() => GuardManifest.Parse("{\"version\":2,\"game\":\"x\"}")));
            T.Check("manifest_rejects_missing_game", T.Throws<FormatException>(() => GuardManifest.Parse("{\"version\":1}")));
            T.Check("manifest_rejects_block_not_in_targets", T.Throws<FormatException>(() => GuardManifest.Parse(
                "{\"version\":1,\"game\":\"x\",\"registryBlock\":true,\"localLowRel\":null,\"steamPacks\":[],\"networkPacks\":[],\"targetDlls\":[\"A.dll\"],\"blocks\":[{\"asm\":\"B.dll\",\"type\":\"T\",\"method\":\"M\",\"params\":[],\"kind\":\"skip\"}]}")));
            T.Check("manifest_rejects_traversal_dll", T.Throws<FormatException>(() => GuardManifest.Parse(
                "{\"version\":1,\"game\":\"x\",\"registryBlock\":true,\"localLowRel\":null,\"steamPacks\":[],\"networkPacks\":[],\"targetDlls\":[\"../A.dll\"]}")));

            // A manifest states its Steam packs and its registry block, and a key the guard doesn't know is refused:
            // a misspelt "steampacks" would otherwise leave every Steam write of the game unblocked.
            const string Minimal = "{\"version\":1,\"game\":\"x\",\"registryBlock\":true,\"localLowRel\":null,\"steamPacks\":[],\"networkPacks\":[]}";
            // Leaving localLowRel out would leave the game's LocalLow folder unguarded; null says it has none.
            T.Check("manifest_requires_locallow_rel", T.Throws<FormatException>(() => GuardManifest.Parse(Minimal.Replace("\"localLowRel\":null,", ""))));
            T.Check("manifest_requires_network_packs", T.Throws<FormatException>(() => GuardManifest.Parse(Minimal.Replace(",\"networkPacks\":[]", ""))));
            // Block and member entries are as strict as the top level: a misspelt "params" would block another overload.
            const string Block = "{\"version\":1,\"game\":\"x\",\"registryBlock\":true,\"localLowRel\":null,\"steamPacks\":[],\"networkPacks\":[],\"targetDlls\":[\"A.dll\"],"
                + "\"blocks\":[{\"asm\":\"A.dll\",\"type\":\"T\",\"method\":\"M\",\"params\":[\"System.Int32\"],\"kind\":\"end-always\"}]}";
            T.Check("manifest_block_parses", GuardManifest.Parse(Block).Blocks.Length == 1);
            T.Check("manifest_block_rejects_unknown_key", T.Throws<FormatException>(() => GuardManifest.Parse(Block.Replace("\"params\"", "\"param\""))));
            T.Check("manifest_block_requires_params", T.Throws<FormatException>(() => GuardManifest.Parse(Block.Replace("\"params\":[\"System.Int32\"],", ""))));
            const string Member = "{\"version\":1,\"game\":\"x\",\"registryBlock\":true,\"localLowRel\":null,\"steamPacks\":[],\"networkPacks\":[],"
                + "\"members\":[{\"kind\":\"method\",\"assembly\":\"A.dll\",\"type\":\"T\",\"name\":\"M\",\"params\":[]}]}";
            T.Check("manifest_member_parses", GuardManifest.Parse(Member).Members.Length == 1);
            T.Check("manifest_member_rejects_unknown_key", T.Throws<FormatException>(() => GuardManifest.Parse(Member.Replace("\"params\"", "\"prams\""))));
            T.Check("manifest_minimal_parses", GuardManifest.Parse(Minimal).Game == "x" && GuardManifest.Parse(Minimal).RegistryBlock);
            T.Check("manifest_rejects_unknown_key", T.Throws<FormatException>(() => GuardManifest.Parse(
                Minimal.Replace("\"steamPacks\":[]", "\"steamPacks\":[],\"steampacks\":[\"facepunch-v2\"]"))));
            T.Check("manifest_requires_steam_packs", T.Throws<FormatException>(() => GuardManifest.Parse(Minimal.Replace(",\"steamPacks\":[]", ""))));
            T.Check("manifest_rejects_null_steam_packs", T.Throws<FormatException>(() => GuardManifest.Parse(Minimal.Replace("\"steamPacks\":[]", "\"steamPacks\":null"))));
            T.Check("manifest_requires_registry_block", T.Throws<FormatException>(() => GuardManifest.Parse(Minimal.Replace("\"registryBlock\":true,", ""))));
            T.Check("manifest_rejects_null_registry_block", T.Throws<FormatException>(() => GuardManifest.Parse(Minimal.Replace("true", "null"))));

            // LoadNextTo: absent -> DefaultRor2, present -> parsed, malformed -> throws
            string dir = TempDir();
            string fakeDll = Path.Combine(dir, "RunPilot.Guard.dll");
            T.Equal("manifest_load_absent_defaults_ror2", "ror2", GuardManifest.LoadNextTo(fakeDll).Game);
            File.WriteAllText(Path.Combine(dir, GuardManifest.FileName), customJson);
            T.Equal("manifest_load_present", "demo", GuardManifest.LoadNextTo(fakeDll).Game);
            File.WriteAllText(Path.Combine(dir, GuardManifest.FileName), "{not valid json");
            T.Check("manifest_load_malformed_throws", T.Throws<guard::RunPilot.Core.JsonException>(() => GuardManifest.LoadNextTo(fakeDll)));

            // Apply custom manifest blocks + marker + member check to a synthetic Mono.Cecil assembly
            using (var synth = AssemblyDefinition.CreateAssembly(new AssemblyNameDefinition("DemoGame", new Version(1, 0, 0, 0)), "DemoGame.dll", ModuleKind.Dll))
            {
                var mod = synth.MainModule;
                var saver = new TypeDefinition("Demo", "Saver", TypeAttributes.Public | TypeAttributes.Class, mod.TypeSystem.Object);
                var saveSlot = new MethodDefinition("SaveSlot", MethodAttributes.Public | MethodAttributes.Static, mod.TypeSystem.Void);
                saveSlot.Parameters.Add(new ParameterDefinition(mod.TypeSystem.String));
                saveSlot.Body.Instructions.Add(Instruction.Create(OpCodes.Ret));
                saver.Methods.Add(saveSlot);

                var tryAward = new MethodDefinition("TryAward", MethodAttributes.Public | MethodAttributes.Static, mod.TypeSystem.Boolean);
                tryAward.Body.Instructions.Add(Instruction.Create(OpCodes.Ldc_I4_1));
                tryAward.Body.Instructions.Add(Instruction.Create(OpCodes.Ret));
                saver.Methods.Add(tryAward);

                var flushConfig = new MethodDefinition("FlushConfig", MethodAttributes.Public | MethodAttributes.Static, mod.TypeSystem.Void);
                flushConfig.Body.Instructions.Add(Instruction.Create(OpCodes.Nop));
                flushConfig.Body.Instructions.Add(Instruction.Create(OpCodes.Ret));
                saver.Methods.Add(flushConfig);
                mod.Types.Add(saver);

                var patched = CecilBlocks.Apply(synth, m.Blocks);
                GuardPatcher.AddMarker(synth);
                T.Equal("manifest_synth_applied", "Demo.Saver.SaveSlot,Demo.Saver.TryAward,Demo.Saver.FlushConfig", string.Join(",", patched));
                T.Equal("manifest_synth_kill_always", "ldstr \"Demo.Saver.SaveSlot\"|call System.Void RunPilot.Guard.Hooks::Kill(System.String)",
                    string.Join("|", saveSlot.Body.Instructions.Take(2).Select(x => Render(x, saveSlot.Body.Instructions))));
                T.Equal("manifest_synth_skip_false", "ldc.i4.0|ret",
                    string.Join("|", tryAward.Body.Instructions.Select(x => Render(x, tryAward.Body.Instructions))));
                T.Equal("manifest_synth_skip", "ret",
                    string.Join("|", flushConfig.Body.Instructions.Select(x => Render(x, flushConfig.Body.Instructions))));
                T.Check("manifest_synth_marker", mod.GetType(MarkerType) != null);
                T.Check("manifest_synth_members_ok", m.Members.All(row => MemberCheck.Resolve(row, f => f == "DemoGame.dll" ? synth : null) == null));
            }

            // Custom target list MarkerMissing
            T.Equal("manifest_marker_missing_custom", "DemoGame loaded without the guard's patches",
                GuardPatcher.MarkerMissing("DemoGame", false, m.TargetDlls));
            T.Equal("manifest_marker_present_custom", null, GuardPatcher.MarkerMissing("DemoGame", true, m.TargetDlls));
            T.Equal("manifest_marker_other_custom", null, GuardPatcher.MarkerMissing("RoR2", false, m.TargetDlls));

            // Validate PEAK's configured targets and pack expansion even without an installed copy.
            string peakPath = Path.Combine(MembersTests.Meta("PluginSource"), "..", "games", "peak", "guard-manifest.json");
            var peak = GuardManifest.Parse(File.ReadAllText(peakPath));
            T.Check("manifest_peak_host", peak.Game == "peak" && peak.RegistryBlock && peak.LocalLowRel == "LandCrab/PEAK"
                && peak.TargetDlls.Contains("Assembly-CSharp.dll") && peak.Blocks.All(b => peak.TargetDlls.Contains(b.Asm)));
            T.Check("manifest_peak_steam", peak.Blocks.Any(b => b.Type == "Steamworks.SteamRemoteStorage" && b.Method == "FileWrite")
                && peak.Blocks.Any(b => b.Type == "Steamworks.SteamMatchmaking" && b.Method == "JoinLobby"));
            T.Check("manifest_peak_photon", peak.Blocks.Any(b => b.Type == "Photon.Pun.PhotonNetwork" && b.Method == "JoinRoom")
                && peak.Blocks.Any(b => b.Type == "ExitGames.Client.Photon.PhotonPeer" && b.Method == "Connect"));

            // Checked-in games/repo/guard-manifest.json parses cleanly
            string repoManifestPath = Path.GetFullPath(Path.Combine(MembersTests.Meta("PluginSource"), "..", "games", "repo", "guard-manifest.json"));
            var repoManifest = GuardManifest.Parse(File.ReadAllText(repoManifestPath));
            foreach (var operation in new[] { "MetaManager.Awake", "MetaManager.CreateBackup", "MetaManager.Load",
                                             "MetaManager.Save", "StatsManager.SaveGame", "StatsManager.SaveFileDelete" })
                T.Check("manifest_requires_arm_" + operation, repoManifest.Blocks.Any(row =>
                    row.Name == operation && CecilBlocks.WireName(row.Kind) == "end-unless-armed"));
            T.Check("manifest_repo_checked_in", repoManifest.Game == "repo" && repoManifest.RegistryBlock
                && repoManifest.TargetDlls.Contains("Assembly-CSharp.dll")
                && repoManifest.TargetDlls.Contains("Facepunch.Steamworks.Win64.dll")
                && repoManifest.TargetDlls.Contains("PhotonUnityNetworking.dll")
                && repoManifest.Blocks.Length >= 70 && repoManifest.Members.Length >= 40);

            // Below PhotonNetwork and the game's lobby calls: a mod could reach Photon's client or Steam's lobby directly.
            bool Blocks(string asm, string type, string method, params string[] parms) => repoManifest.Blocks.Any(b =>
                b.Asm == asm && b.Type == type && b.Method == method && b.Params != null && b.Params.SequenceEqual(parms));
            T.Check("manifest_repo_blocks_lower_network", repoManifest.TargetDlls.Contains("PhotonRealtime.dll")
                && repoManifest.TargetDlls.Contains("Photon3Unity3D.dll")
                && Blocks("Photon3Unity3D.dll", "ExitGames.Client.Photon.PhotonPeer", "Connect", "System.String", "System.String", "System.Object", "System.Object")
                && Blocks("Photon3Unity3D.dll", "ExitGames.Client.Photon.PhotonPeer", "Connect", "System.String", "System.String", "System.String", "System.Object", "System.Object")
                && Blocks("PhotonRealtime.dll", "Photon.Realtime.LoadBalancingClient", "ConnectUsingSettings", "Photon.Realtime.AppSettings")
                && Blocks("PhotonRealtime.dll", "Photon.Realtime.LoadBalancingClient", "ConnectToRegionMaster", "System.String")
                && Blocks("PhotonRealtime.dll", "Photon.Realtime.LoadBalancingClient", "ConnectToNameServer")
                && Blocks("Facepunch.Steamworks.Win64.dll", "Steamworks.Data.Lobby", "Join")
                && Blocks("Facepunch.Steamworks.Win64.dll", "Steamworks.ISteamMatchmaking", "JoinLobby", "Steamworks.SteamId")
                && Blocks("PhotonUnityNetworking.dll", "Photon.Pun.PhotonNetwork", "JoinRandomOrCreateRoom", "ExitGames.Client.Photon.Hashtable",
                    "System.Byte", "Photon.Realtime.MatchmakingMode", "Photon.Realtime.TypedLobby", "System.String", "System.String",
                    "Photon.Realtime.RoomOptions", "System.String[]"));

            // When R.E.P.O. is installed locally, verify EVERY Cecil block, member row, and UnityPlayer IAT slot
            // against the real shipped R.E.P.O. assemblies (read-only; writes patched copies only to TempDir).
            string repoManaged = MembersTests.Meta("RepoManaged");
            if (!string.IsNullOrEmpty(repoManaged) && Directory.Exists(repoManaged))
            {
                string repoGameDir = Path.GetFullPath(Path.Combine(repoManaged, "..", ".."));
                var repoPe = File.ReadAllBytes(Path.Combine(repoGameDir, "UnityPlayer.dll"));
                var repoSlots = RegistryBlock.FindImports(repoPe, false);
            var wanted = new[] { "RegSetValueExA", "RegDeleteValueA", "SHDeleteKeyW" };
            T.Check("repo_guard_pe_imports", wanted.All(n => repoSlots.Count(s => s.Name == n) == 1 && !repoSlots.First(s => s.Name == n).Delay),
                string.Join(", ", wanted.Select(n => n + " x" + repoSlots.Count(s => s.Name == n))));
            var wantedFs = new[] { "CreateFileW", "CreateDirectoryW", "DeleteFileW", "MoveFileExW", "ReplaceFileW" };
            T.Check("repo_guard_locallow_pe_imports", wantedFs.All(n =>
                repoSlots.Count(s => s.Name == n && string.Equals(s.Dll, "kernel32.dll", StringComparison.OrdinalIgnoreCase)) == 1
                && !repoSlots.First(s => s.Name == n && string.Equals(s.Dll, "kernel32.dll", StringComparison.OrdinalIgnoreCase)).Delay),
                string.Join(", ", wantedFs.Select(n => n + " x" + repoSlots.Count(s => s.Name == n))));

                var repoResolver = new DefaultAssemblyResolver();
                repoResolver.AddSearchDirectory(repoManaged);
                repoResolver.AddSearchDirectory(MembersTests.Meta("BepInExCore"));
                var repoReader = new ReaderParameters { AssemblyResolver = repoResolver, ReadWrite = false, InMemory = true };
                var repoCache = new Dictionary<string, AssemblyDefinition>(StringComparer.OrdinalIgnoreCase);
                AssemblyDefinition LoadRepo(string file)
                {
                    if (repoCache.TryGetValue(file, out var cached)) return cached;
                    string path = Path.Combine(repoManaged, file);
                    var asm = File.Exists(path) ? AssemblyDefinition.ReadAssembly(path, repoReader) : null;
                    repoCache[file] = asm;
                    return asm;
                }

                string outTemp = TempDir();
                int repoApplied = 0;
                foreach (var target in repoManifest.TargetDlls)
                {
                    using (var asm = AssemblyDefinition.ReadAssembly(Path.Combine(repoManaged, target), repoReader))
                    {
                        repoApplied += CecilBlocks.Apply(asm, repoManifest.Blocks).Count;
                        foreach (var row in repoManifest.Blocks.Where(b => b.Asm == target && b.Kind == BlockKind.KillUnlessArmed))
                        {
                            var method = asm.MainModule.GetType(row.Type).Methods.Single(m => m.Name == row.Method
                                && m.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(row.Params));
                            var il = method.Body.Instructions;
                            T.Check("repo_before_" + row.Name, il[0].OpCode == OpCodes.Ldstr && (string)il[0].Operand == row.Name
                                && il[1].OpCode == OpCodes.Call && ((MethodReference)il[1].Operand).FullName ==
                                   "System.Void RunPilot.Guard.Hooks::CheckUnityHost(System.String)");
                        }
                        GuardPatcher.AddMarker(asm);
                        asm.Write(Path.Combine(outTemp, target));
                    }
                }
                T.Equal("repo_guard_cecil_applied_all", repoManifest.Blocks.Length, repoApplied);
                T.Check("repo_guard_markers_present", repoManifest.TargetDlls.All(t =>
                    MarkerIl(outTemp, t) == "call System.Int32 RunPilot.Guard.Hooks::Pong()|ret"));

                var repoMissed = repoManifest.Members
                    .Select(row => (row, why: MemberCheck.Resolve(row, LoadRepo)))
                    .Where(x => x.why != null)
                    .Select(x => x.row.Type + "::" + x.row.Name + " (" + x.why + ")").ToList();
                T.Check("repo_guard_members_all_resolve", repoMissed.Count == 0,
                    repoMissed.Count + " missed: " + string.Join("; ", repoMissed.Take(5)));

                foreach (var asm in repoCache.Values) asm?.Dispose();
                repoResolver.Dispose();
            }

            // Native x64 LocalLowBlock validation and live stub execution tests.
            TestLocalLowBlock();
        }

        /// <summary>Generic manifest verification entry point used by `rp --game &lt;id&gt; doctor --members`:
        /// checks UnityPlayer.dll PE IAT slots, all Cecil blocks, markers, and all member rows against any installed
        /// Unity game directory (read-only; patched DLLs written only to a temp folder).</summary>
        public static void VerifyManifestAgainstInstall(string manifestPath, string managedDir, string bepinexCore = null)
        {
            T.Check("manifest_file_exists", File.Exists(manifestPath), manifestPath);
            T.Check("managed_dir_exists", Directory.Exists(managedDir), managedDir);
            if (!File.Exists(manifestPath) || !Directory.Exists(managedDir)) return;

            var manifest = GuardManifest.Parse(File.ReadAllText(manifestPath));
            T.Check("manifest_parsed", !string.IsNullOrEmpty(manifest.Game), manifest.Game);

            string gameDir = Path.GetFullPath(Path.Combine(managedDir, "..", ".."));
            string unityPlayer = Path.Combine(gameDir, "UnityPlayer.dll");
            if (manifest.RegistryBlock || !string.IsNullOrEmpty(manifest.LocalLowRel))
            {
                T.Check("unityplayer_exists", File.Exists(unityPlayer), unityPlayer);
                if (File.Exists(unityPlayer))
                {
                    var slots = RegistryBlock.FindImports(File.ReadAllBytes(unityPlayer), false);
                    if (manifest.RegistryBlock)
                    {
                        var wanted = new[] { "RegSetValueExA", "RegDeleteValueA", "SHDeleteKeyW" };
                        T.Check("manifest_registry_pe_imports",
                            wanted.All(n => slots.Count(s => s.Name == n) == 1 && !slots.First(s => s.Name == n).Delay),
                            string.Join(", ", wanted.Select(n => n + " x" + slots.Count(s => s.Name == n))));
                    }
                    if (!string.IsNullOrEmpty(manifest.LocalLowRel))
                    {
                        var wantedFs = new[] { "CreateFileW", "CreateDirectoryW", "DeleteFileW", "MoveFileExW" };
                        T.Check("manifest_locallow_pe_imports",
                            wantedFs.All(n =>
                                slots.Count(s => s.Name == n && string.Equals(s.Dll, "kernel32.dll", StringComparison.OrdinalIgnoreCase)) == 1
                                && !slots.First(s => s.Name == n && string.Equals(s.Dll, "kernel32.dll", StringComparison.OrdinalIgnoreCase)).Delay),
                            string.Join(", ", wantedFs.Select(n => n + " x" + slots.Count(s => s.Name == n))));
                    }
                }
            }

            var resolver = new DefaultAssemblyResolver();
            resolver.AddSearchDirectory(managedDir);
            string coreDir = !string.IsNullOrEmpty(bepinexCore) && Directory.Exists(bepinexCore)
                ? bepinexCore : MembersTests.Meta("BepInExCore");
            if (!string.IsNullOrEmpty(coreDir) && Directory.Exists(coreDir))
                resolver.AddSearchDirectory(coreDir);
            var reader = new ReaderParameters { AssemblyResolver = resolver, ReadWrite = false, InMemory = true };
            var cache = new Dictionary<string, AssemblyDefinition>(StringComparer.OrdinalIgnoreCase);
            AssemblyDefinition Load(string file)
            {
                if (cache.TryGetValue(file, out var cached)) return cached;
                string path = Path.Combine(managedDir, file);
                var asm = File.Exists(path) ? AssemblyDefinition.ReadAssembly(path, reader) : null;
                cache[file] = asm;
                return asm;
            }

            string outTemp = TempDir();
            try
            {
                int applied = 0;
                foreach (var target in manifest.TargetDlls)
                {
                    string targetPath = Path.Combine(managedDir, target);
                    T.Check("manifest_target_exists_" + target, File.Exists(targetPath), targetPath);
                    if (!File.Exists(targetPath)) continue;
                    using (var asm = AssemblyDefinition.ReadAssembly(targetPath, reader))
                    {
                        applied += CecilBlocks.Apply(asm, manifest.Blocks).Count;
                        GuardPatcher.AddMarker(asm);
                        asm.Write(Path.Combine(outTemp, target));
                    }
                }
                T.Equal("manifest_blocks_applied", manifest.Blocks.Length, applied);
                var missed = manifest.Members
                    .Select(row => (row, why: MemberCheck.Resolve(row, Load)))
                    .Where(x => x.why != null)
                    .Select(x => x.row.Type + "::" + x.row.Name + " (" + x.why + ")").ToList();
                T.Check("manifest_members_resolved", missed.Count == 0,
                    missed.Count + " missed: " + string.Join("; ", missed.Take(5)));
            }
            finally
            {
                foreach (var asm in cache.Values) asm?.Dispose();
                resolver.Dispose();
                try { Directory.Delete(outTemp, true); } catch (Exception) { }
            }
        }

        [UnmanagedFunctionPointer(CallingConvention.Winapi, CharSet = CharSet.Unicode)]
        delegate IntPtr FakeCreateFileW(string path, uint access, uint share, IntPtr sec, uint disp, uint flags, IntPtr tmpl);

        [UnmanagedFunctionPointer(CallingConvention.Winapi, CharSet = CharSet.Unicode)]
        [return: MarshalAs(UnmanagedType.Bool)]
        delegate bool FakeSinglePathW(string path, IntPtr extra);

        [UnmanagedFunctionPointer(CallingConvention.Winapi, CharSet = CharSet.Unicode)]
        [return: MarshalAs(UnmanagedType.Bool)]
        delegate bool FakeDualPathW(string a, string b, uint flags);

        [UnmanagedFunctionPointer(CallingConvention.Winapi, CharSet = CharSet.Unicode)]
        [return: MarshalAs(UnmanagedType.Bool)]
        delegate bool FakeReplaceW(string target, string source, string backup, uint flags, IntPtr exclude, IntPtr reserved);

        [UnmanagedFunctionPointer(CallingConvention.Winapi)]
        delegate void FakeSetLastError(uint code);

        static void TestLocalLowBlock()
        {
            T.Equal("locallow_norm", @"c:\fake\locallow\studio\game", LocalLowBlock.NormalizePrefix(@"\\?\C:/Fake/LocalLow/Studio/Game/"));
            // The stub folds A-Z only, so the prefix may fold no more than that: a lowered "Ö" would never match.
            T.Equal("locallow_norm_ascii_only", "c:\\users\\\u00d6zg\u00dcr\\appdata\\locallow\\x",
                LocalLowBlock.NormalizePrefix("C:\\Users\\\u00d6ZG\u00dcR\\AppData\\LocalLow\\X"));
            T.Equal("locallow_norm_device_prefix", @"c:\fake\locallow\studio\game", LocalLowBlock.NormalizePrefix(@"\\.\C:\Fake\LocalLow\Studio\Game"));
            T.Equal("locallow_norm_nt_prefix", @"c:\fake\locallow\studio\game", LocalLowBlock.NormalizePrefix(@"\??\C:\Fake\LocalLow\Studio\Game"));
            T.Check("locallow_rejects_traversal", T.Throws<FormatException>(() => LocalLowBlock.ValidateRel("../escape")));
            T.Check("locallow_rejects_rooted", T.Throws<FormatException>(() => LocalLowBlock.ValidateRel(@"C:\abs\path")));
            T.Check("locallow_manifest_bad_rel", T.Throws<FormatException>(() => GuardManifest.Parse(@"{""version"":1,""game"":""x"",""registryBlock"":true,""steamPacks"":[],""networkPacks"":[],""localLowRel"":""../bad""}")));
            T.Equal("locallow_manifest_rel", "Studio/Game", GuardManifest.Parse(@"{""version"":1,""game"":""x"",""registryBlock"":true,""steamPacks"":[],""networkPacks"":[],""localLowRel"":""Studio/Game""}").LocalLowRel);

            uint lastErr = 0;
            int cfCalls = 0, dirCalls = 0, delCalls = 0, mvCalls = 0, repCalls = 0;
            string lastCfPath = null;
            uint lastCfDisp = 0, lastCfFlags = 0;

            FakeSetLastError mockSetErr = code => lastErr = code;
            FakeCreateFileW mockCf = (p, acc, sh, sec, disp, flg, tmpl) =>
            {
                cfCalls++; lastCfPath = p; lastCfDisp = disp; lastCfFlags = flg;
                return new IntPtr(0x1234);
            };
            FakeSinglePathW mockDir = (p, sec) => { dirCalls++; return true; };
            FakeSinglePathW mockDel = (p, _) => { delCalls++; return true; };
            FakeDualPathW mockMv = (a, b, f) => { mvCalls++; return true; };
            FakeReplaceW mockRep = (a, b, c, f, x, y) => { repCalls++; return true; };

            var reals = new[]
            {
                Marshal.GetFunctionPointerForDelegate(mockCf),
                Marshal.GetFunctionPointerForDelegate(mockDir),
                Marshal.GetFunctionPointerForDelegate(mockDel),
                Marshal.GetFunctionPointerForDelegate(mockMv),
                Marshal.GetFunctionPointerForDelegate(mockRep),
                Marshal.GetFunctionPointerForDelegate(mockMv),  // copy
                Marshal.GetFunctionPointerForDelegate(mockDir), // remove directory
                Marshal.GetFunctionPointerForDelegate(mockDir), // attributes
                Marshal.GetFunctionPointerForDelegate(mockMv),  // move
                Marshal.GetFunctionPointerForDelegate(mockMv),  // copy with progress
            };
            var block = LocalLowBlock.BuildStubBlock(@"C:\Fake\LocalLow\Studio\Game", reals, Marshal.GetFunctionPointerForDelegate(mockSetErr));

            var cf = Marshal.GetDelegateForFunctionPointer<FakeCreateFileW>(block.Entries[0]);
            var dir = Marshal.GetDelegateForFunctionPointer<FakeSinglePathW>(block.Entries[1]);
            var del = Marshal.GetDelegateForFunctionPointer<FakeSinglePathW>(block.Entries[2]);
            var mv = Marshal.GetDelegateForFunctionPointer<FakeDualPathW>(block.Entries[3]);
            var rep = Marshal.GetDelegateForFunctionPointer<FakeReplaceW>(block.Entries[4]);

            // 1. Pure read inside LocalLow passes through with all 7 arguments intact.
            IntPtr h = cf(@"C:\Fake\LocalLow\Studio\Game\Unity\cfg", 0x80000000u, 1u, IntPtr.Zero, 3u, 0x80u, IntPtr.Zero);
            T.Equal("locallow_cf_read_pass", new IntPtr(0x1234), h);
            T.Equal("locallow_cf_read_args", (1, 3u, 0x80u), (cfCalls, lastCfDisp, lastCfFlags));

            // 2. Write outside LocalLow (e.g. run persist folder) passes through.
            h = cf(@"C:\RunPilotLab\repo\runs\1\persist\MetaSave.es3", 0x40000000u, 0u, IntPtr.Zero, 2u, 0x80u, IntPtr.Zero);
            T.Equal("locallow_cf_outside_pass", new IntPtr(0x1234), h);
            T.Equal("locallow_cf_outside_calls", 2, cfCalls);

            // 3. Write to sibling directory (Game2) passes through.
            h = cf(@"C:\Fake\LocalLow\Studio\Game2\save.dat", 0x40000000u, 0u, IntPtr.Zero, 2u, 0x80u, IntPtr.Zero);
            T.Equal("locallow_cf_sibling_pass", new IntPtr(0x1234), h);
            T.Equal("locallow_cf_sibling_calls", 3, cfCalls);

            // 4. Writes inside LocalLow are blocked across case, forward slashes, \\?\ prefix, and CREATE_ALWAYS even with read access.
            foreach (var bad in new[]
            {
                @"C:\Fake\LocalLow\Studio\Game\Unity\Insights\session.bin",
                @"c:/FAKE/locallow/studio/GAME/MetaSave.es3",
                @"\\?\C:\Fake\LocalLow\Studio\Game\Unity\Analytics\config",
                @"C:\Fake\LocalLow\Studio\Game",
                // The device and NT forms of the same path reach the same file.
                @"\\.\C:\Fake\LocalLow\Studio\Game\Unity\x.bin",
                @"\??\C:\Fake\LocalLow\Studio\Game\MetaSave2.es3",
            })
            {
                lastErr = 0;
                h = cf(bad, 0x40000000u, 0u, IntPtr.Zero, 2u, 0x80u, IntPtr.Zero);
                T.Equal("locallow_cf_blocked_" + bad.Length, new IntPtr(-1), h);
                T.Equal("locallow_cf_err_" + bad.Length, 5u, lastErr);
            }
            // CREATE_ALWAYS (2) with only GENERIC_READ still blocked because disposition != OPEN_EXISTING.
            lastErr = 0;
            h = cf(@"C:\Fake\LocalLow\Studio\Game\trunc.bin", 0x80000000u, 0u, IntPtr.Zero, 2u, 0x80u, IntPtr.Zero);
            T.Equal("locallow_cf_disp_blocked", new IntPtr(-1), h);
            T.Equal("locallow_cf_calls_unchanged", 3, cfCalls);

            // 5. CreateDirectoryW & DeleteFileW block inside, pass outside.
            T.Check("locallow_dir_pass", dir(@"C:\RunPilotLab\repo\runs\1\persist\saves", IntPtr.Zero) && dirCalls == 1);
            T.Check("locallow_dir_block", !dir(@"C:\Fake\LocalLow\Studio\Game\Unity\Insights", IntPtr.Zero) && dirCalls == 1);
            T.Check("locallow_del_pass", del(@"C:\RunPilotLab\repo\runs\1\persist\tmp", IntPtr.Zero) && delCalls == 1);
            T.Check("locallow_del_block", !del(@"C:/Fake/LocalLow/Studio/Game/Unity/a.bin", IntPtr.Zero) && delCalls == 1);

            // 6. MoveFileExW & ReplaceFileW block when EITHER source or destination is inside LocalLow.
            T.Check("locallow_mv_pass", mv(@"C:\tmp\a", @"C:\tmp\b", 0) && mvCalls == 1);
            T.Check("locallow_mv_block_src", !mv(@"C:\Fake\LocalLow\Studio\Game\a", @"C:\tmp\b", 0) && mvCalls == 1);
            T.Check("locallow_mv_block_dst", !mv(@"C:\tmp\a", @"C:\Fake\LocalLow\Studio\Game\b", 0) && mvCalls == 1);
            T.Check("locallow_rep_pass", rep(@"C:\tmp\a", @"C:\tmp\b", null, 0, IntPtr.Zero, IntPtr.Zero) && repCalls == 1);
            T.Check("locallow_rep_block_dst", !rep(@"C:\tmp\a", @"C:\Fake\LocalLow\Studio\Game\b", null, 0, IntPtr.Zero, IntPtr.Zero) && repCalls == 1);

            // Total blocked writes: 6 + 1 (cf) + 1 (dir) + 1 (del) + 2 (mv) + 1 (rep) = 12.
            T.Equal("locallow_counter", 12L, Marshal.ReadInt64(block.CounterAddress));

            const string save = @"C:\Fake\LocalLow\Studio\Game\data.bin";
            const string scratch = @"C:\Lab\persist\data.bin";
            T.Check("locallow_replace_backup_denied", !rep(scratch, scratch, save, 0, IntPtr.Zero, IntPtr.Zero) && repCalls == 1);
            T.Check("locallow_replace_source_denied", !rep(scratch, save, null, 0, IntPtr.Zero, IntPtr.Zero) && repCalls == 1);
            T.Check("locallow_delete_on_close", cf(save, 0x80000000u, 1, IntPtr.Zero, 3, 0x04000000u, IntPtr.Zero) == new IntPtr(-1));

            foreach (int i in new[] { 5, 9 })
            {
                var copy = Marshal.GetDelegateForFunctionPointer<FakeDualPathW>(block.Entries[i]);
                T.Check("locallow_copy_in_" + i, !copy(scratch, save, 0));
                T.Check("locallow_copy_out_" + i, copy(save, scratch, 0));
            }
            foreach (int i in new[] { 6, 7 })
            {
                var change = Marshal.GetDelegateForFunctionPointer<FakeSinglePathW>(block.Entries[i]);
                T.Check("locallow_mutation_inside_" + i, !change(save, IntPtr.Zero));
                T.Check("locallow_mutation_outside_" + i, change(scratch, IntPtr.Zero));
            }
            var move = Marshal.GetDelegateForFunctionPointer<FakeDualPathW>(block.Entries[8]);
            T.Check("locallow_move_source", !move(save, scratch, 0));
            T.Check("locallow_move_destination", !move(scratch, save, 0));
            T.Check("locallow_move_outside", move(scratch, scratch, 0));
            T.Equal("locallow_shared_counter", 21L, Marshal.ReadInt64(block.CounterAddress));

            // Read the installed runtime's import table without loading or modifying it.
            string mono = Path.Combine(GameDir, "MonoBleedingEdge", "EmbedRuntime", "mono-2.0-bdwgc.dll");
            var imports = RegistryBlock.FindImports(File.ReadAllBytes(mono), false);
            var guarded = LocalLowBlock.FileImports(imports);
            foreach (var name in new[] { "CreateFileW", "DeleteFileW", "CopyFileW", "RemoveDirectoryW",
                "SetFileAttributesW", "ReplaceFileW", "MoveFileExW" })
                T.Check("locallow_managed_" + name, guarded.TryGetValue(name, out uint rva) && rva != 0);
            var file = imports.Single(i => i.Name == "CreateFileW");
            T.Check("locallow_duplicate_managed_write_refused",
                T.Throws<InvalidOperationException>(() => LocalLowBlock.FileImports(imports.Concat(new[] { file }).ToList())));
            file.Delay = true;
            T.Check("locallow_delayed_managed_write_refused",
                T.Throws<InvalidOperationException>(() => LocalLowBlock.FileImports(imports)));
            imports.RemoveAll(i => i.Name == "CreateFileW");
            T.Check("locallow_missing_managed_write_refused",
                T.Throws<InvalidOperationException>(() => LocalLowBlock.FileImports(imports)));

            // A protected path with a letter outside A-Z is blocked for the same path as the game spells it.
            var block2 = LocalLowBlock.BuildStubBlock("C:\\Fake\\\u00d6rt\\LocalLow\\Game", reals, Marshal.GetFunctionPointerForDelegate(mockSetErr));
            var cf2 = Marshal.GetDelegateForFunctionPointer<FakeCreateFileW>(block2.Entries[0]);
            lastErr = 0;
            h = cf2("C:\\Fake\\\u00d6rt\\LocalLow\\Game\\save.bin", 0x40000000u, 0u, IntPtr.Zero, 2u, 0x80u, IntPtr.Zero);
            T.Equal("locallow_non_ascii_blocked", new IntPtr(-1), h);
            T.Equal("locallow_non_ascii_err", 5u, lastErr);

            // Keep delegates alive until the test ends.
            GC.KeepAlive(mockSetErr); GC.KeepAlive(mockCf); GC.KeepAlive(mockDir);
            GC.KeepAlive(mockDel); GC.KeepAlive(mockMv); GC.KeepAlive(mockRep);
        }

        // ---- helpers ---------------------------------------------------------------------------------------------

        static string Managed => MembersTests.Meta("Managed");

        static string GameDir => Path.GetFullPath(Path.Combine(Managed, "..", ".."));

        static ReaderParameters Reader()
        {
            var resolver = new DefaultAssemblyResolver();
            resolver.AddSearchDirectory(Managed);
            resolver.AddSearchDirectory(MembersTests.Meta("BepInExCore"));
            return new ReaderParameters { AssemblyResolver = resolver };
        }

        static AssemblyDefinition ReadManaged(string file) => AssemblyDefinition.ReadAssembly(Path.Combine(Managed, file), Reader());

        static readonly Dictionary<string, AssemblyDefinition> Loaded = new Dictionary<string, AssemblyDefinition>(StringComparer.OrdinalIgnoreCase);

        static AssemblyDefinition LoadFromManaged(string file)
        {
            if (Loaded.TryGetValue(file, out var cached)) return cached;
            string path = Path.Combine(Managed, file);
            var asm = File.Exists(path) ? AssemblyDefinition.ReadAssembly(path, Reader()) : null;
            Loaded[file] = asm;
            return asm;
        }

        static string TempDir()
        {
            string dir = Path.Combine(Path.GetTempPath(), "rp-guard-" + Guid.NewGuid().ToString("N").Substring(0, 8));
            Directory.CreateDirectory(dir);
            return dir;
        }
    }
}
