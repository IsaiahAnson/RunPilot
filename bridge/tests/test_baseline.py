"""The save baseline: copies and hashes before launch, verify after, Steam's per-file check and describe."""

import _winapi
import hashlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runpilot import baseline, config, jsonio
from tests import fixtures

PRELOADER = "preloader_20261209_101500_123.log"
RUN = "20261209-101500-x"
SHA_A = "a" * 40
SHA_B = "b" * 40
VDF = ('"632360"\n{\n\t"ChangeNumber"\t\t"417"\n\t"OSType"\t\t"0"\n'
       '\t"UserProfiles/a.xml"\n\t{\n\t\t"root"\t\t"0"\n\t\t"size"\t\t"1234"\n\t\t"localtime"\t\t"1765000000"\n'
       '\t\t"time"\t\t"1765000001"\n\t\t"remotetime"\t\t"1765000002"\n\t\t"sha"\t\t"' + SHA_A + '"\n'
       '\t\t"syncstate"\t\t"1"\n\t}\n'
       '\t"config.cfg"\n\t{\n\t\t"root"\t\t"0"\n\t\t"size"\t\t"88"\n\t\t"time"\t\t"1765000003"\n'
       '\t\t"sha"\t\t"' + SHA_B.upper() + '"\n\t}\n}\n')


class BaselineTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.P = fixtures.make_world(self.root)
        fixtures.make_saves(self.P)
        self.run = self.new_run(RUN)
        self.his = "UserProfiles/%s.xml" % fixtures.HIS_GUID
        self.other = "UserProfiles/%s.xml" % fixtures.OTHER_GUID

    def new_run(self, name):
        run = self.P.lab_root / "runs" / name
        run.mkdir(parents=True)
        return run

    def save_roots(self):
        return [self.P.app_user_dir, self.P.game_dir, self.P.locallow, self.P.stats_bin.parent]

    def vdf(self):
        return self.P.app_user_dir / "remotecache.vdf"


class CaptureTests(BaselineTestCase):
    def test_capture_copies_and_hashes(self):
        self.assertEqual([(s.key, s.kind, s.required) for s in baseline.sources(self.P)],
                         [("steam_app", "tree", True), ("game_config", "tree", True), ("run_history", "tree", True),
                          ("game_root", "top", True), ("game_data", "top", True), ("locallow", "tree", False),
                          ("stats_bin", "file", True)])
        before = fixtures.tree_state(*self.save_roots())
        manifest = baseline.capture(self.P, self.run, "pre")
        self.assertEqual(fixtures.tree_state(*self.save_roots()), before)        # read, never written
        self.assertEqual(jsonio.read(self.run / "baseline" / "pre" / "manifest.json"), manifest)
        self.assertEqual(sorted(manifest["steam_app"]),
                         sorted(["remotecache.vdf", "remote/" + self.his, "remote/" + self.other,
                                 "remote/UserProfiles/config.cfg"]))
        self.assertEqual(sorted(manifest["locallow"]), ["Player.log", "ProperSave/save.json"])
        self.assertEqual(list(manifest["stats_bin"]), [self.P.stats_bin.name])
        count = 0
        for src in baseline.sources(self.P):
            for rel, entry in manifest[src.key].items():
                original = src.path if src.kind == "file" else src.path / rel
                data = original.read_bytes()
                copy = self.run / "baseline" / "pre" / "files" / src.key / rel
                self.assertEqual(copy.read_bytes(), data, rel)
                self.assertEqual(entry, {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                                         "mtime": os.stat(original).st_mtime_ns})
                count += 1
        self.assertEqual(count, 13)
        live = baseline.capture(self.P, self.run, "steam-live")
        self.assertEqual(live, {"steam_app": manifest["steam_app"]})
        self.assertEqual(sorted(p.name for p in (self.run / "baseline" / "steam-live" / "files").iterdir()),
                         ["steam_app"])

    def test_capture_refuses_bad_targets(self):
        baseline.capture(self.P, self.run, "pre")
        kept = fixtures.tree_state(self.run)
        with self.assertRaisesRegex(baseline.BaselineError, "already"):
            baseline.capture(self.P, self.run, "pre")                    # the backup is never overwritten
        self.assertEqual(fixtures.tree_state(self.run), kept)
        with self.assertRaises(ValueError):
            baseline.capture(self.P, self.run, "post")
        inside = self.P.game_dir / "runs" / RUN
        inside.mkdir(parents=True)
        with self.assertRaises(config.UnsafePathError):
            baseline.capture(self.P, inside, "pre")
        self.assertEqual(list(inside.iterdir()), [])

    def test_capture_refuses_links(self):
        outside = self.root / "outside"
        fixtures.put(outside / "big.bin", b"not a save")
        link = self.P.locallow / "linked"
        _winapi.CreateJunction(str(outside), str(link))
        self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        with self.assertRaisesRegex(baseline.BaselineError, "link or junction"):
            baseline.capture(self.P, self.run, "pre")
        self.assertFalse((self.run / "baseline" / "pre").exists())         # nothing half-written to block a retry
        os.rmdir(link)
        with mock.patch.object(baseline, "_hash", side_effect=OSError("disk full")):     # a copy that fails midway
            with self.assertRaisesRegex(OSError, "disk full"):
                baseline.capture(self.P, self.run, "pre")
        self.assertEqual(list((self.run / "baseline").iterdir()), [])          # its temp folder is gone too
        self.assertEqual(sorted(baseline.capture(self.P, self.run, "pre")["locallow"]),
                         ["Player.log", "ProperSave/save.json"])


