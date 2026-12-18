using System;
using System.Reflection;
using HarmonyLib;
using RunPilot.Adapter;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot.Input
{
    /// <summary>Reusable Harmony virtual-input backend for UnityEngine.Input (Legacy Input Manager).
    /// Injects keys, buttons and axes entirely inside the game process — never sends OS mouse/keyboard input.
    /// Active only when RunPilotState.Owner != InputOwner.Human; lease lapse calls ReleaseAll().</summary>
    public sealed class LegacyInputBackend : IInputBackend
    {
        static readonly LegacyInputState State = new LegacyInputState();
        static volatile bool patched;

        public string Name { get { return "unity-legacy"; } }

        public static string Install(Harmony harmony)
        {
            if (patched) return "UnityEngine.Input already patched";
            var inputType = typeof(UnityEngine.Input);
            int count = 0;

            count += PatchPostfix(harmony, inputType, "GetKey", new[] { typeof(KeyCode) }, nameof(GetKeyCodePostfix));
            count += PatchPostfix(harmony, inputType, "GetKeyDown", new[] { typeof(KeyCode) }, nameof(GetKeyDownCodePostfix));
            count += PatchPostfix(harmony, inputType, "GetKeyUp", new[] { typeof(KeyCode) }, nameof(GetKeyUpCodePostfix));
            count += PatchPostfix(harmony, inputType, "GetKey", new[] { typeof(string) }, nameof(GetKeyNamePostfix));
            count += PatchPostfix(harmony, inputType, "GetKeyDown", new[] { typeof(string) }, nameof(GetKeyDownNamePostfix));
            count += PatchPostfix(harmony, inputType, "GetKeyUp", new[] { typeof(string) }, nameof(GetKeyUpNamePostfix));
            count += PatchPostfix(harmony, inputType, "GetButton", new[] { typeof(string) }, nameof(GetButtonPostfix));
            count += PatchPostfix(harmony, inputType, "GetButtonDown", new[] { typeof(string) }, nameof(GetButtonDownPostfix));
            count += PatchPostfix(harmony, inputType, "GetButtonUp", new[] { typeof(string) }, nameof(GetButtonUpPostfix));
            count += PatchPostfix(harmony, inputType, "GetAxis", new[] { typeof(string) }, nameof(GetAxisPostfix));
            count += PatchPostfix(harmony, inputType, "GetAxisRaw", new[] { typeof(string) }, nameof(GetAxisPostfix));

            patched = true;
            return count + " UnityEngine.Input methods virtualized";
        }

        static int PatchPostfix(Harmony harmony, Type target, string methodName, Type[] paramTypes, string postfixName)
        {
            var m = target.GetMethod(methodName, BindingFlags.Public | BindingFlags.Static, null, paramTypes, null);
            if (m == null) return 0;
            var pf = typeof(LegacyInputBackend).GetMethod(postfixName, BindingFlags.NonPublic | BindingFlags.Static);
            harmony.Patch(m, postfix: new HarmonyMethod(pf));
            return 1;
        }

        static bool VirtualActive()
        {
            return RunPilotState.Armed && RunPilotState.Owner != InputOwner.Human && State.AnyActive;
        }

        static bool TryParseKey(string name, out KeyCode code)
        {
            code = KeyCode.None;
            if (string.IsNullOrEmpty(name)) return false;
            if (Enum.TryParse(name, true, out code)) return true;
            if (name.Length == 1)
            {
                char c = char.ToUpperInvariant(name[0]);
                if (c >= 'A' && c <= 'Z') { code = (KeyCode)Enum.Parse(typeof(KeyCode), c.ToString()); return true; }
                if (c >= '0' && c <= '9') { code = (KeyCode)Enum.Parse(typeof(KeyCode), "Alpha" + c); return true; }
            }
            return false;
        }

        public void PressKey(KeyCode key, long holdMs, long nowMs) { State.PressKey((int)key, holdMs, nowMs); }
        public void ReleaseKey(KeyCode key) { State.ReleaseKey((int)key); }
        public void PressButton(string name, long holdMs, long nowMs) { State.PressButton(name, holdMs, nowMs); }
        public void ReleaseButton(string name) { State.ReleaseButton(name); }
        public void SetAxis(string name, float value, long holdMs, long nowMs) { State.SetAxis(name, value, holdMs, nowMs); }
        public void ClearAxis(string name) { State.ClearAxis(name); }
        public void OnFrame(long nowMs) { State.AdvanceFrame(nowMs); }
        public void ReleaseAll() { State.ReleaseAll(); }

        // --- Harmony postfixes (zero-allocation fast path when inactive) ---

        static void GetKeyCodePostfix(KeyCode key, ref bool __result)
        {
            if (!__result && VirtualActive() && State.GetKey((int)key)) __result = true;
        }

        static void GetKeyDownCodePostfix(KeyCode key, ref bool __result)
        {
            if (!__result && VirtualActive() && State.GetKeyDown((int)key)) __result = true;
        }

        static void GetKeyUpCodePostfix(KeyCode key, ref bool __result)
        {
            if (!__result && VirtualActive() && State.GetKeyUp((int)key)) __result = true;
        }

        static void GetKeyNamePostfix(string name, ref bool __result)
        {
            if (!__result && VirtualActive() && TryParseKey(name, out var code) && State.GetKey((int)code)) __result = true;
        }

        static void GetKeyDownNamePostfix(string name, ref bool __result)
        {
            if (!__result && VirtualActive() && TryParseKey(name, out var code) && State.GetKeyDown((int)code)) __result = true;
        }

        static void GetKeyUpNamePostfix(string name, ref bool __result)
        {
            if (!__result && VirtualActive() && TryParseKey(name, out var code) && State.GetKeyUp((int)code)) __result = true;
        }

        static void GetButtonPostfix(string buttonName, ref bool __result)
        {
            if (!__result && VirtualActive() && State.GetButton(buttonName)) __result = true;
        }

        static void GetButtonDownPostfix(string buttonName, ref bool __result)
        {
            if (!__result && VirtualActive() && State.GetButtonDown(buttonName)) __result = true;
        }

        static void GetButtonUpPostfix(string buttonName, ref bool __result)
        {
            if (!__result && VirtualActive() && State.GetButtonUp(buttonName)) __result = true;
        }

        static void GetAxisPostfix(string axisName, ref float __result)
        {
            if (VirtualActive() && State.TryGetAxis(axisName, out float v)) __result = v;
        }
    }
}
