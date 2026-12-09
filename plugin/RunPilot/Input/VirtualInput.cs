using System;
using Rewired;
using RoR2;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>What the look controller aims the camera at: a point that may move (an entity, a group's center), or
    /// a yaw and pitch.</summary>
    internal sealed class LookTarget
    {
        /// <summary>For answers and events: the target's name, "point" or "angles".</summary>
        public string Label;

        /// <summary>The point to aim at now; null once the target is gone. Null for an angle target.</summary>
        public Func<Vector3?> Point;

        /// <summary>For an angle target; null keeps the camera's own.</summary>
        public double? Yaw, Pitch;
    }

    /// <summary>The only writer of player input (design 9.7). While the owner isn't Human the game's reads of the 10
    /// buttons, the key-item axis and the move axes get this state through VInput, and the look controller turns the
    /// camera. Main thread only, except Owner and Holders.</summary>
    internal static class VirtualInput
    {
        public static readonly VirtualButtons Buttons = new VirtualButtons();

        static readonly Deadman deadman = new Deadman();
        static double moveX, moveY;
        static V3 moveWorld;
        static bool worldMove;
        static int holders;

        /// <summary>The camera's target, or null. Set through LookController.Aim.</summary>
        public static LookTarget Look;

        /// <summary>RunPilotState.Owner, with input.owner emitted on a change, so health and the cursor shim see
        /// the same value.</summary>
        public static InputOwner Owner
        {
            get { return RunPilotState.Owner; }
            set
            {
                if (RunPilotState.Owner == value) return;
                RunPilotState.Owner = value;
                string name = value.ToString();
                Events.Emit("input.owner", w => { w.Name("owner"); w.Value(name); });
            }
        }

        /// <summary>When input nobody renews is let go (the pump's clock).</summary>
        public static long ExpiresMs { get { return deadman.ExpiresMs; } }

        public static bool Moving { get { return worldMove || moveX != 0 || moveY != 0; } }

        public static bool Active { get { return Moving || Look != null || Buttons.AnyActive; } }

        /// <summary>Why input commands are refused, or null: the shim's call sites didn't match.</summary>
        public static string OffWhy { get { return InputPatches.OffWhy; } }

        /// <summary>An input command starts here: refuses when the shim is off, makes Claude the owner and renews
        /// the dead-man timer (ttlMs of 0 means the default).</summary>
        public static void Take(int ttlMs = 0)
        {
            string why = OffWhy;
            if (why != null) throw new ApiException(ErrorKind.PreconditionFailed, "input control is off: " + why);
            Owner = InputOwner.Claude;
            deadman.Renew(Clock.Ms, ttlMs);
        }

        /// <summary>Camera-relative move axes from -1 to 1: x right, y forward.</summary>
        public static void SetMove(double x, double y)
        {
            worldMove = false;
            moveX = Math.Max(-1, Math.Min(1, x));
            moveY = Math.Max(-1, Math.Min(1, y));
        }

        /// <summary>A world direction, turned into camera-relative axes each time the game reads them.</summary>
        public static void SetMoveWorld(V3 direction)
        {
            moveX = moveY = 0;
            moveWorld = direction;
            worldMove = direction.X != 0 || direction.Z != 0;
        }

        /// <summary>All buttons up, no move, no look target. The owner stays.</summary>
        public static void ReleaseAll()
        {
            Buttons.ReleaseAll();
            moveX = moveY = 0;
            worldMove = false;
            Look = null;
        }

        /// <summary>A job that drives input holds it from its first step to its finally, so the dead-man timer
        /// waits for the job.</summary>
        public static void Hold() { holders++; }

        public static void Unhold() { if (holders > 0) holders--; }

        /// <summary>Every pump frame: lets go of input nobody renewed.</summary>
        public static void Frame(long nowMs)
        {
            if (deadman.ShouldRelease(nowMs, Active, holders)) ReleaseAll();
        }

        /// <summary>Every fixed-update tick.</summary>
        public static void Tick(long tick)
        {
            Buttons.Tick(tick);
        }

        /// <summary>The move axes the game reads now.</summary>
        public static void MoveAxes(out float x, out float y)
        {
            if (!worldMove)
            {
                x = (float)moveX;
                y = (float)moveY;
                return;
            }
            var rig = GameReads.FirstLocalUser()?.cameraRigController;
            float yaw = rig ? rig.transform.eulerAngles.y : 0f;
            var axes = LookMath.MoveAxes(moveWorld, yaw);
            x = (float)axes.x;
            y = (float)axes.y;
        }

        /// <summary>The state input.set answers with.</summary>
        public static void Write(JsonWriter w)
        {
            w.Name("owner"); w.Value(Owner.ToString());
            w.Name("held"); w.BeginArray();
            foreach (Btn b in (Btn[])Enum.GetValues(typeof(Btn)))
                if (Buttons.IsDown(b)) w.Value(b.ToString().ToLowerInvariant());
            w.EndArray();
            w.Name("move"); w.BeginObject();
            if (worldMove)
            {
                w.Name("world"); w.BeginArray();
                w.Value(moveWorld.X); w.Value(moveWorld.Y); w.Value(moveWorld.Z);
                w.EndArray();
            }
            else
            {
                w.Name("x"); w.Value(moveX);
                w.Name("y"); w.Value(moveY);
            }
            w.EndObject();
            w.Name("look"); if (Look != null) w.Value(Look.Label); else w.Null();
            w.Name("expiresInMs"); w.Value(Active ? Math.Max(0, deadman.ExpiresMs - Clock.Ms) : 0);
        }
    }

    /// <summary>What the game's Rewired reads go through once the input shim is in (InputPatches). While a human
    /// owns input every read is the real one.</summary>
    public static class VInput
    {
        public static bool GetButton(Player player, int actionId)
        {
            if (RunPilotState.Owner == InputOwner.Human) return player.GetButton(actionId);
            Btn? b = Btns.FromActionId(actionId);
            if (b == null) return false;
            bool down = VirtualInput.Buttons.IsDown(b.Value);
            // Every answer is reported, so a tap stays down until the game has read it.
            VirtualInput.Buttons.Observe(b.Value, down);
            return down;
        }

        public static float GetAxis(Player player, int actionId)
        {
            if (RunPilotState.Owner == InputOwner.Human) return player.GetAxis(actionId);
            if (actionId == Btns.KeyItemCycleAxis) return VirtualInput.Buttons.KeyItemAxis(Time.frameCount);
            if (actionId != 0 && actionId != 1) return 0f;   // 12 and 13 are UI axes the game adds to the move
            VirtualInput.MoveAxes(out float x, out float y);
            return actionId == 0 ? x : y;
        }
    }
}
