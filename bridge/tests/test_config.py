import _winapi
import dataclasses
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from runpilot import config

STEAM_DEFAULT = Path(r"C:\Program Files (x86)\Steam")


def fake_env(root, **extra):
    """An environment rooted in a temp folder, so no test reads or writes the real folders."""
    home = Path(root) / "home"
    env = {
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "TEMP": str(home / "AppData" / "Local" / "Temp"),
        "RUNPILOT_STEAM_ID3": "12345",
    }
    env.update(extra)
    return env


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.P = config.load(fake_env(self.root, RUNPILOT_LAB=str(self.root / "lab"),
                                      RUNPILOT_STEAM_DIR=str(self.root / "steam")))

    def test_defaults(self):
        env = fake_env(self.root)
        P = config.load(env)
        home = Path(env["USERPROFILE"])
        game = STEAM_DEFAULT / "steamapps" / "common" / "Risk of Rain 2"
        data = game / "Risk of Rain 2_Data"
        user = STEAM_DEFAULT / "userdata" / "12345"
        tmm = Path(env["APPDATA"]) / "Thunderstore Mod Manager" / "DataFolder"
        expected = {
            "lab_root": home / "RoR2TestLab",
            "game_dir": game,
            "game_exe": game / "Risk of Rain 2.exe",
            "managed_dir": data / "Managed",
            "game_config_dir": data / "Config",
            "run_history_dir": data / "RunReports" / "History",
            "appmanifest": STEAM_DEFAULT / "steamapps" / "appmanifest_632360.acf",
            "steam_dir": STEAM_DEFAULT,
            "steam_exe": STEAM_DEFAULT / "steam.exe",
            "steam_id3": "12345",
            "user_dir": user,
            "app_user_dir": user / "632360",
            "remote_dir": user / "632360" / "remote",
            "localconfig": user / "config" / "localconfig.vdf",
            "loginusers": STEAM_DEFAULT / "config" / "loginusers.vdf",
            "gameprocess_log": STEAM_DEFAULT / "logs" / "gameprocess_log.txt",
            "stats_bin": STEAM_DEFAULT / "appcache" / "stats" / "UserGameStats_12345_632360.bin",
            "tmm_data": tmm,
            "tmm_profiles": tmm / "RiskOfRain2" / "profiles",
            "locallow": home / "AppData" / "LocalLow" / "Hopoo Games, LLC" / "Risk of Rain 2",
            "crash_dir": Path(env["TEMP"]) / "Hopoo Games, LLC" / "Risk of Rain 2" / "Crashes",
            "artifacts_dir": home / "Projects" / "rubric-agentic-os-v2" / "artifacts",
            "python_exe": Path(env["LOCALAPPDATA"]) / "Python" / "bin" / "python.exe",
        }
        for name, want in expected.items():
            self.assertEqual(getattr(P, name), want, name)
        self.assertTrue((P.repo_root / "bridge" / "runpilot" / "config.py").is_file())
        self.assertEqual(set(config.to_json(P)), set(expected) | {"repo_root"})

    def test_overrides(self):
        game = self.root / "lib" / "steamapps" / "common" / "Risk of Rain 2"
        P = config.load(fake_env(self.root, RUNPILOT_LAB=str(self.root / "lab2"), RUNPILOT_GAME_DIR=str(game),
                                 RUNPILOT_STEAM_DIR=str(self.root / "steam2"), RUNPILOT_ARTIFACTS=str(self.root / "art")))
        self.assertEqual(P.lab_root, self.root / "lab2")
        self.assertEqual(P.game_dir, game)
        self.assertEqual(P.game_exe, game / "Risk of Rain 2.exe")
        self.assertEqual(P.appmanifest, self.root / "lib" / "steamapps" / "appmanifest_632360.acf")
        self.assertEqual(P.steam_exe, self.root / "steam2" / "steam.exe")
        self.assertEqual(P.artifacts_dir, self.root / "art")

    def test_load_refuses_bad_env(self):
        env = fake_env(self.root)
        del env["USERPROFILE"]
        bad_envs = [env]
        for value in ("12a", "0", "012", "99999999999", "4294967296", ""):
            bad_envs.append(fake_env(self.root, RUNPILOT_STEAM_ID3=value))
        bad_envs.append(fake_env(self.root, RUNPILOT_LAB="lab"))     # relative
        bad_envs.append(fake_env(self.root, RUNPILOT_LAB=""))        # set but empty
        # a game folder outside a Steam library: its appmanifest would be guessed wrong
        bad_envs.append(fake_env(self.root, RUNPILOT_GAME_DIR=str(self.root / "games" / "Risk of Rain 2")))
        for bad in bad_envs:
            with self.assertRaises(config.ConfigError):
                config.load(bad)

    def test_steam_id3_discovery(self):
        steam = self.root / "steam3"
        first = steam / "userdata" / "111" / "632360" / "remote"
        first.mkdir(parents=True)
        (steam / "userdata" / "222" / "config").mkdir(parents=True)
        env = fake_env(self.root, RUNPILOT_STEAM_DIR=str(steam))
        del env["RUNPILOT_STEAM_ID3"]
        self.assertEqual(config.load(env).steam_id3, "111")

        # several hold it: the newest wins, whichever id sorts first
        second = steam / "userdata" / "333" / "632360" / "remote"
        second.mkdir(parents=True)
        (second / "x.txt").write_text("x")
        hour_ago = time.time() - 3600
        os.utime(first, (hour_ago, hour_ago))
        self.assertEqual(config.load(env).steam_id3, "333")
        for p in (second / "x.txt", second):
            os.utime(p, (hour_ago - 60, hour_ago - 60))
        os.utime(first, None)
        self.assertEqual(config.load(env).steam_id3, "111")

        # the game saves into remote\UserProfiles, which leaves remote's own time alone
        nested = second / "UserProfiles" / "p.xml"
        nested.parent.mkdir()
        nested.write_text("x")
        for p in (nested.parent, second):
            os.utime(p, (hour_ago - 60, hour_ago - 60))
        os.utime(nested, (time.time() + 60, time.time() + 60))
        self.assertEqual(config.load(env).steam_id3, "333")

        empty = self.root / "steam4"
        (empty / "userdata" / "444").mkdir(parents=True)
        for steam_dir in (empty, self.root / "no-steam-here"):
            env2 = fake_env(self.root, RUNPILOT_STEAM_DIR=str(steam_dir))
            del env2["RUNPILOT_STEAM_ID3"]
            with self.assertRaises(config.ConfigError):
                config.load(env2)

    def test_steam_id3_discovery_autocloud_persist_redirect(self):
        # Steam Auto-Cloud games (save_mode=persist-redirect, e.g. R.E.P.O.) store remotecache.vdf without a remote\ dir.
        steam = self.root / "steam_repo"
        older = steam / "userdata" / "111" / "3241660"
        older.mkdir(parents=True)
        (older / "remotecache.vdf").write_text('"3241660" { }')
        newer = steam / "userdata" / "222" / "3241660"
        newer.mkdir(parents=True)
        (newer / "remotecache.vdf").write_text('"3241660" { }')
        hour_ago = time.time() - 3600
        os.utime(older / "remotecache.vdf", (hour_ago, hour_ago))
        os.utime(older, (hour_ago, hour_ago))

        env = fake_env(self.root, RUNPILOT_STEAM_DIR=str(steam))
        del env["RUNPILOT_STEAM_ID3"]
        self.assertEqual(config.load(env, game="repo").steam_id3, "222")

        # Fallback to config\localconfig.vdf when Steam has not created the app folder yet
        fresh = self.root / "steam_fresh"
        cfg = fresh / "userdata" / "555" / "config"
        cfg.mkdir(parents=True)
        (cfg / "localconfig.vdf").write_text('"UserLocalConfigStore" { }')
        env2 = fake_env(self.root, RUNPILOT_STEAM_DIR=str(fresh))
        del env2["RUNPILOT_STEAM_ID3"]
        self.assertEqual(config.load(env2, game="repo").steam_id3, "555")

    def test_assert_writable_refuses_his_folders(self):
        P = self.P
        for bad in [P.tmm_data / "x", P.remote_dir / "x", P.game_dir / "x", P.locallow / "x",
                    Path(os.environ["APPDATA"]) / "foo", P.crash_dir / "x", P.tmm_profiles / "Default" / "x"]:
            with self.assertRaises(config.UnsafePathError, msg=str(bad)):
                config.assert_writable(P, bad)
        for ok in [P.lab_root / "x", P.repo_root / "x", Path(tempfile.gettempdir()) / "rp" / "x",
                   P.artifacts_dir / "x.html", str(P.lab_root / "y")]:
            self.assertEqual(config.assert_writable(P, ok), Path(os.path.realpath(ok)))

    def test_assert_writable_refuses_other_places(self):
        # This repo may be checked out in the temp folder, where everything around it is writable too.
        P = dataclasses.replace(self.P, repo_root=Path(r"C:\rp-src\RunPilot"))
        self.assertEqual(config.assert_writable(P, P.repo_root / "x"), P.repo_root / "x")
        for bad in [Path(os.environ["USERPROFILE"]) / "Documents" / "rp-x",
                    Path(os.environ.get("SystemRoot", r"C:\Windows")) / "rp-x",
                    Path(os.environ["LOCALAPPDATA"]) / "rp-x",
                    P.repo_root / ".." / "rp-outside-x",
                    P.repo_root.parent / (P.repo_root.name + "-sibling") / "x"]:
            with self.assertRaises(config.UnsafePathError, msg=str(bad)):
                config.assert_writable(P, bad)

    def test_assert_writable_refuses_a_lab_in_appdata(self):
        # an allowed root doesn't make AppData writable: only temp is
        lab = Path(os.environ["APPDATA"]) / "rp-lab-x"
        P = config.load(fake_env(self.root, RUNPILOT_LAB=str(lab)))
        with self.assertRaises(config.UnsafePathError):
            config.assert_writable(P, lab / "x")

    def test_assert_writable_follows_junctions(self):
        target = self.P.tmm_profiles / "Default"
        target.mkdir(parents=True)
        self.P.lab_root.mkdir(parents=True, exist_ok=True)
        link = self.P.lab_root / "sneaky"
        _winapi.CreateJunction(str(target), str(link))
        self.addCleanup(os.rmdir, link)          # removes the junction only, before the folder goes
        with self.assertRaises(config.UnsafePathError):
            config.assert_writable(self.P, link / "mods.yml")

    def test_paths_json_round_trip(self):
        d = json.loads(json.dumps(config.to_json(self.P)))
        self.assertTrue(all(isinstance(v, str) for v in d.values()))
        elsewhere = {k: str(self.root / "elsewhere" / k) for k in
                     ("RUNPILOT_LAB", "RUNPILOT_GAME_DIR", "RUNPILOT_STEAM_DIR", "RUNPILOT_ARTIFACTS",
                      "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP")}
        elsewhere["RUNPILOT_STEAM_ID3"] = "999"
        with mock.patch.dict(os.environ, elsewhere):
            self.assertEqual(config.from_json(d), self.P)
        for broken in ({k: v for k, v in d.items() if k != "lab_root"}, dict(d, extra="x"),
                       dict(d, lab_root="relative"), dict(d, steam_id3="x1"), dict(d, lab_root=5), []):
            with self.assertRaises(config.ConfigError, msg=repr(broken)[:80]):
                config.from_json(broken)

    def test_multi_game_repo_paths_and_round_trip(self):
        env = fake_env(self.root)
        P = config.load(env, game="repo")
        home = Path(env["USERPROFILE"])
        game = STEAM_DEFAULT / "steamapps" / "common" / "REPO"
        self.assertEqual(P.game, "repo")
        self.assertEqual(P.lab_root, home / "RunPilotLab" / "repo")
        self.assertEqual(P.game_dir, game)
        self.assertEqual(P.game_exe, game / "REPO.exe")
        self.assertEqual(P.game_data_dir, game / "REPO_Data")
        self.assertEqual(P.managed_dir, game / "REPO_Data" / "Managed")
        self.assertEqual(P.appmanifest, STEAM_DEFAULT / "steamapps" / "appmanifest_3241660.acf")
        self.assertEqual(P.tmm_profiles, Path(env["APPDATA"]) / "Thunderstore Mod Manager" / "DataFolder" / "REPO" / "profiles")
        self.assertEqual(P.locallow, home / "AppData" / "LocalLow" / "semiwork" / "Repo")
        self.assertEqual(P.steam_app_id, "3241660")

        # Non-default games serialize their game id and round-trip cleanly.
        d = json.loads(json.dumps(config.to_json(P)))
        self.assertEqual(d["game"], "repo")
        self.assertEqual(config.from_json(d), P)
        with self.assertRaises(config.ConfigError):
            config.from_json(dict(d, game="unknown-game"))

        # RUNPILOT_GAME selects the game from env too.
        self.assertEqual(config.load(fake_env(self.root, RUNPILOT_GAME="repo")), P)

        # Steam account discovery falls back to localconfig.vdf for non-cloud games like R.E.P.O.
        steam = self.root / "steam-repo"
        cfg = steam / "userdata" / "555" / "config" / "localconfig.vdf"
        cfg.parent.mkdir(parents=True)
        cfg.write_text('"UserLocalConfigStore" {}', encoding="utf-8")
        env2 = fake_env(self.root, RUNPILOT_STEAM_DIR=str(steam))
        del env2["RUNPILOT_STEAM_ID3"]
        self.assertEqual(config.load(env2, game="repo").steam_id3, "555")

    def test_ror2_keeps_its_lab_when_a_unified_folder_appears(self):
        # Held runs, the lab lock and the member check live in RoR2TestLab; a folder that merely exists must not
        # move the lab away from them.
        env = fake_env(self.root)
        home = Path(env["USERPROFILE"])
        legacy = home / "RoR2TestLab"
        self.assertEqual(config.load(env).lab_root, legacy)
        (home / "RunPilotLab" / "ror2").mkdir(parents=True)
        self.assertEqual(config.load(env).lab_root, legacy)


if __name__ == "__main__":
    unittest.main()
