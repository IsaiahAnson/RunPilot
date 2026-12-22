"""Tests for the unreal-native connector: a sample Unreal game's manifest, the command line its plugin reads, pre-flight,
the guard wait, the exit reason an Unreal game leaves when it ends itself, and where its crash reports are."""

import os
import re
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

from runpilot import baseline, config, games, jsonio, launcher, watch

GAME = "ue-sample"

# A packaged lab build of an Unreal game that carries the plugin, as games/<id>/game.yaml describes one.
SAMPLE = """\
id: ue-sample
name: Unreal sample
status: experimental
connector: unreal-native
tier: 1

launch:
  provider: direct
  install_dir: Sample
  exe: Sample/Binaries/Win64/Sample.exe
  data_dir: Sample
  managed_rel: null
  config_rel: null
  history_rel: null
  language_rel: null
  crash_exes:
    - crashreportclient.exe
  gui_exes: []
  window:
    width: 1280
    height: 720
  extra_args: []

mod_manager:
  provider: none
  contaminating_packages: []
  mmhook_file: null
  members_file: null

safety:
  lab_dir_legacy: null
  save_mode: ue-userdir
  locallow_rel: null
  crash_rel: null
  registry_key: null
  crossplay_registry_prefix: null
  steam_cloud: false
  baseline_sources:
    - key: game_root
      path: "{game_dir}"
      kind: top
      required: true
    - key: game_saved
      path: "{game_data_dir}/Saved"
      kind: tree
      required: false
    - key: user_saved
      path: "{local_app_data}/Sample/Saved"
      kind: tree
      required: false
"""


def _env(root, **extra):
    home = Path(root) / "home"
    env = {
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "TEMP": str(home / "AppData" / "Local" / "Temp"),
    }
    env.update(extra)
    return env


class UnrealCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.game_dir = self.root / "Build" / "Windows"
        exe = self.game_dir / "Sample" / "Binaries" / "Win64" / "Sample.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"MZ")
        # The sample game lives in a repo of its own, so these tests don't depend on which games are checked in.
        repo = self.root / "repo"
        manifest = repo / "games" / GAME / "game.yaml"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(SAMPLE, encoding="utf-8")
        for module in (config, games):
            patcher = mock.patch.object(module, "REPO_ROOT", repo)
            patcher.start()
            self.addCleanup(patcher.stop)
        games.clear_cache()
        self.addCleanup(games.clear_cache)

    def load(self, lab="Lab"):
        return config.load(_env(self.root, RUNPILOT_GAME_DIR=str(self.game_dir), RUNPILOT_LAB=str(self.root / lab)),
                           game=GAME)

    def preflight(self, paths):
        with mock.patch.object(launcher.procs, "steam_running", return_value=False), \
                mock.patch.object(launcher.procs, "notification_state", return_value=5), \
                mock.patch.object(launcher.procs, "snapshot", return_value=[]):
            return [str(p) for p in launcher.preflight(paths, None, end_stale=False, allow_experimental=True)]

    def run_at(self, age_s, guard=None, expect="ours"):
        P = self.load()
        run_dir = P.lab_root / "runs" / "20261217-010000-lab"
        run_dir.mkdir(parents=True)
        if guard is not None:
            jsonio.write_atomic(run_dir / "guard.json", guard)
        r = watch.Run.__new__(watch.Run)
        r.paths, r.run_dir, r.expect_kind, r.phase, r.failure = P, run_dir, expect, "guard", None
        r.clock = mock.Mock()
        r.clock.monotonic.return_value = 100.0 + age_s
        game = mock.Mock(pid=4321, start_mono=100.0)
        r.watcher = mock.Mock(game=game, kill_after_s=None)
        r.watcher.game_exited.return_value = False
        r.logged = []
        r.log = lambda kind, data=None: r.logged.append(kind)
        return r


