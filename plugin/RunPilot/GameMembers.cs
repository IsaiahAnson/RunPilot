using System.Collections.Generic;

namespace RunPilot
{
    /// <summary>One game or BepInEx member RunPilot binds by name. The guard, the plugin and the tests
    /// all compile this file, so it holds strings only.</summary>
    public sealed class GameMember
    {
        /// <summary>method, field, property, event or type.</summary>
        public readonly string Kind;

        /// <summary>The DLL's file name, such as RoR2.dll.</summary>
        public readonly string Assembly;

        /// <summary>The declaring type's full name; nested types are written Outer/Inner.</summary>
        public readonly string Type;

        public readonly string Name;

        /// <summary>Each parameter type's Cecil full name (System.String, System.UInt64, RoR2.PlatformID).
        /// Null means any overload.</summary>
        public readonly string[] Params;

        /// <summary>What RunPilot uses the member for.</summary>
        public readonly string Why;

        public GameMember(string Kind, string Assembly, string Type, string Name, string[] Params, string Why)
        {
            this.Kind = Kind;
            this.Assembly = Assembly;
            this.Type = Type;
            this.Name = Name;
            this.Params = Params;
            this.Why = Why;
        }
    }

    /// <summary>Every member RunPilot binds by name, checked against today's DLLs by the members suite.</summary>
    public static class GameMembers
    {
        public static readonly IReadOnlyList<GameMember> All = new GameMember[]
        {
            // The guard's Cecil blocks (CecilBlocks.Table), one row per overload, Params from today's DLLs.
            new GameMember("method", "RoR2.dll", "RoR2.Console", "SaveArchiveConVars", new string[0], "guard: skipped"),
            new GameMember("method", "RoR2.dll", "RoR2.AchievementSystemSteam", "AddAchievement", new[] { "System.String" }, "guard: skipped"),
            new GameMember("method", "RoR2.dll", "RoR2.MorgueManager", "OnClientGameOverGlobal", new[] { "RoR2.Run", "RoR2.RunReport" }, "guard: skipped"),
            new GameMember("method", "RoR2.dll", "RoR2.WeeklyRun", "ClientSubmitLeaderboardScore", new[] { "RoR2.RunReport" }, "guard: skipped"),
            new GameMember("method", "RoR2.dll", "RoR2.SteamworksRichPresenceManager", "SetKeyValue", new[] { "System.String", "System.String" }, "guard: skipped"),
            new GameMember("method", "RoR2.dll", "RoR2.SteamworksInviteManager", "SetKeyValue", new[] { "System.String", "System.String" }, "guard: skipped"),
            new GameMember("method", "RoR2.dll", "RoR2.RunReport", "Save", new[] { "RoR2.RunReport", "System.String" }, "guard: returns false"),
            new GameMember("method", "RoR2.dll", "RoR2.SteamworksRemoteStorageFileSystem", "OpenFileImpl", new[] { "Zio.UPath", "System.IO.FileMode", "System.IO.FileAccess", "System.IO.FileShare" }, "guard: ends the game on a write"),
            new GameMember("method", "RoR2.dll", "RoR2.SteamworksRemoteStorageFileSystem", "DeleteFileImpl", new[] { "Zio.UPath" }, "guard: ends the game"),
            new GameMember("method", "RoR2.dll", "RoR2.SaveSystem", "LoadUserProfiles", new string[0], "guard: ends the game unless armed on the lab"),
            new GameMember("method", "RoR2.dll", "RoR2.SaveSystem", "Save", new[] { "RoR2.UserProfile", "System.Boolean" }, "guard: ends the game unless armed on the lab"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Achievement", "Trigger", new[] { "System.Boolean" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Achievement", "Reset", new string[0], "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Achievements", "Reset", new[] { "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "StoreStats", new string[0], "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "Set", new[] { "System.String", "System.Int32", "System.Boolean" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "Set", new[] { "System.String", "System.Single", "System.Boolean" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "Add", new[] { "System.String", "System.Int32", "System.Boolean" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Stats", "ResetAll", new[] { "System.Boolean" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteStorage", "CreateFile", new[] { "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteStorage", "WriteString", new[] { "System.String", "System.String", "System.Text.Encoding" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteStorage", "WriteBytes", new[] { "System.String", "System.Byte[]" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "OpenWrite", new string[0], "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "WriteAllBytes", new[] { "System.Byte[]" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "WriteAllText", new[] { "System.String", "System.Text.Encoding" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "Delete", new string[0], "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "Forget", new string[0], "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.RemoteFile", "Share", new[] { "Facepunch.Steamworks.RemoteFile/ShareCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Leaderboard", "AddScore", new[] { "System.Boolean", "System.Int32", "System.Int32[]" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Leaderboard", "AddScore", new[] { "System.Boolean", "System.Int32", "System.Int32[]", "Facepunch.Steamworks.Leaderboard/AddScoreCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "Facepunch.Steamworks.Leaderboard", "AttachRemoteFile", new[] { "Facepunch.Steamworks.RemoteFile", "Facepunch.Steamworks.Leaderboard/AttachRemoteFileCallback", "Facepunch.Steamworks.Callbacks.FailureCallback" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "SetAchievement", new[] { "System.String" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "StoreStats", new string[0], "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "SetStat", new[] { "System.String", "System.Int32" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "SetStat0", new[] { "System.String", "System.Single" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "UpdateAvgRateStat", new[] { "System.String", "System.Single", "System.Double" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "IndicateAchievementProgress", new[] { "System.String", "System.UInt32", "System.UInt32" }, "guard: returns false"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "ResetAllStats", new[] { "System.Boolean" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "ClearAchievement", new[] { "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "UploadLeaderboardScore", new[] { "SteamNative.SteamLeaderboard_t", "SteamNative.LeaderboardUploadScoreMethod", "System.Int32", "System.Int32[]", "System.Int32", "System.Action`2<SteamNative.LeaderboardScoreUploaded_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUserStats", "AttachLeaderboardUGC", new[] { "SteamNative.SteamLeaderboard_t", "SteamNative.UGCHandle_t", "System.Action`2<SteamNative.LeaderboardUGCSet_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWrite", new[] { "System.String", "System.IntPtr", "System.Int32" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWriteAsync", new[] { "System.String", "System.IntPtr", "System.UInt32", "System.Action`2<SteamNative.RemoteStorageFileWriteAsyncComplete_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWriteStreamOpen", new[] { "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWriteStreamWriteChunk", new[] { "SteamNative.UGCFileWriteStreamHandle_t", "System.IntPtr", "System.Int32" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileWriteStreamClose", new[] { "SteamNative.UGCFileWriteStreamHandle_t" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileDelete", new[] { "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileForget", new[] { "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "FileShare", new[] { "System.String", "System.Action`2<SteamNative.RemoteStorageFileShareResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "SetSyncPlatforms", new[] { "System.String", "SteamNative.RemoteStoragePlatform" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "SetCloudEnabledForApp", new[] { "System.Boolean" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "CommitPublishedFileUpdate", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.Action`2<SteamNative.RemoteStorageUpdatePublishedFileResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "CreatePublishedFileUpdateRequest", new[] { "SteamNative.PublishedFileId_t" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "DeletePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageDeletePublishedFileResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "PublishVideo", new[] { "SteamNative.WorkshopVideoProvider", "System.String", "System.String", "System.String", "SteamNative.AppId_t", "System.String", "System.String", "SteamNative.RemoteStoragePublishedFileVisibility", "System.String[]", "System.Action`2<SteamNative.RemoteStoragePublishFileProgress_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "PublishWorkshopFile", new[] { "System.String", "System.String", "SteamNative.AppId_t", "System.String", "System.String", "SteamNative.RemoteStoragePublishedFileVisibility", "System.String[]", "SteamNative.WorkshopFileType", "System.Action`2<SteamNative.RemoteStoragePublishFileProgress_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "SetUserPublishedFileAction", new[] { "SteamNative.PublishedFileId_t", "SteamNative.WorkshopFileAction", "System.Action`2<SteamNative.RemoteStorageSetUserPublishedFileActionResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "SubscribePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageSubscribePublishedFileResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UnsubscribePublishedFile", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageUnsubscribePublishedFileResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileDescription", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileFile", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFilePreviewFile", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileSetChangeDescription", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileTags", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String[]" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileTitle", new[] { "SteamNative.PublishedFileUpdateHandle_t", "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdatePublishedFileVisibility", new[] { "SteamNative.PublishedFileUpdateHandle_t", "SteamNative.RemoteStoragePublishedFileVisibility" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UpdateUserPublishedItemVote", new[] { "SteamNative.PublishedFileId_t", "System.Boolean", "System.Action`2<SteamNative.RemoteStorageUpdateUserPublishedItemVoteResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamRemoteStorage", "UGCDownloadToLocation", new[] { "SteamNative.UGCHandle_t", "System.String", "System.UInt32", "System.Action`2<SteamNative.RemoteStorageDownloadUGCResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "CreateItem", new[] { "SteamNative.AppId_t", "SteamNative.WorkshopFileType", "System.Action`2<SteamNative.CreateItemResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "SubmitItemUpdate", new[] { "SteamNative.UGCUpdateHandle_t", "System.String", "System.Action`2<SteamNative.SubmitItemUpdateResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "DeleteItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.DeleteItemResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "SubscribeItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageSubscribePublishedFileResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "UnsubscribeItem", new[] { "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoteStorageUnsubscribePublishedFileResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "SetUserItemVote", new[] { "SteamNative.PublishedFileId_t", "System.Boolean", "System.Action`2<SteamNative.SetUserItemVoteResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "AddItemToFavorites", new[] { "SteamNative.AppId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.UserFavoriteItemsListChanged_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "RemoveItemFromFavorites", new[] { "SteamNative.AppId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.UserFavoriteItemsListChanged_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "AddDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.AddUGCDependencyResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "RemoveDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.PublishedFileId_t", "System.Action`2<SteamNative.RemoveUGCDependencyResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "AddAppDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.AppId_t", "System.Action`2<SteamNative.AddAppDependencyResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamUGC", "RemoveAppDependency", new[] { "SteamNative.PublishedFileId_t", "SteamNative.AppId_t", "System.Action`2<SteamNative.RemoveAppDependencyResult_t,System.Boolean>" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamScreenshots", "TriggerScreenshot", new string[0], "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamScreenshots", "WriteScreenshot", new[] { "System.IntPtr", "System.UInt32", "System.Int32", "System.Int32" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamScreenshots", "AddScreenshotToLibrary", new[] { "System.String", "System.String", "System.Int32", "System.Int32" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamScreenshots", "AddVRScreenshotToLibrary", new[] { "SteamNative.VRScreenshotType", "System.String", "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "SetUserStat", new[] { "SteamNative.CSteamID", "System.String", "System.Int32" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "SetUserStat0", new[] { "SteamNative.CSteamID", "System.String", "System.Single" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "UpdateUserAvgRateStat", new[] { "SteamNative.CSteamID", "System.String", "System.Single", "System.Double" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "SetUserAchievement", new[] { "SteamNative.CSteamID", "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "ClearUserAchievement", new[] { "SteamNative.CSteamID", "System.String" }, "guard: ends the game"),
            new GameMember("method", "Facepunch.Steamworks.dll", "SteamNative.SteamGameServerStats", "StoreUserStats", new[] { "SteamNative.CSteamID", "System.Action`2<SteamNative.GSStatsStored_t,System.Boolean>" }, "guard: ends the game"),
            // The fields the guard's injected IL reads.
            new GameMember("field", "RoR2.dll", "RoR2.RoR2Application", "cloudStorage", null, "guard: LoadUserProfiles check reads it"),
            new GameMember("field", "RoR2.dll", "RoR2.UserProfile", "fileSystem", null, "guard: Save check reads it"),
        };
    }
}
