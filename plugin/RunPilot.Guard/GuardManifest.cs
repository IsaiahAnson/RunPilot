using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using RunPilot.Core;

namespace RunPilot.Guard
{
    /// <summary>Declarative guard manifest (BepInEx\patchers\RunPilot\guard-manifest.json) that tells
    /// RunPilot.Guard which DLLs to patch, which Steam block packs and custom Cecil blocks to apply, which members
    /// to verify before boot, and whether to hook UnityPlayer's registry IAT.
    /// When no guard-manifest.json sits next to RunPilot.Guard.dll, DefaultRor2() is used so existing Risk of Rain 2
    /// profiles stay byte-for-byte compatible.</summary>
    public sealed class GuardManifest
    {
        public const string FileName = "guard-manifest.json";

        public string Game { get; }
        public bool RegistryBlock { get; }
        public string LocalLowRel { get; }
        public string[] TargetDlls { get; }
        public BlockRow[] Blocks { get; }
        public GameMember[] Members { get; }

        public GuardManifest(string game, bool registryBlock, string[] targetDlls, BlockRow[] blocks, GameMember[] members, string localLowRel = null)
        {
            Game = game ?? throw new ArgumentNullException(nameof(game));
            RegistryBlock = registryBlock;
            LocalLowRel = localLowRel;
            TargetDlls = targetDlls ?? new string[0];
            Blocks = blocks ?? new BlockRow[0];
            Members = members ?? new GameMember[0];
        }

        /// <summary>The built-in Risk of Rain 2 manifest, matching pre-multi-game RunPilot.Guard exactly.</summary>
        public static GuardManifest DefaultRor2()
        {
            return new GuardManifest(
                "ror2",
                true,
                new[] { "RoR2.dll", "Facepunch.Steamworks.dll" },
                CecilBlocks.Table,
                GameMembers.All.ToArray());
        }

        /// <summary>Loads guard-manifest.json from the directory holding guardDllPath, or DefaultRor2() when the file
        /// does not exist. Throws on unreadable or invalid manifests so Initialize fails dead.</summary>
        public static GuardManifest LoadNextTo(string guardDllPath)
        {
            if (string.IsNullOrEmpty(guardDllPath)) return DefaultRor2();
            string dir = Path.GetDirectoryName(guardDllPath);
            if (string.IsNullOrEmpty(dir)) return DefaultRor2();
            string path = Path.Combine(dir, FileName);
            if (!File.Exists(path)) return DefaultRor2();
            return Parse(File.ReadAllText(path));
        }

