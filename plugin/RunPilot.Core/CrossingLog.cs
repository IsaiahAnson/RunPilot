using System;

namespace RunPilot.Core
{
    public enum ShotOutcome { Hit, Contact, Passed, Unknown }

    public readonly struct CrossingResult
    {
        public readonly int Id;
        public readonly ShotOutcome Outcome;
        public readonly double Health;
        public CrossingResult(int id, ShotOutcome outcome, double health)
        {
            Id = id;
            Outcome = outcome;
            Health = health;
        }
    }

    /// <summary>Short observation windows, independent of input. A missing report
    /// alone never establishes a miss. Match actual object references, not names.</summary>
    public sealed class CrossingLog
    {
        struct Entry
        {
            public object Shot, Victim;
            public double Start, Due;
            public int Id;
            public bool Outbound, Contact;
        }

        const double Grace = .5;
        readonly Entry[] slots = new Entry[64];
        int count, sequence;
        public event Action<CrossingResult> Closed;

        void Finish(int i, double now, double health = 0)
        {
            var e = slots[i];
            slots[i] = slots[--count];
            slots[count] = default;
            var outcome = health > 0 ? ShotOutcome.Hit : e.Contact ? ShotOutcome.Contact :
                now >= e.Due + Grace && e.Outbound ? ShotOutcome.Passed : ShotOutcome.Unknown;
            Closed?.Invoke(new CrossingResult(e.Id, outcome, health));
        }

        public void Tick(double now)
        {
            for (int i = count - 1; i >= 0; i--)
                if (now >= slots[i].Due + Grace) Finish(i, now);
        }

        public void Clear(double now)
        {
            while (count > 0) Finish(count - 1, now);
        }

        public void Spawn(object shot, double now)
        {
            // A pooled object can be returned and started again in the same frame.
            for (int i = count - 1; i >= 0; i--)
                if (ReferenceEquals(slots[i].Shot, shot)) Finish(i, now);
        }

        public int Predict(object shot, object victim, double now, double lead)
        {
            if (shot == null || victim == null || !(lead >= .14 && lead <= .5)) return 0;
            Tick(now);
            int oldest = 0;
            for (int i = 0; i < count; i++)
            {
                if (ReferenceEquals(slots[i].Shot, shot) && ReferenceEquals(slots[i].Victim, victim))
                    return slots[i].Id;
                if (slots[i].Start < slots[oldest].Start) oldest = i;
            }
            if (count == slots.Length) Finish(oldest, now);
            slots[count++] = new Entry { Shot = shot, Victim = victim, Id = ++sequence, Start = now, Due = now + lead };
            return sequence;
        }

        public void Visible(int id, double now, V3 before, V3 after)
        {
            for (int i = 0; i < count; i++)
            {
                ref var e = ref slots[i];
                if (e.Id != id || now < e.Due || now >= e.Due + Grace) continue;
                double d = after.X * after.X + after.Z * after.Z;
                e.Outbound = d > 4 && d > before.X * before.X + before.Z * before.Z;
                return;
            }
        }

        public void Damage(object shot, object victim, double now, double health)
        {
            for (int i = count - 1; i >= 0; i--)
            {
                ref var e = ref slots[i];
                if (!ReferenceEquals(e.Shot, shot) || !ReferenceEquals(e.Victim, victim) ||
                    !(now >= e.Start && now < e.Due + Grace)) continue;
                if (health > 0) Finish(i, now, health);
                else if (health == 0) e.Contact = true;
                return;
            }
        }
    }
}
