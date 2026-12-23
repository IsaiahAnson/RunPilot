"""Gets the lab ready for a scenario before its first launch: the profile its file asks for, with this checkout's
RunPilot build in it, and the member check on record. Then says what each game really ran. The launcher's pre-flight
still judges every launch; nothing here stands in for it."""

import contextlib
import os
import re
from datetime import datetime
from pathlib import Path

from . import lab, launcher, procs, profiles

MEMBERS_S = 1800               # the member check builds the C# tests first
SHOWN = 8                      # characters of a hash in a line
SHOWN_DLLS = 3                 # how many DLLs an error names
LOCAL = "(local build)"        # the version of a mod folder that the mod manager doesn't list


def make(paths, sc, say=None, prepare=True):
    """Puts right what keeps scenario sc from testing what its file asks for, and returns one plain line for each
    thing it did; say hears them too. The profile is built when there is none, built again when its marker differs
    from the file, and refreshed when only RunPilot's build is another one. What is off in it without a variant that
    toggles it is turned on. The member check runs when it isn't on record for this game build. With prepare=False
    nothing changes, and a ProfileError names each difference and the command that puts it right, or what would stop
    that one.

    A rebuild copies the mods as the source profile has them now. What has changed there since gets a line too: the
    set would otherwise credit the build it tests with what an update of another mod did.

    Call it once, before a set's first launch: all variants of a set test one build. The lab lock is held while
    something changes, so a live run refuses it."""
    say = say or (lambda line: None)
    jobs = _profile_job(paths, sc.profile, prepare), _toggles_job(paths, sc), _members_job(paths, say)
    todo = [job for job in jobs if job]
    if not todo:
        return []
    if not prepare:
        raise profiles.ProfileError("; ".join("%s; %s" % (wrong, command) for wrong, command, _ in todo))
    done = []
    with _lab_held(paths, sc.profile["name"]):
        for _, _, put_right in todo:
            for line in put_right():
                say(line)
                done.append(line)
    return done


def tested(paths, sc, toggles):
    """What a game that has just come up runs, for its variant's record: {build, settings, settings_unread, kept_off},
    and error when that isn't what the scenario file and toggles, the variant's {path: on}, ask for.

    build is what the profile's marker names, or None when it can't be read. The pre-flight has held every file
    against that, and nobody can change a DLL the game has in use. The next two are profiles.sideload_settings:
    the plugins have just written their files, and no step has run that could save something else. Nothing here
    changes a setting. kept_off is profiles.packages_off, or None when nobody could read it: then a mod that didn't
    start gets the blame, as if the lab had nothing off.

    The error is there because nothing holds the lab between make and a launch, and a launch can wait minutes for the
    screen. Another run on the same profile may have built it again meanwhile, or toggled it."""
    found = {"build": None, "settings": [], "settings_unread": ["every sideload"], "kept_off": None}
    try:
        marker = profiles.marker_of(paths, sc.profile["name"])
        found["build"] = _build(sc, marker)
        changed = _changed(sc, marker, toggles)
        if changed:
            found["error"] = "the profile isn't as this variant asks (did another run change it?): %s" % changed
        found["settings"], found["settings_unread"] = profiles.sideload_settings(paths, sc.profile["name"])
        found["kept_off"] = profiles.packages_off(paths, sc.profile["name"])
    except Exception:                  # whatever it is: the game is up, and has to be played and stopped
        pass
    return found


def md5s(variants):
    """The md5 of each sideload that was on in a variant of the set, in the order of the scenario file. One that was
    off in all of them never loaded, so it isn't what the set tested."""
    builds = [v["build"]["sideloads"] for v in variants if v.get("build")]
    ran = {s["to"]: s["md5"] for loads in reversed(builds) for s in loads if s["on"]}
    return [ran[s["to"]] for s in (builds[0] if builds else []) if s["to"] in ran]


