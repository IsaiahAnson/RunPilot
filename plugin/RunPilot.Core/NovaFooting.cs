using System;

namespace RunPilot.Core
{
    public enum NovaMove { Normal, Hold, Left, Right, Inward }

    /// <summary>Reserve ground in the direction a visible Vagrant charge can
    /// push the player. A real cover route takes precedence.</summary>
    public static class NovaFooting
    {
        // Roost replay: 11.17 m of travel after impact. The extra space out
        // to EdgeLookM lets a running body slow before using that margin.
        public const double PushM = 12, StepM = 1.5;

        /// <summary>The two heights above the floor at which the way is looked along. Down rays start at HeadM.</summary>
        public const double KneeM = 1, HeadM = 3;

        /// <summary>Half the width of a body, and how far apart the lines that meet one steep face may end. Between knee
        /// and head height that is 63 degrees or steeper.</summary>
        public const double HalfBodyM = .5, FaceM = 1;

        // A face right at a metre mark belongs to the metre before it, whatever the rounding says.
        const double MarkM = .1;

        // Roost has steep cross-slopes. Only follow one along its contour
        // toward equal or flatter ground, staying within the walkable slope.
        public static bool StepSupported(double currentY, double nextY, double rise) =>
            nextY >= .5 ? Math.Abs(rise) <= 1 :
            currentY >= .35 && nextY >= currentY && Math.Abs(rise) <= .5;

        /// <summary>Whether there is ground at every metre of the push from the floor at at, straight away from the
        /// charge. For a pilot in the open, whom the blast does push: no wall is counted on to stop it. A point right
        /// below the charge, or a charge at an unknown place, has no known way: no.</summary>
        public static bool RoomToPush(V3 at, V3 origin, Func<V3, bool> ground)
        {
            if (!Away(at, origin, out double x, out double z)) return false;
            for (int m = 1; m <= PushM; m++)
                if (!ground(new V3(at.X + x * m, at.Y, at.Z + z * m))) return false;
            return true;
        }

        /// <summary>The same for a spot behind cover, where more terrain often stands right behind the pilot. A steep
        /// face ends the look, because it ends the push too (see Stops). Any other rise is followed upward, and the look
        /// goes on past its crest: a drop can lie behind it. The highest floor so far counts from there on: a fall is
        /// measured from it, and a face has to stand above it. Missing ground is a no.
        /// floor gives the height of the ground at a point, looked for from HeadM above that point to EdgeDropM below
        /// it. hit gives how far along a line the first terrain is. Both give null when there is none.</summary>
        public static bool RoomBehindCover(V3 at, V3 origin, Func<V3, double?> floor, Func<V3, V3, double?> hit)
        {
            if (!Away(at, origin, out double x, out double z)) return false;
            for (int m = 1; m <= PushM; m++)
            {
                if (Stops(at, x, z, hit)) return true;
                at.X += x;
                at.Z += z;
                if (!(floor(at) is double height) || double.IsNaN(height)) return false;
                at.Y = Math.Max(at.Y, height);
            }
            return true;
        }

        /// <summary>Whether a steep face within the next metre stops a body on its way from at. Six lines have to meet it
        /// close together: at knee and head height, along the body's centre and both its sides. On a slope one can walk
        /// up, the head line goes on long after the knee line has ended, and something narrow leaves a side open.</summary>
        static bool Stops(V3 at, double x, double z, Func<V3, V3, double?> hit)
        {
            const double reach = 1 + MarkM + FaceM;
            double near = double.MaxValue, far = 0;
            for (int line = 0; line < 6; line++)
            {
                double side = line < 2 ? 0 : line < 4 ? HalfBodyM : -HalfBodyM;
                var from = new V3(at.X - z * side, at.Y + (line % 2 == 0 ? KneeM : HeadM), at.Z + x * side);
                if (!(hit(from, new V3(from.X + x * reach, from.Y, from.Z + z * reach)) is double metres)) return false;
                near = Math.Min(near, metres);
                far = Math.Max(far, metres);
                if (!(far - near <= FaceM)) return false;
            }
            return near <= 1 + MarkM;
        }

        /// <summary>The level way straight away from the charge, one metre long.</summary>
        static bool Away(V3 at, V3 origin, out double x, out double z)
        {
            x = at.X - origin.X;
            z = at.Z - origin.Z;
            double length = Math.Sqrt(x * x + z * z);
            x /= length;
            z /= length;
            return length >= .1;
        }

        public static NovaMove Pick(Danger danger, bool retreat, bool grounded, bool cover,
            double distance, Func<NovaMove, bool> supported)
        {
            if (danger != Danger.Nova || !retreat || !grounded || cover || distance < .1)
                return NovaMove.Normal;
            if (supported(NovaMove.Normal)) return NovaMove.Normal;
            if (supported(NovaMove.Hold)) return NovaMove.Hold;
            if (supported(NovaMove.Left)) return NovaMove.Left;
            if (supported(NovaMove.Right)) return NovaMove.Right;
            if (distance >= FightMove.FleeM + StepM && supported(NovaMove.Inward))
                return NovaMove.Inward;
            return NovaMove.Hold;
        }
    }
}
