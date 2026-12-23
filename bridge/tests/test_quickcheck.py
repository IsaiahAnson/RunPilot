"""Quick check of a mod without a scenario (issue #90): resolving a mod folder or package name, building its lab
profile with dependencies, playing one short stage through the fake game harness, and reporting loaded, mod-named
errors and startup time added."""

import _winapi
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from runpilot import boots, cli, jsonio, lab, mcp_server, profiles, quickcheck, ready, report, rounds, scenario
from tests import fake_host, fixtures, test_scenario


class ProfileNameTests(unittest.TestCase):
    def test_short_name_becomes_check_slug(self):
        self.assertEqual(quickcheck.profile_name_for("MyMod", "Author-MyMod"), "check-mymod")
        self.assertEqual(quickcheck.profile_name_for("Cool_Mod.2", "Author-Cool_Mod.2"), "check-cool-mod-2")

    def test_long_name_is_truncated_with_deterministic_hash(self):
        first = quickcheck.profile_name_for("AVeryLongRiskOfRain2ModNameIndeed", "Author-AVeryLongRiskOfRain2ModNameIndeed")
        second = quickcheck.profile_name_for("AVeryLongRiskOfRain2ModNameIndeed", "Author-AVeryLongRiskOfRain2ModNameIndeed")
        other = quickcheck.profile_name_for("AVeryLongRiskOfRain2ModNameIndeed", "Other-AVeryLongRiskOfRain2ModNameIndeed")
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertLessEqual(len(first), 32)
        profiles.check_name(first)

    def test_non_alphanumeric_name_gets_fallback_slug(self):
        name = quickcheck.profile_name_for("___", "___")
        self.assertTrue(name.startswith("check-mod-"))
        profiles.check_name(name)


class ResolveTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.P = fixtures.make_world(self.root)
        self.src = fixtures.make_fake_default(self.P)
        self.build = fixtures.make_build_dir(self.root)
        self.home = self.root / "home"
        self.projects = self.home / "Projects"
        self.projects.mkdir(parents=True, exist_ok=True)

    def junction(self, target, link):
        Path(target).mkdir(parents=True, exist_ok=True)
        _winapi.CreateJunction(str(target), str(link))
        self.addCleanup(lambda: os.rmdir(link) if os.path.lexists(link) else None)


