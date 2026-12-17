using System;
using System.Linq;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>Generic zero-side-effect state.peek over static types, Unity GameObjects (go:Name or scene:/Path),
    /// and adapter-resolved targets (e.g. player). Never runs properties, methods, or static constructors.</summary>
    internal static class Peek
    {
        const int MaxRows = 20;

        sealed class World : IPeekWorld
        {
            public object[] Parts(object value)
            {
                var o = value as GameObject ?? (value as Transform)?.gameObject;
                return o?.GetComponents<Component>();
            }

            public bool Named(object value, out string name)
            {
                var o = value as UnityEngine.Object;
                name = o == null ? null : o.name;
                return !(o is null);
            }

            public string Called(object part)
            {
                return HostRuntime.Adapter?.PeekAdapter?.ComponentKey(part);
            }

            public string OffLimits(Type type) { return Core.OffLimits.Why(type); }

            public string NotReady(Type type) { return StaticInit.WhyNot(type); }
        }

        public static JsonValue Read(string of, PeekHop[] path)
        {
            var peeker = new Peeker(new World(), RunPilotState.Session?.Token, Environment.GetFolderPath(Environment.SpecialFolder.UserProfile));
            var answer = new JsonObject();
            answer["t"] = new JsonNumber(Math.Round(Events.T, 3));

            var adapter = HostRuntime.Adapter?.PeekAdapter;
            if (adapter != null && adapter.TryResolveTarget(of, out var objects, out bool singleRow, out string whyMissing))
            {
                var alive = (objects ?? new GameObject[0]).Where(o => o != null).ToArray();
                if (singleRow)
                {
                    if (alive.Length > 0) AddObject(answer, peeker, alive[0], path);
                    else answer["why"] = new JsonString(whyMissing ?? ("no " + of + " object"));
                }
                else
                {
                    AddRows(answer, peeker, alive.Take(MaxRows).ToArray(), alive.Length, path);
                }
                JsonFit.Fit(answer, Snapshot.FullBytes);
                return answer;
            }

            if (of.StartsWith("go:", StringComparison.Ordinal))
            {
                string targetName = of.Substring(3);
                var found = GameObject.Find(targetName);
                if (found != null) AddObject(answer, peeker, found, path);
                else answer["why"] = new JsonString("no active GameObject named '" + targetName + "'");
                JsonFit.Fit(answer, Snapshot.FullBytes);
                return answer;
            }

            var type = CallTargets.FindType(of.Replace('/', '+'), AppDomain.CurrentDomain.GetAssemblies(), OffLimits.Why, out string why);
            if (type == null)
                throw ArgReader.Invalid("of", "go:<GameObjectName>, an adapter target, or the full name of a type", why);
            Add(answer, peeker.ReadStatic(type, path));
            JsonFit.Fit(answer, Snapshot.FullBytes);
            return answer;
        }

        static void AddRows(JsonObject answer, Peeker peeker, GameObject[] objects, int count, PeekHop[] path)
        {
            var rows = new JsonArray();
            foreach (var obj in objects)
            {
                var row = new JsonObject();
                AddObject(row, peeker, obj, path);
                rows.Add(row);
            }
            answer["rows"] = rows;
            answer["count"] = new JsonNumber(count);
            if (count > objects.Length) answer["truncated"] = JsonBool.True;
        }

        static void AddObject(JsonObject to, Peeker peeker, GameObject obj, PeekHop[] path)
        {
            to["entity"] = new JsonString(obj.name + "#" + obj.GetInstanceID());
            Add(to, peeker.Read(obj, path));
        }

        static void Add(JsonObject to, JsonObject more)
        {
            foreach (var key in more.Keys) to[key] = more[key];
        }
    }
}
