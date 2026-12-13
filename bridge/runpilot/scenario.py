"""Scenarios: a YAML file that names a profile, its variants, how to start the run, the steps to play and the
checks to grade. run() plays every variant in its own launch and writes one result set; the checks module grades
it. Nothing here grades."""

import json
import os
import time
from datetime import datetime
from pathlib import Path

import yaml

from . import baseline, checks, client, config, issuewatch, jsonio, lab, launcher, picture, procs, profiles, steps

CHECK_KINDS = ("log", "event", "series", "state", "screen", "saves_unchanged", "single_player", "pc_untouched",
               "no_new_errors", "plugin_loaded")
WATCH_KINDS = ("harness.focus_stolen", "harness.focus_returned", "harness.cursor_clipped",
               "harness.cursor_released", "focus_user")
RUN_START_S = 240
WATCH_S = 30                  # events.watch lists state types in about 1 s (it was 27 s before v0.2)
BUSY_WAIT_S = 900             # how long a variant's launch waits for a full-screen app to leave the front
BUSY_POLL_S = 5
DEFAULT_VARIANT = "default"
KEYS = {"name", "issue", "regression", "profile", "variants", "run", "watch", "console_allow", "phases", "steps",
        "checks"}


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

    def __init__(self, name, issue, regression, profile, variants, run, watch, console_allow, phases, checks, path):
        self.name, self.issue, self.regression, self.profile = name, issue, regression, profile
        self.variants, self.run, self.watch, self.console_allow = variants, run, watch, console_allow
        self.phases, self.checks, self.path = phases, checks, path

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
            raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        except OSError as e:
            raise ScenarioError("can't read the scenario: %s" % e.strerror) from None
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
        _need(isinstance(watch, dict) and set(watch) <= {"projectiles", "states"},
              "watch takes projectiles and states")
        console_allow = raw.get("console_allow") or []
        _need(isinstance(console_allow, list) and all(isinstance(c, str) for c in console_allow),
              "console_allow is a list of commands")

        _need(("phases" in raw) != ("steps" in raw), "a scenario has either phases or top-level steps")
        raw_phases = raw["phases"] if "phases" in raw else {"main": raw["steps"]}
        _need(isinstance(raw_phases, dict) and raw_phases, "phases is a mapping of name to steps")
        phases = {}
        for pname, plist in raw_phases.items():
            _name(pname, "a phase's name")
            _need(isinstance(plist, list) and plist, "phase %s needs a list of steps" % pname)
            try:
                phases[pname] = [steps.parse(s, "phase %s step %d" % (pname, i + 1)) for i, s in enumerate(plist)]
            except steps.StepError as e:
                raise ScenarioError(str(e)) from None
        captured = {s["arg"]["name"] for plist in phases.values() for s in plist if s["kind"] == "capture"}
        checked = _checks(raw.get("checks") or {}, variants, Path(path).parent, captured)
        return Scenario(raw["name"], issue, list(regression), profile, variants, dict(run), dict(watch),
                        list(console_allow), phases, checked, str(path))


def _profile(profile):
    _need(isinstance(profile, dict), "a scenario needs a profile")
    _name(profile.get("name"), "the profile's name")
    _need(profile.get("kind") in ("minimal", "mirror"), "profile.kind is minimal or mirror")
    _need(isinstance(profile.get("source"), str), "profile.source names the mod-manager profile to copy from")
    packages = profile.get("packages") or []
    _need(isinstance(packages, list) and all(isinstance(p, str) for p in packages),
          "profile.packages is a list of names")
    home = os.environ.get("USERPROFILE", "")
    sideload = []
    for i, item in enumerate(profile.get("sideload") or []):
        _need(isinstance(item, dict) and all(isinstance(item.get(k), str) for k in ("from", "to", "md5")),
              "profile.sideload %d needs from, to and md5" % (i + 1))
        sideload.append({"from": str(Path(item["from"].replace("%USERPROFILE%", home))), "to": item["to"],
                         "md5": item["md5"]})
    return {"name": profile["name"], "kind": profile["kind"], "source": profile["source"],
            "packages": list(packages), "sideload": sideload}


