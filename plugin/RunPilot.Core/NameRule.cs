using System.Text.RegularExpressions;

namespace RunPilot.Core
{
    /// <summary>PROTOCOL section 4's rule for names a caller picks (harness.mark's name, state.sample's and spawn's
    /// as, capture.save's name): a lowercase letter or digit, then up to 39 lowercase letters, digits or dashes.
    /// The names end up in file names and report anchors, so nothing else gets through.</summary>
    public static class NameRule
    {
        public const string Want = "a name matching ^[a-z0-9][a-z0-9-]{0,39}$";

        static readonly Regex Pattern = new Regex("^[a-z0-9][a-z0-9-]{0,39}$", RegexOptions.CultureInvariant);

        /// <summary>value when it passes; otherwise InvalidRequest (400) with data {arg, want}.</summary>
        public static string Check(string arg, string value)
        {
            if (value != null && Pattern.IsMatch(value) && value.IndexOf('\n') < 0) return value;
            var data = new JsonObject();
            data["arg"] = new JsonString(arg ?? "");
            data["want"] = new JsonString(Want);
            throw new ApiException(ErrorKind.InvalidRequest, "arg '" + arg + "' must be " + Want, data: data);
        }
    }
}