        /// <summary>Parses a guard-manifest.json payload. Strict fail-closed validation: unknown key, missing
        /// registryBlock or steamPacks, bad version, unknown pack,
        /// unknown block kind, invalid DLL filename, or a block targeting an assembly outside targetDlls throws
        /// FormatException (or JsonException for malformed JSON).</summary>
        public static GuardManifest Parse(string json)
        {
            if (!(Json.Parse(json) is JsonObject o))
                throw new FormatException("guard manifest must be a JSON object");

            long version = ReqInt(o, "version");
            if (version != 1)
                throw new FormatException("guard manifest version " + version + " isn't 1");

            string game = ReqStr(o, "game");

            // A key the guard doesn't know is refused, and the two keys that turn protection off are stated, never
            // left to a default: a misspelt or missing "steamPacks" would leave every Steam write unblocked.
            foreach (string key in o.Keys)
                if (Array.IndexOf(Keys, key) < 0)
                    throw new FormatException("guard manifest key '" + key + "' isn't one the guard knows");
            if (!(o["registryBlock"] is JsonBool rb))
                throw new FormatException("guard manifest 'registryBlock' must be stated, true or false");
            bool registryBlock = rb.Value;
            if (!o.Has("localLowRel"))
                throw new FormatException("guard manifest 'localLowRel' must be stated (null if the game has no LocalLow folder)");
            if (!(o["networkPacks"] is JsonArray))
                throw new FormatException("guard manifest 'networkPacks' must be stated, as an array of pack names ([] for none)");
            if (!(o["steamPacks"] is JsonArray))
                throw new FormatException("guard manifest 'steamPacks' must be stated, as an array of pack names ([] for none)");

            string localLowRel = null;
            if (o.Has("localLowRel") && !(o["localLowRel"] is JsonNull))
            {
                if (!(o["localLowRel"] is JsonString ll))
                    throw new FormatException("guard manifest 'localLowRel' must be a relative path string");
                LocalLowBlock.ValidateRel(ll.Value);
                localLowRel = ll.Value.Trim();
            }

            var targets = new List<string>();
            var targetSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            void AddTarget(string dll)
            {
                if (!SteamPacks.IsPlainDllName(dll))
                    throw new FormatException("guard manifest targetDll '" + dll + "' must be a plain .dll name");
                if (targetSet.Add(dll)) targets.Add(dll);
            }

            if (o.Has("targetDlls") && !(o["targetDlls"] is JsonNull))
            {
                if (!(o["targetDlls"] is JsonArray arr))
                    throw new FormatException("guard manifest 'targetDlls' must be an array of .dll names");
                foreach (var item in arr)
                {
                    if (!(item is JsonString s))
                        throw new FormatException("guard manifest 'targetDlls' entries must be strings");
                    AddTarget(s.Value.Trim());
                }
            }

            var blocks = new List<BlockRow>();
            if (o.Has("steamPacks") && !(o["steamPacks"] is JsonNull))
            {
                if (!(o["steamPacks"] is JsonArray packs))
                    throw new FormatException("guard manifest 'steamPacks' must be an array of pack names");
                foreach (var item in packs)
                {
                    if (!(item is JsonString s))
                        throw new FormatException("guard manifest 'steamPacks' entries must be strings");
                    var (asm, rows) = SteamPacks.Resolve(s.Value);
                    AddTarget(asm);
                    blocks.AddRange(rows);
                }
            }

            if (o.Has("networkPacks") && !(o["networkPacks"] is JsonNull))
            {
                if (!(o["networkPacks"] is JsonArray packs))
                    throw new FormatException("guard manifest 'networkPacks' must be an array of pack names");
                foreach (var item in packs)
                {
                    if (!(item is JsonString s))
                        throw new FormatException("guard manifest 'networkPacks' entries must be strings");
                    var (asm, rows) = SteamPacks.ResolveNetwork(s.Value);
                    AddTarget(asm);
                    blocks.AddRange(rows);
                }
            }

            if (o.Has("blocks") && !(o["blocks"] is JsonNull))
            {
                if (!(o["blocks"] is JsonArray rawBlocks))
                    throw new FormatException("guard manifest 'blocks' must be an array of objects");
                foreach (var item in rawBlocks)
                {
                    if (!(item is JsonObject b))
                        throw new FormatException("guard manifest 'blocks' entries must be objects");
                    OnlyKeys(b, BlockKeys, "block");
                    if (!(b["params"] is JsonArray))
                        throw new FormatException("block 'params' must be stated, as an array of parameter type names ([] for none)");
                    string asm = ReqStr(b, "asm");
                    if (!SteamPacks.IsPlainDllName(asm))
                        throw new FormatException("block asm '" + asm + "' must be a plain .dll name");
                    if (!targetSet.Contains(asm))
                        throw new FormatException("block targets '" + asm + "', which is not in targetDlls");
                    string type = ReqStr(b, "type");
                    string method = ReqStr(b, "method");
                    string kindName = ReqStr(b, "kind");
                    BlockKind kind = CecilBlocks.ParseWireName(kindName);
                    string[] parms = ParseParams(b, "params", allowWildcard: false);
                    blocks.Add(new BlockRow(asm, type, method, parms, kind));
                }
            }

            var members = new List<GameMember>();
            if (o.Has("members") && !(o["members"] is JsonNull))
            {
                if (!(o["members"] is JsonArray rawMembers))
                    throw new FormatException("guard manifest 'members' must be an array of objects");
                foreach (var item in rawMembers)
                {
                    if (!(item is JsonObject m))
                        throw new FormatException("guard manifest 'members' entries must be objects");
                    OnlyKeys(m, MemberKeys, "member");
                    string kind = ReqStr(m, "kind");
                    string asm = ReqStr(m, "assembly");
                    if (!SteamPacks.IsPlainDllName(asm))
                        throw new FormatException("member assembly '" + asm + "' must be a plain .dll name");
                    string type = ReqStr(m, "type");
                    string name = kind == "type" ? (m.Str("name") ?? "") : ReqStr(m, "name");
                    string[] parms = ParseParams(m, "params", allowWildcard: true);
                    members.Add(new GameMember(kind, asm, type, name, parms, FileName));
                }
            }

            return new GuardManifest(game, registryBlock, targets.ToArray(), blocks.ToArray(), members.ToArray(), localLowRel);
        }

        static readonly string[] Keys = { "version", "game", "registryBlock", "localLowRel", "targetDlls", "steamPacks", "networkPacks", "blocks", "members" };

        static readonly string[] BlockKeys = { "asm", "type", "method", "params", "kind" };
        static readonly string[] MemberKeys = { "kind", "assembly", "type", "name", "params" };

        static void OnlyKeys(JsonObject o, string[] known, string what)
        {
            foreach (string key in o.Keys)
                if (Array.IndexOf(known, key) < 0)
                    throw new FormatException(what + " key '" + key + "' isn't one the guard knows");
        }

        static long ReqInt(JsonObject o, string key)
        {
            if (o.Has(key) && o[key] is JsonNumber n && n.Value == Math.Floor(n.Value))
                return (long)n.Value;
            throw new FormatException("guard manifest '" + key + "' must be an integer");
        }

        static string ReqStr(JsonObject o, string key)
        {
            if (o.Has(key) && o[key] is JsonString s && !string.IsNullOrWhiteSpace(s.Value))
                return s.Value.Trim();
            throw new FormatException("guard manifest '" + key + "' must be a non-empty string");
        }

        static string[] ParseParams(JsonObject o, string key, bool allowWildcard)
        {
            if (!o.Has(key) || o[key] is JsonNull)
                return allowWildcard ? null : new string[0];
            if (allowWildcard && o[key] is JsonString s && s.Value == "*")
                return null;
            if (!(o[key] is JsonArray arr))
                throw new FormatException("guard manifest '" + key + "' must be an array of parameter type names");
            var result = new string[arr.Count];
            for (int i = 0; i < arr.Count; i++)
            {
                if (!(arr[i] is JsonString p) || string.IsNullOrWhiteSpace(p.Value))
                    throw new FormatException("guard manifest '" + key + "' entries must be non-empty strings");
                result[i] = p.Value.Trim();
            }
            return result;
        }
    }
}
