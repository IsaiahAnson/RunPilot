using System.Linq;
using static RunPilot.Core.Tests.T;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class CommandsTests
    {
        public static void Run()
        {
            // needs: four distinct bits, and Body shares none with Title or Run.
            T.Equal("needs_values", "1,2,4,8", string.Join(",", new[] { Needs.Title, Needs.Run, Needs.Body, Needs.SinglePlayer }.Select(n => ((int)n).ToString())));
            T.Check("commands_needs_flags", (Needs.Body & (Needs.Title | Needs.Run)) == Needs.None && (int)Needs.None == 0
                && (Needs.SinglePlayer & (Needs.Title | Needs.Run | Needs.Body)) == Needs.None);

            // the GET /v1/commands entry: needs as names in flag order, args by name; default and enum only when set.
            var stateGet = new CommandDescriptor
            {
                Name = "state.get", Summary = "the snapshot", Mutates = false, Needs = Needs.Body | Needs.Run,
                Args = new[]
                {
                    new ArgSpec { Name = "sections", Type = "string[]" },
                    new ArgSpec { Name = "detail", Type = "string", Default = new JsonString("brief"), Enum = new[] { "brief", "full" } },
                },
            };
            T.Equal("argspec_to_json",
                "{\"name\":\"state.get\",\"summary\":\"the snapshot\",\"mutates\":false,\"needs\":[\"run\",\"body\"],"
                + "\"args\":{\"sections\":{\"type\":\"string[]\",\"required\":false},"
                + "\"detail\":{\"type\":\"string\",\"required\":false,\"default\":\"brief\",\"enum\":[\"brief\",\"full\"]}}}",
                Write(stateGet));

            var all = new CommandDescriptor
            {
                Name = "x", Summary = "s", Mutates = true, Needs = Needs.SinglePlayer | Needs.Body | Needs.Run | Needs.Title,
                Args = new[] { new ArgSpec { Name = "line", Type = "string", Required = true }, new ArgSpec { Name = "n", Type = "int", Default = new JsonNumber(0) } },
            };
            T.Equal("argspec_all_needs_required",
                "{\"name\":\"x\",\"summary\":\"s\",\"mutates\":true,\"needs\":[\"title\",\"run\",\"body\",\"singlePlayer\"],"
                + "\"args\":{\"line\":{\"type\":\"string\",\"required\":true},\"n\":{\"type\":\"int\",\"required\":false,\"default\":0}}}",
                Write(all));

            // no needs and no args: an empty list and an empty object; a missing summary is "".
            T.Equal("argspec_empty", "{\"name\":\"game.status\",\"summary\":\"\",\"mutates\":false,\"needs\":[],\"args\":{}}",
                Write(new CommandDescriptor { Name = "game.status" }));

            // the lease: mutating calls, job cancel and quit need it; nothing else does.
            var mut = new CommandDescriptor { Name = "money.set", Mutates = true };
            var ro = new CommandDescriptor { Name = "state.get", Mutates = false };
            T.Check("lease_required_for_mutation", CommandRules.NeedsLease(RouteId.Call, mut) && !CommandRules.NeedsLease(RouteId.Call, ro));
            T.Check("lease_required_cancel_quit", CommandRules.NeedsLease(RouteId.JobCancel, null) && CommandRules.NeedsLease(RouteId.Quit, null)
                && CommandRules.NeedsLease(RouteId.JobCancel, ro) && CommandRules.NeedsLease(RouteId.Quit, ro));
            var reads = new[] { RouteId.Hello, RouteId.Health, RouteId.Commands, RouteId.Job, RouteId.Events, RouteId.Logs, RouteId.Lease, RouteId.Capture };
            T.Check("lease_not_for_reads", reads.All(r => !CommandRules.NeedsLease(r, mut) && !CommandRules.NeedsLease(r, ro) && !CommandRules.NeedsLease(r, null)));
            T.Check("lease_call_unknown_command", !CommandRules.NeedsLease(RouteId.Call, null));

            // its refusal has a flag of its own: a caller finds out that way, takes the lease and sends the call again.
            T.Equal("lease_refusal", "{\"ok\":false,\"error\":{\"kind\":\"conflict\",\"message\":\"this call needs the session lease (leaseId)\","
                + "\"retryable\":false,\"data\":{\"needsLease\":true}}}", ApiErrors.Envelope(CommandRules.NoLease()));
            T.Equal("lease_refusal_ends_with_it", "{\"needsLease\":true,\"endsWithLease\":true}", Json(CommandRules.NoLease(true).Data));
        }

        static string Json(JsonValue value)
        {
            var w = new JsonWriter();
            w.Value(value);
            return w.ToString();
        }

        static string Write(CommandDescriptor d)
        {
            var w = new JsonWriter();
            d.WriteJson(w);
            return w.ToString();
        }
    }
}
