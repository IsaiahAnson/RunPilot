"""`rp gate` from the command to the file it leaves: which games it plays for which updates, when it stops, and what it
says. The lab profiles are real ones, built from a small made-up mod-manager profile; the game is the fake one."""

import io
import json
import os
import shutil
import unittest
from collections import namedtuple
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import yaml

from runpilot import cli, gate, gate_run, jsonio, lab, launcher, profiles, ready, rounds, scenario
from tests import fake_host, fixtures, test_scenario

SCEPTER, R2API, CORELIB = "amogus_lovers-StandaloneAncientScepter", "RiskofThunder-R2API_Core", "Other-CoreLib"
BAZAAR, BAZAAR_GUID = "Fake-StartInBazaar", "fake.startinbazaar"
PLUGINS = {
    R2API: {"guid": "com.bepis.r2api", "name": "R2API", "version": "5.1.5",
            "file": "plugins/%s/R2API.Core/R2API.Core.dll" % R2API},
    SCEPTER: {"guid": fixtures.SCEPTER_GUID, "name": "StandaloneAncientScepter", "version": "1.1.38",
              "file": "plugins/%s/AncientScepter.dll" % SCEPTER}}
IN_BAZAAR = {BAZAAR: {"guid": BAZAAR_GUID, "name": "StartInBazaar", "version": "1.0.0",
                      "file": "plugins/%s/StartInBazaar.dll" % BAZAAR}}
ERROR = {"level": "error", "source": "StandaloneAncientScepter", "plugin": fixtures.SCEPTER_GUID, "sig": "5ce97e12",
         "text": "NullReferenceException: the scepter has no owner"}
OTHER = {"level": "error", "source": "R2API", "plugin": "com.bepis.r2api", "sig": "0a0a0a0a", "text": "no such hook"}
LOST = {"level": "error", "source": "StartInBazaar", "plugin": BAZAAR_GUID, "sig": "ba2aa200", "text": "no bazaar"}
CLEAN = test_scenario.ScenarioTestCase.CLEAN
Disk = namedtuple("Disk", "total used free")


class GateTestCase(test_scenario.ScenarioTestCase):
    def setUp(self):
        real = {name: getattr(profiles, name) for name in ("create", "verify", "build_shas", "refresh_runpilot")}
        same = [(profiles, "list", profiles.list), (profiles, "toggle", profiles.toggle), (ready, "make", ready.make),
                (ready, "tested", ready.tested)]
        super().setUp()
        self.src = fixtures.make_fake_default(self.P)
        self.next = fixtures.make_updates_profile(self.P, {SCEPTER: "1.1.39", R2API: "5.1.6"})
        self.build = build = fixtures.make_build_dir(self.tmp)
        lab.init(self.P)
        fake_host.mark_members_ok(self.P)
        fake_host.set_manifest(self.P)
        for name, fn in real.items():
            self.patch(profiles, name, lambda *a, _fn=fn, **kw: _fn(*a, **dict(kw, build_dir=build)))
        for target, name, fn in same:
            self.patch(target, name, fn)
        self.build_id = fake_host.BUILD_ID
        self.patch(launcher, "app_state", lambda paths: {"buildid": self.build_id})
        self.patch(gate_run.shutil, "disk_usage", lambda path: Disk(10 ** 12, 0, 10 ** 12))
        self.taken = []                                 # for each launch, the packages its profile took
        self.asked_s = []                               # for each game played, the seconds asked for
        self.starts = self.errors = lambda taken: []    # what the game logs while it starts, and in play
        self.fails = lambda taken: None                 # what the launch raises
        self.unloaded = set()                           # packages that the game doesn't load
        self.played = lambda taken, asked: {"ended": "done", "seconds": asked}      # what the autopilot answers
        self.at_launch = {}                             # nth launch -> called before it
        self.setup_game = self.make_game

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_launch(self, paths, profile, **kw):
        marker = profiles.marker_of(self.P, profile)
        taken = sorted((marker.get("take") or {}).get("packages") or {})
        self.at_launch.get(len(self.taken) + 1, lambda: None)()
        self.taken.append(taken)
        error = self.fails(taken)
        if error is not None:
            raise error
        return super().fake_launch(paths, profile, **kw)

    def make_game(self, game, variant):
        marker, taken = profiles.marker_of(self.P, "gate"), self.taken[-1]
        off = {path.split("/")[1] for path, state in marker["toggles"].items() if state == "off"}
        game.hello = {"plugins": [p for package, p in PLUGINS.items() if package in marker["packages"]
                                  and package not in off | self.unloaded], "start": fake_host.start_block(None)}
        for said in ["BepInEx 5.4.2121", *("Loading [%s %s]" % (p["name"], p["version"]) for p in game.hello["plugins"])]:
            game.push_log({"level": "info", "source": "BepInEx", "text": said, "startup": True})
        for rec in self.starts(taken):
            game.push_log(dict(rec, startup=True))
        real_start = game.on_call["run.start"]

        def run_start(args):
            game.push_event("run.start", {})            # what comes after it is play, what came before is the start
            for rec in self.errors(taken):
                game.push_log(dict(rec))
            return real_start(args)

        def autopilot(args):
            self.asked_s.append(args["until"]["seconds"])
            return self.played(taken, args["until"]["seconds"])
        game.on_call.update({"run.start": run_start, "stage.set": lambda a: {}, "autopilot.start": autopilot})

    def gate(self, *argv):
        out = io.StringIO()
        with mock.patch.dict(os.environ, fixtures.world_env(self.tmp)):
            code = cli.main(["gate", *argv], out=out)
        return code, out.getvalue()

    def result(self):
        return jsonio.read(sorted((self.P.lab_root / "gate").glob("*/gate.json"))[-1])

    def dead(self, text="the game exited during the start", came_up=True):
        """What a launch raises whose game came up and ended, or that never had one."""
        if not came_up:
            return launcher.LaunchError("Steam isn't running")
        run_id = "20261209-1016%02d-gate" % len(self.taken)
        fixtures.put(self.P.lab_root / "runs" / run_id / "run.json", json.dumps({"runId": run_id, "pid": 4711}).encode())
        return launcher.LaunchError(text, stop={"runId": run_id, "diff": dict(CLEAN), "exit": "gone"})

    def on_build(self, build):
        """The game has been updated to this build, and RunPilot's member check passed on it."""
        self.build_id = build
        fake_host.mark_members_ok(self.P, build)

    def writes_outside(self, package, dll, guid, deps=(), profiles_=None):
        """Has the package's plugin write outside the profile, in both mod-manager profiles or the given ones."""
        for profile in profiles_ or (self.src, self.next):
            fixtures.make_plugin_dll(profile / "BepInEx" / "plugins" / package / dll, guid, deps=deps, persist=True)

    def a_bazaar_mod(self, guid=BAZAAR_GUID, writer=True):
        """Puts the bazaar mod in both mod-manager profiles and an update of it in one. The old version writes outside the
        profile, so the lab has it off when it loads before RunPilot. guid is the old version's."""
        self.enterContext(mock.patch.dict(PLUGINS, IN_BAZAAR))
        self.writes_outside(BAZAAR, "StartInBazaar.dll", guid, profiles_=[self.src])
        new = self.next / "BepInEx" / "plugins" / BAZAAR / "StartInBazaar.dll"
        fixtures.make_plugin_dll(new, BAZAAR_GUID, persist=writer)
        new.write_bytes(new.read_bytes() + b"\0")         # another file than the old one, as an update is

    def scepter_needs(self, profile, *guids):
        fixtures.make_plugin_dll(profile / "BepInEx" / "plugins" / SCEPTER / "AncientScepter.dll", fixtures.SCEPTER_GUID,
                                 deps=["com.bepis.r2api", *guids])

    def bazaar_is_on(self):
        return "plugins/" + BAZAAR not in profiles.marker_of(self.P, "gate")["toggles"]

    def rewrite_ledger(self, change):
        """Puts the rows on file through change, which returns None for one to drop."""
        rows = [r for r in map(change, gate.rows(self.P)) if r is not None]
        gate.ledger(self.P).write_text("".join(json.dumps(r) + "\n" for r in rows), "utf-8")

    def bump(self, versions):
        """The updates profile as it is after the next "Update all"."""
        shutil.rmtree(self.next)
        fixtures.make_updates_profile(self.P, versions)