def check_members(paths, say):
    """Runs the member check for this checkout against the installed game and puts it on record. Supports both RoR2's
    GameMembers suite and manifest-driven games (guard-manifest.json). Returns the game build it passed for, or None
    when it failed; say hears that it starts and how a failure ended."""
    say("running the member check against this game build")
    build = launcher.app_state(paths)["buildid"] if paths.spec.has_steam else "local"
    spec = paths.spec
    if spec.mod_manager.members_file:
        script = paths.repo_root / "tools" / "run_tests.ps1"
        try:
            said = procs.run_ps("& %s -Only members\nexit $LASTEXITCODE" % procs.ps_quote(str(script)), timeout=MEMBERS_S)
        except procs.ProcError as e:
            for line in str(e).strip().splitlines()[-5:]:
                say(line)
            say("the member check failed")
            return None
        for line in said.splitlines():
            if line.startswith("NOTE "):
                say("the game changed something RunPilot starts faster with: %s. Launches still work, more slowly" % line[5:])
        launcher.record_members_checked(paths, build)
        return build
    if spec.mod_manager.guard_manifest:
        if not build:
            say("Steam has no build ID for %s. Check the game installation before running the manifest check." % spec.name)
            return None
        manifest = paths.repo_root.joinpath(*spec.mod_manager.guard_manifest.replace("\\", "/").split("/"))
        checked = launcher._sha(manifest)
        if checked is None:
            say("the guard manifest for %s is missing" % spec.name)
            return None
        proj = paths.repo_root / "plugin" / "RunPilot.Core.Tests" / "RunPilot.Core.Tests.csproj"
        cmd = "dotnet run --project %s -- --verify-manifest %s %s\nexit $LASTEXITCODE" % (
            procs.ps_quote(str(proj)), procs.ps_quote(str(manifest)), procs.ps_quote(str(paths.managed_dir)),
        )
        try:
            said = procs.run_ps(cmd, timeout=MEMBERS_S)
        except procs.ProcError as e:
            for line in str(e).strip().splitlines()[-8:]:
                say(line)
            say("the manifest check failed")
            return None
        for line in said.splitlines():
            if line.startswith("RESULT ") or line.startswith("PASS "):
                say(line)
        results = [line for line in said.splitlines() if line.startswith("RESULT manifest ")]
        if len(results) != 1 or not re.fullmatch(r"RESULT manifest pass=[1-9][0-9]* fail=0", results[0]):
            say("no passing manifest result was reported")
            return None
        if launcher._sha(manifest) != checked:
            say("the guard manifest changed during the check")
            return None
        launcher.record_members_checked(paths, build, checked_sha=checked)
        return build
    say("game %s has no member or guard manifest to check" % spec.id)
    return build


# ---- what there is to do ---------------------------------------------------------------------------------
# A job is (what is wrong, the command that puts it right, a function that does and returns the lines for it).

