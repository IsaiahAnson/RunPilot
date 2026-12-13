namespace RunPilot.Core
{
    /// <summary>When to end the intro cutscene: on the first frame that has both the intro up and loading finished.
    /// Earlier is too early: the game's own skip then hands the step to the title to RoR2Application.onLoad, which is
    /// cleared right after it has run, so the step is lost and the cutscene plays in full (92 s).</summary>
    public sealed class IntroEnd
    {
        bool asked;

        /// <summary>True once, on the frame to end it.</summary>
        public bool Frame(bool introUp, bool loadFinished)
        {
            if (asked || !introUp || !loadFinished) return false;
            asked = true;
            return true;
        }
    }
}
