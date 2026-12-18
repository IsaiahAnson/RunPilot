"""Multi-game bridge foundation tests: non-RoR2 lab init, experimental preflight gate, Protocol v1.1
capabilities, game-specific scenario linting, CLI --game / games, MCP dynamic setup allowlist, and watcher
process matching."""

import io
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from runpilot import (catalog, checks, cli, config, games, lab, launcher, mcp_server, procs, profiles,
                      ready, redact, scenario, watch)
from tests import fixtures


REPO_TIER0 = """
name: repo-boot
game: repo
profile: {name: repo-smoke, kind: minimal, source: Default, packages: [BepInEx-BepInExPack]}
steps:
  - mark: loaded
  - {call: {command: game.status}, id: st}
  - capture: {name: menu}
checks:
  all:
    - saves_unchanged: {}
    - single_player: {}
    - state: {path: results.st.scene, op: eq, value: MainMenu}
"""

REPO_TIER2 = """
name: repo-pathfinder
game: repo
profile: {name: repo-smoke, kind: minimal, source: Default, packages: [BepInEx-BepInExPack]}
session: {mode: singleplayer, level: Manor, seed: 42}
steps:
  - mark: trail-on
  - tap: f4
  - wait_for: {event: level.loaded, level: Manor, timeout_s: 10}
  - {call: {command: state.peek, args: {of: REPOPathfinder.Plugin, path: Ready}}, id: peek}
  - capture: {name: trail}
checks:
  all:
    - saves_unchanged: {}
    - event: {kind: level.loaded, match: {level: Manor}, min: 1}
    - state: {path: results.peek.value, op: eq, value: true}
"""


class MultiGameLabAndLauncherTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.P = config.load(fixtures.world_env(self.root), game="repo")
        fixtures.put(self.P.game_exe, b"MZ repo")
        fixtures.put(self.P.game_data_dir / "globalgamemanagers", b"data")

    def test_persist_redirect_lab_init_and_new_run_need_no_ror2_cloud_template(self):
        rec = lab.init(self.P)
        self.assertTrue(rec["built"])
        self.assertEqual(rec["game"], "repo")
        self.assertEqual(rec["saveMode"], "persist-redirect")
        self.assertFalse((self.P.lab_root / "cloud-template").exists())
        self.assertFalse(lab.init(self.P)["built"])

        run_dir = lab.new_run(self.P, "repo-smoke", "test")
        self.assertTrue((run_dir / "persist").is_dir())
        self.assertTrue((run_dir / "frames").is_dir())
        self.assertTrue((run_dir / "cloud").is_dir())

    def test_preflight_gates_experimental_game_and_uses_repo_steam_id_and_exe(self):
        lab.init(self.P)
        fixtures.put(self.P.appmanifest, '"AppState"\n{\n"appid" "3241660"\n"StateFlags" "4"\n"buildid" "999"\n}\n'.encode())
        with mock.patch.object(procs, "steam_running", return_value=True), \
                mock.patch.object(procs, "notification_state", return_value=5), \
                mock.patch.object(procs, "snapshot", return_value=[]):
            problems = launcher.preflight(self.P, None, end_stale=False)
            self.assertTrue(any("experimental" in p for p in problems), problems)
            pending = launcher.preflight(self.P, None, end_stale=False, allow_experimental=True)
            self.assertTrue(any("doctor --members" in p for p in pending), pending)
            launcher.record_members_checked(self.P, "999")
            self.assertEqual(launcher.preflight(self.P, None, end_stale=False, allow_experimental=True), [])

            # Detecting REPO.exe as already running (not Risk of Rain 2.exe).
            with mock.patch.object(procs, "snapshot", return_value=[procs.ProcEntry(99, 4, "REPO.exe")]):
                running = launcher.preflight(self.P, None, end_stale=False, allow_experimental=True)
                self.assertIn("R.E.P.O. is already running", running)
            with mock.patch.object(procs, "snapshot", return_value=[procs.ProcEntry(99, 4, "Risk of Rain 2.exe")]):
                self.assertEqual(launcher.preflight(self.P, None, end_stale=False, allow_experimental=True), [])

        argv = launcher.game_argv(self.P, "repo-smoke", self.P.lab_root / "runs" / "20261217-010000-repo")
        self.assertIn("3241660", argv)
        self.assertNotIn("632360", argv)
        self.assertFalse(launcher._crossplay_on({"values": {"egsToggle_h1": {"type": "dword", "data": 1}}}, self.P))
        # Verify non-cloud games do not fail C# SessionFile.Parse due to null testProfileGuid.
        self.assertEqual(self.P.spec.safety.save_mode, "persist-redirect")

    def test_manifest_check_follows_the_build_and_manifest_across_checkouts(self):
        p = replace(self.P, repo_root=self.root / "checkout")
        game = self.P.repo_root / "games" / "repo"
        folder = p.repo_root / "games" / "repo"
        for name in ("game.yaml", "schema.yaml", "guard-manifest.json"):
            fixtures.put(folder / name, (game / name).read_bytes())
        manifest = folder / "guard-manifest.json"
        original = manifest.read_bytes()
        lab.init(p)
        fixtures.put(p.appmanifest, b'"AppState" { "buildid" "999" }')
        fixtures.put(p.lab_root / "members-ok.json", b'{"buildId":"999","gameMembersSha":null}')
        self.assertFalse(launcher.members_checked(p, "999"))
        with mock.patch.object(procs, "run_ps", return_value="RESULT manifest pass=13 fail=0") as run:
            job = ready._members_job(p, lambda line: None)
            job[2]()
            self.assertIn("--verify-manifest", run.call_args.args[0])
            self.assertIsNone(ready._members_job(p, lambda line: None))
        self.assertFalse(launcher.members_checked(p, "1000"))
        manifest.write_bytes(original + b" ")
        self.assertFalse(launcher.members_checked(p, "999"))
        launcher.record_members_checked(p, "999")
        manifest.write_bytes(original)
        self.assertTrue(launcher.members_checked(p, "999"))

        def update_during_check(*args, **kwargs):
            manifest.write_bytes(original + b"\n")
            return "RESULT manifest pass=13 fail=0"

        with mock.patch.object(procs, "run_ps", side_effect=update_during_check):
            self.assertIsNone(ready.check_members(p, lambda line: None))
        self.assertFalse(launcher.members_checked(p, "999"))
        manifest.unlink()
        self.assertFalse(launcher.members_checked(p, "999"))

    def test_missing_install_or_missing_manifest_result_cannot_mark_a_game_checked(self):
        lab.init(self.P)
        with mock.patch.object(procs, "run_ps", return_value="PASS manifest_file_exists") as run:
            self.assertIsNone(ready.check_members(self.P, lambda line: None))
            run.assert_not_called()
            fixtures.put(self.P.appmanifest, b'"AppState" { "buildid" "999" }')
            self.assertIsNone(ready.check_members(self.P, lambda line: None))
            run.assert_called_once()
        self.assertFalse(launcher.members_checked(self.P, "999"))

    def test_session_names_the_game_connector_and_adapter(self):
        # The host loads only the adapter the session names; no name means no adapter.
        mm = self.P.spec.mod_manager
        self.assertEqual(launcher._session_game_fields(self.P), {
            "game": "repo", "connector": self.P.spec.connector,
            "adapter": Path(mm.adapter_dll).name if mm.adapter_dll else None})

    def test_redact_loads_for_non_ror2_game_without_language_or_userprofiles(self):
        ctx = redact.Context.load(self.P)
        self.assertEqual(ctx.profiles, ())
        self.assertIn("%USERPROFILE%", redact.text(str(self.P.locallow), ctx))

    def test_watcher_matches_target_game_exe(self):
        lab.init(self.P)
        run_dir = lab.new_run(self.P, "repo-smoke")
        w = watch.Watcher(self.P, run_dir.name)
        self.assertEqual(w._game_exe, "repo.exe")


