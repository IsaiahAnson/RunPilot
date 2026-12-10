namespace RunPilot.Core
{
    public static class Tokens
    {
        /// <summary>Compares without stopping at the first difference, so the time taken says nothing about where
        /// a wrong token differs. Null never matches, not even another null.</summary>
        public static bool FixedTimeEquals(string a, string b)
        {
            if (a == null || b == null) return false;
            int diff = a.Length ^ b.Length;
            int n = a.Length > b.Length ? a.Length : b.Length;
            for (int i = 0; i < n; i++)
            {
                int x = i < a.Length ? a[i] : 0;
                int y = i < b.Length ? b[i] : 0;
                diff |= x ^ y;
            }
            return diff == 0;
        }

        /// <summary>True when s is exactly `length` base64url characters (A-Z, a-z, 0-9, '-', '_') with no padding:
        /// 43 for a session token (32 random bytes), 22 for a nonce (16 random bytes).</summary>
        public static bool IsWellFormed(string s, int length = 43)
        {
            if (s == null || s.Length != length) return false;
            foreach (char c in s)
            {
                bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-' || c == '_';
                if (!ok) return false;
            }
            return true;
        }
    }
}
