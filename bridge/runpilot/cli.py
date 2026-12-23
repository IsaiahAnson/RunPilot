"""rp: the RunPilot command line (plan Task 15). Each subcommand prints one short line per step, each starting
with a 12-hour time. `call` prints its result as JSON on the last line.

All of it goes through redact first, unless --raw is given. --tail and --fields cut it down, so nothing has to be
piped through another program, which would swallow the exit code."""

import argparse
import codecs
import collections
import functools
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
import warnings
from datetime import datetime

from . import (baseline, benchmark, boots, checks, client, config, do, drafts, games, gate, gate_report, gate_run,
               issuewatch, jsonio, lab, launcher, onboard, profiles, quickcheck, ready, redact, report, ring, rounds,
               scenario, steps)

PROG = "rp"
PAGE = 5000                    # records to ask for at once when only the newest are wanted
PAGED = ("events", "logs")     # they print records: --tail counts those, and the cursor line stays
ANSWERS = ("call", "job")      # they print one JSON value: --tail cuts the lists in it
ERRORS = (launcher.LaunchError, lab.LabError, profiles.ProfileError, baseline.BaselineError, client.RunPilotError,
          scenario.ScenarioError, config.ConfigError, config.UnsafePathError)       # their text is for the user


def stamp():
    now = datetime.now()
    return "%d:%02d:%02d %s" % (now.hour % 12 or 12, now.minute, now.second, "AM" if now.hour < 12 else "PM")


def _as_in_json(e):
    """What to write for characters the output has no bytes for: JSON's escapes, so an answer stays JSON."""
    return json.dumps(e.object[e.start:e.end])[1:-1], e.end


codecs.register_error("as-in-json", _as_in_json)


class Out:
    """What a command prints, after clean (a function of cleaner). With tail only the last lines are printed, once
    close() says that the command is over."""

    def __init__(self, stream, progress=None, clean=str, tail=None):
        self.stream, self.to, self.clean = stream, progress, clean
        self.kept = None if tail is None else collections.deque(maxlen=tail)

    def progress(self, text):
        """A line about where a long command is. A caller that wants only the outcome takes these apart."""
        (self.to or self.say)(text)

    def say(self, text):
        for line in self.clean(text).splitlines() or [""]:
            self._line("%s %s" % (stamp(), line))

    def json(self, value):
        """value on a line of its own, without a time."""
        self._line(json.dumps(redact.value(value, self.clean), ensure_ascii=False))

    def bare(self, text):
        """text on a line of its own, without a time."""
        self._line(self.clean(text))

    def _line(self, line):
        if self.kept is None:
            self.stream.write(line + "\n")
            self.stream.flush()
        else:
            self.kept.append(line)

    def close(self):
        if self.kept:                            # the watcher has nothing to say, and maybe no stream to say it to
            self.stream.write("".join(line + "\n" for line in self.kept))
            self.stream.flush()


def pick(value, names):
    """(value cut down to the fields called names, the names it has nothing for). A name goes down with dots, a list on
    the way is cut item by item, and the shape stays as it was. A key may have dots itself, as a plugin's GUID does."""
    if isinstance(value, list):
        got = [pick(item, names) for item in value]
        return [cut for cut, _ in got], [n for n in names if got and all(n in missing for _, missing in got)]
    if not isinstance(value, dict):
        return value, list(names)
    cut, found = {}, set()
    for key, inner in value.items():
        below = {n: n[len(key) + 1:] for n in names if n.startswith(key + ".")}
        if key in names:
            cut[key] = inner
            found.add(key)
        if below:
            part, missing = pick(inner, list(below.values()))
            there = [n for n, rest in below.items() if rest not in missing]
            found.update(there)
            if there and key not in names:
                cut[key] = part
    return cut, [n for n in names if n not in found]


def ends(value, n):
    """value with each list in it cut to its last n entries. A list of numbers (a position, a colour) stays whole."""
    if isinstance(value, dict):
        return {key: ends(inner, n) for key, inner in value.items()}
    if not isinstance(value, list):
        return value
    if not all(isinstance(item, (int, float)) for item in value):
        value = value[-n:]
    return [ends(item, n) for item in value]


TOGGLE_EXAMPLE = "plugins/IHarbHD-DebugToolkit/DebugToolkit.dll"
SIDELOAD_EXAMPLE = "C:/Users/you/Projects/MyPatch/bin/Patch.dll|patchers/MyPatch|<md5>"


def parse_sideload(spec):
    """The profiles.Sideload for a src|dest|md5 argument, or None when it isn't three filled parts."""
    parts = [p.strip() for p in str(spec).split("|")]
    if len(parts) != 3 or not all(parts):
        return None
    return profiles.Sideload(parts[0], parts[1], parts[2].lower())


