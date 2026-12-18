namespace RunPilot.Core
{
    public static class CoreInfo
    {
        public const string Version = "0.2.0";

        /// <summary>The API protocol version (docs/PROTOCOL.md).</summary>
        public const int Protocol = 1;

        /// <summary>Additive minor version: 1 adds connector/adapter/capabilities/safety metadata to /v1/hello.</summary>
        public const int ProtocolMinor = 1;
    }
}
