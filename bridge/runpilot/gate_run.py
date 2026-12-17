"""`rp gate`: plays the whole mod pack in the lab without and with the updates that wait in a second mod-manager profile,
says whether they break it, and searches for the one that does. After an update of the game it plays the pack as it is,
against the runs on file from the build before. gate.py has the rules; this is what starts the games.

Both mod-manager profiles are only read. The pack with updates is the main profile with nothing but the updated packages
taken from the other one, so that a patch of the owner's own is in both. One lab profile, gate, is built again for each
set of updates. Every game's row goes on file as soon as it is graded, so a gate that was stopped half way goes on where
it left off.
"""

import os
import shutil
from contextlib import suppress

import yaml

from . import config, gate, jsonio, lab, launcher, profiles, ready, rounds, scenario

PROFILE = "gate"
DEFAULT_SOURCE, DEFAULT_UPDATES = "Default", "Updates"
SPARE_GB = 5
SHORT_S = 10                   # game seconds of play when the break shows at the start already
MAX_SEARCH = 8                 # launches for the search
MOST = 2 * gate.RUNS + 1       # launches without a search: both sides, and a third run for an error that came once
CODES = {"clear": 0, "hold": 1, "not tested": 4}
HELD = 3
NO_LAUNCH = (launcher.LaunchError, lab.LabError, profiles.ProfileError)


class Refused(Exception):
    """The gate can't begin. Nothing was built or played."""


class _Over(Exception):
    """Nothing more may be played. held: because a run waits for the owner's decision."""

    def __init__(self, why, held=False):
        super().__init__(why)
        self.held = held


def build_scenario(source, take, play_s):
    """What every run of the gate plays, as scenarios/pack-boot.yaml has it, on the profile source with the packages of
    take, {"from", "packages"} or None."""
    profile = {"name": PROFILE, "kind": "mirror", "source": source}
    if take:
        profile["take"] = take
    return scenario.Scenario.parse(yaml.safe_dump({
        "name": PROFILE, "profile": profile, "fresh": True,
        "run": {"survivor": "CommandoBody", "seed": 7, "stage": "bazaar", "pod": False, "difficulty": "Easy",
                "level": "L0", "god": "master"},
        "phases": {"play": [
            {"call": {"command": "stage.set", "args": {"scene": "golemplains"}}},
            {"wait": {"seconds": 2}},
            {"teleport": {"pos": [-5.8, -142.3, 95.4], "yaw": 0}},         # where the seed starts a run differs by pack
            {"mark": "start"},
            {"autopilot": {"until": {"seconds": play_s}, "loot": "near", "speed": 1, "timeout_s": max(600, 3 * play_s)}}]},
        "checks": {"all": [{"saves_unchanged": {}}, {"single_player": {}}, {"pc_untouched": {}}]},
    }, sort_keys=False, allow_unicode=True), PROFILE + ".yaml")


def plan(paths, source=DEFAULT_SOURCE, updates=DEFAULT_UPDATES, play_s=gate.PLAY_S, fresh=False):
    """What run would do, without building or launching anything: the changes, the groups that go together, the most
    launches it needs before a search, and the GB it needs and has on the lab's disk."""
    found, groups = _read(paths, source, updates)
    needs, free = _room(paths, source)
    return {"changes": found._asdict(), "groups": [list(g) for g in groups], "launches": MOST if found.updates else 0,
            "gb": needs, "free_gb": free, "play": play_s, "fresh": fresh}


def run(paths, source=DEFAULT_SOURCE, updates=DEFAULT_UPDATES, play_s=gate.PLAY_S, fresh=False, search=True,
        max_search=MAX_SEARCH, say=None):
    """Plays the gate. Returns (result, exit code); the result is in <lab>\\gate\\<id>\\gate.json as well, written again
    after every launch. Raises Refused, or what the first build says, when it can't begin."""
    found, groups = _read(paths, source, updates)
    if not found.updates and not found.untakeable:
        return {"word": "no updates", "why": "%s has nothing newer than %s" % (updates, source),
                "changes": found._asdict(), "launches": 0}, 0
    _need_room(paths, source)
    return _Gate(paths, source, updates, play_s, fresh, say or (lambda text: None), found, groups).run(search, max_search)


def game(paths, source=DEFAULT_SOURCE, play_s=gate.PLAY_S, fresh=False, say=None):
    """Plays the main profile on the build of the game there is now and holds it against its runs on file from the build
    before, which can't be started any more. The result is as run's, with game, {"old", "new"}, and named, {what broke:
    the packages that the error names}, in place of the changes. There is no search, since no mod changed."""
    _there(paths, source)
    _need_room(paths, source)
    return _Gate(paths, source, None, play_s, fresh, say or (lambda text: None), gate.Changes({}, {}, {}, []), []).game()