def _parser(messages=None, clean=str):
    """The command line's parser. argparse's own help, usage and error text goes through clean (it quotes the
    arguments it refuses), and with messages (a text stream) to that instead of the process's stdout and stderr; the
    subparsers inherit the class, so theirs does too."""
    class kind(argparse.ArgumentParser):
        def _print_message(self, message, file=None):
            super()._print_message(clean(message) if message else message, file if messages is None else messages)
    p = kind(prog=PROG, description="RunPilot: launch, drive and check modded games on isolated test profiles.",
             epilog="Every command takes --game GAME, --tail N and --raw; call, job, do, events and logs take --fields A,B.C too.")
    sub = p.add_subparsers(dest="cmd", metavar="{games,game,lab,profile,doctor,launch,stop,status,watch,call,job,do,events,"
                                               "logs,selftest,registry,scenario,check}")
    sub.required = True

    sub.add_parser("games", help="list registered games, connectors, capability tiers and safety status")

    s = sub.add_parser("game", help="game scan <dir> | game init <id> --dir <dir>: detect engine and scaffold a new game")
    s.add_argument("action", choices=["scan", "init"])
    s.add_argument("target", help="scan: game directory; init: new lowercase game id (e.g. lethal-company)")
    s.add_argument("--dir", dest="game_dir", help="init: path to the installed game folder")
    s.add_argument("--name", default="", help="init: override display name")
    s.add_argument("--force", action="store_true", help="init: overwrite existing games/<id>/ files")

    s = sub.add_parser("lab", help="lab init [--refresh]: make the lab folders and the cloud template")
    s.add_argument("action", choices=["init"])
    s.add_argument("--refresh", action="store_true")

    s = sub.add_parser("profile", help="profile create|list|toggle|verify|refresh")
    s.add_argument("action", choices=["create", "list", "toggle", "verify", "refresh"])
    s.add_argument("name", nargs="?")
    s.add_argument("--kind", choices=["minimal", "mirror"])
    s.add_argument("--source", default="Default")
    s.add_argument("--packages", "--package", dest="packages", nargs="+", action="extend", default=[],
                   help="mod-manager package folder names (their dependencies come along)")
    s.add_argument("--sideloads", "--sideload", dest="sideloads", nargs="+", action="extend", default=[],
                   help="a local build to side-load, as src|dest|md5: a file under your Projects folder, the "
                        "package folder under the profile's BepInEx it goes into, and the file's md5, e.g. "
                        + SIDELOAD_EXAMPLE)
    s.add_argument("--replace", action="store_true")
    s.add_argument("--file", help="toggle: a package folder or DLL under the profile's BepInEx folder, e.g. "
                                  + TOGGLE_EXAMPLE)
    s.add_argument("--on", dest="state", action="store_const", const=True)
    s.add_argument("--off", dest="state", action="store_const", const=False)

    s = sub.add_parser("doctor", help="doctor [<profile>] [--members]: every pre-flight check, launching nothing")
    s.add_argument("profile", nargs="?")
    s.add_argument("--members", action="store_true")
    s.add_argument("--allow-experimental", action="store_true",
                   help="allow pre-flight on an experimental game not yet verified by rp selftest")

    s = sub.add_parser("launch", help="launch <profile> --reason <text> [--no-wait] [--start game | --without a,b]: start a lab run and attach")
    s.add_argument("profile")
    s.add_argument("--reason", required=True)
    s.add_argument("--label", default="")
    s.add_argument("--orphan-minutes", type=float, default=10)
    s.add_argument("--no-wait", action="store_true",
                   help="start Steam and the watcher and return the run id at once while the game boots")
    s.add_argument("--allow-experimental", action="store_true",
                   help="allow launching an experimental game not yet verified by rp selftest")
    s = s.add_mutually_exclusive_group()
    s.add_argument("--start", choices=["game"], help="the game's own start, with none of RunPilot's shortcuts")
    s.add_argument("--without", dest="start", type=_without, metavar="a,b",
                   help="leave these start-up shortcuts out: " + ", ".join(boots.SHORTCUTS))

    s = sub.add_parser("boots", help="boots [--profile P] [--last N] [--start lab|game | --without a,b]: what each stage of "
                                     "a start takes")
    s.add_argument("--profile", help="the newest launch's profile when left out")
    s.add_argument("--last", type=_count, default=boots.LAST, help="how many launches the median is taken over")
    s = s.add_mutually_exclusive_group()
    s.add_argument("--start", choices=["lab", "game"], default=boots.ANY,
                   help="the lab's usual start or the game's own; the newest launch's when left out")
    s.add_argument("--without", dest="start", type=_without, metavar="a,b", help="launches that left these shortcuts out")

    s = sub.add_parser("stop", help="stop [<run>] [--yes]: quit the run and check the saves")
    s.add_argument("run", nargs="?")
    s.add_argument("--yes", action="store_true",
                   help="end a run held for your decision (on a run that isn't held, the Steam check still runs first)")

    s = sub.add_parser("status", help="status [<run>]: the lab lock, the run and its health")
    s.add_argument("run", nargs="?")

    s = sub.add_parser("watch", help="watch --run-dir <absolute run folder> (started by launch only)")
    s.add_argument("--run-dir", required=True)

    s = sub.add_parser("call", help="call <command> [<json args> | --json-file <path>|-] [--no-wait]")
    s.add_argument("command")
    s.add_argument("args", nargs="?")
    s.add_argument("--json-file")
    s.add_argument("--run")
    s.add_argument("--timeout-ms", type=int, default=30000)
    s.add_argument("--no-wait", action="store_true", help="print the job's id at once; rp job follows it")

    s = sub.add_parser("job", help="job <id> [--wait S] [--cancel]: how a call's job goes, and its result")
    s.add_argument("id")
    s.add_argument("--wait", type=float, default=0, help="wait up to S seconds for its end; exit code 1 when it goes on")
    s.add_argument("--cancel", action="store_true")
    s.add_argument("--run")

    s = sub.add_parser("do", help="do <file>|-: play a list of scenario steps in the live run, one line a step")
    s.add_argument("file", help="the list, as YAML or JSON, like the one under a scenario's steps; - reads it from stdin")
    s.add_argument("--run")

    s = sub.add_parser("events", help="events [--after N] [--wait MS]")
    s.add_argument("--after", type=int, default=0)
    s.add_argument("--wait", type=int, default=0)
    s.add_argument("--run")

    s = sub.add_parser("logs", help="logs [--min LEVEL] [--sig SIG]")
    s.add_argument("--min")
    s.add_argument("--sig")
    s.add_argument("--after", type=int, default=0)
    s.add_argument("--run")

    s = sub.add_parser("selftest", help="selftest <profile>: design section 14, items 1-6")
    s.add_argument("profile")
    s.add_argument("--only", help="run one item (boot, fail_dead, exit_paths, his_pc); a partial run never passes")
    s.add_argument("--allow-experimental", action="store_true",
                   help="run the self-test of an experimental game not yet verified by rp selftest")

    s = sub.add_parser("registry", help="registry restore <run> [--yes]: undo a run's registry changes")
    s.add_argument("action", choices=["restore"])
    s.add_argument("run")
    s.add_argument("--yes", action="store_true")
    benchmark.arguments(sub)
    s = sub.add_parser("scenario", help="scenario check <file...> | scenario run <file...> [--times N] "
                                        "[--variant NAME] [--phase NAME] [--fresh | --keep] [--keep-on-fail] "
                                        "[--prelaunch] [--as-is]")
    s.add_argument("action", choices=["check", "run"])
    s.add_argument("file", nargs="+")
    s.add_argument("--variant", action="append", help="run only this variant (repeatable)")
    s.add_argument("--phase", action="append", help="play only this phase (repeatable); never a pass for the scenario")
    s.add_argument("--times", type=_count, default=1, help="play it this often, one result set each")
    s.add_argument("--fresh", action="store_true", help="give every run its own launch; otherwise runs that need the "
                                                        "same game share one")
    s.add_argument("--keep", action="store_true",
                   help="keep the last game warm at the title for the next command (never gives the final verdict; "
                        "rp stop ends it)")
    s.add_argument("--keep-on-fail", action="store_true",
                   help="leave the game open if a step fails so you can inspect it; rp stop ends it")
    s.add_argument("--prelaunch", action="store_true",
                   help="start the next launch right after a clean stop while the last result is graded and read")
    s.add_argument("--as-is", action="store_true",
                   help="change nothing before the first launch: stop and say what differs when the lab profile isn't "
                        "what the file asks for, holds another RunPilot build, or the member check is due")
    s.add_argument("--allow-experimental", action="store_true",
                   help="allow running scenarios for an experimental game not yet verified by rp selftest")

    sub.add_parser("issues", help="issues: what the rounds on file say about the open issues that show only now and then")
    s = sub.add_parser("check", help="check <mod> [--source S] [--profile P] [--deps A ...] [--base B]: "
                                     "quick check of a mod in the game")
    s.add_argument("mod", help="a mod's local folder or mod-manager package name")
    s.add_argument("--source", default=quickcheck.DEFAULT_SOURCE,
                   help="mod-manager profile to copy dependencies (or the package) from")
    s.add_argument("--profile", help="lab profile name (defaults to check-<mod>)")
    s.add_argument("--deps", "--packages", dest="deps", nargs="+", action="extend", default=[],
                   help="extra packages from --source to include")
    s.add_argument("--base", default=quickcheck.DEFAULT_BASE,
                   help="baseline profile in boots.jsonl to compare start time against")
    s = sub.add_parser("gate", help="gate plan | gate run [--source S] [--updates U] [--play N] [--fresh] [--no-search] "
                                    "[--max-search N] [--ring] | gate game [--source S] [--play N] [--fresh] [--ring] | "
                                    "gate last [--ring] | gate ignore <signature> --why TEXT: whether the updates in a "
                                    "second mod-manager profile, or an update of the game, break the pack")
    s.add_argument("action", choices=["plan", "run", "game", "last", "ignore"])
    s.add_argument("sig", nargs="?", metavar="signature", help="for ignore: the error's signature, from the report's page")
    s.add_argument("--why", metavar="TEXT", help="for ignore: why that error is harmless")
    s.add_argument("--source", default=gate_run.DEFAULT_SOURCE, help="the mod-manager profile you play")
    s.add_argument("--updates", default=gate_run.DEFAULT_UPDATES, help="a copy of it with the updates installed")
    s.add_argument("--play", type=_count, default=gate.PLAY_S, metavar="N", help="game seconds of play in each run")
    s.add_argument("--fresh", action="store_true", help="play every run again, also those that are on file")
    s.add_argument("--no-search", action="store_true", help="don't look for the update that breaks it")
    s.add_argument("--max-search", type=_count, default=gate_run.MAX_SEARCH, metavar="N",
                   help="the most launches for that search")
    s.add_argument("--ring", action="store_true", help="also put the page on the Agentic OS ring")
    s = sub.add_parser("report", help="report <set> [--ring] [--keep] [--title T] [--note N]: write the report and drafts")
    s.add_argument("set")
    s.add_argument("--ring", action="store_true", help="also put the page on the Agentic OS ring")
    s.add_argument("--keep", action="store_true", help="a milestone page: no time stamp in the ring file name")
    s.add_argument("--title")
    s.add_argument("--note")

    raw = "print names, ids and home paths as they are: for your own eyes only"
    game_help = "target registered game id (default: ror2, or RUNPILOT_GAME)"
    p.add_argument("--raw", action="store_true", help=raw)
    p.add_argument("--game", default=None, help=game_help)
    for name, s in sub.choices.items():
        s.add_argument("--raw", action="store_true", default=argparse.SUPPRESS, help=raw)
        s.add_argument("--game", default=argparse.SUPPRESS, help=game_help)
        s.add_argument("--tail", type=_count, metavar="N", help=(
            "print only the newest N records" if name in PAGED else
            "keep only the last N entries of each list in the answer" if name in ANSWERS else
            "print only the last N lines, once the command is over"))
        if name in PAGED + ANSWERS + ("do",):
            s.add_argument("--fields", type=_fields, metavar="A,B.C", help="print only these fields of the JSON")
    return p