class ManifestTests(UnrealCase):
    def test_an_unreal_game_starts_directly_through_the_unreal_connector_and_keeps_no_machine_path(self):
        spec = games.load(GAME)
        self.assertEqual((spec.connector, spec.launch.provider, spec.safety.save_mode),
                         ("unreal-native", "direct", "ue-userdir"))
        self.assertFalse(PureWindowsPath(spec.launch.install_dir).is_absolute())
        self.assertFalse(spec.safety.steam_cloud)
        self.assertIsNone(spec.safety.registry_key)
        self.assertEqual(spec.status, "experimental")

    def test_an_unreal_manifest_with_a_steam_provider_is_refused(self):
        repo = self.root / "other"
        bad = SAMPLE.replace("id: ue-sample", "id: ue-steam").replace("provider: direct",
                                                                    'provider: steam-direct\n  steam_app_id: "1"')
        path = repo / "games" / "ue-steam" / "game.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(bad, encoding="utf-8")
        with self.assertRaises(games.GameError) as cm:
            games.load_manifest(path)
        self.assertIn("must be direct for the unreal-native connector", str(cm.exception))

    def test_the_session_names_the_connector_the_plugin_checks(self):
        fields = launcher._session_game_fields(self.load())
        self.assertEqual(fields, {"game": GAME, "connector": "unreal-native", "adapter": None})


class CommandLineTests(UnrealCase):
    def test_the_game_gets_its_session_and_the_run_persist_folder(self):
        P = self.load()
        run_dir = P.lab_root / "runs" / "20261217-010000-lab"
        argv = launcher.game_argv(P, "lab", run_dir)
        self.assertEqual(argv[0], str(P.game_exe))
        self.assertIn("-RunPilotSession=%s" % (run_dir / "session.json"), argv)
        self.assertIn("-UserDir=%s" % (run_dir / "persist"), argv)
        for arg in ("-windowed", "-ResX=1280", "-ResY=720"):
            self.assertIn(arg, argv)
        self.assertFalse([a for a in argv if a.startswith("--")], argv)      # no Doorstop or BepInEx arguments

    def test_without_runpilot_the_saves_still_go_to_the_run(self):
        P = self.load()
        run_dir = P.lab_root / "runs" / "20261217-010000-lab"
        argv = launcher.game_argv(P, "lab", run_dir, runpilot=False)
        self.assertFalse([a for a in argv if a.startswith("-RunPilotSession")], argv)
        self.assertIn("-UserDir=%s" % (run_dir / "persist"), argv)


class PreflightTests(UnrealCase):
    def test_the_unreal_save_mode_is_carried_out(self):
        self.assertIn(("unreal-native", "ue-userdir"), launcher.SAVE_MODES_DONE)
        problems = self.preflight(self.load())
        self.assertFalse([p for p in problems if "can't keep its saves apart" in p], problems)

    def test_a_lab_path_unreal_would_cut_is_refused(self):
        problems = self.preflight(self.load("Lab Dir"))
        self.assertTrue([p for p in problems if "space or a quote" in p], problems)

    def test_a_lab_path_without_a_space_passes(self):
        if re.search(r'[\s"]', str(self.root)):
            self.skipTest("this PC's temp folder has a space in its path")
        problems = self.preflight(self.load())
        self.assertFalse([p for p in problems if "space or a quote" in p], problems)


class BaselineTests(UnrealCase):
    def test_local_app_data_is_a_save_place(self):
        P = self.load()
        local = self.root / "home" / "AppData" / "Local"
        self.assertEqual(baseline._resolve_source_path(P, "{local_app_data}/Sample/Saved"), local / "Sample" / "Saved")
        found = {s.key: s for s in baseline.sources(P)}
        self.assertEqual(found["user_saved"].path, local / "Sample" / "Saved")
        self.assertEqual(found["game_saved"].path, self.game_dir / "Sample" / "Saved")
        self.assertTrue(found["game_root"].required)


