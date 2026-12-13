"""Scenarios: a YAML file that names a profile, its variants, how to start the run, the steps to play and the
checks to grade. This module loads them, readies the profile and launches; rounds.py plays them, and checks.py grades
what was played."""

import os
import time
from pathlib import Path

import yaml

from . import boots, lab, launcher, picture, profiles, sight, steps

CHECK_KINDS = ("log", "event", "series", "state", "screen", "saves_unchanged", "single_player", "pc_untouched",
               "no_new_errors", "plugin_loaded", "damage", "calls", "startup_threw", "mod_applied")
WATCH_KINDS = ("harness.focus_stolen", "harness.focus_returned", "harness.cursor_clipped",
               "harness.cursor_released", "focus_user")
RUN_START_S = 240
WATCH_S = 30                  # events.watch lists state types in about 1 s (it was 27 s before v0.2)
BUSY_WAIT_S = 900             # how long a variant's launch waits for a full-screen app to leave the front
BUSY_POLL_S = 5
DEFAULT_VARIANT = "default"
KEYS = {"name", "issue", "regression", "profile", "variants", "run", "watch", "console_allow", "fresh", "start",
        "phases", "steps", "checks", "expect_startup_errors"}
PROFILE_KEYS = {"name", "kind", "source", "packages", "sideload"}


class ScenarioError(Exception):
    """The scenario file is wrong as written."""


def _need(cond, what):
    if not cond:
        raise ScenarioError(what)


def _name(value, what):
    _need(isinstance(value, str) and lab.PROFILE_RE.fullmatch(value) is not None,
          "%s must be 1 to 32 lowercase letters, digits and hyphens, not starting with a hyphen: %r" % (what, value))


def _on(value, where):
    if value is True or value == "on":          # YAML reads a bare on/off as a boolean
        return True
    if value is False or value == "off":
        return False
    raise ScenarioError("%s must be on or off, not %r" % (where, value))