def _fields(text):
    names = [name.strip() for name in text.split(",") if name.strip()]
    if not names:
        raise argparse.ArgumentTypeError("name the fields, as in player.hp,enemies.name")
    return names


def cleaner(raw):
    """The function every text rp prints goes through. It drops personal values, or with --raw only run tokens. It
    reads nothing before the first text."""
    def load():
        try:
            return config.load()
        except config.ConfigError:               # this PC isn't set up, and the line to print says so
            return None
    return functools.partial(redact.tokens if raw else redact.text, ctx=redact.Lazy(load))


def entry():
    """rp as a program of its own: it reads and writes UTF-8 whatever is at the other end of a pipe."""
    if sys.stdin is not None:
        sys.stdin.reconfigure(encoding="utf-8-sig")
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    clean_stderr()
    return main()


def clean_stderr():
    """What Python itself writes to stderr goes through the cleaning too: a crash, one in a thread, and a warning."""
    sys.excepthook = _crash
    threading.excepthook = _thread_crash
    warnings.showwarning = _warning


def _warning(message, kind, *where, **more):
    """One line, as rp says everything. Where in the source it came from stays out: the home folder is in that path."""
    _complain(kind, "%s warning: %s\n" % (stamp(), message))


def _thread_crash(args):
    if args.exc_type is not SystemExit:          # a thread may end itself that way, and Python says nothing then either
        _crash(args.exc_type, args.exc_value, args.exc_traceback)


def _crash(kind, error, trace):
    _complain(kind, "".join(traceback.format_exception(kind, error, trace)))


def _complain(kind, text):
    try:
        text = cleaner("--raw" in sys.argv)(text)
    except Exception:                            # with no values to look for, the text stays unsaid
        text = "%s: rp can't clean this error's text, so it isn't shown\n" % kind.__name__
    if sys.stderr is not None:
        sys.stderr.write(text)


def main(argv=None, out=None, stdin=None, messages=None, progress=None):
    argv = sys.argv[1:] if argv is None else argv
    stdin = stdin if stdin is not None else sys.stdin
    clean = cleaner("--raw" in argv)
    try:
        ns = _parser(messages, clean).parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    out = Out(out if out is not None else sys.stdout, progress, clean, None if ns.cmd in PAGED + ANSWERS else ns.tail)
    try:
        if hasattr(out.stream, "reconfigure"):     # a pipe gets the PC's code page, and a mod can log any character
            out.stream.reconfigure(errors="as-in-json")
        return COMMANDS[ns.cmd](ns, out, stdin)
    except launcher.HeldRun as e:                # one of ERRORS, and the one that waits for him
        out.say("failed: %s" % e)
        return 3
    except ERRORS as e:
        out.say("failed: %s" % e)
        return 1
    finally:
        out.close()


# ---- commands ----------------------------------------------------------------------------------------------

def _load_paths(ns):
    game = getattr(ns, "game", None)
    return config.load(game=game) if game is not None else config.load()


def cmd_games(ns, out, stdin):
    for spec in games.list_games():
        out.say("%s: %s [connector=%s, tier=%d, status=%s, launch=%s, save=%s]" % (
            spec.id, spec.name, spec.connector, spec.tier, spec.status, spec.launch.provider, spec.safety.save_mode))
    return 0


def cmd_game(ns, out, stdin):
    try:
        if ns.action == "scan":
            res = onboard.scan_dir(ns.target)
            out.say("detected %s (%s) -> suggested id: %s" % (res.name, res.engine, res.suggested_id))
            out.say("recommended: connector=%s, tier=%d, launch=%s, mod_manager=%s, save=%s" % (
                res.connector, res.tier, res.launch_provider, res.mod_manager, res.save_mode))
            out.say("exe: %s%s" % (res.exe, ", steam_app_id=%s" % res.steam_app_id if res.steam_app_id else ""))
            if res.locallow_rel:
                out.say("locallow: %s, registry: %s" % (res.locallow_rel, res.registry_key))
            if res.sdks:
                out.say("sdks: %s" % ", ".join(res.sdks))
            if res.steam_packs or res.network_packs:
                out.say("guard packs: steam=%s network=%s" % (
                    ",".join(res.steam_packs) or "none", ",".join(res.network_packs) or "none"))
            return 0
        if not ns.game_dir:
            out.say("failed: game init needs --dir <game-folder>")
            return 2
        scan, spec, written = onboard.init_game(ns.target, ns.game_dir, name=ns.name or None, force=ns.force)
        out.say("scaffolded %s (%s): connector=%s, tier=%d, launch=%s" % (
            spec.id, scan.engine, spec.connector, spec.tier, spec.launch.provider))
        out.say("files: %s" % ", ".join(written))
        out.say("next: review games/%s/game.yaml, then run rp --game %s lab init" % (spec.id, spec.id))
        return 0
    except onboard.OnboardError as e:
        out.say("failed: %s" % e)
        return 1


