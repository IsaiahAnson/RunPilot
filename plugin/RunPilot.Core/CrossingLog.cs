using System;

namespace RunPilot.Core
{
    /// <summary>What became of a predicted crossing. Hit: the object's damage report took health. Contact: its reports
    /// took none. Passed: it was seen on its way out after it was due, or turned back for another pass, and no report came.
    /// Unknown: anything else.</summary>
    public enum ShotOutcome { Hit, Contact, Passed, Unknown }

    public readonly struct CrossingResult
    {
        public readonly int Id;
        public readonly ShotOutcome Outcome;
        public readonly double Health;
        /// <summary>A jump would have been possible at some moment before it was due.</summary>
        public readonly bool Chance;
        /// <summary>The last look at the shot was fresh when it hit or, without a report, when it was due. Hits are reported
        /// whether or not anything looks and misses are not, so only crossings with this can be compared.</summary>
        public readonly bool Watched;

        public CrossingResult(int id, ShotOutcome outcome, double health, bool chance, bool watched)
        {
            Id = id;
            Outcome = outcome;
            Health = health;
            Chance = chance;
            Watched = watched;
        }
    }

    /// <summary>Short observation windows, independent of input. A missing report alone never establishes a miss.
    /// Match actual object references, not names. At most 64 windows are open: one more closes the oldest.</summary>
    public sealed class CrossingLog
    {
        struct Entry
        {
            public object Shot, Victim;
            /// <summary>Seen: the last look at the shot. SeenDue: the last one that wasn't after Due.</summary>
            public double Start, Due, Seen, SeenDue;
            public int Id;
            /// <summary>Watched: the last look was fresh at the first contact.</summary>
            public bool Outbound, Contact, Watched, Chance;
        }

        const double Grace = .5;
        readonly Entry[] slots = new Entry[64];
        int count, sequence;
        public event Action<CrossingResult> Closed;

        static bool Fresh(double seen, double at) => at - seen <= Incoming.FreshS;

        void Finish(int i, double now, double health = 0, bool turned = false)
        {
            var e = slots[i];
            slots[i] = slots[--count];
            slots[count] = default;
            var outcome = health > 0 ? ShotOutcome.Hit : e.Contact ? ShotOutcome.Contact :
                turned || now >= e.Due + Grace && e.Outbound ? ShotOutcome.Passed : ShotOutcome.Unknown;
            bool watched = outcome == ShotOutcome.Hit ? Fresh(e.Seen, now) : outcome == ShotOutcome.Contact ? e.Watched :
                now >= e.Due && Fresh(e.SeenDue, e.Due);
            Closed?.Invoke(new CrossingResult(e.Id, outcome, health, e.Chance, watched));
        }

        public void Tick(double now)
        {
            for (int i = count - 1; i >= 0; i--)
                if (now >= slots[i].Due + Grace) Finish(i, now);
        }

        /// <summary>The watch ends: every open window closes with what it has seen so far.</summary>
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

        /// <summary>The number of the crossing this object is in. One pass is one crossing: last, the number the object had
        /// before (0 for none), stays its number even when that crossing has closed, until left says it has flown away
        /// since. 0: too soon or too late to count.</summary>
        public int Predict(object shot, object victim, double now, double lead, int last = 0, bool left = false)
        {
            if (shot == null || victim == null || !Incoming.InTime(lead)) return 0;
            Tick(now);
            int open = -1, oldest = 0;
            for (int i = 0; i < count; i++)
            {
                if (ReferenceEquals(slots[i].Shot, shot) && ReferenceEquals(slots[i].Victim, victim)) open = i;
                if (slots[i].Start < slots[oldest].Start) oldest = i;
            }
            if (!left && open >= 0) return slots[open].Id;
            if (!left && last != 0) return last;
            if (open >= 0) Finish(open, now, turned: true);
            else if (count == slots.Length) Finish(oldest, now);
            slots[count++] = new Entry
            {
                Shot = shot, Victim = victim, Id = ++sequence, Start = now, Due = now + lead, Seen = now, SeenDue = now,
            };
            return sequence;
        }

        /// <summary>Notes that a jump would have been possible for this crossing. True the first time only: nothing jumps,
        /// so the same crossing meets the rule again at every plan until it is due.</summary>
        public bool Chance(int id)
        {
            for (int i = 0; i < count; i++)
            {
                if (slots[i].Id != id) continue;
                bool first = !slots[i].Chance;
                slots[i].Chance = true;
                return first;
            }
            return false;
        }

        /// <summary>A look at the shot, elapsed seconds after the one before: its offsets from the victim then and now.</summary>
        public void Visible(int id, double now, V3 before, V3 after, double elapsed)
        {
            for (int i = 0; i < count; i++)
            {
                ref var e = ref slots[i];
                if (e.Id != id) continue;
                e.Seen = now;
                if (now <= e.Due) e.SeenDue = now;
                if (now < e.Due || now >= e.Due + Grace || !(elapsed <= Incoming.FreshS)) return;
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
                else if (health == 0 && !e.Contact)
                {
                    e.Contact = true;
                    e.Watched = Fresh(e.Seen, now);
                }
                return;
            }
        }
    }
}