class VerdictTests(GateTestCase):
    def test_gate_search_can_use_a_whole_start_instead_of_playing_a_short_one(self):
        self.starts = lambda taken: [ERROR] if SCEPTER in taken else []
        self.bump({SCEPTER: "1.1.39"})
        self.assertEqual(self.gate("run")[0], 1)
        self.bump({SCEPTER: "1.1.39", R2API: "5.1.6"})
        self.taken.clear()
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left_clear"]), (1, [[SCEPTER]], True), text)
        self.assertNotIn([SCEPTER], self.taken)
        self.assertTrue(r["search"][0]["on_file"])

    def test_duplicate_plugin_is_named_beside_its_update_in_the_console_and_page(self):
        def moved(game, variant):
            self.make_game(game, variant)
            if SCEPTER in self.taken[-1]:
                game.hello["plugins"].append(dict(PLUGINS[SCEPTER], guid="new.owner", version="2.0.0",
                                                  file="plugins/NewOwner-Scepter/Scepter.dll"))
                game.push_log({"level": "info", "source": "BepInEx", "startup": True,
                               "text": "Loading [StandaloneAncientScepter 2.0.0]"})
        self.setup_game = moved
        code, text = self.gate("run")
        self.assertEqual(code, 0, text)    # a warning alone doesn't prove a break
        warning = "StandaloneAncientScepter loaded twice"
        self.assertTrue(any(SCEPTER in line and "clear" in line and warning in line for line in text.splitlines()), text)
        self.assertFalse(any(R2API in line and warning in line for line in text.splitlines()))
        page = self.P.lab_root / "gate" / self.result()["id"] / "index.html"
        self.assertIn(warning, page.read_text(encoding="utf-8"))
        self.assertIn(warning, self.gate("last")[1])

    def test_clean_updates_are_clear(self):
        code, text = self.gate("run")
        found = self.result()
        self.assertEqual((code, found["word"], self.taken), (0, "clear", [[], [], [R2API, SCEPTER], [R2API, SCEPTER]]), text)
        self.assertEqual((found["launches"], found["held"], found["left"], self.asked_s), (4, [], [], [180] * 4))
        self.assertEqual(found["changes"]["updates"], {R2API: ["5.1.5", "5.1.6"], SCEPTER: ["1.1.38", "1.1.39"]})
        self.assertIn("clear", text)

    def test_next_week_the_update_is_the_before_side(self):
        self.gate("run")
        for package, version in ((SCEPTER, "1.1.39"), (R2API, "5.1.6")):           # the owner installs them
            shutil.copytree(self.next / "BepInEx" / "plugins" / package, self.src / "BepInEx" / "plugins" / package,
                            dirs_exist_ok=True)
            fixtures.set_version(self.src, package, version)
        self.bump({CORELIB: "1.1.0"})
        del self.taken[:]
        code, text = self.gate("run")
        self.assertEqual((code, self.taken), (0, [[CORELIB], [CORELIB]]), text)
        self.assertEqual(self.result()["before_from"], min(r["at"] for r in self.result()["before"]))
        self.assertEqual([r["on_file"] for r in self.result()["before"] + self.result()["after"]], [True, True, False, False])

    def test_the_broken_one_of_two_is_held_and_the_other_is_clear(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["word"], r["held"], r["left"], r["exact"], r["left_clear"]),
                         (1, "hold", [[SCEPTER]], [R2API], True, True), text)
        self.assertEqual(self.taken[4:], [[SCEPTER], [R2API], [R2API]], "the one that the error names goes first")
        self.assertEqual([*r["comparison"]["new"]], ["5ce97e12"])
        self.assertEqual([(s["packages"], s["breaks"]) for s in r["search"]],
                         [([SCEPTER], ["5ce97e12"]), ([R2API], []), ([R2API], [])])
        self.assertEqual((r["wide"], r["left_why"]), (False, "no new errors in 2 starts and 6 minutes of play"))

    def test_an_error_at_the_start_is_searched_with_short_runs_and_the_rest_is_played_in_full(self):
        self.starts = lambda taken: [ERROR] if SCEPTER in taken else []
        code, _ = self.gate("run")
        self.assertEqual((code, self.result()["left_clear"]), (1, True))
        self.assertEqual([*zip(self.taken[4:], self.asked_s[4:])],
                         [([SCEPTER], 10), ([R2API], 10), ([R2API], 180), ([R2API], 180)])

    def test_an_error_that_only_got_louder_is_searched_with_full_runs(self):
        self.starts = lambda taken: [dict(ERROR, repeat=500 if SCEPTER in taken else 1)]
        self.gate("run")
        self.assertEqual(([*self.result()["comparison"]["louder"]], set(self.asked_s)), (["5ce97e12"], {180}))

    def test_what_is_left_can_break_too(self):
        self.starts = lambda taken: [ERROR] if SCEPTER in taken else []
        self.errors = lambda taken: [OTHER] if taken == [R2API] else []             # the scepter's error hid it
        self.gate("run")
        r = self.result()
        self.assertEqual((r["held"], r["left"], r["left_clear"]), ([[SCEPTER], [R2API]], [], False))
        self.assertEqual([[*c["new"]] for c in r["later"]], [["0a0a0a0a"]], "what broke the rest is on record too")
        self.assertIn(["0a0a0a0a"], [s["breaks"] for s in r["search"] if s["packages"] == [R2API]])

    def test_an_update_that_is_off_on_both_sides_is_in_the_pack_and_out_of_the_search(self):
        self.bump({SCEPTER: "1.1.39", R2API: "5.1.6", CORELIB: "1.1.0"})
        for profile in (self.src, self.next):
            fixtures.make_plugin_dll(profile / "BepInEx" / "plugins" / SCEPTER / "AncientScepter.dll",
                                     fixtures.SCEPTER_GUID, persist=True)
        self.errors = lambda taken: [OTHER] if CORELIB in taken else []
        self.gate("run")
        r = self.result()
        self.assertEqual((r["held"], r["left"], r["left_clear"], [*r["untested"]]), ([[CORELIB]], [R2API], True, [SCEPTER]))
        self.assertTrue(all(SCEPTER in taken for taken in self.taken[2:]), self.taken)

    def test_the_rest_is_not_clear_when_its_full_run_ended_early(self):
        self.starts = lambda taken: [ERROR] if SCEPTER in taken else []
        self.fails = lambda taken: self.dead(came_up=False) if len(self.taken) == 8 else None
        code, _ = self.gate("run")
        r = self.result()
        self.assertEqual((code, self.taken[4:], r["held"], r["left"], r["left_clear"]),
                         (1, [[SCEPTER], [R2API], [R2API], [R2API]], [[SCEPTER]], [R2API], False))

    def test_one_update_needs_no_search(self):
        self.bump({SCEPTER: "1.1.39"})
        self.errors = lambda taken: [ERROR] if taken else []
        code, _ = self.gate("run")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["held"], r["exact"]), (1, 4, [[SCEPTER]], True))

    def test_without_a_search_all_are_held_together(self):
        self.errors = lambda taken: [ERROR] if taken else []
        code, _ = self.gate("run", "--no-search")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["held"], r["left"], r["exact"], r["wide"]),
                         (1, 4, [[R2API, SCEPTER]], [], False, True))

    def test_a_search_that_ran_out_calls_nothing_clear(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        code, _ = self.gate("run", "--max-search", "1")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["held"], r["left"], r["exact"], r["left_clear"]),
                         (1, 5, [[SCEPTER]], [R2API], False, False))

    def test_a_search_run_that_ended_early_proves_nothing(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        self.fails = lambda taken: self.dead(came_up=False) if taken == [R2API] else None
        code, _ = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left"], r["exact"], r["left_clear"]),
                         (1, [[SCEPTER]], [R2API], False, False))

    def test_an_error_seen_once_is_played_a_third_time(self):
        self.errors = lambda taken: [ERROR] if len(self.taken) == 3 else []
        code, _ = self.gate("run")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["word"], [*r["comparison"]["once"]]), (0, 5, "clear", ["5ce97e12"]))

    def test_old_before_rows_are_checked_once_before_a_mod_is_named(self):
        self.gate("run")
        days = [(datetime.now().astimezone() - timedelta(days=n)).isoformat(timespec="seconds") for n in (8, 7)]
        ages = iter(days)
        self.rewrite_ledger(lambda r: dict(r, at=next(ages)) if r["side"] == "before" else None)
        del self.taken[:]
        self.errors = lambda taken: [ERROR]                     # since then it comes without the updates as well
        code, text = self.gate("run")
        self.assertEqual((code, self.result()["word"]), (0, "clear"), text)
        self.assertEqual(self.taken, [[R2API, SCEPTER], [R2API, SCEPTER], []])
        self.assertEqual(self.result()["before_from"], days[0])

    def test_fresh_takes_nothing_from_the_file(self):
        self.gate("run")
        self.assertEqual((self.gate("run")[0], len(self.taken)), (0, 4))
        self.assertEqual((self.gate("run", "--fresh")[0], len(self.taken)), (0, 8))


