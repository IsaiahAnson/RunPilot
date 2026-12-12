using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>The item to fetch now. id is null when none is worth the walk.</summary>
    public struct ItemPick
    {
        public string id;
        /// <summary>Metres to it: of path, or in a straight line when no path leads there.</summary>
        public double dist;
        /// <summary>How dist was read: RouteProgress.Line, Careful or Bold.</summary>
        public int kind;
        /// <summary>It is the item picked the last time.</summary>
        public bool kept;
    }

    /// <summary>Which dropped item the autopilot fetches (issue 48). An item used to count as close enough when it
    /// lay within 60 m in a straight line, asked anew four times a second, and fetching it came before every chest
    /// and the teleporter. On Aphelian Sanctuary an item 40 m away in a line was 229 m away on foot: the walk to
    /// it left the 60 m, the goal went back to the teleporter, the item came back into range, and so on. After
    /// each time the walker gave up it was left alone for 20, 40, 80 seconds and then pulled the walk to the
    /// teleporter back again. Round 47 lost three minutes to one item that way, round 37 one minute.
    ///
    /// Four rules, each for one of those:
    /// close enough is metres of path (FetchM), measured like the chests;
    /// an item it has set out for is kept until it has it, gives up, or the way turns out half as long again;
    /// an item it gave up on is only fetched again from close by (RetryM);
    /// and one item gets BudgetS seconds in all, however they come about.
    ///
    /// Like the chest survey it measures nothing itself: Next names the item whose path it wants, the caller runs
    /// the path finder and hands the metres to Put.</summary>
    public sealed class ItemErrand
    {
        /// <summary>An item is fetched when the way to it is at most this long.</summary>
        public const double FetchM = 100;

        /// <summary>After giving up on an item once, only from this close.</summary>
        public const double RetryM = 30;

        /// <summary>An item it has set out for is kept up to this many times the limit, so the goal doesn't flip
        /// when the path finder finds a slightly longer way.</summary>
        public const double KeepFactor = 1.5;

        /// <summary>After giving up on an item once, "no path" counts: then only an item this close in a
        /// straight line, a step off the graph. Before that, no path found is not "too far": the walker gets its
        /// try in a straight line and says so itself when it can't get there.</summary>
        public const double NearLineM = 10;

        /// <summary>The item it is fetching is kept until another is this much nearer by path.</summary>
        public const double KeepM = 15;

        /// <summary>Seconds one item gets in all, over every try.</summary>
        public const double BudgetS = 45;

        /// <summary>A reading is good for this long. Items are few and near, so they are read often: the 10 m it
        /// runs in that time are inside KeepM.</summary>
        public const double FreshS = 1;

        /// <summary>A reading of "no path" is tried again this often: a search that finds nothing walks the
        /// whole graph.</summary>
        public const double RetryS = 8;

        /// <summary>"No path" for an item that had a path has to last this long to count: it is a reading taken in
        /// the air, and a jump on a bold way lasts longer than one look. Meanwhile the item is asked again every
        /// MissEveryS, not every look.</summary>
        public const double HoldS = 2, MissEveryS = 0.5;

        sealed class Row
        {
            public string id;
            public bool offered;
            public double line;
            public double here = double.NaN, hereAt = double.NegativeInfinity;
            public int kind, gaveUp;
            public double spent;
            /// <summary>When "no path" was first read for an item with a path, and when to ask again; NaN: not.</summary>
            public double missAt = double.NaN, askAt = double.NaN;
            /// <summary>When the item it is fetching first read further than it is kept for; NaN: it doesn't.</summary>
            public double overAt = double.NaN;
            /// <summary>The last path read to it was too long to fetch it.</summary>
            public bool far;
        }

        readonly Dictionary<string, Row> rows = new Dictionary<string, Row>(StringComparer.Ordinal);

        /// <summary>The item picked the last time, or null.</summary>
        public string Current { get; private set; }

        /// <summary>The item the last Pick stopped fetching while it was still in sight, and why ("too far",
        /// "no path"); null when it didn't. For the event log: an item left behind should say why.</summary>
        public string Dropped { get; private set; }
        public string DroppedWhy { get; private set; }

        /// <summary>A new stage: everything is forgotten.</summary>
        public void Reset()
        {
            rows.Clear();
            Current = Dropped = DroppedWhy = refusedWhy = null;
        }

        /// <summary>A new look around. An item that was not in the last one loses its reading; the time spent on
        /// it and having given up on it stay.</summary>
        public void Begin()
        {
            foreach (var r in rows.Values)
            {
                if (!r.offered) { r.here = r.missAt = r.askAt = r.overAt = double.NaN; r.hereAt = double.NegativeInfinity; }
                r.offered = false;
            }
        }

        /// <summary>An item in sight, and how far it is in a straight line.</summary>
        public void Offer(string id, double line)
        {
            if (id == null) return;
            Row r;
            if (!rows.TryGetValue(id, out r)) rows[id] = r = new Row { id = id };
            r.offered = true;
            r.line = line;
        }

        /// <summary>An item in sight that is not to be fetched, and why. Said of the one it had set out for, the
        /// next Pick drops it with that reason; of any other, nothing happens.</summary>
        public void Refuse(string id, string why)
        {
            if (id != null && id == Current) refusedWhy = why;
        }

        string refusedWhy;

        static double Limit(Row r) { return r.gaveUp > 0 ? RetryM : FetchM; }

        /// <summary>Time for a new reading. An item it won't fetch from here (no path, or too far by path) is
        /// read every RetryS, not every FreshS: each reading is a run of the path finder the chests don't get.</summary>
        bool Stale(Row r, double now)
        {
            if (!double.IsNaN(r.askAt)) return now >= r.askAt;
            bool outOfReach = double.IsInfinity(r.here) || (r.id != Current && r.here > Limit(r));
            return now - r.hereAt >= (outOfReach ? RetryS : FreshS);
        }

        /// <summary>The item whose path to measure next, or null: the one it is fetching once its reading is
        /// stale, then a new item, nearest in a straight line first, then the stale readings, oldest first. An
        /// item whose time is up is not measured.</summary>
        public string Next(double now)
        {
            Row mine = null, fresh = null, stale = null;
            foreach (var r in rows.Values)
            {
                if (!r.offered || r.spent >= BudgetS) continue;
                if (double.IsNaN(r.here)) { if (fresh == null || r.line < fresh.line) fresh = r; continue; }
                if (!Stale(r, now)) continue;
                if (r.id == Current) mine = r;
                if (stale == null || r.hereAt < stale.hereAt || (r.hereAt == stale.hereAt && r.line < stale.line)) stale = r;
            }
            var next = mine ?? fresh ?? stale;
            return next == null ? null : next.id;
        }

        /// <summary>The answer to Next. metres: the path, or PositiveInfinity when there is none. kind: how it was
        /// read (RouteProgress.Line, Careful or Bold).</summary>
        public void Put(string id, double metres, int kind, double now)
        {
            Row r;
            if (id == null || !rows.TryGetValue(id, out r)) return;
            bool hadPath = !double.IsNaN(r.here) && !double.IsInfinity(r.here);
            if (double.IsInfinity(metres) && hadPath)
            {
                // "No path" where there was a path: read in the air, or a search that failed. Until it has
                // lasted HoldS the old reading stands, and this item is asked again soon.
                if (double.IsNaN(r.missAt)) r.missAt = now;
                if (now - r.missAt < HoldS) { r.askAt = now + MissEveryS; return; }
            }
            r.missAt = r.askAt = double.NaN;
            if (!double.IsInfinity(metres)) r.far = metres > Limit(r);
            r.here = metres;
            r.hereAt = now;
            r.kind = kind;
        }

        /// <summary>The item to fetch now.</summary>
        public ItemPick Pick()
        {
            var best = new ItemPick();
            var mine = new ItemPick();
            string was = Current, why = refusedWhy;
            refusedWhy = null;
            foreach (var r in rows.Values)
            {
                if (!r.offered || double.IsNaN(r.here) || r.spent >= BudgetS) continue;
                bool isCurrent = r.id == Current;
                var c = new ItemPick { id = r.id, kept = isCurrent };
                if (double.IsInfinity(r.here))
                {
                    // No path found is a reason to leave an item only after one try, or when the last path
                    // read was too long anyway: walking at that one in a straight line is the old back and forth.
                    if ((r.gaveUp > 0 || (r.far && !isCurrent)) && r.line > NearLineM) { if (isCurrent) why = "no path"; continue; }
                    c.dist = r.line;
                    c.kind = RouteProgress.Line;
                }
                else
                {
                    double limit = Limit(r);
                    if (!isCurrent) { if (r.here > limit) continue; }
                    else if (r.here <= limit * KeepFactor) r.overAt = double.NaN;
                    else
                    {
                        // Further than it is kept for has to be read twice, FreshS apart: the path finder takes
                        // the careful way whenever there is one, so the length jumps for a moment when one shows
                        // up along a bold walk.
                        if (double.IsNaN(r.overAt)) r.overAt = r.hereAt;
                        if (r.hereAt - r.overAt >= FreshS) { r.overAt = double.NaN; why = "too far"; continue; }
                    }
                    c.dist = r.here;
                    c.kind = r.kind;
                }
                if (isCurrent) mine = c;
                if (best.id == null || c.dist < best.dist) best = c;
            }
            if (mine.id != null && best.dist >= mine.dist - KeepM) best = mine;
            Current = best.id;
            Dropped = why == null ? null : was;
            DroppedWhy = why;
            return best;
        }

        /// <summary>Seconds spent going for an item. True once, when its time is up.</summary>
        public bool Spend(string id, double seconds)
        {
            Row r;
            if (id == null || !rows.TryGetValue(id, out r) || r.spent >= BudgetS) return false;
            r.spent += seconds;
            return r.spent >= BudgetS;
        }

        /// <summary>The walker was stuck on the way to it, or it got no closer for too long.</summary>
        public void GaveUp(string id)
        {
            Row r;
            if (id == null || !rows.TryGetValue(id, out r)) return;
            r.gaveUp++;
            r.here = double.NaN;
            r.hereAt = double.NegativeInfinity;
            r.missAt = r.askAt = r.overAt = double.NaN;
            if (Current == id) Current = null;
        }
    }
}
