using System;
using RoR2;
using RoR2.CameraModes;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Turns the camera for Claude and the autopilot (design 9.7): a postfix on the private
    /// CameraRigController.EarlyUpdate, right after the game applied the mouse's look input, feeds the camera mode one
    /// more look input that puts the camera's ray through the target. It works for the first local user's rig, while
    /// the owner isn't Human and VirtualInput.Look is set. The ray it measures is the one the last LateUpdate drew,
    /// so recoil and the over-the-shoulder offset are corrected from what is on screen; it settles in a few frames.
    /// While the rig blends between camera states the picture lags behind the angles, so then it sets the angles
    /// from the pivot instead. EarlyUpdate does nothing on a frame with no delta time, and neither does this.</summary>
    internal static class LookController
    {
        /// <summary>The angle between the camera's ray and the target when the controller last ran, in degrees.</summary>
        public static double ErrorDeg { get; private set; }

        /// <summary>The camera ray's yaw and pitch when the controller last ran.</summary>
        public static double Yaw { get; private set; }
        public static double Pitch { get; private set; }

        /// <summary>How far the target moved, seen from the camera, between the controller's last two runs. The ray
        /// is the one last drawn, so it trails a moving target by this much (LookSettle).</summary>
        public static double StepDeg { get; private set; }

        /// <summary>True while the rig blends between two views: the picture then trails the aim.</summary>
        public static bool Blending { get; private set; }

        static Vector3 lastTo;

        /// <summary>How many frames the controller has turned the camera for the current target.</summary>
        public static int Frames { get; private set; }

        /// <summary>Set when the target went away (it died, or its group has no living body); the look is cleared.</summary>
        public static string Lost { get; private set; }

        static long lastWarnMs = -60000;

        public static void Install(HarmonyLib.Harmony harmony)
        {
            bool ok = false;
            string detail;
            try
            {
                Bind.Field(PluginRows.CameraRigModeContext);
                Bind.Field(PluginRows.CameraRigTargetParams);
                Bind.Field(PluginRows.TargetParamsPivot);
                Bind.Field(PluginRows.CameraRigLerpTime);
                Bind.Property(PluginRows.TargetParamsCurrentData);
                Bind.Property(PluginRows.CameraRigMode);
                Bind.Property(PluginRows.LocalUserRig);
                Bind.Method(PluginRows.CameraRigGetCameraRay);
                Bind.Method(PluginRows.CameraModeApplyLookInput);
                harmony.Patch(Bind.Method(PluginRows.CameraRigEarlyUpdate), postfix: new HarmonyLib.HarmonyMethod(typeof(LookController), nameof(Postfix)));
                ok = true;
                detail = "a postfix on CameraRigController.EarlyUpdate";
            }
            catch (Exception e)
            {
                detail = e.GetType().Name + ": " + e.Message;
                installFailed = detail;
            }
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("look", ok, detail));

            // The game reads mouse and stick look in the camera mode, not through the input shim. Without this
            // the person's real mouse turned the lab camera while they used another window.
            bool shield = false;
            string shieldDetail;
            try
            {
                harmony.Patch(Bind.Method(PluginRows.CameraModeCollectLookInput), postfix: new HarmonyLib.HarmonyMethod(typeof(LookController), nameof(CollectPostfix)));
                shield = true;
                shieldDetail = "a postfix on CameraModeBase.CollectLookInput drops the person's look input while the owner isn't Human";
            }
            catch (Exception e)
            {
                shieldDetail = e.GetType().Name + ": " + e.Message;
            }
            lock (RunPilotState.SelfTests)
                RunPilotState.SelfTests.Add(new SelfTest("look_shield", shield, shieldDetail));
        }

        static string installFailed;

        /// <summary>Starts aiming at a target. Throws when the look controller isn't installed.</summary>
        public static void Aim(LookTarget target)
        {
            if (installFailed != null) throw new ApiException(ErrorKind.PreconditionFailed, "camera control is off: " + installFailed);
            VirtualInput.Look = target;
            Frames = 0;
            Lost = null;
            ErrorDeg = StepDeg = double.NaN;
        }

        public static void Stop()
        {
            VirtualInput.Look = null;
        }

        static void CollectPostfix(ref CameraModeBase.CollectLookInputResult result)
        {
            if (RunPilotState.Owner != InputOwner.Human) result.lookInput = Vector2.zero;
        }

        static void Postfix(CameraRigController __instance, ref CameraModeBase.CameraModeContext ___cameraModeContext, float ___lerpCameraTime)
        {
            try
            {
                var target = VirtualInput.Look;
                if (target == null || RunPilotState.Owner == InputOwner.Human) return;
                if (Time.deltaTime == 0f || __instance.isCutscene) return;   // EarlyUpdate skipped its own work
                var user = GameReads.FirstLocalUser();
                if (user == null || user.cameraRigController != __instance) return;
                var mode = __instance.cameraMode;
                if (mode == null || !___cameraModeContext.targetInfo.isViewerControlled) return;

                Ray ray = __instance.GetCameraRay();
                var dir = V(ray.direction);
                var now = AimMath.YawPitch(new V3(0, 0, 0), dir);
                Yaw = now.yaw;
                Pitch = now.pitch;

                double dYaw, dPitch, error, step = 0;
                if (target.Point != null)
                {
                    Vector3? point = target.Point();
                    if (point == null)
                    {
                        Lost = "the look target is gone";
                        VirtualInput.Look = null;
                        return;
                    }
                    Vector3 to = point.Value - ray.origin;
                    step = Frames == 0 ? double.NaN : AimMath.Angle(V(lastTo), V(to));
                    lastTo = to;
                    Vector3 pivot = Pivot(__instance, ray);
                    var angles = ___cameraModeContext.targetInfo.networkedViewAngles;
                    if (___lerpCameraTime < 1f && angles && angles.hasEffectiveAuthority)
                    {
                        // The rig is blending: the picture trails the angles, so set the angles themselves.
                        var want = AimMath.YawPitch(V(pivot), V(point.Value));
                        dYaw = AimMath.Delta(angles.viewAngles.yaw, want.yaw);
                        dPitch = AimMath.ClampPitch(want.pitch) - angles.viewAngles.pitch;
                        error = AimMath.Angle(dir, V(point.Value - ray.origin));
                    }
                    else
                    {
                        var turn = LookMath.Toward(V(ray.origin), dir, V(pivot), V(point.Value));
                        dYaw = turn.dYaw;
                        dPitch = turn.dPitch;
                        error = turn.errorDeg;
                    }
                }
                else
                {
                    var turn = LookMath.Angles(dir, target.Yaw ?? now.yaw, target.Pitch ?? now.pitch);
                    dYaw = turn.dYaw;
                    dPitch = turn.dPitch;
                    error = turn.errorDeg;
                }
                ErrorDeg = error;
                StepDeg = step;
                Blending = ___lerpCameraTime < 1f;
                Frames++;
                if (Math.Abs(dYaw) < 0.001 && Math.Abs(dPitch) < 0.001) return;

                // The camera mode adds x to the yaw and takes y from the pitch, then clamps the pitch to its own range.
                var args = new CameraModeBase.ApplyLookInputArgs { lookInput = new Vector2((float)dYaw, (float)-dPitch) };
                mode.ApplyLookInput(in ___cameraModeContext, in args);
            }
            catch (Exception e)
            {
                long ms = Clock.Ms;
                if (ms - lastWarnMs < 60000) return;
                lastWarnMs = ms;
                RunPilotState.Log?.LogWarning("RunPilot: the look controller failed: " + e.GetType().Name + ": " + e.Message);
            }
        }

        /// <summary>The point the camera orbits, as CameraModePlayerBasic.CalculateTargetPivotPosition has it; the
        /// camera itself when the rig has no target params.</summary>
        static Vector3 Pivot(CameraRigController rig, Ray ray)
        {
            var tp = rig.targetParams;
            if (!tp) return ray.origin;
            Vector3 at = tp.cameraPivotTransform ? tp.cameraPivotTransform.position : tp.transform.position;
            return at + new Vector3(0f, tp.currentCameraParamsData.pivotVerticalOffset.value, 0f);   // a ref return: bound at compile time
        }

        static V3 V(Vector3 v) { return new V3(v.x, v.y, v.z); }
    }
}
