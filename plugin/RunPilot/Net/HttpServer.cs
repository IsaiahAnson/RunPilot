using System;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

namespace RunPilot
{
    /// <summary>The plugin's HTTP listener on 127.0.0.1 (PROTOCOL section 2). Each request is answered on its own
    /// background thread, so a long poll never holds the accept loop or a pool thread.</summary>
    public static class HttpServer
    {
        const int PortsTried = 21;   // port .. port+20

        static readonly object gate = new object();
        static HttpListener listener;
        static Router router;
        static int port;

        public static int Port { get { lock (gate) return port; } }

        /// <summary>Listens on the first free port of port..port+20 and returns it.</summary>
        public static int Start(int basePort, Router r)
        {
            if (r == null) throw new ArgumentNullException(nameof(r));
            lock (gate)
            {
                if (listener != null) throw new InvalidOperationException("the server already listens on " + port);
                router = r;
                Exception last = null;
                for (int p = basePort; p < basePort + PortsTried; p++)
                {
                    var l = TryListen(p, out last);
                    if (l == null) continue;
                    listener = l;
                    port = p;
                    router.Listening(p);
                    Accept(l);
                    return p;
                }
                throw new InvalidOperationException("no free port in " + basePort + ".." + (basePort + PortsTried - 1)
                    + (last != null ? " (" + last.GetType().Name + ": " + last.Message + ")" : ""));
            }
        }

        public static void Stop()
        {
            HttpListener old;
            lock (gate)
            {
                old = listener;
                listener = null;
            }
            Close(old);
        }

        /// <summary>Replaces the listener with a new one on the same port, after the watchdog's probe failed twice.</summary>
        public static void Rebuild()
        {
            lock (gate)
            {
                if (router == null || port == 0) return;
                var old = listener;
                listener = null;
                Close(old);
                var l = TryListen(port, out var error);
                if (l == null)
                {
                    RunPilotState.Log?.LogError("RunPilot: couldn't listen on " + port + " again: " + error?.GetType().Name + ": " + error?.Message);
                    return;
                }
                listener = l;
                Accept(l);
            }
        }

        /// <summary>True when the listener answers an HTTP request within 2 s. Any status counts: the probe carries no
        /// token, so it gets 401 and never holds off the orphan exit.</summary>
        public static bool Probe()
        {
            int p = Port;
            if (p == 0) return true;
            try
            {
                using (var client = new TcpClient())
                {
                    var connect = client.BeginConnect(IPAddress.Loopback, p, null, null);
                    if (!connect.AsyncWaitHandle.WaitOne(2000)) return false;
                    client.EndConnect(connect);
                    client.ReceiveTimeout = 2000;
                    client.SendTimeout = 2000;
                    var stream = client.GetStream();
                    byte[] request = Encoding.ASCII.GetBytes("GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1:" + p + "\r\nConnection: close\r\n\r\n");
                    stream.Write(request, 0, request.Length);
                    var buffer = new byte[16];
                    int got = 0;
                    while (got < 8)
                    {
                        int n = stream.Read(buffer, got, buffer.Length - got);
                        if (n <= 0) break;
                        got += n;
                    }
                    return got >= 8 && Encoding.ASCII.GetString(buffer, 0, 8).StartsWith("HTTP/1.", StringComparison.Ordinal);
                }
            }
            catch (Exception)
            {
                return false;
            }
        }

        static HttpListener TryListen(int p, out Exception error)
        {
            error = null;
            var l = new HttpListener { IgnoreWriteExceptions = true };
            l.Prefixes.Add("http://127.0.0.1:" + p + "/");
            try
            {
                l.Start();
                return l;
            }
            catch (Exception e) when (e is HttpListenerException || e is SocketException || e is IOException || e is InvalidOperationException)
            {
                error = e;
                Close(l);
                return null;
            }
        }

        static void Accept(HttpListener l)
        {
            try
            {
                l.BeginGetContext(OnContext, l);
            }
            catch (Exception e) when (e is ObjectDisposedException || e is HttpListenerException || e is InvalidOperationException)
            {
                // closed by Stop or Rebuild: the new listener has its own loop.
            }
        }

        static void OnContext(IAsyncResult ar)
        {
            var l = (HttpListener)ar.AsyncState;
            HttpListenerContext ctx = null;
            try
            {
                ctx = l.EndGetContext(ar);
            }
            catch (Exception)
            {
                // a closed listener or a dropped connection: nothing to answer.
            }
            finally
            {
                bool current;
                lock (gate) current = ReferenceEquals(l, listener);
                if (current && l.IsListening) Accept(l);
            }
            if (ctx == null) return;
            var r = router;
            var worker = new Thread(() => r.Handle(ctx)) { IsBackground = true, Name = "RunPilot request" };
            worker.Start();
        }

        static void Close(HttpListener l)
        {
            if (l == null) return;
            try { l.Close(); }
            catch (Exception) { }
        }
    }
}
