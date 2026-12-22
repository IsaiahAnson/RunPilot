using System;

namespace RunPilot.Core
{
    /// <summary>One selected shelter point, independent of the actual blast result.</summary>
    public sealed class NovaRoute
    {
        public readonly int Metres;
        readonly double started;
        public int Samples { get; private set; }
        public double? ArrivalS { get; private set; }
        public double? BlockedS { get; private set; }
        double? there;
        double nearest = double.MaxValue;
        double away;

        public NovaRoute(int metres, double now) { Metres = metres; started = now; }

        /// <summary>NovaShelter.Follow for this point. Asked every frame, it keeps the time when the player was last covered
        /// at the point and how far off it has been since. After a knock of at most NovaShelter.BackM there is one
        /// standard window to walk back, also when back at the point but still in the open. A longer knock ends the
        /// cover at once. Before the player was covered there, the knock counts from the closest it came: thrown farther
        /// back than that on the way, or flying past the point, ends it too. Who only ran past the point in the open has
        /// no way back.</summary>
        public CoverMove Follow(double now, double fromCover, double? sinceSeen, bool over, bool grounded,
            bool otherWarning, bool blocked)
        {
            if (blocked && NovaShelter.Arrived(fromCover))
            {
                there = now;
                away = 0;
            }
            else if (there.HasValue) away = Math.Max(away, fromCover);
            else
            {
                nearest = Math.Min(nearest, fromCover);
                away = Math.Max(away, fromCover - nearest);
            }
            if (away > NovaShelter.BackM) return CoverMove.None;
            bool wayBack = !NovaShelter.Arrived(away) && now >= there && now - there < NovaCoverage.WalkSeconds;
            return NovaShelter.Follow(now - started, Metres, fromCover, wayBack, sinceSeen, over, grounded, otherWarning, blocked);
        }

        public void Observe(double now, double distance, bool blocked)
        {
            double elapsed = now - started;
            if (elapsed < 0 || elapsed > NovaCoverage.WalkSeconds) return;
            Samples++;
            if (NovaShelter.Arrived(distance)) ArrivalS ??= elapsed;
            if (blocked) BlockedS ??= elapsed;
        }
    }

    /// <summary>One Vagrant charge. The hit list and the damage reports are independent observations.</summary>
    public sealed class NovaSample
    {
        public double? SeenAt { get; private set; }
        public int Searches { get; private set; }
        public int Routes { get; private set; }
        public int Blasts { get; private set; }
        public int Reports { get; private set; }
        public double? Damage { get; private set; }
        public bool PrimaryRequested { get; private set; }
        public int OutgoingReports { get; private set; }
        public double OutgoingDamage { get; private set; }
        bool hit;
        public bool? Hit => Blasts == 1 ? hit : (bool?)null;

        /// <summary>The Vagrant left the charge without a blast, so none will come from it.</summary>
        public bool BrokenOff { get; private set; }

        /// <summary>Its state machine took a new state. A stun or a death is neither the charge nor the blast. The
        /// blast's own state is no reason to drop it: the detonation is recorded while the game enters that one.</summary>
        public void Enter(bool charge, bool blast)
        {
            if (!charge && !blast) BrokenOff = true;
        }

        public void See(double now) { SeenAt ??= now; }
        // Only the adapter knows which charge owns a target. A held button and a
        // positive damage report are independent, including shots already in flight.
        public void RequestPrimary()
        {
            if (SeenAt.HasValue) PrimaryRequested = true;
        }

        public void Outgoing(double damage)
        {
            if (!SeenAt.HasValue || !(damage > 0) || double.IsInfinity(damage)) return;
            OutgoingReports++;
            OutgoingDamage += damage;
        }

        public void Search(bool found)
        {
            Searches++;
            if (found) Routes++;
        }

        public void Blast(bool playerListed)
        {
            Blasts++;
            hit = playerListed;
        }

        public void Report(double damage)
        {
            Reports++;
            Damage = (Damage ?? 0) + damage;
        }
    }
}
