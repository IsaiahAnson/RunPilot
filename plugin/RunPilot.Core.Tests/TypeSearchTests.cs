using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;

namespace RunPilot.Core.Tests
{
    /// <summary>The plugin must not look anything up by going through every loaded type. Most mod profiles carry
    /// MMHOOK_RoR2.dll with its 90,717 types, so one such call takes 20 to 50 s. Three of them in the arming cost every
    /// launch of the largest profile 92 s, for 46 launches, before anyone saw why.</summary>
    [Suite("core")]
    public static class TypeSearchTests
    {
        // The calls that do it, and the Harmony forms that call TypeByName inside.
        static readonly Regex[] Searches =
        {
            new Regex(@"\bTypeByName\b"), new Regex(@"\bAllTypes\b"), new Regex(@"\bGetTypesFromAssembly\b"),
            new Regex(@"\.\s*GetTypes\s*\(\s*\)"), new Regex(@"\bGetExportedTypes\b"), new Regex(@"\b(?:Exported|Defined)Types\b"),
            new Regex(@"\bAccessTools\s*\.\s*\w+\s*\(\s*[$@]*""[^""\n]*:"), new Regex(@"\btypeColon\w*\s*:"),
            new Regex(@"\bCreateWithType\b"), new Regex(@"\bHarmonyPatch\s*\(\s*@?""[^""\n]*""\s*,\s*(?:@?""|nameof\b)"),
        };

        /// <summary>The searches that may stay: the file, the line as it stands, and why it is cheap.</summary>
        static readonly string[][] Allowed =
        {
            new[] { "RunPilot/Watch/WatchSets.cs", "try { types = asm.GetTypes(); }",
                    "only for an entity state no catalog holds, and only in the assemblies StateScan lets through, which leaves MMHOOK out" },
        };

        static readonly string[] NotThePlugin = { "obj", "bin", "out", "RunPilot.Core.Tests" };

        public static void Run()
        {
            Planted();

            string root = MembersTests.Meta("PluginSource");
            var files = root == null || !Directory.Exists(root) ? new List<string>() : Directory
                .EnumerateFiles(root, "*.cs", SearchOption.AllDirectories)
                .Select(f => Path.GetRelativePath(root, f).Replace('\\', '/'))
                .Where(f => !f.Split('/').Intersect(NotThePlugin).Any()).OrderBy(f => f, StringComparer.Ordinal).ToList();
            T.Check("type_search_reads_the_plugin", files.Contains("RunPilot/Plugin.cs") && files.Contains("RunPilot.Guard/GuardPatcher.cs")
                && files.Count > 80, files.Count + " source files found");

            var found = files.SelectMany(f => Find(f, File.ReadAllText(Path.Combine(root, f)))).ToList();
            foreach (var allowed in Allowed)
                T.Equal("type_search_allowed_" + Path.GetFileName(allowed[0]), 1, found.Count(f => IsAllowed(f, allowed)));
            foreach (var f in found.Where(f => !Allowed.Any(a => IsAllowed(f, a))))
                T.Check("type_search " + f.File + ":" + f.Line, false, "`" + f.Text + "` goes through every loaded type. MMHOOK_RoR2.dll alone has "
                    + "90,717, which takes 20 to 50 s a call. Bind a GameMembers row instead: it looks in the row's own assembly only.");
            T.Equal("type_search_none_in_the_plugin", Allowed.Length, found.Count);
        }

        static bool IsAllowed(Hit hit, string[] allowed) { return hit.File == allowed[0] && hit.Text == allowed[1]; }

        sealed class Hit { public string File, Text; public int Line; }

        static readonly Regex StringOrComment = new Regex(
            @"(@""(?:""""|[^""])*""|""(?:\\.|[^""\\\n])*""|'(?:\\.|[^'\\\n])+')|//[^\n]*|/\*.*?\*/", RegexOptions.Singleline);

        /// <summary>The lines of a source file that search, each once. Comments don't count: they may name a search to
        /// say why it isn't used.</summary>
        static List<Hit> Find(string file, string source)
        {
            source = source.Replace("\r\n", "\n");
            string code = StringOrComment.Replace(source, m => m.Groups[1].Success ? m.Value : new string('\n', m.Value.Count(c => c == '\n')));
            var lines = source.Split('\n');
            return Searches.SelectMany(s => s.Matches(code).Cast<Match>())
                .Select(m => code.Take(m.Index).Count(c => c == '\n')).Distinct().OrderBy(n => n)
                .Select(n => new Hit { File = file, Line = n + 1, Text = lines[n].Trim() }).ToList();
        }

        /// <summary>Every way to write one is found, on its own line, and what only looks like one isn't.</summary>
        static void Planted()
        {
            var searches = new[]
            {
                "var t = AccessTools.TypeByName(\"RoR2.Run\");", "foreach (var t in AccessTools.AllTypes()) Use(t);",
                "var all = AccessTools.GetTypesFromAssembly(asm);", "var t = AppDomain.CurrentDomain.GetAssemblies().SelectMany(a => a.GetTypes());",
                "var t = asm.GetExportedTypes();", "var t = asm.DefinedTypes.ToList();", "var t = asm.ExportedTypes;",
                "var m = AccessTools.Method(\"RoR2.Run:Start\");", "var m = AccessTools.DeclaredMethod(\"RoR2.Run:Start\", new Type[0]);",
                "var f = AccessTools . Field( \"RoR2.Run:seed\" );", "var p = AccessTools.PropertyGetter(@\"RoR2.Run:instance\");",
                "var m = AccessTools.Method(typeColonMethodname: name);", "var t = Traverse.CreateWithType(\"RoR2.Run\");",
                "[HarmonyPatch(\"RoR2.Run\", \"Start\")]", "[HarmonyPatch(\"RoR2.Run\", nameof(Run.Start))]",
            };
            foreach (var line in searches)
            {
                var hits = Find("x.cs", "// first\r\n\r\n    " + line + "\r\nint after;\r\n");
                T.Check("type_search_finds " + line, hits.Count == 1 && hits[0].Line == 3 && hits[0].Text == line, hits.Count + " found");
            }
            T.Equal("type_search_over_two_lines", 2, Find("x.cs", "var t = asm\n    .GetTypes ( );").Single().Line);

            var fine = new[]
            {
                "// AccessTools.TypeByName goes through every type", "/* asm.GetTypes()\n asm.DefinedTypes */ int x;",
                "var t = asm.GetType(\"RoR2.Run\", false);", "var t = value.GetType();", "var m = AccessTools.Method(typeof(Run), \"Start\");",
                "[HarmonyPatch(\"Start\")]", "[HarmonyPatch(typeof(Run), \"Start\")]", "[HarmonyPatch(\"Start\", typeof(int))]",
                "var types = row.ParamTypes;", "Log(\"seed: \" + AccessTools.Field(typeof(Run), \"seed\"));",
            };
            foreach (var line in fine) T.Equal("type_search_passes " + line.Replace('\n', ' '), 0, Find("x.cs", line).Count);
            T.Equal("type_search_after_a_url", 1, Find("x.cs", "var u = \"http://x\"; var t = asm.GetTypes();").Count);
        }
    }
}
