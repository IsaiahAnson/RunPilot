using System;
using System.Collections;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Globalization;
using System.Text;

// The guard compiles this file as source (Task 13), so it uses nothing outside netstandard2.1.
namespace RunPilot.Core
{
    public enum JsonKind { Object, Array, String, Number, Bool, Null }

    /// <summary>Malformed JSON text; Position is the character index where reading stopped.</summary>
    public sealed class JsonException : Exception
    {
        public int Position { get; }

        public JsonException(string message, int position)
            : base(message + " (at character " + position + ")")
        {
            Position = position;
        }
    }

    public abstract class JsonValue
    {
        public JsonKind Kind { get; }

        protected JsonValue(JsonKind kind) { Kind = kind; }

        public override string ToString() { return Json.Write(this); }
    }

    public sealed class JsonNull : JsonValue
    {
        public static readonly JsonNull Instance = new JsonNull();

        JsonNull() : base(JsonKind.Null) { }
    }

    public sealed class JsonBool : JsonValue
    {
        public static readonly JsonBool True = new JsonBool(true);
        public static readonly JsonBool False = new JsonBool(false);

        public bool Value { get; }

        public JsonBool(bool value) : base(JsonKind.Bool) { Value = value; }
    }

    public sealed class JsonNumber : JsonValue
    {
        public double Value { get; }

        public JsonNumber(double value) : base(JsonKind.Number) { Value = value; }
    }

    public sealed class JsonString : JsonValue
    {
        public string Value { get; }

        public JsonString(string value) : base(JsonKind.String)
        {
            Value = value ?? throw new ArgumentNullException(nameof(value));
        }
    }

    public sealed class JsonArray : JsonValue, IEnumerable<JsonValue>
    {
        readonly List<JsonValue> items = new List<JsonValue>();

        public JsonArray() : base(JsonKind.Array) { }

        public int Count { get { return items.Count; } }

        public JsonValue this[int index] { get { return items[index]; } }

        public void Add(JsonValue value) { items.Add(value ?? JsonNull.Instance); }

        public void RemoveAt(int index) { items.RemoveAt(index); }

        public IEnumerator<JsonValue> GetEnumerator() { return items.GetEnumerator(); }

        IEnumerator IEnumerable.GetEnumerator() { return GetEnumerator(); }
    }

    /// <summary>An object that keeps its keys in insertion order. A missing key reads as JsonNull.Instance.</summary>
    public sealed class JsonObject : JsonValue
    {
        readonly List<string> keys = new List<string>();
        readonly Dictionary<string, JsonValue> values = new Dictionary<string, JsonValue>(StringComparer.Ordinal);

        public JsonObject() : base(JsonKind.Object) { }

        public int Count { get { return keys.Count; } }

        public IEnumerable<string> Keys { get { return new ReadOnlyCollection<string>(keys); } }

        public JsonValue this[string key]
        {
            get { return key != null && values.TryGetValue(key, out var v) ? v : JsonNull.Instance; }
            set
            {
                if (key == null) throw new ArgumentNullException(nameof(key));
                if (!values.ContainsKey(key)) keys.Add(key);
                values[key] = value ?? JsonNull.Instance;
            }
        }

        /// <summary>True when the key is present, even with a null value.</summary>
        public bool Has(string key) { return key != null && values.ContainsKey(key); }

        // Each accessor returns the value when the key is present with the right kind, otherwise def.
        public string Str(string key, string def = null) { return this[key] is JsonString s ? s.Value : def; }

        public double Num(string key, double def = 0) { return this[key] is JsonNumber n ? n.Value : def; }

        /// <summary>A whole number that fits a long; anything else returns def.</summary>
        public long Int(string key, long def = 0)
        {
            return this[key] is JsonNumber n && n.Value == Math.Floor(n.Value)
                && n.Value >= -9223372036854775808.0 && n.Value < 9223372036854775808.0 ? (long)n.Value : def;
        }

        public bool Bool(string key, bool def = false) { return this[key] is JsonBool b ? b.Value : def; }

