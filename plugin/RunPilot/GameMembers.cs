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
        // Rows both the guard and the plugin bind, named so each binds the same row.
        public static readonly GameMember LoadUserProfiles = new GameMember("method", "RoR2.dll", "RoR2.SaveSystem", "LoadUserProfiles", new string[0],
            "guard: ends the game unless armed on the lab; cloud_redirect: checks the lab file system first");
        public static readonly GameMember CloudStorage = new GameMember("field", "RoR2.dll", "RoR2.RoR2Application", "cloudStorage", null,
            "guard: LoadUserProfiles check reads it; cloud_redirect sets it");
        public static readonly GameMember UserProfileFileSystem = new GameMember("field", "RoR2.dll", "RoR2.UserProfile", "fileSystem", null,
            "guard: Save check reads it; arming's sign-in check compares it");

        static readonly GameMember[] GuardRows =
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
            LoadUserProfiles,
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
            CloudStorage,
            UserProfileFileSystem,
        };

        /// <summary>Every row: the guard's, then the plugin's (PluginRows).</summary>
        public static readonly IReadOnlyList<GameMember> All = Join(GuardRows, PluginRows.All);

        static GameMember[] Join(GameMember[] a, GameMember[] b)
        {
            var all = new GameMember[a.Length + b.Length];
            a.CopyTo(all, 0);
            b.CopyTo(all, a.Length);
            return all;
        }
    }

    /// <summary>The members the plugin's arming and layers bind (Task 13b). The plugin binds through these rows,
    /// so the members suite and the guard's boot check verify exactly what it patches.</summary>
    public static class PluginRows
    {
        const string R = "RoR2.dll", U = "UnityEngine.CoreModule.dll", F = "Facepunch.Steamworks.dll", H = "com.unity.multiplayer-hlapi.Runtime.dll";
        static readonly string[] None = new string[0];
        static readonly string[] Str = { "System.String" };

        static GameMember M(string asm, string type, string name, string[] ps, string why) { return new GameMember("method", asm, type, name, ps, why); }
        static GameMember Fld(string type, string name, string why) { return new GameMember("field", R, type, name, null, why); }
        static GameMember Prop(string asm, string type, string name, string why) { return new GameMember("property", asm, type, name, null, why); }

        // cloud_redirect
        public static readonly GameMember SteamClientCtor = M(R, "RoR2.SteamworksClientManager", ".ctor", None, "cloud_redirect: postfix installs the lab cloud file system on every return");
        public static readonly GameMember SteamClient = Prop(R, "RoR2.SteamworksClientManager", "steamworksClient", "cloud_redirect: null after a failed Steam init");
        public static readonly GameMember SteamClientInstance = Prop(R, "RoR2.SteamworksClientManager", "instance", "cloud_redirect: the constructor must not have run before RunPilot");
        public static readonly GameMember SteamBuildId = Prop(F, "Facepunch.Steamworks.Client", "BuildId", "hello: game.buildId");

        // pins
        public static readonly GameMember PinProfileMain = M(R, "RoR2.LocalUserManager/UserProfileMainConVar", "SetString", Str, "pins: user_profile_main is the test profile");
        public static readonly GameMember PinWindowMode = M(R, "RoR2.SettingsConVars/WindowModeConVar", "SetString", Str, "pins: window_mode is Window");
        public static readonly GameMember PinResolution = M(R, "RoR2.SettingsConVars/ResolutionConVar", "SetString", Str, "pins: resolution is the session's size at 60 Hz");
        public static readonly GameMember PinFpsMax = M(R, "RoR2.SettingsConVars/FpsMaxConVar", "SetString", Str, "pins: fps_max is 60");
        public static readonly GameMember PinVSync = M(R, "RoR2.SettingsConVars/VSyncCountConVar", "SetString", Str, "pins: vsync_count is 0, or Unity ignores fps_max");
        public static readonly GameMember PinVolume = M(R, "RoR2.AudioManager/VolumeConVar", "SetString", Str, "pins: volume_master is 0");
        public static readonly GameMember ConVarName = Fld("RoR2.ConVar.BaseConVar", "name", "pins: which VolumeConVar is volume_master");
        public static readonly GameMember PinAudioFocused = M(R, "RoR2.AudioManager/AudioFocusedOnlyConVar", "SetString", Str, "pins: audio_focused_only is 1");

        // Shortcuts: what only makes the start faster. These are not in All, so neither the guard nor the member check stops the
        // lab when a game update takes one away: that part is left out and the game starts the slower way.
        public static readonly GameMember SplashStart = M(R, "RoR2.SplashScreenController", "Start", None, "shortcuts: the splash stays up while the game loads");
        public static readonly GameMember SplashFinish = M(R, "RoR2.SplashScreenController", "Finish", None, "shortcuts: its own clock doesn't end it");
        public static readonly GameMember StartLoadScene = M(R, "LoadHelper", "StartLoadSceneAdditiveAsync", Str, "shortcuts: the intro's scene isn't loaded");
        public static readonly GameMember IntroStart = M(R, "RoR2.IntroCutsceneController", "Start", None, "shortcuts: an intro that came up after all, to end it");
        public static readonly GameMember IntroFinish = M(R, "RoR2.IntroCutsceneController", "Finish", None, "shortcuts: ends that intro");
        public static readonly GameMember StartupSteps = M(R, "RoR2.InitDuringStartupPhaseAttribute", "Execute", new[] { "RoR2.GameInitPhase", "System.Int32" }, "shortcuts: the title waits for the steps after loading");
        public static readonly GameMember LateStartupPhase = Fld("RoR2.GameInitPhase", "PostProgressBar", "shortcuts: which start-up steps run after loading");
        // Not IsStaticDataReady: signing in builds the logbook twice, and the second call sets that flag while the first still works.
        public static readonly GameMember Logbook = Fld("RoR2.UI.LogBook.LogBookController", "availability", "shortcuts: the title waits for the logbook");
        public static readonly GameMember Available = Prop(R, "ResourceAvailability", "available", "shortcuts: whether the logbook is built");
        public static readonly GameMember AssetLoads = Prop("LegacyResourcesAPI.dll", "RoR2.LegacyResourcesAPI", "ActiveCount", "shortcuts: ready waits for the assets the last steps asked for");
        public static readonly GameMember PreloadSurvivors = M(R, "RoR2.Networking.NetworkPreloadManager", "PreloadSurvivors", new[] { "System.Boolean" }, "shortcuts: not every survivor is loaded ahead");
        public static readonly GameMember PreloadSurvivor = M(R, "RoR2.SurvivorDef", "PreloadAssets", new[] { "System.Boolean" }, "shortcuts: run.start loads its own ahead");
        const string LoadHelper = "RoR2.ContentManagement.AddressablesLoadHelper";
        public static readonly GameMember LoadSteps = M(R, LoadHelper, "Coroutine", new[] { "System.IProgress`1<System.Single>" }, "shortcuts: each helper asks for all its assets at once");
        public static readonly GameMember LoadsUnderWay = Fld(LoadHelper, "maxConcurrentOperations", "shortcuts: how many kinds of asset a helper asks for at a time");
        public static readonly GameMember LoadErrors = Prop("Unity.ResourceManager.dll", "UnityEngine.ResourceManagement.ResourceManager", "ExceptionHandler", "shortcuts: the handler its loads swap ends as it began");
        const string Pack = "RoR2BepInExPack.dll";
        public static readonly GameMember AttributeScan = M(Pack, "RoR2BepInExPack.VanillaFixes.SaferSearchableAttribute", "SaferScanAssembly", new[] { "System.Reflection.Assembly" }, "shortcuts: the pack's search for attributes asks a type for its own members only");
        public static readonly GameMember ConVarScan = M(Pack, "RoR2BepInExPack.VanillaFixes.FixConVar", "LoadAllConVars", None, "shortcuts: so does its search for console variables");
        public static readonly GameMember[] Faster =
        {
            SplashStart, SplashFinish, StartLoadScene, IntroStart, IntroFinish, StartupSteps, LateStartupPhase, Logbook, Available, AssetLoads,
            PreloadSurvivors, PreloadSurvivor, LoadSteps, LoadsUnderWay, LoadErrors, AttributeScan, ConVarScan,
        };

        // prefs_block
        public static readonly GameMember PrefsSetInt = M(U, "UnityEngine.PlayerPrefs", "SetInt", new[] { "System.String", "System.Int32" }, "prefs_block: skipped");
        public static readonly GameMember PrefsSetFloat = M(U, "UnityEngine.PlayerPrefs", "SetFloat", new[] { "System.String", "System.Single" }, "prefs_block: skipped");
        public static readonly GameMember PrefsSetString = M(U, "UnityEngine.PlayerPrefs", "SetString", new[] { "System.String", "System.String" }, "prefs_block: skipped");

        // bad_file_report
        public static readonly GameMember BadFileOutput = M(R, "RoR2.SaveSystem", "OutputBadFileResults", None, "bad_file_report: skipped");
        public static readonly GameMember BadFileResults = Fld("RoR2.SaveSystem", "badFileResults", "bad_file_report: the files it lists");
        public static readonly GameMember BadFileName = Fld("RoR2.LoadUserProfileOperationResult", "fileName", "bad_file_report: each file's name");

        // persist_redirect
        public static readonly GameMember PersistentDataPath = M(U, "UnityEngine.Application", "get_persistentDataPath", None, "persist_redirect: answers the run's persist folder");

        // lobby_block: explicit parameter types (JoinLobby has overloads)
        public static readonly GameMember[] LobbyBlock =
        {
            M(R, "RoR2.SteamworksLobbyManager", "JoinLobby", new[] { "RoR2.PlatformID" }, "lobby_block: skipped"),
            M(R, "RoR2.SteamworksLobbyManager", "JoinLobby", new[] { "RoR2.ConCommandArgs" }, "lobby_block: skipped"),
            M(R, "RoR2.SteamworksLobbyManager", "CreateLobby", None, "lobby_block: skipped"),
            M(R, "RoR2.SteamworksLobbyManager", "OnLobbyJoinRequested", new[] { "System.UInt64" }, "lobby_block: skipped"),
            M(R, "RoR2.SteamworksLobbyManager", "set_pendingSteamworksLobbyId", new[] { "RoR2.PlatformID" }, "lobby_block: skipped"),
            M(R, "RoR2.EOSLobbyManager", "CreateLobby", None, "lobby_block: skipped"),
            M(R, "RoR2.EOSLobbyManager", "JoinLobby", new[] { "RoR2.PlatformID" }, "lobby_block: skipped"),
            M(R, "RoR2.EOSLobbyManager", "JoinLobby", new[] { "Epic.OnlineServices.Lobby.LobbyDetails" }, "lobby_block: skipped"),
            M(R, "RoR2.EOSLobbyManager", "JoinLobby", new[] { "RoR2.ConCommandArgs" }, "lobby_block: skipped"),
            M(R, "RoR2.EOSLobbyManager", "OnJoinLobbyAccepted", new[] { "Epic.OnlineServices.Lobby.JoinLobbyAcceptedCallbackInfo&" }, "lobby_block: skipped"),
            M(R, "RoR2.EOSLobbyManager", "OnLobbyInviteAccepted", new[] { "Epic.OnlineServices.Lobby.LobbyInviteAcceptedCallbackInfo&" }, "lobby_block: skipped"),
            M(R, "RoR2.EOSLobbyManager", "OnSteamLobbyJoinRequested", new[] { "System.UInt64" }, "lobby_block: skipped"),
            M(R, "RoR2.SteamworksInviteManager", "OnInvitedToGame", new[] { "Facepunch.Steamworks.SteamFriend", "System.String" }, "lobby_block: skipped"),
            M(R, "RoR2.SteamworksInviteManager", "OnGameServerChangeRequested", new[] { "System.String", "System.String" }, "lobby_block: skipped"),
        };

        // console_filter
        public static readonly GameMember RunCmd = M(R, "RoR2.Console", "RunCmd", new[] { "RoR2.ConsoleInternalCommandArgs" }, "console_filter: prefix decides each command");
        public static readonly GameMember ConCommandCatalog = Fld("RoR2.Console", "concommandCatalog", "console_filter: finds a command's entry");
        public static readonly GameMember ConCommandAction = Fld("RoR2.Console/ConCommand", "action", "console_filter: the command's declaring assembly");
        public static readonly GameMember FindConVar = M(R, "RoR2.Console", "FindConVar", Str, "console_filter: a name with no command entry");
        public static readonly GameMember ArgsCommandName = Fld("RoR2.ConsoleInternalCommandArgs", "commandName", "console_filter: the command's name");
        public static readonly GameMember ArgsArgs = Fld("RoR2.ConsoleInternalCommandArgs", "args", "console_filter: the command's arguments");

        // cursor
        public static readonly GameMember CursorEventSystem = M(R, "RoR2.MPEventSystemManager", "Update", None, "cursor: transpiler replaces its one lockState write");
        public static readonly GameMember CursorApplication = M(R, "RoR2.RoR2Application", "UpdateCursorState", None, "cursor: transpiler replaces its one lockState write");
        public static readonly GameMember CursorSetLock = M(U, "UnityEngine.Cursor", "set_lockState", new[] { "UnityEngine.CursorLockMode" }, "cursor: the write the transpiler replaces");

        // arming's sign-in check
        public static readonly GameMember UserSignIn = new GameMember("event", R, "RoR2.LocalUserManager", "onUserSignIn", null, "arming: the sign-in check");
        public static readonly GameMember FirstLocalUser = M(R, "RoR2.LocalUserManager", "GetFirstLocalUser", None, "arming: the sign-in check");
        public static readonly GameMember LocalUserProfile = Prop(R, "RoR2.LocalUser", "userProfile", "arming: the sign-in check");
        public static readonly GameMember UserProfileName = Fld("RoR2.UserProfile", "name", "hello: testProfile.name");

        // Task 14: readiness, the lobby watchdog, the pump and console.run
        const string Menu = "RoR2.UI.MainMenu.MainMenuController", Dialog = "RoR2.UI.SimpleDialogBox", App = "RoR2.RoR2Application";
        public static readonly GameMember MenuInstance = Fld(Menu, "instance", "readiness: the main menu");
        public static readonly GameMember MenuCurrentScreen = Fld(Menu, "currentMenuScreen", "readiness: the title screen is up");
        public static readonly GameMember MenuTitleScreen = Fld(Menu, "titleMenuScreen", "readiness: the title screen is up");
        public static readonly GameMember DialogInstances = Fld(Dialog, "instancesList", "readiness: no dialog is open");
        public static readonly GameMember DialogHeader = Fld(Dialog, "headerLabel", "readiness: an open dialog's text");
        public static readonly GameMember DialogDescription = Fld(Dialog, "descriptionLabel", "readiness: an open dialog's text");
        public static readonly GameMember AppLoadFinished = Prop(R, App, "loadFinished", "readiness: loading finished");
        public static readonly GameMember AppMainMenuInitialized = Prop(R, App, "IsMainMenuInitialized", "readiness: the main menu is initialized");
        public static readonly GameMember AppFixedUpdate = new GameMember("event", R, App, "onFixedUpdate", null, "pump: the tick clock");
        public static readonly GameMember AppSinglePlayer = Prop(R, App, "isInSinglePlayer", "lobby watchdog and mutating commands: single player");
        public static readonly GameMember LobbyIsInLobby = Prop(R, "RoR2.LobbyManager", "isInLobby", "lobby watchdog: the base member covers Steam and EOS");
        public static readonly GameMember LobbyManagerField = Fld("RoR2.PlatformSystems", "lobbyManager", "lobby watchdog and hello.lobbyManager");
        public static readonly GameMember RunInstance = Prop(R, "RoR2.Run", "instance", "lobby watchdog, stage and needs: a run exists");
        public static readonly GameMember RunStopwatch = M(R, "RoR2.Run", "GetRunStopwatch", None, "events: gt is the run stopwatch");
        public static readonly GameMember PreGameInstance = Prop(R, "RoR2.PreGameController", "instance", "stage: lobby (character select)");
        public static readonly GameMember PauseIsPaused = Fld("RoR2.PauseManager", "isPaused", "health and game.status: paused");
        public static readonly GameMember ClientActive = Prop(H, "UnityEngine.Networking.NetworkClient", "active", "lobby watchdog: a network client is active");
        public static readonly GameMember ConsoleInstance = Prop(R, "RoR2.Console", "instance", "console.run");
        public static readonly GameMember ConsoleSubmit = M(R, "RoR2.Console", "SubmitCmd", new[] { "RoR2.Console/CmdSender", "System.String", "System.Boolean" }, "console.run: sends as the first local user, as the game's console does");
        public static readonly GameMember ConsoleLogReceived = new GameMember("event", R, "RoR2.Console", "onLogReceived", null, "console.run: the lines a command printed");
        public static readonly GameMember ConsoleLogMessage = Fld("RoR2.Console/Log", "message", "console.run: a line's text");
        public static readonly GameMember ConsoleSenderCtor = M(R, "RoR2.Console/CmdSender", ".ctor", new[] { "RoR2.LocalUser" }, "console.run: the sender (its network user, if any, comes with it)");
        public static readonly GameMember LocalUserBody = Prop(R, "RoR2.LocalUser", "cachedBody", "needs: the player has a body");

        // walker (v0.2): the game's ground node graph through a navigation agent, and what act can walk to and use
        const string Nav = "RoR2.Navigation.BroadNavigationSystem", Agent = Nav + "/Agent", AgentOut = Nav + "/AgentOutput", Purchase = "RoR2.PurchaseInteraction";
        public static readonly GameMember NavSystem = Fld("RoR2.CharacterAI.BaseAI", "nodeGraphNavigationSystem", "walker: the ground navigation system");
        public static readonly GameMember NavRequestAgent = M(R, Nav, "RequestAgent", null, "walker: an agent per walk");
        public static readonly GameMember NavReturnAgent = M(R, Nav, "ReturnAgent", null, "walker: given back when the walk ends");
        public static readonly GameMember AgentEnabled = Prop(R, Agent, "enabled", "walker: the agent computes paths only while enabled");
        public static readonly GameMember AgentCurrent = Prop(R, Agent, "currentPosition", "walker: where the body is");
        public static readonly GameMember AgentGoal = Prop(R, Agent, "goalPosition", "walker: where it is going");
        public static readonly GameMember AgentSpeed = Prop(R, Agent, "maxWalkSpeed", "walker: paths planned at sprint speed");
        public static readonly GameMember AgentJumpHeight = Prop(R, Agent, "maxJumpHeight", "walker: a bold plan asks for a higher jump");
        public static readonly GameMember BodyJumpHeight = Prop(R, "RoR2.CharacterBody", "maxJumpHeight", "walker: the honest jump height");
        public static readonly GameMember BodyJumpCount = Prop(R, "RoR2.CharacterBody", "maxJumpCount", "walker: air jump capacity");
        public static readonly GameMember MotorJumpCount = Fld("RoR2.CharacterMotor", "jumpCount", "walker: jumps already consumed");
        public static readonly GameMember BodyJumpPower = Prop(R, "RoR2.CharacterBody", "jumpPower", "walker: whether a jump link needs a boost");
        public static readonly GameMember BodyMoveSpeed = Prop(R, "RoR2.CharacterBody", "moveSpeed", "walker: paths are planned at sprint speed");
        public static readonly GameMember BodyLevel = Prop(R, "RoR2.CharacterBody", "level", "autopilot: saves up for a chest only below the ready level");
        public static readonly GameMember StageInstance = Prop(R, "RoR2.Stage", "instance", "autopilot: the loot budget counts from the stage's start");
        public static readonly GameMember StageEntryTime = Prop(R, "RoR2.Stage", "entryTime", "autopilot: when this stage started");
        public static readonly GameMember TimeStampSince = Prop(R, "RoR2.Run/FixedTimeStamp", "timeSince", "autopilot: seconds since the stage started");
        const string Graph = "RoR2.Navigation.NodeGraph", PathReq = Graph + "/PathRequest";
        public static readonly GameMember SceneInfoInstance = Prop(R, "RoR2.SceneInfo", "instance", "walker: the stage's node graphs");
        public static readonly GameMember SceneInfoGraph = M(R, "RoR2.SceneInfo", "GetNodeGraph", null, "walker: the ground graph, for path left");
        public static readonly GameMember GraphComputePath = M(R, Graph, "ComputePath", null, "walker: path left to the goal");
        public static readonly GameMember GraphNodePosition = M(R, Graph, "GetNodePosition", null, "walker: where a waypoint is");
        public static readonly GameMember GraphNodesInRange = M(R, Graph, "FindNodesInRange", new[] { "UnityEngine.Vector3", "System.Single", "System.Single", "RoR2.HullMask" }, "walker: a route start it can reach");
        public static readonly GameMember PathReqStart = Fld(PathReq, "startPos", "walker: path left");
        public static readonly GameMember PathReqEnd = Fld(PathReq, "endPos", "walker: path left");
        public static readonly GameMember PathReqHull = Fld(PathReq, "hullClassification", "walker: path left");
        public static readonly GameMember PathReqJump = Fld(PathReq, "maxJumpHeight", "walker: path left");
        public static readonly GameMember PathReqSlope = Fld(PathReq, "maxSlope", "walker: path left");
        public static readonly GameMember PathReqSpeed = Fld(PathReq, "maxSpeed", "walker: path left");
        public static readonly GameMember PathReqPath = Fld(PathReq, "path", "walker: path left");
        public static readonly GameMember PathTaskReachable = Fld("RoR2.Navigation.PathTask", "wasReachable", "walker: whether the path exists");
        public static readonly GameMember PathCtor = M(R, "RoR2.Path", ".ctor", new[] { Graph }, "walker: a path buffer for path left");
        public static readonly GameMember PathReqCtor = M(R, PathReq, ".ctor", None, "walker: path left");
        public static readonly GameMember PathCount = Prop(R, "RoR2.Path", "waypointsCount", "walker: path left");
        public static readonly GameMember PathItem = Prop(R, "RoR2.Path", "Item", "walker: path left");
        public static readonly GameMember PathDispose = M(R, "RoR2.Path", "Dispose", None, "walker: the path buffer goes back");
        public static readonly GameMember WaypointNode = Fld("RoR2.Path/Waypoint", "nodeIndex", "walker: path left");
        public static readonly GameMember BodyHull = Fld("RoR2.CharacterBody", "hullClassification", "walker: path left");
        public static readonly GameMember AgentSlope = Prop(R, Agent, "maxSlopeAngle", "walker: path left");
        public static readonly GameMember BodySprintMult = Fld("RoR2.CharacterBody", "sprintingSpeedMultiplier", "walker: sprint speed");
        public static readonly GameMember AgentOutput = Prop(R, Agent, "output", "walker: the next waypoint and jump");
        public static readonly GameMember AgentConfigure = M(R, Agent, "ConfigureFromBody", null, "walker: the body's hull and jump height");
        public static readonly GameMember AgentInvalidate = M(R, Agent, "InvalidatePath", null, "walker: a new path when stuck");
        public static readonly GameMember AgentNext = Prop(R, AgentOut, "nextPosition", "walker: the next waypoint");
        public static readonly GameMember AgentJump = Prop(R, AgentOut, "desiredJumpVelocity", "walker: when to tap jump");
        public static readonly GameMember AgentReachable = Prop(R, AgentOut, "targetReachable", "walker: no path to the goal");
        public static readonly GameMember BodyFlying = Prop(R, Body, "isFlying", "autopilot: distinguish flying targets from tall bodies");
        public static readonly GameMember BodyFootPosition = Prop(R, Body, "footPosition", "walker: the body's position on the ground");
        public static readonly GameMember BodyMotor = Prop(R, Body, "characterMotor", "walker: grounded before a jump tap");
        public static readonly GameMember BankMove = Fld("RoR2.InputBankTest", "moveVector", "walker: confirm the direction before Mini Blink");
        public static readonly GameMember MotorGrounded = Prop(R, "RoR2.CharacterMotor", "isGrounded", "walker: grounded before a jump tap");
        public static readonly GameMember DriverFindBest = M(R, "RoR2.InteractionDriver", "FindBestInteractableObject", None, "interact: what the interact button would use now");
        public static readonly GameMember DriverInteractor = Prop(R, "RoR2.InteractionDriver", "interactor", "interact: the player's interactor");
        public static readonly GameMember InteractorRange = Fld("RoR2.Interactor", "maxInteractionDistance", "interact: how close the walk must end");
        public static readonly GameMember PurchaseCost = Fld(Purchase, "cost", "targets: nearest_chest must be affordable");
        public static readonly GameMember PurchaseCostType = Fld(Purchase, "costType", "targets: nearest_chest costs money");
        public static readonly GameMember PurchaseAvailable = Fld(Purchase, "available", "targets: a chest that is still closed");
        public static readonly GameMember PurchaseInteractability = M(R, Purchase, "GetInteractability", null, "interact: the target can be used now");
        public static readonly GameMember PurchaseAffordable = M(R, Purchase, "CanBeAffordedByInteractor", null, "targets: nearest_chest must be affordable");
        public static readonly GameMember PickupType = new GameMember("type", R, "RoR2.GenericPickupController", null, null, "targets: nearest_pickup");
        public static readonly GameMember TeleporterInstance = Prop(R, Tp, "instance", "targets: teleporter");
        public static readonly GameMember InstanceList = M(R, "RoR2.InstanceTracker", "GetInstancesList", null, "targets: every chest and pickup in the scene");

        // autopilot (v0.2): what it reads to choose a goal; it writes only VirtualInput
        const string Bull = "RoR2.BullseyeSearch", Skills = "RoR2.SkillLocator";
        public static readonly GameMember BullRefresh = M(R, Bull, "RefreshCandidates", None, "autopilot: enemies in sight");
        public static readonly GameMember BullFilterOut = M(R, Bull, "FilterOutGameObject", null, "autopilot: not the player");
        public static readonly GameMember BullResults = M(R, Bull, "GetResults", None, "autopilot: enemies, nearest first");
        public static readonly GameMember BullLoS = Fld(Bull, "filterByLoS", "autopilot: only enemies it can see");
        public static readonly GameMember BullTeams = Fld(Bull, "teamMaskFilter", "autopilot: enemy teams only");
        public static readonly GameMember EnemyTeams = M(R, "RoR2.TeamMask", "GetEnemyTeams", null, "autopilot: enemy teams only");
        public static readonly GameMember HasTeam = M(R, "RoR2.TeamMask", "HasTeam", new[] { "RoR2.TeamIndex" }, "autopilot: no friendly projectiles in its watch");
        public static readonly GameMember ProjectileTeam = Prop(R, "RoR2.Projectile.ProjectileController", "teamFilter", "autopilot: whose projectile it is, also after its shooter died");
        public static readonly GameMember FilterTeam = Prop(R, "RoR2.TeamFilter", "teamIndex", "autopilot: the projectile's team");
        public static readonly GameMember HealthFraction = Prop(R, "RoR2.HealthComponent", "combinedHealthFraction", "autopilot: retreat when low");
        public static readonly GameMember SkillSecondary = Fld(Skills, "secondary", "autopilot: fires when ready");
        public static readonly GameMember SkillUtility = Fld(Skills, "utility", "autopilot: used to get away");
        public static readonly GameMember SkillSpecial = Fld(Skills, "special", "autopilot: fires when ready");
        public static readonly GameMember SkillIsReady = M(R, "RoR2.GenericSkill", "IsReady", None, "autopilot: a skill has a stock");
        public static readonly GameMember TpIdle = Prop(R, Tp, "isIdle", "autopilot: the teleporter can be started");
        public static readonly GameMember TpIdleToCharging = Prop(R, Tp, "isIdleToCharging", "autopilot: the teleporter is starting");
        public static readonly GameMember TpCharging = Prop(R, Tp, "isCharging", "autopilot: stay in the zone");
        public static readonly GameMember TpCharged = Prop(R, Tp, "isCharged", "autopilot: leave");
        public static readonly GameMember TpFinal = Prop(R, Tp, "isInFinalSequence", "autopilot: leaving");
        public static readonly GameMember TpZone = Prop(R, Tp, "holdoutZoneController", "autopilot: the charging zone");
        public static readonly GameMember ZoneHasBody = M(R, "RoR2.HoldoutZoneController", "IsBodyInChargingRadius", null, "autopilot: in the charging zone");
        public static readonly GameMember RunStageClears = Fld("RoR2.Run", "stageClearCount", "autopilot: until a stage number");
        // fight movement: the game's own local navigator keeps the body off walls and cliffs while it strafes
        const string LocalNav = "RoR2.LocalNavigator";
        public static readonly GameMember LocalNavCtor = M(R, LocalNav, ".ctor", None, "autopilot: fight movement");
        public static readonly GameMember LocalNavSetBody = M(R, LocalNav, "SetBody", null, "autopilot: whose movement it plans");
        public static readonly GameMember LocalNavUpdate = M(R, LocalNav, "Update", null, "autopilot: plans the next move");
        public static readonly GameMember LocalNavTarget = Fld(LocalNav, "targetPosition", "autopilot: where the strafe heads");
        public static readonly GameMember LocalNavCliff = Fld(LocalNav, "allowWalkOffCliff", "autopilot: never strafe off a cliff");
        public static readonly GameMember LocalNavObstructed = Fld(LocalNav, "wasObstructedLastUpdate", "autopilot: turn round at a wall or cliff");
        public static readonly GameMember LocalNavMove = Prop(R, LocalNav, "moveVector", "autopilot: the planned move");
        public static readonly GameMember LocalNavJump = Prop(R, LocalNav, "jumpSpeed", "autopilot: jump when walking gets nowhere");
        public static readonly GameMember ZoneRadius = Prop(R, "RoR2.HoldoutZoneController", "currentRadius", "autopilot: stay inside the teleporter zone");

        // events (Task 17): every PROTOCOL §5 source, subscribed through these rows
        const string Gem = "RoR2.GlobalEventManager", Tp = "RoR2.TeleporterInteraction", Inv = "RoR2.Inventory", Body = "RoR2.CharacterBody";
        static GameMember Ev(string type, string name, string why) { return new GameMember("event", R, type, name, null, why); }
        public static readonly GameMember HudShouldDisplay = new GameMember("event", R, "RoR2.UI.HUD", "shouldHudDisplay", null, "capture: hides the HUD for a HUD-off picture");
        public static readonly GameMember FadeAmount = M(R, "RoR2.FadeToBlackManager", "GetFadeAmount", None, "capture: a saved picture waits for the fade to black");
        public static readonly GameMember CharacterDeathServer = Ev(Gem, "onCharacterDeathServer", "events: character.death");
        public static readonly GameMember ServerDamageDealt = Ev(Gem, "onServerDamageDealt", "events: damage.player and damage.summary");
        public static readonly GameMember CharacterLevelUp = Ev(Gem, "onCharacterLevelUp", "events: player.levelup");
        public static readonly GameMember CharacterPickupItem = Ev(Gem, "onCharacterPickupItem", "events: item.pickup");
        public static readonly GameMember InteractionsGlobal = Ev(Gem, "OnInteractionsGlobal", "events: interact");
        public static readonly GameMember TeleporterBeginCharging = Ev(Tp, "onTeleporterBeginChargingGlobal", "events: teleporter.state charging");
        public static readonly GameMember TeleporterCharged = Ev(Tp, "onTeleporterChargedGlobal", "events: teleporter.state charged");
        public static readonly GameMember TeleporterFinish = Ev(Tp, "onTeleporterFinishGlobal", "events: teleporter.state finished");
        public static readonly GameMember InventoryChangedGlobal = Ev(Inv, "onInventoryChangedGlobal", "events: inventory.changed");
        public static readonly GameMember InventoryCountPermanent = M(R, Inv, "GetItemCountPermanent", new[] { "RoR2.ItemIndex" }, "events: inventory.changed counts");
        public static readonly GameMember InventoryAcquisitionOrder = Fld(Inv, "itemAcquisitionOrder", "events: inventory.changed: the items an inventory holds");
        public static readonly GameMember PurchaseGlobalServer = Ev("RoR2.PurchaseInteraction", "onPurchaseGlobalServer", "events: purchase (both arguments are pool rentals, copied at once)");
        public static readonly GameMember RunStartGlobal = Ev("RoR2.Run", "onRunStartGlobal", "events: run.start");
        public static readonly GameMember RunDestroyGlobal = Ev("RoR2.Run", "onRunDestroyGlobal", "events: run.end");
        public static readonly GameMember ServerGameOver = Ev("RoR2.Run", "onServerGameOver", "events: run.gameover");
        public static readonly GameMember StageStartGlobal = Ev("RoR2.Stage", "onStageStartGlobal", "events: stage.start");
        public static readonly GameMember ServerStageComplete = Ev("RoR2.Stage", "onServerStageComplete", "events: stage.complete");
        public static readonly GameMember SceneDefChanged = Ev("RoR2.SceneCatalog", "onMostRecentSceneDefChanged", "events: scene.changed");
        public static readonly GameMember ChatChanged = Ev("RoR2.Chat", "onChatChanged", "events: chat");
        public static readonly GameMember ChatLog = Prop(R, "RoR2.Chat", "readOnlyLog", "events: chat: the newest line");
        public static readonly GameMember BuffFirstStackGained = Ev(Body, "onBuffFirstStackGained", "events: buff.added (player only)");
        public static readonly GameMember BuffFinalStackLost = Ev(Body, "onBuffFinalStackLost", "events: buff.removed (player only)");
        public static readonly GameMember BodyStartGlobal = Ev(Body, "onBodyStartGlobal", "events: player.respawned (a player body after that player's death)");
        public static readonly GameMember MapZoneTeleport = Ev("RoR2.MapZone", "onBodyTeleportGlobal", "autopilot.relocation: map teleport");
        public static readonly GameMember BossGroupStart = Ev("RoR2.BossGroup", "onBossGroupStartServer", "events: boss.start");
        public static readonly GameMember BossGroupDefeated = Ev("RoR2.BossGroup", "onBossGroupDefeatedServer", "events: boss.defeated");
        public static readonly GameMember EquipmentActivated = Ev("RoR2.EquipmentSlot", "onServerEquipmentActivated", "events: equipment.used");
        public static readonly GameMember PauseStart = Fld("RoR2.PauseManager", "onPauseStartGlobal", "events: pause.changed (a public static Action field, not an event)");
        public static readonly GameMember PauseEnd = Fld("RoR2.PauseManager", "onPauseEndGlobal", "events: pause.changed (a public static Action field, not an event)");

        public static readonly GameMember NovaDetonate = M(R, "EntityStates.VagrantMonster.FireMegaNova", "Detonate", None, "autopilot.novaImpact: sample at detonation");
        public static readonly GameMember BlastHits = Ev("RoR2.BlastAttack", "BlastAttackMultiHit", "autopilot.novaImpact: actual blast contacts");

        // events.watch (Task 17): watched projectiles and states
        public static readonly GameMember ProjectileStart = M(R, "RoR2.Projectile.ProjectileController", "Start", None, "events.watch: the projectile.spawned postfix");
        public static readonly GameMember ProjectileCatalogIndex = Fld("RoR2.Projectile.ProjectileController", "catalogIndex", "events.watch: the watched-prefab check");
        public static readonly GameMember FindProjectileIndex = M(R, "RoR2.ProjectileCatalog", "FindProjectileIndex", Str, "events.watch: prefab names to catalog indexes");
        public static readonly GameMember StateMachineSetState = M(R, "RoR2.EntityStateMachine", "SetState", new[] { "EntityStates.EntityState" }, "events.watch: the state.entered postfix");
        public static readonly GameMember StateMachineCustomName = Fld("RoR2.EntityStateMachine", "customName", "events.watch: state.entered's machine");

        // state.get and state.sample (Task 18)
        public static readonly GameMember ObjectiveTrackers = Fld("RoR2.UI.ObjectivePanelController", "objectiveTrackers", "state.get objectives: the panel's live tracker list (private)");
        public static readonly GameMember FindBuffIndex = M(R, "RoR2.BuffCatalog", "FindBuffIndex", Str, "state.sample: buffs.<name> resolves through the catalog");
        public static readonly GameMember SoundPostEvent = M("AK.Wwise.Unity.API.dll", "AkSoundEngine", "PostEvent", null, "calls.watch: the sounds preset counts every overload");

        // run.start and the setup commands (Task 19)
        const string Master = "RoR2.CharacterMaster", Summon = "RoR2.MasterSummon", NetUser = "RoR2.NetworkUser";
        public static readonly GameMember MasterGodMode = Fld(Master, "godMode", "god master: the private flag");
        public static readonly GameMember MasterUpdateBodyGodMode = M(R, Master, "UpdateBodyGodMode", None, "god master: pushes the flag to the body");
        public static readonly GameMember MasterAiComponents = Fld(Master, "aiComponents", "spawn braindead: set to an empty array, never null");
        public static readonly GameMember MasterMoney = Prop(R, Master, "money", "money.set");
        public static readonly GameMember MasterLoadout = Fld(Master, "loadout", "run.start: the loadout read back once the body exists");
        public static readonly GameMember MasterRespawn = M(R, Master, "Respawn", new[] { "UnityEngine.Vector3", "UnityEngine.Quaternion", "System.Boolean" }, "player.respawn");
        public static readonly GameMember InventorySetEquipment = M(R, Inv, "SetEquipmentIndex", new[] { "RoR2.EquipmentIndex", "RoR2.EquipmentLocation&" }, "equipment.give (not the obsolete one-argument overload)");
        public static readonly GameMember InventoryGivePermanent = M(R, Inv, "GiveItemPermanent", new[] { "RoR2.ItemIndex", "System.Int32" }, "items.give");
        public static readonly GameMember InventoryRemovePermanent = M(R, Inv, "RemoveItemPermanent", new[] { "RoR2.ItemIndex", "System.Int32" }, "items.remove");
        public static readonly GameMember InventoryCountEffective = M(R, Inv, "GetItemCountEffective", new[] { "RoR2.ItemIndex" }, "items.give: the effective count after");
        public static readonly GameMember SummonMasterPrefab = Fld(Summon, "masterPrefab", "spawn");
        public static readonly GameMember SummonPosition = Fld(Summon, "position", "spawn");
        public static readonly GameMember SummonRotation = Fld(Summon, "rotation", "spawn");
        public static readonly GameMember SummonTeam = Fld(Summon, "teamIndexOverride", "spawn: team");
        public static readonly GameMember SummonIgnoreLimit = Fld(Summon, "ignoreTeamMemberLimit", "spawn");
        public static readonly GameMember SummonAmbientLevel = Fld(Summon, "useAmbientLevel", "spawn");
        public static readonly GameMember SummonPerform = M(R, Summon, "Perform", None, "spawn");
        public static readonly GameMember FindMasterPrefab = M(R, "RoR2.MasterCatalog", "FindMasterPrefab", Str, "spawn: master names");
        public static readonly GameMember PreGameRunSeed = Fld("RoR2.PreGameController", "runSeed", "run.start: the seed, set after Start");
        public static readonly GameMember VoteFindForUser = M(R, "RoR2.PreGameRuleVoteController", "FindForUser", new[] { NetUser }, "run.start: the local user's ballot");
        public static readonly GameMember VoteSetVote = M(R, "RoR2.PreGameRuleVoteController", "SetVote", new[] { "System.Int32", "System.Int32" }, "run.start: one vote per rule");
        public static readonly GameMember ProfileCopyLoadout = M(R, "RoR2.UserProfile", "CopyLoadout", new[] { "RoR2.Loadout" }, "run.start loadout: edit a copy");
        public static readonly GameMember ProfileSetLoadout = M(R, "RoR2.UserProfile", "SetLoadout", new[] { "RoR2.Loadout" }, "run.start loadout: apply the copy");
        public static readonly GameMember LoadoutCopy = M(R, "RoR2.Loadout", "Copy", new[] { "RoR2.Loadout" }, "run.start loadout: every run starts from the first one's");
        public static readonly GameMember ProfileStats = Fld("RoR2.UserProfile", "statSheet", "run.start and run.end: the unlock count");
        public static readonly GameMember StatsUnlockCount = M(R, "RoR2.Stats.StatSheet", "GetUnlockableCount", None, "run.start and run.end: the unlock count");
        public static readonly GameMember UserNetworkLoadout = Prop(R, NetUser, "networkLoadout", "run.start loadout: read back");
        public static readonly GameMember NetworkLoadoutCopy = M(R, "RoR2.Networking.NetworkLoadout", "CopyLoadout", new[] { "RoR2.Loadout" }, "run.start loadout: read back");
        public static readonly GameMember UserSetBodyPreference = M(R, NetUser, "CallCmdSetBodyPreference", new[] { "RoR2.BodyIndex" }, "run.start: the survivor");
        public static readonly GameMember UserBodyPreference = Fld(NetUser, "bodyIndexPreference", "run.start: the survivor read back");
        public static readonly GameMember BodySkillSlots = M(R, "RoR2.BodyCatalog", "GetBodyPrefabSkillSlots", new[] { "RoR2.BodyIndex" }, "run.start loadout: slot indexes");
        public static readonly GameMember SkillVariantIndex = M(R, "RoR2.Skills.SkillFamily", "GetVariantIndex", Str, "run.start loadout: SkillDef names");
        public static readonly GameMember LoadoutSetSkillVariant = M(R, "RoR2.Loadout/BodyLoadoutManager", "SetSkillVariant", new[] { "RoR2.BodyIndex", "System.Int32", "System.UInt32" }, "run.start loadout");
        public static readonly GameMember LoadoutGetSkillVariant = M(R, "RoR2.Loadout/BodyLoadoutManager", "GetSkillVariant", new[] { "RoR2.BodyIndex", "System.Int32" }, "run.start loadout: read back");
        public static readonly GameMember DirectorCombatDisable = Fld("RoR2.CombatDirector", "cvDirectorCombatDisable", "L1 and director.set combat");
        public static readonly GameMember PrePopulateScene = Ev("RoR2.SceneDirector", "onPrePopulateSceneServer", "L1 and director.set interactables");
        public static readonly GameMember InteractableCredit = Prop(R, "RoR2.SceneDirector", "interactableCredit", "L1 and director.set interactables: zeroed");
        public static readonly GameMember ZoneFill = M(R, "RoR2.HoldoutZoneController", "FullyChargeHoldoutZone", None, "director.set charge after_boss: the teleporter's zone is full when its boss dies");
        public static readonly GameMember TeleportBody = M(R, "RoR2.TeleportHelper", "TeleportBody", new[] { "RoR2.CharacterBody", "UnityEngine.Vector3", "System.Boolean" }, "player.teleport");
        public static readonly GameMember RunStopwatchShouldUpdate = M(R, "RoR2.Run", "ShouldUpdateRunStopwatch", None, "L1: the stopwatch is pinned by a postfix");
        public static readonly GameMember SetRunStopwatch = M(R, "RoR2.Run", "SetRunStopwatch", new[] { "System.Single" }, "stopwatch.set: the clock the difficulty follows");
        public static readonly GameMember PauseOldTimeScale = Fld("RoR2.PauseStopController", "_oldTimeScale", "autopilot.start speed: the scale the pause control sets again after a pause, as the run is left and as a lobby opens (private)");
        public static readonly GameMember RunAdvanceStage = M(R, "RoR2.Run", "AdvanceStage", new[] { "RoR2.SceneDef" }, "stage.set");
        public static readonly GameMember FindSceneDef = M(R, "RoR2.SceneCatalog", "FindSceneDef", Str, "run.start and stage.set: scene names");
        public static readonly GameMember TeamSetLevel = M(R, "RoR2.TeamManager", "SetTeamLevel", new[] { "RoR2.TeamIndex", "System.UInt32" }, "level.set");
        public static readonly GameMember TakeDamage = M(R, "RoR2.HealthComponent", "TakeDamage", new[] { "RoR2.DamageInfo" }, "god buddha: the NonLethal prefix");

        // virtual input, the UI gate and the look controller (Task 21)
        const string Pcmc = "RoR2.PlayerCharacterMasterController", Rig = "RoR2.CameraRigController", Rw = "Rewired_Core.dll";
        static readonly string[] Int = { "System.Int32" };
        public static readonly GameMember PcmcPoll = M(R, Pcmc, "PollInputToButtonBuffers", None, "input_shim: 10 GetButton and 2 GetAxis calls go through VInput");
        public static readonly GameMember PcmcUpdate = M(R, Pcmc, "Update", None, "input_shim: 4 GetAxis calls go through VInput");
        public static readonly GameMember PlayerGetButton = M(Rw, "Rewired.Player", "GetButton", Int, "input_shim: the call the transpiler replaces");
        public static readonly GameMember PlayerGetAxis = M(Rw, "Rewired.Player", "GetAxis", Int, "input_shim: the call the transpiler replaces");
        public static readonly GameMember ReInputReady = Prop(Rw, "Rewired.ReInput", "isReady", "input_shield: Rewired is up");
        public static readonly GameMember ReInputControllers = Prop(Rw, "Rewired.ReInput", "controllers", "input_shield: the real devices");
        public static readonly GameMember ControllerList = Prop(Rw, "Rewired.ReInput/ControllerHelper", "Controllers", "input_shield: keyboard, mouse and joysticks");
        public static readonly GameMember ControllerEnabled = Prop(Rw, "Rewired.Controller", "enabled", "input_shield: off while Claude or the autopilot plays");
        public static readonly GameMember LocalUserIsUIFocused = Prop(R, "RoR2.LocalUser", "isUIFocused", "ui_gate: a postfix on the getter");
        public static readonly GameMember LocalUserPauseScreen = Fld("RoR2.LocalUser", "pauseScreenController", "ui_gate: an open pause screen keeps the UI focused");
        public static readonly GameMember LocalUserRig = Prop(R, "RoR2.LocalUser", "cameraRigController", "look and world moves: the first local user's rig");
        public static readonly GameMember CameraRigEarlyUpdate = M(R, Rig, "EarlyUpdate", None, "look: the postfix (private)");
        public static readonly GameMember CameraRigGetCameraRay = M(R, Rig, "GetCameraRay", None, "look: the ray the camera has now");
        public static readonly GameMember CameraRigTargetParams = Fld(Rig, "targetParams", "look: the pivot");
        public static readonly GameMember CameraRigModeContext = Fld(Rig, "cameraModeContext", "look: the context EarlyUpdate just made (private)");
        public static readonly GameMember CameraRigMode = Prop(R, Rig, "cameraMode", "look: applies the turn");
        public static readonly GameMember CameraRigLerpTime = Fld(Rig, "lerpCameraTime", "look: below 1 the rig is blending camera states (private)");
        public static readonly GameMember CameraModeCollectLookInput = M(R, "RoR2.CameraModes.CameraModeBase", "CollectLookInput",
            new[] { "RoR2.CameraModes.CameraModeBase/CameraModeContext&", "RoR2.CameraModes.CameraModeBase/CollectLookInputResult&" }, "look: the real mouse and stick are dropped while Claude or the autopilot plays");
        public static readonly GameMember CameraModeApplyLookInput = M(R, "RoR2.CameraModes.CameraModeBase", "ApplyLookInput",
            new[] { "RoR2.CameraModes.CameraModeBase/CameraModeContext&", "RoR2.CameraModes.CameraModeBase/ApplyLookInputArgs&" }, "look: turns the camera as the mouse would");
        public static readonly GameMember TargetParamsPivot = Fld("RoR2.CameraTargetParams", "cameraPivotTransform", "look: the pivot");
        public static readonly GameMember TargetParamsCurrentData = Prop(R, "RoR2.CameraTargetParams", "currentCameraParamsData", "look: the pivot's vertical offset (a ref return, bound at compile time)");

        public static readonly GameMember[] All = Join(new[]
        {
            SteamClientCtor, SteamClient, SteamClientInstance, SteamBuildId,
            PinProfileMain, PinWindowMode, PinResolution, PinFpsMax, PinVSync, PinVolume, ConVarName, PinAudioFocused,
            PrefsSetInt, PrefsSetFloat, PrefsSetString,
            BadFileOutput, BadFileResults, BadFileName,
            PersistentDataPath,
            RunCmd, ConCommandCatalog, ConCommandAction, FindConVar, ArgsCommandName, ArgsArgs,
            CursorEventSystem, CursorApplication, CursorSetLock,
            UserSignIn, FirstLocalUser, LocalUserProfile, UserProfileName,
            MenuInstance, MenuCurrentScreen, MenuTitleScreen, DialogInstances, DialogHeader, DialogDescription,
            AppLoadFinished, AppMainMenuInitialized, AppFixedUpdate, AppSinglePlayer, LobbyIsInLobby, LobbyManagerField,
            RunInstance, RunStopwatch, PreGameInstance, PauseIsPaused, ClientActive,
            ConsoleInstance, ConsoleSubmit, ConsoleLogReceived, ConsoleLogMessage, ConsoleSenderCtor, LocalUserBody,
            CharacterDeathServer, ServerDamageDealt, CharacterLevelUp, CharacterPickupItem, InteractionsGlobal,
            TeleporterBeginCharging, TeleporterCharged, TeleporterFinish, InventoryChangedGlobal, InventoryCountPermanent, InventoryAcquisitionOrder,
            PurchaseGlobalServer, RunStartGlobal, RunDestroyGlobal, ServerGameOver, StageStartGlobal, ServerStageComplete, SceneDefChanged,
            ChatChanged, ChatLog, BuffFirstStackGained, BuffFinalStackLost, BodyStartGlobal, BossGroupStart, BossGroupDefeated,
            EquipmentActivated, PauseStart, PauseEnd,
            NovaDetonate, BlastHits, MapZoneTeleport,
            ProjectileStart, ProjectileCatalogIndex, FindProjectileIndex, StateMachineSetState, StateMachineCustomName,
            ObjectiveTrackers, FindBuffIndex, SoundPostEvent,
            MasterGodMode, MasterUpdateBodyGodMode, MasterAiComponents, MasterMoney, MasterLoadout, MasterRespawn,
            InventorySetEquipment, InventoryGivePermanent, InventoryRemovePermanent, InventoryCountEffective,
            SummonMasterPrefab, SummonPosition, SummonRotation, SummonTeam, SummonIgnoreLimit, SummonAmbientLevel, SummonPerform, FindMasterPrefab,
            PreGameRunSeed, VoteFindForUser, VoteSetVote, ProfileCopyLoadout, ProfileSetLoadout, LoadoutCopy, ProfileStats, StatsUnlockCount,
            UserNetworkLoadout, NetworkLoadoutCopy,
            UserSetBodyPreference, UserBodyPreference, BodySkillSlots, SkillVariantIndex, LoadoutSetSkillVariant, LoadoutGetSkillVariant,
            DirectorCombatDisable, PrePopulateScene, InteractableCredit, ZoneFill, TeleportBody, RunStopwatchShouldUpdate, SetRunStopwatch, PauseOldTimeScale, RunAdvanceStage, FindSceneDef,
            TeamSetLevel, TakeDamage,
            PcmcPoll, PcmcUpdate, PlayerGetButton, PlayerGetAxis, ReInputReady, ReInputControllers, ControllerList, ControllerEnabled, LocalUserIsUIFocused, LocalUserPauseScreen, LocalUserRig,
            CameraRigEarlyUpdate, CameraRigGetCameraRay, CameraRigTargetParams, CameraRigModeContext, CameraRigMode, CameraRigLerpTime, HudShouldDisplay, FadeAmount,
            CameraModeApplyLookInput, CameraModeCollectLookInput, TargetParamsPivot, TargetParamsCurrentData,
            NavSystem, NavRequestAgent, NavReturnAgent, AgentEnabled, AgentCurrent, AgentGoal, AgentSpeed, AgentJumpHeight, BodyJumpHeight, BodyJumpPower, BodyJumpCount, MotorJumpCount, BodySprintMult, BodyMoveSpeed, BodyLevel, SceneInfoInstance, SceneInfoGraph, GraphComputePath, GraphNodePosition, PathReqStart, PathReqEnd, PathReqHull, PathReqJump, PathReqSlope, PathReqSpeed, PathReqPath, PathTaskReachable, PathCtor, PathReqCtor, PathCount, PathItem, PathDispose, WaypointNode, BodyHull, AgentSlope, StageInstance, StageEntryTime, TimeStampSince, AgentOutput, AgentConfigure, AgentInvalidate,
            AgentNext, AgentJump, AgentReachable, BodyFlying, BodyFootPosition, BodyMotor, MotorGrounded, BankMove, DriverFindBest, DriverInteractor, InteractorRange,
            PurchaseCost, PurchaseCostType, PurchaseAvailable, PurchaseInteractability, PurchaseAffordable, PickupType, TeleporterInstance, InstanceList,
            BullRefresh, BullFilterOut, BullResults, BullLoS, BullTeams, EnemyTeams, HasTeam, ProjectileTeam, FilterTeam, HealthFraction, SkillSecondary, SkillUtility, SkillSpecial, SkillIsReady,
            TpIdle, TpIdleToCharging, TpCharging, TpCharged, TpFinal, TpZone, ZoneHasBody, RunStageClears,
            LocalNavCtor, LocalNavSetBody, LocalNavUpdate, LocalNavTarget, LocalNavCliff, LocalNavObstructed, LocalNavMove, LocalNavJump, ZoneRadius,
        }, LobbyBlock);

        static GameMember[] Join(GameMember[] a, GameMember[] b)
        {
            var all = new GameMember[a.Length + b.Length];
            a.CopyTo(all, 0);
            b.CopyTo(all, a.Length);
            return all;
        }
    }
}
