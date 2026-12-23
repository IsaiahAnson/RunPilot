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
APART = "without the updates on hold: "               # begins the reason why one that is left wasn't tested
NO_LAUNCH = (launcher.LaunchError, lab.LabError, profiles.ProfileError)


class Refused(Exception):
    """The gate can't begin. Nothing was built or played."""


class _Over(Exception):
    """Nothing more may be played. held: because a run waits for the owner's decision."""

    def __init__(self, why, held=False):
        super().__init__(why)
        self.held = held


def steps(play_s):
    """What every run of the gate plays, as scenarios/pack-boot.yaml has it."""
    return {
        "run": {"survivor": "CommandoBody", "seed": 7, "stage": "bazaar", "pod": False, "difficulty": "Easy",
                "level": "L0", "god": "master"},
        "phases": {"play": [
            {"call": {"command": "stage.set", "args": {"scene": "golemplains"}}},
            {"wait": {"seconds": 2}},
            {"teleport": {"pos": [-5.8, -142.3, 95.4], "yaw": 0}},         # where the seed starts a run differs by pack
            {"mark": "start"},
            {"autopilot": {"until": {"seconds": play_s}, "loot": "near", "speed": 1, "timeout_s": max(600, 3 * play_s)}}]}}


def build_scenario(source, take, play_s):
    """Those steps on the profile source with the packages of take, {"from", "packages"} or None."""
    profile = {"name": PROFILE, "kind": "mirror", "source": source}
    if take:
        profile["take"] = take
    return scenario.Scenario.parse(yaml.safe_dump({
        "name": PROFILE, "profile": profile, "fresh": True, **steps(play_s),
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
    """Whether two markers hold the same pack but for the packages in names. What is off doesn't count: the lab decides
    that from the files, and an update can have it turn another mod off."""
    names = {n.casefold() for n in names}

    def rest(marker):
        return [{k: v for k, v in (marker.get(part) or {}).items() if str(of(k)).casefold() not in names}
                for part, of in (("packages", str), ("files", profiles.package_of))]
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


class _Unlike(Exception):
    """The lab has these mods on or off with a set of the updates otherwise than in the runs to compare with."""


class _Gate:
    def __init__(self, paths, source, updates, play_s, fresh, say, found, groups):
        self.paths, self.source, self.updates, self.play_s = paths, source, updates, play_s
        self.fresh, self.say, self.found, self.groups = fresh, say, found, groups
        self.ignore = gate.ignored(paths)
        self.mine = []                    # the rows of the games this gate played
        self.base = None                  # the marker of the pack without updates
        self.without = set()              # what the lab has off in it
        self.full = None                  # what it has off with all updates that can be tested, None until that is known
        self.builds = None                # the builds of the game and of RunPilot that all of it is played on
        self.plugged = set()              # the packages of the changes that have a plugin
        self.turned = {}                  # {the updates of a set that wasn't played: the mods the lab turned on or off}
        self.early = {}                   # {such a mod: it and the packages that load it before RunPilot, old or new}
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
            "exact": True, "wide": False, "tied": [], "left_clear": False, "left_why": None, "stopped": None, "launches": 0,
            "notes": list(found.notes)}

    def run(self, search, max_search):
        return self._ended(lambda: self._decide(search, max_search))

    def game(self):
        del self.result["changes"], self.result["updates_from"]
        self.result.update(game={"old": None, "new": None}, named={})
        return self._ended(self._decide_game)

    def _ended(self, decide):
        held = False
        try:
            decide()
        except _Over as e:
            held = e.held
            self._stopped(str(e))
        except NO_LAUNCH as e:
            if self.result["word"] is None and not self.mine:
                raise
            held = isinstance(e, launcher.HeldRun)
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
        builds["new"] = self.builds[0]
        before = gate.last_build(gate.rows(self.paths), pack, builds["new"], self.play_s, gate.plays_of(steps(self.play_s)))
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
        groups, off = self._testable() if self.found.updates else ([], set())
        names = _flat(groups)
        if all(name in off for name in self.found.updates if name in names):
            self._judge([], [], gate.compare([], []), off)
            return
        self.plugged = {name for name in names if profiles.has_plugin(self.paths.tmm_profiles / self.updates, name)}
        before = []
        for row in self._runs("before", ()):
            before.append(row)
            if not gate.complete(row):                         # there is nothing to hold the updates against
                self._judge(before, [], gate.compare(before, []), off)
                return
        after, c = self._against(before, names)
        if gate.broke(c) and any(r["at"][:10] < self.today for r in before):
            self.say("the runs without the updates are from an earlier day, so one is played again before a mod is named")
            before.append(self._play(*self._build(()), "before", (), self.play_s))
            c = gate.compare(before, after, self.ignore)
        if self._judge(before, after, c, off) == "hold":
            self._search(before, c, groups, off, search, max_search)

    def _judge(self, before, after, c, off):
        found = gate.judge(before, after, c, self.found, off, self.plugged, game="game" in self.result)
        self._put(comparison=c._asdict(), duplicates=gate.duplicates(before, after), **found,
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

    def _showed(self, row, *breaks):
        """What of these comparisons a run of the search showed, which its entry in the result gets."""
        seen = [what for c in breaks for what in gate.shown_in(c, row)]
        entry = next(r for r in self.result["search"] if r["run"] == row["run"])
        entry["breaks"] = [*dict.fromkeys(entry["breaks"] + seen)]
        return seen

    def _testable(self):
        """(the groups to test, the packages that are off with and without them)."""
        self.without = _off(self._build(())[1])
        groups, _, why = self._alike(self.groups)
        self.found.untakeable.update(why)
        return groups, self.without & (self.without if self.full is None else self.full)

    def _turned(self, names, off):
        """(which of names the lab has on or off otherwise than with all updates, which others otherwise than without any)
        when off are the packages it has off with these taken. Before the first is known, an update that is on counts as
        one to test, whatever it was before."""
        own = off - self.without if self.full is None else off ^ self.full
        return own & {*names}, (off ^ self.without) - {*names}

    def _alike(self, groups, idle=()):
        """(the groups to test, those of idle that stay in the pack, {name: why not} for the other groups). The lab turns
        mods on and off by itself, and a pack that differs in that from the ones to compare with can break or mend by it.
        So a group isn't tested when that happens because of it. idle: groups in the pack that never load; one that would
        now is left out. The first call finds what is off with all updates."""
        untested, idle = {}, [*idle]
        while groups:
            names = _flat([*groups, *idle])
            off = _off(self._build(names)[1])
            own, others = self._turned(names, off)
            if not own and not others:
                self.full = off if self.full is None else self.full
                return groups, idle, untested
            awake = [g for g in idle if own & {*g}]
            if awake:
                idle = [g for g in idle if g not in awake]
                continue
            why = {name: "the new version may write outside the profile, so the lab turns it off" if self.full is None
                   else "the lab keeps it %s" % ("off" if name in off else "on") for name in own}
            self._blame(why, others & off, "turns %s off")
            if others - off:                                   # on, and off without updates: an old version needs it early
                self._build(())
                self._blame(why, others - off, "leaves %s on")
            out = [g for g in groups if set(g) & why.keys()]
            if not out:
                raise _Over("with these updates the lab turns %s, and nothing says which of them does it" % ", ".join(
                    "%s %s" % (name, "off" if name in off else "on") for name in sorted(own | others)))
            for group in out:
                for name in group:
                    untested[name] = why.get(name) or "it goes with %s, which can't be tested" % ", ".join(
                        sorted(set(group) & why.keys()))
            groups = [g for g in groups if g not in out]
        return [], idle, untested

    def _blame(self, why, names, does):
        """Adds the packages that names load early for, in the profile as it is, to why."""
        for name in sorted(names):
            for cause in profiles.turned_off_by(self.paths, PROFILE, name):
                why.setdefault(cause, "with this update the lab " + does % name)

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
        every = _flat(groups)
        idle = [g for g in groups if all(name in off for name in g)]        # in the pack, and never loaded
        groups = [g for g in groups if g not in idle]
        self._put(held=[_flat(groups)], exact=len(groups) == 1, wide=len(groups) > 1)
        if len(groups) == 1 or not wanted:
            return
        self.budget, held, known, once, sure = most, [], [c], {*c.once}, True
        try:
            while True:
                groups.sort(key=lambda g: not self._is_named(g, c))
                got = gate.split(groups, lambda some: self._shows(c, some, idle, sure),
                                 lambda parts, *halves: self._tied(every, parts, halves))
                held, groups = held + [_flat(part) for part in got.held], got.left
                self._put(held=held, left=_flat(groups), exact=got.exact, wide=got.wide,
                          tied=self.result["tied"] + [_flat(part) for part in got.tied])
                if not groups or not got.exact:
                    return
                groups, idle, why = self._alike(groups, idle)
                self._not_alone(_flat(groups), why)
                if not groups:
                    return
                rows, now = self._against(before, _flat([*groups, *idle]))
                twice = {sig: rec for sig, rec in now.once.items() if sig in once}          # so in two runs with updates
                once |= now.once.keys()
                now = now._replace(new={**now.new, **twice},
                                   once={sig: rec for sig, rec in now.once.items() if sig not in twice})
                if gate.broke(now) or now.once:
                    self._put(later=[*self.result["later"], now._asdict()])
                known = [now, *known] if gate.broke(now) else known
                for row in rows:
                    self._showed(row, *known)
                again = [k for k in known if any(gate.shown_in(k, row) for row in rows)]
                if not again:
                    break
                c = again[0]                                   # so all of what is left is on hold until it is narrowed down
                sure = sum(bool(gate.shown_in(c, row)) for row in rows) >= gate.RUNS
                self._put(held=held + [_flat(groups)], left=[], wide=len(groups) > 1)
            if all(map(gate.complete, rows)):
                self._not_alone(_flat(groups), gate.idle(_flat(groups), before, rows, self.full, self.plugged))
                self._put(left_clear=bool(self.result["left"]), left_why=gate.played(rows))
        except gate.Spent:
            return

    def _tied(self, every, parts, halves):
        """parts, with those put together that the lab can't have apart: one has a mod that the lab turned on or off in
        one of the halves, and the others load it early, in their old version or the new one. every: all updates tested."""
        for name in sorted({name for some in halves for name in self.turned.get(tuple(_flat(some)), ())}):
            if name not in self.early:
                self.early[name] = {name}
                for names in ((), every):
                    self._build(names)
                    self.early[name] |= profiles.turned_off_by(self.paths, PROFILE, name)
            hit = [part for part in parts if self.early[name] & {*_flat(part)}]
            if len(hit) > 1:
                parts = [[g for part in hit for g in part], *(part for part in parts if part not in hit)]
        return parts

    def _not_alone(self, left, why):
        """Puts what is left into the result without the updates in why, which can't be tested apart from those on hold:
        a run that they took no part in doesn't make them clear."""
        untested = {**{name: APART + text for name, text in why.items()}, **self.result["untested"]}
        self._put(left=[name for name in left if name not in untested], untested=untested)

    def _is_named(self, group, c):
        return any(name in c.lost for name in group) or any(
            gate.named(rec, group) for rec in [*c.new.values(), *c.louder.values()])

    def _shows(self, c, some, idle, sure):
        """Whether the pack with these groups taken has a break of c, or None when the lab has other mods on or off with
        them, or when c comes only now and then, so that a run without it says nothing (not sure). A group that is idle
        otherwise and would load now is left out. One run says so; it takes as many as a side has to say no, or a short one when all of it was there at the
        start. A louder error is counted over the whole run."""
        short = not c.louder and all(rec["where"] == "boot" for rec in c.new.values())
        want, play_s = (1, min(SHORT_S, self.play_s)) if short else (gate.RUNS, self.play_s)
        names = _flat([*some, *idle])
        try:
            for row in self._runs("after", names, want, play_s):
                if self._showed(row, c):
                    return True
                if not gate.complete(row):
                    self.say("that run proves nothing about its updates, so the search ends here: %s" % row["why"])
                    raise gate.Spent()
        except _Unlike as e:
            turned, = e.args
            asleep = [g for g in idle if not turned & {*g}]
            if len(asleep) < len(idle):
                return self._shows(c, some, asleep, sure)
            self.turned[tuple(_flat(some))] = turned
            self.say("the lab has other mods on or off with only these updates, so they aren't played: %s" % ", ".join(names))
            return None
        return False if sure else None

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
        self._same_builds(marker)
        return sc, marker

    def _same_builds(self, marker):
        """Ends the gate when the game or RunPilot is another build than the one it began with: what the two sides and the
        search say belongs together only on one."""
        now = self._game_build(), gate.runpilot_of(marker)
        self.builds = self.builds or now
        for had, has, what in zip(self.builds, now, ("the game was updated", "RunPilot's build changed")):
            if had != has:
                raise _Over("%s meanwhile" % what)

    def _runs(self, side, names, want=gate.RUNS, play_s=None):
        """want rows for the pack with these packages taken, one by one: the complete ones on file first, then a launch
        for each that is missing."""
        play_s = play_s or self.play_s
        sc, marker = self._build(names, play_s)
        turned = set().union(*self._turned(names, _off(marker))) if self.budget is not None else ()
        if turned:
            raise _Unlike(turned)
        wanted = gate.pack_of(marker), *self.builds, play_s, gate.plays_of(steps(play_s))
        # Only a short search for a start-up break can take a full run in its place. Both keys must
        # still agree on the pack, builds and the gate's steps for their respective play lengths.
        whole = None
        if self.budget is not None and play_s < self.play_s:
            whole = wanted[:3] + (self.play_s, gate.plays_of(steps(self.play_s)))
        on_file = gate.stand_ins(self.mine if self.fresh else gate.rows(self.paths), wanted, want, also=whole)
        if self.budget is None:
            self._note_unfinished(side, wanted)
        for row in on_file:
            self._list(side, names, row)
            yield row
        for _ in range(want - len(on_file)):
            yield self._play(sc, marker, side, names, play_s)

    def _note_unfinished(self, side, wanted):
        """Says that earlier runs of this pack came up and didn't finish. They don't decide, and a crash now and then is
        worth knowing."""
        bad = gate.unfinished(gate.rows(self.paths), wanted)
        if bad:
            which = "with the updates" if side == "after" and "game" not in self.result else "as it is"
            note = "%d earlier run%s of the pack %s came up and didn't finish, the last one because: %s" % (
                len(bad), "" if len(bad) == 1 else "s", which, bad[-1]["why"])
            if note not in self.result["notes"]:
                self.result["notes"].append(note)

    def _play(self, sc, marker, side, names, play_s):
        """One launch: its row, which is on file by then. It goes there after the save check, which is a part of it."""
        if self.budget is not None:
            if self.budget < 1:
                self.say("the search has no launch left")
                raise gate.Spent()
            self.budget -= 1
        job, pack = rounds.Job(sc), gate.pack_of(marker)
        _, over = rounds.play(self.paths, [job], fresh=True, say=self.say)
        held = launcher.held_run(self.paths)           # this run, or another command's that kept it from starting
        if job.rs is None:
            raise _Over(launcher.held_text(held) if held else job.refused or over, held=bool(held))
        vr = job.rs["variants"][-1]
        if job.rs["held"]:
            held = job.rs["held"]["run_id"]
            over = "Steam's cloud copy changed during the run, so " + launcher.held_text(held)
        elif held:
            over = launcher.held_text(held)
        elif over is None and vr.get("launch_stop"):
            over = rounds.settle(self.paths, vr["launch_stop"]["runId"], self.say)
        marker = profiles.marker_of(self.paths, PROFILE)               # what was played: play can build the profile again
        build = self.builds[0] if self._game_build() == self.builds[0] else None         # else nobody knows which it was
        row = gate.facts(vr, marker, build, play_s, side, job.rs["set_id"], job.rs["created"], saves=over,
                         plays=gate.plays_of(steps(play_s)))
        gate.record(self.paths, row)
        self.mine.append(row)
        self._list(side, names, row)
        self._put(launches=self.result["launches"] + 1)
        if over is not None:
            raise _Over(over, held=bool(held))
        if gate.pack_of(marker) != pack:
            raise _Over("the main profile changed while the gate ran")
        self._same_builds(marker)
        return row

    def _game_build(self):
        return (launcher.app_state(self.paths) or {}).get("buildid")
