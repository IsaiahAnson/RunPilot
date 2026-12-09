using System;
using System.Collections.Generic;
using System.Globalization;

namespace RunPilot.Core
{
    /// <summary>What the HTTP layer knows about a request before it reads the body. A header the request did
    /// not send is null; HasSecFetch is true when any Sec-Fetch-* header was sent.</summary>
    public struct RequestInfo
    {
        public string Method, Path, Query, Host, Authorization, ContentType, Origin;
        public bool HasSecFetch;

        /// <summary>-1 when the request has no Content-Length.</summary>
        public long ContentLength;
    }

    /// <summary>The request checks of PROTOCOL section 2, steps 1 to 5 (step 6, stalled or quitting, needs live
    /// game state and belongs to the server).</summary>
    public sealed class RequestRules
    {
        public const long MaxBodyBytes = 1048576;

        const string Scheme = "Bearer ";
        const string JsonMediaType = "application/json";

        readonly string host;
        readonly string token;

        /// <param name="token">The session token. A null or malformed token authorizes nothing.</param>
        public RequestRules(int port, string token)
        {
            host = "127.0.0.1:" + port.ToString(CultureInfo.InvariantCulture);
            this.token = Tokens.IsWellFormed(token) ? token : null;
        }

        /// <summary>Null when the request may proceed, with its route; otherwise the first failing check's kind.</summary>
        public ErrorKind? Check(RequestInfo r, out RouteId id, out string param)
        {
            id = default;
            param = null;
            if (!string.Equals(r.Host, host, StringComparison.Ordinal)) return ErrorKind.InvalidRequest;
            if (r.Origin != null || r.HasSecFetch) return ErrorKind.Forbidden;
            if (!Authorized(r.Authorization)) return ErrorKind.Unauthorized;
            var miss = Routes.Match(r.Method, r.Path, out id, out param);
            if (miss != null) return miss;
            if (r.Method == "POST")
            {
                if (!IsJson(r.ContentType)) return ErrorKind.UnsupportedMedia;
                if (r.ContentLength < 0) return ErrorKind.LengthRequired;
                if (r.ContentLength > MaxBodyBytes) return ErrorKind.TooLarge;
            }
            return null;
        }

        /// <summary>The scheme matches case-insensitively and is followed by exactly one space, then the token.</summary>
        bool Authorized(string header)
        {
            if (token == null || header == null || header.Length < Scheme.Length) return false;
            if (string.Compare(header, 0, Scheme, 0, Scheme.Length, StringComparison.OrdinalIgnoreCase) != 0) return false;
            return Tokens.FixedTimeEquals(header.Substring(Scheme.Length), token);
        }

        /// <summary>The media type must be application/json (any case), optionally followed by parameters;
        /// application/jsonp and the like don't count.</summary>
        static bool IsJson(string contentType)
        {
            if (contentType == null || contentType.Length < JsonMediaType.Length) return false;
            if (string.Compare(contentType, 0, JsonMediaType, 0, JsonMediaType.Length, StringComparison.OrdinalIgnoreCase) != 0) return false;
            int i = JsonMediaType.Length;
            while (i < contentType.Length && (contentType[i] == ' ' || contentType[i] == '\t')) i++;
            return i == contentType.Length || contentType[i] == ';';
        }
    }

    public static class Query
    {
        /// <summary>Parses a query string, with or without its leading '?'. '+' is a space and %XX is UTF-8
        /// percent-decoding (a malformed escape stays as written); a key without '=' has an empty value, empty
        /// keys are skipped, and a repeated key keeps its last value.</summary>
        public static Dictionary<string, string> Parse(string query)
        {
            var result = new Dictionary<string, string>(StringComparer.Ordinal);
            if (string.IsNullOrEmpty(query)) return result;
            foreach (var part in query.Substring(query[0] == '?' ? 1 : 0).Split('&'))
            {
                if (part.Length == 0) continue;
                int eq = part.IndexOf('=');
                string key = Decode(eq < 0 ? part : part.Substring(0, eq));
                if (key.Length == 0) continue;
                result[key] = eq < 0 ? "" : Decode(part.Substring(eq + 1));
            }
            return result;
        }

        static string Decode(string s) { return Uri.UnescapeDataString(s.Replace('+', ' ')); }
    }
}
