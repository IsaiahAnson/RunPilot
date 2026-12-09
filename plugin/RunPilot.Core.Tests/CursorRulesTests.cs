namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class CursorRulesTests
    {
        public static void Run()
        {
            // 0 None, 1 Locked, 2 Confined: the game's wish only while a human owns input and the window has focus.
            T.Equal("cursor_human_focused", 1, CursorRules.Mode(1, true, true));
            T.Equal("cursor_human_unfocused", 0, CursorRules.Mode(1, true, false));
            T.Equal("cursor_claude_focused", 0, CursorRules.Mode(1, false, true));
            T.Equal("cursor_claude_unfocused", 0, CursorRules.Mode(2, false, false));
            T.Equal("cursor_confined_human", 2, CursorRules.Mode(2, true, true));
            T.Equal("cursor_none_human", 0, CursorRules.Mode(0, true, true));
        }
    }
}