class VerifyTests(BaselineTestCase):
    def test_verify_reports_changed_added_removed(self):
        baseline.capture(self.P, self.run, "pre")
        baseline.capture(self.P, self.run, "steam-live")
        fixtures.put(self.P.game_config_dir / "config.cfg", b"language en;\r\nvolume_master 0;\r\n")
        fixtures.put(self.P.run_history_dir / "run-c.xml", b"<RunReport>c</RunReport>\r\n")
        (self.P.locallow / "Player.log").unlink()
        os.utime(self.P.stats_bin, ns=(1_000_000_000, 1_000_000_000))         # touched, same bytes: not a change
        diff = baseline.verify(self.P, self.run)
        self.assertEqual(diff, {"changed": ["game_config/config.cfg"], "added": ["run_history/run-c.xml"],
                                "removed": ["locallow/Player.log"], "steam": [], "registry": None, "guard": []})
        text = baseline.describe(diff, run=RUN)
        for part in ("game_config/config.cfg", "run_history/run-c.xml", "locallow/Player.log",
                     "registry check is missing"):
            self.assertIn(part, text)
        self.assertNotIn("didn't change", text)
        jsonio.write_atomic(self.run / "registry-check.json", fixtures.EMPTY_CHECK)
        self.assertEqual(baseline.verify(self.P, self.run)["registry"], fixtures.EMPTY_CHECK)
        with self.assertRaisesRegex(baseline.BaselineError, "no pre-launch baseline"):
            baseline.verify(self.P, self.new_run("20261209-101501-y"))

    def test_a_missing_registry_check_alone_isnt_called_a_change(self):
        """Issue 73: the line said the saves had changed when the only thing wrong was a check not made yet."""
        baseline.capture(self.P, self.run, "pre")
        for registry, why in ((None, "The registry check is missing"), ({"error": "access denied"}, "access denied")):
            text = baseline.describe(dict(baseline.verify(self.P, self.run), registry=registry), run=RUN)
            self.assertTrue(text.startswith("Your saves and settings couldn't be fully checked:"), text)
            self.assertIn(why, text)
            self.assertNotIn("changed:", text)
            self.assertNotIn(baseline.UNCHANGED, text)

    def test_verify_missing_optional_ok(self):
        shutil.rmtree(self.P.locallow)
        manifest = baseline.capture(self.P, self.run, "pre")
        self.assertEqual(manifest["locallow"], {})
        diff = baseline.verify(self.P, self.run)
        self.assertEqual((diff["changed"], diff["added"], diff["removed"]), ([], [], []))
        fixtures.put(self.P.locallow / "Player.log", b"new")              # LocalLow appeared during the run
        self.assertEqual(baseline.verify(self.P, self.run)["added"], ["locallow/Player.log"])
        shutil.rmtree(self.P.run_history_dir)                                  # a required source can't be missing
        with self.assertRaisesRegex(baseline.BaselineError, "run_history"):
            baseline.capture(self.P, self.new_run("20261209-101501-y"), "pre")
        self.assertEqual(sorted(baseline.verify(self.P, self.run)["removed"]),
                         ["run_history/run-a.xml", "run_history/run-b.xml"])

    def test_verify_flags_preloader_log(self):
        fixtures.put(self.P.game_dir / "preloader_20261101_090000_001.log", b"an old crash, before this run")
        baseline.capture(self.P, self.run, "pre")
        fixtures.put(self.P.game_dir / PRELOADER, b"BepInEx preloader crash")
        fixtures.put(self.P.locallow / "preloader_20261209_101500_456.log", b"not in the game root")
        diff = baseline.verify(self.P, self.run)
        self.assertEqual((diff["added"], diff["guard"]),
                         (sorted(["game_root/" + PRELOADER, "locallow/preloader_20261209_101500_456.log"]), [PRELOADER]))
        text = baseline.describe(dict(diff, registry=fixtures.EMPTY_CHECK), run=RUN)
        self.assertEqual(text.count(PRELOADER), 1)
        self.assertIn("the guard failed: BepInEx's preloader crashed and wrote %s in the game folder" % PRELOADER, text)
        self.assertNotIn("preloader_20261101", text)

    def test_top_kind_ignores_subfolders(self):
        manifest = baseline.capture(self.P, self.run, "pre")
        self.assertEqual(sorted(manifest["game_root"]), ["Risk of Rain 2.exe", "UnityPlayer.dll"])
        self.assertEqual(sorted(manifest["game_data"]), ["globalgamemanagers"])
        fixtures.put(self.P.game_dir / "BepInEx" / "core" / "BepInEx.dll", b"MZ other")
        fixtures.put(self.P.game_dir / "BepInEx" / PRELOADER, b"not in the game root")
        fixtures.put(self.P.game_dir / (config.GAME_NAME + "_Data") / "Managed" / "RoR2.dll", b"MZ other")
        diff = baseline.verify(self.P, self.run)
        self.assertEqual((diff["changed"], diff["added"], diff["removed"], diff["guard"]), ([], [], [], []))