class Scenario:
    """A loaded, checked scenario. phases keeps file order; a file with top-level steps has one phase, main."""

    def __init__(self, name, issue, regression, profile, variants, run, watch, console_allow, fresh, phases, needs,
                 checks, path, start=None, expect_startup_errors=(), text=""):
        self.name, self.issue, self.regression, self.profile = name, issue, regression, profile
        self.variants, self.run, self.watch, self.console_allow = variants, run, watch, console_allow
        self.fresh = fresh                     # every run needs its own launch
        self.needs = needs                     # phase -> the phases before it that it stands on
        self.phases, self.checks, self.path = phases, checks, path
        self.start = start                     # the start it asks for (boots.choice); None is the lab's usual one
        self.expect_startup_errors = list(expect_startup_errors)      # plugins that break at the start, as the test wants
        self.text = text                       # the file as it was loaded, to the byte

    @property
    def check_count(self):
        return sum(len(rows) for rows in self.checks.values())

    @property
    def variant_names(self):
        return list(self.variants) or [DEFAULT_VARIANT]

    @property
    def missing_pictures(self):
        """A line for each reference picture that isn't there. It's no error: the next run may be the one that
        takes the picture."""
        wanted = [c["args"]["matches"] for rows in self.checks.values() for c in rows
                  if c["kind"] == "screen" and "matches" in c["args"]]
        return ["there is no reference picture at %s yet, so its check would fail" % p
                for p in wanted if not os.path.isfile(p)]

    @staticmethod
    def load(path):
        try:
            text = Path(path).read_bytes().decode("utf-8")
            raw = yaml.safe_load(text)
        except OSError as e:
            raise ScenarioError("can't read the scenario: %s" % e.strerror) from None
        except UnicodeDecodeError:
            raise ScenarioError("the scenario isn't UTF-8 text") from None
        except yaml.YAMLError as e:
            raise ScenarioError("the scenario isn't valid YAML: %s" % str(e).replace("\n", " ")) from None
        _need(isinstance(raw, dict), "a scenario is a mapping")
        unknown = sorted(set(raw) - KEYS, key=str)
        _need(not unknown, "unknown scenario keys: %s; it takes %s"
              % (", ".join(map(str, unknown)), ", ".join(sorted(KEYS))))
        _name(raw.get("name"), "the scenario's name")
        issue = raw.get("issue")
        _need(issue is None or isinstance(issue, str), "issue is text like Owner/Repo#3")
        regression = raw.get("regression") or []
        _need(isinstance(regression, list) and all(isinstance(r, str) for r in regression),
              "regression is a list of issues")
        profile = _profile(raw.get("profile"))

        variants = {}
        raw_variants = raw.get("variants") or {}
        _need(isinstance(raw_variants, dict), "variants is a mapping of name to {toggle: {...}}")
        for vname, v in raw_variants.items():
            _name(vname, "a variant's name")
            _need(len(vname) <= 24, "a variant's name must be 1 to 24 characters, because it becomes the "
                  "run's label: %r" % vname)
            _need(isinstance(v, dict) and set(v) <= {"toggle"} and isinstance(v.get("toggle") or {}, dict),
                  "variant %s is {toggle: {<relpath>: on|off}}" % vname)
            variants[vname] = {"toggle": {str(rel): _on(state, "variant %s toggle %s" % (vname, rel))
                                          for rel, state in (v.get("toggle") or {}).items()}}

        run = raw.get("run")
        _need(isinstance(run, dict), "a scenario needs run: the run.start args")
        watch = raw.get("watch") or {}
        _need(isinstance(watch, dict) and set(watch) <= {"projectiles", "states", "calls"},
              "watch takes projectiles, states and calls")
        _need(sight.wrong_watch(watch) is None, sight.wrong_watch(watch))
        console_allow = raw.get("console_allow") or []
        _need(isinstance(console_allow, list) and all(isinstance(c, str) for c in console_allow),
              "console_allow is a list of commands")
        try:
            start = boots.choice(raw.get("start"))
        except ValueError as e:
            raise ScenarioError(str(e)) from None
        broken = raw.get("expect_startup_errors", [])
        broken = [broken] if isinstance(broken, str) else broken
        _need(isinstance(broken, list) and all(isinstance(p, str) and p for p in broken),
              "expect_startup_errors names a plugin, or a list of them, by GUID or name")

        _need(("phases" in raw) != ("steps" in raw), "a scenario has either phases or top-level steps")
        raw_phases = raw["phases"] if "phases" in raw else {"main": raw["steps"]}
        _need(isinstance(raw_phases, dict) and raw_phases, "phases is a mapping of name to steps")
        phases, needs = {}, {}
        for pname, plist in raw_phases.items():
            _name(pname, "a phase's name")
            if isinstance(plist, dict):
                _need(set(plist) <= {"needs", "steps"}, "phase %s is a list of steps or {needs: [...], steps: [...]}" % pname)
                needs[pname], plist = plist.get("needs") or [], plist.get("steps")
                _need(isinstance(needs[pname], list) and all(n in phases for n in needs[pname]),
                      "phase %s needs phases that come before it: %s" % (pname, ", ".join(phases) or "there are none"))
            _need(isinstance(plist, list) and plist, "phase %s needs a list of steps" % pname)
            try:
                phases[pname] = [steps.parse(s, "phase %s step %d" % (pname, i + 1)) for i, s in enumerate(plist)]
            except steps.StepError as e:
                raise ScenarioError(str(e)) from None
        # A console command can leave something switched on that nothing here knows how to put back (DebugToolkit keeps its
        # toggles to itself), so a scenario that sends or allows any gets its own launches unless it says it leaves the
        # game as it found it.
        sends = any(s["kind"] == "console" or (s["kind"] == "call" and s["arg"]["command"] == "console.run")
                    for plist in phases.values() for s in plist)
        fresh = raw.get("fresh", bool(console_allow) or sends)
        _need(isinstance(fresh, bool), "fresh is true or false")
        return Scenario(raw["name"], issue, list(regression), profile, variants, dict(run), dict(watch),
                        list(console_allow), fresh, phases, needs,
                        _checks(raw.get("checks") or {}, variants, phases, Path(path).parent, watch), str(path), start,
                        broken, text)


def _profile(profile):
    _need(isinstance(profile, dict), "a scenario needs a profile")
    unknown = sorted(set(profile) - PROFILE_KEYS, key=str)
    _need(not unknown, "unknown profile keys: %s; it takes %s"
          % (", ".join(map(str, unknown)), ", ".join(sorted(PROFILE_KEYS))))
    _name(profile.get("name"), "the profile's name")
    _need(profile.get("kind") in ("minimal", "mirror"), "profile.kind is minimal or mirror")
    _need(isinstance(profile.get("source"), str), "profile.source names the mod-manager profile to copy from")
    packages = profile.get("packages") or []
    _need(isinstance(packages, list) and all(isinstance(p, str) for p in packages),
          "profile.packages is a list of names")
    home = os.environ.get("USERPROFILE", "")
    sideload = []
    for i, item in enumerate(profile.get("sideload") or []):
        _need(isinstance(item, dict) and all(isinstance(item.get(k), str) for k in ("from", "to"))
              and set(item) <= {"from", "to", "md5"}, "profile.sideload %d is {from, to} and maybe md5" % (i + 1))
        md5 = "auto" if item.get("md5") is None else item["md5"]         # auto: the file as it is at the run
        pinned = isinstance(md5, str) and profiles.MD5_RE.fullmatch(md5)
        _need(pinned or (isinstance(md5, str) and md5.lower() == "auto"),
              "profile.sideload %d: md5 is the file's md5, in quotes when it is all digits, or auto" % (i + 1))
        sideload.append({"from": str(Path(item["from"].replace("%USERPROFILE%", home))), "to": item["to"],
                         "md5": md5 if pinned else None})
    return {"name": profile["name"], "kind": profile["kind"], "source": profile["source"],
            "packages": list(packages), "sideload": sideload}


