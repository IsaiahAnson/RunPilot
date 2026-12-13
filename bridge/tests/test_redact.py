"""Redaction (plan Task 26): what the context reads, what text() replaces, and the repo's redact check."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runpilot import redact
from tests import fixtures

REPO = Path(__file__).resolve().parents[2]
USER = "Fakeuser"
ID3 = "12345"
ID64 = str(76561197960265728 + 12345)
TOKEN = "tok-" + "A1b2C3d4" * 5
LOGINUSERS = '''"users"
{
\t"%s"
\t{
\t\t"AccountName"\t\t"fakeaccount"
\t\t"PersonaName"\t\t"%s"
\t\t"MostRecent"\t\t"1"
\t}
\t"76561190000000001"
\t{
\t\t"AccountName"\t\t"other"
\t\t"PersonaName"\t\t"Somebody Else"
\t}
}
'''


def make(test, persona="Night Owl", profiles=("Fake Player", "Second Slot")):
    """A fake world whose home is <tmp>/Users/Fakeuser, with a Steam persona, game profiles and one run token."""
    tmp = Path(tempfile.mkdtemp(prefix="rp-redact-"))
    test.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
    home = tmp / "Users" / USER
    over = dict(USERPROFILE=str(home), APPDATA=str(home / "AppData" / "Roaming"),
                LOCALAPPDATA=str(home / "AppData" / "Local"), TEMP=str(home / "AppData" / "Local" / "Temp"))
    env = fixtures.world_env(tmp, USERNAME=USER, **over)
    paths = fixtures.make_world(tmp, **over)
    fixtures.put(paths.loginusers, (LOGINUSERS % (ID64, persona)).encode("utf-8"))
    folder = paths.remote_dir / "UserProfiles"
    for old in folder.glob("*.xml"):
        old.unlink()
    for i, name in enumerate(profiles + ("RunPilot Test",)):
        fixtures.put(folder / ("p%d.xml" % i), fixtures.HIS_XML.replace(b"Fake Player", name.encode("utf-8")))
    fixtures.put(paths.game_dir / "Risk of Rain 2_Data" / "StreamingAssets" / "Language" / "en" / "Items.json",
                 json.dumps({"strings": {"ITEM_HOOF_NAME": "Paul's Goat Hoof", "X": "Gain a Commando ally."}}).encode())
    fixtures.put(paths.lab_root / "runs" / "20261209-101500-demo" / "run.json", json.dumps({"token": TOKEN}).encode())
    return tmp, home, env, paths


class ContextTests(unittest.TestCase):
    def test_context_reads_the_values(self):
        _, home, env, paths = make(self)
        ctx = redact.Context.load(paths, env)
        self.assertEqual((ctx.home, ctx.user, ctx.ids), (str(home), USER, (ID3, ID64)))
        self.assertEqual(ctx.personas, ("Night Owl",))
        self.assertEqual(sorted(ctx.profiles), ["Fake Player", "Second Slot"])       # not RunPilot Test
        self.assertEqual(ctx.tokens, (TOKEN,))

    def test_without_a_user_name_the_home_folder_has_it(self):
        _, _, env, paths = make(self)
        self.assertEqual(redact.Context.load(paths, dict(env, USERNAME="another.name")).user, "another.name")
        self.assertEqual(redact.Context.load(paths, dict(env, USERNAME="")).user, USER)

    def test_context_drops_short_and_public_names(self):
        _, _, env, paths = make(self, persona="mentalize", profiles=("A", "ab", "Zed", "Fiver"))
        ctx = redact.Context.load(paths, env)
        self.assertEqual(ctx.personas, ())
        self.assertEqual(ctx.profiles, ("Fiver",))

    def test_redact_context_drops_game_words(self):
        _, _, env, paths = make(self, profiles=("commando", "Goat", "Goatherd"))
        ctx = redact.Context.load(paths, env)
        self.assertEqual(ctx.profiles, ("Goatherd",))

    def test_a_world_without_steam_files_still_loads(self):
        _, _, env, paths = make(self)
        paths.loginusers.unlink()
        ctx = redact.Context.load(paths, env)
        self.assertEqual(ctx.personas, ())
        self.assertEqual(ctx.ids, (ID3, ID64))


class TextTests(unittest.TestCase):
    def setUp(self):
        _, self.home, env, paths = make(self)
        self.ctx = redact.Context.load(paths, env)

    def r(self, s):
        return redact.text(s, self.ctx)

    def test_redaction_removes_personal_ids(self):
        home = str(self.home)
        s = ("log at %s\\AppData\\x.log and %s/y and %s; steam [U:1:%s] %s; mail someone@example.com; "
             "UserProfile Fake Player loaded; hello Night Owl; slot Second Slot"
             % (home, home.replace("\\", "/").upper(), home.replace("\\", "\\\\"), ID3, ID64))
        out = self.r(s)
        for gone in (home, home.replace("\\", "/"), USER, USER.lower(), ID3, ID64, "example.com", "Fake Player",
                     "Night Owl", "Second Slot"):
            self.assertNotIn(gone.casefold(), out.casefold(), gone)
        self.assertIn("%USERPROFILE%\\AppData\\x.log", out)
        self.assertIn("%USERPROFILE%/y", out)
        self.assertIn("<profile name>", out)
        self.assertIn("<steam name>", out)

    def test_redaction_replaces_run_tokens(self):
        self.assertEqual(self.r("Authorization: Bearer %s." % TOKEN), "Authorization: Bearer <token>.")

    def test_user_name_replaced_only_as_word(self):
        self.assertEqual(self.r(r"D:\Users\FAKEUSER\x"), r"D:\Users\<user>\x")
        self.assertEqual(self.r("C--Users-fakeuser-Projects"), "C--Users-<user>-Projects")
        self.assertEqual(self.r("ask fakeuser about it"), "ask <user> about it")
        keep = "https://github.com/FakeuserAnson/Repo/issues/3 by FakeuserAnson"
        self.assertEqual(self.r(keep), keep)

    def test_a_url_encoded_home_path_is_replaced(self):
        from urllib.parse import quote
        home = str(self.home)
        for enc in (quote(home, safe=""), quote(home.replace("\\", "/"), safe=""), quote(home, safe="").lower(),
                    quote(home, safe=":")):
            out = self.r("GET /open?file=%s%%5Cnotes.txt done" % enc)
            self.assertNotIn(USER.casefold(), out.casefold(), enc)
            self.assertIn("%USERPROFILE%", out, enc)
            self.assertEqual(redact.find("file=%s%%2Fa" % enc, self.ctx), ["home path"], enc)
        self.assertEqual(self.r("D%3A%5CUsers%5CFAKEUSER%5Cx"), "D%3A%5CUsers%5C<user>%5Cx")
        self.assertEqual(redact.find("D%3A%5CUsers%5Cfakeuser%5Cx", self.ctx), ["user name"])

    def test_a_url_encoded_home_with_other_characters_is_replaced(self):
        from urllib.parse import quote, quote_plus
        ctx = redact.Context(home="C:\\Users\\Ren\u00e9e O'Fake", user="Ren\u00e9e O'Fake", ids=(), personas=(),
                             profiles=(), tokens=())
        for enc in (quote(ctx.home, safe=""), quote(ctx.home, safe="").lower(), quote_plus(ctx.home),
                    quote(ctx.home.replace("\\", "/"), safe="/:")):
            out = redact.text("GET /open?file=%s%%5Cnotes.txt done" % enc, ctx)
            self.assertIn("%USERPROFILE%", out, enc)
            for part in ("Ren", "A9e", "a9e", "Fake"):
                self.assertNotIn(part, out, enc)
            self.assertEqual(redact.find("file=%s%%2Fa" % enc, ctx), ["home path"], enc)
        name = quote(ctx.user, safe="")
        self.assertEqual(redact.text("D%%3A%%5CUsers%%5C%s%%5Cx" % name, ctx), "D%3A%5CUsers%5C<user>%5Cx")
        self.assertEqual(redact.find("owner=%s&x=1" % quote_plus(ctx.user), ctx), ["user name"])

    def test_redacting_twice_changes_nothing(self):
        # Names that are also words of the placeholders: a second pass must not wrap a placeholder again.
        ctx = redact.Context(home="C:\\Users\\user", user="user", ids=(), personas=("name", "token"),
                             profiles=("steam", "profile", "USERPROFILE"), tokens=("abc123tok",))
        s = "C:\\Users\\user\\x by user, name and steam; profile token abc123tok; USERPROFILE"
        once = redact.text(s, ctx)
        self.assertEqual(once, "%USERPROFILE%\\x by <user>, <steam name> and <profile name>; <profile name> "
                               "<steam name> <token>; <profile name>")
        self.assertEqual(redact.text(once, ctx), once)
        self.assertEqual(redact.text(redact.text(once, ctx), ctx), once)
        self.assertEqual(redact.find(once, ctx), [])

    def test_names_match_whole_words_only(self):
        self.assertEqual(self.r("Night Owls and a Fake Players' club"), "Night Owls and a Fake Players' club")
        self.assertEqual(self.r("ids 123456 and 912345 stay"), "ids 123456 and 912345 stay")

    def test_find_names_kinds_not_text(self):
        home = str(self.home)
        self.assertEqual(redact.find("x %s\\a fakeuser %s Night Owl Fake Player %s" % (home, ID64, TOKEN), self.ctx),
                         ["home path", "user name", "steam id", "steam name", "profile name", "run token"])
        self.assertEqual(redact.find("nothing here", self.ctx), [])
        self.assertEqual(redact.find("see %s/notes.txt" % home, self.ctx), ["home path"], "one hit, not two, for a home path")
        self.assertEqual(redact.find("Fake Player", self.ctx, allow={"fake player"}), [])


    def test_a_plugin_guid_at_version_is_not_an_email(self):
        out = self.r("plugins com.x.Mod@1.2.3, com.Other.Thing@0.10.0-beta; mail someone@example.com")
        self.assertIn("com.x.Mod@1.2.3", out)
        self.assertIn("com.Other.Thing@0.10.0-beta", out)
        self.assertNotIn("example.com", out)


class LazyTests(unittest.TestCase):
    """Lazy gives text() what Context.load gives it, and reads the slow parts only when a text calls for them."""

    def setUp(self):
        _, self.home, self.env, self.paths = make(self, profiles=("Fake Player", "Second Slot", "commando"))
        self.full = redact.Context.load(self.paths, self.env)
        self.lazy = redact.Lazy(lambda: self.paths, self.env)

    def test_it_cleans_the_same(self):
        home = str(self.home)
        for s in ("nothing here", "", "see %s\\x.log" % home, "ask %s" % USER, "Night Owl and Fake Player",
                  "fake%20player, SECOND SLOT and a Commando", "Bearer " + TOKEN, "[U:1:%s] %s" % (ID3, ID64),
                  "mail someone@example.com about NightOwl", "Night %s Owl" % ID3, "Fake %sPlayer" % ID64,
                  TOKEN + " " + home.replace("\\", "/") + "/Night Owl/" + USER + " Fake Player"):
            self.assertEqual(redact.text(s, self.lazy), redact.text(s, self.full), s)
        self.assertNotIn("Fake Player", redact.text("Fake Player", self.lazy))
        self.assertIn("Commando", redact.text("a Commando", self.lazy), "a word of the game stays")

    def test_a_plain_line_reads_neither_the_tokens_nor_the_game_text(self):
        with mock.patch.object(redact, "_tokens", side_effect=AssertionError("read")), \
                mock.patch.object(redact, "_game_text", side_effect=AssertionError("read")):
            self.assertEqual(redact.text("run 20261209-101500-smoke is ready at %s" % self.home, self.lazy),
                             "run 20261209-101500-smoke is ready at %USERPROFILE%")

    def test_without_a_set_up_the_home_and_the_user_still_go(self):
        lazy = redact.Lazy(lambda: None, self.env)
        self.assertEqual(redact.text("%s\\x by %s" % (self.home, USER), lazy), "%USERPROFILE%\\x by <user>")
        long = "plain,  (text) and " + TOKEN
        self.assertEqual(redact.text(long, redact.Lazy(lambda: None, {})), long, "nothing is known, and nothing breaks")


class ValueTests(unittest.TestCase):
    """value() cleans what was read from JSON, so it stays JSON."""

    def setUp(self):
        _, self.home, env, paths = make(self)
        self.ctx = redact.Context.load(paths, env)
        self.clean = lambda s: redact.text(s, self.ctx)

    def test_every_string_in_it_is_cleaned(self):
        got = redact.value({"text": "a line\nNight Owl wrote\nsomeone@example.com now", "at": [str(self.home) + "\\x", 4.5, None, True],
                            "Fake Player": {"id": int(ID64), "n": 7}}, self.clean)
        self.assertEqual(got, {"text": "a line\n<steam name> wrote\n now", "at": ["%USERPROFILE%\\x", 4.5, None, True],
                               "<profile name>": {"id": None, "n": 7}})
        json.loads(json.dumps(got))

    def test_a_name_that_is_only_a_key_is_cleaned(self):
        self.assertEqual(redact.value({"kills": {"Fake Player": 3}}, self.clean), {"kills": {"<profile name>": 3}})

    def test_one_personal_value_is_enough_wherever_it_is(self):
        """Nothing else in the value calls for a closer look."""
        for v, want in (("Fake Player", "<profile name>"), ({"a": "Fake Player"}, {"a": "<profile name>"}),
                        (["Fake Player"], ["<profile name>"]),
                        ({"a": [{"b": ["x", "Fake Player"]}]}, {"a": [{"b": ["x", "<profile name>"]}]}),
                        (int(ID64), None), ([int(ID3)], [None]), ({"a": {"b": int(ID64)}}, {"a": {"b": None}})):
            with self.subTest(v=v):
                self.assertEqual(redact.value(v, self.clean), want)

    def test_a_value_with_nothing_personal_is_handed_back_as_it_is(self):
        value = {"hp": [1, 2.5, {"name": "Lemurian"}], "ok": True, "none": None}
        self.assertIs(redact.value(value, self.clean), value)

    def test_a_name_after_an_escaped_line_end_is_found_in_json_text_too(self):
        text = json.dumps({"stack": "at x\nNight Owl\tFake Player\u0001%s" % USER})
        self.assertEqual(json.loads(redact.text(text, self.ctx)),
                         {"stack": "at x\n<steam name>\t<profile name>\u0001<user>"})
        self.assertEqual(redact.find(text, self.ctx), ["user name", "steam name", "profile name"])


class CheckToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home, self.env, self.paths = make(self)
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("clean\n", encoding="utf-8")
        self.commit("first")

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               "-c", "core.autocrlf=false", *args], capture_output=True, text=True, env=env,
                              check=True).stdout

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def check(self, *args):
        env = dict(os.environ, **self.env)
        r = subprocess.run([sys.executable, "-B", "-I", str(REPO / "tools" / "redact_check.py"), *args],
                           capture_output=True, text=True, env=env, cwd=str(self.repo))
        return r.returncode, r.stdout + r.stderr

    def test_redact_check_flags_added_lines_only(self):
        (self.repo / "a.txt").write_text("clean\nline two\nsee %s\\notes.txt\n" % self.home, encoding="utf-8")
        self.git("add", "-A")
        code, out = self.check("--staged")
        self.assertEqual(code, 1, out)
        self.assertIn("a.txt:3: home path", out)
        self.assertNotIn(str(self.home), out)
        self.assertNotIn(USER, out)
        self.commit("leak")
        (self.repo / "a.txt").write_text("clean\nline two\n", encoding="utf-8")
        self.git("add", "-A")
        code, out = self.check("--staged")
        self.assertEqual(code, 0, out)

    def test_redact_check_log_sees_removed_leak(self):
        base = self.git("rev-parse", "HEAD").strip()
        (self.repo / "b.txt").write_text("token %s\n" % TOKEN, encoding="utf-8")
        self.commit("leak")
        leak = self.git("rev-parse", "--short", "HEAD").strip()
        (self.repo / "b.txt").write_text("token gone\n", encoding="utf-8")
        self.commit("fix")
        self.assertEqual(self.check("--diff", base + "...HEAD")[0], 0)
        code, out = self.check("--log", base + "..HEAD")
        self.assertEqual(code, 1, out)
        self.assertIn("b.txt:1: run token", out)
        self.assertIn(leak[:7], out)
        self.assertNotIn(TOKEN, out)

    def test_redact_check_skips_allow_file_names(self):
        (self.repo / "a.txt").write_text("prior art: Fake Player\n", encoding="utf-8")
        self.git("add", "-A")
        self.assertEqual(self.check("--staged")[0], 1)
        fixtures.put(self.paths.lab_root / "redact-allow.txt", b"Fake Player\n")
        self.assertEqual(self.check("--staged")[0], 0)
        ctx = redact.Context.load(self.paths, self.env)
        self.assertEqual(redact.text("by Fake Player", ctx), "by <profile name>")

    def test_redact_check_reads_whole_files(self):
        body = self.tmp / "pr-body.md"
        body.write_text("fine\nsteam %s\n" % ID64, encoding="utf-8")
        code, out = self.check("--file", str(body))
        self.assertEqual(code, 1, out)
        self.assertIn("pr-body.md:2: steam id", out)
        self.assertEqual(self.check()[0], 2, "no mode named: a usage error, not a pass")


if __name__ == "__main__":
    unittest.main()