def cmd_lab(ns, out, stdin):
    paths = _load_paths(ns)
    record = lab.init(paths, refresh=ns.refresh)
    if paths.spec.safety.save_mode == "cloud-redirect":
        out.say('lab ready; test profile "%s"%s' % (lab.TEST_PROFILE_NAME,
                                                   " (cloud template built)" if record.get("built") else ""))
    else:
        out.say("lab ready for %s (%s)%s" % (paths.spec.name, paths.spec.safety.save_mode,
                                             " (initialized)" if record.get("built") else ""))
    return 0


def cmd_profile(ns, out, stdin):
    paths = _load_paths(ns)
    if ns.action == "list":
        for p in profiles.list(paths):
            out.say("%s: %s" % (p["name"], p.get("error") or "%s, %d packages%s" % (
                p.get("kind"), len(p.get("packages") or {}),
                ", contaminated for L1" if p.get("contaminated") else "")))
        return 0
    if not ns.name:
        out.say("failed: profile %s needs a profile name" % ns.action)
        return 2
    if ns.action == "create":
        out.say("building profile %s from %s" % (ns.name, ns.source))
        loads = []
        for spec in ns.sideloads:
            load = parse_sideload(spec)
            if load is None:
                out.say("failed: a sideload is src|dest|md5, e.g. %s" % SIDELOAD_EXAMPLE)
                return 2
            loads.append(load)
        marker = profiles.create(paths, ns.name, ns.kind or "minimal", ns.source, ns.packages, loads, ns.replace)
        out.say("packages: %s" % ", ".join("%s %s" % kv for kv in sorted((marker.get("packages") or {}).items())))
        out.say("RunPilot files: %s" % ", ".join(sorted(marker.get("runpilot") or {})))
        if marker.get("contaminated"):
            out.say("contaminated for L1: %s" % ", ".join(marker["contaminated"]))
        out.say("profile %s is ready" % ns.name)
    elif ns.action == "toggle":
        if not ns.file or ns.state is None:
            out.say("failed: toggle needs --file and --on or --off")
            return 2
        profiles.toggle(paths, ns.name, ns.file, ns.state)
        out.say("%s is %s in profile %s" % (ns.file, "on" if ns.state else "off", ns.name))
    elif ns.action == "verify":
        ok, problems = profiles.verify(paths, ns.name)
        for problem in problems:
            out.say(problem)
        out.say("profile %s %s" % (ns.name, "checks out" if ok else "has %d problems" % len(problems)))
        return 0 if ok else 1
    elif ns.action == "refresh":
        profiles.refresh_runpilot(paths, ns.name)
        out.say("RunPilot's files in profile %s are refreshed" % ns.name)
    return 0


def hopoo_views(paths):
    r"""{"inside", "outside"}: the game's registry key values as a process inside this app package sees them and as a
    process started through WMI sees them, or None when either can't be read or the game uses no registry key."""
    if paths.spec.safety.registry_key is None:
        return None
    tmp = paths.lab_root / "tmp" / ("doctor-" + uuid.uuid4().hex[:8])
    runs = tmp / "runs"                                 # regwatch writes only into a folder inside a runs folder
    try:
        for side in ("inside", "outside"):
            config.assert_writable(paths, runs / side)
            (runs / side).mkdir(parents=True, exist_ok=True)
        inside_out = runs / "inside" / "registry.json"
        game_flag = ["--game", paths.game] if paths.game != games.DEFAULT_GAME else []
        subprocess.run([str(paths.python_exe), "-B", "-I", str(paths.repo_root / "bridge" / "regwatch.py"), "snapshot",
                        str(inside_out)] + game_flag, capture_output=True, timeout=60, cwd=str(tmp))
        outside = baseline._regwatch(paths, runs / "outside", ["snapshot", str(runs / "outside" / "registry.json")],
                                     "registry.json", None)
        inside = jsonio.read(inside_out)
        if not isinstance(inside, dict) or not isinstance(outside, dict):
            return None
        return {"inside": inside.get("values"), "outside": outside.get("values")}
    except (OSError, subprocess.SubprocessError, baseline.BaselineError, ValueError):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_doctor(ns, out, stdin):
    paths = _load_paths(ns)
    if ns.members:
        build = ready.check_members(paths, out.say)
        if build is None:
            return 1
        out.say("members ok for build %s" % build)
    views = hopoo_views(paths)
    if views is not None and views["inside"] != views["outside"]:
        key_label = "the Hopoo registry key" if paths.game == games.DEFAULT_GAME else (
            "the %s registry key" % paths.spec.name)
        out.say("warning: this app's view of %s is a stale copy; RunPilot reads the real key "
                "from outside and leaves the copy alone" % key_label)
    extra = {"allow_experimental": True} if getattr(ns, "allow_experimental", False) else {}
    problems = launcher.preflight(paths, ns.profile, end_stale=False, **extra)
    for problem in problems:
        out.say(problem)
    if problems:
        out.say("%d problem%s; not ready" % (len(problems), "" if len(problems) == 1 else "s"))
        return 1 if launcher.held_run(paths) is None else 3
    out.say("ready to launch")
    return 0


def cmd_launch(ns, out, stdin):
    paths = _load_paths(ns)
    out.say("checking the PC and starting profile %s%s" % (ns.profile, ", " + boots.words(ns.start) if ns.start else ""))
    extra = {"allow_experimental": True} if getattr(ns, "allow_experimental", False) else {}
    if ns.no_wait:
        started = launcher.start(paths, ns.profile, label=ns.label, reason=ns.reason, orphan_minutes=ns.orphan_minutes,
                                 scenario={"start": ns.start}, say=out.say, **extra)
        if started.watcher is not None:
            started.watcher.close()
        marker = profiles.marker_of(paths, ns.profile)
        toggles = {}
        for entry in profiles.list(paths):
            if entry.get("name") == ns.profile:
                toggles = {k: (state != "off") for k, state in (entry.get("toggles") or {}).items()}
        launcher.write_kept(paths, started.run_id, {
            "state": "starting", "runId": started.run_id, "profile": ns.profile,
            "l1": False, "l1_clean": isinstance(marker, dict) and not marker.get("contaminated"),
            "toggles": toggles, "toggled_plugins": [], "start": ns.start, "consoleAllow": [],
            "runs": 0, "sets": [], "callsCount": 0,
            "since": datetime.now().astimezone().isoformat(timespec="seconds"), "reason": ns.reason,
        })
        out.say("run %s is starting in the background" % started.run_id)
        out.say("rp status, rp scenario run and rp stop %s follow it" % started.run_id)
        return 0
    handle = launcher.launch(paths, ns.profile, label=ns.label, reason=ns.reason, orphan_minutes=ns.orphan_minutes,
                             scenario={"start": ns.start}, say=out.say, **extra)
    try:
        out.say("run %s is ready (game pid %d)" % (handle.run_id, handle.pid))
        out.say("rp call, rp stop %s and the MCP tools attach to it" % handle.run_id)
        for line in handle.boot:
            out.say(line)
    finally:
        handle.close()
    return 0