def _checks(raw_checks, variants, phases, folder, watch):
    _need(isinstance(raw_checks, dict), "checks is a mapping of all or a variant's name to a list of checks")
    checks = {}
    for group, rows in raw_checks.items():
        _need(group == "all" or group in variants, "checks.%s names no variant; the groups are all, %s"
              % (group, ", ".join(variants) or "(no variants)"))
        _need(isinstance(rows, list), "checks.%s is a list" % group)
        parsed = []
        for i, row in enumerate(rows):
            where = "checks.%s %d" % (group, i + 1)
            _need(isinstance(row, dict) and len(row) == 1,
                  "%s: a check is a one-key mapping like {log: {...}}" % where)
            kind, args = next(iter(row.items()))
            _need(kind in CHECK_KINDS,
                  "%s: unknown check %r; a check is one of %s" % (where, kind, ", ".join(CHECK_KINDS)))
            _need(args is None or isinstance(args, dict), "%s: a %s check's value is a mapping" % (where, kind))
            if kind == "screen":
                try:
                    args = picture.parse(args or {}, phases, folder)
                except ValueError as e:
                    raise ScenarioError("%s: %s" % (where, e)) from None
            wrong = sight.wrong_args(kind, args or {}, phases, watch)
            _need(wrong is None, "%s (%s): %s" % (where, kind, wrong))
            parsed.append({"kind": kind, "args": args or {}})
        checks[group] = parsed
    return checks


# ---- running ---------------------------------------------------------------------------------------------

def toggles(sc, variant):
    """Every file any variant turns on or off, for this one: its own state, or on when it doesn't name the file."""
    wanted = {rel: True for v in sc.variants.values() for rel in v["toggle"]}
    wanted.update(sc.variants.get(variant, {}).get("toggle", {}))
    return wanted


def _ensure_profile(paths, sc, variant):
    p = sc.profile
    # The launch's pre-flight verifies the profile after this, in the state that boots.
    wanted, now = toggles(sc, variant), {}
    for entry in profiles.list(paths):
        if entry.get("name") == p["name"]:
            now = {_key(k): state for k, state in (entry.get("toggles") or {}).items()}
    for rel, on in wanted.items():
        if now.get(_key(rel), "on") != ("on" if on else "off"):      # toggle refuses a file already in that state
            profiles.toggle(paths, p["name"], rel, on)
    return wanted


def _key(rel):
    return rel.replace("\\", "/").strip("/").casefold()


def _toggled_plugins(paths, profile, rels):
    """The [BepInPlugin] GUIDs in the DLLs under the toggled files, on or off: the only plugins two variants
    may differ in. A file that can't be read adds nothing, so a difference it causes stays "not comparable"."""
    guids = set()
    for rel in rels:
        target = paths.lab_root / "profiles" / profile / "BepInEx" / Path(rel.replace("\\", "/"))
        if target.is_dir():
            files = [f for f in target.rglob("*") if f.is_file()]
        else:
            files = [f for f in (target, target.with_name(target.name + ".old")) if f.is_file()]
        for f in files:
            if f.name.casefold().endswith((".dll", ".dll.old")):
                try:
                    guids |= set(profiles.scan_dll(f).plugins)
                except (profiles.ProfileError, OSError):
                    pass
    return sorted(guids)


def _launch_when_free(paths, sc, variant, allow):
    """launcher.launch, asked again while the only thing in the way is a full-screen app in front. The check
    itself is the launcher's and isn't relaxed: the scenario just waits for him to be done."""
    started = time.monotonic()
    while True:
        try:
            return launcher.launch(paths, sc.profile["name"], label=variant,
                                   reason="scenario %s variant %s" % (sc.name, variant),
                                   scenario={"consoleAllow": list(allow), "l1": sc.run.get("level") == "L1",
                                             "start": sc.start})
        except launcher.LaunchError as e:
            if launcher.BUSY_PROBLEM not in str(e) or e.stop is not None:       # a game it ended has to be read first
                raise
            waited = time.monotonic() - started
            if waited >= BUSY_WAIT_S:
                raise launcher.LaunchError("%s (waited %d s for the screen to be free)" % (e, waited)) from None
            time.sleep(BUSY_POLL_S)


def run(paths, sc, variants=None, say=None, prepare=True):
    """Plays the scenario's variants (all, or those named) and returns the result set, also written to
    lab/results/<setId>/results.json. A ProfileError says why the lab can't be made ready for it (ready.make, which takes
    say and prepare). rounds.play plays several sets."""
    from . import rounds
    job = rounds.Job(sc, variants)
    rounds.play(paths, [job], say=say, prepare=prepare)
    if job.refused:
        raise profiles.ProfileError(job.refused)
    return job.rs