class SteamTests(BaselineTestCase):
    def test_parse_remotecache_per_file(self):
        self.assertEqual(baseline.parse_remotecache(VDF), {
            "UserProfiles/a.xml": {"sha": SHA_A, "size": 1234, "time": 1765000001},
            "config.cfg": {"sha": SHA_B, "size": 88, "time": 1765000003}})
        self.assertEqual(baseline.parse_remotecache(VDF.replace("\n", "\r\n")), baseline.parse_remotecache(VDF))
        real = baseline.parse_remotecache(self.vdf().read_text("utf-8"))
        self.assertEqual(sorted(real), sorted([self.his, self.other, "UserProfiles/config.cfg"]))
        self.assertEqual(real[self.his]["sha"], hashlib.sha1(fixtures.HIS_XML).hexdigest())
        for bad in (VDF[:-3], VDF + "}\n", VDF.replace('"sha"\t\t"' + SHA_A, '"sha"\t\t' + SHA_A)):
            with self.subTest(bad=bad[-40:]):
                with self.assertRaisesRegex(baseline.BaselineError, "remotecache.vdf"):
                    baseline.parse_remotecache(bad)

    def test_steam_check_ignores_vdf_noise(self):
        baseline.capture(self.P, self.run, "pre")
        baseline.capture(self.P, self.run, "steam-live")
        text = (self.vdf().read_text("utf-8").replace('"ChangeNumber"\t\t"417"', '"ChangeNumber"\t\t"418"')
                .replace('"syncstate"\t\t"1"', '"syncstate"\t\t"3"')
                .replace('"localtime"\t\t"1765000000"', '"localtime"\t\t"1765099999"')
                .replace('"time"\t\t"1765000000"', '"time"\t\t"1765012345"'))
        self.vdf().write_text(text, "utf-8", newline="")
        self.assertEqual(baseline.steam_check(self.P, self.run), [])
        diff = baseline.verify(self.P, self.run)
        self.assertEqual((diff["steam"], diff["changed"]), ([], []))           # the VDF as a whole is never compared

    def test_steam_check_flags_file_change(self):
        baseline.capture(self.P, self.run, "pre")
        fixtures.put(self.P.remote_dir / self.other, b"<synced/>")          # Steam's pre-launch sync: not the run's
        baseline.capture(self.P, self.run, "steam-live")
        self.assertEqual(baseline.steam_check(self.P, self.run), [])
        his_sha = hashlib.sha1(fixtures.HIS_XML).hexdigest()
        self.vdf().write_text(self.vdf().read_text("utf-8").replace(his_sha, "0" * 40), "utf-8", newline="")
        self.assertEqual(baseline.steam_check(self.P, self.run), [self.his])
        fixtures.put(self.P.remote_dir / self.his, b"<UserProfile/>")       # the file too: still named once
        self.assertEqual(baseline.steam_check(self.P, self.run), [self.his])
        fixtures.put(self.P.remote_dir / self.other, b"<UserProfile/>")     # no VDF update, and a new cloud file
        fixtures.put(self.P.remote_dir / "RiskUI" / "new.cfg", b"x")
        self.assertEqual(baseline.steam_check(self.P, self.run), sorted([self.his, self.other, "RiskUI/new.cfg"]))
        self.assertEqual(baseline.verify(self.P, self.run)["steam"], sorted([self.his, self.other, "RiskUI/new.cfg"]))
        early = self.new_run("20261209-101501-y")                             # no steam-live yet: the pre backup
        baseline.capture(self.P, early, "pre")
        (self.P.remote_dir / "RiskUI" / "new.cfg").unlink()
        self.assertEqual(baseline.steam_check(self.P, early), ["RiskUI/new.cfg"])


