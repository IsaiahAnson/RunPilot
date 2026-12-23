"""Getting the lab ready for a scenario, and what a result set says about the build it tested. The games here are
test_scenario's fakes; the profiles are real ones, built from a fake mod-manager profile and a fake checkout."""

import dataclasses
import hashlib
import io
import os
import shlex
import unittest
from unittest import mock

from runpilot import cli, drafts, fsutil, jsonio, lab, launcher, procs, profiles, ready, scenario
from tests import fake_host, fixtures
from tests.test_profiles import edit_mods, in_use
from tests.test_scenario import ONE_PHASE, ScenarioTestCase

# ScenarioTestCase puts fakes in these places.
REAL = [(profiles, fn, getattr(profiles, fn)) for fn in ("create", "verify", "toggle", "list")]
REAL += [(ready, fn, getattr(ready, fn)) for fn in ("make", "tested")]

ONE, TWO = b"MZ the patch, build one", b"MZ the patch, build two"
PLACE = "patchers/Mentalize-Patch"
TOOLKIT, SCEPTER = "IHarbHD-DebugToolkit", "amogus_lovers-StandaloneAncientScepter"
SIDELOAD = '{from: "%USERPROFILE%/Projects/Patch/Patch.dll", to: patchers/Mentalize-Patch}'
SCENARIO = """
name: demo
issue: Owner/Repo#3
profile:
  name: demo
  kind: minimal
  source: Default
  packages: [IHarbHD-DebugToolkit]
  sideload: [SIDELOAD]
variants:
  patch-off: {toggle: {patchers/Mentalize-Patch: off}}
  patch-on:  {toggle: {patchers/Mentalize-Patch: on}}
run: {survivor: CommandoBody, seed: 4242, stage: golemplains}
steps:
  - tap: jump
checks:
  all:
    - saves_unchanged: {}
""".replace("SIDELOAD", SIDELOAD)
PLAIN = "".join(line for line in SCENARIO.splitlines(True) if "variants:" not in line and "toggle:" not in line)


# A plugin's settings as BepInEx writes them at every boot. Forgotten is one this build no longer has.
CFG = """## Settings file was created by plugin Patch v1.2.0
## Plugin GUID: com.Mentalize.Patch

[Horn]

## How the horn is played.
# Setting type: HornMode
# Default value: Hold
# Acceptable values: Hold, Free
Mode = Free

## Seconds. An older build had
## # Default value: 9
# Setting type: Single
# Default value: 1.5
# Acceptable value range: From 0 to 10
Length = 2

# Setting type: Boolean
# Default value: true
Loud = true

[Other]

# Setting type: String
# Default value:\x20
Names = a | b

Forgotten = 60

""".replace("\n", "\r\n")


def md5(data):
    return hashlib.md5(data).hexdigest()


def sha(data):
    return hashlib.sha256(data).hexdigest()


RUNPILOT = {name: sha(data) for name, data in fixtures.BUILD_FILES.items()}


def pinned(data):
    """SCENARIO with its sideload pinned to these bytes."""
    return SCENARIO.replace(SIDELOAD, SIDELOAD.replace("}", ", md5: %s}" % md5(data)))


class ExistingProfileTests(ScenarioTestCase):
    def test_the_launch_alone_checks_an_existing_profile(self):
        """preflight verifies it after the toggles, which is the state that boots. The check before them read every
        file once more."""
        self.existing = ["demo"]
        with mock.patch.object(profiles, "verify", mock.Mock(side_effect=AssertionError("the launch does that"))):
            rs = scenario.run(self.P, self.load(ONE_PHASE))
        self.assertEqual([v["error"] for v in rs["variants"]], [None, None])
        self.assertEqual(len(self.launches), 2)


class ReadyTestCase(ScenarioTestCase):
    def setUp(self):
        super().setUp()
        self.setup_game = lambda game, variant: game.push_log({"text": "applied", "source": "Patch", "startup": True})
        self.did, self.said, self.members_fail = [], [], None        # did: what happened, in order
        for target, fn, real in REAL:
            self.patch(target, fn, real)
        for fn in ("create", "refresh_runpilot"):
            self.patch(profiles, fn, self.noted(fn))
        self.patch(procs, "run_ps", self.fake_run_ps)
        self.src = fixtures.make_fake_default(self.P)
        self.checkout = self.tmp / "checkout"
        self.P = dataclasses.replace(self.P, repo_root=self.checkout)
        for name, data in fixtures.BUILD_FILES.items():
            fixtures.put(self.checkout / "plugin" / "out" / name, data)
        fixtures.put(self.checkout / "plugin" / "RunPilot" / "GameMembers.cs", b"the rows")
        fake_host.set_manifest(self.P)
        self.P.lab_root.mkdir(exist_ok=True)
        launcher.record_members_checked(self.P, fake_host.BUILD_ID)
        self.source(ONE)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def noted(self, fn):
        real = getattr(profiles, fn)

        def call(*args, **kw):
            if not kw.get("check_only"):                             # which does nothing
                self.did.append(fn)
            return real(*args, **kw)
        return call

    def fake_run_ps(self, script, timeout=60):
        self.did.append("members")
        self.assertIn("run_tests.ps1", script)
        if self.members_fail:
            raise procs.ProcError(self.members_fail)
        return ""

    def fake_launch(self, paths, profile, **kw):
        handle = super().fake_launch(paths, profile, **kw)
        self.did.append("launch " + self.launches[-1]["variant"])
        return handle

    def source(self, data, folder="Patch"):
        """Puts a build of the patch where the scenario takes it from."""
        path = self.tmp / "home" / "Projects" / folder / "Patch.dll"
        fixtures.put(path, data)
        return path

    def load(self, text=SCENARIO):
        with mock.patch.dict("os.environ", {"USERPROFILE": str(self.tmp / "home")}):
            return super().load(text)

    def make(self, text=SCENARIO, **kw):
        del self.did[:], self.said[:]
        return ready.make(self.P, self.load(text), self.said.append, **kw)

    def run_set(self, text=SCENARIO, **kw):
        del self.did[:], self.said[:]
        return scenario.run(self.P, self.load(text), say=self.said.append, **kw)

    def refusal(self, text=SCENARIO, **kw):
        """What make says when it refuses. It must have changed nothing and launched nothing."""
        before = self.state()
        with self.assertRaises(profiles.ProfileError) as cm:
            self.make(text, **kw)
        self.assertEqual(self.state(), before)
        self.assertEqual([d for d in self.did if d != "members"], [])
        return str(cm.exception)

    def state(self):
        return fixtures.tree_state(self.P.lab_root)

    def prof(self):
        return self.P.lab_root / "profiles" / "demo"

    def marker(self):
        return jsonio.read(self.prof() / profiles.MARKER)

    def update(self, name, version):
        """Has the mod manager put another version of a mod into the source profile."""
        fixtures.set_version(self.src, name, version)

    def held(self):
        """The patch the profile holds, on or off."""
        for name in ("Patch.dll", "Patch.dll.old"):
            path = self.prof() / "BepInEx" / PLACE / name
            if path.is_file():
                return path.read_bytes()
        return None


