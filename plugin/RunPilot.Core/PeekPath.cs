using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>One name of a state.peek path, and what stands in brackets after it.</summary>
    public sealed class PeekHop
    {
        public readonly string Name;
        public readonly string[] Keys;

        public PeekHop(string name, string[] keys)
        {
            Name = name;
            Keys = keys;
        }
    }

    /// <summary>A path for state.peek: names joined by dots, each with any number of [keys] after it, such as
    /// EntityStateMachine[Body].state or grid[0][2].x. A key may hold dots and spaces, a name neither.</summary>
    public static class PeekPath
    {
        /// <summary>The most names and keys together, and the longest text.</summary>
        public const int MaxSteps = 8, MaxChars = 300;

        static readonly string Want = "names joined by dots, with [name] or [number] after one, such as EntityStateMachine[Body].state; at most "
            + MaxSteps + " steps";

        public static PeekHop[] Parse(string path)
        {
            if (string.IsNullOrEmpty(path)) throw Bad("it's empty");
            if (path.Length > MaxChars) throw Bad("it's longer than " + MaxChars + " characters");
            var hops = new List<PeekHop>();
            int at = 0, steps = 0;
            while (true)
            {
                string name = Take(path, ref at);
                if (name.Length == 0) throw Bad("a name is missing at character " + (at + 1));
                if (name.IndexOf(' ') >= 0) throw Bad("there is a space in '" + name + "'");
                var keys = new List<string>();
                while (at < path.Length && path[at] == '[') keys.Add(Key(path, ref at));
                hops.Add(new PeekHop(name, keys.ToArray()));
                steps += 1 + keys.Count;
                if (at == path.Length) break;
                if (path[at] != '.') throw Bad("a dot is missing at character " + (at + 1));
                at++;
            }
            if (steps > MaxSteps) throw Bad("it has " + steps + " steps");
            return hops.ToArray();
        }

        /// <summary>The text up to the next dot or bracket.</summary>
        static string Take(string path, ref int at)
        {
            int end = path.IndexOfAny(new[] { '.', '[', ']' }, at);
            if (end < 0) end = path.Length;
            string name = path.Substring(at, end - at);
            at = end;
            return name;
        }

        static string Key(string path, ref int at)
        {
            int end = path.IndexOf(']', at);
            string key = end < 0 ? "" : path.Substring(at + 1, end - at - 1);
            if (key.Length == 0 || key.IndexOf('[') >= 0) throw Bad("the bracket at character " + (at + 1) + " holds no name or number");
            at = end + 1;
            return key;
        }

        static ApiException Bad(string why) { return ArgReader.Invalid("path", Want, why); }
    }
}
