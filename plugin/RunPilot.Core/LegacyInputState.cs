using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>Pure state machine for Harmony-injected Unity Legacy Input (UnityEngine.Input.GetKey*, GetButton*,
    /// GetAxis*). Keeps RunPilot.Core Unity-free by storing key codes as ints and timestamps as monotonic ms.
    /// Every hold carries a dead-man deadline capped at MaxHoldMs so a lost caller never leaves a key stuck.</summary>
    public sealed class LegacyInputState
    {
        public const long MaxHoldMs = 30000;

        sealed class Hold
        {
            public long ExpiresMs;
            public float Value;
        }

        readonly object gate = new object();
        readonly Dictionary<int, Hold> heldKeys = new Dictionary<int, Hold>();
        readonly HashSet<int> downKeys = new HashSet<int>();
        readonly HashSet<int> upKeys = new HashSet<int>();

        readonly Dictionary<string, Hold> heldButtons = new Dictionary<string, Hold>(StringComparer.Ordinal);
        readonly HashSet<string> downButtons = new HashSet<string>(StringComparer.Ordinal);
        readonly HashSet<string> upButtons = new HashSet<string>(StringComparer.Ordinal);

        readonly Dictionary<string, Hold> axes = new Dictionary<string, Hold>(StringComparer.Ordinal);

        public bool AnyActive
        {
            get
            {
                lock (gate)
                    return heldKeys.Count > 0 || downKeys.Count > 0 || upKeys.Count > 0
                        || heldButtons.Count > 0 || downButtons.Count > 0 || upButtons.Count > 0
                        || axes.Count > 0;
            }
        }

        /// <summary>Presses a key code for holdMs (0 = one-frame tap; clamped to MaxHoldMs).</summary>
        public void PressKey(int keyCode, long holdMs, long nowMs)
        {
            long dur = ClampHold(holdMs);
            lock (gate)
            {
                bool alreadyHeld = heldKeys.ContainsKey(keyCode);
                heldKeys[keyCode] = new Hold { ExpiresMs = nowMs + dur };
                upKeys.Remove(keyCode);
                if (!alreadyHeld) downKeys.Add(keyCode);
            }
        }

        /// <summary>Releases a held key code, firing a one-frame KeyUp edge if it was held.</summary>
        public void ReleaseKey(int keyCode)
        {
            lock (gate)
            {
                if (heldKeys.Remove(keyCode)) upKeys.Add(keyCode);
                downKeys.Remove(keyCode);
            }
        }

        /// <summary>Presses a named Unity Input button for holdMs (0 = one-frame tap; clamped to MaxHoldMs).</summary>
        public void PressButton(string name, long holdMs, long nowMs)
        {
            if (string.IsNullOrEmpty(name)) return;
            long dur = ClampHold(holdMs);
            lock (gate)
            {
                bool alreadyHeld = heldButtons.ContainsKey(name);
                heldButtons[name] = new Hold { ExpiresMs = nowMs + dur };
                upButtons.Remove(name);
                if (!alreadyHeld) downButtons.Add(name);
            }
        }

        /// <summary>Releases a held named button, firing a one-frame ButtonUp edge if it was held.</summary>
        public void ReleaseButton(string name)
        {
            if (string.IsNullOrEmpty(name)) return;
            lock (gate)
            {
                if (heldButtons.Remove(name)) upButtons.Add(name);
                downButtons.Remove(name);
            }
        }

        /// <summary>Overrides a named Unity Input axis to value (clamped to [-1, 1]) until nowMs + holdMs.</summary>
        public void SetAxis(string name, float value, long holdMs, long nowMs)
        {
            if (string.IsNullOrEmpty(name)) return;
            long dur = Math.Max(1, ClampHold(holdMs));
            float clamped = value < -1f ? -1f : value > 1f ? 1f : value;
            lock (gate)
            {
                axes[name] = new Hold { Value = clamped, ExpiresMs = nowMs + dur };
            }
        }

        public void ClearAxis(string name)
        {
            if (string.IsNullOrEmpty(name)) return;
            lock (gate) axes.Remove(name);
        }

        /// <summary>Called once per frame after the game's Update (or at start of next frame): clears last frame's
        /// one-shot edges and expires any holds whose deadline has passed.</summary>
        public void AdvanceFrame(long nowMs)
        {
            lock (gate)
            {
                downKeys.Clear();
                upKeys.Clear();
                downButtons.Clear();
                upButtons.Clear();

                if (heldKeys.Count > 0)
                {
                    foreach (var kv in heldKeys.Where(x => nowMs >= x.Value.ExpiresMs).ToList())
                    {
                        heldKeys.Remove(kv.Key);
                        upKeys.Add(kv.Key);
                    }
                }
                if (heldButtons.Count > 0)
                {
                    foreach (var kv in heldButtons.Where(x => nowMs >= x.Value.ExpiresMs).ToList())
                    {
                        heldButtons.Remove(kv.Key);
                        upButtons.Add(kv.Key);
                    }
                }
                if (axes.Count > 0)
                {
                    foreach (var kv in axes.Where(x => nowMs >= x.Value.ExpiresMs).ToList())
                        axes.Remove(kv.Key);
                }
            }
        }

        /// <summary>Immediately releases every held key, button and axis (lease lapse or human takeover).</summary>
        public void ReleaseAll()
        {
            lock (gate)
            {
                foreach (var k in heldKeys.Keys) upKeys.Add(k);
                heldKeys.Clear();
                downKeys.Clear();
                foreach (var b in heldButtons.Keys) upButtons.Add(b);
                heldButtons.Clear();
                downButtons.Clear();
                axes.Clear();
            }
        }

        public bool GetKey(int keyCode)
        {
            lock (gate) return heldKeys.ContainsKey(keyCode);
        }

        public bool GetKeyDown(int keyCode)
        {
            lock (gate) return downKeys.Contains(keyCode);
        }

        public bool GetKeyUp(int keyCode)
        {
            lock (gate) return upKeys.Contains(keyCode);
        }

        public bool GetButton(string name)
        {
            if (string.IsNullOrEmpty(name)) return false;
            lock (gate) return heldButtons.ContainsKey(name);
        }

        public bool GetButtonDown(string name)
        {
            if (string.IsNullOrEmpty(name)) return false;
            lock (gate) return downButtons.Contains(name);
        }

        public bool GetButtonUp(string name)
        {
            if (string.IsNullOrEmpty(name)) return false;
            lock (gate) return upButtons.Contains(name);
        }

        public bool TryGetAxis(string name, out float value)
        {
            value = 0f;
            if (string.IsNullOrEmpty(name)) return false;
            lock (gate)
            {
                if (!axes.TryGetValue(name, out var h)) return false;
                value = h.Value;
                return true;
            }
        }

        static long ClampHold(long holdMs)
        {
            if (holdMs < 0) return 0;
            return holdMs > MaxHoldMs ? MaxHoldMs : holdMs;
        }
    }
}