class TakeTests(ReadyTestCase):
    """A mirror that takes some of its packages from a second mod-manager profile."""

    def setUp(self):
        super().setUp()
        self.next = fixtures.make_updates_profile(self.P, {SCEPTER: "1.1.39", TOOLKIT: "3.16.0"})

    def text(self, *packages, take=None):
        take = take or "{from: Updates, packages: [%s]}" % ", ".join(packages)
        return (PLAIN.replace("kind: minimal", "kind: mirror").replace("  packages: [%s]\n" % TOOLKIT, "")
                .replace("  source: Default\n", "  source: Default\n  take: %s\n" % take))

    def test_a_profile_with_other_taken_packages_is_rebuilt(self):
        self.make(self.text(SCEPTER))
        self.assertEqual(self.marker()["take"]["packages"], {SCEPTER: "1.1.39"})
        self.assertEqual(self.make(self.text(SCEPTER, TOOLKIT)), [
            "the profile held no %s from Updates; rebuilt it with %s from Updates as the scenario asks"
            % (TOOLKIT, TOOLKIT)])
        self.assertEqual(self.did, ["create"])
        self.assertEqual(self.marker()["take"]["packages"], {SCEPTER: "1.1.39", TOOLKIT: "3.16.0"})

    def test_a_profile_that_should_take_nothing_is_rebuilt(self):
        self.make(self.text(SCEPTER))
        plain = self.text(SCEPTER).replace("  take: {from: Updates, packages: [%s]}\n" % SCEPTER, "")
        self.assertEqual(self.make(plain), ["the profile held %s from Updates; rebuilt it with no %s from Updates as "
                                            "the scenario asks" % (SCEPTER, SCEPTER)])
        self.assertEqual((self.marker().get("take"), self.marker()["packages"][SCEPTER]), (None, "1.1.38"))

    def test_the_same_take_is_left_alone(self):
        self.make(self.text(SCEPTER, TOOLKIT))
        self.assertEqual(self.make(self.text(TOOLKIT, SCEPTER)), [])
        self.assertEqual(self.did, [])

    def test_take_needs_from_and_packages(self):
        for take in ("{from: Updates}", "{packages: [%s]}" % SCEPTER, "{from: Updates, packages: []}",
                     "{from: Updates, packages: %s}" % SCEPTER, "{from: Updates, packages: [1]}", "Updates",
                     "{from: Updates, packages: [%s], to: x}" % SCEPTER):
            with self.subTest(take), self.assertRaisesRegex(scenario.ScenarioError, r"profile\.take"):
                self.load(self.text(take=take))
        self.assertEqual(self.load(self.text(SCEPTER)).profile["take"], {"from": "Updates", "packages": [SCEPTER]})
        self.assertNotIn("take", self.load(PLAIN).profile)


