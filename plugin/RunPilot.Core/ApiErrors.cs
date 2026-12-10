using System;

namespace RunPilot.Core
{
    /// <summary>The error kinds of PROTOCOL section 2. LengthRequired (411) goes on the wire as too_large.</summary>
    public enum ErrorKind
    {
        InvalidRequest, Unauthorized, Forbidden, NotFound, MethodNotAllowed, Conflict, LengthRequired, TooLarge,
        PreconditionFailed, UnsupportedMedia, Busy, Internal, Unavailable, Timeout, Cancelled,
    }

    /// <summary>A failure reported to the caller as an error envelope.</summary>
    public sealed class ApiException : Exception
    {
        public ErrorKind Kind { get; }

        /// <summary>True when the same request may succeed later without changes.</summary>
        public bool Retryable { get; }

        /// <summary>Extra detail for the caller; never null (an empty object when the thrower gave none).
        /// Hides Exception.Data, the base class's unused dictionary, on purpose: PROTOCOL calls this field data.</summary>
        public new JsonValue Data { get; }

        /// <param name="retryable">null takes the kind's default: true for Busy and Unavailable, false for the rest.</param>
        public ApiException(ErrorKind kind, string message, bool? retryable = null, JsonValue data = null)
            : base(message ?? kind.ToString())
        {
            Kind = kind;
            Retryable = retryable ?? (kind == ErrorKind.Busy || kind == ErrorKind.Unavailable);
            Data = data ?? new JsonObject();
        }
    }

    public static class ApiErrors
    {
        public static int Status(ErrorKind kind)
        {
            switch (kind)
            {
                case ErrorKind.InvalidRequest: return 400;
                case ErrorKind.Unauthorized: return 401;
                case ErrorKind.Forbidden: return 403;
                case ErrorKind.NotFound: return 404;
                case ErrorKind.MethodNotAllowed: return 405;
                case ErrorKind.Conflict: return 409;
                case ErrorKind.LengthRequired: return 411;
                case ErrorKind.TooLarge: return 413;
                case ErrorKind.PreconditionFailed: return 412;
                case ErrorKind.UnsupportedMedia: return 415;
                case ErrorKind.Busy: return 429;
                case ErrorKind.Internal: return 500;
                case ErrorKind.Unavailable: return 503;
                case ErrorKind.Timeout: return 504;
                case ErrorKind.Cancelled: return 200;
                default: throw new ArgumentOutOfRangeException(nameof(kind), kind, "no HTTP status for this error kind");
            }
        }

        public static string Wire(ErrorKind kind)
        {
            switch (kind)
            {
                case ErrorKind.InvalidRequest: return "invalid_request";
                case ErrorKind.Unauthorized: return "unauthorized";
                case ErrorKind.Forbidden: return "forbidden";
                case ErrorKind.NotFound: return "not_found";
                case ErrorKind.MethodNotAllowed: return "method_not_allowed";
                case ErrorKind.Conflict: return "conflict";
                case ErrorKind.LengthRequired: return "too_large";
                case ErrorKind.TooLarge: return "too_large";
                case ErrorKind.PreconditionFailed: return "precondition_failed";
                case ErrorKind.UnsupportedMedia: return "unsupported_media";
                case ErrorKind.Busy: return "busy";
                case ErrorKind.Internal: return "internal";
                case ErrorKind.Unavailable: return "unavailable";
                case ErrorKind.Timeout: return "timeout";
                case ErrorKind.Cancelled: return "cancelled";
                default: throw new ArgumentOutOfRangeException(nameof(kind), kind, "no wire name for this error kind");
            }
        }

        /// <summary>{"ok":false,"error":{kind,message,retryable,data}} plus "job" when one is given (command calls only).</summary>
        public static string Envelope(ApiException e, JsonValue job = null)
        {
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("ok");
            w.Value(false);
            w.Name("error");
            w.BeginObject();
            w.Name("kind");
            w.Value(Wire(e.Kind));
            w.Name("message");
            w.Value(e.Message);
            w.Name("retryable");
            w.Value(e.Retryable);
            w.Name("data");
            w.Value(e.Data);
            w.EndObject();
            if (job != null)
            {
                w.Name("job");
                w.Value(job);
            }
            w.EndObject();
            return w.ToString();
        }
    }
}
