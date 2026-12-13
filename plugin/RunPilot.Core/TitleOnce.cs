using System;

namespace RunPilot.Core
{
    /// <summary>When the game's title screen is loaded: once, on the first frame that has loading finished and the
    /// game's last start-up steps done. Those run after loading, one a frame (asset references, the logbook), and a
    /// run started before them finds nulls that look like a mod's fault.</summary>
    public sealed class TitleOnce
    {
        /// <summary>How long the late steps get after loading. A mod can break the logbook for good.</summary>
        public const double LateLimitS = 10;

        /// <summary>A count of asset loads that hasn't fallen for this long isn't going to: a load with a bad key
        /// never ends.</summary>
        public const double AssetsStuckS = 2;

        /// <summary>The most that one frame counts towards the wait for assets. Their number only falls in a frame, so a long
        /// one says nothing about the loads.</summary>
        public const double LongestFrameS = 0.1;

        /// <summary>The late steps are over after this many frames, when nothing watches them: the game runs at least one
        /// a frame, and has 42 of its own.</summary>
        public const int LateFrames = 120;

        double? loadedS, lastS;
        double waitedS, sameS;
        int fewest, frames;
        bool asked;

        /// <summary>Call once a frame while nothing watches the late steps: whether they have had their frames.</summary>
        public bool Counted(bool loadFinished)
        {
            if (loadFinished && frames <= LateFrames) frames++;
            return frames > LateFrames;
        }

        /// <summary>True once the late steps are done, or have had their time.</summary>
        public bool Settled { get; private set; }

        /// <summary>True when they weren't done in time.</summary>
        public bool GaveUp { get; private set; }

        /// <summary>Call once a frame. True once, on the frame to load the title; never while it is already up.</summary>
        public bool Frame(double nowS, bool loadFinished, bool lateDone, bool titleUp)
        {
            if (asked || !loadFinished) return false;
            if (loadedS == null) loadedS = nowS;
            GaveUp = !lateDone && nowS - loadedS.Value >= LateLimitS;
            Settled = lateDone || GaveUp;
            asked = Settled;
            return asked && !titleUp;
        }

        /// <summary>True once the assets the late steps asked for are in, or have had their time. A step only starts
        /// its loads; the fields they fill are null until then.</summary>
        public bool AssetsIn { get; private set; }

        /// <summary>Call once a frame after Settled while the title is up, with how many asset loads still run.</summary>
        public void Assets(double nowS, int running)
        {
            if (AssetsIn || !Settled) return;
            double frame = lastS == null ? 0 : Math.Min(nowS - lastS.Value, LongestFrameS);
            bool fell = lastS == null || running < fewest;
            lastS = nowS;
            waitedS += frame;
            sameS = fell ? 0 : sameS + frame;
            if (fell) fewest = running;
            AssetsIn = running <= 0 || sameS >= AssetsStuckS || waitedS >= LateLimitS;
        }

        /// <summary>True only when they really are in: not one was still loading when the wait ended.</summary>
        public bool AssetsLoaded { get { return AssetsIn && fewest <= 0; } }
    }
}
