using RunPilot.Core;
using UnityEngine;

namespace RunPilot
{
    /// <summary>The cursor layer's replacement for the game's two Cursor.lockState writes: the game may lock or
    /// confine the cursor only while a human owns input and the window has focus, so it never traps the mouse
    /// while Claude or the autopilot plays, or while the game sits in the background.</summary>
    public static class CursorShim
    {
        public static void SetLockState(CursorLockMode wanted)
        {
            Cursor.lockState = (CursorLockMode)CursorRules.Mode((int)wanted, RunPilotState.Owner == InputOwner.Human, Application.isFocused);
        }
    }
}
