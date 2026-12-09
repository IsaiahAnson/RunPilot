"""Where everything lives: the lab, the game, Steam, the mod manager and the report folder.

load() reads the environment once. After that the paths travel as JSON (to_json / from_json), so a process
started for a run uses the same folders as the launch that started it. assert_writable() is the bridge's
write boundary: the lab, the repo, the report folder and temp, and never the game's, Steam's or the mod
manager's folders.
"""

import os
import re
import tempfile
from dataclasses import dataclass, fields
from pathlib import Path, PureWindowsPath

APP_ID = "632360"
GAME_NAME = "Risk of Rain 2"
REPO_ROOT = Path(__file__).resolve().parents[2]

_ID3 = re.compile(r"[1-9][0-9]{0,9}")


class ConfigError(Exception):
    """The environment or a stored paths record doesn't describe a usable setup."""


class UnsafePathError(Exception):
    """A write aimed outside the lab, the repo, the report folder and temp, or into a protected folder."""


@dataclass(frozen=True)
class Paths:
    lab_root: Path
    game_dir: Path
    game_exe: Path
    managed_dir: Path
    game_config_dir: Path
    run_history_dir: Path
    appmanifest: Path
    steam_dir: Path
    steam_exe: Path
    steam_id3: str
    user_dir: Path
    app_user_dir: Path
    remote_dir: Path
    localconfig: Path
    loginusers: Path
    gameprocess_log: Path
    stats_bin: Path
    tmm_data: Path
    tmm_profiles: Path
    locallow: Path
    crash_dir: Path
    artifacts_dir: Path
    repo_root: Path
    python_exe: Path


# Writes never land under these, even when they sit inside temp (the game's crash folder does).
_PROTECTED = ("tmm_data", "steam_dir", "game_dir", "locallow", "crash_dir")
_ALLOWED = ("lab_root", "repo_root", "artifacts_dir")


def load(env=None):
    """Paths for this PC. RUNPILOT_LAB, _GAME_DIR, _STEAM_DIR, _STEAM_ID3 and _ARTIFACTS override the defaults."""
    env = os.environ if env is None else env
    home = _system_dir(env, "USERPROFILE")
    if home is None:
        raise ConfigError("USERPROFILE isn't set")
    appdata = _system_dir(env, "APPDATA") or home / "AppData" / "Roaming"
    localappdata = _system_dir(env, "LOCALAPPDATA") or home / "AppData" / "Local"
    temp = _system_dir(env, "TEMP") or _system_dir(env, "TMP") or localappdata / "Temp"
    program_files_x86 = _system_dir(env, "ProgramFiles(x86)") or Path(r"C:\Program Files (x86)")

    steam = _override(env, "RUNPILOT_STEAM_DIR") or program_files_x86 / "Steam"
    game = _override(env, "RUNPILOT_GAME_DIR") or steam / "steamapps" / "common" / GAME_NAME
    if game.parent.name.lower() != "common" or game.parent.parent.name.lower() != "steamapps":
        raise ConfigError("the game folder must sit in a Steam library, as <library>\\steamapps\\common\\<game>")
    id3 = env.get("RUNPILOT_STEAM_ID3")
    id3 = _check_id3(id3, "RUNPILOT_STEAM_ID3") if id3 is not None else _find_id3(steam)

    data = game / (GAME_NAME + "_Data")
    user = steam / "userdata" / id3
    tmm = appdata / "Thunderstore Mod Manager" / "DataFolder"
    return Paths(
        lab_root=_override(env, "RUNPILOT_LAB") or home / "RoR2TestLab",
        game_dir=game,
        game_exe=game / (GAME_NAME + ".exe"),
        managed_dir=data / "Managed",
        game_config_dir=data / "Config",
        run_history_dir=data / "RunReports" / "History",
        appmanifest=game.parent.parent / ("appmanifest_%s.acf" % APP_ID),
        steam_dir=steam,
        steam_exe=steam / "steam.exe",
        steam_id3=id3,
        user_dir=user,
        app_user_dir=user / APP_ID,
        remote_dir=user / APP_ID / "remote",
        localconfig=user / "config" / "localconfig.vdf",
        loginusers=steam / "config" / "loginusers.vdf",
        gameprocess_log=steam / "logs" / "gameprocess_log.txt",
        stats_bin=steam / "appcache" / "stats" / ("UserGameStats_%s_%s.bin" % (id3, APP_ID)),
        tmm_data=tmm,
        tmm_profiles=tmm / "RiskOfRain2" / "profiles",
        locallow=home / "AppData" / "LocalLow" / "Hopoo Games, LLC" / GAME_NAME,
        crash_dir=temp / "Hopoo Games, LLC" / GAME_NAME / "Crashes",
        artifacts_dir=_override(env, "RUNPILOT_ARTIFACTS") or home / "Projects" / "rubric-agentic-os-v2" / "artifacts",
        repo_root=REPO_ROOT,
        python_exe=localappdata / "Python" / "bin" / "python.exe",
    )