def same_base(before, after, names):
    """Whether two markers hold the same pack but for the packages in names."""
    names = {n.casefold() for n in names}

    def rest(marker):
        return [{k: v for k, v in (marker.get(part) or {}).items() if str(of(k)).casefold() not in names}
                for part, of in (("packages", str), ("files", profiles.package_of), ("toggles", _toggled))]
    return rest(before) == rest(after)


def _toggled(path):
    return path.split("/")[1] if "/" in path else None


def _off(marker):
    return {_toggled(path) for path, state in (marker.get("toggles") or {}).items() if state == "off"}


def _there(paths, *names):
    there = sorted(p.parent.name for p in paths.tmm_profiles.glob("*/mods.yml"))
    for name in names:
        try:
            profiles._source_dir(paths, name)
        except profiles.ProfileError as e:
            raise Refused("%s; there are %s. The updates profile is a copy of the main one, made in the mod manager, in "
                          "which you press Update all" % (e, ", ".join(there) or "none")) from None


def _read(paths, source, updates):
    """(changes, groups) of the two mod-manager profiles."""
    _there(paths, source, updates)
    if source.casefold() == updates.casefold():
        raise Refused("the updates have to be in another mod-manager profile than the main one")
    mods, next_mods = (profiles.read_mods(paths.tmm_profiles / name) for name in (source, updates))
    found = gate.changes(mods, next_mods, lambda name: profiles.own_folder(paths.tmm_profiles / updates, name))
    return found, gate.groups(found, mods, next_mods)


def _room(paths, source):
    """(needed, free) GB on the lab's disk. A lab profile is built next to the one it replaces."""
    size = 0
    for folder, _, names in os.walk(paths.tmm_profiles / source):
        for name in names:
            with suppress(OSError):
                size += os.path.getsize(os.path.join(folder, name))
    spot = next(p for p in (paths.lab_root, *paths.lab_root.parents) if p.exists())
    return 2 * size / 1e9 + SPARE_GB, shutil.disk_usage(spot).free / 1e9


def _need_room(paths, source):
    needs, free = _room(paths, source)
    if free < needs:
        raise Refused("the gate needs %.1f GB on the lab's disk, and %.1f GB are free" % (needs, free))


def _flat(groups):
    return [name for group in groups for name in group]


