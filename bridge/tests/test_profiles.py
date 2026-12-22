"""Lab profiles: the closure, minimal and mirror copies, outside writers, toggles, verify and the lab config.
Every test works on a fake mod-manager profile under a temp folder; nothing reads or writes the real ones."""

import _winapi
import contextlib
import hashlib
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import yaml

from runpilot import config, fsutil, jsonio, profiles
from tests import fake_host, fixtures

MODS = [profiles.Mod(n, v, e, [*d]) for n, v, d, e in fixtures.FAKE_MODS]
WANTED = ["amogus_lovers-StandaloneAncientScepter", "IHarbHD-DebugToolkit"]
CLOSURE = ["bbepis-BepInExPack", "RiskofThunder-HookGenPatcher", "RiskofThunder-R2API_Core",
           "amogus_lovers-StandaloneAncientScepter", "IHarbHD-DebugToolkit"]
VERSIONS = {n: v for n, v, _, _ in fixtures.FAKE_MODS}
SCEPTER = "BepInEx/plugins/amogus_lovers-StandaloneAncientScepter/AncientScepter.dll"
TOOLKIT = "BepInEx/plugins/IHarbHD-DebugToolkit/DebugToolkit.dll"
R2API = "BepInEx/plugins/RiskofThunder-R2API_Core/R2API.Core/R2API.Core.dll"
ARROW = "\u2192"
SCEPTER_MOD, R2API_MOD = "amogus_lovers-StandaloneAncientScepter", "RiskofThunder-R2API_Core"
DEST = "patchers/Mentalize-AncientScepter_Unofficial_Patch"
PATCH = b"MZ the patch"

# fixtures.BEPINEX_CFG with the lab's five values set and every other byte kept
EXPECTED_CFG = (b"[Caching]\r\n\r\n## Enable/disable assembly metadata cache\r\n# Setting type: Boolean\r\n"
                b"EnableAssemblyCache = true\r\n\r\n"
                b"[Logging]\r\n\r\nUnityLogListening = true\r\nLogConsoleToUnityLog = false\r\n\r\n"
                b"[Logging.Console]\r\n\r\n## Enables showing a console for log output.\r\nEnabled = false\r\n"
                b"LogLevels = Fatal, Error, Warning, Message, Info\r\n\r\n"
                b"[Logging.Disk]\r\n\r\nWriteUnityLog = true\r\nAppendLog = false\r\nEnabled = true\r\n"
                b"LogLevels = All\r\n")
EXPECTED_GUI_CFG = fixtures.GUI_CFG.replace(b"Enable BepInEx GUI = true", b"Enable BepInEx GUI = false")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def files_under(root):
    """Every file under root, relative, with forward slashes."""
    found = set()
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            found.add(Path(os.path.relpath(os.path.join(dirpath, name), root)).as_posix())
    return found


def edit_mods(profile, change):
    """Rewrites profile's mods.yml through change(entries), which edits the list in place."""
    entries = yaml.safe_load((Path(profile) / "mods.yml").read_text("utf-8"))
    change(entries)
    fixtures.write_mods(profile, entries)


@contextlib.contextmanager
def in_use(path):
    """Holds path open without sharing it, as a compiler does with the DLL it writes. Gives a function that lets go."""
    held = [_winapi.CreateFile(str(path), _winapi.GENERIC_READ, 0, 0, _winapi.OPEN_EXISTING, 0, 0)]

    def let_go(*_):
        while held:
            _winapi.CloseHandle(held.pop())
    try:
        yield let_go
    finally:
        let_go()


class ProfilesTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.P = fixtures.make_world(self.root)
        self.src = fixtures.make_fake_default(self.P)
        self.build = fixtures.make_build_dir(self.root)
        self.home = self.root / "home"
        self.lab_profiles = self.P.lab_root / "profiles"

    def create(self, name="scepter", kind="minimal", packages=WANTED, **kw):
        kw.setdefault("build_dir", self.build)
        return profiles.create(self.P, name, kind, "Default", packages, **kw)

    def mirror(self, name="everything", **kw):
        return self.create(name=name, kind="mirror", packages=(), **kw)

    def prof(self, name="scepter"):
        return self.lab_profiles / name

    def bx(self, name="scepter"):
        return self.prof(name) / "BepInEx"

    def marker(self, name="scepter"):
        return jsonio.read(self.prof(name) / profiles.MARKER)

    def verify(self, name="scepter"):
        return profiles.verify(self.P, name, build_dir=self.build)

    def junction(self, target, link):
        Path(target).mkdir(parents=True, exist_ok=True)
        _winapi.CreateJunction(str(target), str(link))

        def unlink():
            if os.path.lexists(link):
                os.rmdir(link)       # removes the junction itself, never its target
        self.addCleanup(unlink)

    def assert_no_profiles(self):
        left = sorted(os.listdir(self.lab_profiles)) if self.lab_profiles.exists() else []
        self.assertEqual(left, [])

    def add_dll_package(self, name, root, guid, deps=(), persist=False):
        """A listed package whose folder under BepInEx\\<root> holds Mod.dll (make_plugin_dll)."""
        fixtures.add_package(self.src, name, "1.0.0")
        fixtures.make_plugin_dll(self.src / "BepInEx" / root / name / "Mod.dll", guid, deps=deps, persist=persist)

    def patch_file(self, *parts):
        path = self.home.joinpath(*parts)
        fixtures.put(path, PATCH)
        return path


class NameTests(ProfilesTestCase):
    def test_bad_names_refused(self):
        for name in ("../x", "Smoke", "x" * 33, "", "-x", "a b", "a_b", "con", "nul", "com1", "lpt9", None, 5):
            with self.subTest(name=name), self.assertRaises(profiles.ProfileError):
                profiles.check_name(name)
        for name in ("smoke", "a", "x" * 32, "ancientscepter", "a-1", "9z", "console", "com10"):
            with self.subTest(name=name):
                profiles.check_name(name)
        with self.assertRaises(profiles.ProfileError):
            self.create(name="../x")
        self.assert_no_profiles()


class ModsTests(ProfilesTestCase):
    def test_read_mods_reads_the_manager_file(self):
        self.assertEqual(profiles.read_mods(self.src), MODS)
        edit_mods(self.src, lambda entries: entries[0].pop("enabled"))
        self.assertTrue(profiles.read_mods(self.src)[0].enabled)

    def test_read_mods_refuses_unsafe_names(self):
        for bad in ("..\\x-y", "a/b-c", "a-..", "a-b..c", "a-b.", "nodash", "", None):
            entry = fixtures.mods_entry("A-b", "1.0.0")
            entry["name"] = bad
            fixtures.write_mods(self.src, [entry])
            with self.subTest(name=bad), self.assertRaises(profiles.ProfileError):
                profiles.read_mods(self.src)

    def test_closure_minimal(self):
        names = [m.name for m in profiles.closure(MODS, ["amogus_lovers-StandaloneAncientScepter", "IHarbHD-DebugToolkit"])]
        self.assertEqual(set(names), {"bbepis-BepInExPack", "RiskofThunder-HookGenPatcher", "RiskofThunder-R2API_Core",
                                      "amogus_lovers-StandaloneAncientScepter", "IHarbHD-DebugToolkit"})
        self.assertEqual(names, CLOSURE)                                 # the source's order

    def test_closure_leaves_out_gui(self):
        self.assertNotIn("RiskofThunder-BepInEx_GUI", [m.name for m in profiles.closure(MODS, WANTED)])
        marker = self.create()
        self.assertEqual(marker["excluded"], ["RiskofThunder-BepInEx_GUI"])
        self.assertEqual([p for p in files_under(self.prof()) if p.lower().endswith("bepinex_gui.exe")], [])
        with self.assertRaisesRegex(profiles.ProfileError, "BepInEx_GUI"):
            profiles.closure(MODS, ["RiskofThunder-BepInEx_GUI"])

    def test_closure_missing_dep_raises(self):
        mods = MODS + [profiles.Mod("Owner-Needy", "1.0.0", True, ["Owner-Gone-2.0.0"])]
        with self.assertRaisesRegex(profiles.ProfileError, "Owner-Gone"):
            profiles.closure(mods, ["Owner-Needy"])
        with self.assertRaisesRegex(profiles.ProfileError, "Owner-Nope"):
            profiles.closure(MODS, ["Owner-Nope"])


