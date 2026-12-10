using System;

namespace RunPilot.Core
{
    /// <summary>The look controller's and the move shim's geometry, in Unity's axes and euler degrees.</summary>
    public static class LookMath
    {
        /// <summary>Closer than this to the aim line's pivot point, a target gives no direction.</summary>
        public const double MinTargetM = 0.05;

        const double Rad = Math.PI / 180.0;

        /// <summary>A world direction as the game's camera-relative move axes (x right, y forward) for a camera
        /// yaw: the game turns the axes back by that yaw. Height is ignored and the result has length 1, or 0
        /// for a direction with no horizontal part.</summary>
        public static (double x, double y) MoveAxes(V3 world, double cameraYaw)
        {
            double len = Math.Sqrt(world.X * world.X + world.Z * world.Z);
            if (!(len > 1e-9)) return (0, 0);
            double wx = world.X / len, wz = world.Z / len;
            double sin = Math.Sin(cameraYaw * Rad), cos = Math.Cos(cameraYaw * Rad);
            return (wx * cos - wz * sin, wx * sin + wz * cos);
        }

        /// <summary>How far to turn the camera so its ray passes through a target. The camera orbits a pivot, so
        /// the turn is measured from the point of the ray nearest the pivot: that point barely moves as the camera
        /// turns, while the ray's origin swings round behind it. The pitch aimed for is clamped; errorDeg is the
        /// angle between the ray as it is and the target seen from the ray's origin.</summary>
        public static (double dYaw, double dPitch, double errorDeg) Toward(V3 rayOrigin, V3 rayDir, V3 pivot, V3 target)
        {
            double dl = Math.Sqrt(rayDir.X * rayDir.X + rayDir.Y * rayDir.Y + rayDir.Z * rayDir.Z);
            if (!(dl > 1e-9)) return (0, 0, 0);
            var d = new V3(rayDir.X / dl, rayDir.Y / dl, rayDir.Z / dl);
            double along = (pivot.X - rayOrigin.X) * d.X + (pivot.Y - rayOrigin.Y) * d.Y + (pivot.Z - rayOrigin.Z) * d.Z;
            var near = new V3(rayOrigin.X + d.X * along, rayOrigin.Y + d.Y * along, rayOrigin.Z + d.Z * along);
            var toTarget = new V3(target.X - near.X, target.Y - near.Y, target.Z - near.Z);
            double dist = Math.Sqrt(toTarget.X * toTarget.X + toTarget.Y * toTarget.Y + toTarget.Z * toTarget.Z);
            double error = AimMath.Angle(d, new V3(target.X - rayOrigin.X, target.Y - rayOrigin.Y, target.Z - rayOrigin.Z));
            if (!(dist >= MinTargetM)) return (0, 0, error);
            var now = AimMath.YawPitch(new V3(0, 0, 0), d);
            var want = AimMath.YawPitch(near, target);
            return (AimMath.Delta(now.yaw, want.yaw), AimMath.ClampPitch(want.pitch) - now.pitch, error);
        }

        /// <summary>How far to turn the camera so its ray points along a yaw and a (clamped) pitch.</summary>
        public static (double dYaw, double dPitch, double errorDeg) Angles(V3 rayDir, double yaw, double pitch)
        {
            double p = AimMath.ClampPitch(pitch);
            var now = AimMath.YawPitch(new V3(0, 0, 0), rayDir);
            var want = Direction(yaw, p);
            return (AimMath.Delta(now.yaw, yaw), p - now.pitch, AimMath.Angle(rayDir, want));
        }

        /// <summary>The unit vector a yaw and pitch look along.</summary>
        public static V3 Direction(double yaw, double pitch)
        {
            double cp = Math.Cos(pitch * Rad);
            return new V3(cp * Math.Sin(yaw * Rad), -Math.Sin(pitch * Rad), cp * Math.Cos(yaw * Rad));
        }
    }

    /// <summary>Virtual input's dead-man timer: every input command renews it, and input nobody renewed is let go
    /// once it runs out, unless a job (act, the autopilot) holds input. Times are the pump's clock, in ms.</summary>
    public sealed class Deadman
    {
        public const int DefaultTtlMs = 3000;

        public long ExpiresMs { get; private set; }

        /// <summary>ttlMs of 0 or less means the default.</summary>
        public void Renew(long nowMs, int ttlMs)
        {
            ExpiresMs = nowMs + (ttlMs > 0 ? ttlMs : DefaultTtlMs);
        }

        /// <summary>True when input is active, no job holds it and the timer ran out.</summary>
        public bool ShouldRelease(long nowMs, bool active, int holders)
        {
            return active && holders <= 0 && nowMs >= ExpiresMs;
        }
    }
}
