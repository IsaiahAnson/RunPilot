using System;
using System.Collections.Generic;
using System.Reflection;
using System.Runtime.CompilerServices;
using HarmonyLib;
using RoR2;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>player.god and spawn's god (design 9.9). master sets the private CharacterMaster.godMode and calls the
    /// private UpdateBodyGodMode, so it survives respawn and blocks self-damage. buddha keeps the player's body
    /// alive through a HealthComponent.TakeDamage prefix that adds NonLethal, so on-hurt items still fire.</summary>
    internal static class God
    {
        public static readonly string[] Modes = { "off", "master", "buddha" };

        static FieldInfo godMode;
        static Action<CharacterMaster> updateBodyGodMode;

        /// <summary>The master whose body takes no lethal damage, or null.</summary>
        static CharacterMaster buddha;

        public static void Install(Harmony harmony, List<string> failed)
        {
            try
            {
                godMode = Bind.Field(PluginRows.MasterGodMode);
                if (godMode.FieldType != typeof(bool)) throw new LayerFailed("CharacterMaster.godMode isn't a bool");
                updateBodyGodMode = Bind.Call<Action<CharacterMaster>>(PluginRows.MasterUpdateBodyGodMode);
            }
            catch (Exception e) { failed.Add("god master (" + e.Message + ")"); }
            try
            {
                harmony.Patch(Bind.Method(PluginRows.TakeDamage), prefix: new HarmonyMethod(typeof(God), nameof(BuddhaPrefix)));
            }
            catch (Exception e) { failed.Add("god buddha (" + e.Message + ")"); }
        }

        /// <summary>Sets the player's mode, then reads it back.</summary>
        public static string Set(string mode)
        {
            if (Array.IndexOf(Modes, mode) < 0) throw new ArgumentException("mode " + mode);
            var master = PlayerMaster() ?? throw new ApiException(ErrorKind.PreconditionFailed, "no player master", true);
            SetMaster(master, mode == "master");
            buddha = mode == "buddha" ? master : null;
            return Read();
        }

        /// <summary>The player's mode as the game holds it now: master when the private flag is set, buddha when the
        /// prefix guards the player's master, else off.</summary>
        public static string Read()
        {
            var master = PlayerMaster();
            if (master == null) return "off";
            if (IsGod(master)) return "master";
            return ReferenceEquals(buddha, master) ? "buddha" : "off";
        }

        /// <summary>Turns the private god flag on or off and pushes it to the body.</summary>
        public static void SetMaster(CharacterMaster master, bool on)
        {
            if (godMode == null || updateBodyGodMode == null)
                throw new ApiException(ErrorKind.Internal, "god mode isn't bound on this game build");
            godMode.SetValue(master, on);
            updateBodyGodMode(master);
        }

        public static bool IsGod(CharacterMaster master)
        {
            return godMode != null && Readiness.Alive(master) && (bool)godMode.GetValue(master);
        }

        /// <summary>Run start: a new run has new masters.</summary>
        public static void Reset()
        {
            buddha = null;
        }

        static CharacterMaster PlayerMaster()
        {
            var master = GameReads.FirstLocalUser()?.cachedMaster;
            return Readiness.Alive(master) ? master : null;
        }

        static void BuddhaPrefix(HealthComponent __instance, DamageInfo damageInfo)
        {
            if (buddha == null) return;
            try { Buddha(__instance, damageInfo); }
            catch (Exception e) { EventHooks.Warn("buddha", e); }
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        static void Buddha(HealthComponent victim, DamageInfo damageInfo)
        {
            var b = buddha;
            if (!Readiness.Alive(b) || damageInfo == null || !Readiness.Alive(victim)) return;
            var body = victim.body;
            if (Readiness.Alive(body) && ReferenceEquals(body.master, b))
                damageInfo.damageType |= (DamageTypeCombo)DamageType.NonLethal;
        }
    }
}
