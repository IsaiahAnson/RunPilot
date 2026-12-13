using System;

namespace RunPilot.Core
{
    /// <summary>Whether a body is still spawning in. Until its Body state machine leaves the state it spawned with,
    /// the game reads no movement, jump or skill input for it: a tap then does nothing.</summary>
    public static class SpawnIn
    {
        /// <summary>now is the machine's state (null before its first one). A monster spawns in its machine's initial
        /// state, a survivor in its body's preferred one; a machine can also start in its main state, which is never
        /// a spawn. Any other state, such as the idle one a seat puts its rider in, isn't one either.</summary>
        public static bool Playing(Type now, Type initial, Type preferred, Type main)
        {
            if (now == null) return true;
            return now != main && (now == initial || now == preferred);
        }
    }

    /// <summary>When a look that waits for its target is done. The ray is measured on the last frame drawn, so on a
    /// moving target, or from a moving saddle, it is always one frame's movement behind, however good the aim: that
    /// much is allowed. A look that has stopped getting closer is done too; its target is out of the camera's reach.</summary>
    public sealed class LookSettle
    {
        const double SettleDeg = 0.25, Closer = 0.9;
        const int SettleFrames = 3, StuckFrames = 6;

        int last, stuck;
        double best = double.PositiveInfinity;

        /// <summary>True when the last frame counted had the ray on the target.</summary>
        public bool OnTarget { get; private set; }

        /// <summary>One reading of the look controller; true once the look is done. frames is the controller's own
        /// count, so a frame it skipped isn't counted twice. stepDeg is how far the target moved, seen from the camera,
        /// since the frame before (NaN on the first). While the rig blends between two views the picture creeps
        /// towards the aim, so that never counts as stuck, and its movement isn't the target's.</summary>
        public bool Frame(int frames, double errorDeg, double stepDeg, bool blending)
        {
            if (frames <= last || double.IsNaN(errorDeg)) return false;
            last = frames;
            OnTarget = errorDeg <= SettleDeg + (blending || double.IsNaN(stepDeg) ? 0 : stepDeg);
            if (OnTarget && frames >= SettleFrames) return true;
            if (errorDeg < best * Closer)
            {
                best = errorDeg;
                stuck = 0;
            }
            else if (!blending) stuck++;
            return stuck >= StuckFrames;
        }
    }
}
