using System;

namespace RunPilot.Core
{
    /// <summary>The types that calls.watch doesn't count in and state.peek doesn't read. A patch in RunPilot, in its guard or
    /// in the libraries both patch with could come between the guard and what it blocks. Everything runs on the runtime's
    /// and the engine's own types. And what holds saves, the user profile, the platform account or a sign-in can name the player.</summary>
    public static class OffLimits
    {
        const string Account = "it has to do with saves, the user profile, the platform account or signing in to a server";
        const string Net = "it's part of .NET", Harmony = "it's part of Harmony";

        /// <summary>The reason for the engine's own types. What their objects are called says nothing about the player.</summary>
        public const string Unity = "it's part of Unity";

        /// <summary>The name of an assembly, or a type's outermost namespace: the whole of it, or up to a dot.</summary>
        static readonly (string Root, string Why)[] Roots =
        {
            ("RunPilot", "it's RunPilot's own"),
            ("0Harmony", Harmony), ("0Harmony20", Harmony), ("HarmonyXInterop", Harmony), ("HarmonyLib", Harmony),
            ("MonoMod", "it's part of MonoMod"), ("Mono", "it's part of Mono"), ("BepInEx", "it's part of BepInEx"),
            ("mscorlib", Net), ("netstandard", Net), ("System", Net), ("Microsoft", Net),
            ("UnityEngine", Unity), ("UnityEditor", Unity), ("Unity", Unity), ("com.unity", Unity),
            ("Facepunch", Account), ("SteamNative", Account), ("SteamAPIValidator", Account), ("Steamworks", Account),
            ("EOS", Account), ("Epic", Account), ("Zio", "saves are written through it"),
        };

        /// <summary>Words in the name of a type, or of a type or namespace around it.</summary>
        static readonly string[] Words =
        {
            "Save", "UserProfile", "LocalUser", "NetworkUser", "UserManager", "Steam", "Steamworks", "EOS", "PlatformID",
            "PlatformSystems", "LobbyManager", "Achievement", "Leaderboard", "WeeklyRun", "Morgue", "RunReport",
            // what signs the player in to a server, with his ticket and passwords, and what shows or takes his name or address
            "Auth", "Password", "NetworkManagerSystem", "PlayerName", "ProfileName", "Signup",
        };

        /// <summary>What RunPilot's console filter, cloud redirect and cursor layer work on.</summary>
        static readonly string[] Layers = { "RoR2.Console", "RoR2.ConsoleInternalCommandArgs", "RoR2.RoR2Application", "RoR2.MPEventSystemManager" };

        /// <summary>Why a type is off limits, or null. type is its full name; a nested one may be written with + or /.</summary>
        public static string Why(string assembly, string type)
        {
            foreach (var (root, why) in Roots)
                if (Under(assembly, root, '.') || Under(type, root, '.')) return why;
            return WhyName(type);
        }

        /// <summary>For a lookup by name: until the type is found its name alone decides, so one that isn't loaded is
        /// refused for what it is.</summary>
        public static string Why(string name, Type found)
        {
            return found == null ? Why(null, name) : Why(found);
        }

        /// <summary>The same for a type at hand. An array or a reference is as good as what it holds.</summary>
        public static string Why(Type type)
        {
            while (type != null && type.HasElementType) type = type.GetElementType();
            if (type == null) return "there is no type";
            if (type.IsConstructedGenericType) type = type.GetGenericTypeDefinition();
            return Why(type.Assembly.GetName().Name, type.FullName ?? type.Name) ?? WhyBase(type);
        }

        /// <summary>Why a type is off limits for what it derives from, or null. Only names count here: every component
        /// derives from one of Unity's types.</summary>
        public static string WhyBase(Type type)
        {
            for (var t = type?.BaseType; t != null; t = t.BaseType)
            {
                string why = WhyName(t.FullName ?? t.Name);
                if (why != null) return "it derives from " + t.Name + ", and " + why;
            }
            return null;
        }

        static string WhyName(string type)
        {
            if (type == null) return null;
            foreach (var layer in Layers)
                if (Under(type, layer, '+') || Under(type, layer, '/')) return "RunPilot's own safety layers work on it";
            foreach (var word in Words)
                if (HasWord(type, word)) return Account;
            return null;
        }

        static bool Under(string name, string root, char next)
        {
            return name != null && name.StartsWith(root, StringComparison.Ordinal) && (name.Length == root.Length || name[root.Length] == next);
        }

        /// <summary>True when the name holds the word, or its plural, and no lowercase letter goes on after it: Save is in
        /// AutoSave and SaveSystem and not in SavedByTheBell.</summary>
        static bool HasWord(string name, string word)
        {
            for (int at = name.IndexOf(word, StringComparison.Ordinal); at >= 0; at = name.IndexOf(word, at + 1, StringComparison.Ordinal))
            {
                int end = at + word.Length;
                if (end < name.Length && name[end] == 's') end++;
                if (end == name.Length || !char.IsLower(name[end])) return true;
            }
            return false;
        }
    }
}