class MultiGameCatalogAndScenarioTests(unittest.TestCase):
    def test_repo_smoke_requires_the_requested_session_and_a_later_shop_load(self):
        sc = scenario.Scenario.load(Path(__file__).resolve().parents[2] / "scenarios" / "repo-smoke.yaml")
        menu = {"kind": "level.loaded", "t": 1, "data": {"level": "Main Menu"}}
        start = {"kind": "session.start", "t": 2,
                 "data": {"mode": "singleplayer", "level": "Headman Manor", "seed": 42}}
        shop = {"kind": "level.loaded", "t": 5, "data": {"level": "Service Station"}}
        owner = {"kind": "input.owner", "t": 4, "data": {"owner": "Claude"}}

        def passes(*events):
            vr = {"events": [menu, owner, *events], "markers": [{"name": "start-manor", "t": 3}]}
            return all(checks.evaluate(c, vr).status == "PASS" for c in sc.checks["all"] if c["kind"] == "event")

        self.assertTrue(passes(start, shop))
        self.assertFalse(passes())
        self.assertFalse(passes(start))
        self.assertFalse(passes(shop))
        self.assertFalse(passes(start, dict(shop, t=1)))
        self.assertFalse(passes(dict(start, data=dict(start["data"], seed=43)), shop))

    def _load(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.yaml"
            path.write_text(text, encoding="utf-8")
            return scenario.Scenario.load(path)

    def test_protocol_capabilities_defaults_v1_and_reads_v11(self):
        v1 = catalog.protocol_capabilities({"protocol": 1, "armed": True})
        self.assertEqual(v1["protocolMinor"], 0)
        self.assertEqual(v1["adapter"]["game"], "ror2")
        self.assertIn("autopilot", v1["capabilities"])

        v11 = catalog.protocol_capabilities({
            "protocol": 1, "protocolMinor": 1,
            "connector": {"id": "unity-bepinex5", "version": "0.3.0"},
            "adapter": {"game": "repo", "version": "0.1.0", "tier": 2},
            "capabilities": ["guard.fail_dead", "peek", "calls.watch", "capture.frame"],
        })
        self.assertEqual(v11["protocolMinor"], 1)
        self.assertEqual(v11["adapter"]["game"], "repo")
        self.assertIn("peek", v11["capabilities"])
        self.assertNotIn("autopilot", v11["capabilities"])

    def test_repo_tier0_and_tier2_scenarios_validate_and_reject_ror2_only_verbs(self):
        sc0 = self._load(REPO_TIER0)
        self.assertEqual(sc0.game, "repo")
        self.assertEqual(sc0.run, {})
        self.assertEqual(sc0.session_command, "session.start")

        sc2 = self._load(REPO_TIER2)
        self.assertEqual(sc2.game, "repo")
        self.assertEqual(sc2.run["mode"], "singleplayer")
        self.assertEqual(sc2.session_command, "session.start")

        # RoR2-only button, event, command, and session arg are refused for R.E.P.O.
        with self.assertRaisesRegex(scenario.ScenarioError, "button"):
            self._load(REPO_TIER2.replace("tap: f4", "tap: special"))
        with self.assertRaisesRegex(scenario.ScenarioError, "no event"):
            self._load(REPO_TIER2.replace("level.loaded", "teleporter.state"))
        with self.assertRaisesRegex(scenario.ScenarioError, "items.give"):
            self._load(REPO_TIER2.replace("tap: f4", "give: {item: Hoof}"))
        with self.assertRaisesRegex(scenario.ScenarioError, "either run or session"):
            self._load(REPO_TIER2 + "\nrun: {mode: singleplayer}\n")
        with self.assertRaisesRegex(scenario.ScenarioError, "unknown game"):
            self._load(REPO_TIER0.replace("game: repo", "game: unknown-game"))

        # Generic unity-bepinex5 host commands & events lint cleanly for R.E.P.O.
        sc_input = self._load(REPO_TIER0.replace(
            "  - capture: {name: menu}",
            "  - {call: {command: input.key, args: {key: F4, for_s: 0.2}}}\n"
            "  - {call: {command: input.axis, args: {axis: Horizontal, value: 1, for_s: 0.25}}}\n"
            "  - capture: {name: menu}"
        ).replace(
            "    - single_player: {}",
            "    - single_player: {}\n    - event: {kind: scene.changed, match: {scene: MainMenu}, min: 0}"
        ))
        self.assertEqual(sc_input.game, "repo")


class MultiGameProfileConnectorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.env = fixtures.world_env(self.root)
        self.build_dir = self.root / "build_out"
        for name in ("RunPilot.Guard.dll", "RunPilot.dll", "RunPilot.Unity.Host.dll", "RunPilot.Adapter.REPO.dll", "RunPilot.Core.dll"):
            fixtures.put(self.build_dir / name, ("fake-" + name).encode())

    def _make_tmm_source(self, paths, source="Default"):
        src = paths.tmm_profiles / source
        for f in ("winhttp.dll", "doorstop_config.ini", ".doorstop_version"):
            fixtures.put(src / f, b"root")
        fixtures.put(src / "BepInEx" / "core" / "BepInEx.dll", b"core")
        fixtures.put(src / "BepInEx" / "plugins" / "BepInEx-BepInExPack" / "stub.txt", b"ok")
        fixtures.put(src / "mods.yml", (
            "- name: BepInEx-BepInExPack\n"
            "  versionNumber: {major: 5, minor: 4, patch: 2100}\n"
            "  enabled: true\n"
            "  dependencies: []\n"
        ).encode())

    def test_repo_profile_installs_unity_host_and_guard_manifest_and_verifies(self):
        p = config.load(self.env, game="repo")
        self._make_tmm_source(p)
        marker = profiles.create(p, "repo-smoke", "minimal", "Default", ["BepInEx-BepInExPack"], build_dir=self.build_dir)
        self.assertEqual(set(marker["runpilot"]), {"guard", "dll", "core", "adapter", "manifest"})

        prof = p.lab_root / "profiles" / "repo-smoke"
        self.assertTrue((prof / "BepInEx" / "patchers" / "RunPilot" / "RunPilot.Guard.dll").is_file())
        self.assertTrue((prof / "BepInEx" / "patchers" / "RunPilot" / "guard-manifest.json").is_file())
        self.assertTrue((prof / "BepInEx" / "plugins" / "RunPilot" / "RunPilot.Unity.Host.dll").is_file())
        self.assertTrue((prof / "BepInEx" / "plugins" / "RunPilot" / "RunPilot.Adapter.REPO.dll").is_file())
        self.assertTrue((prof / "BepInEx" / "plugins" / "RunPilot" / "RunPilot.Core.dll").is_file())
        self.assertFalse((prof / "BepInEx" / "plugins" / "RunPilot" / "RunPilot.dll").exists())

        manifest_data = json.loads((prof / "BepInEx" / "patchers" / "RunPilot" / "guard-manifest.json").read_text("utf-8"))
        self.assertEqual(manifest_data["game"], "repo")

        ok, problems = profiles.verify(p, "repo-smoke", build_dir=self.build_dir)
        self.assertTrue(ok, problems)

        # Tampering with guard-manifest.json is caught by verify().
        (prof / "BepInEx" / "patchers" / "RunPilot" / "guard-manifest.json").write_text('{"version":1,"game":"tampered"}', encoding="utf-8")
        ok, problems = profiles.verify(p, "repo-smoke", build_dir=self.build_dir)
        self.assertFalse(ok)
        self.assertTrue(any("guard-manifest.json" in x for x in problems), problems)

        # Refreshing restores guard-manifest.json and picks up an updated RunPilot.Unity.Host.dll.
        fixtures.put(self.build_dir / "RunPilot.Unity.Host.dll", b"updated-host-v2")
        ok, problems = profiles.verify(p, "repo-smoke", build_dir=self.build_dir)
        self.assertFalse(ok)
        self.assertTrue(any("RunPilot build changed" in x for x in problems), problems)

        profiles.refresh_runpilot(p, "repo-smoke", build_dir=self.build_dir)
        ok, problems = profiles.verify(p, "repo-smoke", build_dir=self.build_dir)
        self.assertTrue(ok, problems)
        self.assertEqual((prof / "BepInEx" / "plugins" / "RunPilot" / "RunPilot.Unity.Host.dll").read_bytes(), b"updated-host-v2")

    def test_ror2_profile_keeps_classic_three_dlls_without_guard_manifest(self):
        p = config.load(self.env, game="ror2")
        self._make_tmm_source(p)
        marker = profiles.create(p, "ror2-smoke", "minimal", "Default", ["BepInEx-BepInExPack"], build_dir=self.build_dir)
        self.assertEqual(set(marker["runpilot"]), {"guard", "dll", "core"})
        prof = p.lab_root / "profiles" / "ror2-smoke"
        self.assertTrue((prof / "BepInEx" / "plugins" / "RunPilot" / "RunPilot.dll").is_file())
        self.assertFalse((prof / "BepInEx" / "plugins" / "RunPilot" / "RunPilot.Unity.Host.dll").exists())
        self.assertFalse((prof / "BepInEx" / "patchers" / "RunPilot" / "guard-manifest.json").exists())
        ok, problems = profiles.verify(p, "ror2-smoke", build_dir=self.build_dir)
        self.assertTrue(ok, problems)


class MultiGameCliAndMcpTests(unittest.TestCase):
    def test_cli_games_lists_ror2_and_repo(self):
        out = io.StringIO()
        code = cli.main(["games"], out=out)
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("ror2: Risk of Rain 2", text)
        self.assertIn("repo: R.E.P.O.", text)
        self.assertIn("status=experimental", text)

    def test_cli_lab_init_with_game_flag_and_scenario_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = fixtures.world_env(root)
            out = io.StringIO()
            with mock.patch.dict("os.environ", env, clear=True):
                code = cli.main(["lab", "init", "--game", "repo"], out=out)
            self.assertEqual(code, 0)
            self.assertIn("lab ready for R.E.P.O.", out.getvalue())

            sc_path = root / "repo.yaml"
            sc_path.write_text(REPO_TIER2, encoding="utf-8")
            out2 = io.StringIO()
            with mock.patch.dict("os.environ", env, clear=True):
                code2 = cli.main(["scenario", "check", str(sc_path)], out=out2)
            self.assertEqual(code2, 0)
            self.assertIn("valid:", out2.getvalue())

    def test_mcp_setup_allowlist_adapts_to_selected_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_paths = config.load(fixtures.world_env(tmp), game="repo")
            srv = mcp_server.Server(paths=repo_paths)
            # RoR2-only items.give is refused for R.E.P.O.
            res = srv.guard(srv.setup, "items.give", {"item": "Hoof"})
            self.assertTrue(res.isError)
            self.assertIn("invalid_request:", res.content[0].text)
            # R.E.P.O. setup command level.set is allowed (passes allowlist and attempts to reach game).
            with mock.patch.object(srv, "game", return_value={"level": "Manor"}) as called:
                ok = srv.guard(srv.setup, "level.set", {"level": "Manor"})
            self.assertFalse(ok.isError)
            called.assert_called_once()


if __name__ == "__main__":
    unittest.main()
