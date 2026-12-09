using System;
using System.Globalization;
using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class JsonTests
    {
        public static void Run()
        {
            // The plan's rows.
            T.Equal("json_number", -150.0, ((JsonNumber)Json.Parse("-1.5e2")).Value);
            T.Equal("json_unicode", "a\u00e9\n", ((JsonString)Json.Parse("\"a\\u00e9\\n\"")).Value);
            var o = (JsonObject)Json.Parse("{\"b\":1,\"a\":[1,2,{\"c\":null}]}");
            T.Equal("json_order", "b,a", string.Join(",", o.Keys));
            T.Check("json_null", o.Arr("a")[2] is JsonObject c && c["c"] is JsonNull);
            foreach (var bad in new[] { "[1,]", "{'a':1}", "NaN", "\"open", new string('[', 65) + new string(']', 65) })
                T.Check("json_rejects " + bad.Substring(0, Math.Min(6, bad.Length)), Throws<JsonException>(() => Json.Parse(bad)));
            T.Equal("json_escape", "\"q\\\"b\\\\c\\u0001\\u2028\"", Json.Write(new JsonString("q\"b\\c\u0001\u2028")));
            T.Equal("json_roundtrip", "{\"a\":[1,true,null,\"x\"],\"b\":{}}", Json.Write(Json.Parse("{\"a\":[1,true,null,\"x\"],\"b\":{}}")));

            // Under de-DE the writer still writes "0.1"; a long is written exactly; NaN is written as null.
            var culture = CultureInfo.CurrentCulture;
            try
            {
                CultureInfo.CurrentCulture = new CultureInfo("de-DE");
                var w = new JsonWriter();
                w.BeginArray(); w.Value(0.1); w.EndArray();
                T.Equal("json_culture_invariant", "[0.1]|0.1|-1.5", w + "|" + Json.Write(new JsonNumber(0.1)) + "|" + Json.Write(Json.Parse("-1.5")));
            }
            finally { CultureInfo.CurrentCulture = culture; }
            var big = new JsonWriter();
            big.Value(9007199254740993L);
            T.Equal("json_long_exact", "9007199254740993", big.ToString());
            T.Equal("json_nan_null", "null|null|null", Json.Write(new JsonNumber(double.NaN)) + "|" + Json.Write(new JsonNumber(double.PositiveInfinity)) + "|" + Write(w2 => w2.Value(double.NegativeInfinity)));

            // Strict input: everything outside RFC 8259 is refused, with its position.
            foreach (var bad in new[] { "", " ", "1 2", "01", "-", "1.", ".5", "+1", "1e", "tru", "[1 2]", "{\"a\" 1}", "{\"a\":1,}", "\"a\u0001\"", "\"\\x\"", "\"\\u12G4\"", "{\"a\":1,\"a\":2}", "1e400", "[1]]" })
                T.Check("json_rejects_strict " + bad.Replace("\u0001", "\\u0001"), Throws<JsonException>(() => Json.Parse(bad)));
            T.Check("json_error_position", Throws<JsonException>(() => Json.Parse("[1,x]"), e => e.Position == 3));
            T.Check("json_depth_64_ok", Json.Parse(new string('[', 64) + new string(']', 64)) is JsonArray);
            T.Equal("json_whitespace", "[1,2]", Json.Write(Json.Parse(" \t\n\r[ 1 , 2 ] \r\n")));
            T.Equal("json_short_escapes", "\"\\n\\t\\r\\b\\f/\"", Json.Write(new JsonString("\n\t\r\b\f/")));
            T.Equal("json_surrogates", "\"\ud83d\ude00\"|\"\\ud83d\"|\ud83d\ude00", Json.Write(new JsonString("\ud83d\ude00")) + "|" + Json.Write(new JsonString("\ud83d")) + "|" + ((JsonString)Json.Parse("\"\\ud83d\\ude00\"")).Value);

            // Accessors: the value when present with the right kind, otherwise the default.
            var a = (JsonObject)Json.Parse("{\"s\":\"x\",\"n\":2.5,\"i\":2147483648,\"b\":true,\"o\":{},\"a\":[],\"z\":null}");
            T.Check("json_accessors",
                a.Str("s", null) == "x" && a.Str("n", "d") == "d" && a.Str("z", "d") == "d"
                && a.Num("n", 0) == 2.5 && a.Num("s", 7) == 7
                && a.Int("i", 0) == 2147483648L && a.Int("n", 7) == 7
                && a.Bool("b", false) && !a.Bool("s", false)
                && a.Obj("o") != null && a.Obj("a") == null && a.Arr("a") != null && a.Arr("o") == null
                && a.Has("z") && !a.Has("missing") && a["missing"] is JsonNull && a.Keys.Count() == 7);

            // The writer nests objects and arrays and refuses misuse.
            T.Equal("json_writer_nesting", "{\"a\":[1,2.5,\"x\",true,null],\"b\":{},\"c\":{\"d\":[]}}", Write(w3 =>
            {
                w3.BeginObject();
                w3.Name("a"); w3.BeginArray(); w3.Value(1); w3.Value(2.5); w3.Value("x"); w3.Value(true); w3.Null(); w3.EndArray();
                w3.Name("b"); w3.BeginObject(); w3.EndObject();
                w3.Name("c"); w3.BeginObject(); w3.Name("d"); w3.BeginArray(); w3.EndArray(); w3.EndObject();
                w3.EndObject();
            }));
            T.Equal("json_writer_values", "{\"v\":{\"k\":[1,\"s\"]}}", Write(w4 =>
            {
                w4.BeginObject(); w4.Name("v"); w4.Value(Json.Parse("{\"k\":[1,\"s\"]}")); w4.EndObject();
            }));
            T.Check("json_writer_misuse",
                Throws<InvalidOperationException>(() => Write(x => { x.BeginObject(); x.Value(1); }))
                && Throws<InvalidOperationException>(() => Write(x => { x.BeginArray(); x.Name("a"); }))
                && Throws<InvalidOperationException>(() => Write(x => { x.BeginArray(); x.EndObject(); })));
        }

        static string Write(Action<JsonWriter> build)
        {
            var w = new JsonWriter();
            build(w);
            return w.ToString();
        }
    }
}
