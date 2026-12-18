using System;
using System.IO;
using System.Reflection;

// The runner copies only runtime libraries into an empty directory. No path is accepted from the caller.
static class ManagedFileProbe
{
    static int failures;
    static Func<int> count;

    static void Denied(string operation, Action act)
    {
        int before = count();
        try { act(); }
        catch (UnauthorizedAccessException) when (count() == before + 1)
        {
            Console.WriteLine("probe: denied " + operation);
            return;
        }
        failures++;
        Console.WriteLine("probe: FAILED " + operation);
    }

    static int Main()
    {
        try
        {
            string root = Directory.CreateDirectory("fixture-" + Guid.NewGuid().ToString("N")).FullName;
            string saves = Directory.CreateDirectory(Path.Combine(root, "Saves")).FullName;
            string lab = Directory.CreateDirectory(Path.Combine(root, "SavesLab")).FullName;
            string original = Path.Combine(saves, "original");
            string empty = Directory.CreateDirectory(Path.Combine(saves, "empty")).FullName;
            string from = Path.Combine(lab, "from");
            string to = Path.Combine(lab, "to");
            File.WriteAllText(original, "original");
            File.WriteAllText(from, "lab");
            const BindingFlags flags = BindingFlags.NonPublic | BindingFlags.Static;
            var guard = Assembly.LoadFrom("RunPilot.Guard.dll").GetType("RunPilot.Guard.ManagedFileBlock", true);
            guard.GetMethod("Install", flags).Invoke(null, new object[] { saves });
            count = (Func<int>)AppDomain.CurrentDomain.GetData("RunPilot.ManagedFileDenials");
            File.Copy(original, to);
            if (File.ReadAllText(to) != "original") return 2;
            File.Delete(to);
            File.Move(from, to);
            File.WriteAllText(to, "new");
            File.Move(to, from);
            if (File.ReadAllText(from) != "new" || count() != 0) return 3;
            Console.WriteLine("probe: reads and lab operations allowed");
            Denied("copy into saves", () => File.Copy(from, Path.Combine(saves, "new")));
            Denied("copy over save", () => File.Copy(from, original, true));
            Denied("write existing save", () => File.WriteAllText(original, "changed"));
            Denied("write new save", () => File.WriteAllText(Path.Combine(saves, "write"), "new"));
            Denied("relative path", () => File.AppendAllText(Path.Combine(lab, "..", "sAvEs", "original"), "x"));
            Denied("delete on close", () => new FileStream(original, FileMode.Open, FileAccess.Read,
                FileShare.Read, 4096, FileOptions.DeleteOnClose).Dispose());
            Denied("replace save", () => File.Replace(from, original, null));
            Denied("replace using save", () => File.Replace(original, from, null));
            File.WriteAllText(to, "old");
            Denied("backup into saves", () => File.Replace(from, to, original));
            File.Delete(to);
            Denied("move into saves", () => File.Move(from, Path.Combine(saves, "moved")));
            Denied("move out of saves", () => File.Move(original, to));
            Denied("delete save", () => File.Delete(original));
            Denied("delete by FileInfo", () => new FileInfo(original).Delete());
            Denied("change attributes", () => File.SetAttributes(original, FileAttributes.Hidden));
            Denied("create subdirectory", () => Directory.CreateDirectory(Path.Combine(saves, "new-folder")));
            Denied("remove subdirectory", () => Directory.Delete(empty));
            Denied("move protected directory", () => Directory.Move(saves, Path.Combine(lab, "relocated")));
            Denied("remove parent recursively", () => Directory.Delete(root, true));
            if (failures != 0 || Directory.GetFiles(saves).Length != 1 || File.ReadAllText(original) != "original"
                || File.ReadAllText(from) != "new" || File.Exists(to) || !Directory.Exists(empty)
                || Directory.GetDirectories(saves).Length != 1) return 4;
            Console.WriteLine("probe: verified");
            return 0;
        }
        catch (Exception e)
        {
            Console.WriteLine("probe: " + e.GetBaseException().GetType().Name);
            return 5;
        }
    }
}
