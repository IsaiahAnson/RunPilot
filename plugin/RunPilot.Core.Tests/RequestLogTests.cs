using System;

namespace RunPilot.Core.Tests
{
    [Suite("core")]
    public static class RequestLogTests
    {
        public static void Run()
        {
            // A caller whose answer was lost sends the call again with the same requestId. The game answers with
            // the first call's job instead of running the command a second time.
            var log = new RequestLog<string>(3);
            bool other;
            T.Check("request_log_unknown", log.Find("a1", "item.give", out other) == null && !other);
            log.Remember("a1", "item.give", "j1");
            T.Equal("request_log_repeat_finds_the_job", "j1", log.Find("a1", "item.give", out other));
            T.Check("request_log_repeat_same_command", !other);
            T.Check("request_log_other_command", log.Find("a1", "money.set", out other) == null && other);
            T.Check("request_log_ids_are_case_sensitive", log.Find("A1", "item.give", out other) == null && !other);

            // Only the newest ones are kept.
            log.Remember("b2", "x", "j2");
            log.Remember("c3", "x", "j3");
            log.Remember("d4", "x", "j4");
            T.Check("request_log_oldest_dropped", log.Find("a1", "item.give", out other) == null && !other);
            T.Equal("request_log_newest_kept", "j4", log.Find("d4", "x", out other));
            T.Equal("request_log_second_kept", "j2", log.Find("b2", "x", out other));

            // Remembering an id again keeps the first job: the first call is the one that ran.
            log.Remember("d4", "x", "j9");
            T.Equal("request_log_first_job_wins", "j4", log.Find("d4", "x", out other));
            T.Equal("request_log_still_three", "j2", log.Find("b2", "x", out other));

            T.Check("request_log_capacity", T.Throws<ArgumentOutOfRangeException>(() => new RequestLog<string>(0)));

            T.Check("request_id_ok", RequestId.Valid("a1B2-c3_d4") && RequestId.Valid(new string('a', 64)));
            var bad = new[] { "", new string('a', 65), "a b", "a/b", "é1", "a\n", null };
            for (int i = 0; i < bad.Length; i++)
                T.Check("request_id_bad_" + i, !RequestId.Valid(bad[i]));
        }
    }
}
