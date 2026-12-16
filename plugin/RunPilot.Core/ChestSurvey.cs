using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>One measurement the chest survey wants: metres of path between two places.</summary>
    public enum SurveyLeg { None, HereToTeleporter, HereToChest, ChestToTeleporter }

    public struct SurveyAsk
    {
        public SurveyLeg leg;
        /// <summary>The chest, for the two chest legs.</summary>
        public string id;
    }

    /// <summary>The chest to go for now. id is null when none is worth the walk.</summary>
    public struct ChestPick
    {
        public string id;
        /// <summary>Metres to it: of path, or in a straight line when no path leads there.</summary>
        public double dist;
        /// <summary>How many metres longer the way to the teleporter is through this chest. 0: not known.</summary>
        public double detour;
        /// <summary>It is the chest picked the last time.</summary>
        public bool kept, paired;
        /// <summary>How dist was read: RouteProgress.Line, Careful or Bold.</summary>
        public int kind;
    }

    /// <summary>Which closed chest the autopilot goes for (issue 46). It knows each chest it can pay for by three
    /// measurements: the path from where it stands to the chest, the path from the chest to the teleporter, and
    /// the path from where it stands to the teleporter. Of the chests worth the walk (AutopilotPolicy.WorthTheWalk)
    /// the pick is the one with the least walking: to the chest, on from it to the teleporter, and the way to it
    /// once more, so that a chest close by goes before one by the teleporter. It stays the pick until another is
    /// clearly better. With no teleporter to go to it is simply the nearest by path.
    ///
    /// Until then the nearest by path went first, always. In 37 of 38 two-stage rounds that was once a chest 200 to
    /// 730 m out of the way, and in half of those another that lay on the way had just been measured.
    ///
    /// At the very first the pick was the nearest in a straight line, taken anew four times a second. On Aphelian
    /// Sanctuary two chests swapped places as it walked and it went back and forth between them for three
    /// minutes (round 44), and chests 990 m out of the way by path counted as on the way (round 38).
    ///
    /// The survey measures nothing itself: Next says which leg it wants, the caller runs the path finder and
    /// hands the metres to Put. A reading from where it stands is taken again after FreshS.
    ///
    /// Readings are a few seconds old and the body runs 10 m a second, so three rules keep an old reading from
    /// deciding anything: two chests are compared by readings taken within SameTimeS of each other, a detour is
    /// made of a chest reading and a teleporter reading at most PairS apart, and one "no path" for a chest that
    /// had a path is asked again before it counts.</summary>
    public sealed class ChestSurvey
    {
        /// <summary>A reading from where it stands is good for this long. Sprinting covers about 40 m in that
        /// time, which is why a pick never changes on readings of different ages (SameTimeS).</summary>
        public const double FreshS = 4;

        /// <summary>The chest it is on is kept until another is this much better: metres to walk to it, or twice as
        /// many of the whole way through it, which counts them twice.</summary>
        public const double KeepM = 15;

        /// <summary>Another chest only replaces the one it is on when the two readings were taken within this
        /// many seconds of each other. Otherwise the older one is asked again first.</summary>
        public const double SameTimeS = 1;

        /// <summary>The way to a chest is measured next to a reading of the way to the teleporter that is at
        /// most this old, and that pair makes the chest's detour.</summary>
        public const double PairS = 1.5;

        /// <summary>A reading of "no path" is tried again this often, not every FreshS: a search that finds no
        /// path walks the whole graph. The same for the way from a chest to the teleporter when it was no path
        /// or a straight line taken while nothing could measure.</summary>
        public const double RetryS = 15;

        /// <summary>"No path" for a chest that had a path has to last this long to count: it is a reading taken
        /// in the air, and a jump on a bold way lasts longer than one look. Meanwhile the chest is asked again
        /// every MissEveryS, not every look.</summary>
        public const double HoldS = 2, MissEveryS = 0.5;

        sealed class Row
        {
            public string id;
            public bool offered, saving;
            public double price;
            public V3? position;
            public double line;
            public double here = double.NaN, hereAt = double.NegativeInfinity;
            public int hereKind;
            /// <summary>When "no path" was first read for a chest with a path, and when to ask again; NaN: not.</summary>
            public double missAt = double.NaN, askAt = double.NaN;
            /// <summary>The way to the teleporter as it was when here was read; NaN when no reading was near.</summary>
            public double tpThen = double.NaN;
            public double toTp = double.NaN, toTpAt = double.NegativeInfinity;
            public int toTpKind;
            /// <summary>What the last Pick made of it: the metres it is ranked by, and whether any other goes
            /// first.</summary>
            public double way;
            public bool resort;
        }

        readonly Dictionary<string, Row> rows = new Dictionary<string, Row>(StringComparer.Ordinal);
        bool teleporter;
        double tpHere = double.NaN, tpAt = double.NegativeInfinity;
        /// <summary>The last way to the teleporter that was a way.</summary>
        double tpKnown;
        string recheck;
        string idleAt, scout;
        bool explored;
        double idleSince;

        /// <summary>The chest picked the last time, or null.</summary>
        public string Current { get; private set; }
        public ChestPick Nearest { get; private set; }

        /// <summary>A new stage: every reading is forgotten.</summary>
        public void Reset()
        {
            rows.Clear();
            idleAt = scout = null;
            explored = false;
            teleporter = false;
            tpHere = double.NaN;
            tpAt = double.NegativeInfinity;
            tpKnown = 0;
            recheck = null;
            Current = null;
        }

        /// <summary>A new look around. A chest that was not offered in the last one loses its reading from here:
        /// it was bought, became too dear or was given up on, and if it comes back it is measured again. Its
        /// way to the teleporter stays known. teleporter: there is one to measure to.</summary>
        public void Begin(bool teleporter)
        {
            this.teleporter = teleporter;
            foreach (var r in rows.Values)
            {
                if (!r.offered) { r.here = r.tpThen = r.missAt = r.askAt = double.NaN; r.hereAt = double.NegativeInfinity; }
                r.offered = false;
            }
        }

        // Waiting in an empty area earns nothing. Try another inexpensive chest
        // once per stage, keeping it while walking away from the first.
        // Buying, taking a drop or responding to a threat interrupts the trip.
        public string Scout(double now, string preferred, bool safe)
        {
            if (!safe || preferred == null || !rows.TryGetValue(preferred, out var here) || !here.offered || !here.saving)
            {
                idleAt = scout = null;
                return null;
            }
            if (scout != null)
            {
                var target = rows[scout];
                if (target.offered && target.saving && target.hereKind == RouteProgress.Careful &&
                    target.here <= 200 && now - target.hereAt <= FreshS && double.IsNaN(target.missAt)) return scout;
                scout = null;
            }
            if (explored) return null;
            if (here.line > 6) { idleAt = null; return null; }
            if (preferred != idleAt) { idleAt = preferred; idleSince = now; }
            if (now - idleSince < 6) return null;
            Row best = null;
            foreach (var r in rows.Values)
            {
                if (!r.offered || !r.saving || r.price <= 0 || r.price > here.price * SaveUpChest.DearerBy ||
                    r.hereKind != RouteProgress.Careful || r.line < 25 || !(r.here <= 180) ||
                    now - r.hereAt > FreshS || !double.IsNaN(r.missAt)) continue;
                if (best == null || r.here < best.here) best = r;
            }
            if (best == null) return null;
            explored = true;
            return scout = best.id;
        }

        // Only use surplus on a route measured both ways. Leave enough
        // time to wait for a reward even if the payment does not give one.
        public double SparePath(string id, double now, double seconds, int attempts = 0)
        {
            if (!rows.TryGetValue(id, out var r) || !r.offered || !r.saving ||
                r.hereKind != RouteProgress.Careful || r.toTpKind != RouteProgress.Careful ||
                now - r.hereAt > FreshS || !double.IsNaN(r.missAt) || !(r.here >= 0 && r.here <= 350) ||
                !(r.tpThen > 0) || double.IsInfinity(r.tpThen) ||
                !(r.here + r.toTp - r.tpThen <= 480) ||
                (attempts > 0 && r.here > 120 && r.here + r.toTp - r.tpThen > AutopilotPolicy.DetourM) ||
                !(seconds + r.here / AutopilotPolicy.WalkMps + 5 < AutopilotPolicy.LootBudgetS)) return 0;
            return Math.Max(.01, r.here);
        }

        // Gold barrels use the same fixed pathfinding budget as items. An
        // unmeasured or risky route is never a reason to leave a chest.
        public double Funding(string id, double now)
        {
            if (!rows.TryGetValue(id, out var r) || !r.offered || !r.saving ||
                r.hereKind != RouteProgress.Careful || now - r.hereAt > FreshS || !double.IsNaN(r.missAt)) return 0;
            return r.here >= 0 && r.here <= 120 ? Math.Max(.01, r.here) : 0;
        }

        /// <summary>Walking distance to a chest it cannot afford yet. Reject paths over 75 seconds.</summary>
        public double SavingDistance(string id, double line)
        {
            if (!rows.TryGetValue(id, out var r) || !r.offered || double.IsNaN(r.here)) return line;
            return r.here > AutopilotPolicy.WalkMps * 75 ? double.PositiveInfinity : r.here;
        }

        public void Offer(string id, double line, bool saving = false, double price = 0, V3? position = null)
        {
            if (id == null) return;
            Row r;
            if (!rows.TryGetValue(id, out r)) rows[id] = r = new Row { id = id };
            r.offered = true;
            r.saving = saving;
            r.price = price;
            r.position = position;
            r.line = line;
        }

        /// <summary>The next leg to measure, or None. A reading the pick asked for again comes first. Then, for
        /// each chest it knows the way to, the way from that chest to the teleporter; then the way to each new
        /// chest, nearest in a straight line first; then the readings from here that have gone stale, oldest
        /// first. Before any reading of the way to a chest the way to the teleporter is renewed when it is
        /// older than PairS.</summary>
        public SurveyAsk Next(double now)
        {
            Row again = null, toTp = null, fresh = null, stale = null;
            foreach (var r in rows.Values)
            {
                if (!r.offered) continue;
                if (r.id == recheck) again = r;
                if (double.IsNaN(r.here)) { if (fresh == null || r.line < fresh.line) fresh = r; continue; }
                bool retry = double.IsInfinity(r.toTp) || r.toTpKind == RouteProgress.Line;
                if (teleporter && (double.IsNaN(r.toTp) || (retry && now - r.toTpAt >= RetryS)) && (toTp == null || r.line < toTp.line)) toTp = r;
                double life = double.IsInfinity(r.here) ? RetryS : FreshS;
                bool due = double.IsNaN(r.askAt) ? now - r.hereAt >= life : now >= r.askAt;
                if (due && (stale == null || r.hereAt < stale.hereAt || (r.hereAt == stale.hereAt && r.line < stale.line))) stale = r;
            }
            if (again == null) recheck = null;
            Row here = again;
            if (here == null && toTp != null) return new SurveyAsk { leg = SurveyLeg.ChestToTeleporter, id = toTp.id };
            if (here == null) here = fresh ?? stale;
            if (here == null) return new SurveyAsk { leg = teleporter && now - tpAt >= FreshS ? SurveyLeg.HereToTeleporter : SurveyLeg.None };
            if (teleporter && now - tpAt >= PairS) return new SurveyAsk { leg = SurveyLeg.HereToTeleporter };
            return new SurveyAsk { leg = SurveyLeg.HereToChest, id = here.id };
        }

        /// <summary>The answer to an ask. metres: the path, or PositiveInfinity when there is none. kind: how it
        /// was read (RouteProgress.Line, Careful or Bold).</summary>
        public void Put(SurveyAsk ask, double metres, int kind, double now)
        {
            if (ask.leg == SurveyLeg.HereToTeleporter)
            {
                tpHere = metres;
                tpAt = now;
                if (!double.IsInfinity(metres)) tpKnown = metres;
                return;
            }
            Row r;
            if (ask.id == null || !rows.TryGetValue(ask.id, out r)) return;
            if (ask.leg == SurveyLeg.ChestToTeleporter)
            {
                r.toTp = metres;
                r.toTpAt = now;
                r.toTpKind = kind;
                return;
            }
            if (ask.leg != SurveyLeg.HereToChest) return;
            if (r.id == recheck) recheck = null;
            bool hadPath = !double.IsNaN(r.here) && !double.IsInfinity(r.here);
            if (double.IsInfinity(metres) && hadPath)
            {
                // "No path" where there was a path: a reading taken in the air, or a search that failed. Until
                // it has lasted HoldS the old reading stands, and this chest is asked again soon.
                if (double.IsNaN(r.missAt)) r.missAt = now;
                if (now - r.missAt < HoldS) { r.askAt = now + MissEveryS; return; }
            }
            r.missAt = r.askAt = double.NaN;
            r.here = metres;
            r.hereAt = now;
            r.hereKind = kind;
            r.tpThen = teleporter && now - tpAt <= PairS ? tpHere : double.NaN;
        }

        // Two purchases can share the expensive part of a trip. Require evidence
        // for both routes and enough money now. Adjacent faces of one multishop
        // are a single choice. Items on another floor do not count here.
        bool HasNeighbour(Row a, double cash)
        {
            if (!a.position.HasValue || a.hereKind != RouteProgress.Careful || a.price <= 0 || a.price >= cash)
                return false;
            V3 p = a.position.Value;
            foreach (var b in rows.Values)
            {
                if (b == a || !b.offered || b.saving || !b.position.HasValue || b.hereKind != RouteProgress.Careful ||
                    b.price <= 0 || a.price + b.price > cash || !(Math.Abs(b.here - a.here) <= 90)) continue;
                V3 q = b.position.Value;
                double dx = p.X - q.X, dz = p.Z - q.Z, separation = dx * dx + dz * dz;
                if (Math.Abs(p.Y - q.Y) <= 8 && separation >= 64 && separation <= 75 * 75) return true;
            }
            return false;
        }

        /// <summary>The chest to go for now. teleporterWaits: there is an idle teleporter to go to instead, so
        /// a chest has to be worth the walk; without one every chest with a way to it counts. A chest with no
        /// path to it counts only when it is close by in a straight line: that is a ledge above it, and the
        /// walker steps off those. With less than full looting a chest has to be worth the walk either way.
        /// bought: how many chests were bought on this stage, for the ones that are a last resort.</summary>
        public ChestPick Pick(bool teleporterWaits, double stageSeconds, LootMode loot = LootMode.Full, int bought = 0, bool spend = false, double cash = 0, double walkingLeft = 0)
        {
            Nearest = default;
            var best = new ChestPick();
            var mine = new ChestPick();
            Row bestRow = null, mineRow = null;
            foreach (var r in rows.Values)
            {
                if (!r.offered || r.saving || double.IsNaN(r.here)) continue;
                bool isCurrent = r.id == Current;
                bool noPath = double.IsInfinity(r.here);
                if (noPath && r.line > (isCurrent ? AutopilotPolicy.KeepLootM : AutopilotPolicy.NearLootM)) continue;
                var c = new ChestPick { id = r.id, dist = noPath ? r.line : r.here, kind = noPath ? RouteProgress.Line : r.hereKind, kept = isCurrent };
                bool legs = !noPath && !double.IsNaN(r.tpThen) && !double.IsInfinity(r.tpThen) && !double.IsNaN(r.toTp) && !double.IsInfinity(r.toTp);
                if (legs) c.detour = Math.Max(r.here + r.toTp - r.tpThen, 0.01);
                // A listed offer is not evidence of a usable route. Preserve the
                // shortest measured path even if the time or detour filter rejects it.
                if (!noPath && (Nearest.id == null || c.dist < Nearest.dist)) Nearest = c;
                c.paired = spend && loot == LootMode.Full && legs && HasNeighbour(r, cash);
                bool extra = spend && c.kind == RouteProgress.Careful && legs &&
                    AutopilotPolicy.ExtraChest(loot, bought, stageSeconds, c.dist, c.detour, c.paired, isCurrent ? walkingLeft : 0);
                if (!extra && (teleporterWaits || loot != LootMode.Full) &&
                    !AutopilotPolicy.WorthTheWalk(stageSeconds, c.dist, c.detour, isCurrent, loot)) continue;
                r.resort = teleporterWaits && AutopilotPolicy.LastResort(c.dist, c.detour, isCurrent);
                if (r.resort && bought >= AutopilotPolicy.FewChests && !(extra && c.paired)) continue;
                r.way = 2 * c.dist + (teleporterWaits ? WayOn(r) : 0);
                // Prefer an extra item over a small shortcut when two routes
                // are close. Cap the price term as chest costs grow by stage.
                if (spend && loot == LootMode.Full) r.way += Math.Min(120, 2 * r.price);
                if (c.paired) r.way -= 100;
                if (isCurrent) { mine = c; mineRow = r; }
                if (bestRow == null || (r.resort == bestRow.resort ? r.way < bestRow.way : bestRow.resort)) { best = c; bestRow = r; }
            }
            if (mineRow != null && bestRow != mineRow)
            {
                // Any chest is better than a last resort. The way on from one just seen comes with the next look:
                // no change before that.
                bool better = mineRow.resort != bestRow.resort || bestRow.way < mineRow.way - 2 * KeepM;
                bool measured = !teleporterWaits || !(double.IsNaN(bestRow.toTp) || double.IsNaN(mineRow.toTp));
                if (!better || !measured) best = mine;
                else if (Math.Abs(bestRow.hereAt - mineRow.hereAt) > SameTimeS)
                {
                    // Better by enough, but on readings of different ages: the older one first.
                    recheck = bestRow.hereAt < mineRow.hereAt ? bestRow.id : mineRow.id;
                    best = mine;
                }
            }
            Current = best.id;
            return best;
        }

        /// <summary>Metres from a chest on to the teleporter. The way from here to the teleporter is the same for
        /// every chest, so it plays no part in the order. With no way on, or none read yet, the chest counts as
        /// far from the teleporter as the autopilot last was itself.</summary>
        double WayOn(Row r)
        {
            return double.IsNaN(r.toTp) || double.IsInfinity(r.toTp) ? tpKnown : r.toTp;
        }
    }
}