class DescribeTests(unittest.TestCase):
    def test_describe_unchanged_exact(self):
        self.assertEqual(baseline.describe(fixtures.EMPTY_DIFF), "Your saves and settings didn't change")
        self.assertEqual(baseline.describe(fixtures.EMPTY_DIFF, run=RUN), "Your saves and settings didn't change")

    def test_describe_registry_change_gives_restore_command(self):
        check = dict(fixtures.EMPTY_CHECK, lastWriteChanged=True,
                     changed=[{"name": "Screenmanager Resolution Width_h182942802", "type": "dword",
                               "before": 2560, "after": 1280}])
        text = baseline.describe(dict(fixtures.EMPTY_DIFF, registry=check), run=RUN)
        self.assertIn("Screenmanager Resolution Width_h182942802", text)
        self.assertIn("rp registry restore %s --yes" % RUN, text)
        touched = baseline.describe(dict(fixtures.EMPTY_DIFF, registry=dict(fixtures.EMPTY_CHECK, lastWriteChanged=True)))
        self.assertNotIn("didn't change", touched)
        self.assertNotIn("rp registry restore", touched)                         # written, but nothing to undo
        failed = baseline.describe(dict(fixtures.EMPTY_DIFF, registry={"error": "no pre-launch snapshot"}))
        self.assertIn("no pre-launch snapshot", failed)

    def test_describe_shows_a_registry_value_only_when_it_is_a_number(self):
        """A text can be a player's id or a sign-in token."""
        def line(before, after):
            check = dict(fixtures.EMPTY_CHECK, changed=[{"name": "some_value_h1", "before": before, "after": after}])
            return baseline.describe(dict(fixtures.EMPTY_DIFF, registry=check)).splitlines()[1]
        self.assertEqual(line(2560, 1280), "- Registry value some_value_h1 changed: 2560 -> 1280")
        for before, after in (("secret-one", "secret-two"), (0, "secret-two"), ("secret-one", 0), (["secret-one"], None)):
            self.assertIn("some_value_h1 changed", line(before, after))
            self.assertNotIn("secret", line(before, after))

    def test_describe_names_a_changed_save_of_a_game_without_a_registry_key(self):
        text = baseline.describe(dict(fixtures.EMPTY_DIFF, changed=["locallow/slot1"], registry={"notApplicable": True}))
        self.assertEqual(text, "Your saves and settings changed:\n- Changed: locallow/slot1")

    def test_repo_baseline_sources_and_not_applicable_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = config.load(fixtures.world_env(root), game="repo")
            fixtures.put(paths.game_exe, b"MZ repo")
            fixtures.put(paths.game_data_dir / "globalgamemanagers", b"data")
            fixtures.put(paths.locallow / "saves" / "slot1.es3", b"save-bytes")
            run = paths.lab_root / "runs" / "20261217-010000-repo"
            run.mkdir(parents=True)
            manifest = baseline.capture(paths, run, "pre")
            self.assertEqual(sorted(manifest), ["game_data", "game_root", "locallow", "stats_bin", "steam_app"])
            self.assertIn("saves/slot1.es3", manifest["locallow"])
            # Mutating LocalLow save shows up in verify.
            fixtures.put(paths.locallow / "saves" / "slot1.es3", b"corrupted")
            diff = baseline.verify(paths, run)
            self.assertEqual(diff["changed"], ["locallow/saves/slot1.es3"])
        self.assertTrue(baseline.registry_unchanged({"notApplicable": True}))
        self.assertEqual(baseline.describe(dict(fixtures.EMPTY_DIFF, registry={"notApplicable": True})),
                         baseline.UNCHANGED)


if __name__ == "__main__":
    unittest.main()
