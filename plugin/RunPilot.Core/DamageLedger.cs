using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>What hits must share to add up in one row. Attacker and Victim are body catalog indexes, Inflictor a
    /// NameIds number and Dot the game's dot index, each -1 for none. Skill is the game's own tag on the damage
    /// (DamageSource). ByPlayer: the player, or something the player owns, dealt it. OnPlayer: the player took it.</summary>
    public struct HitKey : IEquatable<HitKey>
    {
        public int Attacker, Victim, Inflictor, Dot;
        public byte Skill;
        public bool ByPlayer, OnPlayer, Crit;

        public bool Equals(HitKey o)
        {
            return Attacker == o.Attacker && Victim == o.Victim && Inflictor == o.Inflictor && Dot == o.Dot
                && Skill == o.Skill && ByPlayer == o.ByPlayer && OnPlayer == o.OnPlayer && Crit == o.Crit;
        }

        public override bool Equals(object o) { return o is HitKey k && Equals(k); }

        public override int GetHashCode()
        {
            unchecked
            {
                int h = Attacker * 397 ^ Victim;
                h = h * 397 ^ Inflictor;
                h = h * 397 ^ Dot;
                return h * 397 ^ (Skill | (ByPlayer ? 256 : 0) | (OnPlayer ? 512 : 0) | (Crit ? 1024 : 0));
            }
        }
    }

    /// <summary>One damage report's numbers. Raw is what the attack asked for, Dealt what came of it after crits, item and
    /// buff bonuses and armour. ToHealth is what the hit took from the health bar: it leaves out shield and barrier, counts
    /// the overkill of a killing hit, and leaves out what the game takes away after a hit that executes.</summary>
    public struct Hit
    {
        public float Dealt, Raw, ToHealth, Proc;
        public bool Killed;
    }

    /// <summary>Turns a key's numbers back into names when the rows are written. Null for none.</summary>
    public interface IHitNames
    {
        string Body(int index);
        string Skill(int tag);
        string Inflictor(int id);
        string Dot(int index);
    }

    /// <summary>Adds up damage reports by who dealt them, to whom and with what. Adding a hit to a row that is there
    /// allocates nothing, because it runs on every hit of a run. Past MaxRows rows, a hit that needs a new one goes to
    /// a last row, "other". Not thread-safe: hits, reads and clears all come from the game's main thread.</summary>
    public sealed class DamageLedger
    {
        public const int MaxRows = 500;

        struct Sums
        {
            public long Hits, Kills;
            public double Dealt, Raw, ToHealth, Proc;
            public float Min, Max;

            public void Add(in Hit hit)
            {
                // Min and Max carry a NaN on, as the sums do, so a spoiled number is written as null and never as a limit.
                Min = Hits == 0 ? hit.Dealt : Math.Min(Min, hit.Dealt);
                Max = Hits == 0 ? hit.Dealt : Math.Max(Max, hit.Dealt);
                Hits++;
                Dealt += hit.Dealt;
                Raw += hit.Raw;
                ToHealth += hit.ToHealth;
                Proc += hit.Proc;
                if (hit.Killed) Kills++;
            }

            public void Write(JsonWriter w)
            {
                w.Name("hits"); w.Value(Hits);
                w.Name("dealt"); w.Value(Math.Round(Dealt, 3));
                w.Name("raw"); w.Value(Math.Round(Raw, 3));
                w.Name("toHealth"); w.Value(Math.Round(ToHealth, 3));
                w.Name("min"); w.Value(Math.Round((double)Min, 3));
                w.Name("max"); w.Value(Math.Round((double)Max, 3));
                w.Name("proc"); w.Value(Math.Round(Proc, 3));
                w.Name("kills"); w.Value(Kills);
            }
        }

        readonly Dictionary<HitKey, int> rowOf = new Dictionary<HitKey, int>(64);
        HitKey[] keys = new HitKey[64];
        Sums[] sums = new Sums[64];
        Sums other;

        /// <summary>The rows with a key of their own.</summary>
        public int Count { get { return rowOf.Count; } }

        /// <summary>More than MaxRows different keys came, so some hits are only in the "other" row.</summary>
        public bool Truncated { get { return other.Hits > 0; } }

        public void Add(in HitKey key, in Hit hit)
        {
            if (!rowOf.TryGetValue(key, out int row))
            {
                if (rowOf.Count >= MaxRows)
                {
                    other.Add(hit);
                    return;
                }
                row = rowOf.Count;
                if (row == keys.Length)
                {
                    Array.Resize(ref keys, row * 2);
                    Array.Resize(ref sums, row * 2);
                }
                keys[row] = key;
                rowOf[key] = row;
            }
            sums[row].Add(hit);
        }

        /// <summary>Starts again with no rows.</summary>
        public void Clear()
        {
            Array.Clear(sums, 0, rowOf.Count);
            rowOf.Clear();
            other = default;
        }

        /// <summary>The rows as one JSON array, in the order their first hits came. A number that a hit of infinity or NaN
        /// spoiled is null.</summary>
        public void WriteRows(JsonWriter w, IHitNames names)
        {
            w.BeginArray();
            for (int i = 0; i < rowOf.Count; i++)
            {
                var k = keys[i];
                w.BeginObject();
                w.Name("attacker"); w.Value(names.Body(k.Attacker));
                w.Name("byPlayer"); w.Value(k.ByPlayer);
                w.Name("victim"); w.Value(names.Body(k.Victim));
                w.Name("onPlayer"); w.Value(k.OnPlayer);
                w.Name("skill"); w.Value(names.Skill(k.Skill));
                w.Name("inflictor"); w.Value(names.Inflictor(k.Inflictor));
                w.Name("dot"); w.Value(names.Dot(k.Dot));
                w.Name("crit"); w.Value(k.Crit);
                sums[i].Write(w);
                w.EndObject();
            }
            if (Truncated)
            {
                w.BeginObject();
                w.Name("other"); w.Value(true);
                other.Write(w);
                w.EndObject();
            }
            w.EndArray();
        }
    }

    /// <summary>Gives each inflictor name a small number. Reading a Unity object's name makes a new text every time, so
    /// it's read once per projectile prefab and once per object; later hits find the number by catalog index or by
    /// instance id.</summary>
    public sealed class NameIds
    {
        public const int None = -1;

        /// <summary>The objects remembered at most. Objects come and go all run, so past this the lookup starts again;
        /// the numbers stay.</summary>
        public const int MaxObjects = 4096;

        const int MaxProjectiles = 65536;

        readonly Dictionary<string, int> ids = new Dictionary<string, int>(StringComparer.Ordinal);
        readonly List<string> names = new List<string>();
        readonly Dictionary<int, int> objects = new Dictionary<int, int>();
        int[] projectiles = new int[0];          // the number + 1 by catalog index; 0 means not seen yet

        public int Objects { get { return objects.Count; } }

        public bool TryObject(int instanceId, out int id)
        {
            if (objects.TryGetValue(instanceId, out id)) return true;
            id = None;
            return false;
        }

        public bool TryProjectile(int index, out int id)
        {
            id = (uint)index < (uint)projectiles.Length ? projectiles[index] - 1 : None;
            return id != None;
        }

        public int AddObject(int instanceId, string name)
        {
            int id = Id(name);
            if (objects.Count >= MaxObjects) objects.Clear();
            objects[instanceId] = id;
            return id;
        }

        public int AddProjectile(int index, string name)
        {
            int id = Id(name);
            if (index < 0 || index >= MaxProjectiles) return id;
            if (index >= projectiles.Length) Array.Resize(ref projectiles, Math.Max(index + 1, projectiles.Length * 2));
            projectiles[index] = id + 1;
            return id;
        }

        /// <summary>Call it between windows, when no row holds a number: starts again once more than MaxObjects names
        /// came, so a game whose objects each have a name of their own doesn't fill the memory.</summary>
        public void Trim()
        {
            if (names.Count <= MaxObjects) return;
            ids.Clear();
            names.Clear();
            objects.Clear();
            projectiles = new int[0];
        }

        /// <summary>The name behind a number, or null.</summary>
        public string Name(int id)
        {
            return id >= 0 && id < names.Count ? names[id] : null;
        }

        int Id(string name)
        {
            name = name?.Replace("(Clone)", "").Trim();
            if (string.IsNullOrEmpty(name)) return None;
            if (ids.TryGetValue(name, out int id)) return id;
            id = names.Count;
            names.Add(name);
            ids[name] = id;
            return id;
        }
    }
}