class CreateTests(ProfilesTestCase):
    def test_create_minimal_copies_only_closure(self):
        marker = self.create()
        copied = {"winhttp.dll", "doorstop_config.ini", ".doorstop_version", "BepInEx/core/BepInEx.dll",
                  "BepInEx/core/BepInEx.Preloader.dll",
                  "BepInEx/patchers/RiskofThunder-HookGenPatcher/BepInEx.MonoMod.HookGenPatcher.dll",
                  R2API, SCEPTER, "BepInEx/plugins/amogus_lovers-StandaloneAncientScepter/lang/en.json", TOOLKIT}
        configs = {"BepInEx/config/BepInEx.cfg", "BepInEx/config/BepInEx.GUI.cfg",
                   "BepInEx/config/" + fixtures.SCEPTER_GUID + ".cfg", "BepInEx/config/sub/data.json"}
        runpilot = {"BepInEx/patchers/RunPilot/RunPilot.Guard.dll", "BepInEx/plugins/RunPilot/RunPilot.dll",
                    "BepInEx/plugins/RunPilot/RunPilot.Core.dll"}
        self.assertEqual(files_under(self.prof()), copied | configs | runpilot | {"mods.yml", profiles.MARKER})
        self.assertEqual(marker["files"], {rel: sha((self.src / rel).read_bytes()) for rel in copied})
        for rel in copied | {"BepInEx/config/sub/data.json"}:
            self.assertEqual((self.prof() / rel).read_bytes(), (self.src / rel).read_bytes(), rel)
        self.assertEqual((marker["kind"], marker["source"]), ("minimal", "Default"))
        self.assertEqual(marker["requested"], WANTED)
        self.assertEqual(marker["closure"], CLOSURE)
        self.assertEqual(marker["packages"], {n: VERSIONS[n] for n in CLOSURE})
        for key in ("unlisted", "sideloads", "contaminated", "outsideWriters"):
            self.assertEqual(marker[key], [], key)
        self.assertEqual(marker["toggles"], {})
        self.assertRegex(marker["created"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertEqual(self.marker(), marker)
        source = {e["name"]: e for e in yaml.safe_load((self.src / "mods.yml").read_text("utf-8"))}
        self.assertEqual(yaml.safe_load((self.prof() / "mods.yml").read_text("utf-8")), [source[n] for n in CLOSURE])
        listed = profiles.list(self.P)
        self.assertEqual([(p["name"], p["kind"], p["source"]) for p in listed], [("scepter", "minimal", "Default")])

    def test_create_installs_guard_and_plugin_with_hashes(self):
        marker = self.create()
        built = fixtures.BUILD_FILES
        self.assertEqual(marker["runpilot"], {"guard": sha(built["RunPilot.Guard.dll"]), "dll": sha(built["RunPilot.dll"]),
                                              "core": sha(built["RunPilot.Core.dll"])})
        for rel, name in (("patchers/RunPilot", "RunPilot.Guard.dll"), ("plugins/RunPilot", "RunPilot.dll"),
                          ("plugins/RunPilot", "RunPilot.Core.dll")):
            self.assertEqual((self.bx() / rel / name).read_bytes(), built[name], name)

    def test_missing_build_file_is_named(self):
        (self.build / "RunPilot.Core.dll").unlink()
        with self.assertRaisesRegex(profiles.ProfileError, "RunPilot.Core.dll"):
            self.create()
        self.assert_no_profiles()

    def test_create_never_writes_source(self):
        before = fixtures.tree_state(self.P.tmm_data)
        self.create()
        self.mirror()
        self.assertEqual(fixtures.tree_state(self.P.tmm_data), before)

    def test_create_refuses_links(self):
        os.link(self.src / TOOLKIT, self.root / "second-name.dll")
        with self.assertRaisesRegex(profiles.ProfileError, "hard link"):
            self.create()
        self.assert_no_profiles()

    def test_create_refuses_reparse_point(self):
        outside = self.root / "outside"
        fixtures.put(outside / "Evil.dll", b"MZ evil")
        before = fixtures.tree_state(outside)
        self.junction(outside, self.src / "BepInEx" / "plugins" / "IHarbHD-DebugToolkit" / "linked")
        with self.assertRaisesRegex(profiles.ProfileError, "link or junction"):
            self.create()
        self.assert_no_profiles()
        self.assertEqual(fixtures.tree_state(outside), before)

    def test_create_refuses_a_linked_package_folder(self):
        package = self.src / "BepInEx" / "plugins" / "IHarbHD-DebugToolkit"
        moved = self.root / "moved-toolkit"
        os.rename(package, moved)
        self.junction(moved, package)
        with self.assertRaisesRegex(profiles.ProfileError, "link or junction"):
            self.create()
        self.assert_no_profiles()

    def test_create_checks_its_arguments(self):
        for kind, source, packages in (("full", "Default", WANTED), ("mirror", "Default", WANTED),
                                       ("minimal", "Default", ()), ("minimal", "..\\profiles\\Default", WANTED),
                                       ("minimal", "Nowhere", WANTED), ("minimal", "", WANTED)):
            with self.subTest(kind=kind, source=source), self.assertRaises(profiles.ProfileError):
                profiles.create(self.P, "scepter", kind, source, packages, build_dir=self.build)
        with self.assertRaisesRegex(profiles.ProfileError, "list of package names"):
            profiles.create(self.P, "scepter", "minimal", "Default", "IHarbHD-DebugToolkit", build_dir=self.build)
        self.assert_no_profiles()


class SideloadTests(ProfilesTestCase):
    def test_sideload_installs_and_records(self):
        src = self.patch_file("Projects", "AncientScepterUnofficialPatch", "bin", "Patch.dll")
        md5 = hashlib.md5(PATCH).hexdigest()
        marker = self.create(sideloads=[profiles.Sideload(src, DEST, md5)])
        self.assertEqual((self.bx() / DEST / "Patch.dll").read_bytes(), PATCH)
        self.assertEqual(marker["sideloads"], [{"src": "~/Projects/AncientScepterUnofficialPatch/bin/Patch.dll",
                                                "dest": DEST + "/Patch.dll", "sha256": sha(PATCH), "md5": md5}])
        watcher = self.patch_file("OneDrive", "Desktop", "RoR2 Mod Watcher", "builds", "Patch.dll")
        marker = self.create(name="watcher", sideloads=[profiles.Sideload(watcher, DEST, None)])
        self.assertEqual(marker["sideloads"], [{"src": "~/OneDrive/Desktop/RoR2 Mod Watcher/builds/Patch.dll",
                                                "dest": DEST + "/Patch.dll", "sha256": sha(PATCH), "md5": md5}])

    def test_sideload_must_be_a_plain_file(self):
        folder = self.home / "Projects" / "Patch" / "Folder.dll"
        folder.mkdir(parents=True)
        linked = self.patch_file("Projects", "Patch", "Linked.dll")
        os.link(linked, self.root / "second-name.dll")
        for src in (folder, linked):
            with self.subTest(src=src.name), self.assertRaisesRegex(profiles.ProfileError, "plain file"):
                self.create(sideloads=[profiles.Sideload(src, DEST, None)])
        self.assert_no_profiles()

    def test_sideload_can_replace_a_copied_file(self):
        src = self.patch_file("Projects", "Patch", "AncientScepter.dll")
        marker = self.create(sideloads=[profiles.Sideload(src, "plugins/amogus_lovers-StandaloneAncientScepter", None)])
        self.assertEqual((self.prof() / SCEPTER).read_bytes(), PATCH)
        self.assertNotIn(SCEPTER, marker["files"])
        self.assertEqual(marker["sideloads"][0]["dest"], SCEPTER[len("BepInEx/"):])
        self.assertEqual(self.verify(), (True, []))

    def test_sideload_md5_must_match(self):
        src = self.patch_file("Projects", "Patch", "Patch.dll")
        with self.assertRaisesRegex(profiles.ProfileError, "md5"):
            self.create(sideloads=[profiles.Sideload(src, DEST, "0" * 32)])
        self.assert_no_profiles()

    def test_sideload_outside_allowed_roots_refused(self):
        in_temp = self.root / "Patch.dll"
        fixtures.put(in_temp, PATCH)
        self.patch_file("x", "Patch.dll")
        sneaky = Path(str(self.home / "Projects") + "\\..\\x\\Patch.dll")
        outside = self.root / "outside"
        fixtures.put(outside / "Patch.dll", PATCH)
        (self.home / "Projects").mkdir(parents=True)
        self.junction(outside, self.home / "Projects" / "linked")
        linked = self.home / "Projects" / "linked" / "Patch.dll"
        for src in (in_temp, sneaky, linked):
            with self.subTest(src=str(src)[len(str(self.root)):]), \
                    self.assertRaisesRegex(profiles.ProfileError, "sideload"):
                self.create(sideloads=[profiles.Sideload(src, DEST, None)])
        self.assert_no_profiles()

    def test_sideload_dest_must_be_a_package_folder(self):
        src = self.patch_file("Projects", "Patch", "Patch.dll")
        for dest in ("../x", "core/x", "config/x", "plugins", "plugins/RunPilot", "Patchers/runpilot", "C:/x",
                     "plugins/a/../../x", ""):
            with self.subTest(dest=dest), self.assertRaises(profiles.ProfileError):
                self.create(sideloads=[profiles.Sideload(src, dest, None)])
        with self.assertRaisesRegex(profiles.ProfileError, "two sideloads"):
            self.create(sideloads=[profiles.Sideload(src, DEST, None), profiles.Sideload(src, DEST.upper(), None)])
        self.assert_no_profiles()


class ReplaceTests(ProfilesTestCase):
    def test_existing_profile_needs_replace(self):
        self.create()
        with self.assertRaisesRegex(profiles.ProfileError, "exists"):
            self.create()

    def test_replace_rebuilds_the_profile(self):
        self.create()
        fixtures.put(self.bx() / "plugins" / "stray.txt", b"x")
        marker = self.create(replace=True)
        self.assertFalse((self.bx() / "plugins" / "stray.txt").exists())
        self.assertEqual(self.marker(), marker)
        self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["scepter"])      # nothing left beside it

    def generated_hooks(self):
        """The file HookGenPatcher writes into a profile on its first boot."""
        hooks = self.prof() / profiles.MMHOOK_FILE
        fixtures.put(hooks, b"MZ hooks generated in the lab")
        return hooks

    def test_replace_keeps_the_generated_hooks(self):
        """A rebuilt profile without them spends 5 to 21 s of its next boot on making them again."""
        self.create()
        hooks = self.generated_hooks()
        before = os.stat(hooks)
        marker = self.create(replace=True)
        self.assertEqual(hooks.read_bytes(), b"MZ hooks generated in the lab")
        self.assertEqual(os.stat(hooks).st_ino, before.st_ino, "moved, not written again")
        self.assertEqual([rel for rel in marker["files"] if "MMHOOK" in rel.upper()], [])
        self.assertEqual(self.verify(), (True, []))
        self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["scepter"])

    def test_a_rebuild_goes_on_without_the_hooks(self):
        self.create()
        hooks = self.generated_hooks()
        real = os.rename

        def rename(src, dst):
            if Path(src).name == hooks.name:
                raise PermissionError(13, "Access is denied")
            real(src, dst)
        with mock.patch.object(os, "rename", rename):
            marker = self.create(replace=True)
        self.assertEqual(self.marker(), marker)
        self.assertFalse(hooks.exists())
        self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["scepter"])

    def test_hooks_that_came_with_a_sideload_are_left_alone(self):
        own = self.patch_file("Projects", "Hooks", "MMHOOK_RoR2.dll")
        self.create()
        hooks = self.generated_hooks()
        self.create(replace=True, sideloads=[profiles.Sideload(own, "plugins/MMHOOK", None)])
        self.assertEqual(hooks.read_bytes(), PATCH)
        self.assertEqual(self.verify(), (True, []))

    def test_failed_replace_keeps_the_old_profile(self):
        self.create()
        (self.build / "RunPilot.dll").unlink()
        with self.assertRaisesRegex(profiles.ProfileError, "RunPilot.dll"):
            self.create(replace=True)
        self.assertTrue((self.prof() / TOOLKIT).exists())
        self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["scepter"])

    def test_a_file_in_use_stops_a_replace_and_is_named(self):
        """A build is still writing its DLL, or the mod manager is updating a mod."""
        patch = self.patch_file("Projects", "Patch", "Patch.dll")
        loads = [profiles.Sideload(patch, DEST, None)]
        self.create(sideloads=loads)
        before = fixtures.tree_state(self.prof())
        for path, what in ((patch, "can't read the sideload"),
                           (self.build / "RunPilot.dll", "can't read RunPilot's build"),
                           (self.src / TOOLKIT, "couldn't build the profile")):
            with self.subTest(path=path.name), in_use(path), mock.patch.object(fsutil, "RETRY_S", 0):
                with self.assertRaises(profiles.ProfileError) as cm:
                    self.create(replace=True, sideloads=loads)
                self.assertEqual(str(cm.exception), "%s: %s: Permission denied; does another program have it open?"
                                 % (what, path.name), "without the path, which holds the user's name")
                self.assertEqual(fixtures.tree_state(self.prof()), before)
                self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["scepter"])
        with in_use(self.build / "RunPilot.dll"), mock.patch.object(fsutil, "RETRY_S", 0):
            ok, (problem,) = self.verify()
        self.assertFalse(ok)
        self.assertIn("can't read RunPilot's build: RunPilot.dll: ", problem)

    def test_a_build_that_is_just_being_written_is_waited_for(self):
        patch = self.patch_file("Projects", "Patch", "Patch.dll")
        loads = [profiles.Sideload(patch, DEST, None)]
        for path in (patch, self.build / "RunPilot.dll", self.src / TOOLKIT):
            with self.subTest(path=path.name), in_use(path) as let_go, mock.patch.object(fsutil.time, "sleep", let_go):
                self.create(replace=True, sideloads=loads)
        self.assertEqual(self.verify(), (True, []))

    def test_replace_refuses_a_hard_link_in_the_old_profile(self):
        self.create()
        os.link(self.prof() / TOOLKIT, self.root / "second-name.dll")
        with self.assertRaisesRegex(profiles.ProfileError, "hard link"):
            self.create(replace=True)
        self.assertTrue((self.prof() / TOOLKIT).exists())
        self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["scepter"])

    def test_replace_refuses_a_profile_in_use(self):
        self.create()
        fake_host.fake_time(self, fsutil)
        with open(self.prof() / TOOLKIT, "rb"):                    # the game holds its DLLs open
            with self.assertRaisesRegex(profiles.ProfileError, "in use"):
                self.create(replace=True)
        self.assertEqual(self.marker()["closure"], CLOSURE)
        self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["scepter"])

    def test_remove_tree_only_deletes_the_profiles_own_folders(self):
        for target in (self.lab_profiles / "other", self.P.lab_root / "scepter"):   # wrong name, wrong place
            fixtures.put(target / "keep.txt", b"keep me")
            with self.subTest(target=target.parent.name + "/" + target.name), \
                    self.assertRaisesRegex(profiles.ProfileError, "won't delete"):
                profiles._remove_tree(self.P, target, "scepter")
            self.assertEqual((target / "keep.txt").read_bytes(), b"keep me")

    def test_replace_stays_inside_profile(self):
        self.create()
        outside = self.root / "outside"
        fixtures.put(outside / "keep.txt", b"keep me")
        before = fixtures.tree_state(outside)
        self.junction(outside, self.bx() / "plugins" / "linked")
        with self.assertRaisesRegex(profiles.ProfileError, "link or junction"):
            self.create(replace=True)
        self.assertEqual(fixtures.tree_state(outside), before)
        self.assertTrue((self.prof() / profiles.MARKER).exists())
        self.assertTrue((self.prof() / TOOLKIT).exists())
        self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["scepter"])