def cmd_boots(ns, out, stdin):
    start = None if ns.start == "lab" else ns.start
    lines = boots.table(_load_paths(ns), ns.profile, ns.last, start)
    if lines is None:
        out.say("no launch %s%sis on file; a run is filed when it is collected" % (
            "of profile %s " % ns.profile if ns.profile else "",
            "" if start is boots.ANY else "with %s " % boots.words(start) if start in (None, "game") else boots.words(start) + " "))
        return 1
    for line in lines:
        out.bare(line)
    return 0


def _stop_unreached(paths, run_id, out, e):
    """rp stop for a run whose game attach couldn't reach, because of e: it is still booting, or it has ended."""
    if run_id is not None and launcher.is_starting(paths, run_id):
        out.say("stopping starting run %s" % run_id)
        result = launcher.stop_starting(paths, run_id)
        out.say(launcher.exit_text(result))
        out.say(launcher.failure_text(result.get("failure") or "run %s is collected" % run_id, result, run_id))
        return 0 if launcher.clean(result) else 1
    if run_id is None or not launcher.orphaned_run(paths, run_id):
        # The run ended by itself and the watcher collected it (a crash, the orphan exit, a closed window):
        # nobody was reading then, so its save check is printed now. With no run named and none live, it is
        # the newest ended run's.
        report = launcher.ended_report(paths, run_id)
        if report is None:
            if run_id is not None and launcher.run_is_held(paths, run_id):
                if launcher.run_is_over(paths, run_id):                   # there is nothing left to decide
                    raise launcher.LaunchError(launcher.closing_text(run_id))
                if not isinstance(e, launcher.HeldRun):                   # his yes didn't get through to the game
                    raise launcher.HeldRun("%s; %s" % (e, launcher.held_text(run_id)))
            raise e
        out.say(report[0])
        return 0 if report[1] else 1
    out.say("run %s's watcher and game are both gone; collecting it" % run_id)
    result = launcher.collect(paths, run_id, failure="the watcher and the game were gone")
    ended = result.get("exit")
    if isinstance(ended, dict) and ended.get("reason"):       # an exit record this collect found
        out.say("the game ended: %s" % ended["reason"])
    out.say(launcher.failure_text(result.get("failure") or "run %s is collected" % run_id, result, run_id))
    return 0 if launcher.clean(result) else 1


def cmd_stop(ns, out, stdin):
    paths = _load_paths(ns)
    try:
        handle = launcher.attach(paths, ns.run, lease=not ns.yes)
    except launcher.LaunchError as e:
        handle = launcher.held_game(paths, ns.run) if ns.yes else None
        if handle is None:
            return _stop_unreached(paths, ns.run or launcher.live_run(paths), out, e)
        out.say("%s, so it is ended through its process" % e)
    out.say("stopping run %s" % handle.run_id)
    result = launcher.stop(paths, handle, yes=ns.yes, say=out.say)
    if result.get("held"):
        if result.get("steam_error"):
            out.say("the Steam check failed, so the run is held as if Steam's cloud copy changed: %s"
                    % result["steam_error"])
        else:
            out.say("Steam's cloud copy changed during the run: %s" % ", ".join(result["steam_changed"]))
        out.say("the game is %s and held for your decision; rp stop %s --yes ends it"
                % ("paused" if result.get("paused") else "not paused (no time.scale yet)", handle.run_id))
        if result.get("unwatched"):
            out.say("its watcher is gone, so nothing keeps the hold: the game ends itself once its lease lapses, "
                    "and Steam uploads then. Decide now")
        return 3
    out.say(launcher.exit_text(result))
    if result.get("running") and launcher.run_is_held(paths, handle.run_id):
        out.say(launcher.held_text(handle.run_id))
        return 3
    out.say(launcher.failure_text(result.get("failure") or "run %s is collected" % handle.run_id, result,
                                  handle.run_id))
    return 0 if launcher.clean(result) else 1


def cmd_status(ns, out, stdin):
    paths = _load_paths(ns)
    info = lab.lock_info(paths)
    if info is None:
        out.say("the lab is unlocked")
    else:
        out.say("the lab is locked by run %s (%s)" % (info.get("runId"), "watcher running" if info.get("alive")
                                                     else "its holder is gone"))
    run_id = ns.run or launcher.live_run(paths)
    report = launcher.ended_report(paths, run_id)       # the named or locked run's, else the newest ended run's
    if run_id is None:
        out.say("no run is live")
        if report is not None:
            out.say(report[0])
        return 0
    held = launcher.held_info(paths, run_id)
    if held is not None:
        from . import report as report_mod
        since = report_mod.clock(held.get("since"))
        if since:                                # 11:42:07 PM reads as 11:42 PM here
            since = since[:-6] + since[-3:]
        owner = held.get("owner")
        out.say("run %s is held for your decision%s%s; rp stop %s --yes ends it"
                % (run_id, " since %s" % since if since else "", " (lease owner %s)" % owner if owner else "", run_id))
    kept = launcher.kept_info(paths, run_id)
    if kept is not None:
        state = kept.get("state")
        if state == "title":
            runs = kept.get("runs") or 0
            out.say("run %s is kept at the title (%d run%s played); rp stop %s ends it"
                    % (run_id, runs, "" if runs == 1 else "s", run_id))
        elif state == "failed":
            out.say("run %s was left open after a failed step; rp stop %s ends it" % (run_id, run_id))
        elif state == "starting":
            out.say("run %s is starting in the background; rp stop %s ends it" % (run_id, run_id))
    try:
        handle = launcher.attach(paths, run_id, lease=False)
    except launcher.LaunchError as e:
        if report is not None:
            out.say(report[0])
        elif kept is not None and kept.get("state") == "starting":
            out.say("run %s: waiting for the game to say hello" % run_id)
        else:
            out.say("run %s: %s" % (run_id, e))
        return 0
    try:
        health = handle.client.health()
        # health's owner is who drives the input (Human, Claude or Autopilot), not who holds the lease.
        out.say("run %s: game pid %d, frame %s, input owner %s, %s"
                % (run_id, handle.pid, health.get("frame"), health.get("owner") or "none",
                   "ready" if health.get("ready") else "not ready"))
    finally:
        handle.close()
    return 0


CANCEL_S = 5                   # how long rp job --cancel waits for the job to let go


def cmd_watch(ns, out, stdin):
    from . import watch
    return watch.run(ns.run_dir)


def _text_of(path, stdin):
    """What a file holds, or with - what comes from stdin."""
    if path == "-":
        return stdin.read()
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.read()


def _json_args(ns, stdin):
    if ns.json_file is not None:
        text = _text_of(ns.json_file, stdin)
    else:
        text = ns.args if ns.args is not None else "{}"
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("the arguments must be a JSON object")
    return value


def cmd_call(ns, out, stdin):
    try:
        args = _json_args(ns, stdin)
    except (ValueError, OSError) as e:
        out.say("failed: the arguments aren't a JSON object: %s" % e)
        return 2
    paths = _load_paths(ns)
    handle = launcher.attach(paths, ns.run, lease=False)
    try:
        send = handle.client.start if ns.no_wait else handle.client.call
        how = {"timeout_ms": ns.timeout_ms, "request_id": client.new_request_id()}
        try:
            result = send(ns.command, args, **how)
        except client.RunPilotError as e:
            if not e.data.get("needsLease"):
                raise
            if ns.no_wait and e.data.get("endsWithLease"):
                out.say("failed: %s goes on only while rp holds the lease, so it can't be left alone; leave out "
                        "--no-wait, and look into the game with another rp meanwhile" % ns.command)
                return 2
            result = send(ns.command, args, lease_id=handle.take_lease(), **how)
    finally:
        handle.close()
    if ns.no_wait:
        out.bare(result)
    else:
        _print_answer(ns, out, result)
    return 0


