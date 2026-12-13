using System;
using System.Collections;

namespace RunPilot.Core
{
    /// <summary>Keeps a setting that operations swap while they run. Each one notes what it finds, sets its own and puts
    /// back what it noted. That is right only when the first to start is the last to end: side by side, they leave one of
    /// their own behind. So what was there before the first of them is put back after the last.</summary>
    public sealed class PutBack<T> where T : class
    {
        readonly Func<T> read;
        readonly Action<T> write;
        readonly Func<T, bool> theirs;
        T before;
        int running;

        /// <param name="theirs">Whether a value is one the operations set. Any other is there because somebody wants it,
        /// and stays.</param>
        public PutBack(Func<T> read, Action<T> write, Func<T, bool> theirs)
        {
            this.read = read;
            this.write = write;
            this.theirs = theirs;
        }

        /// <summary>The same steps one for one. Several may be under way next to each other; until the last of them is
        /// through, the setting is left to the operations.</summary>
        public IEnumerator Around(IEnumerator steps)
        {
            if (running++ == 0) before = read();
            try
            {
                while (steps.MoveNext()) yield return steps.Current;
            }
            finally
            {
                if (--running == 0 && theirs(read())) write(before);
            }
        }
    }
}