class MirrorTests(ProfilesTestCase):
    def test_mirror_marks_contaminated(self):
        self.assertEqual(self.mirror()["contaminated"], ["Fake-StartInBazaar"])
        self.assertEqual(self.create()["contaminated"], [])

    def test_mirror_copies_unlisted_folders(self):
        fixtures.put(self.src / "BepInEx" / "plugins" / "Loose.dll", b"MZ loose")
        fixtures.put(self.src / "BepInEx" / "plugins" / "RunPilot" / "RunPilot.dll", b"MZ an old RunPilot")
        fixtures.put(self.src / "BepInEx" / "patchers" / "Mentalize-SomePatch" / "gui" / "BepInEx_GUI.exe", b"MZ gui")
        marker = self.mirror()
        enabled = [n for n, _, _, on in fixtures.FAKE_MODS if on and n != "RiskofThunder-BepInEx_GUI"]
        self.assertEqual(marker["closure"], enabled)
        self.assertEqual(marker["packages"], {n: VERSIONS[n] for n in enabled})
        self.assertEqual(marker["requested"], [])
        self.assertEqual(marker["unlisted"], ["Mentalize-SomePatch", "Some-Mod"])
        self.assertEqual(marker["excluded"], ["RiskofThunder-BepInEx_GUI", "plugins/RunPilot", "plugins/Loose.dll",
                                              "patchers/Mentalize-SomePatch/gui/BepInEx_GUI.exe"])
        bx = self.bx("everything")
        self.assertEqual((bx / "patchers" / "Mentalize-SomePatch" / "SomePatch.dll").read_bytes(), b"MZ unlisted patch")
        self.assertEqual((bx / "plugins" / "Some-Mod" / "SomeMod.dll").read_bytes(), b"MZ mod")
        self.assertEqual((bx / "core" / "Other-CoreLib" / "CoreLib.dll").read_bytes(), b"MZ core lib")
        self.assertEqual((bx / "plugins" / "RunPilot" / "RunPilot.dll").read_bytes(), fixtures.BUILD_FILES["RunPilot.dll"])
        self.assertFalse((bx / "patchers" / "Mentalize-SomePatch" / "gui").exists())
        for gone in ("plugins/MMHOOK", "plugins/Loose.dll", "plugins/Fake-Disabled", "patchers/RiskofThunder-BepInEx_GUI"):
            self.assertFalse((bx / gone).exists(), gone)

    def test_disabled_packages_left_out(self):
        marker = self.mirror()
        self.assertNotIn("Fake-Disabled", marker["packages"])
        self.assertFalse((self.bx("everything") / "plugins" / "Fake-Disabled").exists())
        with self.assertRaisesRegex(profiles.ProfileError, "disabled"):
            self.create(packages=["Fake-Disabled"])
        with self.assertRaisesRegex(profiles.ProfileError, "BepInEx_GUI"):
            self.create(packages=["RiskofThunder-BepInEx_GUI"])
        self.assertEqual(sorted(os.listdir(self.lab_profiles)), ["everything"])


class ScanTests(ProfilesTestCase):
    def test_scan_dll_reads_plugins_and_persist(self):
        dlls = self.root / "dlls"
        fixtures.make_plugin_dll(dlls / "Saver.dll", "aaa.saver", deps=["zeta.lib"], persist=True)
        self.assertEqual(profiles.scan_dll(dlls / "Saver.dll"), ({"aaa.saver": ["zeta.lib"]}, True))
        fixtures.make_plugin_dll(dlls / "Two.dll", "b.mod", deps=["x.lib", "y.lib"])
        self.assertEqual(profiles.scan_dll(dlls / "Two.dll"), ({"b.mod": ["x.lib", "y.lib"]}, False))
        fixtures.make_plugin_dll(dlls / "Lib.dll", None, persist=True)
        self.assertEqual(profiles.scan_dll(dlls / "Lib.dll"), ({}, True))
        fixtures.put(dlls / "Stub.dll", b"MZ stub")
        fixtures.put(dlls / "notes.dll", b"just text")
        for path in (Path(sys.executable), dlls / "Stub.dll", dlls / "notes.dll"):
            with self.subTest(path=path.name):
                self.assertEqual(profiles.scan_dll(path), ({}, False))

    def test_scan_dll_reads_built_plugin(self):
        built = config.REPO_ROOT / "plugin" / "out" / "RunPilot.dll"       # from tools/build.ps1
        if not built.is_file():
            self.skipTest("plugin/out/RunPilot.dll isn't built (needs tools/build.ps1)")
        self.assertEqual(profiles.scan_dll(built).plugins, {"com.Mentalize.RunPilot": []})

    def test_scan_dll_refuses_broken_metadata(self):
        dlls = self.root / "dlls"
        fixtures.make_plugin_dll(dlls / "Good.dll", "aaa.saver")
        data = (dlls / "Good.dll").read_bytes()
        at = data.index(b"BSJB")
        fixtures.put(dlls / "Broken.dll", data[:at] + b"XXXX" + data[at + 4:])
        fixtures.put(dlls / "Cut.dll", data[:at + 40])
        for name in ("Broken.dll", "Cut.dll"):
            with self.subTest(name=name), self.assertRaisesRegex(profiles.ProfileError, name):
                profiles.scan_dll(dlls / name)