def _print_answer(ns, out, value):
    """One JSON value on the last line, cut down to --fields and --tail. A field it doesn't have is said before it."""
    if ns.fields:
        there = ", ".join(list(value)[:20]) if isinstance(value, dict) else ""
        value, missing = pick(value, ns.fields)
        if missing:
            out.say("no field %s%s" % (", ".join(missing), "; there is %s" % there if there else ""))
    out.json(value if ns.tail is None else ends(value, ns.tail))


def _print_records(ns, out, read):
    """Records one to a line, then the cursor to go on from. read(after, limit) gives (records, next, dropped), the
    oldest first, so for the newest (--tail) every page up to the end is read."""
    kept, bare, dropped, after = collections.deque(maxlen=ns.tail), 0, 0, ns.after
    limit = 500 if ns.tail is None else PAGE
    while True:
        records, nxt, lost = read(after, limit)
        dropped += lost
        for record in records:
            if ns.fields:
                record, missing = pick(record, ns.fields)
                if len(missing) == len(ns.fields):
                    bare += 1
                    continue
            kept.append(record)
        if ns.tail is None or len(records) < limit:
            break
        after = nxt
    for record in kept:
        out.json(record)
    out.say("next %d%s%s" % (nxt, ", %d dropped" % dropped if dropped else "",
                             ", %d without these fields" % bare if bare else ""))
    return 0


def cmd_job(ns, out, stdin):
    paths = _load_paths(ns)
    handle = launcher.attach(paths, ns.run, lease=ns.cancel)
    try:
        if ns.cancel:
            handle.client.cancel(ns.id, handle.keeper.lease_id)
        deadline = time.monotonic() + (max(ns.wait, CANCEL_S) if ns.cancel else ns.wait)
        while True:
            left = max(0, deadline - time.monotonic())
            env = handle.client.job(ns.id, wait_ms=int(left * 1000))
            over = client.ended(env)
            if over or left <= 0:
                break
        job = dict(env["job"], result=env["result"]) if over else env["job"]
    except client.RunPilotError as e:
        if not (ns.cancel and e.kind == "cancelled"):
            raise
        job, over = {"id": ns.id, "state": "cancelled"}, True
    finally:
        handle.close()
    _print_answer(ns, out, job)
    return 0 if over or not (ns.wait or ns.cancel) else 1


def cmd_do(ns, out, stdin):
    try:
        plan = do.load(_text_of(ns.file, stdin))
    except (OSError, UnicodeDecodeError) as e:
        out.say("failed: the list can't be read: %s" % e)
        return 2
    except steps.StepError as e:
        out.say("failed: %s" % e)
        return 2

    def told(n, step, seconds, answer):
        asked = step["kind"] == "call"
        if asked and ns.fields:
            cut, missing = pick(answer, ns.fields)
            answer = cut if len(missing) < len(ns.fields) else answer       # another call's fields, or a wrong name
        out.say(do.line(n, step, seconds, answer, out.clean, None if asked else do.ANSWER_CHARS))
    handle = launcher.attach(_load_paths(ns), ns.run)
    started = time.monotonic()
    try:
        do.play(handle, plan, told, who="do")
    except do.Stopped as e:
        out.say("failed: %s" % e)
        return 1
    finally:
        handle.close()
    out.say("%d step%s played in %.1f s" % (len(plan), "" if len(plan) == 1 else "s", time.monotonic() - started))
    return 0


def cmd_events(ns, out, stdin):
    paths = _load_paths(ns)
    handle = launcher.attach(paths, ns.run, lease=False)
    try:
        return _print_records(ns, out, lambda after, limit: handle.client.events(
            after=after, wait_ms=ns.wait if after == ns.after else 0, limit=limit))
    finally:
        handle.close()


def cmd_logs(ns, out, stdin):
    paths = _load_paths(ns)
    handle = launcher.attach(paths, ns.run, lease=False)
    try:
        return _print_records(ns, out, lambda after, limit: handle.client.logs(
            after=after, min=ns.min, sig=ns.sig, limit=limit)[:3])
    finally:
        handle.close()


def cmd_selftest(ns, out, stdin):
    from . import selftest
    paths = _load_paths(ns)
    return selftest.run(paths, ns.profile, out.say, only=ns.only, allow_experimental=ns.allow_experimental)


def cmd_registry(ns, out, stdin):
    paths = _load_paths(ns)
    run_dir = paths.lab_root / "runs" / ns.run
    if not lab.RUN_ID_RE.fullmatch(ns.run) or not os.path.isdir(run_dir):
        out.say("failed: no run %s" % ns.run)
        return 2
    result = baseline.registry_restore(paths, run_dir, dry_run=not ns.yes)
    if result.get("error"):
        out.say("failed: %s" % result["error"])
        return 1
    for op in result.get("ops", []):
        out.say("%s %s" % ("restored" if ns.yes else "would restore", op.get("name") if isinstance(op, dict) else op))
    for skipped in result.get("skipped", []):
        out.say("skipped %s" % (skipped.get("name") if isinstance(skipped, dict) else skipped))
    remaining = result.get("remaining", [])
    if ns.yes:
        out.say("applied; %s" % ("nothing remains" if not remaining else "still differs: " + ", ".join(map(str, remaining))))
    else:
        out.say("dry run only; rp registry restore %s --yes applies it" % ns.run)
    return 0


def _without(text):
    try:
        return boots.choice({"without": [n.strip() for n in text.split(",") if n.strip()]})
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _count(text):
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("it has to be 1 or more")
    return n


TIMES = (("launch", "launch"), ("start", "run start"), ("steps", "steps"), ("back", "back to the title"), ("stop", "stop"))


def cmd_benchmark(ns, out, stdin):
    try:
        return benchmark.run(ns, out, cleaner(False))
    except OSError as e:
        out.say("benchmark failed: %s" % e.strerror)
        return 1


