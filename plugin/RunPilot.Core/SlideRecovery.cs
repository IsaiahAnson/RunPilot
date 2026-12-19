using System;

namespace RunPilot.Core
{
    /// <summary>A short, unplanned slide off the walkable floor. Leave
    /// ordinary jumps, planned descents and full-speed falls alone.</summary>
    public static class SlideRecovery
    {
        public static bool Check(bool approach, bool grounded, bool intentional, bool dropping,
            double vertical, double horizontal) =>
            approach && !grounded && !intentional && !dropping && vertical < -.25 && vertical >= -9 &&
            horizontal > .05 && horizontal < 5;

        // One tick before drift starts the body can still be falling
        // straight down. Keep sprint off while confirming the slide.
        public static bool Settle(double vertical, double horizontal, double elapsed) =>
            vertical <= 0 && vertical >= -9 && horizontal <= .05 && elapsed < .15;

        public static bool OnFace(double normalY, double slopeLimit, double belowFeet, double? alignment) =>
            normalY > .05 && normalY < Math.Cos(Math.Clamp(slopeLimit, 0, 89) * Math.PI / 180) &&
            belowFeet >= 0 && belowFeet <= 1.6 && (!alignment.HasValue || alignment > .75);

        public static bool Support(double normalY, double rise, double jump, bool runout = false) =>
            normalY >= .8 && rise >= (runout ? -FightMove.EdgeDropM : -2) && rise <= Math.Min(jump, 2);

        // The motor can touch the rim briefly during the dash.
        public static bool Contact(bool grounded, bool blinking) => grounded && !blinking;

        public static bool Landed(double forward, double lateral, double rise, bool blinked) =>
            forward >= 2 && forward <= (blinked ? 16 : 7) && Math.Abs(lateral) <= 2 &&
            rise >= (blinked ? -FightMove.EdgeDropM : -2) && rise <= 2;

        // Mini Blink uses the movement input. Wait for the game to read
        // the intended direction, but never use a stale ground probe.
        public static bool CanBlink(double elapsed, double alignment, double moved, double speed) =>
            elapsed > 0 && elapsed <= .2 && alignment >= .99 && moved <= 1.5 && speed > 0 && speed <= 8;
    }
}