class OrderTests(unittest.TestCase):
    def test_load_order_matches_chainloader(self):
        order = profiles.load_order({"zeta.lib": [], "beta.mod": ["zeta.lib"], "aaa.saver": [], "com.Mentalize.RunPilot": []})
        self.assertEqual(order, ["aaa.saver", "zeta.lib", "beta.mod", "com.Mentalize.RunPilot"])
        # several dependencies load in the order the plugin declares them
        self.assertEqual(profiles.load_order({"a.mod": ["z.lib", "y.lib"], "y.lib": [], "z.lib": []}),
                         ["z.lib", "y.lib", "a.mod"])

    def test_load_order_ignores_case_and_missing_dependencies(self):
        # a dependency spelled in another case finds its deps but isn't the plugin, as in the chainloader
        self.assertEqual(profiles.load_order({"B.mod": [], "a.mod": ["gone.lib"], "c.mod": ["A.MOD"]}),
                         ["a.mod", "B.mod", "c.mod"])
        # so x.lib's own dependency comes first, while x.lib itself loads at its own place
        self.assertEqual(profiles.load_order({"b.mod": ["X.LIB"], "x.lib": ["z.lib"], "z.lib": []}),
                         ["z.lib", "b.mod", "x.lib"])
        # GUIDs that differ only in case count once: the first spelling, with both lists of dependencies
        self.assertEqual(profiles.load_order({"x.mod": [], "X.MOD": ["z.lib"], "z.lib": []}), ["z.lib", "x.mod"])
        self.assertEqual(profiles.load_order({"x.mod": ["y.lib"], "X.MOD": ["z.lib"], "y.lib": [], "z.lib": []}),
                         ["y.lib", "z.lib", "x.mod"])

    def test_unsure_marks_punctuation_and_equal_names(self):
        for a, b, unsure in (("abc", "abd", False), ("ab_c", "abdc", True), ("ab-c", "abc", True), ("abc", "abc", True),
                             ("abc", "abcd", False), ("abc", "abc.d", True), ("ab\u00e9", "abf", True)):
            with self.subTest(a=a, b=b):
                self.assertEqual(profiles._unsure(a, b), unsure)
                self.assertEqual(profiles._unsure(b, a), unsure)

    def test_load_order_cycle_raises(self):
        with self.assertRaisesRegex(profiles.ProfileError, "cycle"):
            profiles.load_order({"a.mod": ["b.mod"], "b.mod": ["a.mod"]})


class OutsideWriterTests(ProfilesTestCase):
    def test_mirror_toggles_outside_writers_off(self):
        self.add_dll_package("aaa-Saver", "plugins", "aaa.saver", persist=True)
        self.add_dll_package("zzz-Saver", "plugins", "zzz.saver", persist=True)
        self.add_dll_package("Owner-RiskOfWaitingRedux", "plugins", "owner.riskofwaitingredux")
        self.add_dll_package("Owner-ThunderstoreInterface", "plugins", "owner.tsi")
        self.add_dll_package("zzz-Patcher", "patchers", "zzz.patcher", persist=True)
        self.add_dll_package("zzz-Lib", "plugins", None, persist=True)
        marker = self.mirror()
        self.assertEqual(marker["outsideWriters"], [
            {"package": "aaa-Saver", "guids": ["aaa.saver"], "why": "persist", "before": True},
            {"package": "Owner-RiskOfWaitingRedux", "guids": ["owner.riskofwaitingredux"], "why": "game-root",
             "before": False},
            {"package": "Owner-ThunderstoreInterface", "guids": ["owner.tsi"], "why": "network", "before": False},
            {"package": "zzz-Lib", "guids": [], "why": "persist", "before": True},              # declares no plugin
            {"package": "zzz-Patcher", "guids": ["zzz.patcher"], "why": "persist", "before": True},  # a patcher
            {"package": "zzz-Saver", "guids": ["zzz.saver"], "why": "persist", "before": False}])
        off = ["plugins/aaa-Saver", "plugins/Owner-RiskOfWaitingRedux", "plugins/Owner-ThunderstoreInterface",
               "plugins/zzz-Lib", "patchers/zzz-Patcher"]
        self.assertEqual(marker["toggles"], {rel: "off" for rel in off})
        bx = self.bx("everything")
        for rel in off:
            self.assertTrue((bx / rel / "Mod.dll.old").exists(), rel)
            self.assertFalse((bx / rel / "Mod.dll").exists(), rel)
        self.assertTrue((bx / "plugins" / "zzz-Saver" / "Mod.dll").exists())
        self.assertEqual(self.verify("everything"), (True, []))

    def test_who_turns_an_outside_writer_off(self):
        """Those that load before RunPilot and need it, also through others; not one that loads later."""
        self.add_dll_package("zzz-Saver", "plugins", "zzz.saver", persist=True)
        self.add_dll_package("zzz-Between", "plugins", "zzz.between", deps=["ZZZ.saver"])
        self.add_dll_package("zzz-Later", "plugins", "zzz.later", deps=["zzz.saver"])
        marker = self.mirror()
        self.assertNotIn("plugins/zzz-Saver", marker["toggles"])
        self.assertEqual(profiles.turned_off_by(self.P, "everything", "zzz-Saver"), set())
        self.add_dll_package("aaa-Early", "plugins", "aaa.early", deps=["zzz.between"])
        self.add_dll_package("aaa-Other", "plugins", "aaa.other")
        marker = self.mirror(replace=True)
        self.assertEqual(marker["toggles"]["plugins/zzz-Saver"], "off")
        self.assertEqual(profiles.turned_off_by(self.P, "everything", "zzz-Saver"), {"aaa-Early", "zzz-Between"})

    def test_what_the_lab_keeps_off_and_who_needs_it(self):
        self.add_dll_package("aaa-Saver", "plugins", "aaa.saver", persist=True)
        self.add_dll_package("zzz-Saver", "plugins", "zzz.saver", persist=True)                  # stays on
        self.add_dll_package("Owner-ThunderstoreInterface", "plugins", "owner.tsi")
        fixtures.add_package(self.src, "Owner-Needy", "1.0.0", deps=["aaa-Saver-1.0.0", "zzz-Saver-1.0.0"])
        self.mirror()
        self.assertEqual(profiles.packages_off(self.P, "everything"), [
            {"package": "aaa-Saver", "guids": ["aaa.saver"], "needed_by": ["Owner-Needy"]},
            {"package": "Owner-ThunderstoreInterface", "guids": ["owner.tsi"], "needed_by": []}])
        profiles.toggle(self.P, "everything", "plugins/aaa-Saver", True)                          # on by hand
        self.assertEqual([k["package"] for k in profiles.packages_off(self.P, "everything")],
                         ["Owner-ThunderstoreInterface"])
        profiles.toggle(self.P, "everything", "plugins/aaa-Saver", False)
        profiles.toggle(self.P, "everything", "plugins/aaa-Saver/Mod.dll", True)                  # only the DLL in it
        profiles.toggle(self.P, "everything", "plugins/zzz-Saver", False)                         # not the lab's doing
        self.assertEqual([k["package"] for k in profiles.packages_off(self.P, "everything")],
                         ["Owner-ThunderstoreInterface"])

    def test_before_is_conservative_on_punctuation(self):
        self.add_dll_package("Owner-ComX", "plugins", "com_x.saver", deps=["zz.lib"], persist=True)
        self.add_dll_package("Owner-ZZLib", "plugins", "zz.lib", persist=True)
        order = profiles.load_order({"com_x.saver": ["zz.lib"], "zz.lib": [], profiles.RUNPILOT_GUID: []})
        self.assertEqual(order, [profiles.RUNPILOT_GUID, "zz.lib", "com_x.saver"])    # both after RunPilot...
        marker = self.mirror()
        self.assertEqual({w["package"]: w["before"] for w in marker["outsideWriters"]},
                         {"Owner-ComX": True, "Owner-ZZLib": True})                       # ...but "_" is unsure
        self.assertEqual(marker["toggles"], {"plugins/Owner-ComX": "off", "plugins/Owner-ZZLib": "off"})

    def test_runpilot_itself_is_never_an_outside_writer(self):
        fixtures.make_plugin_dll(self.build / "RunPilot.dll", profiles.RUNPILOT_GUID, persist=True)
        marker = self.mirror()
        self.assertEqual([w["package"] for w in marker["outsideWriters"]], [])
        self.assertEqual(marker["toggles"], {})
        self.assertTrue((self.bx("everything") / "plugins" / "RunPilot" / "RunPilot.dll").exists())

    def test_minimal_refuses_a_named_outside_writer(self):
        self.add_dll_package("aaa-Saver", "plugins", "aaa.saver", persist=True)
        with self.assertRaisesRegex(profiles.ProfileError, "aaa-Saver"):
            self.create(packages=["aaa-Saver"])
        self.assert_no_profiles()

    def test_a_side_loaded_outside_writer_is_refused(self):
        """Like a package that is asked for by name: off, it would be missing from every game without a word."""
        self.add_dll_package("aaa-Saver", "plugins", "aaa.saver", persist=True)
        patch, plain = self.patch_file("Projects", "Patch.dll"), self.patch_file("Projects", "Plain.dll")
        fixtures.make_plugin_dll(patch, None, persist=True)
        notes = self.patch_file("Projects", "notes.txt")
        for src, dest in ((patch, DEST), (patch, "plugins/" + DEST.split("/")[1]), (plain, "patchers/aaa-Saver")):
            with self.subTest(dest=dest):
                with self.assertRaisesRegex(profiles.ProfileError, "%s may write outside the profile .*%s can't be "
                                                                   "side-loaded" % (dest.split("/")[1], src.name)):
                    self.mirror(sideloads=[profiles.Sideload(src, dest, None)])
        self.assert_no_profiles()
        self.mirror(sideloads=[profiles.Sideload(notes, "plugins/aaa-Saver", None)])        # no DLL, so nothing is off
        fixtures.make_plugin_dll(patch, "zzz.patch", persist=True)
        marker = self.create(sideloads=[profiles.Sideload(patch, "plugins/Owner-Patch", None)])
        self.assertEqual(marker["toggles"], {}, "this one loads after RunPilot, which redirects its writes")

    def test_minimal_turns_off_an_outside_writer_it_depends_on(self):
        self.add_dll_package("aaa-Saver", "plugins", "aaa.saver", persist=True)
        self.add_dll_package("zzz-Saver", "plugins", "zzz.saver", persist=True)
        fixtures.add_package(self.src, "Owner-Needy", "1.0.0", deps=["aaa-Saver-1.0.0"])
        fixtures.make_plugin_dll(self.src / "BepInEx" / "plugins" / "Owner-Needy" / "Needy.dll", "owner.needy",
                                 deps=["aaa.saver"])
        marker = self.create(packages=["Owner-Needy"])
        self.assertEqual(marker["closure"], ["aaa-Saver", "Owner-Needy"])
        self.assertEqual(marker["toggles"], {"plugins/aaa-Saver": "off"})
        for on in (False, True):                                                # off from the start, on by hand
            if on:
                profiles.toggle(self.P, "scepter", "plugins/aaa-Saver", True)
            self.assertEqual(profiles.not_as_toggled(self.marker(), {}), {})
        marker = self.create(name="late", packages=["zzz-Saver"])               # loads after RunPilot: stays on
        self.assertEqual(marker["toggles"], {})
        self.assertEqual([w["before"] for w in marker["outsideWriters"]], [False])


