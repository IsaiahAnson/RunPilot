using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;

namespace RunPilot.Core.Tests
{
    /// <summary>The one number changed in RoR2BepInExPack's two scans: what it stands for, where it counts, and when it
    /// is left alone.</summary>
    [Suite("core")]
    public static class OwnMembersTests
    {
        const BindingFlags Everything = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;

        public static void Run()
        {
            T.Equal("own_members_all", (int)Everything, OwnMembers.All);
            T.Equal("own_members_own", (int)(Everything | BindingFlags.DeclaredOnly), OwnMembers.Own);

            // The scan as the pack does it, over a made-up mod: with a type's own members only, it finds the same marks in
            // the same order, and has fewer members to look at.
            var types = new[] { typeof(Commands), typeof(MoreCommands), typeof(Plain) };
            var all = Scan(types, OwnMembers.All);
            var own = Scan(types, OwnMembers.Own);
            T.Equal("own_members_finds_the_same", "Commands.Give Commands.Hidden Commands.count MoreCommands.Take", string.Join(" ", own.marks));
            T.Equal("own_members_in_the_same_order", string.Join(" ", all.marks), string.Join(" ", own.marks));
            T.Check("own_members_looks_at_fewer", own.looked * 2 < all.looked, own.looked + " of " + all.looked);

            // The number counts only where it is handed to a call on a type, and each such place is found once.
            T.Equal("own_members_one_ask", "GetMembers", Asks("ldarg", "60", "Type.GetMembers", "ret"));
            T.Equal("own_members_two_asks", "GetFields, GetMethods", Asks("60", "Type.GetFields", "stloc", "60", "Type.GetMethods"));
            T.Equal("own_members_another_60", "GetMembers", Asks("60", "new List", "60", "60", "Type.GetMembers"));
            T.Equal("own_members_other_flags", "", Asks("62", "Type.GetMembers", "-1", "Type.GetFields"));
            T.Equal("own_members_last_step", "", Asks("ldarg", "60"));
            T.Equal("own_members_no_code", "", Asks());
            var code = new[] { "60", "new List", "60", "Type.GetMembers" }.Select(s => new Step { Does = s }).ToList();
            foreach (var ask in Find(code)) ask.Key.Does = "62";
            T.Equal("own_members_changes_the_flags", "60 new List 62 Type.GetMembers", string.Join(" ", code.Select(s => s.Does)));

            // A pack that asks in another way is one nobody has tried this on, so it is left as it is, with the reason.
            T.Equal("own_members_as_expected", null, OwnMembers.Wrong(Find(Code("60", "Type.GetMembers")), "GetMembers"));
            T.Equal("own_members_changed", "asks a type for everything with GetMembers, GetEvents, not GetMembers",
                OwnMembers.Wrong(Find(Code("60", "Type.GetMembers", "60", "Type.GetEvents")), "GetMembers"));
            T.Equal("own_members_mended", "asks a type for everything with nothing, not GetMembers",
                OwnMembers.Wrong(Find(Code("62", "Type.GetMembers")), "GetMembers"));
        }

        sealed class Step { public string Does; }

        static List<Step> Code(params string[] steps) { return steps.Select(s => new Step { Does = s }).ToList(); }

        static List<KeyValuePair<Step, string>> Find(List<Step> code)
        {
            return OwnMembers.Asks(code, s => s.Does == OwnMembers.All.ToString(), s => s.Does.StartsWith("Type.") ? s.Does.Substring(5) : null);
        }

        static string Asks(params string[] steps) { return string.Join(", ", Find(Code(steps)).Select(a => a.Value)); }

        static (List<string> marks, int looked) Scan(Type[] types, int flags)
        {
            var marks = new List<string>();
            int looked = 0;
            foreach (var type in types)
                foreach (var member in type.GetMembers((BindingFlags)flags))
                {
                    looked++;
                    if (member.GetCustomAttributes(false).Any(a => a is MarkAttribute)) marks.Add(type.Name + "." + member.Name);
                }
            return (marks, looked);
        }

        sealed class MarkAttribute : Attribute { }

        class Commands
        {
            [Mark] public static void Give() { }
            [Mark] static void Hidden() { }
            [Mark] protected static int count = 0;
            public int One = 1, Two = 2, Three = 3, Four = 4;
            public virtual void Update() { }
        }

        class MoreCommands : Commands
        {
            [Mark] static void Take() { }
            public override void Update() { count++; }
        }

        class Plain : MoreCommands { }
    }
}
