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

            // LIVE A: a clip the game left behind. Rects are (left, top, right, bottom) in screen pixels; the client
            // rects and clips below are the ones the watcher recorded on his PC.
            int[] full = { -3840, 0, 2560, 1611 };
            int[] client = { -1912, 179, -632, 899 };
            T.Check("clip_confined_is_games", CursorRules.ClipIsGames(new[] { -1912, 179, -632, 899 }, client, full));
            T.Check("clip_locked_center_is_games", CursorRules.ClipIsGames(new[] { -1272, 539, -1272, 539 }, client, full));
            T.Check("clip_point_on_edge_is_games", CursorRules.ClipIsGames(new[] { -632, 899, -632, 899 }, client, full));
            T.Check("clip_free_isnt", !CursorRules.ClipIsGames(full, client, full));
            T.Check("clip_point_outside_isnt", !CursorRules.ClipIsGames(new[] { -631, 899, -631, 899 }, client, full));
            T.Check("clip_other_window_isnt", !CursorRules.ClipIsGames(new[] { 0, 0, 1280, 720 }, client, full));
            T.Check("clip_inside_but_smaller_isnt", !CursorRules.ClipIsGames(new[] { -1800, 200, -700, 800 }, client, full));
            T.Check("clip_clamped_to_screen_is_games", CursorRules.ClipIsGames(new[] { -3840, 100, -3000, 820 }, new[] { -3900, 100, -3000, 820 }, full));
            T.Check("clip_no_window_isnt", !CursorRules.ClipIsGames(new[] { -1272, 539, -1272, 539 }, null, full));
            T.Check("clip_bad_rect_isnt", !CursorRules.ClipIsGames(new[] { 1, 2 }, client, full));
            int[] point = { -1272, 539, -1272, 539 };
            var history = new CursorRules.ClipHistory();
            T.Check("existing_clip_on_arm", !history.Observe(point, full, true, true));
            history.Observe(full, full, false, false);
            history.Observe(point, full, false, false);
            T.Check("window_moved_over_existing_lock", !history.Observe((int[])point.Clone(), full, true, true));
            history.Observe(full, full, false, false);
            T.Check("new_background_clip_deferred", !history.Observe(point, full, true, false));
            T.Check("foreground_change_not_ownership", !history.Observe(point, full, true, true));
            T.Check("replacement_foreground_confine", history.Observe(client, full, true, true));
            T.Check("no_release_after_switch", !history.Observe(client, full, true, false));
            history.Observe(full, full, false, true);
            T.Check("relock_after_free", history.Observe(point, full, true, true));
        }
    }
}
