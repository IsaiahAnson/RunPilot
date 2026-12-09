using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using HarmonyLib;
using RoR2;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>The input shim and the UI gate (design 9.7). A transpiler swaps the game's Rewired reads in
    /// PlayerCharacterMasterController for VInput's static shims: callvirt becomes call, as MethodReplacer does, and
    /// each swap is counted. PollInputToButtonBuffers must hold exactly 10 GetButton and 2 GetAxis calls, and Update
    /// 4 GetAxis calls; with any other count (another mod rewrote them, or the game changed) that method's IL is
    /// left as it is, the other method's swap is undone, and every input command is refused with the counts.</summary>
    internal static class InputPatches
    {
        public const int PollButtons = 10, PollAxes = 2, UpdateAxes = 4;

        static MethodInfo getButton, getAxis, shimButton, shimAxis;
        static int pollButtons = -1, pollAxes = -1, updateButtons = -1, updateAxes = -1;
        static bool pollOk, updateOk;
        static string failed = "the input shim isn't installed";

        /// <summary>Why input commands are refused, or null when both methods read through VInput.</summary>
        public static string OffWhy
        {
            get
            {
                if (failed != null) return failed;
                return pollOk && updateOk ? null : Counts();
            }
        }

        public static void Install(Harmony harmony)
        {
            bool ok = false;
            string detail;
            try
            {
                getButton = (MethodInfo)Bind.Method(PluginRows.PlayerGetButton);
                getAxis = (MethodInfo)Bind.Method(PluginRows.PlayerGetAxis);
                shimButton = typeof(VInput).GetMethod(nameof(VInput.GetButton), BindingFlags.Public | BindingFlags.Static);
                shimAxis = typeof(VInput).GetMethod(nameof(VInput.GetAxis), BindingFlags.Public | BindingFlags.Static);
                var poll = Bind.Method(PluginRows.PcmcPoll);
                var update = Bind.Method(PluginRows.PcmcUpdate);

                harmony.Patch(poll, transpiler: new HarmonyMethod(typeof(InputPatches), nameof(PollTranspiler)));
                if (pollOk)
                {
                    harmony.Patch(update, transpiler: new HarmonyMethod(typeof(InputPatches), nameof(UpdateTranspiler)));
                    if (!updateOk)
                    {
                        // all or nothing: buttons from Claude with moves from the keyboard would be worse than neither
                        harmony.Unpatch(poll, HarmonyPatchType.Transpiler, harmony.Id);
                        pollOk = false;
                    }
                }
                failed = null;
                ok = pollOk && updateOk;
                detail = Counts();
            }
            catch (Exception e)
            {
                failed = "the input shim failed to install (" + e.GetType().Name + ": " + e.Message + ")";
                detail = failed;
            }
            Report("input_shim", ok, detail);

            try
            {
                var getter = Bind.Property(PluginRows.LocalUserIsUIFocused).GetGetMethod(true) ?? throw new LayerFailed("LocalUser.isUIFocused has no getter");
                Bind.Field(PluginRows.LocalUserPauseScreen);
                harmony.Patch(getter, postfix: new HarmonyMethod(typeof(InputPatches), nameof(UiFocusedPostfix)));
                Report("ui_gate", true, "LocalUser.isUIFocused answers false while Claude plays a game that isn't in front");
            }
            catch (Exception e)
            {
                Report("ui_gate", false, e.GetType().Name + ": " + e.Message);
            }
        }

        static void Report(string name, bool ok, string detail)
        {
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest(name, ok, detail));
        }

        static string Counts()
        {
            return "PollInputToButtonBuffers " + Shown(pollButtons) + "/" + Shown(pollAxes) + ", Update " + Shown(updateAxes)
                + (pollOk && updateOk ? "" : " (expected " + PollButtons + "/" + PollAxes + " and " + UpdateAxes
                    + (updateButtons > 0 ? "; Update also reads " + updateButtons + " buttons" : "") + ")");
        }

        static string Shown(int n) { return n < 0 ? "?" : n.ToString(); }

        static IEnumerable<CodeInstruction> PollTranspiler(IEnumerable<CodeInstruction> instructions)
        {
            var list = instructions.ToList();
            pollButtons = list.Count(i => i.Calls(getButton));
            pollAxes = list.Count(i => i.Calls(getAxis));
            pollOk = pollButtons == PollButtons && pollAxes == PollAxes;
            return pollOk ? Swap(list) : list;
        }

        static IEnumerable<CodeInstruction> UpdateTranspiler(IEnumerable<CodeInstruction> instructions)
        {
            var list = instructions.ToList();
            updateButtons = list.Count(i => i.Calls(getButton));
            updateAxes = list.Count(i => i.Calls(getAxis));
            updateOk = updateButtons == 0 && updateAxes == UpdateAxes;
            return updateOk ? Swap(list) : list;
        }

        /// <summary>Every site is callvirt on an instance; the shims are static, so the opcode changes too.</summary>
        static List<CodeInstruction> Swap(List<CodeInstruction> list)
        {
            foreach (var ins in list)
            {
                if (ins.Calls(getButton))
                {
                    ins.opcode = OpCodes.Call;
                    ins.operand = shimButton;
                }
                else if (ins.Calls(getAxis))
                {
                    ins.opcode = OpCodes.Call;
                    ins.operand = shimAxis;
                }
            }
            return list;
        }

        /// <summary>The game drops body input while the UI has focus, which it reads from the event system and the
        /// mouse position. While Claude or the autopilot plays a game that isn't the window in front, neither says
        /// anything about what the person is doing, so only an open pause screen still counts. "In front" is the
        /// real foreground window: Application.isFocused stays true for a window that never had it.</summary>
        static void UiFocusedPostfix(LocalUser __instance, ref bool __result)
        {
            if (!__result || RunPilotState.Owner == InputOwner.Human || WindowKeeper.InFront) return;
            if (__instance != null && __instance.pauseScreenController != null) return;
            __result = false;
        }
    }
}