        public JsonObject Obj(string key) { return this[key] as JsonObject; }

        public JsonArray Arr(string key) { return this[key] as JsonArray; }
    }

    public static class Json
    {
        /// <summary>Parses one RFC 8259 value. Refuses trailing commas, single quotes, NaN, leading zeros,
        /// raw control characters in strings, duplicate keys, numbers outside double's range,
        /// nesting deeper than maxDepth and any text after the value.</summary>
        public static JsonValue Parse(string text, int maxDepth = 64)
        {
            if (text == null) throw new JsonException("no JSON text", 0);
            var p = new Parser(text, maxDepth);
            p.SkipSpace();
            var value = p.ReadValue(0);
            p.SkipSpace();
            if (p.Pos != text.Length) throw new JsonException("unexpected text after the JSON value", p.Pos);
            return value;
        }

        public static string Write(JsonValue value)
        {
            var w = new JsonWriter();
            w.Value(value);
            return w.ToString();
        }

        sealed class Parser
        {
            readonly string s;
            readonly int maxDepth;
            public int Pos;

            public Parser(string text, int maxDepth)
            {
                s = text;
                this.maxDepth = maxDepth;
            }

            public void SkipSpace()
            {
                while (Pos < s.Length && (s[Pos] == ' ' || s[Pos] == '\t' || s[Pos] == '\n' || s[Pos] == '\r')) Pos++;
            }

            public JsonValue ReadValue(int depth)
            {
                if (Pos >= s.Length) throw new JsonException("unexpected end of the JSON text", Pos);
                char c = s[Pos];
                switch (c)
                {
                    case '{': return ReadObject(depth + 1);
                    case '[': return ReadArray(depth + 1);
                    case '"': return new JsonString(ReadString());
                    case 't': Literal("true"); return JsonBool.True;
                    case 'f': Literal("false"); return JsonBool.False;
                    case 'n': Literal("null"); return JsonNull.Instance;
                }
                if (c == '-' || (c >= '0' && c <= '9')) return ReadNumber();
                throw new JsonException("unexpected character " + Describe(c), Pos);
            }

            JsonObject ReadObject(int depth)
            {
                if (depth > maxDepth) throw new JsonException("nesting deeper than " + maxDepth, Pos);
                Pos++;
                var obj = new JsonObject();
                SkipSpace();
                if (Pos < s.Length && s[Pos] == '}') { Pos++; return obj; }
                while (true)
                {
                    SkipSpace();
                    if (Pos >= s.Length || s[Pos] != '"') throw new JsonException("expected a quoted key", Pos);
                    int keyPos = Pos;
                    string key = ReadString();
                    if (obj.Has(key)) throw new JsonException("duplicate key " + Clip(key), keyPos);
                    SkipSpace();
                    if (Pos >= s.Length || s[Pos] != ':') throw new JsonException("expected ':' after a key", Pos);
                    Pos++;
                    SkipSpace();
                    obj[key] = ReadValue(depth);
                    SkipSpace();
                    if (Pos >= s.Length) throw new JsonException("unexpected end of the JSON text in an object", Pos);
                    char c = s[Pos++];
                    if (c == '}') return obj;
                    if (c != ',') throw new JsonException("expected ',' or '}'", Pos - 1);
                }
            }

            JsonArray ReadArray(int depth)
            {
                if (depth > maxDepth) throw new JsonException("nesting deeper than " + maxDepth, Pos);
                Pos++;
                var arr = new JsonArray();
                SkipSpace();
                if (Pos < s.Length && s[Pos] == ']') { Pos++; return arr; }
                while (true)
                {
                    SkipSpace();
                    arr.Add(ReadValue(depth));
                    SkipSpace();
                    if (Pos >= s.Length) throw new JsonException("unexpected end of the JSON text in an array", Pos);
                    char c = s[Pos++];
                    if (c == ']') return arr;
                    if (c != ',') throw new JsonException("expected ',' or ']'", Pos - 1);
                }
            }