class MissingDataTests(GateTestCase):
    def test_gate_search_title_limit_is_inconclusive_even_twice(self):
        self.fails = lambda taken: self.dead("the wait for the title screen took longer than 600 s") if taken else None
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["word"], r["comparison"]["no_start"], r["search"]), (4, "not tested", False, []), text)
        self.assertIn("title screen", r["why"])

    def test_gate_search_file_failure_has_its_own_exit_status(self):
        self.patch(gate_run, "run", mock.Mock(side_effect=PermissionError("locked gate.json")))
        code, text = self.gate("run")
        self.assertEqual(code, 2, text)
        self.assertIn("locked gate.json", text)

    def test_a_second_call_goes_on_where_the_first_stopped(self):
        def ctrl_c():
            raise KeyboardInterrupt
        self.at_launch[4] = ctrl_c
        with self.assertRaises(KeyboardInterrupt):
            self.gate("run")
        self.at_launch.clear()
        del self.taken[:]
        self.assertEqual((self.gate("run")[0], len(self.taken)), (0, 1))

    def test_an_update_the_lab_turns_off_is_taken_out_and_the_rest_goes_on(self):
        fixtures.make_plugin_dll(self.next / "BepInEx" / "plugins" / SCEPTER / "AncientScepter.dll",
                                 fixtures.SCEPTER_GUID, deps=["com.bepis.r2api"], persist=True)
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["word"], [*r["untested"]]), (0, "clear", [SCEPTER]), text)
        self.assertIn("outside the profile", r["untested"][SCEPTER])
        self.assertEqual(self.taken, [[], [], [R2API], [R2API]])

    def test_updates_that_are_all_off_in_the_lab_cost_no_launch(self):
        self.bump({SCEPTER: "1.1.39"})
        for profile in (self.src, self.next):
            fixtures.make_plugin_dll(profile / "BepInEx" / "plugins" / SCEPTER / "AncientScepter.dll",
                                     fixtures.SCEPTER_GUID, persist=True)
        code, text = self.gate("run")
        self.assertEqual((code, self.taken), (4, []), text)
        self.assertIn("no update could be tested", text)

    def test_a_main_profile_that_changes_half_way_is_not_tested(self):
        def install():
            fixtures.put(self.src / "BepInEx" / "plugins" / "Owner-New" / "New.dll", b"MZ new")
            entries = yaml.safe_load((self.src / "mods.yml").read_text("utf-8"))
            fixtures.write_mods(self.src, entries + [fixtures.mods_entry("Owner-New", "1.0.0")])
        self.at_launch[2] = install
        code, text = self.gate("run")
        self.assertEqual((code, self.result()["word"], len(self.taken)), (4, "not tested", 2), text)
        self.assertIn("the main profile changed while the gate ran", text)

    def test_an_updates_profile_that_changes_half_way_is_not_tested(self):
        self.at_launch[2] = lambda: self.bump({SCEPTER: "1.1.40", R2API: "5.1.6"})
        code, text = self.gate("run")
        self.assertEqual((code, len(self.taken)), (4, 2), text)
        self.assertIn("the updates profile changed while the gate ran", text)

    def test_the_lab_profile_follows_the_main_one_between_two_gates(self):
        """The first gate ended on the pack without updates, which is what the second one begins with."""
        self.fails = lambda taken: self.dead(came_up=False)
        self.gate("run")
        fixtures.put(self.src / "BepInEx" / "plugins" / "Owner-New" / "New.dll", b"MZ new")
        fixtures.write_mods(self.src, yaml.safe_load((self.src / "mods.yml").read_text("utf-8"))
                            + [fixtures.mods_entry("Owner-New", "1.0.0")])
        self.fails = lambda taken: None
        code, text = self.gate("run")
        self.assertEqual((code, self.result()["word"]), (0, "clear"), text)
        self.assertIn("Owner-New", profiles.marker_of(self.P, "gate")["packages"])

    def test_a_run_that_could_not_be_prepared_ends_the_gate_and_says_why(self):
        real = rounds.play

        def play(paths, jobs, **kw):
            if len(self.taken) < 2:
                return real(paths, jobs, **kw)
            jobs[0].refused = "the profile could not be made ready"
            return [], None
        self.patch(rounds, "play", play)
        code, text = self.gate("run")
        self.assertEqual((code, self.result()["word"]), (4, "not tested"), text)
        self.assertIn("could not be made ready", text)

    def test_a_patched_dll_in_the_main_profile_is_another_pack(self):
        self.gate("run")
        fixtures.put(self.src / "BepInEx" / "patchers" / "Mentalize-SomePatch" / "SomePatch.dll", b"MZ a new build")
        self.assertEqual((self.gate("run")[0], len(self.taken)), (0, 8))

    def test_half_a_before_side_ends_it(self):
        self.fails = lambda taken: self.dead(came_up=False)
        code, text = self.gate("run")
        self.assertEqual((code, self.taken), (4, [[]]), text)
        self.assertIn("without the updates", self.result()["why"])

    def test_two_refused_launches_are_not_a_pack_that_does_not_start(self):
        self.fails = lambda taken: self.dead(came_up=False) if taken else None
        code, _ = self.gate("run")
        self.assertEqual((code, self.result()["word"]), (4, "not tested"))

    def test_two_dead_starts_hold_the_updates(self):
        self.fails = lambda taken: self.dead() if SCEPTER in taken else None
        code, _ = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["word"], r["comparison"]["no_start"], r["held"], r["left"], r["left_clear"]),
                         (1, "hold", True, [[SCEPTER]], [R2API], True))

    def test_a_dead_start_is_waited_out_and_its_last_save_check_counts(self):
        """The watcher keeps the lab for some minutes after a crash, and the next launch would be refused for it."""
        dirty = dict(CLEAN, changed=["UserProfiles/x.xml"])
        for found, code, launches in ((CLEAN, 1, 4), (dirty, 4, 3)):
            with self.subTest(code):
                looks = []
                gate.ledger(self.P).unlink(missing_ok=True)
                del self.taken[:]

                def lock(paths, real=lab.lock_info):
                    if len(self.taken) < 3 or len(looks) > 8:
                        return real(paths)
                    run_id = "20261209-1016%02d-gate" % len(self.taken)
                    looks.append(run_id)
                    jsonio.write_atomic(paths.lab_root / "runs" / run_id / "stop.json",
                                        {"runId": run_id, "diff": CLEAN, "diffAfterSettle": found})
                    return {"runId": run_id, "alive": True}
                self.bump({SCEPTER: "1.1.39"})
                self.fails = lambda taken: self.dead() if taken else None
                with mock.patch.object(rounds.lab, "lock_info", lock):
                    self.assertEqual(self.gate("run")[0], code)
                self.assertEqual(len(self.taken), launches)
                self.assertGreater(len(looks), 8)

    def test_a_held_run_ends_the_gate(self):
        self.steam_changed = ["UserProfiles/x.xml"]
        self.stop_answers["20261209-101500-gate"] = {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True}
        code, text = self.gate("run")
        self.assertEqual((code, len(self.taken)), (3, 1), text)
        self.assertIn("rp stop 20261209-101500-gate --yes", text)

    def test_a_held_run_that_is_not_the_gates_ends_it_too(self):
        """It refuses the gate's launch, or has the lab when the gate wants to build in it (#247)."""
        run_id = "20261209-090000-other"
        held = self.P.lab_root / "runs" / run_id / "held.json"
        held.parent.mkdir(parents=True)
        jsonio.write_atomic(held, {"steamChanged": ["a"]})
        with mock.patch.object(ready.lab.Lock, "acquire", side_effect=lab.LabError("the lab is locked by run %s" % run_id)):
            code, text = self.gate("run")
        self.assertEqual((code, len(self.taken)), (3, 0), text)
        self.assertIn("rp stop %s --yes ends it" % run_id, text)
        self.fails = lambda taken: launcher.HeldRun(launcher.held_text(run_id))
        code, text = self.gate("run")
        self.assertEqual((code, len(self.taken), self.result()["word"]), (3, 1, "not tested"), text)
        self.assertIn("rp stop %s --yes ends it" % run_id, text)
        make, calls = ready.make, []

        def locked_for_the_game(*a, **kw):
            calls.append(a)
            if len(calls) == 2:                         # the first builds the pack, the second is the play's own
                raise profiles.ProfileError("the lab is locked by run %s" % run_id)
            return make(*a, **kw)
        with mock.patch.object(ready, "make", locked_for_the_game):
            code, text = self.gate("run")
        self.assertEqual((code, len(self.taken), len(calls)), (3, 1, 2), text)
        self.assertIn("rp stop %s --yes ends it" % run_id, text)

    def test_a_hold_stays_one_when_a_search_run_is_held(self):
        """What broke is known by then. Which of the two it was isn't."""
        run_id = "20261209-101504-gate"
        self.starts = lambda taken: [ERROR] if SCEPTER in taken else []

        def steam():
            self.steam_changed = ["UserProfiles/x.xml"]
            self.stop_answers[run_id] = {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True}
        self.at_launch[5] = steam
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["word"], r["held"], r["wide"], r["left"], r["left_clear"]),
                         (3, 5, "hold", [[R2API, SCEPTER]], True, [], False), text)
        self.assertIn(run_id, r["stopped"])
        self.assertEqual([s["run"] for s in r["search"]], [run_id])

    def test_a_search_cut_off_in_its_second_round_holds_all_that_it_was_still_looking_through(self):
        self.bump({SCEPTER: "1.1.39", R2API: "5.1.6", CORELIB: "1.1.0"})
        run_id = "20261209-101508-gate"
        self.starts = lambda taken: [ERROR] if SCEPTER in taken else []
        self.errors = lambda taken: [OTHER] if taken and SCEPTER not in taken else []

        def steam():
            self.steam_changed = ["UserProfiles/x.xml"]
            self.stop_answers[run_id] = {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True}
        self.at_launch[9] = steam
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["held"], r["wide"], r["left"], r["left_clear"]),
                         (3, 9, [[SCEPTER], [R2API, CORELIB]], True, [], False), text)

    def test_a_gate_that_ends_in_its_first_side_still_lists_its_run(self):
        self.steam_changed = ["UserProfiles/x.xml"]
        self.stop_answers["20261209-101500-gate"] = {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True}
        self.gate("run")
        self.assertEqual([r["run"] for r in self.result()["before"]], ["20261209-101500-gate"])

    def test_a_save_check_that_is_not_clean_ends_the_gate(self):
        self.stop_answers["20261209-101500-gate"] = {
            "runId": "20261209-101500-gate", "exit": {"reason": "quit-requested", "code": 0}, "registry": None,
            "steam": None, "focus": [], "diff": dict(CLEAN, changed=["UserProfiles/x.xml"])}
        code, text = self.gate("run")
        self.assertEqual((code, len(self.taken), self.result()["word"]), (4, 1, "not tested"), text)
        self.assertIn("save check", text)


