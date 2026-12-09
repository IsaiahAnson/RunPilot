using System;
using System.Collections.Generic;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;

namespace RunPilot.Guard
{
    public enum BlockKind { Skip, SkipFalse, KillAlways, KillIfWrite, KillUnlessArmedLoad, KillUnlessArmedSave }

    /// <summary>One method the guard rewrites. Params are the overload's parameter types as Cecil full names.</summary>
    public sealed class BlockRow
    {
        public readonly string Asm, Type, Method;
        public readonly string[] Params;
        public readonly BlockKind Kind;

        public BlockRow(string asm, string type, string method, string[] parms, BlockKind kind)
        {
            Asm = asm;
            Type = type;
            Method = method;
            Params = parms;
            Kind = kind;
        }

        /// <summary>Type.Method: what reports and end-always kills name the row by.</summary>
        public string Name { get { return Type + "." + Method; } }
    }

    /// <summary>The Steam, save and achievement writers a lab game must never reach, rewritten in the target DLLs
    /// before they load. Every row's name and signature was checked against today's DLLs (Task 13, step 1); a row
    /// that no longer resolves ends the boot, so a game update can't silently reopen a path.</summary>
    public static class CecilBlocks
    {
        public static readonly BlockRow[] Table =
        {
            new BlockRow("RoR2.dll", "RoR2.Console", "SaveArchiveConVars", new string[0], BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.AchievementSystemSteam", "AddAchievement", new[] { "System.String" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.MorgueManager", "OnClientGameOverGlobal", new[] { "RoR2.Run", "RoR2.RunReport" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.WeeklyRun", "ClientSubmitLeaderboardScore", new[] { "RoR2.RunReport" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.SteamworksRichPresenceManager", "SetKeyValue", new[] { "System.String", "System.String" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.SteamworksInviteManager", "SetKeyValue", new[] { "System.String", "System.String" }, BlockKind.Skip),
            new BlockRow("RoR2.dll", "RoR2.RunReport", "Save", new[] { "RoR2.RunReport", "System.String" }, BlockKind.SkipFalse),
            new BlockRow("RoR2.dll", "RoR2.SteamworksRemoteStorageFileSystem", "OpenFileImpl", new[] { "Zio.UPath", "System.IO.FileMode", "System.IO.FileAccess", "System.IO.FileShare" }, BlockKind.KillIfWrite),
            new BlockRow("RoR2.dll", "RoR2.SteamworksRemoteStorageFileSystem", "DeleteFileImpl", new[] { "Zio.UPath" }, BlockKind.KillAlways),
            new BlockRow("RoR2.dll", "RoR2.SaveSystem", "LoadUserProfiles", new string[0], BlockKind.KillUnlessArmedLoad),
            new BlockRow("RoR2.dll", "RoR2.SaveSystem", "Save", new[] { "RoR2.UserProfile", "System.Boolean" }, BlockKind.KillUnlessArmedSave),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Achievement", "Trigger", new[] { "System.Boolean" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Achievement", "Reset", new string[0], BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Achievements", "Reset", new[] { "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "StoreStats", new string[0], BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "Set", new[] { "System.String", "System.Int32", "System.Boolean" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "Set", new[] { "System.String", "System.Single", "System.Boolean" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "Add", new[] { "System.String", "System.Int32", "System.Boolean" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "ResetAll", new[] { "System.Boolean" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteStorage", "CreateFile", new[] { "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteStorage", "WriteString", new[] { "System.String", "System.String", "System.Text.Encoding" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteStorage", "WriteBytes", new[] { "System.String", "System.Byte[]" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "OpenWrite", new string[0], BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "WriteAllBytes", new[] { "System.Byte[]" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "WriteAllText", new[] { "System.String", "System.Text.Encoding" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "Delete", new string[0], BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "Forget", new string[0], BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "Share", new[] { "Facepunch.Steamworks.RemoteFile/ShareCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Leaderboard", "AddScore", new[] { "System.Boolean", "System.Int32", "System.Int32[]" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Leaderboard", "AddScore", new[] { "System.Boolean", "System.Int32", "System.Int32[]", "Facepunch.Steamworks.Leaderboard/AddScoreCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "Facepunch.Steamworks.Leaderboard", "AttachRemoteFile", new[] { "Facepunch.Steamworks.RemoteFile", "Facepunch.Steamworks.Leaderboard/AttachRemoteFileCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "SetAchievement", new[] { "System.String" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "StoreStats", new string[0], BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "SetStat", new[] { "System.String", "System.Int32" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "SetStat0", new[] { "System.String", "System.Single" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "UpdateAvgRateStat", new[] { "System.String", "System.Single", "System.Double" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "IndicateAchievementProgress", new[] { "System.String", "System.UInt32", "System.UInt32" }, BlockKind.SkipFalse),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "ResetAllStats", new[] { "System.Boolean" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "ClearAchievement", new[] { "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "UploadLeaderboardScore", new[] { "SteamNative.SteamLeaderboard_t", "SteamNative.LeaderboardUploadScoreMethod", "System.Int32", "System.Int32[]", "System.Int32", "System.Action`2<SteamNative.LeaderboardScoreUploaded_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "AttachLeaderboardUGC", new[] { "SteamNative.SteamLeaderboard_t", "SteamNative.UGCHandle_t", "System.Action`2<SteamNative.LeaderboardUGCSet_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWrite", new[] { "System.String", "System.IntPtr", "System.Int32" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWriteAsync", new[] { "System.String", "System.IntPtr", "System.UInt32", "System.Action`2<SteamNative.RemoteStorageFileWriteAsyncComplete_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWriteStreamOpen", new[] { "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWriteStreamWriteChunk", new[] { "SteamNative.UGCFileWriteStreamHandle_t", "System.IntPtr", "System.Int32" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWriteStreamClose", new[] { "SteamNative.UGCFileWriteStreamHandle_t" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileDelete", new[] { "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileForget", new[] { "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileShare", new[] { "System.String", "System.Action`2<SteamNative.RemoteStorageFileShareResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "SetSyncPlatforms", new[] { "System.String", "SteamNative.RemoteStoragePlatform" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "SetCloudEnabledForApp", new[] { "System.Boolean" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "CommitPublishedFileUpdate", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.Action`2<SteamNative.RemoteStorageUpdatePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "CreatePublishedFileUpdateRequest", new[] { "SteamNative.PublishedFileId_t" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "DeletePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageDeletePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "PublishVideo", new[] { "SteamNative.WorkshopVideoProvider", "System.String", "System.String", "System.String", "SteamNative.AppId_t", "System.String", "System.String", "SteamNative.RemoteStoragePublishedFileVisibility", "System.String[]", "System.Action`2<SteamNative.RemoteStoragePublishFileProgress_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "PublishWorkshopFile", new[] { "System.String", "System.String", "SteamNative.AppId_t", "System.String", "System.String", "SteamNative.RemoteStoragePublishedFileVisibility", "System.String[]", "SteamNative.WorkshopFileType", "System.Action`2<SteamNative.RemoteStoragePublishFileProgress_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "SetUserPublishedFileAction", new[] { "SteamNative.PublishedFileId_t", "SteamNative.WorkshopFileAction", "System.Action`2<SteamNative.RemoteStorageSetUserPublishedFileActionResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "SubscribePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageSubscribePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UnsubscribePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageUnsubscribePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileDescription", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileFile", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFilePreviewFile", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileSetChangeDescription", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileTags", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String[]" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileTitle", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileVisibility", new[] { "SteamNative.PublishedFileUpdateHandle_t", "SteamNative.RemoteStoragePublishedFileVisibility" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdateUserPublishedItemVote", new[] { "SteamNative.PublishedFileId_t", "System.Boolean", "System.Action`2<SteamNative.RemoteStorageUpdateUserPublishedItemVoteResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UGCDownloadToLocation", new[] { "SteamNative.UGCHandle_t", "System.String", "System.UInt32", "System.Action`2<SteamNative.RemoteStorageDownloadUGCResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "CreateItem", new[] { "SteamNative.AppId_t", "SteamNative.WorkshopFileType", "System.Action`2<SteamNative.CreateItemResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "SubmitItemUpdate", new[] { "SteamNative.UGCUpdateHandle_t", "System.String", "System.Action`2<SteamNative.SubmitItemUpdateResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "DeleteItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.DeleteItemResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "SubscribeItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageSubscribePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "UnsubscribeItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageUnsubscribePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "SetUserItemVote", new[] { "SteamNative.PublishedFileId_t", "System.Boolean", "System.Action`2<SteamNative.SetUserItemVoteResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "AddItemToFavorites", new[] { "SteamNative.AppId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.UserFavoriteItemsListChanged_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "RemoveItemFromFavorites", new[] { "SteamNative.AppId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.UserFavoriteItemsListChanged_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "AddDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.AddUGCDependencyResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "RemoveDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoveUGCDependencyResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "AddAppDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.AppId_t", "System.Action`2<SteamNative.AddAppDependencyResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "RemoveAppDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.AppId_t", "System.Action`2<SteamNative.RemoveAppDependencyResult_t,System.Boolean>" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamScreenshots", "TriggerScreenshot", new string[0], BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamScreenshots", "WriteScreenshot", new[] { "System.IntPtr", "System.UInt32", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamScreenshots", "AddScreenshotToLibrary", new[] { "System.String", "System.String", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamScreenshots", "AddVRScreenshotToLibrary", new[] { "SteamNative.VRScreenshotType", "System.String", "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "SetUserStat", new[] { "SteamNative.CSteamID", "System.String", "System.Int32" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "SetUserStat0", new[] { "SteamNative.CSteamID", "System.String", "System.Single" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "UpdateUserAvgRateStat", new[] { "SteamNative.CSteamID", "System.String", "System.Single", "System.Double" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "SetUserAchievement", new[] { "SteamNative.CSteamID", "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "ClearUserAchievement", new[] { "SteamNative.CSteamID", "System.String" }, BlockKind.KillAlways),
            new BlockRow("Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "StoreUserStats", new[] { "SteamNative.CSteamID", "System.Action`2<SteamNative.GSStatsStored_t,System.Boolean>" }, BlockKind.KillAlways),
        };

        /// <summary>The kind's name in hello's guard.blocks and guard.json.</summary>
        public static string WireName(BlockKind kind)
        {
            switch (kind)
            {
                case BlockKind.Skip: return "skip";
                case BlockKind.SkipFalse: return "skip-false";
                case BlockKind.KillAlways: return "end-always";
                case BlockKind.KillIfWrite: return "end-if-write";
                case BlockKind.KillUnlessArmedLoad: return "end-unless-armed-load";
                case BlockKind.KillUnlessArmedSave: return "end-unless-armed-save";
                default: throw new ArgumentOutOfRangeException(nameof(kind));
            }
        }

        /// <summary>Rewrites every row of this assembly (matched by file name, such as RoR2.dll) and returns their
        /// names. Throws when a row doesn't resolve or doesn't fit its kind.</summary>
        public static List<string> Apply(AssemblyDefinition asm)
        {
            string file = asm.Name.Name + ".dll";
            var names = new List<string>();
            foreach (var row in Table.Where(r => string.Equals(r.Asm, file, StringComparison.OrdinalIgnoreCase)))
            {
                ApplyRow(asm, row);
                names.Add(row.Name);
            }
            return names;
        }

        /// <summary>Rewrites one row's method. Skip and SkipFalse replace the body (void and bool methods only); the
        /// other kinds put a prologue in front of the original first instruction.</summary>
        public static void ApplyRow(AssemblyDefinition asm, BlockRow row)
        {
            var module = asm.MainModule;
            var type = module.GetType(row.Type) ?? throw new InvalidOperationException("no type " + row.Type + " in " + row.Asm);
            var method = type.Methods.FirstOrDefault(m => m.Name == row.Method && m.Parameters.Select(p => p.ParameterType.FullName).SequenceEqual(row.Params))
                ?? throw new InvalidOperationException("no overload " + row.Name + "(" + string.Join(",", row.Params) + ") in " + row.Asm);
            if (!method.HasBody || method.Body.Instructions.Count == 0) throw new InvalidOperationException(row.Name + " has no body");
            string returns = method.ReturnType.FullName;

            switch (row.Kind)
            {
                case BlockKind.Skip:
                    if (returns != "System.Void") throw new InvalidOperationException(row.Name + " returns " + returns + "; skip needs void");
                    Replace(method, Instruction.Create(OpCodes.Ret));
                    break;

                case BlockKind.SkipFalse:
                    if (returns != "System.Boolean") throw new InvalidOperationException(row.Name + " returns " + returns + "; skip-false needs bool");
                    Replace(method, Instruction.Create(OpCodes.Ldc_I4_0), Instruction.Create(OpCodes.Ret));
                    break;

                case BlockKind.KillAlways:
                    Prepend(method, Instruction.Create(OpCodes.Ldstr, row.Name), Instruction.Create(OpCodes.Call, HookRef(module, "Kill", module.TypeSystem.String)));
                    break;

                case BlockKind.KillIfWrite:
                    // ldarg.3 is the FileAccess of an instance OpenFileImpl(UPath, FileMode, FileAccess, FileShare).
                    if (!method.HasThis || row.Params.Length < 3 || row.Params[2] != "System.IO.FileAccess")
                        throw new InvalidOperationException(row.Name + " has no FileAccess as its third parameter");
                    var original = method.Body.Instructions[0];
                    Prepend(method,
                        Instruction.Create(OpCodes.Ldarg_3),
                        Instruction.Create(OpCodes.Ldc_I4_2),
                        Instruction.Create(OpCodes.And),
                        Instruction.Create(OpCodes.Brfalse, original),
                        Instruction.Create(OpCodes.Ldstr, "steam-write"),
                        Instruction.Create(OpCodes.Call, HookRef(module, "Kill", module.TypeSystem.String)));
                    break;

                case BlockKind.KillUnlessArmedLoad:
                    var cloud = module.GetType("RoR2.RoR2Application")?.Fields.FirstOrDefault(f => f.Name == "cloudStorage" && f.IsStatic)
                        ?? throw new InvalidOperationException("no static RoR2.RoR2Application.cloudStorage");
                    Prepend(method,
                        Instruction.Create(OpCodes.Ldsfld, cloud),
                        Instruction.Create(OpCodes.Call, HookRef(module, "CheckLoad", module.TypeSystem.Object)));
                    break;

                case BlockKind.KillUnlessArmedSave:
                    // ldarg.1 is the UserProfile of an instance Save(UserProfile, bool); a null profile checks as null.
                    if (!method.HasThis || row.Params.Length < 1 || row.Params[0] != "RoR2.UserProfile")
                        throw new InvalidOperationException(row.Name + " has no UserProfile as its first parameter");
                    var fileSystem = module.GetType("RoR2.UserProfile")?.Fields.FirstOrDefault(f => f.Name == "fileSystem" && !f.IsStatic)
                        ?? throw new InvalidOperationException("no RoR2.UserProfile.fileSystem field");
                    var load = Instruction.Create(OpCodes.Ldfld, fileSystem);
                    var check = Instruction.Create(OpCodes.Call, HookRef(module, "CheckSave", module.TypeSystem.Object));
                    Prepend(method,
                        Instruction.Create(OpCodes.Ldarg_1),
                        Instruction.Create(OpCodes.Dup),
                        Instruction.Create(OpCodes.Brtrue, load),
                        Instruction.Create(OpCodes.Pop),
                        Instruction.Create(OpCodes.Ldnull),
                        Instruction.Create(OpCodes.Br, check),
                        load,
                        check);
                    break;

                default:
                    throw new InvalidOperationException("unknown block kind " + row.Kind);
            }
        }

        /// <summary>A call target in RunPilot.Guard's Hooks, built by hand: the reference names this guard's assembly
        /// and the module's own core types, so the target DLL gains one assembly reference and nothing else.</summary>
        internal static MethodReference HookRef(ModuleDefinition module, string name, params TypeReference[] parameters)
        {
            TypeReference returns = name == "Pong" ? module.TypeSystem.Int32 : module.TypeSystem.Void;
            var hooks = new TypeReference("RunPilot.Guard", "Hooks", module, GuardScope(module));
            var method = new MethodReference(name, returns, hooks) { HasThis = false };
            foreach (var p in parameters) method.Parameters.Add(new ParameterDefinition(p));
            return method;
        }

        static AssemblyNameReference GuardScope(ModuleDefinition module)
        {
            var name = typeof(Hooks).Assembly.GetName();
            var existing = module.AssemblyReferences.FirstOrDefault(r => r.Name == name.Name);
            if (existing != null) return existing;
            var reference = new AssemblyNameReference(name.Name, name.Version) { PublicKeyToken = name.GetPublicKeyToken() ?? new byte[0] };
            module.AssemblyReferences.Add(reference);
            return reference;
        }

        static void Replace(MethodDefinition method, params Instruction[] body)
        {
            var b = method.Body;
            b.ExceptionHandlers.Clear();
            b.Instructions.Clear();
            b.Variables.Clear();
            b.InitLocals = false;
            foreach (var ins in body) b.Instructions.Add(ins);
        }

        static void Prepend(MethodDefinition method, params Instruction[] prologue)
        {
            var il = method.Body.GetILProcessor();
            var first = method.Body.Instructions[0];
            foreach (var ins in prologue) il.InsertBefore(first, ins);
        }
    }
}
