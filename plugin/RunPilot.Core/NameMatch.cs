using System;
using System.Collections.Generic;
using System.Linq;

namespace RunPilot.Core
{
    /// <summary>Name lookups for events.watch: which projectile prefab or state type a caller meant, and the closest
    /// names when it isn't one. Pure, so the core suite tests it.</summary>
    public static class NameMatch
    {
        /// <summary>Up to n candidates nearest the query: an exact match ignoring case first, then names that contain
        /// the query or that it contains (ignoring case), then by edit distance ignoring case, then by name.</summary>
        public static string[] Closest(string query, IEnumerable<string> candidates, int n = 5)
        {
            return Rank(query, candidates, c => new[] { c }, n);
        }

        /// <summary>The InvalidRequest for an unknown name: data {arg, name, closest}.</summary>
        public static ApiException Unknown(string arg, string query, IEnumerable<string> candidates)
        {
            return Fail(arg, query, "unknown", Closest(query, candidates));
        }

        /// <summary>A type's full name, given its full name or a short name (after the last . or +) that only one type
        /// has. Anything else is an InvalidRequest listing the closest full names.</summary>
        public static string ResolveType(string arg, string query, IEnumerable<string> fullNames)
        {
            var all = (fullNames ?? Enumerable.Empty<string>()).Where(f => !string.IsNullOrEmpty(f)).Distinct(StringComparer.Ordinal).ToList();
            query = query ?? "";
            if (all.Contains(query, StringComparer.Ordinal)) return query;
            var shortMatches = all.Where(f => Short(f) == query).ToList();
            if (shortMatches.Count == 1) return shortMatches[0];
            if (shortMatches.Count > 1)
                return Throw(arg, query, "ambiguous (" + shortMatches.Count + " types are named that)", shortMatches.OrderBy(f => f, StringComparer.Ordinal).Take(10).ToArray());
            return Throw(arg, query, "unknown", Rank(query, all, f => new[] { f, Short(f) }, 5));
        }

        /// <summary>ResolveType against a short list that is at hand; only a name it can't settle costs the full one.</summary>
        public static string ResolveType(string arg, string query, IEnumerable<string> quick, Func<IEnumerable<string>> full)
        {
            try { return ResolveType(arg, query, quick); }
            catch (ApiException) { return ResolveType(arg, query, full()); }
        }

        static string Throw(string arg, string query, string why, string[] closest)
        {
            throw Fail(arg, query, why, closest);
        }

        static ApiException Fail(string arg, string query, string why, string[] closest)
        {
            var data = new JsonObject();
            data["arg"] = new JsonString(arg ?? "");
            data["name"] = new JsonString(query ?? "");
            var list = new JsonArray();
            foreach (var c in closest) list.Add(new JsonString(c));
            data["closest"] = list;
            string hint = closest.Length > 0 ? "; closest: " + string.Join(", ", closest) : "";
            return new ApiException(ErrorKind.InvalidRequest, arg + ": '" + query + "' is " + why + hint, data: data);
        }

        static string Short(string full)
        {
            int cut = full.LastIndexOfAny(new[] { '.', '+' });
            return cut >= 0 ? full.Substring(cut + 1) : full;
        }

        static string[] Rank(string query, IEnumerable<string> candidates, Func<string, string[]> forms, int n)
        {
            if (candidates == null || n <= 0) return new string[0];
            string q = (query ?? "").ToLowerInvariant();
            return candidates.Where(c => c != null).Distinct(StringComparer.Ordinal)
                .Select(c =>
                {
                    var lower = forms(c).Select(f => f.ToLowerInvariant()).ToArray();
                    int tier = lower.Any(f => f == q) ? 0 : q.Length > 0 && lower.Any(f => f.Contains(q) || q.Contains(f)) ? 1 : 2;
                    return new { c, tier, dist = lower.Min(f => Distance(q, f)) };
                })
                .OrderBy(x => x.tier).ThenBy(x => x.dist).ThenBy(x => x.c, StringComparer.Ordinal)
                .Take(n).Select(x => x.c).ToArray();
        }

        /// <summary>Levenshtein distance, two rows.</summary>
        static int Distance(string a, string b)
        {
            if (a.Length == 0) return b.Length;
            if (b.Length == 0) return a.Length;
            var prev = new int[b.Length + 1];
            var cur = new int[b.Length + 1];
            for (int j = 0; j <= b.Length; j++) prev[j] = j;
            for (int i = 1; i <= a.Length; i++)
            {
                cur[0] = i;
                for (int j = 1; j <= b.Length; j++)
                {
                    int cost = a[i - 1] == b[j - 1] ? 0 : 1;
                    cur[j] = Math.Min(Math.Min(cur[j - 1] + 1, prev[j] + 1), prev[j - 1] + cost);
                }
                var t = prev;
                prev = cur;
                cur = t;
            }
            return prev[b.Length];
        }
    }
}