def _profile_job(paths, p, prepare):
    name = p["name"]
    marker = profiles.marker_of(paths, name)
    loads = [profiles.asked_sideload(paths, item) for item in _sideloads(p)]

    def create(check_only=False):
        packages, again = p["packages"], marker is not None
        if not packages and p["kind"] == "minimal":
            packages = (marker or {}).get("requested") or []          # the file leaves them open, so they stay
            if not packages:
                raise profiles.ProfileError(
                    "the scenario file doesn't say which packages profile %s should hold; name them there or run rp "
                    "profile create %s --kind minimal --source \"%s\" --packages <Package-Folder>%s"
                    % (name, name, p["source"], " --replace" if again else ""))
        return profiles.create(paths, name, p["kind"], p["source"], packages, sideloads=[load for _, load in loads],
                               replace=again, check_only=check_only, **({"take": p["take"]} if p.get("take") else {}))

    def way(verb):
        """The command that builds the profile, or what would stop it."""
        if not prepare:
            try:
                create(check_only=True)
            except profiles.ProfileError as e:
                return "rp scenario run without --as-is can't %s it: %s" % (verb, e)
        return "rp scenario run without --as-is %ss it" % verb

    if marker is None:
        def build():
            return ["there was no profile %s; built it as the scenario asks" % name] + _turned_off({}, create())
        return "there is no profile %s" % name, way("build"), build

    old, new = _in_words(_other_build(marker, profiles.build_shas(paths)))
    refreshed = ["the profile held %s; refreshed it with %s from this checkout's build" % (old, new)] if old else []
    held, asked = _in_words(_differences(p, loads, marker) + _moved(paths, loads, marker))
    if held:
        def rebuild():
            new = create()
            lines = ["the profile held %s; rebuilt it with %s as the scenario asks" % (held, asked)] + refreshed
            changed = _source_changes(marker, new)
            if changed:
                lines.append("the rebuild also took in what has changed in %s: %s" % (p["source"], ", ".join(changed)))
            return lines + _turned_off(marker, new)
        return "the profile holds %s and the scenario asks for %s" % (held, asked), way("rebuild"), rebuild
    if old:
        def refresh():
            profiles.refresh_runpilot(paths, name)
            return refreshed
        return ("the profile holds %s and this checkout's build has %s" % (old, new),
                "run rp profile refresh %s" % name, refresh)
    return None


def _toggles_job(paths, sc):
    """A toggle outlives its run. What an earlier one left off, or somebody by hand, would be missing from a game whose
    scenario file doesn't say so."""
    name, named = sc.profile["name"], [rel for v in sc.variants.values() for rel in v["toggle"]]

    def left_off():
        marker = profiles.marker_of(paths, name)
        return profiles.left_off(marker, named) if marker is not None else {}

    def turn_on():
        off = left = left_off()                               # nothing, when the profile has just been rebuilt
        while left:                                           # one can be inside another, which turns on both
            profiles.toggle(paths, name, next(iter(left.values())), True)
            left = left_off()
        return ["the profile had %s turned off, which no variant asks for; turned %s on" % (_listed(off), _it(off))
                ] if off else []

    off = left_off()
    if not off:
        return None
    return ("the profile has %s turned off, which no variant asks for" % _listed(off),
            "rp scenario run without --as-is turns %s on" % _it(off), turn_on)


def _members_job(paths, say):
    build = launcher.app_state(paths)["buildid"] if paths.spec.has_steam else "local"
    if launcher.members_checked(paths, build):
        return None

    def check():
        passed = check_members(paths, say)
        if passed is None:
            raise profiles.ProfileError("the member check failed for build %s, so nothing is launched" % build)
        return ["ran the member check: members ok for build %s" % passed]
    return "the member check hasn't run for build %s" % build, "run rp doctor --members", check


@contextlib.contextmanager
def _lab_held(paths, name):
    """The lab lock, so that no launch starts from a profile that is half way. Its run id says what holds it."""
    lock = lab.Lock(paths, "%s-%s-prepare" % (datetime.now().strftime("%Y%m%d-%H%M%S"), name))
    try:
        lock.acquire()
    except FileNotFoundError:
        raise profiles.ProfileError("there is no lab yet; run rp lab init") from None
    except lab.LabError as e:
        text, held = "the lab can't be made ready for profile %s now: %%s" % name, launcher.held_run(paths)
        if held is not None:
            raise launcher.HeldRun(text % launcher.held_text(held)) from None
        raise profiles.ProfileError(text % e) from None
    try:
        yield
    finally:
        lock.release()


# ---- what there is ---------------------------------------------------------------------------------------

def _sideloads(p):
    return [profiles.Sideload(Path(s["from"]), s["to"], s["md5"]) for s in p["sideload"]]