class BeforeTheFirstLaunchTests(GateTestCase):
    def nothing_made(self):
        self.assertEqual(self.taken, [])
        self.assertIsNone(profiles.marker_of(self.P, "gate"))
        self.assertFalse((self.P.lab_root / "gate").exists())

    def test_an_unknown_updates_profile_names_the_ones_there_are(self):
        code, text = self.gate("run", "--updates", "Nope")
        self.assertEqual(code, 2)
        for word in ("Default", "Updates", "Update all"):
            self.assertIn(word, text)
        self.nothing_made()

    def test_one_profile_cannot_be_both(self):
        self.assertEqual(self.gate("run", "--updates", "default")[0], 2)
        self.nothing_made()

    def test_no_updates_builds_and_launches_nothing(self):
        self.bump({})
        for action in ("run", "plan"):
            code, text = self.gate(action)
            self.assertEqual(code, 0)
            self.assertIn("no updates", text)
        self.nothing_made()

    def test_an_update_that_cannot_be_taken_is_not_called_no_update(self):
        self.bump({"bbepis-BepInExPack": "9.9.9"})
        code, text = self.gate("run")
        self.assertEqual((code, self.taken, self.result()["word"]), (4, [], "not tested"), text)
        self.assertIsNone(profiles.marker_of(self.P, "gate"), "nothing to build a pack for")
        for action in ("run", "plan"):
            text = self.gate(action)[1]
            self.assertIn("has no folder of its own", text)
            self.assertNotIn("no updates", text)

    def test_too_little_disk_is_refused(self):
        self.patch(gate_run.shutil, "disk_usage", lambda path: Disk(10 ** 12, 0, 3 * 10 ** 9))
        code, text = self.gate("run")
        self.assertEqual(code, 2)
        self.assertIn("3.0 GB", text)
        self.assertIn("5.0 GB", text)
        self.nothing_made()

    def test_a_lab_in_use_is_refused_and_is_no_verdict(self):
        """Exit code 1 says that an update breaks something, so a command that couldn't begin has another one."""
        with mock.patch.object(ready.lab.Lock, "acquire", side_effect=lab.LabError("the lab is locked by run x")):
            code, text = self.gate("run")
        self.assertEqual(code, 2)
        self.assertIn("locked by run x", text)
        self.nothing_made()

    def test_plan_changes_nothing(self):
        before = fixtures.tree_state(self.P.lab_root, self.P.tmm_profiles)
        code, text = self.gate("plan")
        self.assertEqual((code, fixtures.tree_state(self.P.lab_root, self.P.tmm_profiles)), (0, before))
        for word in (SCEPTER, "1.1.38", "1.1.39", "5 launches"):
            self.assertIn(word, text)
        self.nothing_made()

    def test_both_mod_manager_profiles_are_untouched(self):
        before = fixtures.tree_state(self.P.tmm_profiles)
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        self.gate("run")
        self.assertEqual(fixtures.tree_state(self.P.tmm_profiles), before)