class ToggleTests(ProfilesTestCase):
    def setUp(self):
        super().setUp()
        r2 = self.src / "BepInEx" / "plugins" / "RiskofThunder-R2API_Core"
        fixtures.put(r2 / "Top.dll", b"MZ top")
        fixtures.put(r2 / "R2API.Core" / "deep" / "Deep.DLL", b"MZ deep")
        fixtures.put(r2 / "Old.dll.old", b"MZ already off in the source")
        self.create()
        self.r2 = self.bx() / "plugins" / "RiskofThunder-R2API_Core"

    def test_toggle_renames_every_dll(self):
        names = ["Top.dll", "R2API.Core/R2API.Core.dll", "R2API.Core/deep/Deep.DLL"]
        result = profiles.toggle(self.P, "scepter", "plugins/RiskofThunder-R2API_Core", False)
        self.assertEqual((result["rel"], result["state"]), ("plugins/RiskofThunder-R2API_Core", "off"))
        for n in names:
            self.assertFalse((self.r2 / n).exists(), n)
            self.assertTrue((self.r2 / (n + ".old")).exists(), n)
        self.assertEqual(self.marker()["toggles"], {"plugins/RiskofThunder-R2API_Core": "off"})
        with self.assertRaisesRegex(profiles.ProfileError, "no DLL"):
            profiles.toggle(self.P, "scepter", "plugins/RiskofThunder-R2API_Core", False)
        profiles.toggle(self.P, "scepter", "plugins\\RiskofThunder-R2API_Core\\", True)
        for n in names:
            self.assertTrue((self.r2 / n).exists(), n)
        self.assertTrue((self.r2 / "Old.dll.old").exists())         # off in the source, so it stays off
        self.assertFalse((self.r2 / "Old.dll").exists())
        self.assertEqual(self.marker()["toggles"], {"plugins/RiskofThunder-R2API_Core": "on"})
        profiles.toggle(self.P, "scepter", "plugins/IHarbHD-DebugToolkit/DebugToolkit.dll", False)
        self.assertTrue((self.prof() / (TOOLKIT + ".old")).exists())
        profiles.toggle(self.P, "scepter", "plugins/IHarbHD-DebugToolkit/DebugToolkit.dll", True)
        self.assertTrue((self.prof() / TOOLKIT).exists())

    def test_a_dll_off_in_the_source_stays_off_when_the_lab_root_is_a_junction(self):
        real = self.root / "real-lab"
        os.rename(self.P.lab_root, real)
        self.junction(real, self.P.lab_root)                 # a hand-made junction as the lab root
        rel = "plugins/RiskofThunder-R2API_Core"
        profiles.toggle(self.P, "scepter", rel, False)
        result = profiles.toggle(self.P, "scepter", rel, True)
        self.assertTrue((self.r2 / "Old.dll.old").exists(), "a DLL that was off in the source came on")
        self.assertFalse((self.r2 / "Old.dll").exists())
        self.assertTrue((self.r2 / "Top.dll").exists())
        self.assertTrue(all(f.startswith("BepInEx/plugins/") for f in result["files"]), result["files"])

    def test_nested_toggles_follow_the_most_specific(self):
        folder = "plugins/RiskofThunder-R2API_Core"
        self.assertTrue(profiles.is_on(self.marker(), folder + "/Top.dll"))
        profiles.toggle(self.P, "scepter", folder, False)
        profiles.toggle(self.P, "scepter", folder + "/Top.dll", True)
        self.assertEqual([profiles.is_on(self.marker(), folder + name) for name in
                          ("/TOP.dll", "/R2API.Core/R2API.Core.dll", "/R2API.Core/deep/Deep.DLL", "/readme.md")],
                         [True, False, False, True], "only a DLL can be off")
        self.assertTrue((self.r2 / "Top.dll").exists())
        self.assertTrue((self.r2 / "R2API.Core" / "R2API.Core.dll.old").exists())
        self.assertEqual(self.marker()["toggles"], {folder: "off", folder + "/Top.dll": "on"})
        self.assertEqual(self.verify(), (True, []))
        profiles.toggle(self.P, "scepter", folder, True)
        self.assertEqual(self.marker()["toggles"], {folder: "on"})
        self.assertEqual(self.verify(), (True, []))

    def test_dlls_that_are_not_as_a_variant_toggles_them(self):
        folder = "plugins/RiskofThunder-R2API_Core"
        top, core = folder + "/Top.dll", folder + "/R2API.Core/R2API.Core.dll"
        deep = folder + "/R2API.Core/deep/Deep.DLL"

        def wrong(wanted):
            found = profiles.not_as_toggled(self.marker(), wanted)
            self.assertEqual(list(found), sorted(found, key=str.casefold))
            return found
        self.assertEqual(wrong({}), {})
        self.assertEqual(wrong({folder: True}), {})
        self.assertEqual(wrong({folder: False}), {top: True, core: True, deep: True})
        profiles.toggle(self.P, "scepter", folder, False)
        self.assertEqual(wrong({}), {top: False, core: False, deep: False})
        self.assertEqual(wrong({folder.replace("/", "\\").upper() + "\\": False}), {})
        profiles.toggle(self.P, "scepter", top, True)
        self.assertEqual(wrong({folder: False}), {top: True}, "on inside a folder that is off")
        self.assertEqual(wrong({folder: False, top: True}), {})
        self.assertEqual(wrong({folder: True, core: False}), {deep: False}, "either of two that cover a DLL will do")

    def test_toggle_refuses_a_name_collision(self):
        fixtures.put(self.r2 / "Top.dll.old", b"MZ an older copy")
        before = fixtures.tree_state(self.prof())
        with self.assertRaisesRegex(profiles.ProfileError, "Top.dll.old is already there"):
            profiles.toggle(self.P, "scepter", "plugins/RiskofThunder-R2API_Core", False)
        self.assertEqual(fixtures.tree_state(self.prof()), before)

    def test_toggle_rolls_back_when_a_rename_fails(self):
        before = fixtures.tree_state(self.prof())
        fake_host.fake_time(self, fsutil)
        with open(self.r2 / "Top.dll", "rb"):                            # renamed last, and held open
            with self.assertRaisesRegex(profiles.ProfileError, "Top.dll"):
                profiles.toggle(self.P, "scepter", "plugins/RiskofThunder-R2API_Core", False)
        self.assertEqual(fixtures.tree_state(self.prof()), before)

    def test_toggle_refuses_runpilot(self):
        before = fixtures.tree_state(self.prof())
        for rel in ("plugins/RunPilot", "patchers/RunPilot", "plugins/RunPilot/RunPilot.dll", "Plugins/runpilot",
                    "plugins", "patchers", ".", "", "core", "core/BepInEx.dll"):
            with self.subTest(rel=rel), self.assertRaises(profiles.ProfileError):
                profiles.toggle(self.P, "scepter", rel, False)
        self.assertEqual(fixtures.tree_state(self.prof()), before)

    def test_toggle_refuses_escape(self):
        outside = self.root / "outside"
        fixtures.put(outside / "Evil.dll", b"MZ evil")
        before = fixtures.tree_state(outside)
        self.junction(outside, self.bx() / "plugins" / "linked")
        for rel in ("..\\x", "../x", "plugins/../../x", str(self.root / "x"), "C:\\Windows", "plugins/linked",
                    "plugins/linked/Evil.dll"):
            with self.subTest(rel=rel), self.assertRaises(profiles.ProfileError):
                profiles.toggle(self.P, "scepter", rel, False)
        self.assertEqual(fixtures.tree_state(outside), before)
        self.assertTrue((self.prof() / TOOLKIT).exists())
        self.assertEqual(self.marker()["toggles"], {})

    def test_toggle_needs_a_profile(self):
        with self.assertRaises(profiles.ProfileError):
            profiles.toggle(self.P, "nothing", "plugins/IHarbHD-DebugToolkit", False)