class ResolvePackageTests(ResolveTestCase):
    def test_resolves_exact_package_case_insensitive_and_versioned(self):
        for asked in ("amogus_lovers-StandaloneAncientScepter",
                      "AMOGUS_LOVERS-standaloneancientscepter",
                      "amogus_lovers-StandaloneAncientScepter-1.1.38"):
            with self.subTest(asked=asked):
                t = quickcheck.resolve(self.P, asked)
                self.assertEqual(t.kind, "package")
                self.assertEqual(t.name, "amogus_lovers-StandaloneAncientScepter")
                self.assertEqual(t.short_name, "StandaloneAncientScepter")
                self.assertEqual(t.packages, ["amogus_lovers-StandaloneAncientScepter"])
                self.assertEqual(t.guids, [fixtures.SCEPTER_GUID])
                self.assertEqual(t.dlls, ["AncientScepter.dll"])
                self.assertEqual(t.sideloads, [])
                self.assertFalse(t.is_patcher)

    def test_resolves_unique_short_name(self):
        t = quickcheck.resolve(self.P, "DebugToolkit")
        self.assertEqual(t.name, "IHarbHD-DebugToolkit")
        self.assertEqual(t.guids, ["iHarbHD.DebugToolkit"])
        self.assertEqual(t.profile_name, "check-debugtoolkit")

    def test_ambiguous_short_name_refused(self):
        fixtures.add_package(self.src, "Other-DebugToolkit", "1.0.0")
        with self.assertRaises(profiles.ProfileError) as cm:
            quickcheck.resolve(self.P, "DebugToolkit")
        self.assertIn("more than one package", str(cm.exception))
        self.assertIn("IHarbHD-DebugToolkit", str(cm.exception))
        self.assertIn("Other-DebugToolkit", str(cm.exception))

    def test_resolves_tmm_package_folder_path(self):
        folder = self.src / "BepInEx" / "plugins" / "amogus_lovers-StandaloneAncientScepter"
        t = quickcheck.resolve(self.P, str(folder))
        self.assertEqual(t.kind, "package")
        self.assertEqual(t.name, "amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(t.guids, [fixtures.SCEPTER_GUID])

    def test_resolves_patcher_package_without_plugin_guid(self):
        t = quickcheck.resolve(self.P, "RiskofThunder-HookGenPatcher")
        self.assertEqual(t.guids, [])
        self.assertEqual(t.dlls, ["BepInEx.MonoMod.HookGenPatcher.dll"])
        self.assertTrue(t.is_patcher)

    def test_refuses_unknown_disabled_and_excluded_packages(self):
        for asked, want in (("NoSuch-Mod", "no package named"),
                            ("Fake-Disabled", "disabled in the source profile"),
                            ("RiskofThunder-BepInEx_GUI", "left out of every lab profile")):
            with self.subTest(asked=asked), self.assertRaises(profiles.ProfileError) as cm:
                quickcheck.resolve(self.P, asked)
            self.assertIn(want, str(cm.exception))

    def test_extra_deps_and_custom_profile_name(self):
        t = quickcheck.resolve(self.P, "IHarbHD-DebugToolkit", profile="my-check", extra_deps=["RiskofThunder-R2API_Core"])
        self.assertEqual(t.profile_name, "my-check")
        self.assertEqual(t.packages, ["IHarbHD-DebugToolkit", "RiskofThunder-R2API_Core"])
        with self.assertRaises(profiles.ProfileError):
            quickcheck.resolve(self.P, "IHarbHD-DebugToolkit", profile="Bad_Name!")


class ResolveFolderTests(ResolveTestCase):
    def test_flat_folder_auto_discovers_bepin_dependency_from_source(self):
        mod_dir = self.projects / "CoolMod"
        fixtures.make_plugin_dll(mod_dir / "CoolMod.dll", "com.me.coolmod", deps=["com.bepis.r2api"])
        fixtures.put(mod_dir / "assets" / "data.json", b"{}")
        fixtures.put(mod_dir / "README.md", b"# CoolMod")

        t = quickcheck.resolve(self.P, str(mod_dir))
        self.assertEqual(t.kind, "folder")
        self.assertEqual(t.name, "CoolMod")
        self.assertEqual(t.profile_name, "check-coolmod")
        self.assertEqual(t.guids, ["com.me.coolmod"])
        self.assertEqual(t.packages, ["RiskofThunder-R2API_Core"])
        self.assertEqual(t.unresolved_deps, [])
        dests = {Path(s["from"]).name: s["to"] for s in t.sideloads}
        self.assertEqual(dests, {"CoolMod.dll": "plugins/CoolMod", "data.json": "plugins/CoolMod/assets"})
        self.assertNotIn("README.md", dests)

    def test_generic_build_dir_uses_plugin_dll_stem(self):
        mod_dir = self.projects / "CoolMod" / "bin" / "Release" / "netstandard2.1"
        fixtures.make_plugin_dll(mod_dir / "CoolMod.dll", "com.me.coolmod")

        t = quickcheck.resolve(self.P, str(mod_dir))
        self.assertEqual(t.name, "CoolMod")
        self.assertEqual(t.profile_name, "check-coolmod")
        self.assertEqual(t.packages, ["bbepis-BepInExPack"])
        self.assertEqual(t.sideloads[0]["to"], "plugins/CoolMod")

    def test_manifest_json_with_bom_author_and_dependencies(self):
        mod_dir = self.projects / "staged"
        manifest = {
            "name": "MyScepterAddon",
            "author": "TestAuthor",
            "version_number": "1.2.3",
            "dependencies": [
                "riskofthunder-r2api_core-5.1.5",
                "RiskofThunder-BepInEx_GUI-3.0.3",
            ],
        }
        fixtures.put(mod_dir / "manifest.json", b"\xef\xbb\xbf" + json.dumps(manifest).encode("utf-8"))
        fixtures.make_plugin_dll(mod_dir / "BepInEx" / "plugins" / "TestAuthor-MyScepterAddon" / "Addon.dll",
                                 "com.test.addon", deps=["com.bepis.r2api"])
        fixtures.put(mod_dir / "BepInEx" / "patchers" / "PrePatch.dll", b"MZ patch")

        t = quickcheck.resolve(self.P, str(mod_dir))
        self.assertEqual(t.name, "TestAuthor-MyScepterAddon")
        self.assertEqual(t.short_name, "MyScepterAddon")
        self.assertEqual(t.packages, ["RiskofThunder-R2API_Core"])
        self.assertTrue(t.is_patcher)
        dests = {Path(s["from"]).name: s["to"] for s in t.sideloads}
        self.assertEqual(dests, {
            "Addon.dll": "plugins/TestAuthor-MyScepterAddon",
            "PrePatch.dll": "patchers/TestAuthor-MyScepterAddon",
        })

    def test_manifest_missing_dependency_refused(self):
        mod_dir = self.projects / "NeedMissing"
        fixtures.put(mod_dir / "manifest.json", json.dumps({"name": "NeedMissing", "dependencies": ["No-SuchMod-1.0.0"]}).encode())
        fixtures.make_plugin_dll(mod_dir / "NeedMissing.dll", "com.test.needmissing")
        with self.assertRaises(profiles.ProfileError) as cm:
            quickcheck.resolve(self.P, str(mod_dir))
        self.assertIn("not in the source profile", str(cm.exception))
        self.assertIn("No-SuchMod", str(cm.exception))

    def test_unresolved_soft_dependency_recorded_without_failing(self):
        mod_dir = self.projects / "SoftDep"
        fixtures.make_plugin_dll(mod_dir / "SoftDep.dll", "com.test.softdep", deps=["com.optional.notinstalled"])
        t = quickcheck.resolve(self.P, str(mod_dir))
        self.assertEqual(t.packages, ["bbepis-BepInExPack"])
        self.assertEqual(t.unresolved_deps, ["com.optional.notinstalled"])

    def test_helper_dll_in_subfolder_marked_log_false(self):
        mod_dir = self.projects / "WithLib"
        fixtures.make_plugin_dll(mod_dir / "plugins" / "WithLib.dll", "com.test.withlib")
        fixtures.make_plugin_dll(mod_dir / "plugins" / "libs" / "Helper.dll", None)
        t = quickcheck.resolve(self.P, str(mod_dir))
        by_name = {Path(s["from"]).name: s for s in t.sideloads}
        self.assertNotIn("log", by_name["WithLib.dll"])
        self.assertIs(by_name["Helper.dll"].get("log"), False)

    def test_ror2_mod_watcher_root_is_allowed(self):
        watcher_dir = self.home / "OneDrive" / "Desktop" / "RoR2 Mod Watcher" / "WatchMod"
        fixtures.make_plugin_dll(watcher_dir / "WatchMod.dll", "com.test.watchmod")
        t = quickcheck.resolve(self.P, str(watcher_dir))
        self.assertEqual(t.name, "WatchMod")

    def test_safety_refuses_folder_outside_sideload_roots(self):
        outside = self.root / "elsewhere" / "EvilMod"
        fixtures.make_plugin_dll(outside / "EvilMod.dll", "com.evil.mod")
        with self.assertRaises(profiles.ProfileError) as cm:
            quickcheck.resolve(self.P, str(outside))
        self.assertIn("Projects", str(cm.exception))

    def test_safety_refuses_junction_and_hardlink(self):
        target = self.projects / "RealMod"
        fixtures.make_plugin_dll(target / "RealMod.dll", "com.test.real")
        link = self.projects / "LinkMod"
        self.junction(target, link)
        with self.assertRaises(profiles.ProfileError) as cm:
            quickcheck.resolve(self.P, str(link))
        self.assertIn("link or junction", str(cm.exception))

        hard_dir = self.projects / "HardMod"
        hard_dir.mkdir()
        os.link(target / "RealMod.dll", hard_dir / "Hard.dll")
        with self.assertRaises(profiles.ProfileError) as cm:
            quickcheck.resolve(self.P, str(hard_dir))
        self.assertIn("hard link", str(cm.exception))

    def test_refuses_single_file_missing_path_empty_folder_and_runpilot_name(self):
        dll = self.projects / "Solo.dll"
        fixtures.make_plugin_dll(dll, "com.test.solo")
        with self.assertRaises(profiles.ProfileError) as cm:
            quickcheck.resolve(self.P, str(dll))
        self.assertIn("not a file", str(cm.exception))

        with self.assertRaises(profiles.ProfileError) as cm:
            quickcheck.resolve(self.P, str(self.projects / "DoesNotExist"))
        self.assertIn("no mod folder", str(cm.exception))

        empty = self.projects / "EmptyMod"
        fixtures.put(empty / "readme.txt", b"no dll here")
        with self.assertRaises(profiles.ProfileError) as cm:
            quickcheck.resolve(self.P, str(empty))
        self.assertIn("no DLL found", str(cm.exception))

        rp_dir = self.projects / "RunPilot"
        fixtures.make_plugin_dll(rp_dir / "Fake.dll", "com.test.fake")
        with self.assertRaises(profiles.ProfileError):
            quickcheck.resolve(self.P, str(rp_dir))

    def test_real_profile_create_refuses_outside_writer_in_local_mod(self):
        mod_dir = self.projects / "PersistMod"
        fixtures.make_plugin_dll(mod_dir / "PersistMod.dll", "com.aaa.before.runpilot", persist=True)
        t = quickcheck.resolve(self.P, str(mod_dir))
        loads = [profiles.Sideload(s["from"], s["to"], s["md5"]) for s in t.sideloads]
        with self.assertRaises(profiles.ProfileError) as cm:
            profiles.create(self.P, t.profile_name, "minimal", t.source, t.packages, sideloads=loads, build_dir=self.build)
        self.assertIn("may write outside the profile", str(cm.exception))


class BuildScenarioTests(ResolveTestCase):
    def test_scenario_plays_one_short_stage_and_checks_plugins(self):
        mod_dir = self.projects / "CoolMod"
        fixtures.make_plugin_dll(mod_dir / "CoolMod.dll", "com.me.coolmod", deps=["com.bepis.r2api"])
        t = quickcheck.resolve(self.P, str(mod_dir))
        sc = quickcheck.build_scenario(t, self.P)

        self.assertTrue(sc.fresh)
        self.assertEqual(sc.run["level"], "L0")
        self.assertIs(sc.run["pod"], False)
        kinds = [s["kind"] for s in sc.phases["short-stage"]]
        self.assertEqual(kinds, ["wait", "mark", "call", "autopilot"])
        ap = sc.phases["short-stage"][-1]["arg"]
        self.assertEqual(ap["until"], {"stage": 2})
        self.assertEqual(ap["loot"], "near")
        self.assertEqual(ap["speed"], 2)
        check_kinds = [c["kind"] for c in sc.checks["all"]]
        self.assertIn("saves_unchanged", check_kinds)
        self.assertIn("plugin_loaded", check_kinds)
        self.assertIn("%USERPROFILE%/Projects/CoolMod/CoolMod.dll", sc.text)
        self.assertNotIn(str(self.home), sc.text)


class AnalysisTests(unittest.TestCase):
    def _target(self, name="amogus_lovers-StandaloneAncientScepter", guids=(fixtures.SCEPTER_GUID,),
                dlls=("AncientScepter.dll",), kind="package"):
        short = name.split("-", 1)[1] if "-" in name else name
        return quickcheck.ModTarget(
            target=name, kind=kind, name=name, package=name, short_name=short,
            profile_name=quickcheck.profile_name_for(short, name), source="Default",
            packages=[name], sideloads=[], guids=list(guids), dlls=list(dlls),
            plugin_dlls=list(dlls) if guids else [], is_patcher=not guids, unresolved_deps=[],
        )

    def test_loaded_plugin_checks_hello_and_manifest(self):
        t = self._target()
        vr = {
            "hello": {"plugins": [{"guid": fixtures.SCEPTER_GUID, "name": "AncientScepter", "version": "1.1.38"}]},
            "manifest": {"plugins": [fixtures.SCEPTER_GUID + "@1.1.38"]},
        }
        got = quickcheck.check_loaded(t, vr)
        self.assertEqual(got["status"], "yes")
        self.assertTrue(got["ok"])
        self.assertIn("1.1.38", got["detail"])

    def test_loaded_missing_plugin_fails(self):
        t = self._target()
        vr = {"hello": {"plugins": [{"guid": "com.other.mod", "version": "1.0.0"}]}, "manifest": {"plugins": ["com.other.mod@1.0.0"]}}
        got = quickcheck.check_loaded(t, vr)
        self.assertEqual((got["status"], got["ok"]), ("no", False))
        self.assertEqual(got["missing"], [fixtures.SCEPTER_GUID])

    def test_rule7_loaded_missing_data_fails(self):
        t = self._target()
        got = quickcheck.check_loaded(t, {"hello": None, "manifest": None, "error": "launch failed"})
        self.assertEqual((got["status"], got["ok"]), ("unknown", False))
        self.assertIn("no data", got["detail"])

    def test_loaded_patcher_checks_logs_and_rule7(self):
        t = self._target(name="RiskofThunder-HookGenPatcher", guids=(), dlls=("BepInEx.MonoMod.HookGenPatcher.dll",))
        # Missing startup logs -> Rule 7 FAIL
        missing = quickcheck.check_loaded(t, {"startup_logs": [], "logs": []})
        self.assertEqual((missing["status"], missing["ok"]), ("unknown", False))
        # No mentioning line -> FAIL
        absent = quickcheck.check_loaded(t, {"startup_logs": [{"level": "Info", "source": "BepInEx", "text": "BepInEx 5.4"}], "logs": []})
        self.assertEqual((absent["status"], absent["ok"]), ("no", False))
        # Mentioned by BepInEx loader -> PASS
        seen = quickcheck.check_loaded(t, {
            "startup_logs": [{"level": "Info", "source": "BepInEx", "text": "Loaded 1 patcher method from [BepInEx.MonoMod.HookGenPatcher 1.2.3]"}],
            "logs": [],
        })
        self.assertEqual((seen["status"], seen["ok"]), ("yes", True))

    def test_errors_ignores_stock_game_errors_and_catches_mod_errors(self):
        t = self._target()
        stock_vr = {
            "hello": {"plugins": [{"guid": fixtures.SCEPTER_GUID, "name": "Ancient Scepter", "version": "1.1.38"}]},
            "startup_logs": [{"level": "Info", "source": "BepInEx", "text": "Loading [Ancient Scepter 1.1.38]", "startup": True}],
            "logs": [
                {"level": "Info", "source": "RunPilot", "text": "run started", "t": 1.0},
                {"level": "Error", "source": "Unity Log", "text": "NullReferenceException",
                 "stack": "at RoR2.Glyphs.GetGlyphString ()", "t": 2.0},
                {"level": "Error", "source": "Unity Log", "text": "GetDefaultControllerMap: Failed to find guid", "t": 2.5},
            ],
        }
        clean = quickcheck.find_mod_errors(t, stock_vr)
        self.assertEqual((clean["status"], clean["ok"]), ("none", True))

        # Now add mod errors: by plugin GUID, by source name, by stack trace, and deduplicated repeats.
        bad_vr = dict(stock_vr, logs=stock_vr["logs"] + [
            {"level": "Error", "source": "Unity Log", "plugin": fixtures.SCEPTER_GUID, "text": "boom 1", "sig": "s1", "repeat": 2, "t": 5.0},
            {"level": "Error", "source": "Unity Log", "plugin": fixtures.SCEPTER_GUID, "text": "boom 1", "sig": "s1", "repeat": 3, "t": 6.0},
            {"level": "Error", "source": "Ancient Scepter", "text": "bad config", "sig": "s2", "t": 7.0},
            {"level": "Fatal", "source": "Unity Log", "text": "NullReferenceException",
             "stack": "at AncientScepter.TreebotFlower.On_Pulse ()", "sig": "s3", "t": 8.0},
        ])
        found = quickcheck.find_mod_errors(t, bad_vr)
        self.assertEqual((found["status"], found["ok"]), ("found", False))
        self.assertEqual((found["unique"], found["total"]), (3, 7))
        self.assertTrue(any("x5" in line for line in found["lines"]), found["lines"])

    def test_errors_catches_bepinex_chainloader_startup_error_for_this_mod(self):
        t = self._target()
        vr = {
            "hello": {"plugins": []},
            "startup_logs": [
                {"level": "Info", "source": "BepInEx", "text": "Loading [Ancient Scepter 1.1.38]", "startup": True},
                {"level": "Error", "source": "Unity Log", "text": "TypeLoadException: MissingType",
                 "stack": "at BepInEx.Bootstrap.Chainloader.Start ()", "startup": True},
            ],
            "logs": [{"level": "Info", "source": "RunPilot", "text": "armed", "t": 1.0}],
        }
        # Runtime plugin name wasn't in hello; use a target whose short name matches the loader line
        t2 = self._target(name="Author-AncientScepter", dlls=("AncientScepter.dll",))
        found = quickcheck.find_mod_errors(t2, vr)
        self.assertEqual((found["status"], found["ok"]), ("found", False))
        self.assertEqual(found["unique"], 1)

    def test_rule7_errors_fail_when_no_logs_or_no_live_logs(self):
        t = self._target()
        empty = quickcheck.find_mod_errors(t, {"startup_logs": [], "logs": []})
        self.assertEqual((empty["status"], empty["ok"]), ("unknown", False))
        self.assertIn("no data", empty["detail"])

        boot_only = quickcheck.find_mod_errors(t, {
            "startup_logs": [{"level": "Info", "source": "BepInEx", "text": "BepInEx 5.4", "startup": True}],
            "logs": [{"level": "Info", "source": "RunPilot", "text": "boot line", "boot": True, "t": 0.5}],
        })
        self.assertEqual((boot_only["status"], boot_only["ok"]), ("unknown", False))
        self.assertIn("no live log records", boot_only["detail"])


class StartTimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.P = fixtures.make_world(self.root)
        self.P.lab_root.mkdir(parents=True, exist_ok=True)
        self.ledger = self.P.lab_root / boots.LEDGER

    def _add_boot(self, run_id, profile, ready_s, start=None, cpu=30, gap=0.5):
        jsonio.append_jsonl(self.ledger, {
            "run": run_id, "profile": profile, "created": "2026-12-13T12:00:00-05:00",
            "build": "0.2.0+12345678", "plugins": 3, "start": start, "missing": [],
            "at": {"process": 2.0, "ready": ready_s}, "gap": {"s": gap, "next": None}, "cpu": cpu,
        })

    def test_delta_over_smoke_baseline_and_busy_notes(self):
        self._add_boot("20261213-100000-smoke", "smoke", 36.0)
        self._add_boot("20261213-100500-smoke", "smoke", 38.0)
        self._add_boot("20261213-101000-smoke", "smoke", 40.0)
        self._add_boot("20261213-101500-check-mod", "check-mod", 45.2, cpu=91, gap=5.4)
        vr = {"run_id": "20261213-101500-check-mod", "times": {"launch": 45.2}}
        st = quickcheck.measure_start(self.P, vr, base_profile="smoke")
        self.assertEqual((st["seconds"], st["base_median"], st["base_count"], st["added"]), (45.2, 38.0, 3, 7.2))
        line = quickcheck._format_start_time(st)
        self.assertIn("45.2 s (+7.2 s vs smoke's 38.0 s median of 3 launches)", line)
        self.assertIn("PC was 91% busy", line)
        self.assertIn("log stood still 5.4 s", line)

    def test_no_baseline_reports_honestly_without_fabricating_delta(self):
        vr = {"run_id": "20261213-101500-check-mod", "hello": {"plugins": []}, "times": {"launch": 41.3}}
        st = quickcheck.measure_start(self.P, vr, base_profile="smoke")
        self.assertEqual(st["seconds"], 41.3)
        self.assertIsNone(st["added"])
        line = quickcheck._format_start_time(st)
        self.assertIn("41.3 s", line)
        self.assertIn("no baseline for smoke", line)

    def test_failed_launch_reports_not_measured(self):
        st = quickcheck.measure_start(self.P, {"run_id": None, "times": {}})
        self.assertIsNone(st["seconds"])
        self.assertIn("not measured", quickcheck._format_start_time(st))


class EndToEndCLITests(test_scenario.ScenarioTestCase):
    """Drives `rp check <mod>` end to end through cli.main -> quickcheck -> rounds.play -> fake game, using real
    profiles.create so dependency closure, sideloading and lab profile verification run for real."""

    def setUp(self):
        real_create, real_verify = profiles.create, profiles.verify
        real_list, real_toggle = profiles.list, profiles.toggle
        real_build_shas = profiles.build_shas
        real_make, real_tested = ready.make, ready.tested
        super().setUp()
        self.src = fixtures.make_fake_default(self.P)
        self.build = fixtures.make_build_dir(self.tmp)
        self.home = self.tmp / "home"
        self.projects = self.home / "Projects"
        self.projects.mkdir(parents=True, exist_ok=True)
        lab.init(self.P)
        fake_host.mark_members_ok(self.P)
        fake_host.set_manifest(self.P)

        # Use the real profiles + ready.make (with our fake build_dir) so closure, sideloads and verify run for real.
        self._repatch(profiles, "create", lambda paths, name, kind, source, packages, sideloads=(), replace=False,
                      build_dir=None, check_only=False: real_create(
                          paths, name, kind, source, packages, sideloads=sideloads, replace=replace,
                          build_dir=self.build, check_only=check_only))
        self._repatch(profiles, "verify", lambda paths, name, build_dir=None: real_verify(paths, name, build_dir=self.build))
        self._repatch(profiles, "build_shas", lambda paths, build_dir=None: real_build_shas(paths, build_dir=self.build))
        self._repatch(profiles, "list", real_list)
        self._repatch(profiles, "toggle", real_toggle)
        self._repatch(ready, "make", real_make)
        self._repatch(ready, "tested", real_tested)
        self._repatch(scenario.launcher, "app_state", lambda paths: {"buildid": fake_host.BUILD_ID})

        # Seed smoke baseline boots in boots.jsonl.
        self.ledger = self.P.lab_root / boots.LEDGER
        for i, sec in enumerate((34.0, 36.0, 38.0)):
            jsonio.append_jsonl(self.ledger, {
                "run": "20261213-09000%d-smoke" % i, "profile": "smoke",
                "created": "2026-12-13T09:00:00-05:00", "build": "0.2.0+abcd1234",
                "plugins": 1, "start": None, "missing": [],
                "at": {"process": 2.0, "ready": sec}, "gap": {"s": 0.4, "next": None}, "cpu": 25,
            })

        self.boot_ready_s = 42.5
        self.loaded_plugins = []
        self.extra_logs = []
        self.stage_clears = True
        self.gameover = False
        self.setup_game = self._setup_check_game

    def _repatch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def fake_stop(self, paths, handle, yes=False, say=None):
        ans = super().fake_stop(paths, handle, yes=yes, say=say)
        if not ans.get("held") and "logs" not in ans:
            ans = dict(ans, logs={"watch": True})
        # Simulate watch.py writing the run's boot record into boots.jsonl when collected.
        if self.boot_ready_s is not None and not ans.get("held"):
            jsonio.append_jsonl(self.ledger, {
                "run": handle.run_id, "profile": self.launches[-1]["profile"],
                "created": "2026-12-13T12:00:00-05:00", "build": "0.2.0+abcd1234",
                "plugins": len(self.loaded_plugins), "start": None, "missing": [],
                "at": {"process": 2.0, "ready": self.boot_ready_s},
                "gap": {"s": 0.6, "next": None}, "cpu": 30,
            })
        return ans

    def _setup_check_game(self, game, variant):
        game.hello = {
            "plugins": list(self.loaded_plugins),
            "start": fake_host.start_block(None),
        }
        manifest_plugins = ["%s@%s" % (p["guid"], p.get("version", "1.0.0")) for p in self.loaded_plugins]
        real_start = game.on_call["run.start"]

        def run_start(args):
            game.push_event("stage.start", {"stage": "golemplains", "stageNumber": 1})
            game.push_log({"level": "info", "source": "RunPilot", "text": "run started", "t": 1.0})
            for rec in self.extra_logs:
                game.push_log(rec)
            return dict(real_start(args), plugins=manifest_plugins, profile={"name": self.launches[-1]["profile"]})

        def autopilot(args):
            if self.gameover:
                game.push_event("run.gameover", {"cause": "killed"})
                return {"ended": "run over"}
            if self.stage_clears:
                game.push_event("boss.defeated", {"stage": "golemplains"})
                game.push_event("stage.complete", {"stage": "golemplains"})
                game.push_event("stage.start", {"stage": "blackbeach", "stageNumber": 2})
            return {"ended": "target reached"}

        game.on_call["run.start"] = run_start
        game.on_call["director.set"] = lambda a: {"charge": a.get("charge")}
        game.on_call["autopilot.start"] = autopilot
        game.push_log({"level": "info", "source": "BepInEx", "text": "BepInEx 5.4.2121", "startup": True})

    def run_check(self, *argv):
        out = io.StringIO()
        with mock.patch.dict(os.environ, fixtures.world_env(self.tmp)):
            code = cli.main(["check"] + list(argv), out=out)
        return code, out.getvalue()

    def test_package_quick_check_passes_and_reports_all_three(self):
        self.loaded_plugins = [
            {"guid": "com.bepis.r2api", "name": "R2API", "version": "5.1.5",
             "file": "plugins/RiskofThunder-R2API_Core/R2API.Core/R2API.Core.dll"},
            {"guid": fixtures.SCEPTER_GUID, "name": "StandaloneAncientScepter", "version": "1.1.38",
             "file": "plugins/amogus_lovers-StandaloneAncientScepter/AncientScepter.dll"},
        ]
        # Stock game error should be ignored.
        self.extra_logs = [{"level": "error", "source": "Unity Log", "text": "NullReferenceException",
                            "stack": "at RoR2.Glyphs.GetGlyphString ()", "t": 3.0}]

        code, text = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code, 0, text)
        saved = jsonio.read(next((self.P.lab_root / "results").glob("*/results.json")))
        self.assertEqual(report.overall(saved)[0], "PASS")
        answer = mcp_server.Server(self.P).check(set_id=saved["set_id"]).content[0].text
        self.assertIn("PASS", answer)
        self.assertEqual(sum(r.get("kind") == "quick_errors" for r in saved["rows"]["default"]), 1)
        # Profile was built with transitive closure and without excluded/unrelated mods.
        marker = profiles.marker_of(self.P, "check-standaloneancientscepter")
        self.assertIsNotNone(marker)
        self.assertIn("RiskofThunder-R2API_Core", marker["packages"])
        self.assertIn("RiskofThunder-HookGenPatcher", marker["packages"])
        self.assertNotIn("RiskofThunder-BepInEx_GUI", marker["packages"])
        self.assertNotIn("Fake-StartInBazaar", marker["packages"])
        # Autopilot played one short stage with shortcuts.
        self.assertEqual(self.bodies(self.games[0], "director.set"), [{"charge": "after_boss"}])
        self.assertEqual(self.bodies(self.games[0], "autopilot.start"),
                         [{"until": {"stage": 2}, "loot": "near", "speed": 2}])
        # Report includes loaded, errors, start time added, stage and saves.
        self.assertIn("loaded: yes (%s 1.1.38)" % fixtures.SCEPTER_GUID, text)
        self.assertIn("errors: none naming StandaloneAncientScepter", text)
        self.assertIn("start time: 42.5 s (+6.5 s vs smoke's 36.0 s median of 3 launches)", text)
        self.assertIn("stage: cleared stage 1", text)
        self.assertIn("saves: Your saves and settings didn't change", text)
        self.assertIn(": PASS", text)

    def test_local_folder_quick_check_discovers_deps_and_redacts_paths(self):
        mod_dir = self.projects / "LocalScepter"
        fixtures.make_plugin_dll(mod_dir / "LocalScepter.dll", "com.me.localscepter", deps=["com.bepis.r2api"])
        self.loaded_plugins = [
            {"guid": "com.bepis.r2api", "name": "R2API", "version": "5.1.5",
             "file": "plugins/RiskofThunder-R2API_Core/R2API.Core/R2API.Core.dll"},
            {"guid": "com.me.localscepter", "name": "LocalScepter", "version": "1.0.0",
             "file": "plugins/LocalScepter/LocalScepter.dll"},
        ]

        code, text = self.run_check(str(mod_dir))
        self.assertEqual(code, 0, text)
        marker = profiles.marker_of(self.P, "check-localscepter")
        self.assertIn("RiskofThunder-R2API_Core", marker["packages"])
        self.assertEqual([s["dest"] for s in marker["sideloads"]], ["plugins/LocalScepter/LocalScepter.dll"])
        self.assertIn("loaded: yes (com.me.localscepter 1.0.0)", text)
        self.assertIn("errors: none naming LocalScepter", text)
        self.assertIn("+6.5 s vs smoke's 36.0 s", text)
        # Rule 8: home path is redacted in output.
        self.assertNotIn(str(self.home), text)

    def test_mod_error_reaches_saved_verdict(self):
        self.loaded_plugins = [dict(
            guid=fixtures.SCEPTER_GUID, name="StandaloneAncientScepter",
            version="1.1.38", file="plugins/amogus_lovers-StandaloneAncientScepter/AncientScepter.dll",
        )]
        self.extra_logs = [dict(
            level="error", source="Unity Log", plugin=fixtures.SCEPTER_GUID,
            text="NullReferenceException: simulated mod error", t=11.2,
        )]
        code, text = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code, 1, text)
        self.assertIn("simulated mod error", text)
        files = list((self.P.lab_root / "results").glob("*/results.json"))
        self.assertEqual(len(files), 1)
        set_id = files[0].parent.name
        result = report.load(self.P, set_id)
        answer = mcp_server.Server(self.P).check(set_id=set_id).content[0].text
        word = report.overall(result)[0]
        self.assertEqual(word, "FAIL", "CLI failed, saved report says %s. MCP returned %s" % (word, answer))
        self.assertIn("FAIL", answer)
        self.assertIn("simulated mod error", answer)

    def test_mod_error_fails_check_and_quotes_line(self):
        self.loaded_plugins = [
            {"guid": fixtures.SCEPTER_GUID, "name": "StandaloneAncientScepter", "version": "1.1.38",
             "file": "plugins/amogus_lovers-StandaloneAncientScepter/AncientScepter.dll"},
        ]
        self.extra_logs = [{
            "level": "error", "source": "Unity Log", "plugin": fixtures.SCEPTER_GUID,
            "text": "NullReferenceException: scepter hook broke", "t": 11.2,
        }]
        code, text = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code, 1, text)
        self.assertIn("loaded: yes", text)
        self.assertIn("errors: 1 error (1 line) naming StandaloneAncientScepter:", text)
        self.assertIn("scepter hook broke", text)
        self.assertIn(": FAIL", text)

    def test_missing_plugin_fails_check(self):
        self.loaded_plugins = [{"guid": "com.bepis.r2api", "name": "R2API", "version": "5.1.5", "file": "plugins/r2api.dll"}]
        code, text = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code, 1, text)
        self.assertIn("loaded: no (missing: %s)" % fixtures.SCEPTER_GUID, text)
        self.assertIn(": FAIL", text)

    def test_stage_gameover_fails_check(self):
        self.loaded_plugins = [
            {"guid": fixtures.SCEPTER_GUID, "name": "StandaloneAncientScepter", "version": "1.1.38",
             "file": "plugins/amogus_lovers-StandaloneAncientScepter/AncientScepter.dll"},
        ]
        self.gameover = True
        code, text = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code, 1, text)
        self.assertIn("stage: failed:", text)
        self.assertIn(": FAIL", text)

    def test_held_run_exits_3_and_names_stop_command(self):
        self.loaded_plugins = [
            {"guid": fixtures.SCEPTER_GUID, "name": "StandaloneAncientScepter", "version": "1.1.38",
             "file": "plugins/amogus_lovers-StandaloneAncientScepter/AncientScepter.dll"},
        ]
        self.stop_answers["20261209-101500-check-standaloneancientscepter"] = {
            "held": True, "steam_changed": ["UserProfiles/save.xml"], "paused": True,
        }
        code, text = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code, 3, text)
        self.assertIn("rp stop 20261209-101500-check-standaloneancientscepter --yes", text)

    def test_a_hold_that_is_not_its_own_runs_exits_3_too(self):
        """It can come from the stop of a game that an earlier command kept, or have the lab (#247)."""
        run_id, mod = "20261209-090000-other", "amogus_lovers-StandaloneAncientScepter"
        held = self.P.lab_root / "runs" / run_id / "held.json"
        held.parent.mkdir(parents=True)
        jsonio.write_atomic(held, {"steamChanged": ["a"]})
        over, locked = "run %s is held for your decision" % run_id, lab.LabError("the lab is locked by run %s" % run_id)
        for patched in (mock.patch.object(rounds, "play", lambda paths, jobs, **kw: ([], over)),
                        mock.patch.object(ready.lab.Lock, "acquire", side_effect=locked)):
            with patched:
                code, text = self.run_check(mod)
            self.assertEqual(code, 3, text)
            self.assertIn("rp stop %s --yes ends it" % run_id, text)

    def test_source_drift_rebuilds_profile_automatically(self):
        self.loaded_plugins = [
            {"guid": fixtures.SCEPTER_GUID, "name": "StandaloneAncientScepter", "version": "1.1.38",
             "file": "plugins/amogus_lovers-StandaloneAncientScepter/AncientScepter.dll"},
        ]
        code1, text1 = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code1, 0, text1)

        # Update a file of the package in the source profile: next rp check should rebuild cleanly.
        fixtures.put(self.src / "BepInEx" / "plugins" / "amogus_lovers-StandaloneAncientScepter" / "lang" / "en.json",
                     b'{"x": "updated"}')
        code2, text2 = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code2, 0, text2)
        self.assertIn("the source profile changed since profile check-standaloneancientscepter was built; rebuilt it", text2)
        self.assertTrue(profiles.verify(self.P, "check-standaloneancientscepter", build_dir=self.build)[0])

    def test_dirty_saves_fails_check(self):
        self.loaded_plugins = [
            {"guid": fixtures.SCEPTER_GUID, "name": "StandaloneAncientScepter", "version": "1.1.38",
             "file": "plugins/amogus_lovers-StandaloneAncientScepter/AncientScepter.dll"},
        ]
        dirty = dict(self.CLEAN, changed=["UserProfiles/save.xml"])
        self.stop_answers["20261209-101500-check-standaloneancientscepter"] = {
            "runId": "20261209-101500-check-standaloneancientscepter",
            "exit": {"reason": "quit-requested", "code": 0},
            "diff": dirty, "registry": None, "steam": None, "focus": [],
        }
        code, text = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code, 1, text)
        self.assertIn("UserProfiles/save.xml", text)
        self.assertIn(": FAIL", text)

    def test_launch_failure_reports_missing_evidence_and_fails(self):
        self.fail_launch.add("default")
        code, text = self.run_check("amogus_lovers-StandaloneAncientScepter")
        self.assertEqual(code, 1, text)
        self.assertIn("loaded: unknown (no data:", text)
        self.assertIn("errors: no data: no log records were read", text)
        self.assertIn("start time: not measured", text)
        self.assertIn(": FAIL", text)


if __name__ == "__main__":
    unittest.main()