def cmd_scenario(ns, out, stdin):
    loaded = [scenario.Scenario.load(f) for f in ns.file]
    if ns.action == "check":
        for sc in loaded:
            name = "" if len(loaded) == 1 else "%s: " % sc.name
            out.say("%svalid: %d variants, %d phases, %d checks" % (
                name, len(sc.variant_names), len(sc.phases), sc.check_count))
            for line in sc.missing_pictures:
                out.say(name + line)
        return 0
    if ns.fresh and ns.keep:
        out.say("failed: --fresh and --keep can't be used together: --fresh is for a final verdict, and a kept game never gives one")
        return 2
    target_games = list(dict.fromkeys(sc.game for sc in loaded))
    if len(target_games) > 1:
        out.say("failed: scenario files target different games (%s); run one game at a time" % ", ".join(target_games))
        return 2
    chosen_game = getattr(ns, "game", None) or (target_games[0] if target_games[0] != games.DEFAULT_GAME else None)
    paths = config.load(game=chosen_game) if chosen_game is not None else config.load()
    jobs = [rounds.Job(sc, ns.variant, ns.phase) for _ in range(ns.times) for sc in loaded]
    for job in jobs[:len(loaded)]:
        out.say("running scenario %s: %s%s" % (job.sc.name, ", ".join(job.variants),
                                               ", %d times" % ns.times if ns.times > 1 else ""))
        if job.brought:
            named = [p for p in job.phases if p not in job.brought]
            out.say("playing %s, and %s, which %s on" % (", ".join(named), ", ".join(job.brought),
                                                         "it stands" if len(named) == 1 else "they stand"))
    extra = {"allow_experimental": True} if getattr(ns, "allow_experimental", False) else {}
    sets, over = rounds.play(paths, jobs, fresh=ns.fresh, say=out.progress, prepare=not ns.as_is,
                             keep=ns.keep, keep_on_fail=ns.keep_on_fail, prelaunch=ns.prelaunch, **extra)
    for line in dict.fromkeys("%s wasn't played: %s" % (job.sc.name, job.refused) for job in jobs if job.refused):
        out.say(line)
    words = [_word(job) for job in jobs if job.rs is not None]
    if len(jobs) > 1:
        out.say("%d result sets: %s" % (len(sets), ", ".join("%d %s" % (words.count(w), w)
                                                             for w in dict.fromkeys(words))))
    if over is not None:
        unplayed = sum(job.rs is None and not job.refused for job in jobs)
        rest = unplayed or any(rs["ended_early"] for rs in sets)
        out.say(over + ("; the rest wasn't played" if rest else "") + (", %d sets of it" % unplayed if unplayed else ""))
    codes = [_say_set(job, out) for job in jobs if job.rs is not None]
    # a play that ended early did so for a reason he has to see, whatever its rows say
    code = max(codes + [1 if over is not None or len(sets) < len(jobs) else 0])
    held = launcher.held_run(paths) if code == 1 else None
    if held is not None:                     # no set shows it: it is the run that kept their games from starting
        out.say(launcher.held_text(held))
        return 3
    if code != 3:                            # a held run is what matters then
        _say_issue_watch(paths, sets, out)
    return code


def _word(job):
    """What a set came to, for the variants this command was asked to play."""
    if job.rs["held"]:
        return "held"
    if job.rs["comparable"] is False:
        return "FAIL"                        # as the report grades it
    got = [job.rs["verdicts"].get(name) for name in job.variants]
    return next((word for word in ("FAIL", "INCONCLUSIVE", "SKIP") if word in got),
                "PASS" if all(word == "PASS" for word in got) else "INCONCLUSIVE")


def _say_set(job, out):
    """One set's outcome; returns the exit code it asks for."""
    rs = job.rs
    out.say("result set %s" % rs["set_id"])
    for name, r in checks.causes(rs):            # what broke at the start: everything below follows from it
        out.say("%s: FAIL %s: %s" % (name, r["name"], "; ".join(r["evidence"][:2])))
    for v in rs["variants"]:
        phases = ", ".join("%s %s" % (name, p["status"]) for name, p in v["phases"].items())
        nth = (v.get("game") or {}).get("nth") or 1
        out.say("%s (run %s, attempt %d%s): %s%s" % (
            v["variant"], v["run_id"] or "none", v["attempt"], ", run %d in its game" % nth if nth > 1 else "", phases,
            "; " + v["error"] if v["error"] else ""))
        took = ["%s %.0f s" % (label, v["times"][key]) for key, label in TIMES if key in v.get("times", {})]
        if took:
            out.say("%s took: %s" % (v["variant"], ", ".join(took)))
        stop = v.get("stop")
        diff = stop.get("diff") if isinstance(stop, dict) else None
        if isinstance(diff, dict):               # the save check of every game that ran, whatever the scenario checks
            out.say("%s saves: %s" % (v["variant"], "the save check failed: %s" % diff["error"] if "error" in diff
                                      else baseline.describe(diff, v["run_id"])))
        elif launcher.still_there(stop):
            out.say("%s saves: %s" % (v["variant"], launcher.still_there(stop)))
        elif v.get("pending") and v["run_id"]:
            out.say("%s saves: run %s is still open; its save check runs when it stops (rp stop %s)"
                    % (v["variant"], v["run_id"], v["run_id"]))
        elif v["run_id"]:
            out.say("%s saves: no save check was recorded for run %s" % (v["variant"], v["run_id"]))
        for line in launcher.missed_lines(stop) if isinstance(stop, dict) else ():
            out.say("%s: %s" % (v["variant"], line))
    if rs["held"]:
        out.say("Steam's cloud copy changed during the run, so the set stops here")
        out.say(launcher.held_text(rs["held"]["run_id"]))
        return 3
    for name, verdict in rs["verdicts"].items():
        rows = rs["rows"][name]
        out.say("%s: %s (%d of %d rows pass)" % (name, verdict, sum(r["status"] == "PASS" for r in rows), len(rows)))
        for r in rows:
            if checks.stands_out(r) and not checks.is_cause(r):
                out.say("  %s %s: %s" % (r["status"], r["name"], "; ".join(r["evidence"][:2])))
        looks = checks.looks(rows)
        if looks:
            out.say("  " + looks)
    if rs["comparable"] is not None:
        out.say("comparable: %s" % ("yes" if rs["comparable"] else "no (%s)" % "; ".join(rs["diffs"][:3])))
    if job.partial:
        out.say("only %s was played, so this set is not a pass for the scenario" % ", ".join(job.phases))
    kept = any((v.get("game") or {}).get("kept") for v in rs["variants"])
    pending = any(v.get("pending") for v in rs["variants"])
    if kept:
        out.say("this set ran in a kept game, which never gives the final verdict; --fresh plays it in its own")
    if any((v.get("game") or {}).get("nth", 1) > 1 and rs["verdicts"].get(v["variant"]) == "FAIL" for v in rs["variants"]):
        out.say("it failed in a game that had played other runs; --fresh plays it in its own")
    # A variant this command was asked to run and that ends SKIP had nothing checked. That is not a pass.
    # A variant left out with --variant is SKIP on purpose and doesn't count. The row of a run with phases left out
    # or a kept game is no check, so it doesn't count as one here.
    meta_rows = (checks.PARTIAL, checks.KEPT_GAME)
    unchecked = [name for name in job.variants
                 if all(r["status"] == "SKIP" for r in rs["rows"].get(name, []) if r["name"] not in meta_rows)]
    if unchecked:
        out.say("nothing was checked for %s, so this set is not a pass" % ", ".join(unchecked))
    bad = any(v["error"] for v in rs["variants"]) or rs["comparable"] is False or bool(unchecked)
    # With --phase or a kept game the row that says so (and AT_STOP while still open) is INCONCLUSIVE on purpose.
    def _expected_inconclusive(r):
        if r["name"] == checks.PARTIAL:
            return True
        if kept and r["name"] == checks.KEPT_GAME:
            return True
        if kept and pending and r.get("kind") in checks.AT_STOP and r["status"] == "INCONCLUSIVE":
            return True
        return False

    wrong = [r for rows in rs["rows"].values() for r in rows
             if checks.stands_out(r) and not _expected_inconclusive(r)]
    if bad or wrong or (_word(job) != "PASS" and not (job.partial or kept)):
        return 1
    if checks.no_behaviour(rs) and not (job.partial or kept):
        out.say(checks.NO_BEHAVIOUR)
    return 0


