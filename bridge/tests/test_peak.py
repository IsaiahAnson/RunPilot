"""PEAK profile preparation is available before launch support."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runpilot import catalog, config, lab, launcher, procs, scenario
from tests import fixtures


class PeakTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = fixtures.world_env(tmp.name)
        del env["RUNPILOT_LAB"]
        self.p = config.load(env, game="peak")
        self.assertNotEqual(self.p.lab_root, config.load(env, game="repo").lab_root)

    def test_boot_uses_the_universal_host_and_only_the_peak_loader(self):
        p = self.p
        sc = scenario.Scenario.load(p.repo_root / "scenarios" / "peak-boot.yaml")
        self.assertEqual(sc.game, p.game)
        self.assertEqual(sc.profile["packages"], ["BepInEx-BepInExPack_PEAK"])
        self.assertEqual(p.steam_app_id, "3527290")
        self.assertEqual(p.tmm_profiles.parent.name, "PEAK")
        self.assertEqual(p.managed_dir, p.game_dir / "PEAK_Data" / "Managed")
        self.assertIsNone(launcher._session_game_fields(p)["adapter"])
        self.assertNotIn("session.start", catalog.for_game("peak").commands)
        self.assertNotIn("level.set", catalog.for_game("peak").commands)
        manifest = json.loads((p.repo_root / p.spec.mod_manager.guard_manifest).read_text("utf-8"))
        self.assertEqual(manifest["game"], p.game)
        self.assertEqual(manifest["localLowRel"], p.spec.safety.locallow_rel)
        self.assertTrue(manifest["registryBlock"])
        self.assertIn("steamworks-net", manifest["steamPacks"])
        self.assertIn("photon-pun", manifest["networkPacks"])
        blocked = {(b["type"], b["method"]) for b in manifest["blocks"] if b["kind"] == "end-always"}
        self.assertIn(("Steamworks.SteamMatchmaking", "CreateLobby"), blocked)
        self.assertIn(("Steamworks.SteamMatchmaking", "JoinLobby"), blocked)
        self.assertIn(("ExitGames.Client.Photon.PhotonPeer", "Connect"), blocked)

    def test_even_a_checked_install_cannot_launch_until_save_isolation_is_proven(self):
        p = self.p
        lab.init(p)
        fixtures.put(p.game_exe, b"MZ")
        fixtures.put(p.appmanifest, b'"AppState" { "appid" "3527290" "stateflags" "4" "buildid" "999" }')
        launcher.record_members_checked(p, "999")
        with mock.patch.object(procs, "steam_running", return_value=True), \
                mock.patch.object(procs, "notification_state", return_value=5), \
                mock.patch.object(procs, "snapshot", return_value=[]):
            problems = launcher.preflight(p, None, end_stale=False, allow_experimental=True)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("can't keep its saves apart", problems[0])
