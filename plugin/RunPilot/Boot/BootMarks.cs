using System;
using RunPilot.Core;

namespace RunPilot
{
    /// <summary>Writes the start's moments as boot.mark events, so the bridge can tell which part of a slow start was
    /// slow. It only reads what the start keeps anyway.</summary>
    internal static class BootMarks
    {
        static readonly BootMoments moments = new BootMoments(name => Events.Emit("boot.mark", w => { w.Name("name"); w.Value(name); }));

        // Kept as fields, so the pump's every frame allocates nothing.
        static readonly Func<bool> loaded = () => GameReads.LoadFinished(), lateSteps = () => Shortcuts.LateStepsDone,
            logbook = () => Shortcuts.LogbookBuilt, title = () => Readiness.Stage() == "title", assets = () => Shortcuts.AssetsCounted;

        /// <summary>Called every frame by the pump, after the start's own work for that frame.</summary>
        public static void Frame()
        {
            moments.Once(BootMoments.Loaded, loaded);
            moments.Once(BootMoments.LateSteps, lateSteps);
            moments.Once(BootMoments.Logbook, logbook);
            moments.Once(BootMoments.Title, title);
            moments.Once(BootMoments.Assets, assets);
        }

        public static void Now(string name) { moments.Now(name); }
    }
}
