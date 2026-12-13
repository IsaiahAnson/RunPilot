using System;
using System.Collections.Generic;

namespace RunPilot.Core
{
    /// <summary>Cuts what happens in the game into windows. An edge (a mark, a run's start or its end) closes the open
    /// window and opens the next one, named after the edge, so windows follow each other without a gap. The newest
    /// closed ones stay in memory for whoever asks; the record is the event each one went out as.</summary>
    public sealed class Windows
    {
        /// <summary>The edges that aren't marks. A mark's name has no dot, so it's never taken for one.</summary>
        public const string GameStart = "game.start", RunStart = "run.start", RunEnd = "run.end";

        /// <summary>The closed windows kept in memory at most, and the JSON text they may take together.</summary>
        public const int Keep = 32, KeepChars = 262144;

        readonly Action<JsonWriter> content;
        readonly List<JsonObject> closed = new List<JsonObject>();
        readonly List<int> sizes = new List<int>();
        string name = GameStart;
        double fromT;
        long chars, dropped;

        /// <summary>content writes the members that follow a window's name and edges. The first window opens at t.</summary>
        public Windows(Action<JsonWriter> content, double t)
        {
            this.content = content ?? throw new ArgumentNullException(nameof(content));
            fromT = t;
        }

        /// <summary>Closes the open window at t and returns it as {window, fromT, toT, ...}; the window named next opens at
        /// the same t, even when the closed one's content couldn't be written.</summary>
        public JsonObject Cut(string next, double t)
        {
            try
            {
                var window = Open(t, out int size);
                closed.Add(window);
                sizes.Add(size);
                chars += size;
                while (closed.Count > Keep || (chars > KeepChars && closed.Count > 1))
                {
                    chars -= sizes[0];
                    sizes.RemoveAt(0);
                    closed.RemoveAt(0);
                    dropped++;
                }
                return window;
            }
            finally
            {
                name = next;
                fromT = t;
            }
        }

        /// <summary>Opens a window under this name at t and drops the one that was open: for a counter that was off.</summary>
        public void Start(string opened, double t)
        {
            name = opened;
            fromT = t;
        }

        /// <summary>{open, closed, dropped}: the open window as it stands at now, or null when nothing is counted, the
        /// closed ones still in memory, oldest first, and how many older ones aren't.</summary>
        public void Write(JsonWriter w, double now, bool counting = true)
        {
            w.BeginObject();
            w.Name("open"); w.Value(counting ? Open(now, out _) : null);
            w.Name("closed");
            w.BeginArray();
            foreach (var window in closed) w.Value(window);
            w.EndArray();
            w.Name("dropped"); w.Value(dropped);
            w.EndObject();
        }

        JsonObject Open(double toT, out int size)
        {
            var w = new JsonWriter();
            w.BeginObject();
            w.Name("window"); w.Value(name);
            w.Name("fromT"); w.Value(fromT);
            w.Name("toT"); w.Value(toT);
            content(w);
            w.EndObject();
            string text = w.ToString();
            size = text.Length;
            return (JsonObject)Json.Parse(text);
        }
    }
}
