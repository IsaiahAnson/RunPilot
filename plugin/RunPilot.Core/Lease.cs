using System;
using System.Collections.Generic;
using System.Globalization;

namespace RunPilot.Core
{
    /// <summary>The session lease (PROTOCOL section 9). Immutable: a renewal makes a new Lease with the same Id.</summary>
    public sealed class Lease
    {
        public string Id { get; }
        public string Owner { get; }
        public long ExpiresMs { get; }

        public Lease(string id, string owner, long expiresMs)
        {
            Id = id;
            Owner = owner;
            ExpiresMs = expiresMs;
        }
    }

    /// <summary>One lease at a time, live until now > ExpiresMs. Ids are L1, L2, ... Every member is thread-safe.</summary>
    public sealed class LeaseManager
    {
        readonly object gate = new object();
        readonly int ttlMs;
        readonly Func<long> clock;
        readonly Queue<Lease> lapsedUnreported = new Queue<Lease>();
        Lease current;          // the latest lease; it may have lapsed. Null after a release.
        bool currentReported;   // CheckExpired has reported current's lapse
        long lastId;
        long freeSinceMs;       // when the last release ended its lease; until then, when this began

        public LeaseManager(int ttlMs, Func<long> clockMs)
        {
            if (ttlMs <= 0) throw new ArgumentOutOfRangeException(nameof(ttlMs));
            this.ttlMs = ttlMs;
            clock = clockMs ?? throw new ArgumentNullException(nameof(clockMs));
            freeSinceMs = clock();
        }

        public int TtlMs => ttlMs;

        /// <summary>The live lease, or null.</summary>
        public Lease Current
        {
            get { lock (gate) return Live(clock()) ? current : null; }
        }

        /// <summary>True when nobody has had the lease for longer than ms, counted from the end of the last one (a
        /// release or a lapse), or from the start. Whatever changes the game needs the lease, so this says that nobody
        /// drives it any more, however often somebody reads.</summary>
        public bool FreeFor(long ms)
        {
            lock (gate)
            {
                long now = clock();
                return now - (current == null ? freeSinceMs : Math.Min(now, current.ExpiresMs)) > ms;
            }
        }

        /// <summary>Throws ApiException(Conflict) while any lease is live, whoever holds it. A lapsed lease this
        /// replaces is still reported by CheckExpired.</summary>
        public Lease Acquire(string owner)
        {
            lock (gate)
            {
                long now = clock();
                if (Live(now))
                {
                    var data = new JsonObject();
                    data["owner"] = new JsonString(current.Owner ?? "");
                    data["expiresInMs"] = new JsonNumber(current.ExpiresMs - now);
                    throw new ApiException(ErrorKind.Conflict, "the session lease is held by " + (current.Owner ?? "another client"), data: data);
                }
                if (current != null && !currentReported) lapsedUnreported.Enqueue(current);
                current = new Lease("L" + (++lastId).ToString(CultureInfo.InvariantCulture), owner ?? "", now + ttlMs);
                currentReported = false;
                return current;
            }
        }

        /// <summary>Extends the live lease by the TTL from now. A released, lapsed or unknown id throws Conflict.</summary>
        public Lease Renew(string id)
        {
            lock (gate)
            {
                if (!IsLive(id, clock())) throw Stale(id);
                current = new Lease(current.Id, current.Owner, clock() + ttlMs);
                return current;
            }
        }

        /// <summary>Ends the lease if id is the current one; any other id is ignored, so a release is safe to repeat.</summary>
        public void Release(string id)
        {
            lock (gate)
            {
                if (id == null || current == null || current.Id != id) return;
                long now = clock();
                if (!Live(now) && !currentReported) lapsedUnreported.Enqueue(current);   // it lapsed before the release
                freeSinceMs = Math.Min(now, current.ExpiresMs);
                current = null;
                currentReported = false;
            }
        }

        public bool IsValid(string id)
        {
            lock (gate) return IsLive(id, clock());
        }

        /// <summary>True once per lapse, oldest first, with the lease that lapsed. A released lease never lapses.</summary>
        public bool CheckExpired(out Lease lapsed)
        {
            lock (gate)
            {
                if (lapsedUnreported.Count > 0)
                {
                    lapsed = lapsedUnreported.Dequeue();
                    return true;
                }
                if (current != null && !currentReported && !Live(clock()))
                {
                    currentReported = true;
                    lapsed = current;
                    return true;
                }
                lapsed = null;
                return false;
            }
        }

        bool Live(long now) => current != null && now <= current.ExpiresMs;

        bool IsLive(string id, long now) => id != null && current != null && current.Id == id && Live(now);

        static ApiException Stale(string id)
        {
            return new ApiException(ErrorKind.Conflict, "lease " + (id ?? "(none)") + " isn't the live session lease");
        }
    }
}