            string ReadString()
            {
                int open = Pos++;
                var sb = new StringBuilder();
                while (true)
                {
                    if (Pos >= s.Length) throw new JsonException("unterminated string", open);
                    char c = s[Pos++];
                    if (c == '"') return sb.ToString();
                    if (c < ' ') throw new JsonException("raw control character in a string", Pos - 1);
                    if (c != '\\') { sb.Append(c); continue; }
                    if (Pos >= s.Length) throw new JsonException("unterminated string", open);
                    char e = s[Pos++];
                    switch (e)
                    {
                        case '"': sb.Append('"'); break;
                        case '\\': sb.Append('\\'); break;
                        case '/': sb.Append('/'); break;
                        case 'b': sb.Append('\b'); break;
                        case 'f': sb.Append('\f'); break;
                        case 'n': sb.Append('\n'); break;
                        case 'r': sb.Append('\r'); break;
                        case 't': sb.Append('\t'); break;
                        case 'u': sb.Append(ReadHex4()); break;
                        default: throw new JsonException("unknown escape " + Describe(e), Pos - 2);
                    }
                }
            }

            char ReadHex4()
            {
                int start = Pos - 2;
                if (Pos + 4 > s.Length) throw new JsonException("\\u needs four hex digits", start);
                int v = 0;
                for (int i = 0; i < 4; i++)
                {
                    char h = s[Pos++];
                    int d = h >= '0' && h <= '9' ? h - '0' : h >= 'a' && h <= 'f' ? h - 'a' + 10 : h >= 'A' && h <= 'F' ? h - 'A' + 10 : -1;
                    if (d < 0) throw new JsonException("\\u needs four hex digits", start);
                    v = v * 16 + d;
                }
                return (char)v;
            }

            JsonNumber ReadNumber()
            {
                int start = Pos;
                if (s[Pos] == '-') Pos++;
                if (Pos < s.Length && s[Pos] == '0') Pos++;
                else if (Pos < s.Length && s[Pos] >= '1' && s[Pos] <= '9') Digits();
                else throw new JsonException("malformed number", start);
                if (Pos < s.Length && s[Pos] == '.')
                {
                    Pos++;
                    if (!(Pos < s.Length && IsDigit(s[Pos]))) throw new JsonException("malformed number", start);
                    Digits();
                }
                if (Pos < s.Length && (s[Pos] == 'e' || s[Pos] == 'E'))
                {
                    Pos++;
                    if (Pos < s.Length && (s[Pos] == '+' || s[Pos] == '-')) Pos++;
                    if (!(Pos < s.Length && IsDigit(s[Pos]))) throw new JsonException("malformed number", start);
                    Digits();
                }
                double v;
                try { v = double.Parse(s.Substring(start, Pos - start), NumberStyles.Float, CultureInfo.InvariantCulture); }
                catch (OverflowException) { throw new JsonException("number out of range", start); }
                if (double.IsInfinity(v) || double.IsNaN(v)) throw new JsonException("number out of range", start);
                return new JsonNumber(v);
            }

            void Digits() { while (Pos < s.Length && IsDigit(s[Pos])) Pos++; }

            static bool IsDigit(char c) { return c >= '0' && c <= '9'; }

            void Literal(string word)
            {
                if (string.CompareOrdinal(s, Pos, word, 0, word.Length) != 0) throw new JsonException("expected " + word, Pos);
                Pos += word.Length;
            }

            static string Describe(char c)
            {
                return c < ' ' || c > '~' ? "U+" + ((int)c).ToString("X4", CultureInfo.InvariantCulture) : "'" + c + "'";
            }

            static string Clip(string key)
            {
                return "\"" + (key.Length > 40 ? key.Substring(0, 40) + "..." : key) + "\"";
            }
        }
    }

    /// <summary>Writes one JSON value. Numbers use the invariant culture: doubles with "R", longs exactly,
    /// NaN and infinities as null. Misuse (a value with no name in an object, a name in an array,
    /// a mismatched end, a second root value) throws InvalidOperationException.</summary>
    public sealed class JsonWriter
    {
        sealed class Frame
        {
            public bool IsObject;
            public int Count;
            public bool NamePending;
        }