class MakeTests(ReadyTestCase):
    def test_a_missing_profile_is_built(self):
        lines = self.make()
        self.assertEqual(lines, ["there was no profile demo; built it as the scenario asks"])
        self.assertEqual(self.said, lines)
        self.assertEqual(self.did, ["create"])
        self.assertEqual((self.held(), self.marker()["requested"]), (ONE, [TOOLKIT]))
        self.assertEqual(profiles.verify(self.P, "demo"), (True, []))

    def test_a_profile_that_is_as_asked_is_left_alone(self):
        self.make(pinned(ONE))
        before = self.state()
        for text in (pinned(ONE), SCENARIO, pinned(ONE).replace(md5(ONE), md5(ONE).upper()),
                     SCENARIO.replace("to: patchers/Mentalize-Patch", "to: Patchers/mentalize-patch"),
                     SCENARIO.replace(TOOLKIT, TOOLKIT.lower()), SCENARIO.replace("source: Default", "source: default")):
            self.assertEqual(self.make(text), [], text)
            self.assertEqual((self.did, self.said), ([], []), text)
        self.assertEqual(self.state(), before)

    def test_a_profile_that_is_not_as_asked_is_rebuilt(self):
        other = self.P.tmm_profiles / "Testing"
        __import__("shutil").copytree(self.src, other)
        extra = self.source(TWO, "Looks")
        looks = SIDELOAD.replace("Projects/Patch", "Projects/Looks").replace(PLACE, "plugins/Looks")
        a, b = md5(ONE)[:8], md5(TWO)[:8]
        for text, held, asked in (
                (SCENARIO.replace("source: Default", "source: Testing"), "a minimal copy of Default",
                 "a minimal copy of Testing"),
                (SCENARIO.replace("kind: minimal", "kind: mirror").replace(TOOLKIT, ""), "a minimal copy of Default",
                 "a mirror of Default"),
                (SCENARIO.replace(TOOLKIT, TOOLKIT + ", " + SCEPTER), "no " + SCEPTER, SCEPTER),
                (SCENARIO.replace(TOOLKIT, SCEPTER), "%s and no %s" % (TOOLKIT, SCEPTER),
                 "%s and no %s" % (SCEPTER, TOOLKIT)),
                (SCENARIO.replace("[%s]" % SIDELOAD, "[]"), "%s/Patch.dll %s" % (PLACE, a), "no %s/Patch.dll" % PLACE),
                (SCENARIO.replace(SIDELOAD, SIDELOAD + ", " + looks), "no plugins/Looks/Patch.dll",
                 "plugins/Looks/Patch.dll %s" % b)):
            with self.subTest(asked=asked):
                profiles.create(self.P, "demo", "minimal", "Default", [TOOLKIT], replace=True,
                                sideloads=[profiles.Sideload(self.source(ONE), PLACE, None)])
                line = "the profile held %s; rebuilt it with %s as the scenario asks" % (held, asked)
                self.assertEqual(self.make(text), [line])
                self.assertEqual((self.did, self.said), (["create"], [line]))
                self.assertEqual(self.make(text), [], "now it is as asked")
        self.assertEqual(extra.read_bytes(), TWO)

    def test_without_a_pin_the_file_as_it_is_now_is_asked_for(self):
        self.make()
        for given, data in ((", md5: auto}", TWO), (", md5: AUTO}", ONE), (", md5: }", TWO), ("}", ONE)):
            self.source(data)
            text = SCENARIO.replace(SIDELOAD, SIDELOAD.replace("}", given))
            other = ONE if data is TWO else TWO
            self.assertEqual(self.make(text), ["the profile held Patch.dll %s; rebuilt it with %s as the scenario asks"
                                               % (md5(other)[:8], md5(data)[:8])], given)
            self.assertEqual(self.held(), data)
            self.assertEqual(self.make(text), [])

    def test_a_pin_its_file_no_longer_holds_is_refused(self):
        self.make(pinned(ONE))
        self.source(TWO)
        self.assertEqual(self.make(pinned(ONE)), [], "the profile holds the pinned build; the launch checks its source")
        self.source(b"MZ the patch, build three")
        with self.assertRaisesRegex(profiles.ProfileError, "Patch.dll has md5 .*, not " + md5(TWO)):
            self.make(pinned(TWO))
        self.assertEqual((self.held(), self.did), (ONE, ["create"]), "a create that fails leaves the old profile")

    def test_a_build_that_would_have_to_stay_off_is_refused(self):
        """The rebuild used to say it had put the new patch in, and the set passed without it."""
        self.make()
        fixtures.make_plugin_dll(self.source(b""), None, persist=True)
        with self.assertRaisesRegex(profiles.ProfileError, "Mentalize-Patch may write outside the profile"):
            self.run_set(PLAIN)
        self.assertEqual((self.held(), self.did, self.said), (ONE, ["create"], []), "the old profile is still there")

    def test_a_build_names_the_mods_that_it_turns_off(self):
        """The file doesn't list this one, but a mod that it lists needs it, and wouldn't load either."""
        fixtures.add_package(self.src, "aaa-Saver", "1.0.0")
        fixtures.make_plugin_dll(self.src / "BepInEx" / "plugins" / "aaa-Saver" / "Mod.dll", "aaa.saver", persist=True)
        fixtures.add_package(self.src, "Owner-Needy", "1.0.0", deps=["aaa-Saver-1.0.0"])
        fixtures.put(self.src / "BepInEx" / "plugins" / "Owner-Needy" / "Needy.dll", b"MZ needy")
        text, off = SCENARIO.replace(TOOLKIT, "Owner-Needy"), " may write outside the profile, so it is off now"
        self.assertEqual(self.make(text), ["there was no profile demo; built it as the scenario asks",
                                           "plugins/aaa-Saver" + off])
        self.source(TWO)
        self.assertEqual(len(self.make(text)), 1, "it was off before")
        profiles.toggle(self.P, "demo", "plugins/aaa-Saver", True)
        self.source(ONE)
        self.assertEqual(self.make(text)[1:], ["plugins/aaa-Saver" + off], "somebody had turned it on")
        patcher = self.src / "BepInEx" / "patchers" / "aaa-Saver" / "Early.dll"
        fixtures.make_plugin_dll(patcher, None, persist=True)
        self.source(TWO)
        self.assertEqual(self.make(text)[2:], ["patchers/aaa-Saver" + off])
        mirror = text.replace("kind: minimal", "kind: mirror").replace("Owner-Needy", "").replace("demo", "all")
        self.assertEqual(self.make(mirror)[1:], ["plugins/aaa-Saver and patchers/aaa-Saver may write outside the "
                                                 "profile, so they are off now"])

    def test_a_build_named_at_another_place_replaces_a_source_that_is_gone(self):
        """The same build can be named from a copy once its first place has been built over. The launch would refuse
        the profile for a source the scenario no longer names."""
        self.make(pinned(ONE))
        self.source(ONE, "Kept")
        moved = pinned(ONE).replace("Projects/Patch", "Projects/Kept")
        self.assertEqual(self.make(moved), [], "the first place still holds it")
        self.source(TWO)
        self.assertFalse(profiles.verify(self.P, "demo")[0])
        self.assertEqual(self.make(moved), ["the profile held Patch.dll %s from a file that has changed since; rebuilt "
                                            "it with the same from its new place as the scenario asks" % md5(ONE)[:8]])
        self.assertEqual(profiles.verify(self.P, "demo"), (True, []))

    def test_an_empty_package_list_is_not_compared(self):
        self.make()
        text = SCENARIO.replace("[%s]" % TOOLKIT, "[]")
        self.assertEqual(self.make(text), [])
        self.source(TWO)
        self.assertEqual(len(self.make(text)), 1, "a rebuild for another reason keeps the profile's own packages")
        self.assertEqual((self.held(), self.marker()["requested"]), (TWO, [TOOLKIT]))

    def test_the_rules_for_a_sideload_stay(self):
        fixtures.put(self.tmp / "home" / "Downloads" / "Patch.dll", ONE)
        self.assertIn("a sideload comes from", self.refusal(SCENARIO.replace("Projects/Patch", "Downloads")))
        self.assertIn("doesn't exist", self.refusal(SCENARIO.replace("Projects/Patch", "Projects/Nothing")))
        self.assertIn("goes into a package folder", self.refusal(SCENARIO.replace("to: " + PLACE, "to: core")))

    def test_a_new_runpilot_build_is_put_in(self):
        self.make()
        profiles.toggle(self.P, "demo", PLACE, False)
        made = self.marker()["created"]
        fixtures.put(self.checkout / "plugin" / "out" / "RunPilot.dll", b"MZ a new plugin")
        old, new = sha(fixtures.BUILD_FILES["RunPilot.dll"])[:8], sha(b"MZ a new plugin")[:8]
        line = "the profile held RunPilot.dll %s; refreshed it with %s from this checkout's build" % (old, new)
        self.assertEqual(self.make(), [line])
        self.assertEqual((self.did, self.said), (["refresh_runpilot"], [line]))
        self.assertEqual((self.marker()["created"], self.marker()["toggles"][PLACE]), (made, "off"), "not rebuilt")
        self.assertEqual(self.make(), [])

    def test_a_rebuild_takes_the_new_runpilot_build_along(self):
        self.make()
        fixtures.put(self.checkout / "plugin" / "out" / "RunPilot.dll", b"MZ a new plugin")
        self.source(TWO)
        old, new = sha(fixtures.BUILD_FILES["RunPilot.dll"])[:8], sha(b"MZ a new plugin")[:8]
        self.assertEqual(self.make()[1:], ["the profile held RunPilot.dll %s; refreshed it with %s from this "
                                           "checkout's build" % (old, new)])
        self.assertEqual(self.did, ["create"])
        self.assertEqual(self.marker()["runpilot"]["dll"], sha(b"MZ a new plugin"))

    def test_a_rebuild_names_what_it_took_in_from_the_source_profile(self):
        """It copies the mods as the mod manager has them now. Otherwise a set would credit the patch with what an
        update of another mod did."""
        self.make()
        self.update(TOOLKIT, "3.16.0")
        fixtures.put(self.src / "BepInEx" / "plugins" / TOOLKIT / "DebugToolkit.dll", b"MZ the new toolkit")
        self.assertEqual(self.make(), [], "an update alone is for the launch to refuse")
        self.assertIn("source profile changed: %s 3.15.0 \u2192 3.16.0" % TOOLKIT, profiles.verify(self.P, "demo")[1])
        self.source(TWO)
        rebuilt = "the profile held Patch.dll %s; rebuilt it with %s as the scenario asks"
        took = "the rebuild also took in what has changed in Default: "
        lines = [rebuilt % (md5(ONE)[:8], md5(TWO)[:8]), took + TOOLKIT + " 3.15.0 \u2192 3.16.0"]
        self.assertEqual(self.make(), lines)
        self.assertEqual(self.said, lines)
        self.assertEqual(self.marker()["packages"], {TOOLKIT: "3.16.0"})

        fixtures.put(self.src / "BepInEx" / "plugins" / TOOLKIT / "DebugToolkit.dll", b"MZ patched in place")
        fixtures.put(self.src / "winhttp.dll", b"MZ another doorstop")
        self.source(ONE)
        self.assertEqual(self.make(), [rebuilt % (md5(TWO)[:8], md5(ONE)[:8]),
                                       took + "BepInEx's own files, %s (the same version, other files)" % TOOLKIT])

    def test_a_rebuilt_mirror_names_the_mods_that_came_and_went(self):
        text = SCENARIO.replace("kind: minimal", "kind: mirror").replace(TOOLKIT, "")
        self.make(text)
        edit_mods(self.src, lambda mods: mods.remove(next(m for m in mods if m["name"] == "Fake-StartInBazaar")))
        __import__("shutil").rmtree(self.src / "BepInEx" / "plugins" / "Fake-StartInBazaar")
        fixtures.add_package(self.src, "Owner-New", "1.0.0")
        fixtures.put(self.src / "BepInEx" / "plugins" / "Owner-New" / "New.dll", b"MZ new")
        fixtures.put(self.src / "BepInEx" / "plugins" / "Mentalize-Mine" / "Mine.dll", b"MZ mine")
        fixtures.put(self.src / "BepInEx" / "patchers" / "Mentalize-SomePatch" / "SomePatch.dll", b"MZ another build")
        self.source(TWO)
        self.assertEqual(self.make(text)[1:], [
            "the rebuild also took in what has changed in Default: Fake-StartInBazaar 1.0.0 \u2192 (none), "
            "Owner-New (none) \u2192 1.0.0, Mentalize-Mine (none) \u2192 (local build), "
            "Mentalize-SomePatch (other files)"])

    def test_a_rebuild_leaves_out_what_the_scenario_asked_for_itself(self):
        """A mod that its list names now, what that one needs, and a side-loaded file in a mod's own folder."""
        self.make()
        self.update(TOOLKIT, "3.16.0")
        both = SCENARIO.replace(TOOLKIT, TOOLKIT + ", " + SCEPTER)
        self.assertEqual(self.make(both), [
            "the profile held no %s; rebuilt it with %s as the scenario asks" % (SCEPTER, SCEPTER),
            "the rebuild also took in what has changed in Default: %s 3.15.0 \u2192 3.16.0" % TOOLKIT])
        self.source(TWO, "Scepter").rename(self.tmp / "home" / "Projects" / "Scepter" / "AncientScepter.dll")
        own = '{from: "%%USERPROFILE%%/Projects/Scepter/AncientScepter.dll", to: plugins/%s}' % SCEPTER
        for text in (both.replace(SIDELOAD, SIDELOAD + ", " + own), both):
            self.assertEqual(len(self.make(text)), 1, text)

    def test_what_an_earlier_run_left_off_is_turned_on(self):
        """The off variant leaves the patch off when it is the only one to run or the last. A file that toggles nothing
        would then test a game without the patch."""
        self.run_set(variants=["patch-off"])
        self.assertEqual(self.refusal(PLAIN, prepare=False),
                         "the profile has %s turned off, which no variant asks for; rp scenario run without --as-is "
                         "turns it on" % PLACE)
        rs = self.run_set(PLAIN)
        line = "the profile had %s turned off, which no variant asks for; turned it on" % PLACE
        self.assertEqual((rs["prepared"], self.said[0], self.said.count(line)), ([line], line, 1))
        self.assertEqual((rs["sideload_md5"], rs["variants"][0]["build"]["sideloads"][0]["on"]), ([md5(ONE)], True))
        self.assertEqual(self.run_set(PLAIN)["prepared"], [])

    def test_mods_that_somebody_turned_off_are_turned_on(self):
        toolkit = "plugins/" + TOOLKIT
        fixtures.put(self.src / "BepInEx" / "plugins" / TOOLKIT / "Extra.dll", b"MZ more")
        self.make()
        for rel, on in ((toolkit, False), (toolkit + "/Extra.dll", True), (toolkit + "/Extra.dll", False)):
            profiles.toggle(self.P, "demo", rel, on)
        fixtures.put(self.checkout / "plugin" / "out" / "RunPilot.dll", b"MZ a new plugin")
        refreshed, turned = self.make()
        self.assertIn("refreshed it with", refreshed)
        self.assertEqual(turned, "the profile had %s and %s/Extra.dll turned off, which no variant asks for; turned "
                                 "them on" % (toolkit, toolkit))
        self.assertEqual((self.marker()["toggles"], self.make()), ({toolkit: "on"}, []))

    def test_a_dll_turned_off_inside_a_folder_that_the_variants_toggle(self):
        """Their own toggles wouldn't reach it: the folder counts as on."""
        dll = PLACE + "/Patch.dll"
        self.make()
        for left in ([(dll, False)], [(PLACE, False), (dll, True), (dll, False)]):
            with self.subTest(left=left):
                for rel, on in left:
                    profiles.toggle(self.P, "demo", rel, on)
                rs = self.run_set()
                self.assertEqual([v["error"] for v in rs["variants"]], [None, None])
                self.assertEqual([v["build"]["sideloads"][0]["on"] for v in rs["variants"]], [False, True])
                self.assertEqual(rs["prepared"], ["the profile had %s turned off, which no variant asks for; turned "
                                                  "it on" % dll])

    def test_a_mod_that_has_to_stay_off_stays_off(self):
        """What may write outside the profile is off from the start."""
        fixtures.add_package(self.src, "aaa-Saver", "1.0.0")
        fixtures.make_plugin_dll(self.src / "BepInEx" / "plugins" / "aaa-Saver" / "Mod.dll", "aaa.saver", persist=True)
        text = PLAIN.replace("kind: minimal", "kind: mirror").replace(TOOLKIT, "")
        self.make(text)
        self.assertEqual((self.marker()["toggles"], self.make(text)), ({"plugins/aaa-Saver": "off"}, []))
        profiles.toggle(self.P, "demo", "plugins/" + TOOLKIT, False)
        self.assertEqual(len(self.make(text)), 1)
        self.assertEqual(self.marker()["toggles"], {"plugins/aaa-Saver": "off", "plugins/" + TOOLKIT: "on"})
        for on in (True, False):                                 # somebody tried its DLL and turned it off again
            profiles.toggle(self.P, "demo", "plugins/aaa-Saver/Mod.dll", on)
        self.assertEqual(self.make(text), [])
        self.assertFalse(profiles.is_on(self.marker(), "plugins/aaa-Saver/Mod.dll"))

    def test_the_member_check_runs_when_it_is_due(self):
        self.make()
        fixtures.put(self.checkout / "plugin" / "RunPilot" / "GameMembers.cs", b"other rows")
        self.assertEqual(self.make(), ["ran the member check: members ok for build %s" % fake_host.BUILD_ID])
        self.assertEqual(self.did, ["members"])
        self.assertEqual(self.said, ["running the member check against this game build",
                                     "ran the member check: members ok for build %s" % fake_host.BUILD_ID])
        self.assertTrue(launcher.members_checked(self.P, fake_host.BUILD_ID))
        self.assertEqual(self.make(), [])
        fake_host.set_manifest(self.P, build="27000000", target="27000000")
        self.assertEqual(self.make(), ["ran the member check: members ok for build 27000000"])

    def test_a_missing_member_still_refuses(self):
        self.make()
        fake_host.set_manifest(self.P, build="27000000", target="27000000")
        self.members_fail = "line 1\nRoR2.Run.Update is missing\n2 of 61 rows failed"
        with self.assertRaisesRegex(profiles.ProfileError, "the member check failed for build 27000000"):
            self.run_set()
        self.assertEqual(self.did, ["members"], "nothing was launched")
        self.assertIn("RoR2.Run.Update is missing", self.said)
        self.assertFalse(launcher.members_checked(self.P, "27000000"))

    def test_a_member_check_counts_for_the_build_it_began_with(self):
        self.make()
        fake_host.set_manifest(self.P, build="27000000", target="27000000")

        def update_meanwhile(script, timeout=60):
            fake_host.set_manifest(self.P, build="28000000", target="28000000")
            return ""
        with mock.patch.object(procs, "run_ps", update_meanwhile):
            self.make()
        self.assertFalse(launcher.members_checked(self.P, "28000000"))

    def test_a_live_run_keeps_the_lab_as_it_is(self):
        self.make()
        self.source(TWO)
        fake_host.set_manifest(self.P, build="27000000", target="27000000")
        with lab.Lock(self.P, "20261213-101500-demo-patch-on"):
            self.assertIn("the lab is locked by run 20261213-101500-demo-patch-on", self.refusal())
            self.assertEqual(self.did, [], "nor does the member check run beside it")
            self.source(ONE)
            fake_host.set_manifest(self.P)
            self.assertEqual(self.make(), [], "with nothing to do it is the launch that refuses")

    def test_a_lab_that_a_held_run_has_is_refused_for_that_run(self):
        """Waiting doesn't free it: Mentalize has to decide (#247)."""
        run_id = "20261213-101500-demo-patch-on"
        self.make()
        self.source(TWO)
        with lab.Lock(self.P, run_id):
            (self.P.lab_root / "runs" / run_id).mkdir(parents=True)
            jsonio.write_atomic(self.P.lab_root / "runs" / run_id / "held.json", {"steamChanged": ["a"]})
            with self.assertRaises(launcher.HeldRun) as cm:
                self.make()
        self.assertIn(launcher.held_text(run_id), str(cm.exception))

    def test_the_lab_is_held_while_it_changes(self):
        """Nobody can start a game from a profile that is half way."""
        locks, real = [], profiles.create

        def create(*args, **kw):
            locks.append(lab.lock_info(self.P))
            return real(*args, **kw)
        with mock.patch.object(profiles, "create", create):
            self.make()
        self.assertTrue(locks[0]["alive"])
        self.assertRegex(locks[0]["runId"], r"^\d{8}-\d{6}-demo-prepare$")
        self.assertIsNone(lab.lock_info(self.P))
        self.source(TWO)
        with mock.patch.object(profiles, "create", mock.Mock(side_effect=profiles.ProfileError("the disk is full"))):
            self.assertEqual(self.refusal(), "the disk is full")
        self.assertIsNone(lab.lock_info(self.P))

    def test_without_a_lab_it_says_what_to_run(self):
        __import__("shutil").rmtree(self.P.lab_root)
        with self.assertRaisesRegex(profiles.ProfileError, "rp lab init"):
            self.make()

    def test_as_is_names_the_difference_and_the_command(self):
        self.assertEqual(self.refusal(prepare=False),
                         "there is no profile demo; rp scenario run without --as-is builds it")
        self.make()
        self.assertEqual(self.make(prepare=False), [])
        a, b = md5(ONE)[:8], md5(TWO)[:8]
        self.source(TWO)
        rebuild = ("the profile holds Patch.dll %s and the scenario asks for %s; rp scenario run without --as-is "
                   "rebuilds it" % (a, b))
        self.assertEqual(self.refusal(prepare=False), rebuild)
        fake_host.set_manifest(self.P, build="27000000", target="27000000")
        members = "the member check hasn't run for build 27000000; run rp doctor --members"
        self.assertEqual(self.refusal(prepare=False), rebuild + "; " + members)
        self.source(ONE)
        self.assertEqual(self.refusal(prepare=False), members)
        fake_host.set_manifest(self.P)
        fixtures.put(self.checkout / "plugin" / "out" / "RunPilot.dll", b"MZ a new plugin")
        old, new = sha(fixtures.BUILD_FILES["RunPilot.dll"])[:8], sha(b"MZ a new plugin")[:8]
        self.assertEqual(self.refusal(prepare=False), "the profile holds RunPilot.dll %s and this checkout's build has "
                                                      "%s; run rp profile refresh demo" % (old, new))
        self.assertEqual((self.did, self.said), ([], []))

    def test_as_is_promises_no_build_that_would_be_refused(self):
        asks = ((pinned(TWO), "sideload Patch.dll has md5 %s, not %s" % (md5(ONE), md5(TWO))),
                (SCENARIO.replace(TOOLKIT, "Fake-Disabled"), "disabled in the source profile: Fake-Disabled"),
                (SCENARIO.replace("source: Default", "source: Gone"), "no mod-manager profile named 'Gone'"))
        for text, why in asks:
            with self.subTest(why=why):
                self.assertEqual(self.refusal(text, prepare=False),
                                 "there is no profile demo; rp scenario run without --as-is can't build it: " + why)
        self.make()
        for text, why in asks:
            with self.subTest(why=why):
                said = self.refusal(text, prepare=False)
                self.assertTrue(said.startswith("the profile holds "), said)
                self.assertTrue(said.endswith("; rp scenario run without --as-is can't rebuild it: " + why), said)