class HelpExampleTests(ProfilesTestCase):
    """Every example the profile help shows runs as written."""

    def help_text(self):
        from runpilot import cli
        sub = next(a for a in cli._parser()._actions if getattr(a, "choices", None) and "profile" in a.choices)
        return cli, "".join(sub.choices["profile"].format_help().split())     # argparse wraps at hyphens

    def test_the_toggle_example_toggles(self):
        cli, text = self.help_text()
        self.assertIn(cli.TOGGLE_EXAMPLE, text)
        self.assertNotIn("BepInEx/", text)
        self.create()
        result = profiles.toggle(self.P, "scepter", cli.TOGGLE_EXAMPLE, False)
        self.assertEqual(result["state"], "off")

    def test_the_sideload_example_installs(self):
        cli, text = self.help_text()
        self.assertIn(cli.SIDELOAD_EXAMPLE, text)
        self.assertNotIn("#", text)
        src_text, dest, md5 = cli.SIDELOAD_EXAMPLE.split("|")
        self.assertEqual(md5, "<md5>")
        self.assertTrue(src_text.startswith("C:/Users/you/Projects/"), src_text)
        src = self.patch_file(*src_text[len("C:/Users/you/"):].split("/"))
        spec = "%s|%s|%s" % (src, dest, hashlib.md5(PATCH).hexdigest().upper())
        load = cli.parse_sideload(spec)
        marker = self.create(sideloads=[load])
        self.assertEqual(marker["sideloads"][0]["dest"], dest + "/" + src.name)
        for bad in ("a|b", "a||c", "src=dest#md5"):
            self.assertIsNone(cli.parse_sideload(bad), bad)


class VerifyTests(ProfilesTestCase):
    def test_mirror_names_new_files_in_both_listed_and_hand_installed_folders(self):
        self.mirror()
        self.create()
        extra = ["BepInEx/plugins/Local-Patch/Plugin.dll",
                 "BepInEx/plugins/Some-Mod/extra/Helper.dll"]
        for rel in extra:
            fixtures.put(self.src / rel, b"MZ extra")
        self.assertEqual(self.verify("everything"),
                         (False, ["source profile changed: %s (added)" % rel for rel in extra]))
        self.assertEqual(self.verify(), (True, []))
        self.mirror(replace=True)
        self.assertEqual(self.verify("everything"), (True, []))

    def test_a_mirror_ignores_new_files_that_it_would_not_copy_or_track(self):
        self.mirror()
        for rel in ("config/generated.cfg", "plugins/loose.dll", "plugins/RunPilot/tool.dll",
                    "plugins/RiskofThunder-BepInEx_GUI/helper.dll", "plugins/Some-Mod/bepinex_gui.exe"):
            fixtures.put(self.src / "BepInEx" / rel, b"ignored")
        self.assertEqual(self.verify("everything"), (True, []))

    def test_verify_detects_changed_dll_and_source_drift(self):
        self.create()
        self.assertEqual(self.verify(), (True, []))
        (self.prof() / TOOLKIT).write_bytes(b"MZ tampered")

        def bump(entries):
            next(e for e in entries if e["name"] == "IHarbHD-DebugToolkit")["versionNumber"]["minor"] = 16
        edit_mods(self.src, bump)
        (self.src / TOOLKIT).write_bytes(b"MZ newer toolkit")       # the version change already covers it
        (self.src / R2API).write_bytes(b"MZ patched in place")
        ok, problems = self.verify()
        self.assertFalse(ok)
        self.assertEqual(sorted(problems), sorted([
            "file changed: " + TOOLKIT,
            "source profile changed: IHarbHD-DebugToolkit 3.15.0 " + ARROW + " 3.16.0",
            "source profile changed: " + R2API]))

    def test_verify_reports_removed_disabled_and_added_source_packages(self):
        self.create()
        self.mirror()

        def change(entries):
            entries[:] = [e for e in entries if e["name"] != "IHarbHD-DebugToolkit"]
            next(e for e in entries if e["name"] == "RiskofThunder-R2API_Core")["enabled"] = False
            entries.append(fixtures.mods_entry("Owner-New", "1.0.0"))
        edit_mods(self.src, change)
        self.assertEqual(sorted(self.verify()[1]), sorted([
            "source profile changed: IHarbHD-DebugToolkit 3.15.0 " + ARROW + " (removed)",
            "source profile changed: RiskofThunder-R2API_Core 5.1.5 " + ARROW + " (disabled)"]))
        self.assertEqual(sorted(self.verify("everything")[1]), sorted([
            "source profile changed: IHarbHD-DebugToolkit 3.15.0 " + ARROW + " (removed)",
            "source profile changed: RiskofThunder-R2API_Core 5.1.5 " + ARROW + " (disabled)",
            "source profile changed: Owner-New (none) " + ARROW + " 1.0.0"]))
        os.rename(self.src, self.root / "moved-away")
        self.assertIn("source profile missing: Default", self.verify()[1])

    def test_verify_reports_build_gui_config_and_missing_files(self):
        self.create()
        fixtures.put(self.build / "RunPilot.dll", b"MZ newer plugin")
        fixtures.put(self.bx() / "patchers" / "Extra" / "BepInEx_GUI.exe", b"MZ gui")
        cfg = self.bx() / "config" / "BepInEx.cfg"
        cfg.write_bytes(cfg.read_bytes().replace(b"LogLevels = All", b"LogLevels = Info"))
        gui = self.bx() / "config" / "BepInEx.GUI.cfg"
        gui.write_bytes(fixtures.GUI_CFG)
        (self.prof() / SCEPTER).unlink()
        (self.bx() / "plugins" / "RunPilot" / "RunPilot.Core.dll").write_bytes(b"MZ tampered core")
        ok, problems = self.verify()
        self.assertFalse(ok)
        self.assertEqual(sorted(problems), sorted([
            "RunPilot build changed; run rp profile refresh scepter",
            "bepinex_gui.exe is in the profile",
            "lab config changed: BepInEx.cfg [Logging.Disk] LogLevels",
            "lab config changed: BepInEx.GUI.cfg [Settings] Enable BepInEx GUI",
            "file missing: " + SCEPTER,
            "file changed: BepInEx/plugins/RunPilot/RunPilot.Core.dll"]))
        marker = profiles.refresh_runpilot(self.P, "scepter", build_dir=self.build)
        self.assertEqual((self.bx() / "plugins" / "RunPilot" / "RunPilot.dll").read_bytes(), b"MZ newer plugin")
        self.assertEqual(marker["runpilot"]["dll"], sha(b"MZ newer plugin"))
        self.assertEqual(self.marker(), marker)
        problems = self.verify()[1]
        self.assertNotIn("RunPilot build changed; run rp profile refresh scepter", problems)
        self.assertNotIn("file changed: BepInEx/plugins/RunPilot/RunPilot.Core.dll", problems)

    def test_verify_flags_a_file_runpilot_did_not_put_in_its_folders(self):
        # A guard-manifest.json the game doesn't name would be loaded by the guard in place of its own block list.
        self.create()
        fixtures.put(self.bx() / "patchers" / "RunPilot" / "guard-manifest.json", b'{"version": 1}')
        fixtures.put(self.bx() / "plugins" / "RunPilot" / "RunPilot.Adapter.Other.dll", b"MZ other")
        ok, problems = self.verify()
        self.assertFalse(ok)
        self.assertEqual(sorted(problems), [
            "unexpected file in RunPilot's folder: BepInEx/patchers/RunPilot/guard-manifest.json; run rp profile refresh scepter",
            "unexpected file in RunPilot's folder: BepInEx/plugins/RunPilot/RunPilot.Adapter.Other.dll; run rp profile refresh scepter"])
        profiles.refresh_runpilot(self.P, "scepter", build_dir=self.build)
        self.assertEqual(self.verify(), (True, []))
        self.assertTrue((self.bx() / "plugins" / "RunPilot" / "RunPilot.dll").is_file())

    def test_refresh_never_deletes_through_a_junction_in_runpilots_folder(self):
        # A junction there would let the clean-up of stray files delete what it points at, such as a held run's files.
        self.create()
        outside = self.P.lab_root / "runs" / "20261217-held"
        fixtures.put(outside / "held.json", b"{}")
        self.junction(outside, self.bx() / "plugins" / "RunPilot" / "linked")
        ok, problems = self.verify()
        self.assertFalse(ok)
        self.assertIn("RunPilot's folder BepInEx/plugins/RunPilot holds a link or junction; remove it by hand", problems)
        with self.assertRaisesRegex(profiles.ProfileError, "holds a link or junction"):
            profiles.refresh_runpilot(self.P, "scepter", build_dir=self.build)
        self.assertTrue((outside / "held.json").is_file())

    def test_verify_follows_toggled_names(self):
        self.create()
        profiles.toggle(self.P, "scepter", "plugins/IHarbHD-DebugToolkit", False)
        self.assertEqual(self.verify(), (True, []))
        (self.prof() / (TOOLKIT + ".old")).write_bytes(b"MZ tampered")
        self.assertEqual(self.verify(), (False, ["file changed: " + TOOLKIT]))

    def test_verify_checks_sideloads(self):
        src = self.patch_file("Projects", "Patch", "Patch.dll")
        self.create(sideloads=[profiles.Sideload(src, DEST, None)])
        self.assertEqual(self.verify(), (True, []))
        src.write_bytes(b"MZ rebuilt patch")
        (self.bx() / DEST / "Patch.dll").write_bytes(b"MZ tampered patch")
        self.assertEqual(sorted(self.verify()[1]), sorted(["sideload source changed: " + DEST + "/Patch.dll",
                                                           "sideload changed: " + DEST + "/Patch.dll"]))

    def test_the_problems_keep_their_order_and_wording(self):
        """Every kind of problem in one profile. A refusal quotes the first few, so their order counts."""
        patch = self.patch_file("Projects", "Patch", "Patch.dll")
        mod = self.patch_file("Projects", "Mod", "Mod.dll")
        self.mirror(sideloads=[profiles.Sideload(patch, DEST, None),
                               profiles.Sideload(mod, "plugins/Mentalize-Mod", None)])
        profiles.toggle(self.P, "everything", "plugins/Fake-StartInBazaar", False)
        prof, bx = self.prof("everything"), self.bx("everything")
        (bx / "core" / "BepInEx.dll").write_bytes(b"MZ tampered")
        (prof / SCEPTER).unlink()
        (bx / "plugins" / "Fake-StartInBazaar" / "StartInBazaar.dll.old").write_bytes(b"MZ tampered")
        (bx / "plugins" / "Some-Mod" / "SomeMod.dll").write_bytes(b"MZ tampered")
        (bx / "patchers" / "RunPilot" / "RunPilot.Guard.dll").unlink()
        (bx / "plugins" / "RunPilot" / "RunPilot.Core.dll").write_bytes(b"MZ tampered")
        fixtures.put(self.build / "RunPilot.dll", b"MZ newer plugin")
        (bx / DEST / "Patch.dll").unlink()
        patch.write_bytes(b"MZ rebuilt patch")
        (bx / "plugins" / "Mentalize-Mod" / "Mod.dll").write_bytes(b"MZ tampered")
        mod.unlink()
        fixtures.put(bx / "patchers" / "Extra" / "BepInEx_GUI.exe", b"MZ gui")
        (bx / "config" / "BepInEx.cfg").unlink()
        (bx / "config" / "BepInEx.GUI.cfg").write_bytes(fixtures.GUI_CFG)

        def change(entries):
            by_name = {e["name"]: e for e in entries}
            by_name["RiskofThunder-R2API_Core"]["versionNumber"]["patch"] = 6
            by_name["IHarbHD-DebugToolkit"]["enabled"] = False
            entries[:] = [e for e in entries if e["name"] != "Other-CoreLib"]
            entries.append(fixtures.mods_entry("Owner-New", "1.0.0"))
        edit_mods(self.src, change)
        (self.src / R2API).write_bytes(b"MZ newer")                     # its package's version change covers it
        (self.src / "winhttp.dll").write_bytes(b"MZ other doorstop")
        (self.src / "BepInEx" / "plugins" / "Some-Mod" / "SomeMod.dll").unlink()
        (self.src / "BepInEx" / "patchers" / "Mentalize-SomePatch" / "SomePatch.dll").write_bytes(b"MZ newer")
        self.assertEqual(self.verify("everything"), (False, [
            "file changed: BepInEx/core/BepInEx.dll",
            "file missing: " + SCEPTER,
            "file changed: BepInEx/plugins/Fake-StartInBazaar/StartInBazaar.dll",
            "file changed: BepInEx/plugins/Some-Mod/SomeMod.dll",
            "file missing: BepInEx/patchers/RunPilot/RunPilot.Guard.dll",
            "file changed: BepInEx/plugins/RunPilot/RunPilot.Core.dll",
            "RunPilot build changed; run rp profile refresh everything",
            "sideload missing: " + DEST + "/Patch.dll",
            "sideload source changed: " + DEST + "/Patch.dll",
            "sideload changed: plugins/Mentalize-Mod/Mod.dll",
            "sideload source changed: plugins/Mentalize-Mod/Mod.dll",
            "bepinex_gui.exe is in the profile",
            "lab config changed: BepInEx.cfg is missing",
            "lab config changed: BepInEx.GUI.cfg [Settings] Enable BepInEx GUI",
            "source profile changed: RiskofThunder-R2API_Core 5.1.5 " + ARROW + " 5.1.6",
            "source profile changed: IHarbHD-DebugToolkit 3.15.0 " + ARROW + " (disabled)",
            "source profile changed: Other-CoreLib 1.0.0 " + ARROW + " (removed)",
            "source profile changed: Owner-New (none) " + ARROW + " 1.0.0",
            "source profile changed: winhttp.dll",
            "source profile changed: BepInEx/plugins/Some-Mod/SomeMod.dll (removed)",
            "source profile changed: BepInEx/patchers/Mentalize-SomePatch/SomePatch.dll"]))

    def test_every_file_is_hashed_once_with_eight_at_a_time(self):
        patch = self.patch_file("Projects", "Patch", "Patch.dll")
        marker = self.create(sideloads=[profiles.Sideload(patch, DEST, None)])
        real, hashed = profiles._sha_or_none, []
        together = threading.Barrier(8, timeout=20)                 # the first 8 files have to be read side by side

        def sha_or_none(path):
            hashed.append(Path(path))
            if len(hashed) <= 8:
                together.wait()
            return real(path)
        with mock.patch.object(profiles, "_sha_or_none", sha_or_none):
            self.assertEqual(self.verify(), (True, []))
        rels = [*marker["files"]]
        expected = [self.prof() / rel for rel in rels] + [self.src / rel for rel in rels]
        expected += [self.bx() / root / "RunPilot" / name for _, root, name in profiles.BUILD_FILES]
        expected += [self.bx() / DEST / "Patch.dll", patch]
        self.assertEqual(sorted(hashed), sorted(expected))

    def test_hash_files_gives_the_digest_of_each_path(self):
        fixtures.put(self.root / "a.bin", b"a")
        fixtures.put(self.root / "b.bin", b"b")
        a, b, gone = self.root / "a.bin", self.root / "b.bin", self.root / "gone.bin"
        self.assertEqual(profiles.hash_files([b, a, gone, a]), {b: sha(b"b"), a: sha(b"a"), gone: None})
        self.assertEqual(profiles.hash_files([]), {})

    def test_verify_needs_a_profile(self):
        with self.assertRaises(profiles.ProfileError):
            self.verify("nothing")