def to_json(paths):
    """Every field as a string, for run.json."""
    return {f.name: str(getattr(paths, f.name)) for f in fields(Paths)}


def from_json(d):
    """Paths from a to_json() record. Reads nothing from the environment."""
    if not isinstance(d, dict):
        raise ConfigError("a stored paths record must be a JSON object")
    names = [f.name for f in fields(Paths)]
    missing = [n for n in names if n not in d]
    extra = sorted(k for k in d if k not in names)
    if missing or extra:
        raise ConfigError("the stored paths record doesn't match: missing %s, unknown %s" % (missing, extra))
    values = {}
    for name in names:
        value = d[name]
        if not isinstance(value, str) or not value:
            raise ConfigError("stored %s must be a non-empty string" % name)
        if name == "steam_id3":
            values[name] = _check_id3(value, "stored steam_id3")
        else:
            values[name] = _absolute(value, "stored " + name)
    return Paths(**values)


def assert_writable(paths, path):
    """The resolved path when the bridge may write there, else UnsafePathError.

    Allowed: under the lab, the repo, the report folder or the system temp folder. Refused whatever else
    holds: under the mod manager's DataFolder, Steam, the game, LocalLow, the game's crash folder, or an
    AppData folder outside temp. Links and junctions are resolved first, so they can't smuggle a write out.
    """
    if not isinstance(paths, Paths):
        raise TypeError("assert_writable needs a config.Paths")
    real = _real(path)
    for name in _PROTECTED:
        if _under(real, _real(getattr(paths, name))):
            raise UnsafePathError("refusing to write under %s: %s" % (name, real))
    in_temp = _under(real, _real(tempfile.gettempdir()))
    if not in_temp and any(part.lower() == "appdata" for part in real.parts):
        raise UnsafePathError("refusing to write in an AppData folder outside temp: %s" % real)
    if in_temp or any(_under(real, _real(getattr(paths, name))) for name in _ALLOWED):
        return real
    raise UnsafePathError("refusing to write outside the lab, the repo, the report folder and temp: %s" % real)


def _real(path):
    return Path(os.path.realpath(os.fspath(path)))


def _under(child, root):
    c, r = os.path.normcase(str(child)), os.path.normcase(str(root))
    try:
        return os.path.commonpath([c, r]) == r
    except ValueError:   # different drives
        return False


def _absolute(value, what):
    if not PureWindowsPath(value).is_absolute():
        raise ConfigError("%s must be an absolute path" % what)
    return Path(value)


def _system_dir(env, name):
    value = env.get(name)
    return _absolute(value, name) if value else None


def _override(env, name):
    value = env.get(name)
    if value is None:
        return None
    if not value:
        raise ConfigError("%s is set but empty" % name)
    return _absolute(value, name)


def _check_id3(value, what):
    if not isinstance(value, str) or not _ID3.fullmatch(value) or int(value) >= 2 ** 32:
        raise ConfigError("%s must be a Steam account id (digits)" % what)
    return value


def _find_id3(steam):
    """The account whose Risk of Rain 2 cloud folder changed last."""
    best = None
    try:
        entries = list(os.scandir(steam / "userdata"))
    except OSError:
        entries = []
    for entry in entries:
        if not _ID3.fullmatch(entry.name) or int(entry.name) >= 2 ** 32 or not entry.is_dir():
            continue
        remote = Path(entry.path) / APP_ID / "remote"
        if remote.is_dir():
            key = (_newest_mtime(remote), entry.name)
            if best is None or key > best:
                best = key
    if best is None:
        raise ConfigError("no Steam account here has Risk of Rain 2 cloud files; set RUNPILOT_STEAM_ID3")
    return best[1]


def _newest_mtime(folder):
    newest = os.stat(folder).st_mtime
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            try:
                newest = max(newest, os.stat(os.path.join(root, name), follow_symlinks=False).st_mtime)
            except OSError:
                pass
    return newest