class SetTests(ReadyTestCase):
    def test_a_stale_profile_is_rebuilt_before_the_first_launch_and_the_set_says_so(self):
        self.make(pinned(ONE))
        self.source(TWO)
        rs = self.run_set(pinned(TWO))
        self.assertEqual(self.did, ["create", "launch patch-off", "launch patch-on"])
        line = "the profile held Patch.dll %s; rebuilt it with %s as the scenario asks" % (md5(ONE)[:8], md5(TWO)[:8])
        self.assertEqual((rs["prepared"], self.said[0], self.said.count(line)), ([line], line, 1))
        self.assertEqual([v["error"] for v in rs["variants"]], [None, None])
        self.assertEqual(self.held(), TWO)
        self.assertEqual(jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json")["prepared"], [line])
        self.assertEqual(self.run_set(pinned(TWO))["prepared"], [])

    def test_nothing_is_prepared_between_two_variants(self):
        """Both variants of a set have to test one build, so what changes meanwhile waits for the next set."""
        stop = self.fake_stop

        def change_then_stop(paths, handle, **kw):
            self.source(TWO)
            fixtures.put(self.checkout / "plugin" / "out" / "RunPilot.dll", b"MZ a new plugin")
            fixtures.put(self.checkout / "plugin" / "RunPilot" / "GameMembers.cs", b"other rows")
            return stop(paths, handle, **kw)
        self.make()
        with mock.patch.object(launcher, "stop", change_then_stop):
            rs = self.run_set()
        self.assertEqual(self.did, ["launch patch-off", "launch patch-on"])
        self.assertEqual((rs["prepared"], self.held()), ([], ONE))
        self.run_set()
        self.assertEqual(self.did, ["create", "members", "launch patch-off", "launch patch-on"])

    def test_a_profile_that_changed_while_the_launch_waited_fails_the_variant(self):
        """That wait is for a free screen, for up to 15 minutes, and nothing holds the lab meanwhile. A second scenario
        run on the same profile can build it again with another patch, which also resets the toggles."""
        def another_run():
            self.source(TWO)
            ready.make(self.P, self.load(PLAIN))
        changed = "the profile isn't as this variant asks (did another run change it?): "
        other = "it holds Patch.dll %s and the scenario asks for %s" % (md5(TWO)[:8], md5(ONE)[:8])
        is_on = "%s/Patch.dll is on" % PLACE
        for text, off, on in ((SCENARIO, changed + is_on, None),
                              (pinned(ONE), changed + other + "; " + is_on, changed + other)):
            with self.subTest(off=off):
                self.source(ONE)
                waits = [another_run]

                def launch(*args, **kw):
                    if waits:
                        waits.pop()()
                        raise launcher.LaunchError("can't launch: %s" % launcher.BUSY_PROBLEM)
                    return self.fake_launch(*args, **kw)
                with mock.patch.object(launcher, "launch", launch), mock.patch.object(scenario, "BUSY_POLL_S", 0.01):
                    rs = self.run_set(text)
                self.assertEqual([v["error"] for v in rs["variants"]], [off, on])
                self.assertEqual((rs["verdicts"]["patch-off"], rs["comparable"]), ("FAIL", None))
                self.assertEqual(rs["variants"][0]["phases"]["main"]["status"], "not_run", "there is no point in it")
                self.assertEqual(self.stops[-2:], [v["run_id"] for v in rs["variants"]], "both games were stopped")

    def test_a_mod_that_somebody_turned_off_before_the_launch_is_named(self):
        folder = "plugins/" + TOOLKIT
        for i in range(5):
            fixtures.put(self.src / "BepInEx" / "plugins" / TOOLKIT / ("Part%d.dll" % i), b"MZ part")
        self.make(PLAIN)
        self.assertNotIn("error", ready.tested(self.P, self.load(PLAIN), {}))
        profiles.toggle(self.P, "demo", folder, False)
        self.assertEqual(ready.tested(self.P, self.load(PLAIN), {})["error"],
                         "the profile isn't as this variant asks (did another run change it?): %s/DebugToolkit.dll is "
                         "off; %s/Part0.dll is off; %s/Part1.dll is off; and 3 more" % (folder, folder, folder))
        self.assertNotIn("error", ready.tested(self.P, self.load(PLAIN), {folder: False}))

    def test_a_dll_left_on_inside_a_folder_that_a_variant_turns_off_is_named(self):
        """The folder's own toggle says off, so the variant's does nothing. No run changed anything here."""
        self.make()
        for rel, on in ((PLACE, False), (PLACE + "/Patch.dll", True)):
            profiles.toggle(self.P, "demo", rel, on)
        rs = self.run_set(variants=["patch-off"])
        self.assertEqual(rs["variants"][0]["error"], "the profile isn't as this variant asks (did another run change "
                                                     "it?): %s/Patch.dll is on" % PLACE)

    def test_as_is_launches_nothing(self):
        self.make()
        self.source(TWO)
        with self.assertRaisesRegex(profiles.ProfileError, "without --as-is rebuilds it"):
            self.run_set(prepare=False)
        self.assertEqual((self.did, self.held()), ([], ONE))
        self.source(ONE)
        self.assertEqual(self.run_set(prepare=False)["prepared"], [])
        self.assertEqual(self.did, ["launch patch-off", "launch patch-on"])


class TestedTests(ReadyTestCase):
    def after_each(self, fn, then):
        """Has then() happen right after each launch or stop."""
        real = getattr(launcher, fn)

        def call(*args, **kw):
            result = real(*args, **kw)
            then()
            return result
        return mock.patch.object(launcher, fn, call)

    def test_a_set_says_which_files_it_ran(self):
        """As the profile's marker has them: the file a sideload came from can hold another build by then."""
        with self.after_each("launch", lambda: self.source(TWO)):
            rs = self.run_set()
        off, on = ({"runpilot": RUNPILOT, "sideloads": [
            {"to": PLACE + "/Patch.dll", "on": state, "md5": md5(ONE), "sha256": sha(ONE)}]} for state in (False, True))
        self.assertEqual([v["build"] for v in rs["variants"]], [off, on])
        self.assertEqual(rs["sideload_md5"], [md5(ONE)])
        self.assertEqual((rs["comparable"], rs["diffs"]), (True, []))
        kept = jsonio.read(self.P.lab_root / "results" / rs["set_id"] / "results.json")
        self.assertEqual((kept["variants"][1]["build"], kept["sideload_md5"]), (on, [md5(ONE)]))
        text = drafts.testing_round(rs)
        self.assertIn("for build %s\n" % md5(ONE)[:8], text)
        self.assertIn("patch DLL md5 `%s`" % md5(ONE), text)

    def test_the_first_sideload_of_the_file_is_the_first_of_the_set(self):
        """The drafts quote it. Another order in the file is no reason to rebuild, so the marker can have the old one."""
        self.source(TWO, "Looks")
        looks = SIDELOAD.replace("Projects/Patch", "Projects/Looks").replace(PLACE, "plugins/Looks")
        self.run_set(SCENARIO.replace(SIDELOAD, looks + ", " + SIDELOAD))
        rs = self.run_set(SCENARIO.replace(SIDELOAD, SIDELOAD + ", " + looks))
        self.assertEqual((rs["prepared"], rs["sideload_md5"]), ([], [md5(ONE), md5(TWO)]))

    def test_a_sideload_that_never_loaded_is_not_the_tested_build(self):
        """It is in the profile, but with .old on its name."""
        rs = self.run_set(variants=["patch-off"])
        self.assertEqual(rs["verdicts"]["patch-off"], "PASS")
        for text in (drafts.testing_round(rs), drafts.issue_comment(rs, 3)):
            self.assertNotIn(md5(ONE)[:8], text)
        self.assertEqual((rs["sideload_md5"], rs["variants"][0]["build"]["sideloads"][0]["on"]), ([], False))
        self.source(TWO, "Looks")
        looks = SIDELOAD.replace("Projects/Patch", "Projects/Looks").replace(PLACE, "plugins/Looks")
        text = SCENARIO.replace(SIDELOAD, SIDELOAD + ", " + looks)
        self.assertEqual(self.run_set(text, variants=["patch-off"])["sideload_md5"], [md5(TWO)], "the drafts' first")
        self.assertEqual(self.run_set(text)["sideload_md5"], [md5(ONE), md5(TWO)], "both were on in patch-on")

    def test_a_set_says_what_the_lab_kept_off(self):
        """So the start check can tell a broken mod from one that only misses a mod the lab turned off."""
        self.assertEqual(self.run_set(variants=["patch-on"])["variants"][0]["kept_off"], [])
        fixtures.add_package(self.src, "aaa-Saver", "1.0.0")
        fixtures.make_plugin_dll(self.src / "BepInEx" / "plugins" / "aaa-Saver" / "Mod.dll", "aaa.saver", persist=True)
        fixtures.add_package(self.src, "Owner-Needy", "1.0.0", deps=["aaa-Saver-1.0.0"])
        left_out = {"text": "Could not load [Needy 1.0.0] because it has missing dependencies: aaa.saver",
                    "source": "BepInEx", "level": "error", "startup": True}
        self.setup_game = lambda game, variant: (
            game.push_log({"text": "applied", "source": "Patch", "startup": True}), game.push_log(left_out))
        rs = self.run_set(SCENARIO.replace("[IHarbHD-DebugToolkit]", "[IHarbHD-DebugToolkit, Owner-Needy]"),
                          variants=["patch-on"])
        self.assertEqual(rs["variants"][0]["kept_off"],
                         [{"package": "aaa-Saver", "guids": ["aaa.saver"], "needed_by": ["Owner-Needy"]}])
        self.assertEqual([(r["kind"], r["status"]) for r in rs["rows"]["patch-on"] if r["status"] != "PASS"],
                         [("startup_threw", "INCONCLUSIVE")])
        self.assertEqual(rs["verdicts"]["patch-on"], "INCONCLUSIVE")

    def test_two_builds_in_one_set_are_not_comparable(self):
        def refresh_by_hand():
            fixtures.put(self.checkout / "plugin" / "out" / "RunPilot.dll", b"MZ a new plugin")
            profiles.refresh_runpilot(self.P, "demo")
        with self.after_each("stop", refresh_by_hand):
            rs = self.run_set()
        old, new = RUNPILOT["RunPilot.dll"][:8], sha(b"MZ a new plugin")[:8]
        self.assertEqual((rs["comparable"], rs["diffs"]), (False, ["build: RunPilot.dll %s vs %s" % (old, new)]))

    def test_a_game_whose_build_nobody_can_read_is_still_played_and_stopped(self):
        def break_the_marker():
            (self.prof() / profiles.MARKER).write_text("{", encoding="utf-8")
        with self.after_each("launch", break_the_marker):
            rs = self.run_set(variants=["patch-on"])
        v = rs["variants"][0]
        self.assertEqual((v["error"], v["phases"]["main"]["status"], self.stops), (None, "ok", [v["run_id"]]))
        self.assertEqual((v["build"], rs["sideload_md5"]), (None, []), "not what the file asks for")
        self.assertEqual((v["settings"], v["settings_unread"]), ([], ["every sideload"]))
        self.assertEqual([(r["name"], r["evidence"]) for r in rs["rows"]["patch-on"] if r["status"] != "PASS"],
                         [("the build that ran is the one asked for",
                           ["no data: nobody could read what the profile held once the game was up"])])
        self.assertEqual(rs["verdicts"]["patch-on"], "FAIL")

    def test_a_set_has_the_settings_its_sideloaded_plugin_started_with(self):
        """Read right after the boot. Until then the file can hold the defaults of another build, and a run can change
        what is saved. Off, the plugin has none, and the other plugins of the profile aren't what is tested."""
        fixtures.make_plugin_dll(self.source(b""), "com.Mentalize.Patch")

        def boot():
            self.cfg("com.Mentalize.Patch", CFG)
            self.cfg("iHarbHD.DebugToolkit", CFG)

        def a_run_that_saves_a_setting(game, variant):
            tap = game.on_call["act"]

            def act(args):
                self.cfg("com.Mentalize.Patch", CFG.replace("= Free", "= Hold"))
                return tap(args)
            game.on_call["act"] = act
        self.setup_game = a_run_that_saves_a_setting
        with self.after_each("launch", boot):
            rs = self.run_set(SCENARIO.replace("patchers/", "plugins/"))
        off, on = rs["variants"]
        self.assertEqual((off["settings"], off["settings_unread"], on["settings_unread"]), ([], [], []))
        self.assertEqual(on["settings"], [
            {"file": "com.Mentalize.Patch.cfg", "key": "[Horn] Mode", "default": "Hold", "saved": "Free"},
            {"file": "com.Mentalize.Patch.cfg", "key": "[Horn] Length", "default": "1.5", "saved": "2"},
            {"file": "com.Mentalize.Patch.cfg", "key": "[Other] Names", "default": "", "saved": "a | b"}])
        self.assertEqual(rs["comparable"], True)
        self.assertIn("3 settings differ from this build's defaults: [Horn] Mode = Free (default Hold)",
                      drafts.testing_round(rs))

    def test_settings_nobody_can_find_are_named(self):
        """A patcher has no plugin GUID, which is what names a plugin's file."""
        there = PLACE + "/Patch.dll"
        self.assertEqual([(v["settings"], v["settings_unread"]) for v in self.run_set()["variants"]],
                         [([], []), ([], [there])])
        fixtures.make_plugin_dll(self.source(b""), "com.Mentalize.Patch")
        self.make()
        self.cfg("MentalizePatch", CFG)
        v = self.run_set(variants=["patch-on"])["variants"][0]
        self.assertEqual((v["settings"], v["settings_unread"]), ([], [there]), "its settings can be in another file")
        (self.prof() / "BepInEx" / "config" / "com.Mentalize.Patch.cfg").mkdir()
        v = self.run_set(variants=["patch-on"])["variants"][0]
        self.assertEqual((v["settings"], v["settings_unread"], v["build"]["sideloads"][0]["to"]), ([], [there], there))

    def cfg(self, guid, text):
        fixtures.put(self.prof() / "BepInEx" / "config" / (guid + ".cfg"), text.encode("utf-8"))


class CliTests(ReadyTestCase):
    def rp(self, *argv):
        out = io.StringIO()
        with (mock.patch.object(cli.config, "load", lambda env=None: self.P),
              mock.patch.dict("os.environ", {"USERPROFILE": str(self.tmp / "home")})):
            code = cli.main(list(argv), out=out)
        return code, out.getvalue()

    def test_scenario_run_prints_what_it_got_ready(self):
        path = str(self.write(SCENARIO))
        code, text = self.rp("scenario", "run", path, "--as-is")
        self.assertEqual((code, self.did), (1, []))
        self.assertIn("demo wasn't played: there is no profile demo; rp scenario run without --as-is builds it", text)
        code, text = self.rp("scenario", "run", path)
        self.assertEqual(code, 0, text)
        self.assertIn("there was no profile demo; built it as the scenario asks", text)
        self.assertLess(text.index("there was no profile"), text.index("result set"))
        code, text = self.rp("scenario", "run", path, "--as-is", "--variant", "patch-on")
        self.assertEqual(code, 0, text)

    def test_without_packages_anywhere_it_names_a_command_that_works(self):
        """The repo's own smoke.yaml leaves its packages open: they stay as the profile has them, so there must be one."""
        path = str(self.write(SCENARIO.replace("[%s]" % TOOLKIT, "[]")))
        for there in (False, True):                                          # no profile; a mirror, which has no list
            if there:
                profiles.create(self.P, "demo", "mirror", "Default", [], replace=True)
            del self.did[:], self.launches[:]
            with self.subTest(there=there):
                for option in ("--as-is",), ():
                    code, text = self.rp("scenario", "run", path, *option)
                    self.assertEqual((code, self.did), (1, []), text)
                    command = text.partition("profile demo should hold; name them there or run rp ")[2]
                    self.assertIn("<Package-Folder>", command, text)
                code, text = self.rp(*shlex.split(command.replace("<Package-Folder>", TOOLKIT)))
                self.assertEqual(code, 0, text)
                code, text = self.rp("scenario", "run", path)
                self.assertEqual(code, 0, text)
                self.assertEqual((self.marker()["requested"], self.held()), ([TOOLKIT], ONE))

    def test_a_dll_that_a_build_still_writes_is_named(self):
        path = str(self.write(SCENARIO))
        self.make()
        runpilot = self.checkout / "plugin" / "out" / "RunPilot.dll"
        for held, said in ((self.source(ONE), "demo wasn't played: can't read the sideload: Patch.dll: "),
                           (runpilot, "demo wasn't played: can't read RunPilot's build: RunPilot.dll: ")):
            for option in ((), ("--as-is",)):
                with self.subTest(said=said, option=option), in_use(held), mock.patch.object(fsutil, "RETRY_S", 0):
                    code, text = self.rp("scenario", "run", path, *option)
                    self.assertEqual((code, self.launches), (1, []), text)
                    self.assertIn(said, text)
                    self.assertNotIn(str(self.tmp), text)

    def test_doctor_members_is_the_same_check(self):
        os.unlink(self.P.lab_root / "members-ok.json")
        with (mock.patch.object(cli, "hopoo_views", lambda paths: None),
              mock.patch.object(launcher, "preflight", lambda *a, **kw: [])):
            self.members_fail = "RoR2.Run.Update is missing"
            code, text = self.rp("doctor", "--members")
            self.assertEqual(code, 1)
            self.assertIn("RoR2.Run.Update is missing", text)
            self.assertIn("the member check failed", text)
            self.assertNotIn("ready to launch", text)
            self.members_fail = None
            code, text = self.rp("doctor", "--members")
        self.assertEqual(code, 0)
        self.assertIn("members ok for build %s" % fake_host.BUILD_ID, text)
        self.assertTrue(launcher.members_checked(self.P, fake_host.BUILD_ID))


class FileTests(ReadyTestCase):
    def test_a_pin_is_an_md5_or_auto(self):
        for given, want in (("}", None), (", md5: auto}", None), (", md5: Auto}", None), (", md5: }", None),
                            (", md5: %s}" % md5(ONE), md5(ONE)), (', md5: "%s"}' % ("12" * 16), "12" * 16)):
            sc = self.load(SCENARIO.replace(SIDELOAD, SIDELOAD.replace("}", given)))
            self.assertEqual(sc.profile["sideload"][0]["md5"], want, given)
        a_number, too_short = ", md5: %s}" % ("12" * 16), ", md5: %s}" % md5(ONE)[:8]
        for given in (", md5: latest}", ', md5: ""}', a_number, too_short):
            with self.assertRaisesRegex(scenario.ScenarioError, "profile.sideload 1", msg=given):
                self.load(SCENARIO.replace(SIDELOAD, SIDELOAD.replace("}", given)))

    def test_a_misspelt_key_is_refused(self):
        """Left out without a word, it would ask for a profile without that file, or with any build of it."""
        for old, new, says in (("  sideload: [", "  sideloads: [", "unknown profile keys: sideloads; it takes "),
                               ("  packages: [", "  Packages: [", "unknown profile keys: Packages; it takes "),
                               ("}]", ", md5sum: %s}]" % md5(ONE), "profile.sideload 1 ")):
            with self.assertRaisesRegex(scenario.ScenarioError, says, msg=new):
                self.load(SCENARIO.replace(old, new))


if __name__ == "__main__":
    unittest.main()