class ReadAheadTests(ProfilesTestCase):
    """read_ahead reads what a cold boot waits for, on the side. It decides nothing and holds nothing up."""

    def setUp(self):
        super().setUp()
        self.create()
        self.hooks = self.bx() / "plugins" / "MMHOOK" / "MMHOOK_RoR2.dll"
        fixtures.put(self.hooks, b"MZ generated hooks")
        for i in range(12):                                         # more files than threads
            fixtures.put(self.P.managed_dir / ("Lib%d.dll" % i), b"MZ managed")
        fixtures.put(self.P.managed_dir / "notes.txt", b"not a DLL")

    def test_it_reads_the_games_dlls_and_the_generated_hooks(self):
        wanted = {self.hooks} | set(self.P.managed_dir.glob("*.dll"))
        read, all_read = [], threading.Event()

        def read_through(path, stop):
            read.append(path)
            if len(read) == len(wanted):
                all_read.set()
        with mock.patch.object(profiles, "_read_through", read_through), profiles.read_ahead(self.P, "scepter"):
            self.assertTrue(all_read.wait(20), read)
        self.assertEqual(len(read), len(wanted))
        self.assertEqual(set(read), wanted)
        with mock.patch.object(profiles, "_read_through", read_through), profiles.read_ahead(self.P, None):
            pass
        self.assertEqual(len(read), len(wanted), "no profile, no boot: nothing to read")

    def test_the_check_never_waits_for_it(self):
        with mock.patch.object(profiles, "_read_through", lambda path, stop: stop.wait(60)):   # every thread is stuck
            before = time.monotonic()
            with profiles.read_ahead(self.P, "scepter"):
                self.assertEqual(self.verify(), (True, []))
            self.assertLess(time.monotonic() - before, 30)

    def test_leaving_ends_the_reads_and_closes_the_files(self):
        test, files, reading = self, [], threading.Event()

        class Endless:
            def __init__(self, path, *args, **kw):
                self.path, self.closed, self.end = path, False, time.monotonic() + 30
                files.append(self)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.closed = True

            def read(self, n):
                reading.set()
                test.assertLess(time.monotonic(), self.end)
                return b"x"
        with mock.patch.object(profiles, "open", Endless, create=True):
            before = time.monotonic()
            with profiles.read_ahead(self.P, "scepter"):
                self.assertTrue(reading.wait(20))
            self.assertLess(time.monotonic() - before, 25)
        self.assertEqual([f.path for f in files if not f.closed], [])
        self.assertLess(len(files), 13, "the files still waiting for a thread are left alone")

    def test_the_real_files_are_free_again(self):
        with profiles.read_ahead(self.P, "scepter"):
            pass
        os.rename(self.hooks, self.hooks.with_name("moved.dll"))    # refused while anything has the file open

    def test_its_errors_are_ignored(self):
        def refused(*args, **kw):
            raise PermissionError(13, "Permission denied")
        with mock.patch.object(profiles, "open", refused, create=True), profiles.read_ahead(self.P, "scepter"):
            pass
        for broken in (RuntimeError("can't start new thread"), OSError("no such folder")):
            with mock.patch.object(profiles, "_boot_files", mock.Mock(side_effect=broken)), \
                    profiles.read_ahead(self.P, "scepter"):
                self.assertEqual(self.verify(), (True, []))
        with mock.patch.object(profiles, "_read_through", mock.Mock(side_effect=ValueError("broken"))), \
                profiles.read_ahead(self.P, "scepter"):
            pass
        with self.assertRaisesRegex(KeyError, "from inside"), profiles.read_ahead(self.P, "scepter"):
            raise KeyError("from inside")                          # what it wraps still fails as itself