def cmd_report(ns, out, stdin):
    paths = _load_paths(ns)
    try:
        rs = report.load(paths, ns.set)
    except (FileNotFoundError, ValueError) as e:
        out.say("failed: %s" % e)
        return 1
    ctx = redact.Context.load(paths)
    md, page = report.write(paths, rs, ctx)
    out.say("report: %s" % md)
    out.say("report: %s" % page)
    folder = md.parent / "drafts"
    texts = {"TESTING-round.md": drafts.testing_round(rs, ctx)}
    for ref in [rs.get("issue")] + list(rs.get("regression") or []):
        number = str(ref or "").rsplit("#", 1)[-1]
        if number.isdigit():
            texts["issue-%s.md" % number] = drafts.issue_comment(rs, number, ctx)
    for name, text in texts.items():
        config.assert_writable(paths, folder / name)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
        out.say("draft: %s" % (folder / name))
    if ns.ring:
        word, sentence = report.overall(rs)
        title = redact.text(ns.title or "RunPilot: %s" % rs.get("scenario"), ctx)
        note = redact.text(ns.note or sentence, ctx) if ns.note else redact.text(sentence, ctx)[:140]
        target = ring.export(paths, page, title, note, ring.DEFAULT_SVG, rs.get("scenario"), keep=ns.keep)
        out.say("ring: %s" % target)
        out.say("added to the OS ring as %s" % title)
    return 0


def _say_issue_watch(paths, sets, out):
    """After sets with an autopilot round: where the watched issues stand now."""
    errors = dict.fromkeys(rs["watch_error"] for rs in sets if rs.get("watch_error"))
    for error in errors:
        out.say(error)
    if errors:
        return
    try:
        rows = issuewatch.rounds(paths)
    except OSError as e:
        out.say("the issue watch couldn't read its ledger: %s" % e)
        return
    mine = {v["run_id"] for rs in sets for v in rs["variants"]}
    if any(r["run"].partition("#")[0] in mine and r.get("autopilot") for r in rows):
        for line in issuewatch.summary(paths, rows):
            out.say(line)


def cmd_issues(ns, out, stdin):
    paths = _load_paths(ns)
    try:
        issuewatch.backfill(paths)
        rows = issuewatch.rounds(paths)
    except OSError as e:
        out.say("the issue watch couldn't read its ledger: %s" % e)
        return 1
    for line in issuewatch.summary(paths, rows):
        out.say(line)
    return 0


def cmd_check(ns, out, stdin):
    paths = _load_paths(ns)
    summary, code = quickcheck.run(paths, ns.mod, source=ns.source, profile=ns.profile, extra_deps=ns.deps,
                                   base=ns.base, say=out.progress)
    for line in quickcheck.format_report(summary):
        out.say(line)
    return code


def cmd_gate(ns, out, stdin):
    """Exit code 1 means that an update breaks the pack, so whatever keeps the gate from its work has 2, or 3 when it is
    a held run."""
    try:
        paths = _load_paths(ns)
        if paths.game != games.DEFAULT_GAME:
            raise gate_run.Refused("rp gate plays Risk of Rain 2's pack (scenarios/pack-boot.yaml); %s has none yet"
                                   % paths.spec.name)
        if ns.action == "ignore":
            out.say(_gate_ignore(paths, ns.sig, ns.why))
            return 0
        if ns.sig:
            raise gate_run.Refused("only gate ignore takes a signature")
        if ns.action == "plan":
            found = gate_run.plan(paths, ns.source, ns.updates, ns.play, ns.fresh)
            for line in _gate_plan(found):
                out.say(line)
            return 0
        if ns.action == "last":
            result = gate_report.last(paths)
            if result is None:
                raise gate_run.Refused("no gate is on file; rp gate run plays one")
            _gate_shown(paths, result, ns.ring, out)
            return 0
        if ns.action == "game":
            result, code = gate_run.game(paths, ns.source, ns.play, ns.fresh, out.progress)
        else:
            result, code = gate_run.run(paths, ns.source, ns.updates, ns.play, ns.fresh, not ns.no_search, ns.max_search,
                                        out.progress)
        if result["word"] == "no updates":
            out.say("no updates: %s" % result["why"])
        else:
            _gate_shown(paths, result, ns.ring, out)
        return code
    except launcher.HeldRun:
        raise
    except ERRORS + (gate_run.Refused, OSError) as e:
        out.say("failed: %s" % e)
        return 2


def _gate_shown(paths, result, to_ring, out):
    for line in gate_report.lines(result, out.clean):
        out.say(line)
    ctx = redact.Context.load(paths)
    page = gate_report.write(paths, result, ctx)
    out.say("report: %s" % page)
    if to_ring:
        title, note = gate_report.title(result), redact.text(gate_report.headline(result)[1], ctx)[:140]
        out.say("ring: %s" % ring.export(paths, page, title, note, gate_report.SVG, "update-gate"))
        out.say("added to the OS ring as %s" % title)


def _gate_ignore(paths, sig, why):
    if not sig or not (why or "").strip():
        raise gate_run.Refused("say which error is harmless, and why: rp gate ignore <signature> --why TEXT")
    rec = next((r[where][sig] for r in reversed(gate.rows(paths)) for where in ("boot", "inplay") if sig in r[where]), None)
    if rec is None:
        raise gate_run.Refused("no run on file has an error with signature %s; the report's page lists them" % sig)
    gate.ignore(paths, sig, why, datetime.now().date().isoformat())
    return "ignored from now on: %s: %s" % (sig, rec["text"])


def _gate_plan(found):
    changes = found["changes"]
    if not changes["updates"] and not changes["untakeable"]:
        yield "no updates"
    for name, (old, new) in changes["updates"].items():
        yield "%s %s %s %s" % (name, old, profiles.ARROW, new)
    for name, new in changes["added"].items():
        yield "%s %s comes along: an update needs it" % (name, new)
    for name, why in changes["untakeable"].items():
        yield "not tested: %s: %s" % (name, why)
    yield from changes["notes"]
    if changes["updates"]:
        yield "up to %d launches, and %d more at most to find an update that breaks something" % (
            found["launches"], gate_run.MAX_SEARCH)
        yield "%.1f GB needed on the lab's disk, %.1f GB free" % (found["gb"], found["free_gb"])


COMMANDS = {"boots": cmd_boots, "check": cmd_check, "game": cmd_game, "games": cmd_games, "gate": cmd_gate,
            "issues": cmd_issues, "report": cmd_report, "lab": cmd_lab, "profile": cmd_profile, "doctor": cmd_doctor,
            "launch": cmd_launch, "stop": cmd_stop, "status": cmd_status, "watch": cmd_watch, "call": cmd_call,
            "job": cmd_job, "do": cmd_do, "events": cmd_events, "logs": cmd_logs, "selftest": cmd_selftest,
            "registry": cmd_registry, "scenario": cmd_scenario, "benchmark": cmd_benchmark}
