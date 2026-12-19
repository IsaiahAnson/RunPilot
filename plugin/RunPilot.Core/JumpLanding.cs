using System;

namespace RunPilot.Core
{
    /// <summary>Ideal flight to the descending crossing of the target height.
    /// Use the body's real jump, not the path finder's bold jump limit.</summary>
    public readonly struct JumpLanding
    {
        public readonly double Seconds;
        public readonly bool Extra;
        public bool Reachable => Seconds > 0;
        readonly double power, height, speed;

        JumpLanding(double seconds, bool extra, double power, double height, double speed)
        {
            Seconds = seconds;
            Extra = extra;
            this.power = power;
            this.height = height;
            this.speed = speed;
        }

        public static JumpLanding Predict(double rise, double distance, double power, double height,
            double speed, bool spare)
        {
            if (!(power > 0 && height > 0 && speed > 0 && distance >= 0)) return default;
            // v^2 = 2gh, so time to apex = 2h/v. At the first apex a
            // second jump can add at most another jump height.
            double apex = 2 * height / power;
            if (rise <= height)
            {
                double single = apex * (1 + Math.Sqrt(1 - rise / height));
                if (distance <= speed * single) return new JumpLanding(single, false, power, height, speed);
            }
            // Leave headroom for discrete input and a short run-up. Keep
            // established boosts on long, level gaps and descending links.
            if (!spare || rise <= height || rise > 2 * height - .5) return default;
            double two = apex * (2 + Math.Sqrt(2 - rise / height));
            return distance + .5 <= speed * two ? new JumpLanding(two, true, power, height, speed) : default;
        }

        public bool TakeExtra(double verticalSpeed, double rise, double distance, bool spent) =>
            Extra && !spent && verticalSpeed <= power * .2 && verticalSpeed >= -power * .25 &&
            rise > 0 && Predict(rise, distance, power, height, speed, false).Reachable;

        // Finish a reachable link through a routine change of target. Health
        // retreats, incoming attacks and a charging zone always take priority.
        public bool Hold(double age, Goal goal, Danger danger, bool idle) =>
            Reachable && age >= 0 && age <= Math.Min(2, Seconds + .35) && idle &&
            danger == Danger.None && (goal == Goal.GoToTeleporter || goal == Goal.Fight);

        // Begin steering against sprint momentum roughly 1.8 m before
        // the target at 10 m/s. Shorten the lookahead near touchdown.
        public double Lead(double age) => Math.Clamp((Seconds - age) * .5, 0, .18);

        // Direct flight steering bypassed the agent's position updates.
        // Never reuse that agent's takeoff instruction after landing.
        public bool Replan(bool interrupted, bool missed) => Extra || interrupted || missed;

        public static bool Missed(double distance, double heightError) => distance > 5 || heightError < -2;
    }
}