def _build(sc, marker):
    """{runpilot: {file name: sha256}, sideloads: [{to, on, md5, sha256}]}, the sideloads in the scenario file's order.
    on is False for a DLL that is there but turned off."""
    place = {profiles.sideload_dest(item).casefold(): i for i, item in enumerate(_sideloads(sc.profile))}
    held = sorted(marker["sideloads"], key=lambda record: place.get(record["dest"].casefold(), len(place)))
    return {"runpilot": {file_name: marker["runpilot"][key] for key, _, file_name in profiles.BUILD_FILES},
            "sideloads": [{"to": record["dest"], "on": profiles.is_on(marker, record["dest"]), "md5": record["md5"],
                           "sha256": record["sha256"]} for record in held]}


def _changed(sc, marker, toggles):
    """What make and the variant's toggles would have left otherwise, in words, or "". A sideload without a pinned md5
    can't be held against its file: that may have been built again since."""
    held = {record["dest"].casefold(): record["md5"] for record in marker["sideloads"]}
    loads = []
    for item in _sideloads(sc.profile):
        dest = profiles.sideload_dest(item)
        loads.append((dest, item._replace(md5=(item.md5 or held.get(dest.casefold(), "auto")).lower())))
    has, asked = _in_words(_differences(sc.profile, loads, marker))
    said = ["it holds %s and the scenario asks for %s" % (has, asked)] if has else []
    wrong = profiles.not_as_toggled(marker, toggles)
    wrong = ["%s is %s" % (dest, "on" if on else "off") for dest, on in wrong.items()]
    if len(wrong) > SHOWN_DLLS:
        wrong[SHOWN_DLLS:] = ["and %d more" % (len(wrong) - SHOWN_DLLS)]
    return "; ".join(said + wrong)


# ---- comparing -------------------------------------------------------------------------------------------

def _differences(p, loads, marker):
    """[(what the profile holds, what the scenario asks for)], empty when they agree. Names and places count as the
    same whatever their case."""
    pairs = []
    held, asked = _copy_of(marker.get("kind"), marker.get("source")), _copy_of(p["kind"], p["source"])
    if held.casefold() != asked.casefold():
        pairs.append((held, asked))
    if p["packages"] and p["kind"] == marker.get("kind") == "minimal":          # a mirror takes no list
        have, want = ({n.casefold(): n for n in names} for names in (marker.get("requested") or [], p["packages"]))
        pairs += [("no " + n, n) for key, n in want.items() if key not in have]
        pairs += [(n, "no " + n) for key, n in have.items() if key not in want]
    have, want = ({n.casefold(): "%s from %s" % (n, take["from"]) for n in take["packages"]} if take else {}
                  for take in (marker.get("take"), p.get("take")))
    pairs += [("no " + n, n) for key, n in want.items() if have.get(key, "").casefold() != n.casefold()]
    pairs += [(n, "no " + n) for key, n in have.items() if want.get(key, "").casefold() != n.casefold()]
    have = {record["dest"].casefold(): record for record in marker.get("sideloads") or []}
    for dest, load in loads:
        record = have.pop(dest.casefold(), None)
        if record is None:
            pairs.append(("no " + dest, _with_hash(dest, load.md5)))
            continue
        if record["md5"] != load.md5:
            pairs.append((_with_hash(dest.rsplit("/", 1)[-1], record["md5"]), load.md5[:SHOWN]))
    pairs += [(_with_hash(record["dest"], record["md5"]), "no " + record["dest"]) for record in have.values()]
    return pairs


def _moved(paths, loads, marker):
    """The same pairs for each sideload that the scenario names at another place now, while the file the profile has it
    from holds another build. The launch would refuse the profile over a source that the scenario no longer names."""
    have = {record["dest"].casefold(): record for record in marker.get("sideloads") or []}
    pairs = []
    for dest, load in loads:
        record = have.get(dest.casefold())
        if record is None or record["md5"] != load.md5 or not _other_file(profiles.source_of(paths, record), load.src):
            continue
        if not profiles.source_holds(paths, record):
            pairs.append((_with_hash(dest.rsplit("/", 1)[-1], record["md5"]) + " from a file that has changed since",
                          "the same from its new place"))
    return pairs


