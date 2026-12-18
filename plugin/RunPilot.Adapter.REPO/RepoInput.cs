using System;
using System.Collections.Generic;
using System.Reflection;
using HarmonyLib;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot.Adapter.REPO
{
    /// <summary>Virtual input bridge for R.E.P.O.: injects both R.E.P.O.'s InputManager (InputKey actions +
    /// movement vector) and Unity Legacy KeyCodes (F3-F6 mod hotkeys) via Harmony postfixes — zero OS input.</summary>
    internal sealed class RepoInput : IInputBackend
    {
        static readonly LegacyInputState KeyState = new LegacyInputState();
        static readonly LegacyInputState ActionState = new LegacyInputState();
        static volatile bool patched;

        static readonly Dictionary<string, InputKey> ButtonToAction = new Dictionary<string, InputKey>(StringComparer.OrdinalIgnoreCase)
        {
            ["primary"] = InputKey.Grab,
            ["secondary"] = InputKey.Rotate,
            ["grab"] = InputKey.Grab,
            ["interact"] = InputKey.Interact,
            ["jump"] = InputKey.Jump,
            ["crouch"] = InputKey.Crouch,
            ["sprint"] = InputKey.Sprint,
            ["tumble"] = InputKey.Tumble,
            ["inventory1"] = InputKey.Inventory1,
            ["inventory2"] = InputKey.Inventory2,
            ["inventory3"] = InputKey.Inventory3,
            ["map"] = InputKey.Map,
            ["menu"] = InputKey.Menu,
        };

        static readonly Dictionary<string, KeyCode> ButtonToKeyCode = new Dictionary<string, KeyCode>(StringComparer.OrdinalIgnoreCase)
        {
            ["f3"] = KeyCode.F3,
            ["f4"] = KeyCode.F4,
            ["f5"] = KeyCode.F5,
            ["f6"] = KeyCode.F6,
        };

        readonly IInputBackend fallback;

        public RepoInput(IInputBackend fallback)
        {
            this.fallback = fallback;
        }

        public string Name { get { return "repo-input"; } }

        public static string Install(Harmony harmony)
        {
            if (patched) return "InputManager already virtualized";
            var t = typeof(InputManager);
            var flags = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance;
            int n = 0;

            void Patch(string methodName, Type[] paramTypes, string postfixName)
            {
                var m = t.GetMethod(methodName, flags, null, paramTypes, null);
                if (m == null) throw new LayerFailed("InputManager." + methodName + " not found");
                var pf = typeof(RepoInput).GetMethod(postfixName, BindingFlags.NonPublic | BindingFlags.Static);
                harmony.Patch(m, postfix: new HarmonyMethod(pf));
                n++;
            }

            Patch("KeyDown", new[] { typeof(InputKey), typeof(bool) }, nameof(KeyDownPostfix));
            Patch("KeyHold", new[] { typeof(InputKey), typeof(bool) }, nameof(KeyHoldPostfix));
            Patch("KeyUp", new[] { typeof(InputKey), typeof(bool) }, nameof(KeyUpPostfix));
            Patch("GetMovement", Type.EmptyTypes, nameof(GetMovementPostfix));
            Patch("GetMovementX", new[] { typeof(bool) }, nameof(GetMovementXPostfix));
            Patch("GetMovementY", new[] { typeof(bool) }, nameof(GetMovementYPostfix));

            patched = true;
            return n + " InputManager methods virtualized";
        }

        public static bool TryMapButton(string name, out InputKey action, out KeyCode key)
        {
            action = InputKey.Movement;
            key = KeyCode.None;
            if (string.IsNullOrWhiteSpace(name)) return false;
            string s = name.Trim();
            if (ButtonToAction.TryGetValue(s, out action)) return true;
            if (ButtonToKeyCode.TryGetValue(s, out key)) return true;
            if (Enum.TryParse(s, true, out action)) return true;
            if (Enum.TryParse(s, true, out key) && key != KeyCode.None) return true;
            return false;
        }

        public void PressKey(KeyCode key, long holdMs, long nowMs)
        {
            KeyState.PressKey((int)key, holdMs, nowMs);
            fallback?.PressKey(key, holdMs, nowMs);
        }

        public void ReleaseKey(KeyCode key)
        {
            KeyState.ReleaseKey((int)key);
            fallback?.ReleaseKey(key);
        }

        public void PressButton(string name, long holdMs, long nowMs)
        {
            if (TryMapButton(name, out var action, out var key))
            {
                if (key != KeyCode.None)
                {
                    PressKey(key, holdMs, nowMs);
                    return;
                }
                ActionState.PressKey((int)action, holdMs, nowMs);
                return;
            }
            fallback?.PressButton(name, holdMs, nowMs);
        }

        public void ReleaseButton(string name)
        {
            if (TryMapButton(name, out var action, out var key))
            {
                if (key != KeyCode.None)
                {
                    ReleaseKey(key);
                    return;
                }
                ActionState.ReleaseKey((int)action);
                return;
            }
            fallback?.ReleaseButton(name);
        }

        public void SetAxis(string name, float value, long holdMs, long nowMs)
        {
            ActionState.SetAxis(name, value, holdMs, nowMs);
            fallback?.SetAxis(name, value, holdMs, nowMs);
        }

        public void ClearAxis(string name)
        {
            ActionState.ClearAxis(name);
            fallback?.ClearAxis(name);
        }

        public void OnFrame(long nowMs)
        {
            KeyState.AdvanceFrame(nowMs);
            ActionState.AdvanceFrame(nowMs);
            fallback?.OnFrame(nowMs);
        }

        public void ReleaseAll()
        {
            KeyState.ReleaseAll();
            ActionState.ReleaseAll();
            fallback?.ReleaseAll();
        }

        static bool Active()
        {
            return RunPilotState.Armed && RunPilotState.Owner != InputOwner.Human && ActionState.AnyActive;
        }

        static void KeyDownPostfix(InputKey key, ref bool __result)
        {
            if (!__result && Active() && ActionState.GetKeyDown((int)key)) __result = true;
        }

        static void KeyHoldPostfix(InputKey key, ref bool __result)
        {
            if (!__result && Active() && ActionState.GetKey((int)key)) __result = true;
        }

        static void KeyUpPostfix(InputKey key, ref bool __result)
        {
            if (!__result && Active() && ActionState.GetKeyUp((int)key)) __result = true;
        }

        static void GetMovementPostfix(ref Vector2 __result)
        {
            if (!Active()) return;
            bool hasX = ActionState.TryGetAxis("Horizontal", out float x);
            bool hasY = ActionState.TryGetAxis("Vertical", out float y);
            if (hasX || hasY) __result = new Vector2(hasX ? x : __result.x, hasY ? y : __result.y);
        }

        static void GetMovementXPostfix(ref float __result)
        {
            if (Active() && ActionState.TryGetAxis("Horizontal", out float x)) __result = x;
        }

        static void GetMovementYPostfix(ref float __result)
        {
            if (Active() && ActionState.TryGetAxis("Vertical", out float y)) __result = y;
        }
    }
}
