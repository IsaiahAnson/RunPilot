using System.Collections.Generic;
using System.Linq;
using System.Text;

namespace RunPilot.Core
{
    /// <summary>Cuts a state snapshot to its size cap (PROTOCOL section 8: brief 2 KB, full 12 KB). Lists reachable
    /// through object keys lose their last items, the biggest list first; doc["trimmed"] counts what each list
    /// lost, by its dotted path. A member still too big with no list left to cut becomes {"error": ...}.</summary>
    public static class JsonFit
    {
        public const string TrimmedKey = "trimmed";

        sealed class ListRef
        {
            public string Path;
            public JsonArray Array;
            public List<int> Sizes;
            public long Bytes;
        }

        /// <summary>The UTF-8 size of the value as Json.Write writes it.</summary>
        public static int Size(JsonValue value)
        {
            return Encoding.UTF8.GetByteCount(Json.Write(value));
        }

        /// <summary>Trims doc in place; true when it now fits maxBytes.</summary>
        public static bool Fit(JsonObject doc, int maxBytes)
        {
            if (Size(doc) <= maxBytes) return true;
            var trimmed = new JsonObject();
            int reserve = 64;
            for (int round = 0; round < 8; round++)
            {
                var lists = new List<ListRef>();
                Collect(doc, "", lists, true);
                long total = Size(doc);
                bool cut = false;
                while (total > maxBytes - reserve)
                {
                    var pick = lists.Where(l => l.Array.Count > 0).OrderByDescending(l => l.Bytes).FirstOrDefault();
                    if (pick == null) break;
                    int last = pick.Array.Count - 1;
                    int size = pick.Sizes[last];
                    pick.Array.RemoveAt(last);
                    pick.Sizes.RemoveAt(last);
                    pick.Bytes -= size;
                    total -= size + (pick.Array.Count > 0 ? 1 : 0);
                    trimmed[pick.Path] = new JsonNumber(trimmed.Int(pick.Path) + 1);
                    cut = true;
                }
                if (trimmed.Count > 0) doc[TrimmedKey] = trimmed;
                if (Size(doc) <= maxBytes) return true;
                if (!cut || lists.All(l => l.Array.Count == 0))
                {
                    var error = new JsonObject();
                    error["error"] = new JsonString("over the " + maxBytes + "-byte cap");
                    int errorSize = Size(error);
                    string key = doc.Keys.Where(k => k != TrimmedKey && Size(doc[k]) > errorSize)
                        .OrderByDescending(k => Size(doc[k])).FirstOrDefault();
                    if (key == null) return false;
                    doc[key] = error;
                    if (Size(doc) <= maxBytes) return true;
                }
                reserve *= 2;
            }
            return Size(doc) <= maxBytes;
        }

        static void Collect(JsonObject obj, string prefix, List<ListRef> lists, bool top)
        {
            foreach (var key in obj.Keys.ToList())
            {
                if (top && key == TrimmedKey) continue;
                string path = prefix.Length == 0 ? key : prefix + "." + key;
                var value = obj[key];
                if (value is JsonArray a)
                {
                    var sizes = a.Select(Size).ToList();
                    lists.Add(new ListRef { Path = path, Array = a, Sizes = sizes, Bytes = sizes.Sum(s => (long)s) });
                }
                else if (value is JsonObject o) Collect(o, path, lists, false);
            }
        }
    }
}
