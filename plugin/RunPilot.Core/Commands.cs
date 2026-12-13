using System;

namespace RunPilot.Core
{
    /// <summary>What a command needs before it starts (PROTOCOL section 4); checked on the main thread when its job
    /// starts, failing with PreconditionFailed.</summary>
    [Flags]
    public enum Needs
    {
        None = 0,
        Title = 1,
        Run = 2,
        Body = 4,
        SinglePlayer = 8,
    }

    /// <summary>One argument of a command, as GET /v1/commands lists it. Type is a free word such as string, int,
    /// number, bool, string[], object or vec3.</summary>
    public sealed class ArgSpec
    {
        public string Name, Type;
        public bool Required;

        /// <summary>Null when the argument has no default.</summary>
        public JsonValue Default;

        /// <summary>Null when any value of the type is allowed.</summary>
        public string[] Enum;
    }

    /// <summary>A command's metadata. The plugin's CommandRegistry pairs it with the factory that runs it.</summary>
    public sealed class CommandDescriptor
    {
        public string Name, Summary;
        public bool Mutates;
        public Needs Needs;

        /// <summary>Null or empty for a command without arguments.</summary>
        public ArgSpec[] Args;

        static readonly (Needs flag, string wire)[] NeedNames =
        {
            (Needs.Title, "title"), (Needs.Run, "run"), (Needs.Body, "body"), (Needs.SinglePlayer, "singlePlayer"),
        };

        /// <summary>One GET /v1/commands entry: {name, summary, mutates, needs:[...], args:{name:{type, required,
        /// default?, enum?}}}. needs lists the set flags in flag order; default and enum appear only when set.</summary>
        public void WriteJson(JsonWriter w)
        {
            w.BeginObject();
            w.Name("name");
            w.Value(Name ?? "");
            w.Name("summary");
            w.Value(Summary ?? "");
            w.Name("mutates");
            w.Value(Mutates);
            w.Name("needs");
            w.BeginArray();
            foreach (var n in NeedNames)
                if ((Needs & n.flag) != 0) w.Value(n.wire);
            w.EndArray();
            w.Name("args");
            w.BeginObject();
            if (Args != null)
            {
                foreach (var a in Args)
                {
                    w.Name(a.Name);
                    w.BeginObject();
                    w.Name("type");
                    w.Value(a.Type ?? "");
                    w.Name("required");
                    w.Value(a.Required);
                    if (a.Default != null)
                    {
                        w.Name("default");
                        w.Value(a.Default);
                    }
                    if (a.Enum != null)
                    {
                        w.Name("enum");
                        w.BeginArray();
                        foreach (var e in a.Enum) w.Value(e);
                        w.EndArray();
                    }
                    w.EndObject();
                }
            }
            w.EndObject();
            w.EndObject();
        }
    }

    /// <summary>The pure decisions the plugin's Router makes about commands.</summary>
    public static class CommandRules
    {
        /// <summary>True for a call of a mutating command, and for job cancel and quit (PROTOCOL sections 4 and 9).
        /// A call of an unknown command (d null) needs none: it answers not_found first.</summary>
        public static bool NeedsLease(RouteId route, CommandDescriptor d)
        {
            switch (route)
            {
                case RouteId.Call: return d != null && d.Mutates;
                case RouteId.JobCancel:
                case RouteId.Quit: return true;
                default: return false;
            }
        }

        /// <summary>The refusal of a call that needs the session lease and names none. data.needsLease is for a caller
        /// that finds out this way: it takes the lease and sends the call again. data.endsWithLease says that the job
        /// goes on only while that lease lives, so its caller can't leave it alone.</summary>
        public static ApiException NoLease(bool endsWithLease = false)
        {
            var data = new JsonObject();
            data["needsLease"] = JsonBool.True;
            if (endsWithLease) data["endsWithLease"] = JsonBool.True;
            return new ApiException(ErrorKind.Conflict, "this call needs the session lease (leaseId)", data: data);
        }
    }
}
