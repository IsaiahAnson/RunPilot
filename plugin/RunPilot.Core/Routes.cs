using System;

namespace RunPilot.Core
{
    public enum RouteId { Hello, Health, Commands, Call, Job, JobCancel, Events, Logs, Lease, Capture, Quit }

    /// <summary>The endpoint table of PROTOCOL section 3. Paths and methods match exactly (case-sensitive, no trailing
    /// slash); a job id is 1 to 64 characters of A-Z, a-z, 0-9, '-' and '_'.</summary>
    public static class Routes
    {
        const string JobPrefix = "/v1/jobs/";
        const string CancelSuffix = "/cancel";

        /// <summary>Null when the request line names an endpoint; otherwise NotFound for an unknown path or
        /// MethodNotAllowed for a known path with another method. OPTIONS always gets MethodNotAllowed.
        /// param is the job id for Job and JobCancel, else null.</summary>
        public static ErrorKind? Match(string method, string path, out RouteId id, out string param)
        {
            id = default;
            param = null;
            if (method == "OPTIONS") return ErrorKind.MethodNotAllowed;

            RouteId found;
            string want;
            string jobId = null;
            switch (path)
            {
                case "/v1/hello": found = RouteId.Hello; want = "GET"; break;
                case "/v1/health": found = RouteId.Health; want = "GET"; break;
                case "/v1/commands": found = RouteId.Commands; want = "GET"; break;
                case "/v1/call": found = RouteId.Call; want = "POST"; break;
                case "/v1/events": found = RouteId.Events; want = "GET"; break;
                case "/v1/logs": found = RouteId.Logs; want = "GET"; break;
                case "/v1/lease": found = RouteId.Lease; want = "POST"; break;
                case "/v1/capture": found = RouteId.Capture; want = "GET"; break;
                case "/v1/quit": found = RouteId.Quit; want = "POST"; break;
                default:
                    if (!JobPath(path, out jobId, out bool cancel)) return ErrorKind.NotFound;
                    found = cancel ? RouteId.JobCancel : RouteId.Job;
                    want = cancel ? "POST" : "GET";
                    break;
            }
            if (!string.Equals(method, want, StringComparison.Ordinal)) return ErrorKind.MethodNotAllowed;
            id = found;
            param = jobId;
            return null;
        }

        static bool JobPath(string path, out string jobId, out bool cancel)
        {
            jobId = null;
            cancel = false;
            if (path == null || !path.StartsWith(JobPrefix, StringComparison.Ordinal)) return false;
            string rest = path.Substring(JobPrefix.Length);
            if (rest.EndsWith(CancelSuffix, StringComparison.Ordinal))
            {
                cancel = true;
                rest = rest.Substring(0, rest.Length - CancelSuffix.Length);
            }
            if (!IsJobId(rest)) return false;
            jobId = rest;
            return true;
        }

        static bool IsJobId(string s)
        {
            if (s.Length == 0 || s.Length > 64) return false;
            foreach (char c in s)
            {
                bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-' || c == '_';
                if (!ok) return false;
            }
            return true;
        }
    }
}