def _copy_of(kind, source):
    return "a mirror of %s" % source if kind == "mirror" else "a %s copy of %s" % (kind, source)


def _with_hash(name, digest):
    return "%s %s" % (name, digest[:SHOWN])


def _other_file(a, b):
    return a is None or os.path.normcase(os.path.realpath(a)) != os.path.normcase(os.path.realpath(b))


def _other_build(marker, build):
    """The same pairs for RunPilot's own files that aren't the ones of build."""
    held, pairs = marker.get("runpilot") or {}, []
    for key, _, file_name in profiles.BUILD_FILES:
        if held.get(key) != build[key]:
            pairs.append((_with_hash(file_name, held[key]) if held.get(key) else "no " + file_name, build[key][:SHOWN]))
    return pairs


def _source_changes(old, new):
    """What is different in the source profile between the times of two markers, in words: the mods with another
    version, then those with other files under the same one. Nothing that follows from what was asked for: a mod that
    came or went counts only when both were asked for the same kind and list, and a side-loaded file or a mod that was
    taken from another profile never does."""
    if str(old.get("source")).casefold() != new["source"].casefold():
        return []
    had, has, alike = _mods(old), _mods(new), _asked(old) == _asked(new)
    taken = {mod for marker in (old, new) for mod in (marker.get("take") or {}).get("packages") or ()}
    had, has = ({mod: version for mod, version in mods.items() if mod not in taken} for mods in (had, has))
    other = [mod for mod in dict.fromkeys([*had, *has]) if had.get(mod) != has.get(mod)]
    found = ["%s %s %s %s" % (mod, had.get(mod, "(none)"), profiles.ARROW, has.get(mod, "(none)"))
             for mod in other if alike or (mod in had and mod in has)]
    return found + _other_files(old, new, {mod.casefold() for mod in [*other, *taken]})


def _turned_off(old, new):
    """A line on the mods that a profile has off since it was built, because they may write outside it. old is the
    marker of the profile before that, {} without one: what was off in it isn't news."""
    had = old.get("toggles") or {}
    mods = [mod for mod in new["toggles"] if had.get(mod) != "off"]
    are = "it is" if len(mods) == 1 else "they are"
    return ["%s may write outside the profile, so %s off now" % (_listed(mods), are)] if mods else []


def _mods(marker):
    """{mod: version}, with the folders a mirror found without an entry in mods.yml."""
    return dict(marker.get("packages") or {}, **{mod: LOCAL for mod in marker.get("unlisted") or []})


def _asked(marker):
    return marker.get("kind"), {mod.casefold() for mod in marker.get("requested") or []}


def _other_files(old, new, left_out):
    """In words, whose files differ between two markers. left_out are the mods that don't count."""
    loaded = {"bepinex/" + s["dest"].casefold() for marker in (old, new) for s in marker.get("sideloads") or []}
    had, has, mods, found = old.get("files") or {}, new["files"], _mods(new), {}
    for rel in dict.fromkeys([*had, *has]):
        mod = profiles.package_of(rel)
        if had.get(rel) == has.get(rel) or rel.casefold() in loaded or (mod or "").casefold() in left_out:
            continue
        found[mod] = "BepInEx's own files" if mod is None \
            else "%s (%s)" % (mod, "other files" if mods.get(mod) == LOCAL else "the same version, other files")
    return [*found.values()]


def _in_words(pairs):
    """(what is there, what is asked for) as two lists in words, each with what is missing at its end."""
    return tuple(_listed(sorted(side, key=lambda item: item.startswith("no "))) for side in zip(*pairs)) \
        if pairs else ("", "")


def _listed(items):
    items = list(items)
    return " and ".join(filter(None, [", ".join(items[:-1]), items[-1]]))


def _it(items):
    return "it" if len(items) == 1 else "them"
