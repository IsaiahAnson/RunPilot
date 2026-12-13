using System;
using System.Collections.Generic;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    /// <summary>The types that calls.watch and state.peek keep away from, by assembly and by name.</summary>
    [Suite("core")]
    public static class OffLimitsTests
    {
        class SaveSystemOfATest { }
        class Derived : SaveSystemOfATest { }
        class Plain { }

        public static void Run()
        {
            foreach (var t in new[]
            {
                "RunPilot:RunPilot.Arming", "RunPilot.Core:RunPilot.Core.Json", "RunPilot.Guard:RunPilot.Guard.Hooks",
                "0Harmony:HarmonyLib.Harmony", "0Harmony20:HarmonyLib.Patch", "HarmonyXInterop:HarmonyXInterop.HarmonyInterop",
                "BepInEx.Harmony:BepInEx.Harmony.HarmonyWrapper", "MonoMod.RuntimeDetour:MonoMod.RuntimeDetour.ILHook", "Mono.Cecil:Mono.Cecil.TypeDefinition",
                "BepInEx:BepInEx.Paths", "mscorlib:System.IO.File", "netstandard:System.Type", "System:System.Net.WebClient", "System.Core:System.Linq.Enumerable",
                "Microsoft.CSharp:Microsoft.CSharp.RuntimeBinder.Binder",
                "UnityEngine.CoreModule:UnityEngine.GameObject", "Unity.Addressables:UnityEngine.AddressableAssets.Addressables",
                "com.unity.multiplayer-hlapi.Runtime:UnityEngine.Networking.NetworkServer",
                "Facepunch.Steamworks:SteamNative.SteamRemoteStorage", "Facepunch.Steamworks:Facepunch.Steamworks.Client",
                "EOS:Epic.OnlineServices.Lobby.LobbyDetails", "Zio:Zio.FileSystems.PhysicalFileSystem",
                "RoR2:RoR2.SaveSystem", "RoR2:RoR2.SaveSystemSteam", "RoR2:RoR2.SaveFieldAttribute", "RoR2:RoR2.UserProfile",
                "RoR2:RoR2.UserProfile+TutorialProgression", "RoR2:RoR2.UserProfile/TutorialProgression", "RoR2:RoR2.UI.UserProfileListController",
                "RoR2:RoR2.SteamworksClientManager", "RoR2:RoR2.Networking.SteamNetworkClient", "RoR2:RoR2.EOSLobbyManager", "RoR2:RoR2.UserManagerEOS",
                "RoR2:RoR2.LobbyManager", "RoR2:RoR2.PCLobbyManager", "RoR2:RoR2.PlatformSystems", "RoR2:RoR2.RoR2Application", "RoR2:RoR2.Console",
                "RoR2:RoR2.Console+ConCommand", "RoR2:RoR2.LocalUser", "RoR2:RoR2.LocalUserManager", "RoR2:RoR2.NetworkUser", "RoR2:RoR2.NetworkUserId",
                "RoR2:RoR2.MorgueManager", "RoR2:RoR2.RunReport", "RoR2:RoR2.WeeklyRun", "RoR2:RoR2.AchievementSystemSteam",
                "RoR2:RoR2.Achievements.BaseAchievement", "SomeMod:SomeMod.AutoSave", "SomeMod:RunPilot.Arming",
                "RoR2:RoR2.Networking.ServerAuthManager", "RoR2:RoR2.Networking.ServerAuthManager+KeyValue", "RoR2:RoR2.Networking.ClientAuthData",
                "RoR2:RoR2.Networking.NetworkManagerSystem", "RoR2:RoR2.Networking.NetworkManagerSystem+AddPlayerMessage",
                "RoR2:RoR2.NetworkPlayerName", "RoR2:RoR2.UI.ProfileNameLabel", "RoR2:RoR2.UI.MainMenu.SignupMainMenuScreen", "SomeMod:SomeMod.PasswordBox",
            }) Check("offlimits " + t, Why(t) != null, "it isn't refused");

            foreach (var t in new[]
            {
                "RoR2:RoR2.CharacterBody", "RoR2:RoR2.CharacterMotor", "RoR2:RoR2.Run", "RoR2:RoR2.PlayerCharacterMasterController",
                "RoR2:RoR2.SporeCloudSpawnComponent", "RoR2:RoR2.TeleporterCatastropheStorage", "RoR2:EntityStates.Commando.CommandoWeapon.FirePistol2",
                "AK.Wwise.Unity.API:AkSoundEngine", "SomeMod:SomeMod.Plugin", "SomeMod:SomeMod.SavedByTheBell", "SomeMod:SomeMod.Steamy",
                "SystemsMod:SystemsMod.Thing", "UnityHelpers:UnityHelpers.Thing", "MonoculusMod:MonoculusMod.Boss",
                "RoR2:RoR2.Networking.NetworkLoadout", "SomeMod:SomeMod.AuthorityMotor", "SomeMod:SomeMod.PlayerNamedThing",
            }) Check("offlimits not " + t, Why(t) == null, Why(t));

            // The reason says which of them it is, for whoever asked.
            Check("offlimits_says_why", Why("0Harmony:HarmonyLib.Harmony").Contains("Harmony") && Why("mscorlib:System.IO.File").Contains(".NET")
                && Why("UnityEngine.CoreModule:UnityEngine.GameObject").Contains("Unity") && Why("RunPilot:RunPilot.Arming").Contains("RunPilot")
                && Why("RoR2:RoR2.SaveSystem").Contains("save"), Why("RoR2:RoR2.SaveSystem"));

            // A type from its own object: what an array holds counts, and so does a base type.
            Check("offlimits_array", OffLimits.Why(typeof(string[])) != null && OffLimits.Why(typeof(int).MakeByRefType()) != null);
            Check("offlimits_generic_definition", OffLimits.Why(typeof(List<Plain>)) != null);
            Check("offlimits_null", OffLimits.Why((Type)null) != null, "no type is no permission");
            Check("offlimits_base_type", OffLimits.WhyBase(typeof(Derived)) != null && OffLimits.WhyBase(typeof(Plain)) == null, OffLimits.WhyBase(typeof(Plain)));
        }

        static string Why(string spec)
        {
            var parts = spec.Split(':');
            return OffLimits.Why(parts[0], parts[1]);
        }
    }
}