class GuardTests(UnrealCase):
    """The watcher's guard wait for an Unreal game: guard.json alone, with no BepInEx log to read."""

    def test_a_finished_guard_moves_on_to_hello(self):
        r = self.run_at(2.0, {"pid": 4321, "finished": True})
        r._guard()
        self.assertEqual(r.phase, "hello")
        self.assertIn("guard_ok", r.logged)

    def test_no_guard_yet_waits_until_the_deadline(self):
        r = self.run_at(launcher.GUARD_DEADLINE_S - 1)
        r._guard()
        self.assertEqual(r.phase, "guard")
        self.assertEqual(r.watcher.kill_after_s, launcher.GUARD_DEADLINE_S)

    def test_no_guard_by_the_deadline_fails(self):
        r = self.run_at(launcher.GUARD_DEADLINE_S)
        with self.assertRaises(launcher.LaunchError) as cm:
            r._guard()
        self.assertIn("the guard didn't run", str(cm.exception))

    def test_a_guard_of_another_process_is_no_guard(self):
        r = self.run_at(launcher.GUARD_DEADLINE_S, {"pid": 99, "finished": True})
        with self.assertRaises(launcher.LaunchError) as cm:
            r._guard()
        self.assertIn("the guard didn't run", str(cm.exception))

    def test_an_unfinished_guard_by_the_deadline_fails(self):
        r = self.run_at(launcher.GUARD_DEADLINE_S, {"pid": 4321, "finished": False})
        with self.assertRaises(launcher.LaunchError) as cm:
            r._guard()
        self.assertIn("the guard didn't finish", str(cm.exception))

    def test_a_lab_boot_is_left_to_end_itself(self):
        r = self.run_at(launcher.GUARD_DEADLINE_S * 2, expect="lab")
        r._guard()
        self.assertEqual(r.phase, "guard")


class ExitTests(UnrealCase):
    def ended(self, reason):
        r = self.run_at(60.0)
        r.phase = "running"
        r.watcher.game_exited.return_value = True
        r._ending = lambda: None
        jsonio.write_atomic(r.run_dir / "exit.json", {"reason": reason, "code": 0})
        self.assertTrue(r._exited())
        return r.failure

    def test_a_game_that_ended_itself_is_an_ordinary_end(self):
        self.assertIsNone(self.ended("game-exit"))

    def test_a_safety_exit_is_still_a_failure(self):
        self.assertEqual(self.ended("lobby"), "the game ended itself: lobby")


class CrashTests(UnrealCase):
    def test_crash_reports_come_from_the_runs_user_folder(self):
        """An ensure writes a crash report under -UserDir: the stop lists this run's new ones and keeps a copy."""
        P = self.load()
        run_dir = P.lab_root / "runs" / "20261217-010000-lab"
        crashes = run_dir / "persist" / "Saved" / "Crashes"
        old, new = crashes / "UECC-Windows-old", crashes / "UECC-Windows-new"
        for folder, text in ((old, b"old"), (new, b"new")):
            folder.mkdir(parents=True)
            (folder / "CrashContext.runtime-xml").write_bytes(text)
        since = 1_800_000_000
        os.utime(old, (since - 3600, since - 3600))
        os.utime(new, (since + 30, since + 30))
        self.assertEqual(launcher._crashes(P, run_dir, since, []), ["UECC-Windows-new"])
        self.assertEqual((run_dir / "crashes" / "UECC-Windows-new" / "CrashContext.runtime-xml").read_bytes(), b"new")
        self.assertFalse((run_dir / "crashes" / "UECC-Windows-old").exists())

    def test_no_crash_folder_is_no_crash(self):
        P = self.load()
        run_dir = P.lab_root / "runs" / "20261217-010000-lab"
        run_dir.mkdir(parents=True)
        self.assertEqual(launcher._crashes(P, run_dir, 1_800_000_000, []), [])


if __name__ == "__main__":
    unittest.main()
