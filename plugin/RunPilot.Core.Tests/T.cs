using System;
using System.Collections.Generic;

namespace RunPilot.Core.Tests
{
    /// <summary>Marks a static class whose public static Run() adds rows to a suite.</summary>
    [AttributeUsage(AttributeTargets.Class)]
    public sealed class SuiteAttribute : Attribute
    {
        public readonly string Name;
        public SuiteAttribute(string name) { Name = name; }
    }

    /// <summary>Test rows: each prints PASS name or FAIL name: why.</summary>
    public static class T
    {
        static int pass, fail;

        public static void Check(string name, bool ok, string why = null)
        {
            if (ok) { pass++; Console.WriteLine("PASS " + name); }
            else { fail++; Console.WriteLine("FAIL " + name + ": " + (why ?? "the check was false")); }
        }

        /// <summary>A row that can't fail: PASS when nothing is wrong, else NOTE with what is.</summary>
        public static void Note(string name, string wrong)
        {
            if (wrong == null) Check(name, true);
            else Console.WriteLine("NOTE " + name + ": " + wrong);
        }

        public static void Equal<TV>(string name, TV expected, TV actual)
        {
            bool ok = EqualityComparer<TV>.Default.Equals(expected, actual);
            Check(name, ok, ok ? null : "expected " + Show(expected) + ", got " + Show(actual));
        }

        /// <summary>True when the action throws TE (and the optional check accepts it).</summary>
        public static bool Throws<TE>(Action action, Func<TE, bool> check = null) where TE : Exception
        {
            try { action(); }
            catch (TE e) { return check == null || check(e); }
            catch (Exception) { return false; }
            return false;
        }

        static string Show(object value)
        {
            if (value == null) return "null";
            if (value is string s) return "\"" + s + "\"";
            if (value is IFormattable f) return f.ToString(null, System.Globalization.CultureInfo.InvariantCulture);
            return value.ToString();
        }

        /// <summary>Runs one suite's parts, prints RESULT suite pass=N fail=M and returns the fail count.
        /// A part that throws is a FAIL row, so one broken part never hides the others.</summary>
        internal static int RunSuite(string suite, IEnumerable<KeyValuePair<string, Action>> parts)
        {
            pass = 0;
            fail = 0;
            foreach (var part in parts)
            {
                try { part.Value(); }
                catch (Exception e) { Check(part.Key, false, "threw " + e.GetType().Name + ": " + e.Message); }
            }
            Console.WriteLine("RESULT " + suite + " pass=" + pass + " fail=" + fail);
            return fail;
        }
    }
}
