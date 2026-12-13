using System;
using System.Linq;
using RoR2;
using RoR2.CharacterAI;
using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>state.peek (PROTOCOL section 4.3): a field of a body's components, or a static field of a type. The walk and its
    /// rules are Peeker's; this finds where it starts and answers for the engine.</summary>
    internal static class Peek
    {
        /// <summary>The most bodies in one answer.</summary>
        const int MaxRows = 20;

        static readonly char[] OfATypeName = { '.', '+', '/' };

        sealed class World : IPeekWorld
        {
            /// <summary>A Transform stands for its game object: the game points at a body's model with one.</summary>
            public object[] Parts(object value)
            {
                var o = value as GameObject ?? (value as Transform)?.gameObject;
                return o?.GetComponents<Component>();
            }

            public bool Named(object value, out string name)
            {
                var o = value as UnityEngine.Object;
                name = o == null ? null : o.name;                   // Unity's ==: true for one that was destroyed, too
                return !(o is null);
            }

            public string Called(object part)
            {
                switch (part)
                {
                    case EntityStateMachine m: return m.customName;
                    case GenericSkill s: return s.skillName;
                    case AISkillDriver d: return d.customName;
                    case HitBoxGroup h: return h.groupName;
                    default: return null;
                }
            }

            public string OffLimits(Type type) { return Core.OffLimits.Why(type); }

            public string NotReady(Type type) { return StaticInit.WhyNot(type); }
        }

        /// <summary>of names the player, several bodies the way state.sample's targets do, or a type. Only several bodies are
        /// answered in rows, whatever their number is.</summary>
        public static JsonValue Read(string of, PeekHop[] path)
        {
            var peeker = new Peeker(new World(), RunPilotState.Session?.Token, Environment.GetFolderPath(Environment.SpecialFolder.UserProfile));
            var answer = new JsonObject();
            answer["t"] = new JsonNumber(Math.Round(Events.T, 3));
            Type type = null;
            var target = of.IndexOfAny(OfATypeName) < 0 ? Bodies(of, out type) : null;
            if (target == null) Add(answer, peeker.ReadStatic(type ?? Find(of), path));
            else
            {
                var bodies = target.Bodies().Where(b => b != null).ToList();
                if (of != "player") AddRows(answer, peeker, bodies.Take(MaxRows).ToArray(), bodies.Count, path);
                else if (bodies.Count > 0) AddBody(answer, peeker, bodies[0], path);
                else answer["why"] = new JsonString("there is no player body");
            }
            JsonFit.Fit(answer, Snapshot.FullBytes);
            return answer;
        }

        /// <summary>Who a name without a dot means; null with the type when it is no target but a type without a namespace.</summary>
        static Sampler.Target Bodies(string of, out Type type)
        {
            type = null;
            try { return Sampler.Resolve(of, "of"); }
            catch (ApiException)
            {
                type = CallTargets.FindType(of, AppDomain.CurrentDomain.GetAssemblies(), OffLimits.Why, out _);
                if (type == null) throw;
                return null;
            }
        }

        static Type Find(string of)
        {
            var type = CallTargets.FindType(of.Replace('/', '+'), AppDomain.CurrentDomain.GetAssemblies(), OffLimits.Why, out string why);
            return type ?? throw ArgReader.Invalid("of", "player, enemies, allies, a spawn group, a body name or the full name of a type", why);
        }

        static void AddRows(JsonObject answer, Peeker peeker, CharacterBody[] bodies, int count, PeekHop[] path)
        {
            var rows = new JsonArray();
            foreach (var body in bodies)
            {
                var row = new JsonObject();
                AddBody(row, peeker, body, path);
                rows.Add(row);
            }
            answer["rows"] = rows;
            answer["count"] = new JsonNumber(count);
            if (count > bodies.Length) answer["truncated"] = JsonBool.True;
        }

        static void AddBody(JsonObject to, Peeker peeker, CharacterBody body, PeekHop[] path)
        {
            string name = BodyCatalog.GetBodyName(body.bodyIndex);
            to["entity"] = new JsonString((string.IsNullOrEmpty(name) ? EventHooks.Clean(body.name) : name) + "#" + body.netId.Value);
            Add(to, peeker.Read(body.gameObject, path));
        }

        static void Add(JsonObject to, JsonObject more)
        {
            foreach (var key in more.Keys) to[key] = more[key];
        }
    }
}
