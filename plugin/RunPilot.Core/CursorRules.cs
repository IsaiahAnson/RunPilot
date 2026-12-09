namespace RunPilot.Core
{
    /// <summary>The cursor layer's decision: the game may lock or confine the cursor only while a human owns input
    /// and the game window has focus, so Claude's runs never trap his mouse.</summary>
    public static class CursorRules
    {
        /// <summary>The lock mode to apply (0 None, 1 Locked, 2 Confined): wanted when ownerHuman and focused, else 0.</summary>
        public static int Mode(int wanted, bool ownerHuman, bool focused)
        {
            return ownerHuman && focused ? wanted : 0;
        }
    }
}