class LabConfigTests(ProfilesTestCase):
    def test_lab_config_applied(self):
        self.create()
        self.assertEqual((self.bx() / "config" / "BepInEx.cfg").read_bytes(), EXPECTED_CFG)
        self.assertEqual((self.bx() / "config" / "BepInEx.GUI.cfg").read_bytes(), EXPECTED_GUI_CFG)

    def test_lab_config_adds_missing_keys_and_sections(self):
        prof = self.root / "loose-profile"
        cfg = prof / "BepInEx" / "config" / "BepInEx.cfg"
        fixtures.put(cfg, b"\xef\xbb\xbf[Logging.Disk]\nEnabled = false\n\n[Other]\nKey = 1\n")
        profiles.apply_lab_config(prof, self.P)
        expected = (b"\xef\xbb\xbf[Logging.Disk]\nEnabled = true\nWriteUnityLog = true\nLogLevels = All\n"
                    b"AppendLog = false\n\n[Other]\nKey = 1\n"
                    b"\n[Logging.Console]\nEnabled = false\n\n[Logging]\nUnityLogListening = true\n")
        self.assertEqual(cfg.read_bytes(), expected)
        profiles.apply_lab_config(prof, self.P)
        self.assertEqual(cfg.read_bytes(), expected)                       # a second pass changes nothing
        self.assertFalse((prof / "BepInEx" / "config" / "BepInEx.GUI.cfg").exists())
        cfg.unlink()
        profiles.apply_lab_config(prof, self.P)
        self.assertEqual(cfg.read_bytes(), b"[Logging.Console]\r\nEnabled = false\r\n\r\n[Logging]\r\n"
                                           b"UnityLogListening = true\r\n\r\n[Logging.Disk]\r\nEnabled = true\r\n"
                                           b"WriteUnityLog = true\r\n"
                                           b"LogLevels = All\r\nAppendLog = false\r\n")

    def test_lab_config_refuses_protected_folders(self):
        cfg = self.src / "BepInEx" / "config" / "BepInEx.cfg"
        before = cfg.read_bytes()
        with self.assertRaises(config.UnsafePathError):
            profiles.apply_lab_config(self.src, self.P)
        self.assertEqual(cfg.read_bytes(), before)


class ListTests(ProfilesTestCase):
    def test_list_shows_profiles_and_skips_temp_folders(self):
        self.create()
        self.mirror()
        (self.lab_profiles / "stray").mkdir()
        (self.lab_profiles / ".scepter.0a1b2c3d.new").mkdir()
        listed = profiles.list(self.P)
        self.assertEqual([p["name"] for p in listed], ["everything", "scepter", "stray"])
        self.assertEqual((listed[0]["kind"], listed[1]["kind"]), ("mirror", "minimal"))
        self.assertEqual(listed[1]["packages"], {n: VERSIONS[n] for n in CLOSURE})
        self.assertIn("error", listed[2])


class TakeTests(ProfilesTestCase):
    """A mirror of one mod-manager profile with some of its packages taken from a second one."""

    def setUp(self):
        super().setUp()
        self.next = fixtures.make_updates_profile(self.P, {SCEPTER_MOD: "1.1.39", R2API_MOD: "5.1.6"})

    def taken(self, *names, **kw):
        return self.mirror("gate", take={"from": "Updates", "packages": [*names]}, **kw)

    def test_only_the_named_package_comes_from_the_other_profile(self):
        marker = self.taken(SCEPTER_MOD)
        rel = Path("plugins", SCEPTER_MOD, "AncientScepter.dll")
        self.assertEqual((self.bx("gate") / rel).read_bytes(), (self.next / "BepInEx" / rel).read_bytes())
        self.assertNotEqual((self.bx("gate") / rel).read_bytes(), (self.src / "BepInEx" / rel).read_bytes())
        self.assertEqual((self.prof("gate") / R2API).read_bytes(), (self.src / R2API).read_bytes())
        self.assertEqual(marker["packages"], dict({n: v for n, v in VERSIONS.items() if n not in (
            "RiskofThunder-BepInEx_GUI", "Fake-Disabled")}, **{SCEPTER_MOD: "1.1.39"}))
        self.assertEqual(marker["take"], {"from": "Updates", "packages": {SCEPTER_MOD: "1.1.39"}})
        self.assertIn("Mentalize-SomePatch", marker["unlisted"])
        self.assertEqual(profiles.read_mods(self.prof("gate"))[2:4], [
            profiles.Mod(R2API_MOD, "5.1.5", True, MODS[3].deps),
            profiles.Mod(SCEPTER_MOD, "1.1.39", True, MODS[4].deps)])
        self.assertEqual(self.verify("gate"), (True, []))

    def test_a_plain_mirror_says_nothing_about_taking(self):
        self.assertNotIn("take", self.mirror())

    def test_settings_and_bepinex_stay_the_main_profiles(self):
        for root in (("core", "BepInEx.dll"), ("config", "other.cfg"), ("config", SCEPTER_MOD, "own.json")):
            fixtures.put(self.next.joinpath("BepInEx", *root), b"of the other profile")
        self.taken(SCEPTER_MOD)
        self.assertEqual((self.bx("gate") / "core" / "BepInEx.dll").read_bytes(), b"MZ core BepInEx")
        self.assertEqual(sorted(p.name for p in (self.bx("gate") / "config").iterdir()),
                         sorted(p.name for p in (self.src / "BepInEx" / "config").iterdir()))

    def test_a_package_the_main_profile_does_not_have_comes_along(self):
        """An update can need a package that nobody had before. A folder of that name that the main profile holds
        without listing it stays behind, or the two would be mixed."""
        fixtures.add_package(self.next, "Owner-New", "2.0.0")
        fixtures.put(self.next / "BepInEx" / "plugins" / "Owner-New" / "New.dll", b"MZ new")
        fixtures.put(self.src / "BepInEx" / "plugins" / "Owner-New" / "Local.dll", b"MZ a local build")
        marker = self.taken("Owner-New")
        self.assertEqual(os.listdir(self.bx("gate") / "plugins" / "Owner-New"), ["New.dll"])
        self.assertEqual((marker["packages"]["Owner-New"], "Owner-New" in marker["unlisted"]), ("2.0.0", False))
        self.assertEqual(self.verify("gate"), (True, []))

    def test_a_package_the_main_profile_has_off_comes_along_on(self):
        edit_mods(self.src, lambda mods: mods[4].update(enabled=False))
        self.assertEqual(self.taken(SCEPTER_MOD)["packages"][SCEPTER_MOD], "1.1.39")

    def test_a_taken_package_is_held_against_the_profile_it_came_from(self):
        self.taken(SCEPTER_MOD)
        fixtures.set_version(self.src, SCEPTER_MOD, "1.1.40")          # the main profile's own copy isn't in there
        fixtures.put(self.src / SCEPTER, b"MZ patched in place")
        self.assertEqual(self.verify("gate"), (True, []))
        fixtures.put(self.next / SCEPTER, b"MZ patched in place")
        self.assertEqual(self.verify("gate")[1], ["source profile changed: " + SCEPTER])
        fixtures.set_version(self.next, SCEPTER_MOD, "1.1.41")
        self.assertEqual(self.verify("gate")[1],
                         ["source profile changed: %s 1.1.39 %s 1.1.41" % (SCEPTER_MOD, ARROW)])

    def test_new_files_follow_the_profile_that_supplies_the_package(self):
        self.taken(SCEPTER_MOD)
        extra = "BepInEx/plugins/%s/New.dll" % SCEPTER_MOD
        fixtures.put(self.src / extra, b"not taken")
        self.assertEqual(self.verify("gate"), (True, []))
        fixtures.put(self.next / extra, b"taken")
        self.assertEqual(self.verify("gate"), (False, ["source profile changed: %s (added)" % extra]))

    def test_without_the_profile_it_took_from_it_is_not_sound(self):
        self.taken(SCEPTER_MOD)
        self.next.rename(self.next.with_name("Elsewhere"))
        self.assertEqual(self.verify("gate"), (False, ["source profile missing: Updates"]))

    def test_what_cannot_be_taken_is_refused_before_anything_is_made(self):
        for take, kind, why in (
                ({"from": "Updates", "packages": ["No-Such"]}, "mirror", "not in Updates: No-Such"),
                ({"from": "Updates", "packages": ["Fake-Disabled"]}, "mirror", "disabled in Updates: Fake-Disabled"),
                ({"from": "Updates", "packages": ["bbepis-BepInExPack"]}, "mirror", "no folder of its own"),
                ({"from": "Updates", "packages": ["RiskofThunder-BepInEx_GUI"]}, "mirror", "left out of every lab"),
                ({"from": "Updates", "packages": []}, "mirror", "names no package"),
                ({"from": "default", "packages": [SCEPTER_MOD]}, "mirror", "another profile than the source"),
                ({"from": "Elsewhere", "packages": [SCEPTER_MOD]}, "mirror", "no mod-manager profile named"),
                ({"from": "Updates", "packages": [SCEPTER_MOD]}, "minimal", "only a mirror")):
            with self.subTest(why), self.assertRaisesRegex(profiles.ProfileError, why):
                self.create("gate", kind, [SCEPTER_MOD] if kind == "minimal" else (), take=take)
        self.assert_no_profiles()

    def test_own_folder(self):
        for name, own in ((SCEPTER_MOD, True), ("Other-CoreLib", True), ("RiskofThunder-HookGenPatcher", True),
                          ("bbepis-BepInExPack", False), ("No-Such", False)):
            with self.subTest(name):
                self.assertIs(profiles.own_folder(self.src, name), own)


if __name__ == "__main__":
    unittest.main()
