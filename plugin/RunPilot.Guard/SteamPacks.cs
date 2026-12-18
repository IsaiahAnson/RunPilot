using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Guard
{
    /// <summary>Reusable Mono.Cecil block packs for common Unity Steamworks wrappers. A game's guard-manifest.json
    /// can reference a pack by name ("facepunch", "facepunch-v1", "facepunch-v2", "steamworks-net") or override the
    /// target assembly name with "pack:AssemblyName.dll" (for games that bundle Steamworks into a custom DLL).</summary>
    public static class SteamPacks
    {
        public static readonly string[] KnownPacks = { "facepunch", "facepunch-v1", "facepunch-v2", "steamworks-net" };

        /// <summary>Resolves a pack specification ("pack" or "pack:Target.dll") into its target DLL name and Cecil
        /// block rows. Throws FormatException for unknown packs or invalid assembly names.</summary>
        public static (string assembly, BlockRow[] rows) Resolve(string spec)
        {
            if (string.IsNullOrWhiteSpace(spec))
                throw new FormatException("steamPacks entry must be a non-empty pack name");
            string pack = spec.Trim();
            string asmOverride = null;
            int colon = pack.IndexOf(':');
            if (colon >= 0)
            {
                asmOverride = pack.Substring(colon + 1).Trim();
                pack = pack.Substring(0, colon).Trim();
                if (!IsPlainDllName(asmOverride))
                    throw new FormatException("steamPacks assembly override must be a plain .dll name, not '" + asmOverride + "'");
            }

            switch (pack.ToLowerInvariant())
            {
                case "facepunch":
                case "facepunch-v1":
                {
                    string asm = asmOverride ?? "Facepunch.Steamworks.dll";
                    return (asm, FacepunchV1(asm));
                }
                case "facepunch-v2":
                {
                    string asm = asmOverride ?? "Facepunch.Steamworks.Win64.dll";
                    return (asm, FacepunchV2(asm));
                }
                case "steamworks-net":
                {
                    string asm = asmOverride ?? "com.rlabrecque.steamworks.net.dll";
                    return (asm, SteamworksNet(asm));
                }
                default:
                    throw new FormatException("unknown steam pack '" + pack + "' (known: " + string.Join(", ", KnownPacks) + ")");
            }
        }

        /// <summary>Facepunch.Steamworks v1 (Facepunch.Steamworks.* + SteamNative.*), parameterized by assembly file.</summary>
        public static BlockRow[] FacepunchV1(string asm = "Facepunch.Steamworks.dll")
        {
            return new[]
            {
                new BlockRow(asm, "Facepunch.Steamworks.Achievement", "Trigger", new[] { "System.Boolean" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Facepunch.Steamworks.Achievement", "Reset", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.Achievements", "Reset", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.Stats", "StoreStats", new string[0], BlockKind.SkipFalse),
                new BlockRow(asm, "Facepunch.Steamworks.Stats", "Set", new[] { "System.String", "System.Int32", "System.Boolean" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Facepunch.Steamworks.Stats", "Set", new[] { "System.String", "System.Single", "System.Boolean" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Facepunch.Steamworks.Stats", "Add", new[] { "System.String", "System.Int32", "System.Boolean" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Facepunch.Steamworks.Stats", "ResetAll", new[] { "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteStorage", "CreateFile", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteStorage", "WriteString", new[] { "System.String", "System.String", "System.Text.Encoding" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteStorage", "WriteBytes", new[] { "System.String", "System.Byte[]" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteFile", "OpenWrite", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteFile", "WriteAllBytes", new[] { "System.Byte[]" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteFile", "WriteAllText", new[] { "System.String", "System.Text.Encoding" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteFile", "Delete", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteFile", "Forget", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.RemoteFile", "Share", new[] { "Facepunch.Steamworks.RemoteFile/ShareCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.Leaderboard", "AddScore", new[] { "System.Boolean", "System.Int32", "System.Int32[]" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.Leaderboard", "AddScore", new[] { "System.Boolean", "System.Int32", "System.Int32[]", "Facepunch.Steamworks.Leaderboard/AddScoreCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, BlockKind.KillAlways),
                new BlockRow(asm, "Facepunch.Steamworks.Leaderboard", "AttachRemoteFile", new[] { "Facepunch.Steamworks.RemoteFile", "Facepunch.Steamworks.Leaderboard/AttachRemoteFileCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUserStats", "SetAchievement", new[] { "System.String" }, BlockKind.SkipFalse),
                new BlockRow(asm, "SteamNative.SteamUserStats", "StoreStats", new string[0], BlockKind.SkipFalse),
                new BlockRow(asm, "SteamNative.SteamUserStats", "SetStat", new[] { "System.String", "System.Int32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "SteamNative.SteamUserStats", "SetStat0", new[] { "System.String", "System.Single" }, BlockKind.SkipFalse),
                new BlockRow(asm, "SteamNative.SteamUserStats", "UpdateAvgRateStat", new[] { "System.String", "System.Single", "System.Double" }, BlockKind.SkipFalse),
                new BlockRow(asm, "SteamNative.SteamUserStats", "IndicateAchievementProgress", new[] { "System.String", "System.UInt32", "System.UInt32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "SteamNative.SteamUserStats", "ResetAllStats", new[] { "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUserStats", "ClearAchievement", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUserStats", "UploadLeaderboardScore", new[] { "SteamNative.SteamLeaderboard_t", "SteamNative.LeaderboardUploadScoreMethod", "System.Int32", "System.Int32[]", "System.Int32", "System.Action`2<SteamNative.LeaderboardScoreUploaded_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUserStats", "AttachLeaderboardUGC", new[] { "SteamNative.SteamLeaderboard_t", "SteamNative.UGCHandle_t", "System.Action`2<SteamNative.LeaderboardUGCSet_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "FileWrite", new[] { "System.String", "System.IntPtr", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "FileWriteAsync", new[] { "System.String", "System.IntPtr", "System.UInt32", "System.Action`2<SteamNative.RemoteStorageFileWriteAsyncComplete_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "FileWriteStreamOpen", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "FileWriteStreamWriteChunk", new[] { "SteamNative.UGCFileWriteStreamHandle_t", "System.IntPtr", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "FileWriteStreamClose", new[] { "SteamNative.UGCFileWriteStreamHandle_t" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "FileDelete", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "FileForget", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "FileShare", new[] { "System.String", "System.Action`2<SteamNative.RemoteStorageFileShareResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "SetSyncPlatforms", new[] { "System.String", "SteamNative.RemoteStoragePlatform" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "SetCloudEnabledForApp", new[] { "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "CommitPublishedFileUpdate", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.Action`2<SteamNative.RemoteStorageUpdatePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "CreatePublishedFileUpdateRequest", new[] { "SteamNative.PublishedFileId_t" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "DeletePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageDeletePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "PublishVideo", new[] { "SteamNative.WorkshopVideoProvider", "System.String", "System.String", "System.String", "SteamNative.AppId_t", "System.String", "System.String", "SteamNative.RemoteStoragePublishedFileVisibility", "System.String[]", "System.Action`2<SteamNative.RemoteStoragePublishFileProgress_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "PublishWorkshopFile", new[] { "System.String", "System.String", "SteamNative.AppId_t", "System.String", "System.String", "SteamNative.RemoteStoragePublishedFileVisibility", "System.String[]", "SteamNative.WorkshopFileType", "System.Action`2<SteamNative.RemoteStoragePublishFileProgress_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "SetUserPublishedFileAction", new[] { "SteamNative.PublishedFileId_t", "SteamNative.WorkshopFileAction", "System.Action`2<SteamNative.RemoteStorageSetUserPublishedFileActionResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "SubscribePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageSubscribePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UnsubscribePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageUnsubscribePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UpdatePublishedFileDescription", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UpdatePublishedFileFile", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UpdatePublishedFilePreviewFile", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UpdatePublishedFileSetChangeDescription", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UpdatePublishedFileTags", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String[]" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UpdatePublishedFileTitle", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UpdatePublishedFileVisibility", new[] { "SteamNative.PublishedFileUpdateHandle_t", "SteamNative.RemoteStoragePublishedFileVisibility" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UpdateUserPublishedItemVote", new[] { "SteamNative.PublishedFileId_t", "System.Boolean", "System.Action`2<SteamNative.RemoteStorageUpdateUserPublishedItemVoteResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamRemoteStorage", "UGCDownloadToLocation", new[] { "SteamNative.UGCHandle_t", "System.String", "System.UInt32", "System.Action`2<SteamNative.RemoteStorageDownloadUGCResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "CreateItem", new[] { "SteamNative.AppId_t", "SteamNative.WorkshopFileType", "System.Action`2<SteamNative.CreateItemResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "SubmitItemUpdate", new[] { "SteamNative.UGCUpdateHandle_t", "System.String", "System.Action`2<SteamNative.SubmitItemUpdateResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "DeleteItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.DeleteItemResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "SubscribeItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageSubscribePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "UnsubscribeItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageUnsubscribePublishedFileResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "SetUserItemVote", new[] { "SteamNative.PublishedFileId_t", "System.Boolean", "System.Action`2<SteamNative.SetUserItemVoteResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "AddItemToFavorites", new[] { "SteamNative.AppId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.UserFavoriteItemsListChanged_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "RemoveItemFromFavorites", new[] { "SteamNative.AppId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.UserFavoriteItemsListChanged_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "AddDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.AddUGCDependencyResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "RemoveDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoveUGCDependencyResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "AddAppDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.AppId_t", "System.Action`2<SteamNative.AddAppDependencyResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamUGC", "RemoveAppDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.AppId_t", "System.Action`2<SteamNative.RemoveAppDependencyResult_t,System.Boolean>" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamScreenshots", "TriggerScreenshot", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamScreenshots", "WriteScreenshot", new[] { "System.IntPtr", "System.UInt32", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamScreenshots", "AddScreenshotToLibrary", new[] { "System.String", "System.String", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamScreenshots", "AddVRScreenshotToLibrary", new[] { "SteamNative.VRScreenshotType", "System.String", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamGameServerStats", "SetUserStat", new[] { "SteamNative.CSteamID", "System.String", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamGameServerStats", "SetUserStat0", new[] { "SteamNative.CSteamID", "System.String", "System.Single" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamGameServerStats", "UpdateUserAvgRateStat", new[] { "SteamNative.CSteamID", "System.String", "System.Single", "System.Double" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamGameServerStats", "SetUserAchievement", new[] { "SteamNative.CSteamID", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamGameServerStats", "ClearUserAchievement", new[] { "SteamNative.CSteamID", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "SteamNative.SteamGameServerStats", "StoreUserStats", new[] { "SteamNative.CSteamID", "System.Action`2<SteamNative.GSStatsStored_t,System.Boolean>" }, BlockKind.KillAlways),
            };
        }

        /// <summary>Facepunch.Steamworks v2 (Steamworks.* + ISteam*), verified against Facepunch.Steamworks.Win64.dll.</summary>
        public static BlockRow[] FacepunchV2(string asm = "Facepunch.Steamworks.Win64.dll")
        {
            return new[]
            {
                // High-level Steamworks.* wrappers
                new BlockRow(asm, "Steamworks.Data.Achievement", "Trigger", new[] { "System.Boolean" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.Data.Achievement", "Clear", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamUserStats", "StoreStats", new string[0], BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "SetStat", new[] { "System.String", "System.Int32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "SetStat", new[] { "System.String", "System.Single" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "AddStat", new[] { "System.String", "System.Int32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "AddStat", new[] { "System.String", "System.Single" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "IndicateAchievementProgress", new[] { "System.String", "System.Int32", "System.Int32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "ResetAll", new[] { "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileWrite", new[] { "System.String", "System.Byte[]" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileDelete", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileForget", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamScreenshots", "TriggerScreenshot", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamScreenshots", "WriteScreenshot", new[] { "System.Byte[]", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamScreenshots", "AddScreenshot", new[] { "System.String", "System.String", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamFriends", "SetRichPresence", new[] { "System.String", "System.String" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamMatchmaking", "CreateLobbyAsync", new[] { "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamMatchmaking", "JoinLobbyAsync", new[] { "Steamworks.SteamId" }, BlockKind.KillAlways),
                // Low-level ISteam* native interfaces
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "FileWrite", new[] { "System.String", "System.IntPtr", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "FileWriteAsync", new[] { "System.String", "System.IntPtr", "System.UInt32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "FileWriteStreamOpen", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "FileWriteStreamWriteChunk", new[] { "Steamworks.Data.UGCFileWriteStreamHandle_t", "System.IntPtr", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "FileWriteStreamClose", new[] { "Steamworks.Data.UGCFileWriteStreamHandle_t" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "FileDelete", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "FileForget", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "FileShare", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "SetSyncPlatforms", new[] { "System.String", "Steamworks.RemoteStoragePlatform" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamRemoteStorage", "SetCloudEnabledForApp", new[] { "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "SetAchievement", new[] { "System.String" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "StoreStats", new string[0], BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "SetStat", new[] { "System.String", "System.Int32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "SetStat", new[] { "System.String", "System.Single" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "UpdateAvgRateStat", new[] { "System.String", "System.Single", "System.Double" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "IndicateAchievementProgress", new[] { "System.String", "System.UInt32", "System.UInt32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "ResetAllStats", new[] { "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "ClearAchievement", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "UploadLeaderboardScore", new[] { "Steamworks.Data.SteamLeaderboard_t", "Steamworks.LeaderboardUploadScoreMethod", "System.Int32", "System.Int32[]", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUserStats", "AttachLeaderboardUGC", new[] { "Steamworks.Data.SteamLeaderboard_t", "Steamworks.Data.UGCHandle_t" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamScreenshots", "TriggerScreenshot", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamScreenshots", "WriteScreenshot", new[] { "System.IntPtr", "System.UInt32", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamScreenshots", "AddScreenshotToLibrary", new[] { "System.String", "System.String", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamScreenshots", "AddVRScreenshotToLibrary", new[] { "Steamworks.VRScreenshotType", "System.String", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUGC", "CreateItem", new[] { "Steamworks.AppId", "Steamworks.WorkshopFileType" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUGC", "SubmitItemUpdate", new[] { "Steamworks.Data.UGCUpdateHandle_t", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUGC", "DeleteItem", new[] { "Steamworks.Data.PublishedFileId" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUGC", "SubscribeItem", new[] { "Steamworks.Data.PublishedFileId" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUGC", "UnsubscribeItem", new[] { "Steamworks.Data.PublishedFileId" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUGC", "SetUserItemVote", new[] { "Steamworks.Data.PublishedFileId", "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUGC", "AddItemToFavorites", new[] { "Steamworks.AppId", "Steamworks.Data.PublishedFileId" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.ISteamUGC", "RemoveItemFromFavorites", new[] { "Steamworks.AppId", "Steamworks.Data.PublishedFileId" }, BlockKind.KillAlways),
            };
        }

        /// <summary>Steamworks.NET (com.rlabrecque.steamworks.net.dll).</summary>
        public static BlockRow[] SteamworksNet(string asm = "com.rlabrecque.steamworks.net.dll")
        {
            return new[]
            {
                new BlockRow(asm, "Steamworks.SteamUserStats", "SetAchievement", new[] { "System.String" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "StoreStats", new string[0], BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "SetStat", new[] { "System.String", "System.Int32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "SetStat", new[] { "System.String", "System.Single" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "UpdateAvgRateStat", new[] { "System.String", "System.Single", "System.Double" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "IndicateAchievementProgress", new[] { "System.String", "System.UInt32", "System.UInt32" }, BlockKind.SkipFalse),
                new BlockRow(asm, "Steamworks.SteamUserStats", "ResetAllStats", new[] { "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamUserStats", "ClearAchievement", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamUserStats", "UploadLeaderboardScore", new[] { "Steamworks.SteamLeaderboard_t", "Steamworks.ELeaderboardUploadScoreMethod", "System.Int32", "System.Int32[]", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamUserStats", "AttachLeaderboardUGC", new[] { "Steamworks.SteamLeaderboard_t", "Steamworks.UGCHandle_t" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileWrite", new[] { "System.String", "System.Byte[]", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileWriteAsync", new[] { "System.String", "System.Byte[]", "System.UInt32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileWriteStreamOpen", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileWriteStreamWriteChunk", new[] { "Steamworks.UGCFileWriteStreamHandle_t", "System.Byte[]", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileWriteStreamClose", new[] { "Steamworks.UGCFileWriteStreamHandle_t" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileDelete", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileForget", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "FileShare", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "SetSyncPlatforms", new[] { "System.String", "Steamworks.ERemoteStoragePlatform" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamRemoteStorage", "SetCloudEnabledForApp", new[] { "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamScreenshots", "TriggerScreenshot", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamScreenshots", "WriteScreenshot", new[] { "System.Byte[]", "System.UInt32", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
                new BlockRow(asm, "Steamworks.SteamScreenshots", "AddScreenshotToLibrary", new[] { "System.String", "System.String", "System.Int32", "System.Int32" }, BlockKind.KillAlways),
            };
        }

        /// <summary>Resolves a reusable multiplayer networking block pack ("photon-pun", "unity-ngo", "mirror"),
        /// with optional ":Assembly.dll" override.</summary>
        public static (string asm, BlockRow[] rows) ResolveNetwork(string packSpec)
        {
            if (string.IsNullOrWhiteSpace(packSpec))
                throw new FormatException("empty network pack name");
            string name = packSpec.Trim(), asmOverride = null;
            int colon = name.IndexOf(':');
            if (colon >= 0)
            {
                asmOverride = name.Substring(colon + 1).Trim();
                name = name.Substring(0, colon).Trim();
                if (!IsPlainDllName(asmOverride))
                    throw new FormatException("network pack assembly '" + asmOverride + "' must be a plain .dll filename");
            }
            switch (name.ToLowerInvariant())
            {
                case "photon-pun":
                {
                    string asm = asmOverride ?? "PhotonUnityNetworking.dll";
                    return (asm, PhotonPun(asm));
                }
                case "unity-ngo":
                {
                    string asm = asmOverride ?? "Unity.Netcode.Runtime.dll";
                    return (asm, UnityNgo(asm));
                }
                case "mirror":
                {
                    string asm = asmOverride ?? "Mirror.dll";
                    return (asm, Mirror(asm));
                }
                default:
                    throw new FormatException("unknown network pack '" + name + "' (expected photon-pun, unity-ngo, or mirror)");
            }
        }

        /// <summary>Photon Unity Networking v2 (PhotonUnityNetworking.dll): blocks cloud/master/region connect, room
        /// create/join, and lobby join while keeping offline singleplayer intact.</summary>
        public static BlockRow[] PhotonPun(string asm = "PhotonUnityNetworking.dll")
        {
            return new[]
            {
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "ConnectUsingSettings", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "ConnectUsingSettings", new[] { "Photon.Realtime.AppSettings", "System.Boolean" }, BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "ConnectToMaster", new[] { "System.String", "System.Int32", "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "ConnectToRegion", new[] { "System.String" }, BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "ConnectToBestCloudServer", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "CreateRoom", new[] { "System.String", "Photon.Realtime.RoomOptions", "Photon.Realtime.TypedLobby", "System.String[]" }, BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "JoinRoom", new[] { "System.String", "System.String[]" }, BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "JoinOrCreateRoom", new[] { "System.String", "Photon.Realtime.RoomOptions", "Photon.Realtime.TypedLobby", "System.String[]" }, BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "JoinRandomRoom", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "JoinLobby", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Photon.Pun.PhotonNetwork", "JoinLobby", new[] { "Photon.Realtime.TypedLobby" }, BlockKind.KillAlways),
            };
        }

        /// <summary>Only a loopback Unity Transport host with no transport peers can run.</summary>
        public static BlockRow[] UnityNgo(string asm = "Unity.Netcode.Runtime.dll")
        {
            return new[]
            {
                new BlockRow(asm, "Unity.Netcode.NetworkManager", "StartClient", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Unity.Netcode.NetworkManager", "StartServer", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Unity.Netcode.NetworkManager", "StartHost", new string[0], BlockKind.LocalHost),
                new BlockRow(asm, "Unity.Netcode.NetworkTransport", "InvokeOnTransportEvent",
                    new[] { "Unity.Netcode.NetworkEvent", "System.UInt64", "System.ArraySegment`1<System.Byte>", "System.Single" },
                    BlockKind.DenyPeer),
            };
        }

        /// <summary>Both host and server go through Listen. Preserve the branch that never starts the transport.</summary>
        public static BlockRow[] Mirror(string asm = "Mirror.dll")
        {
            return new[]
            {
                new BlockRow(asm, "Mirror.NetworkManager", "StartClient", new string[0], BlockKind.KillAlways),
                new BlockRow(asm, "Mirror.NetworkManager", "StartClient", new[] { "System.Uri" }, BlockKind.KillAlways),
                new BlockRow(asm, "Mirror.NetworkServer", "Listen", new[] { "System.Int32" }, BlockKind.DenyListener),
            };
        }

        internal static bool IsPlainDllName(string name)
        {
            if (string.IsNullOrWhiteSpace(name) || !name.EndsWith(".dll", StringComparison.OrdinalIgnoreCase)) return false;
            if (name.Length <= 4) return false;
            if (name.IndexOfAny(new[] { '/', '\\', ':', '*', '?', '"', '<', '>', '|' }) >= 0) return false;
            if (name.Contains("..")) return false;
            return true;
        }
    }
}
