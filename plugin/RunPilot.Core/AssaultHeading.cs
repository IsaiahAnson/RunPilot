namespace RunPilot.Core
{
    /// <summary>Focused Assault takes its direction at the end of preparation.
    /// A new aim target in that interval can reverse a checked dash.</summary>
    public struct AssaultHeading
    {
        bool armed, entered;
        double pendingUntil;

        // The navigator can bend a melee approach around obstacles. Require
        // at least half the horizontal dash speed along the issued move.
        public static bool Aligned(double x, double z, double ax, double az)
        {
            double move = x*x + z*z, aim = ax*ax + az*az, dot = x*ax + z*az;
            return move >= .0001 && aim >= .0001 && dot > 0 && 4*dot*dot >= move*aim;
        }

        public void Arm(double now)
        {
            armed = true;
            entered = false;
            pendingUntil = now + .2;
        }

        public bool Hold(double now, bool preparing)
        {
            if (!armed) return false;
            if (preparing) entered = true;
            else if (entered || now >= pendingUntil) armed = false;
            return armed;
        }
    }
}