def _checks(raw_checks, variants, folder, captured):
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
                    args = picture.parse(args or {}, folder, captured)
                except ValueError as e:
                    raise ScenarioError("%s: %s" % (where, e)) from None
            parsed.append({"kind": kind, "args": args or {}})
        checks[group] = parsed
    return checks


# ---- running ---------------------------------------------------------------------------------------------

def _blank(variant, attempt, phases):
    return {"variant": variant, "run_id": None, "attempt": attempt, "manifest": None, "hello": None, "events": [],
            "logs": [], "startup_logs": [], "samples": [], "frames": [], "markers": [], "results": {},
            "toggles": {}, "toggled_plugins": [],
            "phases": {p: {"status": "not_run", "why": None} for p in phases},
            "exit": None, "registry": None, "steam": None, "focus": [], "stop": None, "error": None}


def _ensure_profile(paths, sc, variant):
    p = sc.profile
    if p["name"] not in [entry.get("name") for entry in profiles.list(paths)]:
        loads = [profiles.Sideload(Path(s["from"]), s["to"], s["md5"]) for s in p["sideload"]]
        profiles.create(paths, p["name"], p["kind"], p["source"], p["packages"], sideloads=loads)
    else:
        ok, problems = profiles.verify(paths, p["name"])
        if not ok:
            raise profiles.ProfileError("profile %s doesn't verify: %s" % (p["name"], "; ".join(problems[:5])))
    # Every file any variant toggles is set for this one: its own state, or on when it doesn't name the file.
    wanted = {rel: True for v in sc.variants.values() for rel in v["toggle"]}
    wanted.update(sc.variants.get(variant, {}).get("toggle", {}))
    now = {}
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


def _wall(rec):
    try:
        return datetime.fromisoformat(rec.get("wall")).timestamp()
    except (TypeError, ValueError):
        return float("inf")