class _Gate:
    def __init__(self, paths, source, updates, play_s, fresh, say, found, groups):
        self.paths, self.source, self.updates, self.play_s = paths, source, updates, play_s
        self.fresh, self.say, self.found, self.groups = fresh, say, found, groups
        self.ignore = gate.ignored(paths)
        self.mine = []                    # the rows of the games this gate played
        self.base = None                  # the marker of the pack without updates
        self.budget = None                # launches left for the search, None outside it
        when = rounds.now()
        self.today = when.date().isoformat()
        root, stamp, n = paths.lab_root / "gate", when.strftime("%Y%m%d-%H%M%S"), 1
        name = stamp
        while (root / name).exists():
            n += 1
            name = "%s-%d" % (stamp, n)
        self.file = root / name / "gate.json"
        self.result = {
            "id": name, "at": when.isoformat(timespec="seconds"), "source": source, "updates_from": updates,
            "play": play_s, "changes": found._asdict(), "before": [], "after": [], "before_from": None, "search": [],
            "comparison": None, "later": [], "word": None, "why": None, "untested": {}, "held": [], "left": [],
            "exact": True, "wide": False, "left_clear": False, "left_why": None, "stopped": None, "launches": 0,
            "notes": list(found.notes)}

    def run(self, search, max_search):
        return self._ended(lambda: self._decide(search, max_search))

    def game(self):
        del self.result["changes"], self.result["updates_from"]
        self.result.update(game={"old": None, "new": self._game_build()}, named={})
        return self._ended(self._decide_game)

    def _ended(self, decide):
        held = False
        try:
            decide()
        except _Over as e:
            held = e.held
            self._stopped(str(e))
        except NO_LAUNCH as e:
            if not self.mine:
                raise
            self._stopped(str(e))
        return self.result, HELD if held else CODES[self.result["word"]]

    def _stopped(self, why):
        """The gate ends with what it has: a break that was found is still one."""
        self._put(stopped=why)
        if self.result["word"] != "hold":
            self._put(word="not tested", why=why)

    def _put(self, **found):
        self.result.update(found)
        target = config.assert_writable(self.paths, self.file)
        target.parent.mkdir(parents=True, exist_ok=True)
        jsonio.write_atomic(target, self.result)

    # --- the two sides ---

    def _decide_game(self):
        marker = self._build(())[1]
        off, pack, builds = _off(marker), gate.pack_of(marker), self.result["game"]
        before = gate.last_build(gate.rows(self.paths), pack, builds["new"], self.play_s)
        if not before:
            self._put(word="not tested", why="no two runs of this pack on an earlier build of the game are on file; the "
                                             "next game update needs a gate run on this build")
            return
        builds["old"] = before[0]["build"]
        if before[0]["runpilot"] != gate.runpilot_of(marker):
            self.result["notes"].append("the runs on the old build were played with another RunPilot build")
        for row in reversed(before):
            self._list("before", (), row)
        after, c = self._against(before, ())
        self._judge(before, after, c, off)
        there = [name for name in marker["packages"] if name not in off]
        self._put(named={**{sig: gate.named(rec, there) for sig, rec in [*c.new.items(), *c.louder.items()]},
                         **{name: [name] for name in c.lost}})

    def _decide(self, search, max_search):
        off = _off(self._build(())[1]) if self.found.updates else set()
        if all(name in off for name in self.found.updates):
            self._judge([], [], gate.compare([], []), off)
            return
        before = []
        for row in self._runs("before", ()):
            before.append(row)
            if not gate.complete(row):                         # there is nothing to hold the updates against
                self._judge(before, [], gate.compare(before, []), off)
                return
        groups = self._testable(off)
        if not groups:
            self._judge(before, [], gate.compare(before, []), off)
            return
        after, c = self._against(before, _flat(groups))
        if gate.broke(c) and any(r["at"][:10] < self.today for r in before):
            self.say("the runs without the updates are from an earlier day, so one is played again before a mod is named")
            before.append(self._play(*self._build(()), "before", (), self.play_s))
            c = gate.compare(before, after, self.ignore)
        if self._judge(before, after, c, off) == "hold":
            self._search(before, c, groups, off, search, max_search)

    def _judge(self, before, after, c, off):
        found = gate.judge(before, after, c, self.found, off, game="game" in self.result)
        self._put(comparison=c._asdict(), **found,
                  before_from=min((r["at"] for r in self.result["before"] if r["on_file"]), default=None))
        return found["word"]

    def _list(self, side, names, row):
        """Puts a row that counts into the result, once: with its side, or with the search and the packages it had."""
        entry = {k: row[k] for k in ("run", "set", "at", "reached", "why", "dropped", "runpilot", "build")}
        entry["on_file"] = row["run"] not in {r["run"] for r in self.mine}
        if self.budget is not None:
            side, entry = "search", dict(entry, packages=[*names], breaks=[])
        if row["run"] not in {r["run"] for r in self.result[side]}:
            self.result[side].append(entry)

    def _showed(self, row, c):
        """What of c a run of the search showed, which its entry in the result gets."""
        seen = gate.shown_in(c, row)
        next(r for r in self.result["search"] if r["run"] == row["run"])["breaks"] = seen
        return seen

    def _testable(self, off):
        """The groups to test: not one with an update that the lab turns off and its old version doesn't need that."""
        groups = self.groups
        while groups:
            turned = _off(self._build(_flat(groups))[1]) - off
            out = [g for g in groups if turned & set(g)]
            if not out:
                break
            for name in _flat(out):
                self.found.untakeable[name] = (
                    "the new version may write outside the profile, so the lab turns it off" if name in turned
                    else "it goes with %s, which the lab turns off" % ", ".join(sorted(turned)))
            groups = [g for g in groups if g not in out]
        return groups

    def _against(self, before, names):
        """(rows, comparison) for the pack with these packages taken. An error that showed in one run of two gets a
        third one."""
        rows = [*self._runs("after", names)]
        c = gate.compare(before, rows, self.ignore)
        if c.once and all(map(gate.complete, rows)):
            rows = [*self._runs("after", names, gate.RUNS + 1)]
            c = gate.compare(before, rows, self.ignore)
        return rows, c

    # --- which update did it ---

    def _search(self, before, c, groups, off, wanted, most):
        """Narrows the break down to the updates to hold, and plays what is left of them in full. Only that makes the
        rest clear."""
        idle = [g for g in groups if all(name in off for name in g)]        # in the pack, and never loaded
        groups = [g for g in groups if g not in idle]
        self._put(held=[_flat(groups)], exact=len(groups) == 1, wide=len(groups) > 1)
        if len(groups) == 1 or not wanted:
            return
        self.budget, held = most, []
        try:
            while groups and gate.broke(c):
                groups.sort(key=lambda g: not self._is_named(g, c))
                got = gate.split(groups, lambda some: self._shows(c, _flat([*some, *idle])))
                held, groups = held + [_flat(part) for part in got.held], got.left
                self._put(held=held, left=_flat(groups), exact=got.exact, wide=got.wide)
                if not groups or not got.exact:
                    return
                rows, c = self._against(before, _flat([*groups, *idle]))
                for row in rows:
                    self._showed(row, c)
                if gate.broke(c):                              # so all of what is left is on hold until it is narrowed down
                    self._put(later=[*self.result["later"], c._asdict()], held=held + [_flat(groups)], left=[],
                              wide=len(groups) > 1)
                elif not all(map(gate.complete, rows)):
                    return
            self._put(left_clear=True, left_why=gate.played(rows))
        except gate.Spent:
            return

    def _is_named(self, group, c):
        return any(name in c.lost for name in group) or any(
            gate.named(rec, group) for rec in [*c.new.values(), *c.louder.values()])

    def _shows(self, c, names):
        """Whether the pack with these packages taken has a break of c. One run says so; it takes as many as a side has
        to say no, or a short one when all of it was there at the start. A louder error is counted over the whole run."""
        short = not c.louder and all(rec["where"] == "boot" for rec in c.new.values())
        want, play_s = (1, min(SHORT_S, self.play_s)) if short else (gate.RUNS, self.play_s)
        for row in self._runs("after", names, want, play_s):
            if self._showed(row, c):
                return True
            if not gate.complete(row):
                self.say("that run proves nothing about its updates, so the search ends here: %s" % row["why"])
                raise gate.Spent()
        return False

    # --- one lab profile and its games ---

    def _build(self, names, play_s=None):
        """(scenario, marker): the lab profile with these packages taken."""
        take = {"from": self.updates, "packages": [*names]} if names else None
        sc = build_scenario(self.source, take, play_s or self.play_s)
        ready.make(self.paths, sc, self.say)
        if any(p.startswith("source profile changed:") for p in profiles.verify(self.paths, PROFILE)[1]):
            with ready._lab_held(self.paths, PROFILE):
                profiles.create(self.paths, PROFILE, "mirror", self.source, [], replace=True, take=take)
            self.say("the mod-manager profile changed since profile %s was built; rebuilt it" % PROFILE)
        marker = profiles.marker_of(self.paths, PROFILE)
        if self.base is None:
            self.base = marker
        elif not same_base(self.base, marker, names):
            raise _Over("the main profile changed while the gate ran")
        new = dict({name: pair[1] for name, pair in self.found.updates.items()}, **self.found.added)
        if (marker.get("take") or {}).get("packages", {}) != {name: new[name] for name in names}:
            raise _Over("the updates profile changed while the gate ran")
        return sc, marker

    def _runs(self, side, names, want=gate.RUNS, play_s=None):
        """want rows for the pack with these packages taken, one by one: the complete ones on file first, then a launch
        for each that is missing."""
        play_s = play_s or self.play_s
        sc, marker = self._build(names, play_s)
        wanted = gate.pack_of(marker), self._game_build(), gate.runpilot_of(marker), play_s
        on_file = gate.stand_ins(self.mine if self.fresh else gate.rows(self.paths), wanted, want)
        for row in on_file:
            self._list(side, names, row)
            yield row
        for _ in range(want - len(on_file)):
            yield self._play(sc, marker, side, names, play_s)

    def _play(self, sc, marker, side, names, play_s):
        """One launch: its row, which is on file by then."""
        if self.budget is not None:
            if self.budget < 1:
                self.say("the search has no launch left")
                raise gate.Spent()
            self.budget -= 1
        build, job = self._game_build(), rounds.Job(sc)
        _, over = rounds.play(self.paths, [job], fresh=True, say=self.say)
        if job.rs is None:
            raise _Over(job.refused or over)
        vr = job.rs["variants"][-1]
        row = gate.facts(vr, marker, build, play_s, side, job.rs["set_id"], job.rs["created"])
        gate.record(self.paths, row)
        self.mine.append(row)
        self._list(side, names, row)
        self._put(launches=self.result["launches"] + 1)
        if job.rs["held"]:
            run_id = job.rs["held"]["run_id"]
            raise _Over("Steam's cloud copy changed during the run, so run %s is held for your decision; rp stop %s --yes "
                        "ends it" % (run_id, run_id), held=True)
        if over is None and vr.get("launch_stop"):
            over = rounds.settle(self.paths, vr["launch_stop"]["runId"], self.say)
        if over is not None:
            raise _Over(over)
        return row

    def _game_build(self):
        return (launcher.app_state(self.paths) or {}).get("buildid")
