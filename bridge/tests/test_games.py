import tempfile
import unittest
from pathlib import Path

from runpilot import games


class GameRegistryTests(unittest.TestCase):
    def test_builtin_games_load_and_validate(self):
        found = games.list_games()
        ids = [g.id for g in found]
        self.assertIn("ror2", ids)
        self.assertIn("repo", ids)
        self.assertEqual(ids[0], "ror2")

        ror2 = games.load("ror2")
        self.assertEqual(ror2.name, "Risk of Rain 2")
        self.assertEqual(ror2.status, "verified")
        self.assertTrue(ror2.is_verified)
        self.assertEqual(ror2.connector, "unity-bepinex5")
        self.assertEqual(ror2.tier, 3)
        self.assertEqual(ror2.launch.steam_app_id, "632360")
        self.assertEqual(ror2.launch.exe, "Risk of Rain 2.exe")
        self.assertEqual(ror2.mod_manager.tmm_slug, "RiskOfRain2")
        self.assertEqual(ror2.safety.registry_key, "HKCU\\Software\\Hopoo Games, LLC\\Risk of Rain 2")
        self.assertEqual(ror2.safety.save_mode, "cloud-redirect")
        self.assertTrue(ror2.safety.steam_cloud)

        repo = games.load("repo")
        self.assertEqual(repo.name, "R.E.P.O.")
        self.assertEqual(repo.status, "experimental")
        self.assertFalse(repo.is_verified)
        self.assertEqual(repo.connector, "unity-bepinex5")
        self.assertEqual(repo.tier, 2)
        self.assertEqual(repo.launch.steam_app_id, "3241660")
        self.assertEqual(repo.launch.exe, "REPO.exe")
        self.assertEqual(repo.mod_manager.tmm_slug, "REPO")
        self.assertEqual(repo.safety.registry_key, "HKCU\\Software\\semiwork\\Repo")
        self.assertEqual(repo.safety.save_mode, "persist-redirect")
        self.assertIsNotNone(games.schema_path("repo"))

    def test_registry_keys_lists_allowlisted_games(self):
        keys = games.registry_keys()
        self.assertEqual(keys["ror2"], "HKCU\\Software\\Hopoo Games, LLC\\Risk of Rain 2")
        self.assertEqual(keys["repo"], "HKCU\\Software\\semiwork\\Repo")

    def test_refuses_bad_game_id_and_unknown_game(self):
        for bad in ("", "../ror2", "RoR2", "-bad", "a" * 33, "a/b"):
            with self.subTest(bad=bad), self.assertRaises(games.GameError):
                games.load(bad)
        with self.assertRaisesRegex(games.GameError, "unknown game"):
            games.load("nonexistent-game")

    def test_manifest_validation_rejects_unsafe_registry_key_and_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gdir = root / "games" / "badgame"
            gdir.mkdir(parents=True)
            base = (games.REPO_ROOT / "games" / "repo" / "game.yaml").read_text(encoding="utf-8")

            # mismatched id
            (gdir / "game.yaml").write_text(base, encoding="utf-8")
            with self.assertRaisesRegex(games.GameError, "mismatched id"):
                games.load("badgame", repo_root=root)

            # registry key outside HKCU\Software\
            bad_reg = base.replace("id: repo", "id: badgame").replace(
                "HKCU\\Software\\semiwork\\Repo", "HKLM\\Software\\semiwork\\Repo"
            )
            (gdir / "game.yaml").write_text(bad_reg, encoding="utf-8")
            games.clear_cache()
            with self.assertRaisesRegex(games.GameError, "registry_key"):
                games.load("badgame", repo_root=root)

            # path traversal in locallow_rel
            bad_rel = base.replace("id: repo", "id: badgame").replace("semiwork/Repo", "../escape")
            (gdir / "game.yaml").write_text(bad_rel, encoding="utf-8")
            games.clear_cache()
            with self.assertRaisesRegex(games.GameError, "relative path"):
                games.load("badgame", repo_root=root)


if __name__ == "__main__":
    unittest.main()