def _watch_events(run_dir):
    out = []
    try:
        lines = (Path(run_dir) / "watch.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("kind") in WATCH_KINDS:
            out.append(dict(rec, source="watch"))
    return out


def _play(sc, runner, v, attempt):
    """Starts the run and plays the phases into v. True when a phase was inconclusive."""
    inconclusive = False
    if sc.watch:                               # at the title: it needs no run, and its scan would stall the first steps
        runner.call("events.watch", dict(sc.watch), timeout_s=WATCH_S)
    v["manifest"] = runner.call("run.start", dict(sc.run), timeout_s=RUN_START_S)
    if not (isinstance(v["manifest"], dict) and v["manifest"].get("ready") is True):
        runner.settle()
    for pname, plist in sc.phases.items():
        status = v["phases"][pname]
        try:
            for i, step in enumerate(plist):
                try:
                    runner.run(step, pname, i + 1)
                except steps.StepFailed as e:
                    raise steps.StepFailed("phase %s step %d (%s): %s" % (pname, i + 1, step["kind"], e)) from None
            status["status"] = "ok"
        except steps.Inconclusive as e:
            status.update(status="inconclusive", why=str(e), evidence=e.evidence)
            inconclusive = True
            if attempt == 1:
                break                          # the variant runs once more from a fresh launch
        except steps.StepFailed as e:
            status.update(status="error", why=str(e))
            raise
    return inconclusive


def _launch_when_free(paths, sc, variant):
    """launcher.launch, asked again while the only thing in the way is a full-screen app in front. The check
    itself is the launcher's and isn't relaxed: the scenario just waits for him to be done."""
    started = time.monotonic()
    while True:
        try:
            return launcher.launch(paths, sc.profile["name"], label=variant,
                                   reason="scenario %s variant %s" % (sc.name, variant),
                                   scenario={"consoleAllow": list(sc.console_allow), "l1": sc.run.get("level") == "L1"})
        except launcher.LaunchError as e:
            if launcher.BUSY_PROBLEM not in str(e):
                raise
            waited = time.monotonic() - started
            if waited >= BUSY_WAIT_S:
                raise launcher.LaunchError("%s (waited %d s for the screen to be free)" % (e, waited)) from None
            time.sleep(BUSY_POLL_S)


def _run_variant(paths, sc, variant, attempt):
    """(VariantResult, inconclusive, held) for one launch of one variant."""
    v = _blank(variant, attempt, sc.phases)
    try:
        v["toggles"] = _ensure_profile(paths, sc, variant)
        v["toggled_plugins"] = _toggled_plugins(paths, sc.profile["name"], v["toggles"])
        handle = _launch_when_free(paths, sc, variant)
    except (launcher.LaunchError, profiles.ProfileError, lab.LabError, baseline.BaselineError,
            client.RunPilotError, procs.ProcError, config.ConfigError, config.UnsafePathError) as e:
        v["error"] = "the launch failed: %s" % e
        return v, False, None
    v["run_id"] = handle.run_id
    runner = steps.Runner(handle)
    inconclusive, died = False, False
    try:
        try:
            v["hello"] = handle.client._get("/v1/hello")["result"]
        except client.RunPilotError:
            pass
        inconclusive = _play(sc, runner, v, attempt)
        runner.pull()
    except steps.StepFailed as e:
        v["error"] = str(e)
        try:
            runner.pull()
        except (steps.StepFailed, steps.Died):
            pass
    except steps.Died as e:
        died = True
        v["error"] = "%s during the run" % e
    v["logs"] = [r for r in runner.logs if not r.get("startup")]
    v["startup_logs"] = [r for r in runner.logs if r.get("startup")]
    v["samples"], v["frames"], v["markers"] = runner.samples, runner.frames, runner.markers
    v["results"] = runner.results

    held = None
    if died or handle.proc.wait(0):
        handle.close(release=False)
        result = launcher.collect(paths, handle.run_id)
        v["error"] = v["error"] or "the game ended during the run"
    else:
        result = launcher.stop(paths, handle)
    v["stop"] = result
    if result.get("held"):
        held = {"variant": variant, "run_id": handle.run_id, "steam_changed": result.get("steam_changed"),
                "paused": bool(result.get("paused"))}
    else:
        v["exit"], v["registry"], v["steam"] = result.get("exit"), result.get("registry"), result.get("steam")
        v["focus"] = result.get("focus") or []
    v["events"] = sorted(runner.events + _watch_events(handle.run_dir), key=_wall)   # stable: seq order in a tie
    return v, inconclusive, held


def run(paths, sc, variants=None):
    """Plays the scenario's variants (all, or those named) and returns the result set, also written to
    lab/results/<setId>/results.json. A held run ends the set there. Each finished run goes into the issue
    watch's ledger; when that fails the set says so in watch_error."""
    names = sc.variant_names if not variants else list(variants)
    unknown = [n for n in names if n not in sc.variant_names]
    if unknown:
        raise ScenarioError("no variant named %s; the scenario has %s"
                            % (", ".join(unknown), ", ".join(sc.variant_names)))
    now = datetime.now().astimezone()
    rs = {"set_id": "%s-%s" % (now.strftime("%Y%m%d-%H%M%S"), sc.name), "scenario": sc.name, "issue": sc.issue,
          "regression": sc.regression, "created": now.isoformat(timespec="seconds"), "variants": [], "rows": {},
          "comparable": None, "diffs": [], "held": None, "profile_kind": sc.profile.get("kind"),
          "sideload_md5": [s["md5"] for s in sc.profile.get("sideload") or []]}
    for name in names:
        v, inconclusive, held = _run_variant(paths, sc, name, 1)
        if inconclusive and held is None and v["error"] is None:
            v, _, held = _run_variant(paths, sc, name, 2)
        rs["variants"].append(v)
        if held is not None:
            rs["held"] = held
            break
    checks.grade(sc, rs)
    out = paths.lab_root / "results" / rs["set_id"] / "results.json"
    config.assert_writable(paths, out)
    out.parent.mkdir(parents=True, exist_ok=True)
    jsonio.write_atomic(out, rs)
    try:                                   # every round is evidence for the issues that show only now and then
        for v in rs["variants"]:
            if v["run_id"]:
                issuewatch.record(paths, v["run_id"])
    except Exception as e:                 # whatever it is, the set is on disk and stands; rp issues reads the
        rs["watch_error"] = "the issue watch couldn't record this set: %s" % e     # run folders again
        jsonio.write_atomic(out, rs)
    return rs