class NeverFalselyClearTests(GateTestCase):
    """Ways in which a gate said clear, or blamed the wrong mod, until the review of the whole branch."""

    def test_a_run_that_touched_the_saves_never_stands_in(self):
        def stopped(run_id, held):
            return {"steam_changed": ["UserProfiles/x.xml"], "paused": True, "held": True} if held else {
                "runId": run_id, "exit": {"reason": "quit-requested", "code": 0}, "registry": None, "steam": None,
                "focus": [], "diff": dict(CLEAN, changed=["UserProfiles/x.xml"])}
        for held, code in ((False, 4), (True, 3)):
            with self.subTest(held=held):
                gate.ledger(self.P).unlink(missing_ok=True)

                def at_launch():
                    run_id = "20261209-10150%d-gate" % len(self.handles)
                    if profiles.marker_of(self.P, "gate").get("take"):
                        self.stop_answers[run_id] = stopped(run_id, held)
                first = len(self.taken) + 1
                self.at_launch = {n: at_launch for n in range(first, first + 6)}
                for nth in range(3):
                    self.assertEqual((self.gate("run")[0], self.result()["word"]), (code, "not tested"), nth)

    def test_a_run_that_was_over_early_is_not_tested(self):
        self.played = lambda taken, asked: {"ended": "run over", "seconds": 4} if taken else {
            "ended": "done", "seconds": asked}
        code, text = self.gate("run")
        self.assertEqual((code, self.result()["word"]), (4, "not tested"), text)
        self.assertIn("the run was over after 4 s", text)

    def test_a_crash_is_not_forgotten_by_the_next_call(self):
        self.fails = lambda taken: self.dead() if len(self.taken) == 4 else None
        self.assertEqual(self.gate("run")[0], 4)
        del self.taken[:]
        self.fails = lambda taken: None
        code, text = self.gate("run")
        self.assertEqual((code, self.taken), (0, [[R2API, SCEPTER]] * 2), "the good run from before the crash is out")
        self.assertIn("1 earlier run of the pack with the updates came up and didn't finish", text)
        self.assertIn("the game exited during the start", text)

    def test_an_earlier_crash_is_told_once(self):
        self.fails = lambda taken: self.dead() if len(self.taken) == 4 else None
        self.gate("run")
        del self.taken[:]
        self.fails = lambda taken: None
        self.errors = lambda taken: [ERROR] if len(self.taken) == 1 else []           # so a third run is played
        self.gate("run")
        self.assertEqual((len(self.taken), [n for n in self.result()["notes"] if "didn't finish" in n]), (3, [
            "1 earlier run of the pack with the updates came up and didn't finish, the last one because: "
            "the launch failed: the game exited during the start"]))

    def test_a_crash_of_a_part_of_the_updates_is_not_one_of_the_pack(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        self.fails = lambda taken: self.dead() if len(self.taken) == 5 else None
        self.gate("run")
        part = self.taken[4]
        del self.taken[:]
        self.fails = lambda taken: None
        self.gate("run")
        self.assertIn(part, self.taken)
        self.assertEqual([n for n in self.result()["notes"] if "didn't finish" in n], [])

    def test_a_game_updated_during_the_search_ends_it(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken and self.build_id != "2" else []
        self.at_launch[5] = lambda: self.on_build("2")
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["word"], r["left_clear"]), (1, 5, "hold", False), text)
        self.assertIn("the game was updated meanwhile", r["stopped"])

    def test_a_runpilot_build_that_changed_during_the_search_ends_it(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        self.at_launch[5] = lambda: fixtures.put(self.build / "RunPilot.dll", b"MZ another build")
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["word"], r["left_clear"]), (1, 5, "hold", False), text)
        self.assertIn("RunPilot's build changed meanwhile", r["stopped"])

    def test_a_game_updated_in_the_last_launch_of_the_search_leaves_nothing_clear(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        self.at_launch[7] = lambda: self.on_build("2")
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, len(self.taken), r["held"], r["left_clear"]), (1, 7, [[R2API, SCEPTER]], False), text)
        self.assertIn("the game was updated meanwhile", r["stopped"])

    def test_a_game_updated_while_a_profile_was_built_ends_it_without_a_launch(self):
        """Both sides are on file, for the build that is gone now."""
        self.gate("run")
        real = profiles.create

        def create(paths, name, *a, **kw):
            if kw.get("take"):
                self.on_build("2")
            return real(paths, name, *a, **kw)
        self.patch(profiles, "create", create)
        self.bump({SCEPTER: "1.1.39"})
        del self.taken[:]
        code, text = self.gate("run")
        self.assertEqual((code, self.taken, self.result()["word"]), (4, [], "not tested"), text)
        self.assertIn("the game was updated meanwhile", text)

    def before_game(self, nth, change):
        """Has change() happen after the gate looked at the lab profile and before the nth game is made ready."""
        real, calls = rounds.play, []

        def play(*a, **kw):
            calls.append(a)
            if len(calls) == nth:
                change()
            return real(*a, **kw)
        self.patch(rounds, "play", play)

    def test_a_row_names_the_runpilot_build_that_was_played(self):
        """The round takes a new build into the lab profile by itself, right before the game."""
        self.before_game(4, lambda: fixtures.put(self.build / "RunPilot.dll", b"MZ another build"))
        code, text = self.gate("run")
        self.assertEqual((code, len(self.taken), self.result()["word"]), (4, 4, "not tested"), text)
        last = [r["runpilot"] for r in gate.rows(self.P)]
        self.assertEqual((len({*last[:3]}), last[3] in last[:3]), (1, False))

    def test_a_lab_profile_that_was_built_again_before_the_game_ends_it(self):
        """Another gate at the same time, say."""
        def rebuilt():
            fixtures.put(self.src / "BepInEx" / "plugins" / "Mentalize-NewPatch" / "New.dll", b"MZ new")
            profiles.create(self.P, "gate", "mirror", "Default", [], replace=True,
                            take={"from": "Updates", "packages": [R2API, SCEPTER]})
        self.before_game(4, rebuilt)
        code, text = self.gate("run")
        self.assertEqual((code, len(self.taken), self.result()["word"]), (4, 4, "not tested"), text)
        self.assertIn("the main profile changed while the gate ran", text)
        self.assertEqual(len({r["pack"] for r in gate.rows(self.P)}), 3, "the row is on file for what was played")

    def test_a_game_updated_in_the_last_launch_leaves_a_row_without_a_build(self):
        """Nobody knows which of the two it played."""
        self.at_launch[4] = lambda: self.on_build("2")
        code, text = self.gate("run")
        self.assertEqual((code, self.result()["word"], gate.rows(self.P)[-1]["build"]), (4, "not tested", None), text)

    def test_a_route_that_changed_makes_old_runs_useless(self):
        self.gate("run")
        self.rewrite_ledger(lambda r: dict(r, plays="another route"))
        self.assertEqual((self.gate("run")[0], len(self.taken)), (0, 8))

    def test_a_mod_that_is_on_since_its_update_is_tested_and_blamed(self):
        self.writes_outside(SCEPTER, "AncientScepter.dll", fixtures.SCEPTER_GUID, profiles_=[self.src])
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left"], r["left_clear"], r["untested"]), (1, [[SCEPTER]], [R2API], True, {}),
                         text)

    def test_the_only_update_is_tested_when_its_new_version_is_on(self):
        self.bump({SCEPTER: "1.1.39"})
        self.writes_outside(SCEPTER, "AncientScepter.dll", fixtures.SCEPTER_GUID, profiles_=[self.src])
        code, text = self.gate("run")
        self.assertEqual((code, len(self.taken), self.result()["untested"]), (0, 4, {}), text)

    def test_an_update_that_has_the_lab_turn_another_mod_off_is_taken_out(self):
        """DebugToolkit loads before RunPilot once the scepter needs it, and what it needs does too."""
        self.writes_outside("Fake-StartInBazaar", "StartInBazaar.dll", "fake.startinbazaar")
        for profile in (self.src, self.next):
            fixtures.make_plugin_dll(profile / "BepInEx" / "plugins" / "IHarbHD-DebugToolkit" / "DebugToolkit.dll",
                                     "iHarbHD.DebugToolkit", deps=["fake.startinbazaar"])
        for need in ("fake.startinbazaar", "iHarbHD.DebugToolkit"):
            with self.subTest(need):
                fixtures.make_plugin_dll(self.next / "BepInEx" / "plugins" / SCEPTER / "AncientScepter.dll",
                                         fixtures.SCEPTER_GUID, deps=["com.bepis.r2api", need])
                code, text = self.gate("run", "--fresh")
                r = self.result()
                self.assertEqual((code, r["word"], [*r["untested"]]), (0, "clear", [SCEPTER]), text)
                self.assertIn("the lab turns Fake-StartInBazaar off", r["untested"][SCEPTER])
                self.assertEqual(self.taken[-4:], [[], [], [R2API], [R2API]])

    def test_an_update_that_has_the_lab_leave_another_mod_on_is_taken_out(self):
        """The old scepter needs the bazaar mod early, so that is off without the update. What it logs once it is on is
        no fault of the new one."""
        self.scepter_needs(self.src, BAZAAR_GUID)
        self.writes_outside(BAZAAR, "StartInBazaar.dll", BAZAAR_GUID)
        self.errors = lambda taken: [LOST] if self.bazaar_is_on() else []
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["word"], [*r["untested"]], self.taken), (0, "clear", [SCEPTER], [[], [], [R2API], [R2API]]),
                         text)
        self.assertIn("the lab leaves %s on" % BAZAAR, r["untested"][SCEPTER])

    def test_a_mod_that_is_on_for_no_known_reason_ends_the_gate(self):
        self.scepter_needs(self.src, BAZAAR_GUID)
        self.writes_outside(BAZAAR, "StartInBazaar.dll", BAZAAR_GUID)
        self.patch(profiles, "turned_off_by", lambda paths, name, package: set())
        code, text = self.gate("run")
        self.assertEqual((code, self.taken, self.result()["word"]), (4, [], "not tested"), text)
        self.assertIn("%s on" % BAZAAR, text)

    def test_what_is_left_is_not_clear_when_it_is_off_without_the_one_on_hold(self):
        """The new bazaar mod is on only while the new scepter is in: the old one needs it early. The old bazaar mod is off
        anyway."""
        self.bump({SCEPTER: "1.1.39", BAZAAR: "1.0.9"})
        self.a_bazaar_mod(guid="a.bazaar")                                  # loads before RunPilot by its name
        self.scepter_needs(self.src, BAZAAR_GUID)
        self.scepter_needs(self.next)
        self.errors = lambda taken: [ERROR] * (SCEPTER in taken) + [LOST] * (BAZAAR in taken and self.bazaar_is_on())
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left"], r["left_clear"], [*r["untested"]]),
                         (1, [[SCEPTER]], [], False, [BAZAAR]), text)
        self.assertIn("without the updates on hold", r["untested"][BAZAAR])
        self.assertNotIn("  clear", text)

    def test_what_is_left_is_not_clear_when_it_starts_only_with_the_one_on_hold(self):
        asleep = {"level": "error", "source": "BepInEx", "plugin": None, "sig": "dead0001",
                  "text": "Could not load [R2API 5.1.5] because it has missing dependencies: x"}
        self.bump({SCEPTER: "1.1.39", R2API: "5.1.6", CORELIB: "1.1.0"})
        self.starts = lambda taken: [] if SCEPTER in taken else [asleep]
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left"], r["left_clear"], [*r["untested"]]),
                         (1, [[SCEPTER]], [CORELIB], True, [R2API]), text)
        self.bump({SCEPTER: "1.1.39", R2API: "5.1.6"})
        self.gate("run")
        r = self.result()
        self.assertEqual((r["held"], r["left"], r["left_clear"], [*r["untested"]]), ([[SCEPTER]], [], False, [R2API]))

    def test_what_is_left_is_not_held_for_a_mod_that_the_lab_turns_off(self):
        """The new scepter needs the bazaar mod early. Its new version, which is on hold, may load there, and the old one
        is off."""
        for over in (lambda taken: [LOST] if BAZAAR in taken else [],
                     lambda taken: [ERROR] if BAZAAR in taken or not self.bazaar_is_on() else []):
            self.bump({SCEPTER: "1.1.39", BAZAAR: "1.0.9"})
            self.a_bazaar_mod(writer=False)
            self.scepter_needs(self.next, BAZAAR_GUID)
            self.errors, self.taken = over, []
            code, text = self.gate("run", "--fresh")
            r = self.result()
            self.assertEqual((code, r["held"], r["left"], r["left_clear"], [*r["untested"]]),
                             (1, [[BAZAAR]], [], False, [SCEPTER]), text)
            self.assertIn("the lab turns %s off" % BAZAAR, r["untested"][SCEPTER])
            self.assertEqual(self.taken[4:], [[BAZAAR]], "a set with other mods on or off says nothing, so it costs no launch")

    def test_updates_that_cannot_be_told_apart_are_held_as_not_narrowed_down(self):
        """The old scepter has the lab turn the bazaar mod off, so neither update can be played without the other. Whether
        its old version logs the same changes nothing."""
        for name, over in (("either version", lambda taken: [LOST] if self.bazaar_is_on() else []),
                           ("the new one", lambda taken: [LOST] if BAZAAR in taken and self.bazaar_is_on() else []),
                           ("not at all", lambda taken: [ERROR] if SCEPTER in taken else [])):
            with self.subTest(name):
                self.bump({SCEPTER: "1.1.39", BAZAAR: "1.0.9"})
                self.a_bazaar_mod()
                self.scepter_needs(self.src, BAZAAR_GUID)
                self.scepter_needs(self.next)
                self.errors, self.taken = over, []
                code, text = self.gate("run", "--fresh")
                r = self.result()
                self.assertEqual((code, [sorted(g) for g in r["held"]], r["tied"], len(self.taken)),
                                 (1, [[BAZAAR, SCEPTER]], r["held"], 4), text)
                self.assertIn("not narrowed further: one of these 2", text)
                self.assertIn("at least 1 of 2 updates breaks something", text)

    def test_two_that_cannot_be_played_apart_hold_no_others(self):
        """They land in different halves, because the error names CoreLib, which goes first."""
        for needs, culprit in ((needs, culprit) for needs in (self.src, self.next) for culprit in (SCEPTER, R2API)):
            with self.subTest(culprit, needs=needs.name):
                self.bump({SCEPTER: "1.1.39", BAZAAR: "1.0.9", R2API: "5.1.6", CORELIB: "1.1.0"})
                self.a_bazaar_mod(writer=needs == self.src)
                self.scepter_needs(self.src)
                self.scepter_needs(self.next)
                self.scepter_needs(needs, BAZAAR_GUID)
                self.starts = lambda taken: [dict(ERROR, source="CoreLib", plugin=None, text="CoreLib: no hook")] * (
                    culprit in taken)
                code, text = self.gate("run", "--fresh")
                r = self.result()
                held = [BAZAAR, SCEPTER] if culprit == SCEPTER else [R2API]
                self.assertEqual((code, [sorted(g) for g in r["held"]], sorted(r["left"]), r["left_clear"], r["untested"]),
                                 (1, [held], sorted({SCEPTER, BAZAAR, R2API, CORELIB} - {*held}), True, {}), text)

    def test_an_update_that_comes_on_without_the_one_on_hold_is_left_out(self):
        """The lab has the bazaar mod off on both sides, for another reason on each. Without the new scepter its update is
        on, and what it logs then is no fault of R2API's."""
        self.bump({SCEPTER: "1.1.39", BAZAAR: "1.0.9", R2API: "5.1.6"})
        self.a_bazaar_mod(guid="a.bazaar")                                  # loads before RunPilot by its name
        self.scepter_needs(self.next, BAZAAR_GUID)
        self.errors = lambda taken: [ERROR] * (SCEPTER in taken) + [LOST] * (BAZAAR in taken and self.bazaar_is_on())
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left"], r["left_clear"], r["untested"]),
                         (1, [[SCEPTER]], [R2API], True, {BAZAAR: "the lab keeps it off"}), text)
        self.assertEqual(self.taken[4:], [[BAZAAR, SCEPTER], [R2API], [R2API]])

    def test_an_update_that_comes_on_is_left_out_of_the_search_too(self):
        """As above, and R2API is the one that breaks something: the scepter isn't held with it."""
        self.bump({SCEPTER: "1.1.39", BAZAAR: "1.0.9", R2API: "5.1.6"})
        self.a_bazaar_mod(guid="a.bazaar")
        self.scepter_needs(self.next, BAZAAR_GUID)
        self.errors = lambda taken: [dict(OTHER, source="AncientScepter")] if R2API in taken else []
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left"], r["left_clear"], r["untested"]),
                         (1, [[R2API]], [SCEPTER], True, {BAZAAR: "the lab keeps it off"}), text)

    def test_a_known_break_in_one_run_of_what_is_left_holds_it(self):
        """R2API's error comes only now and then: the short run of the search missed it."""
        self.starts = lambda taken: [ERROR] * (SCEPTER in taken) + [OTHER] * (
            R2API in taken and (SCEPTER in taken or self.taken.count(taken) == 2))
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left"], r["left_clear"]), (1, [[SCEPTER], [R2API]], [], False), text)
        self.assertIn(["0a0a0a0a"], [s["breaks"] for s in r["search"] if s["packages"] == [R2API]])
        self.assertNotIn("in one run only", text)
        self.assertNotIn("  clear", text)

    def test_a_known_break_that_comes_now_and_then_is_not_called_one_of_all_together(self):
        """R2API's error was in one run of what is left. That neither half shows it says nothing then."""
        self.bump({SCEPTER: "1.1.39", R2API: "5.1.6", CORELIB: "1.1.0"})
        self.starts = lambda taken: [ERROR] * (SCEPTER in taken) + [OTHER] * (
            SCEPTER in taken or len(taken) == 2 and self.taken.count(taken) == 2)
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, [sorted(g) for g in r["held"]], r["left"], r["exact"], r["wide"]),
                         (1, [[SCEPTER], [CORELIB, R2API]], [], False, True), text)
        self.assertIn("at least 2 of 3 updates break something", text)
        self.assertIn("not narrowed further: one of these 2", text)

    def test_an_error_once_with_all_and_once_in_what_is_left_is_a_break(self):
        self.errors = lambda taken: [ERROR] * (SCEPTER in taken) + [OTHER] * (
            R2API in taken and self.taken.count(taken) == (1 if SCEPTER in taken else 2))
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left"], r["left_clear"]), (1, [[SCEPTER], [R2API]], [], False), text)
        self.assertNotIn("in one run only", text)

    def test_an_error_in_one_run_of_what_is_left_is_told(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else [OTHER] if self.taken.count([R2API]) == 2 else []
        code, text = self.gate("run")
        r = self.result()
        self.assertEqual((code, r["held"], r["left_clear"], self.taken[4:]), (1, [[SCEPTER]], True, [[SCEPTER]] + [[R2API]] * 3),
                         text)
        self.assertEqual([[*c["once"]] for c in r["later"]], [["0a0a0a0a"]])
        self.assertIn("1 error was seen in one run only", text)

    def test_an_update_that_did_not_load_in_every_run_is_not_clear(self):
        def game(*a):
            self.unloaded = {SCEPTER} if len(self.taken) == 4 else set()
            self.make_game(*a)
        self.setup_game = game
        code, text = self.gate("run")
        self.assertEqual((code, [*self.result()["untested"]]), (0, [SCEPTER]), text)
        self.assertIn("didn't load it in every run", text)

    def test_a_hold_from_the_file_stays_one_when_the_search_cannot_begin(self):
        self.errors = lambda taken: [ERROR] if SCEPTER in taken else []
        self.gate("run", "--no-search")
        make, calls = ready.make, []

        def busy(*a, **kw):
            calls.append(a)
            if len(calls) == 5:                         # two to see what the lab has off, one for each side
                raise error
            return make(*a, **kw)
        self.patch(ready, "make", busy)
        for error, exit_code in ((profiles.ProfileError("the lab is locked by another run"), 1),
                                 (launcher.HeldRun("run x is held"), 3)):
            with self.subTest(error=error):
                calls.clear()
                code, text = self.gate("run")
                r = self.result()
                self.assertEqual((code, r["word"], len(self.taken), r["stopped"]), (exit_code, "hold", 4, str(error)), text)
                self.assertIn("  hold", text)

    def test_an_update_that_goes_with_one_the_lab_turns_off_is_taken_out_too(self):
        entries = yaml.safe_load((self.next / "mods.yml").read_text("utf-8"))
        next(e for e in entries if e["name"] == SCEPTER)["dependencies"] = [R2API + "-5.1.6"]
        fixtures.write_mods(self.next, entries)
        self.writes_outside(SCEPTER, "AncientScepter.dll", fixtures.SCEPTER_GUID, profiles_=[self.next])
        code, text = self.gate("run")
        self.assertEqual((code, self.taken), (4, []), text)
        self.assertEqual(self.result()["untested"][R2API], "it goes with %s, which can't be tested" % SCEPTER)

    def test_a_mod_that_is_off_for_no_known_reason_ends_the_gate(self):
        self.writes_outside("Fake-StartInBazaar", "StartInBazaar.dll", "fake.startinbazaar")
        fixtures.make_plugin_dll(self.next / "BepInEx" / "plugins" / SCEPTER / "AncientScepter.dll",
                                 fixtures.SCEPTER_GUID, deps=["fake.startinbazaar"])
        self.patch(profiles, "turned_off_by", lambda paths, name, package: set())
        code, text = self.gate("run")
        self.assertEqual((code, self.taken, self.result()["word"]), (4, [], "not tested"), text)
        self.assertIn("Fake-StartInBazaar off", text)

    def test_the_only_update_that_the_lab_turns_off_costs_no_launch(self):
        self.bump({SCEPTER: "1.1.39"})
        self.writes_outside(SCEPTER, "AncientScepter.dll", fixtures.SCEPTER_GUID, profiles_=[self.next])
        code, text = self.gate("run")
        self.assertEqual((code, self.taken), (4, []), text)
        self.assertIn("outside the profile", self.result()["untested"][SCEPTER])

    def test_an_update_that_the_game_never_loads_is_not_tested(self):
        self.unloaded = {SCEPTER}
        code, text = self.gate("run")
        self.assertEqual((code, [*self.result()["untested"]]), (0, [SCEPTER]), text)
        self.assertIn("the game doesn't load it", text)
        self.bump({SCEPTER: "1.1.39"})
        self.assertEqual((self.gate("run")[0], self.result()["word"]), (4, "not tested"))

    def test_a_library_without_a_plugin_is_tested_by_the_pack_around_it(self):
        self.bump({CORELIB: "1.1.0"})
        self.assertEqual((self.gate("run")[0], self.result()["untested"]), (0, {}))


class GameUpdateTests(GateTestCase):
    def played_on(self, build):
        """The pack played on a build with and without the updates, which leaves two rows for the main profile."""
        self.on_build(build)
        self.gate("run")
        del self.taken[:]

    def test_a_game_update_is_held_against_the_last_build(self):
        self.played_on("1")
        self.on_build("2")
        self.errors = lambda taken: [ERROR]
        code, text = self.gate("game")
        r = self.result()
        self.assertEqual((code, r["word"], r["game"], self.taken), (1, "hold", {"old": "1", "new": "2"}, [[], []]), text)
        self.assertNotIn("changes", r)
        self.assertEqual(r["named"], {"5ce97e12": [SCEPTER]})
        self.assertIn("hold: game build 2 breaks something: 1 new error", text)
        self.assertIn("%s: new in play, 2 of 2 runs: %s" % (SCEPTER, ERROR["text"]), text)

    def test_a_mod_that_the_new_build_no_longer_loads_is_named(self):
        self.played_on("1")
        self.on_build("2")
        self.unloaded = {SCEPTER}
        code, text = self.gate("game")
        self.assertEqual((code, self.result()["named"]), (1, {SCEPTER: [SCEPTER]}), text)
        self.assertIn("%s no longer loads" % SCEPTER, text)

    def test_a_mod_that_is_off_is_not_blamed(self):
        fixtures.make_plugin_dll(self.src / "BepInEx" / "plugins" / SCEPTER / "AncientScepter.dll",
                                 fixtures.SCEPTER_GUID, persist=True)
        self.played_on("1")
        self.on_build("2")
        self.errors = lambda taken: [ERROR]
        self.gate("game")
        self.assertEqual(self.result()["named"], {"5ce97e12": []})

    def test_a_game_update_that_breaks_nothing_is_clear(self):
        self.played_on("1")
        self.on_build("2")
        self.assertEqual((self.gate("game")[0], len(self.taken)), (0, 2))
        code, text = self.gate("game")
        self.assertEqual((code, len(self.taken)), (0, 2), "both sides are on file now")
        self.assertIn("clear: no new errors in 2 starts and 6 minutes of play on game build 2", text)

    def test_a_game_update_without_rows_from_before_is_not_tested(self):
        code, text = self.gate("game")
        self.assertEqual((code, self.taken, self.result()["word"]), (4, [], "not tested"), text)
        self.assertIn("the next game update needs a gate run on this build", text)
        self.played_on("1")
        self.assertEqual((self.gate("game")[0], self.taken), (4, []), "runs on this build are no runs from before")

    def test_rows_of_another_pack_do_not_count(self):
        self.played_on("1")
        fixtures.put(self.src / "BepInEx" / "patchers" / "Mentalize-SomePatch" / "SomePatch.dll", b"MZ a new build")
        self.on_build("2")
        self.assertEqual((self.gate("game")[0], self.taken), (4, []))

    def test_a_file_that_came_to_the_main_profile_makes_another_pack(self):
        """The lab profile still holds the pack without updates from the last call, so nothing else has it built again."""
        self.played_on("1")
        self.on_build("2")
        new = self.src / "BepInEx" / "plugins"
        for file in (new / R2API / "Second.dll", new / "Mentalize-NewPatch" / "New.dll"):
            with self.subTest(file.name):
                self.assertEqual(self.gate("game")[0], 0)
                del self.taken[:]
                fixtures.put(self.src / "BepInEx" / "config" / "New.cfg", b"a setting is no part of the pack")
                code, text = self.gate("game")
                self.assertEqual((code, self.taken), (0, []), "nothing changed yet")
                self.assertNotIn("rebuilt it", text)
                fixtures.put(file, b"MZ new")
                code, text = self.gate("game")
                self.assertEqual((code, self.taken, self.result()["word"]), (4, [], "not tested"), text)
                file.unlink()

    def test_one_run_on_the_last_build_is_not_a_side(self):
        self.played_on("1")
        ages = iter("01")
        self.rewrite_ledger(lambda r: dict(r, build=next(ages)) if r["side"] == "before" else None)
        self.on_build("2")
        self.assertEqual((self.gate("game")[0], self.taken), (4, []))

    def test_the_newest_build_with_two_runs_is_the_one_from_before(self):
        self.played_on("1")
        rows = [r for r in gate.rows(self.P) if r["side"] == "before"]
        for build in ("0", "5"):
            for r in rows[:1 if build == "5" else 2]:
                gate.record(self.P, dict(r, run="%s-%s" % (r["run"], build), build=build))
        self.on_build("6")
        self.gate("game")
        self.assertEqual(self.result()["game"], {"old": "0", "new": "6"}, "the last that was put on file")

    def test_rows_from_another_runpilot_build_count_and_are_noted(self):
        self.played_on("1")
        self.rewrite_ledger(lambda r: dict(r, runpilot="older"))
        self.on_build("2")
        code, text = self.gate("game")
        self.assertEqual((code, len(self.taken)), (0, 2), text)
        self.assertIn("another RunPilot build", text)

    def test_a_pack_that_does_not_start_on_the_new_build_is_held(self):
        self.played_on("1")
        self.on_build("2")
        self.fails = lambda taken: self.dead()
        code, text = self.gate("game")
        self.assertEqual((code, self.result()["comparison"]["no_start"]), (1, True), text)
        self.assertIn("the pack doesn't start on the new build", text)

    def test_a_game_that_is_updated_again_meanwhile_is_not_tested(self):
        self.played_on("1")
        self.on_build("2")
        self.at_launch[1] = lambda: self.on_build("3")
        code, text = self.gate("game")
        self.assertEqual(code, 4, text)
        self.assertIn("the game was updated meanwhile", text)

    def test_an_unknown_profile_is_refused(self):
        self.assertEqual(self.gate("game", "--source", "Nope")[0], 2)


class IgnoreTests(GateTestCase):
    def test_an_ignored_error_no_longer_holds_an_update(self):
        self.errors = lambda taken: [ERROR] if taken else []
        self.assertEqual(self.gate("run", "--no-search")[0], 1)
        del self.taken[:]
        code, text = self.gate("ignore", "5ce97e12", "--why", "it only writes to the log")
        self.assertEqual(code, 0, text)
        self.assertIn(ERROR["text"], text, "so that the owner sees which one it is")
        code, text = self.gate("run")
        self.assertEqual((code, self.result()["word"], self.taken), (0, "clear", []), text)
        self.assertIn("1 known harmless error ignored", text)

    def test_ignore_needs_a_reason_and_a_known_signature(self):
        self.errors = lambda taken: [ERROR] if taken else []
        self.gate("run", "--no-search")
        for argv in (["5ce97e12"], ["5ce97e12", "--why", "  "], ["ffffffff", "--why", "noise"], ["--why", "noise"]):
            with self.subTest(argv):
                self.assertEqual(self.gate("ignore", *argv)[0], 2)
        self.assertEqual(gate.ignored(self.P), {})

    def test_only_ignore_takes_a_signature(self):
        code, text = self.gate("run", "5ce97e12")
        self.assertEqual((code, self.taken), (2, []), text)


class OtherGameTests(GateTestCase):
    def test_the_gate_refuses_a_game_it_has_no_pack_for(self):
        # Its pack, scenarios/pack-boot.yaml, is Risk of Rain 2's: another game must not get that gate in its place.
        for argv, env in ((["--game", "repo", "gate", "plan"], {}), (["gate", "plan"], {"RUNPILOT_GAME": "repo"})):
            with self.subTest(argv=argv, env=env):
                out = io.StringIO()
                with mock.patch.dict(os.environ, {**fixtures.world_env(self.tmp), **env}):
                    code = cli.main(argv, out=out)
                self.assertEqual(code, 2, out.getvalue())
                self.assertIn("plays Risk of Rain 2's pack", out.getvalue())
        self.assertEqual(self.taken, [])


class ScenarioTests(unittest.TestCase):
    def test_the_gate_plays_what_the_pack_scenario_plays(self):
        there = scenario.Scenario.load(Path(__file__).resolve().parents[2] / "scenarios" / "pack-boot.yaml")
        here = gate_run.build_scenario("Default", None, gate.PLAY_S)
        for field in ("profile", "run", "fresh", "phases", "checks", "start"):
            self.assertEqual(getattr(here, field), getattr(there, field), field)
        take = {"from": "Updates", "packages": ["O-A"]}
        self.assertEqual(gate_run.build_scenario("Default", take, 10).profile["take"], take)

    def test_two_markers_are_the_same_pack_but_for_the_named_packages(self):
        def marker(version="1", dll="aa", other="bb", off="off"):
            return {"packages": {"O-A": version, "O-B": "1"}, "toggles": {"plugins/O-A": off, "plugins/O-B": "off"},
                    "files": {"BepInEx/plugins/O-A/A.dll": dll, "BepInEx/plugins/O-B/B.dll": other, "winhttp.dll": "w"}}
        same = gate_run.same_base
        self.assertTrue(same(marker(), marker(version="2", dll="cc", off="on"), ["O-A"]))
        self.assertFalse(same(marker(), marker(version="2"), ["O-B"]))
        self.assertFalse(same(marker(), marker(other="cc"), ["O-A"]))


if __name__ == "__main__":
    unittest.main()
