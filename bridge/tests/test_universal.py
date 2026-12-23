"""Tests for universal multi-engine onboarding (onboard.py), direct-exe launch provider, Tier 0 external-watch
connector (extcap.py), and cross-game session_command / selftest generalization."""

import ctypes
import errno
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from ctypes import wintypes
from pathlib import Path
from unittest import mock

from runpilot import (boots, catalog, checks, config, extcap, fsutil, games, issuewatch, launcher, onboard, profiles,
                      selftest, watch)


def _fake_env(root, **extra):
    home = Path(root) / "home"
    env = {
        "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "TEMP": str(home / "AppData" / "Local" / "Temp"),
    }
    env.update(extra)
    return env


class OnboardScanTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_scan_and_init_unity_mono_steam(self):
        steam = self.root / "Steam"
        gdir = steam / "steamapps" / "common" / "CoopDemo"
        managed = gdir / "CoopDemo_Data" / "Managed"
        managed.mkdir(parents=True)
        (gdir / "CoopDemo.exe").write_bytes(b"MZ")
        (gdir / "UnityPlayer.dll").write_bytes(b"MZ")
        (gdir / "CoopDemo_Data" / "app.info").write_text("Acme Studio\nCoop Demo\n", encoding="utf-8")
        for dll in ("Assembly-CSharp.dll", "Facepunch.Steamworks.Win64.dll", "PhotonUnityNetworking.dll",
                    "UnityEngine.InsightsModule.dll", "Unity.InputSystem.dll"):
            (managed / dll).write_bytes(b"MZ")
        (steam / "steamapps" / "appmanifest_999111.acf").write_text(
            '"AppState"\n{\n  "appid" "999111"\n  "name" "Coop Demo"\n  "installdir" "CoopDemo"\n}\n',
            encoding="utf-8",
        )

        res = onboard.scan_dir(gdir)
        self.assertEqual(res.engine, "unity-mono")
        self.assertEqual(res.steam_app_id, "999111")
        self.assertEqual(res.connector, "unity-bepinex5")
        self.assertEqual(res.tier, 1)
        self.assertEqual(res.launch_provider, "steam-doorstop")
        self.assertEqual(res.locallow_rel, "Acme Studio/Coop Demo")
        self.assertEqual(res.registry_key, r"HKCU\Software\Acme Studio\Coop Demo")
        self.assertEqual(res.steam_packs, ("facepunch-v2",))
        self.assertEqual(res.network_packs, ("photon-pun",))
        self.assertTrue(res.has_insights)

        fake_repo = self.root / "repo"
        (fake_repo / "games").mkdir(parents=True)
        scan, spec, written = onboard.init_game("coop-demo", gdir, repo_root=fake_repo)
        self.assertEqual(spec.id, "coop-demo")
        self.assertEqual(spec.connector, "unity-bepinex5")
        self.assertEqual(spec.status, "experimental")
        self.assertEqual(len(written), 3)
        gm = json.loads((fake_repo / "games" / "coop-demo" / "guard-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(gm["localLowRel"], "Acme Studio/Coop Demo")
        self.assertEqual(gm["steamPacks"], ["facepunch-v2"])
        self.assertEqual(gm["networkPacks"], ["photon-pun"])

        # Refuses overwrite without --force
        with self.assertRaises(onboard.OnboardError):
            onboard.init_game("coop-demo", gdir, repo_root=fake_repo)
        onboard.init_game("coop-demo", gdir, repo_root=fake_repo, force=True)

    def test_scaffolded_manifest_states_every_key_the_guard_requires(self):
        # The guard refuses a manifest that leaves out registryBlock or steamPacks, so a game with no Steam
        # library still gets an empty steamPacks list rather than none.
        steam = self.root / "Steam"
        gdir = steam / "steamapps" / "common" / "SoloDemo"
        managed = gdir / "SoloDemo_Data" / "Managed"
        managed.mkdir(parents=True)
        (gdir / "SoloDemo.exe").write_bytes(b"MZ")
        (gdir / "UnityPlayer.dll").write_bytes(b"MZ")
        (managed / "Assembly-CSharp.dll").write_bytes(b"MZ")
        (steam / "steamapps" / "appmanifest_999222.acf").write_text(
            '"AppState"\n{\n  "appid" "999222"\n  "name" "Solo Demo"\n  "installdir" "SoloDemo"\n}\n',
            encoding="utf-8",
        )
        fake_repo = self.root / "repo"
        (fake_repo / "games").mkdir(parents=True)
        scan, spec, _ = onboard.init_game("solo-demo", gdir, repo_root=fake_repo)
        self.assertEqual((spec.connector, scan.steam_packs), ("unity-bepinex5", ()))
        gm = json.loads((fake_repo / "games" / "solo-demo" / "guard-manifest.json").read_text(encoding="utf-8"))
        self.assertIs(gm["registryBlock"], True)
        self.assertEqual(gm["steamPacks"], [])
        self.assertEqual(gm["networkPacks"], [])
        self.assertIn("localLowRel", gm)
        self.assertIsNone(gm["localLowRel"])

    def test_scan_unity_mono_steamworks_net_and_mirror(self):
        steam = self.root / "Steam2"
        gdir = steam / "steamapps" / "common" / "MirrorGame"
        managed = gdir / "MirrorGame_Data" / "Managed"
        managed.mkdir(parents=True)
        (gdir / "MirrorGame.exe").write_bytes(b"MZ")
        (gdir / "UnityPlayer.dll").write_bytes(b"MZ")
        for dll in ("Assembly-CSharp.dll", "Steamworks.NET.dll", "Mirror.dll"):
            (managed / dll).write_bytes(b"MZ")
        (steam / "steamapps" / "appmanifest_777222.acf").write_text(
            '"AppState"\n{\n  "appid" "777222"\n  "name" "Mirror Game"\n  "installdir" "MirrorGame"\n}\n',
            encoding="utf-8",
        )
        res = onboard.scan_dir(gdir)
        self.assertEqual(res.steam_packs, ("steamworks-net:Steamworks.NET.dll",))
        self.assertEqual(res.network_packs, ("mirror",))

    def test_scan_unity_il2cpp_unreal_godot_and_native(self):
        # 1. Unity IL2CPP (Steam)
        steam = self.root / "Steam3"
        il2 = steam / "steamapps" / "common" / "Il2Game"
        (il2 / "Il2Game_Data").mkdir(parents=True)
        (il2 / "Il2Game.exe").write_bytes(b"MZ")
        (il2 / "UnityPlayer.dll").write_bytes(b"MZ")
        (il2 / "GameAssembly.dll").write_bytes(b"MZ")
        (steam / "steamapps" / "appmanifest_555000.acf").write_text(
            '"AppState"\n{\n  "appid" "555000"\n  "name" "IL2 Game"\n  "installdir" "Il2Game"\n}\n',
            encoding="utf-8",
        )
        r = onboard.scan_dir(il2)
        self.assertEqual((r.engine, r.launch_provider, r.connector, r.tier), ("unity-il2cpp", "steam-direct", "external-watch", 0))

        # 2. Unreal Engine (non-Steam -> direct + external-watch)
        ue = self.root / "Standalone" / "UnrealProj"
        (ue / "MyProj" / "Binaries" / "Win64").mkdir(parents=True)
        (ue / "MyProj" / "Content" / "Paks").mkdir(parents=True)
        (ue / "MyProj" / "Binaries" / "Win64" / "MyProj-Win64-Shipping.exe").write_bytes(b"MZ")
        (ue / "MyProj" / "Content" / "Paks" / "pak0.pak").write_bytes(b"PAK")
        r = onboard.scan_dir(ue)
        self.assertEqual((r.engine, r.launch_provider, r.connector, r.tier, r.mod_manager),
                         ("unreal", "direct", "external-watch", 0, "none"))
        self.assertEqual(r.exe, "MyProj/Binaries/Win64/MyProj-Win64-Shipping.exe")

        # 3. Godot (non-Steam -> direct + external-watch)
        gd = self.root / "Standalone" / "GodotIndie"
        gd.mkdir(parents=True)
        (gd / "GodotIndie.exe").write_bytes(b"MZ")
        (gd / "GodotIndie.pck").write_bytes(b"GDPC")
        r = onboard.scan_dir(gd)
        self.assertEqual((r.engine, r.launch_provider, r.connector, r.tier), ("godot", "direct", "external-watch", 0))

        # 4. Generic Native Windows EXE
        nat = self.root / "Standalone" / "NativeApp"
        nat.mkdir(parents=True)
        (nat / "NativeApp.exe").write_bytes(b"MZ")
        r = onboard.scan_dir(nat)
        self.assertEqual((r.engine, r.launch_provider, r.connector, r.tier), ("native", "direct", "external-watch", 0))


class DirectExeAndExternalWatchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _make_external_game(self):
        gdir = self.root / "MyGodotGame"
        gdir.mkdir()
        (gdir / "MyGodotGame.exe").write_bytes(b"MZ")
        (gdir / "MyGodotGame.pck").write_bytes(b"GDPC")
        fake_repo = self.root / "repo"
        (fake_repo / "games").mkdir(parents=True)
        _, spec, _ = onboard.init_game("my-godot", gdir, repo_root=fake_repo)
        return gdir, fake_repo, spec

    def test_tier0_launch_is_refused_until_its_saves_are_redirected(self):
        # Tier 0 starts the game as it is and nothing redirects its saves yet, so pre-flight refuses it (rule 1).
        gdir, fake_repo, spec = self._make_external_game()
        with mock.patch.object(games, "REPO_ROOT", fake_repo), mock.patch.object(config, "REPO_ROOT", fake_repo):
            games.clear_cache()
            self.addCleanup(games.clear_cache)
            env = _fake_env(self.root, RUNPILOT_GAME_DIR=str(gdir), RUNPILOT_LAB=str(self.root / "lab"))
            P = config.load(env, game="my-godot")
            with mock.patch.object(launcher.procs, "steam_running", return_value=True), \
                    mock.patch.object(launcher.procs, "notification_state", return_value=5), \
                    mock.patch.object(launcher.procs, "snapshot", return_value=[]):
                problems = launcher.preflight(P, None, end_stale=False, allow_experimental=True)
        self.assertIn("%s can't keep its saves apart yet: save mode %s through external-watch isn't built, so RunPilot "
                      "won't launch it" % (spec.name, spec.safety.save_mode), problems)
        # The Tier 0 watcher no longer claims the game's saves are isolated.
        self.assertNotIn("save.isolated", watch.EXTERNAL_CAPABILITIES)

    def test_direct_exe_needs_no_steam_and_builds_vanilla_profile(self):
        gdir, fake_repo, spec = self._make_external_game()
        with mock.patch.object(games, "REPO_ROOT", fake_repo), mock.patch.object(config, "REPO_ROOT", fake_repo):
            games.clear_cache()
            self.addCleanup(games.clear_cache)
            # Notice: NO Steam directory and NO RUNPILOT_STEAM_ID3!
            env = _fake_env(self.root, RUNPILOT_GAME_DIR=str(gdir), RUNPILOT_LAB=str(self.root / "lab"))
            P = config.load(env, game="my-godot")
            self.assertEqual(P.game, "my-godot")
            self.assertEqual(P.game_exe, gdir / "MyGodotGame.exe")
            self.assertEqual(launcher.game_argv(P, "vanilla", P.lab_root / "runs" / "r1"), [str(P.game_exe)])

            # Vanilla profile create / verify / refresh without BepInEx or Thunderstore
            marker = profiles.create(P, "vanilla", "minimal", "none", [])
            self.assertEqual(marker["modManager"], "none")
            ok, problems = profiles.verify(P, "vanilla")
            self.assertTrue(ok, problems)
            profiles.refresh_runpilot(P, "vanilla")

            # watch.classify recognizes launched_pid as ours, and any other pid as foreign
            self.assertEqual(watch.classify("", "r1", P, pid=4321, launched_pid=4321), "ours")
            self.assertEqual(watch.classify("", "r1", P, pid=9999, launched_pid=4321), "foreign")
            self.assertEqual(watch.classify("", "r1", P), "foreign")

    def _vanilla_world(self):
        """(paths, its profiles folder) for a game without a mod manager."""
        gdir, fake_repo, _ = self._make_external_game()
        for target, name, value in ((games, "REPO_ROOT", fake_repo), (config, "REPO_ROOT", fake_repo), (fsutil, "RETRY_S", 0)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        games.clear_cache()
        self.addCleanup(games.clear_cache)
        P = config.load(_fake_env(self.root, RUNPILOT_GAME_DIR=str(gdir), RUNPILOT_LAB=str(self.root / "lab")),
                        game="my-godot")
        return P, P.lab_root / "profiles"

    def test_a_vanilla_profile_that_cannot_be_written_says_why_and_leaves_nothing(self):
        P, folder = self._vanilla_world()
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(profiles, "_write_marker", side_effect=full), \
                self.assertRaisesRegex(profiles.ProfileError, "couldn't build the profile.*No space left"):
            profiles.create(P, "vanilla", "minimal", "none", [])
        self.assertEqual(os.listdir(folder), [])

    def test_replacing_a_vanilla_profile_in_use_says_so_and_keeps_it(self):
        P, folder = self._vanilla_world()
        profiles.create(P, "vanilla", "minimal", "none", [])
        marker = (folder / "vanilla" / profiles.MARKER).read_bytes()
        with open(folder / "vanilla" / profiles.MARKER, "rb"), \
                self.assertRaisesRegex(profiles.ProfileError, "profile vanilla is in use"):
            profiles.create(P, "vanilla", "minimal", "none", [], replace=True)
        self.assertEqual(os.listdir(folder), ["vanilla"])
        self.assertEqual((folder / "vanilla" / profiles.MARKER).read_bytes(), marker)

    def test_steam_direct_claims_only_first_unclaimed_process_and_flags_race(self):
        steam = self.root / "SteamRace"
        gdir = steam / "steamapps" / "common" / "Il2Demo"
        (gdir / "Il2Demo_Data").mkdir(parents=True)
        (gdir / "Il2Demo.exe").write_bytes(b"MZ")
        (gdir / "UnityPlayer.dll").write_bytes(b"MZ")
        (gdir / "GameAssembly.dll").write_bytes(b"MZ")
        (steam / "steamapps" / "appmanifest_555001.acf").write_text(
            '"AppState"\n{\n  "appid" "555001"\n  "name" "Il2 Demo"\n  "installdir" "Il2Demo"\n}\n',
            encoding="utf-8",
        )
        fake_repo = self.root / "repo-race"
        (fake_repo / "games").mkdir(parents=True)
        onboard.init_game("il2-demo", gdir, repo_root=fake_repo)
        with mock.patch.object(games, "REPO_ROOT", fake_repo), mock.patch.object(config, "REPO_ROOT", fake_repo):
            games.clear_cache()
            self.addCleanup(games.clear_cache)
            env = _fake_env(self.root, RUNPILOT_STEAM=str(steam), RUNPILOT_STEAM_ID3="12345",
                            RUNPILOT_LAB=str(self.root / "lab-race"))
            P = config.load(env, game="il2-demo")
            run_id = "20261217-120000-race"
            (P.lab_root / "runs" / run_id).mkdir(parents=True)
            # Standalone classify never blindly claims a process without claim_external=True
            self.assertEqual(watch.classify("", run_id, P, pid=100), "foreign")
            self.assertEqual(watch.classify("", run_id, P, pid=100, claim_external=True), "ours")
            # A Doorstop command line inside tmm_profiles is still "his" even with claim_external=True
            his_cmd = 'Il2Demo.exe --doorstop-target "%s"' % (P.tmm_profiles / "Default" / "BepInEx" / "core" / "BepInEx.Preloader.dll")
            self.assertEqual(watch.classify(his_cmd, run_id, P, pid=100, claim_external=True), "his")

            class _FakeExpect:
                created = 133000000000000000

            class _FakeHandle:
                def __init__(self, pid):
                    self.pid = pid
                def cmdline(self):
                    return str(P.game_exe)
                def expect(self, run_id=None):
                    return _FakeExpect()
                def wait(self, ms):
                    return False
                def close(self):
                    pass

            class _Entry:
                def __init__(self, pid):
                    self.pid = pid
                    self.exe = P.game_exe.name

            class _Clock:
                def time(self):
                    return 1700000000.0
                def monotonic(self):
                    return 100.0

            w = watch.Watcher(P, run_id, clock=_Clock())
            handles = {101: _FakeHandle(101), 202: _FakeHandle(202)}
            with mock.patch.object(watch.procs, "snapshot", return_value=[_Entry(101), _Entry(202)]), \
                 mock.patch.object(watch.procs, "open_process", side_effect=lambda p: handles.get(p)), \
                 mock.patch.object(watch.Watcher, "_focus"), mock.patch.object(watch.Watcher, "_cursor"):
                with self.assertRaisesRegex(launcher.LaunchError, "another launcher raced"):
                    w.tick()
            self.assertEqual(w.seen[101].kind, "ours")
            self.assertEqual(w.seen[202].kind, "foreign")

    def test_mean_brightness_bgra(self):
        self.assertEqual(extcap.mean_brightness_bgra(b""), 0.0)
        self.assertEqual(extcap.mean_brightness_bgra(b"\x00\x00\x00\xff" * 4), 0.0)
        self.assertEqual(extcap.mean_brightness_bgra(b"\xff\xff\xff\xff" * 4), 255.0)
        self.assertAlmostEqual(extcap.mean_brightness_bgra(b"\x00\xff\x00\xff" * 4), 182.38, places=2)
        self.assertAlmostEqual(extcap.mean_brightness_bgra(b"\x00\x00\xff\xff" * 4), 54.21, places=2)

    def test_live_extcap_window_capture_and_wm_close(self):
        """Spawns a real no-activate Win32 window in a child Python process and exercises extcap end-to-end:
        find_window, PrintWindow JPEG capture via built-in gdiplus.dll, ExternalClient calls, and WM_CLOSE."""
        script = r"""
import ctypes, time
from ctypes import wintypes
u = ctypes.WinDLL('user32', use_last_error=True)
g = ctypes.WinDLL('gdi32', use_last_error=True)
k = ctypes.WinDLL('kernel32', use_last_error=True)
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
class WNDCLASSW(ctypes.Structure):
    _fields_ = [('style', wintypes.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', ctypes.c_int),
                ('cbWndExtra', ctypes.c_int), ('hInstance', wintypes.HINSTANCE), ('hIcon', wintypes.HICON),
                ('hCursor', wintypes.HCURSOR), ('hbrBackground', wintypes.HBRUSH),
                ('lpszMenuName', wintypes.LPCWSTR), ('lpszClassName', wintypes.LPCWSTR)]
u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u.DefWindowProcW.restype = ctypes.c_ssize_t
def proc(h, m, w, l):
    if m == 0x0010:
        u.DestroyWindow(h)
        return 0
    if m == 0x0002:
        u.PostQuitMessage(0)
        return 0
    return u.DefWindowProcW(h, m, w, l)
cb = WNDPROC(proc)
inst = k.GetModuleHandleW(None)
brush = g.CreateSolidBrush(0x0080C040)
wc = WNDCLASSW(0, cb, 0, 0, inst, None, None, brush, None, 'RunPilotExtCapTest')
u.RegisterClassW(ctypes.byref(wc))
hwnd = u.CreateWindowExW(0x08000080, 'RunPilotExtCapTest', 'RunPilot Tier0 Window', 0x80000000,
                         40, 40, 240, 160, None, None, inst, None)
u.ShowWindow(hwnd, 4)
u.UpdateWindow(hwnd)
msg = wintypes.MSG()
while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
    u.TranslateMessage(ctypes.byref(msg))
    u.DispatchMessageW(ctypes.byref(msg))
"""
        proc_sub = subprocess.Popen([sys.executable, "-B", "-I", "-c", script])
        self.addCleanup(lambda: proc_sub.kill() if proc_sub.poll() is None else None)

        win = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            win = extcap.find_window(proc_sub.pid)
            if win is not None:
                break
            time.sleep(0.1)
        self.assertIsNotNone(win, "child Win32 window did not appear")
        hwnd, title, rect = win
        self.assertEqual(title, "RunPilot Tier0 Window")

        # Exercise ExternalClient capture.save, game.status, harness.mark, and quit (WM_CLOSE)
        gdir, fake_repo, _ = self._make_external_game()
        with mock.patch.object(games, "REPO_ROOT", fake_repo), mock.patch.object(config, "REPO_ROOT", fake_repo):
            games.clear_cache()
            self.addCleanup(games.clear_cache)
            env = _fake_env(self.root, RUNPILOT_GAME_DIR=str(gdir), RUNPILOT_LAB=str(self.root / "lab"))
            P = config.load(env, game="my-godot")
            run_dir = P.lab_root / "runs" / "20261217-120000-ext"
            run_dir.mkdir(parents=True)
            (run_dir / "hello.json").write_text(json.dumps({"ready": True, "pid": proc_sub.pid}), encoding="utf-8")

            class _WrapProc:
                pid = proc_sub.pid
                def wait(self, ms):
                    if ms == 0:
                        return proc_sub.poll() is not None
                    try:
                        proc_sub.wait(timeout=ms / 1000.0)
                        return True
                    except subprocess.TimeoutExpired:
                        return False

            cli = extcap.ExternalClient(P, "20261217-120000-ext", run_dir, _WrapProc(), None)
            st = cli.call("game.status")
            self.assertEqual(st["connector"], "external-watch")
            self.assertEqual(st["window"]["title"], "RunPilot Tier0 Window")

            mk = cli.call("harness.mark", {"name": "tier0-check"})
            self.assertEqual(mk["seq"], 1)

            cap = cli.call("capture.save", {"name": "tier0-shot"})
            jpg = Path(cap["path"])
            self.assertTrue(jpg.is_file())
            raw = jpg.read_bytes()
            self.assertTrue(raw.startswith(b"\xff\xd8") and raw.endswith(b"\xff\xd9"))
            self.assertEqual(cap["bytes"], len(raw))
            self.assertGreater(cap["bytes"], 0)
            self.assertIsInstance(cap["brightness"], float)
            self.assertTrue(0.0 <= cap["brightness"] <= 255.0)
            self.assertEqual(cap["capturePath"], "printwindow")

            cli.quit()
            self.assertIsNotNone(proc_sub.wait(timeout=5))
            exit_rec = json.loads((run_dir / "exit.json").read_text(encoding="utf-8"))
            self.assertEqual(exit_rec["reason"], "quit-requested")


class SessionCommandGeneralizationTests(unittest.TestCase):
    def test_session_start_handled_like_run_start(self):
        events = [
            {"seq": 1, "t": 1.0, "kind": "harness.ready"},
            {"seq": 2, "t": 5.0, "kind": "session.start"},
            {"seq": 3, "t": 10.0, "kind": "level.loaded"},
            {"seq": 4, "t": 20.0, "kind": "session.start"},
        ]
        logs = [{"t": 2.0, "text": "boot"}, {"t": 8.0, "text": "run1"}, {"t": 25.0, "text": "run2"}]
        split = list(issuewatch._runs(events, logs))
        self.assertEqual(len(split), 2)
        self.assertEqual([l["text"] for l in split[0][1]], ["boot", "run1"])
        self.assertEqual([l["text"] for l in split[1][1]], ["run2"])

        boot = checks.boot_logs({"events": events, "logs": logs})
        self.assertEqual([l["text"] for l in boot], ["boot"])

    def test_selftest_probe_call_varies_by_game(self):
        tmp = Path(tempfile.mkdtemp(prefix="rp-probe-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        env = _fake_env(tmp, RUNPILOT_STEAM_ID3="12345")
        self.assertEqual(selftest._probe_call(config.load(env, game="ror2"))[0], "console.run")
        self.assertEqual(selftest._probe_call(config.load(env, game="repo"))[0], "harness.mark")

    def test_selftest_needs_the_flag_for_an_experimental_game(self):
        tmp = Path(tempfile.mkdtemp(prefix="rp-ext-flag-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        gdir = tmp / "GodotGame"
        gdir.mkdir()
        (gdir / "GodotGame.exe").write_bytes(b"MZ")
        fake_repo = tmp / "repo"
        (fake_repo / "games").mkdir(parents=True)
        onboard.init_game("godot-game", gdir, repo_root=fake_repo)
        with mock.patch.object(games, "REPO_ROOT", fake_repo), mock.patch.object(config, "REPO_ROOT", fake_repo):
            games.clear_cache()
            self.addCleanup(games.clear_cache)
            env = _fake_env(tmp, RUNPILOT_GAME_DIR=str(gdir), RUNPILOT_LAB=str(tmp / "lab"))
            P = config.load(env, game="godot-game")
            lines = []
            with mock.patch.object(launcher, "launch") as launch:
                self.assertEqual(selftest.run(P, "vanilla", lines.append), 2)
            launch.assert_not_called()
            self.assertTrue(any("--allow-experimental" in line for line in lines), lines)
        from runpilot import cli
        ns = cli._parser().parse_args(["selftest", "vanilla", "--allow-experimental"])
        self.assertTrue(ns.allow_experimental)

    def test_selftest_registry_row_without_a_key_proves_nothing(self):
        rows = selftest.Rows(lambda _line: None)
        selftest._registry_row(rows, "1 boot: the registry key matches", {"notApplicable": True})
        self.assertEqual((rows.count(selftest.UNPROVEN), rows.count(selftest.PASS)), (1, 0))

    def test_selftest_registry_row_names_what_changed_and_shows_no_text_value(self):
        def value(name, before, after):
            return [{"name": name, "type": "string", "before": before, "after": after}]
        rows = selftest.Rows(lambda _line: None)
        clean = {"changed": [], "added": [], "removed": [], "lastWriteChanged": False}
        check = dict(clean, deviceId="unchanged", early=dict(clean, changed=value("a_h1", "secret-1", "x")))
        selftest._registry_row(rows, "passes", check)
        selftest._registry_row(rows, "fails", dict(check, changed=value("b_h2", "secret-2", "secret-3")))
        selftest._registry_row(rows, "missing", None)
        self.assertEqual([row[1] for row in rows.rows], [selftest.PASS, selftest.FAIL, selftest.FAIL])
        self.assertNotIn("secret", str(rows.rows))
        self.assertIn("b_h2 changed", rows.rows[1][2])
        self.assertIn("missing", rows.rows[2][2])

    def test_selftest_unarmed_row_takes_only_a_fail_dead_end(self):
        ended = selftest._unarmed_ended
        self.assertTrue(ended({"exit": {"reason": "guard:SaveSlot: not armed"}})[0])
        # A missed hello can leave an unarmed game running long enough to rotate the player's backups.
        self.assertFalse(ended({"failure": "the game didn't say hello within 90 s"})[0])
        self.assertFalse(ended({"failure": "the game ended without an exit record (a crash or a kill)"})[0])
        self.assertFalse(ended({"exit": {"reason": "quit-requested"}})[0])
        self.assertFalse(ended({"failure": "the game ended itself: lobby"})[0])
        self.assertFalse(ended(None)[0])

    def test_selftest_external_watch_never_fakes_pass_on_unprovable_items(self):
        tmp = Path(tempfile.mkdtemp(prefix="rp-ext-st-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        gdir = tmp / "GodotGame"
        gdir.mkdir()
        (gdir / "GodotGame.exe").write_bytes(b"MZ")
        (gdir / "GodotGame.pck").write_bytes(b"GDPC")
        fake_repo = tmp / "repo"
        (fake_repo / "games").mkdir(parents=True)
        onboard.init_game("godot-game", gdir, repo_root=fake_repo)
        with mock.patch.object(games, "REPO_ROOT", fake_repo), mock.patch.object(config, "REPO_ROOT", fake_repo):
            games.clear_cache()
            self.addCleanup(games.clear_cache)
            env = _fake_env(tmp, RUNPILOT_GAME_DIR=str(gdir), RUNPILOT_LAB=str(tmp / "lab"))
            P = config.load(env, game="godot-game")
            rows = selftest.Rows(lambda _line: None)
            selftest.fail_dead(P, "vanilla", rows)
            selftest.exit_paths(P, "vanilla", rows)
            self.assertEqual(rows.count(selftest.PASS), 0)
            self.assertEqual(rows.count(selftest.UNPROVEN), 2)
