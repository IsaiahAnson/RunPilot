extern alias guard;

using System;
using System.IO;
using System.Linq;
using Mono.Cecil;
using Mono.Cecil.Cil;
using guard::RunPilot.Guard;

namespace RunPilot.Core.Tests
{
    /// <summary>Run the real guard rewrites on an in-memory copy of tiny offline
    /// framework doubles. Replace only the terminating call with a test exception.</summary>
    [Suite("guard")]
    public static class NetworkPackTests
    {
        public static void Denied(string reason) { throw new InvalidOperationException("test denial"); }

        public static void Run()
        {
            using var asm = AssemblyDefinition.ReadAssembly(typeof(NetworkPackTests).Assembly.Location);
            var module = asm.MainModule;
            var fail = module.GetType(typeof(NetworkPackTests).FullName).Methods.Single(m => m.Name == nameof(Denied));
            foreach (var row in SteamPacks.UnityNgo().Concat(SteamPacks.Mirror()))
            {
                CecilBlocks.ApplyRow(asm, row);
                foreach (var m in module.GetType(row.Type).Methods.Where(m => m.HasBody))
                    foreach (var i in m.Body.Instructions)
                        if (i.Operand is MethodReference call && call.DeclaringType.FullName == typeof(Hooks).FullName &&
                            call.Name == "Kill") i.Operand = fail;
            }
            T.Check("network_unknown_transport_denied", !Hooks.LocalTransport(null) && !Hooks.LocalTransport(new object()));
            var missing = new BlockRow("Mirror.dll", "Mirror.NetworkManager", "StartHost", new string[0], BlockKind.DenyListener);
            T.Check("network_missing_transport_call_refused",
                T.Throws<InvalidOperationException>(() => CecilBlocks.ApplyRow(asm, missing)));
            using var bytes = new MemoryStream();
            asm.Write(bytes);
            var copy = System.Reflection.Assembly.Load(bytes.ToArray());
            var test = copy.GetType(typeof(NetworkPackTests).FullName).GetMethod(nameof(TryScenario));
            foreach (string name in new[] { "local", "loopback", "v6", "mirror-local", "mirror-offline-server", "disconnect" })
                T.Check("network_allows_" + name, (bool)test.Invoke(null, new object[] { name }));
            foreach (string name in new[] { "mirror-host", "mirror-server", "mirror-client", "mirror-uri",
                "ngo-server", "ngo-client", "wildcard", "lan", "relay", "other", "changed", "peer", "data", "v6-wildcard" })
                T.Check("network_denies_" + name, !(bool)test.Invoke(null, new object[] { name }));
        }

        public static bool TryScenario(string name)
        {
            try
            {
                var mirror = new Mirror.NetworkManager();
                Mirror.NetworkServer.listen = !name.StartsWith("mirror-local") && name != "mirror-offline-server";
                var ngo = new Unity.Netcode.NetworkManager();
                var transport = new Unity.Netcode.Transports.UTP.UnityTransport();
                ngo.NetworkConfig.NetworkTransport = transport;
                switch (name)
                {
                    case "mirror-local": case "mirror-host": mirror.StartHost(); return true;
                    case "mirror-offline-server": case "mirror-server": mirror.StartServer(); return true;
                    case "mirror-client": mirror.StartClient(); return true;
                    case "mirror-uri": mirror.StartClient(null); return true;
                    case "ngo-server": return ngo.StartServer();
                    case "ngo-client": return ngo.StartClient();
                    case "loopback": transport.ConnectionData.ServerListenAddress = "127.0.0.1"; break;
                    case "v6": transport.ConnectionData.ServerListenAddress = "::1"; break;
                    case "data": transport.Event(Unity.Netcode.NetworkEvent.Data); return true;
                    case "v6-wildcard": transport.ConnectionData.ServerListenAddress = "::"; break;
                    case "wildcard": transport.ConnectionData.ServerListenAddress = "0.0.0.0"; break;
                    case "lan": transport.ConnectionData.ServerListenAddress = "192.0.2.1"; break;
                    case "relay": transport.Relay(); break;
                    case "other": ngo.NetworkConfig.NetworkTransport = new Unity.Netcode.NetworkTransport(); break;
                    case "changed": ngo.ChangeAfterInit = true; break;
                    case "peer": transport.Event(Unity.Netcode.NetworkEvent.Connect); return true;
                    case "disconnect": transport.Event(Unity.Netcode.NetworkEvent.Disconnect); return true;
                }
                return ngo.StartHost();
            }
            catch (InvalidOperationException e) when (e.Message == "test denial") { return false; }
        }
    }
}

// These stand-ins have no sockets or Unity references.
namespace Mirror
{
    public class Transport { public void ServerStart() { } }
    public static class NetworkServer
    {
        public static bool listen;
        public static void Listen(int maximum) { if (listen) new Transport().ServerStart(); }
    }
    public class NetworkManager
    {
        public void StartClient() { }
        public void StartClient(Uri uri) { }
        public void StartHost() => NetworkServer.Listen(1);
        public void StartServer() => NetworkServer.Listen(8);
    }
}

namespace Unity.Netcode
{
    public enum NetworkEvent { Data, Connect, Disconnect }
    public class NetworkTransport
    {
        public virtual bool StartServer() => true;
        protected void InvokeOnTransportEvent(NetworkEvent kind, ulong client, ArraySegment<byte> data, float time) { }
        public void Event(NetworkEvent kind) => InvokeOnTransportEvent(kind, 1, default, 0);
    }
    public class NetworkConfig { public NetworkTransport NetworkTransport; }
    public class NetworkManager
    {
        public NetworkConfig NetworkConfig = new NetworkConfig();
        public bool ChangeAfterInit;
        public bool StartClient() => true;
        public bool StartServer() => NetworkConfig.NetworkTransport.StartServer();
        public bool StartHost()
        {
            if (ChangeAfterInit) ((Transports.UTP.UnityTransport)NetworkConfig.NetworkTransport).Relay();
            return NetworkConfig.NetworkTransport.StartServer();
        }
    }
}

namespace Unity.Netcode.Transports.UTP
{
    public class UnityTransport : NetworkTransport
    {
        public struct ConnectionAddressData { public string ServerListenAddress; }
        enum ProtocolType { UnityTransport, RelayUnityTransport }
        ProtocolType m_ProtocolType;
        public ConnectionAddressData ConnectionData;
        public void Relay() => m_ProtocolType = ProtocolType.RelayUnityTransport;
        public override bool StartServer() => Enum.IsDefined(typeof(ProtocolType), m_ProtocolType);
    }
}