        readonly StringBuilder sb = new StringBuilder();
        readonly Stack<Frame> open = new Stack<Frame>();
        bool rootWritten;

        public void BeginObject() { BeforeValue(); sb.Append('{'); open.Push(new Frame { IsObject = true }); }

        public void EndObject() { End(true); sb.Append('}'); }

        public void BeginArray() { BeforeValue(); sb.Append('['); open.Push(new Frame { IsObject = false }); }

        public void EndArray() { End(false); sb.Append(']'); }

        public void Name(string name)
        {
            if (name == null) throw new ArgumentNullException(nameof(name));
            if (open.Count == 0 || !open.Peek().IsObject) throw new InvalidOperationException("Name() is only valid inside an object");
            var f = open.Peek();
            if (f.NamePending) throw new InvalidOperationException("Name() twice without a value");
            if (f.Count++ > 0) sb.Append(',');
            Quote(name);
            sb.Append(':');
            f.NamePending = true;
        }

        public void Value(string value)
        {
            BeforeValue();
            if (value == null) sb.Append("null");
            else Quote(value);
        }

        public void Value(long value) { BeforeValue(); sb.Append(value.ToString(CultureInfo.InvariantCulture)); }

        public void Value(double value)
        {
            BeforeValue();
            if (double.IsNaN(value) || double.IsInfinity(value)) sb.Append("null");
            else sb.Append(value.ToString("R", CultureInfo.InvariantCulture));
        }

        public void Value(bool value) { BeforeValue(); sb.Append(value ? "true" : "false"); }

        public void Null() { BeforeValue(); sb.Append("null"); }

        /// <summary>Writes a parsed or built value in place, including whole objects and arrays.</summary>
        public void Value(JsonValue value)
        {
            switch (value)
            {
                case null:
                case JsonNull _:
                    Null();
                    break;
                case JsonBool b:
                    Value(b.Value);
                    break;
                case JsonNumber n:
                    Value(n.Value);
                    break;
                case JsonString s:
                    Value(s.Value);
                    break;
                case JsonArray a:
                    BeginArray();
                    foreach (var item in a) Value(item);
                    EndArray();
                    break;
                case JsonObject o:
                    BeginObject();
                    foreach (var key in o.Keys) { Name(key); Value(o[key]); }
                    EndObject();
                    break;
                default:
                    throw new InvalidOperationException("unknown JSON value " + value.GetType().Name);
            }
        }

        public override string ToString() { return sb.ToString(); }

        void BeforeValue()
        {
            if (open.Count == 0)
            {
                if (rootWritten) throw new InvalidOperationException("a JSON text has one root value");
                rootWritten = true;
                return;
            }
            var f = open.Peek();
            if (f.IsObject)
            {
                if (!f.NamePending) throw new InvalidOperationException("a value inside an object needs Name() first");
                f.NamePending = false;
            }
            else if (f.Count++ > 0) sb.Append(',');
        }

        void End(bool isObject)
        {
            if (open.Count == 0 || open.Peek().IsObject != isObject)
                throw new InvalidOperationException(isObject ? "EndObject() without an open object" : "EndArray() without an open array");
            if (open.Peek().NamePending) throw new InvalidOperationException("a name without a value");
            open.Pop();
        }

        void Quote(string s)
        {
            sb.Append('"');
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    case '\b': sb.Append("\\b"); break;
                    case '\f': sb.Append("\\f"); break;
                    default:
                        if (c < ' ' || c == (char)0x2028 || c == (char)0x2029) Escape(c);
                        else if (char.IsHighSurrogate(c) && i + 1 < s.Length && char.IsLowSurrogate(s[i + 1])) sb.Append(c).Append(s[++i]);
                        else if (char.IsSurrogate(c)) Escape(c);   // a lone surrogate stays valid as \uXXXX
                        else sb.Append(c);
                        break;
                }
            }
            sb.Append('"');
        }

        void Escape(char c) { sb.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture)); }
    }
}
