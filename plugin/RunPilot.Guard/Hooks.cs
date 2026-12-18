using System;
using System.Threading;
using System.Reflection;

namespace RunPilot.Guard
{
    /// <summary>What the IL the guard injects into RoR2.dll and Facepunch.Steamworks.dll calls. Everything here is
    /// public static: the injected calls come from another assembly, and anything else throws MethodAccessException.</summary>
    public static class Hooks
    {
        /// <summary>"RUNP": what the marker's Ping() returns through Pong.</summary>
        public const int Magic = 0x52554E50;

        static long pongs;

        /// <summary>How many times Pong ran in this copy of the guard. Finish checks it grows when it calls a marker's
        /// Ping(), so the patched game calls into this loaded guard and not a second copy.</summary>
        public static long PongCount { get { return Interlocked.Read(ref pongs); } }

        /// <summary>Ends the game: the injected end-always and end-if-write prologues call this.</summary>
        public static void Kill(string what)
        {
            global::RunPilot.Guard.Kill.Now(what);
        }

        public static bool UnityArmed(object armed, object nonce)
        {
            return nonce is string expected && expected.Length != 0 && expected.Equals(armed);
        }

        // The host arms only after installing the save redirect. Merely finding its DLL is insufficient.
        public static void CheckUnityHost(string operation)
        {
            var domain = AppDomain.CurrentDomain;
            if (!UnityArmed(domain.GetData("RunPilot.Armed"), domain.GetData("RunPilot.Nonce")))
                Kill(operation + ": not armed");
        }

        /// <summary>The pure decision behind CheckLoad and CheckSave: null allows (armed with this session's nonce, on
        /// the lab file system), otherwise the first reason that applies.</summary>
        public static string Reason(object armed, object nonce, object fs, object labFs)
        {
            if (armed == null) return "not armed";
            if (!Equals(armed, nonce)) return "armed with another nonce";
            if (fs == null) return "no file system";
            if (!ReferenceEquals(fs, labFs)) return "not the lab file system";
            return null;
        }

        /// <summary>SaveSystem.LoadUserProfiles' prologue passes RoR2Application.cloudStorage.</summary>
        public static void CheckLoad(object fs)
        {
            string reason = Decide(fs);
            if (reason != null) Kill("LoadUserProfiles: " + reason);
        }

        /// <summary>SaveSystem.Save's prologue passes the profile's fileSystem (null for a null profile).</summary>
        public static void CheckSave(object fs)
        {
            string reason = Decide(fs);
            if (reason != null) Kill("Save: " + reason);
        }

        /// <summary>Called immediately before the Netcode host starts its server.
        /// An empty listen address is Unity Transport's loopback default. A missing
        /// field, a custom transport or relay configuration is not proof of isolation.</summary>
        public static bool LocalTransport(object transport)
        {
            if (transport == null) return false;
            try
            {
                var type = transport.GetType();
                if (type.FullName != "Unity.Netcode.Transports.UTP.UnityTransport") return false;
                const BindingFlags flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
                var protocol = type.GetField("m_ProtocolType", flags)?.GetValue(transport);
                if (!(protocol is Enum) || protocol.ToString() != "UnityTransport") return false;
                object data = type.GetField("ConnectionData", flags)?.GetValue(transport);
                var field = data?.GetType().GetField("ServerListenAddress", flags);
                if (field == null || field.FieldType != typeof(string)) return false;
                string address = (string)field.GetValue(data);
                return string.IsNullOrEmpty(address) || address == "127.0.0.1" || address == "::1";
            }
            catch (Exception) { return false; }
        }

        public static int Pong()
        {
            Interlocked.Increment(ref pongs);
            return Magic;
        }

        static string Decide(object fs)
        {
            var domain = AppDomain.CurrentDomain;
            return Reason(domain.GetData("RunPilot.Armed"), domain.GetData("RunPilot.Nonce"), fs, domain.GetData("RunPilot.LabFs"));
        }
    }
}
