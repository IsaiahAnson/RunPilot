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

from . import games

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
    game: str = games.DEFAULT_GAME

    @property
    def spec(self):
        root = self.repo_root if (self.repo_root / "games").is_dir() else games.REPO_ROOT
        return games.load(self.game, repo_root=root)

    @property
    def game_data_dir(self):
        data = self.spec.launch.data_dir
        return self.game_dir / data if data else self.game_dir

    @property
    def steam_app_id(self):
        return self.spec.launch.steam_app_id


# Writes never land under these, even when they sit inside temp (the game's crash folder does).
_PROTECTED = ("tmm_data", "steam_dir", "game_dir", "locallow", "crash_dir")
_ALLOWED = ("lab_root", "repo_root", "artifacts_dir")
_PATH_FIELDS = tuple(f.name for f in fields(Paths) if f.name != "game")


def _rel_path(base, rel, fallback):
    if rel is None:
        return base / fallback
    out = base
    for part in rel.replace("\\", "/").split("/"):
        out = out / part
    return out


def _default_lab(home, spec):
    """A game with a lab of its own from before (Risk of Rain 2: RoR2TestLab) keeps it: its held runs, lock and member
    check live there, and a RunPilotLab folder that merely exists must not move the lab away from them."""
    if spec.safety.lab_dir_legacy:
        return home / spec.safety.lab_dir_legacy
    return home / "RunPilotLab" / spec.id


def load(env=None, game=None):
    """Paths for this PC. RUNPILOT_GAME, _LAB, _GAME_DIR, _STEAM_DIR, _STEAM_ID3 and _ARTIFACTS override defaults."""
    env = os.environ if env is None else env
    game_id = game if game is not None else env.get("RUNPILOT_GAME") or games.DEFAULT_GAME
    try:
        spec = games.load(game_id)
    except games.GameError as e:
        raise ConfigError(str(e)) from None

    home = _system_dir(env, "USERPROFILE")
    if home is None:
        raise ConfigError("USERPROFILE isn't set")
    appdata = _system_dir(env, "APPDATA") or home / "AppData" / "Roaming"
    localappdata = _system_dir(env, "LOCALAPPDATA") or home / "AppData" / "Local"
    temp = _system_dir(env, "TEMP") or _system_dir(env, "TMP") or localappdata / "Temp"
    program_files_x86 = _system_dir(env, "ProgramFiles(x86)") or Path(r"C:\Program Files (x86)")

    steam = _override(env, "RUNPILOT_STEAM_DIR") or program_files_x86 / "Steam"
    override_game = _override(env, "RUNPILOT_GAME_DIR")
    if override_game is not None:
        game_dir = override_game
    elif not spec.has_steam and PureWindowsPath(spec.launch.install_dir).is_absolute():
        game_dir = Path(spec.launch.install_dir)
    else:
        game_dir = steam / "steamapps" / "common" / spec.launch.install_dir
    if spec.has_steam and (game_dir.parent.name.lower() != "common" or game_dir.parent.parent.name.lower() != "steamapps"):
        raise ConfigError("the game folder must sit in a Steam library, as <library>\\steamapps\\common\\<game>")
    id3 = env.get("RUNPILOT_STEAM_ID3")
    if id3 is not None:
        id3 = _check_id3(id3, "RUNPILOT_STEAM_ID3")
    elif spec.has_steam:
        id3 = _find_id3(steam, spec)
    else:
        id3 = "1"

    app_id = spec.launch.steam_app_id or "0"
    user = steam / "userdata" / id3
    tmm = appdata / "Thunderstore Mod Manager" / "DataFolder"
    tmm_slug = spec.mod_manager.tmm_slug or spec.id
    return Paths(
        lab_root=_override(env, "RUNPILOT_LAB") or _default_lab(home, spec),
        game_dir=game_dir,
        game_exe=game_dir / spec.launch.exe,
        managed_dir=_rel_path(game_dir, spec.launch.managed_rel, "Managed"),
        game_config_dir=_rel_path(game_dir, spec.launch.config_rel, "Config"),
        run_history_dir=_rel_path(game_dir, spec.launch.history_rel, "RunHistory"),
        appmanifest=game_dir.parent.parent / ("appmanifest_%s.acf" % app_id),
        steam_dir=steam,
        steam_exe=steam / "steam.exe",
        steam_id3=id3,
        user_dir=user,
        app_user_dir=user / app_id,
        remote_dir=user / app_id / "remote",
        localconfig=user / "config" / "localconfig.vdf",
        loginusers=steam / "config" / "loginusers.vdf",
        gameprocess_log=steam / "logs" / "gameprocess_log.txt",
        stats_bin=steam / "appcache" / "stats" / ("UserGameStats_%s_%s.bin" % (id3, app_id)),
        tmm_data=tmm,
        tmm_profiles=tmm / tmm_slug / "profiles",
        locallow=_rel_path(home / "AppData" / "LocalLow", spec.safety.locallow_rel, spec.id),
        crash_dir=_rel_path(temp, spec.safety.crash_rel, spec.id + "_Crashes"),
        artifacts_dir=_override(env, "RUNPILOT_ARTIFACTS") or home / "Projects" / "rubric-agentic-os-v2" / "artifacts",
        repo_root=REPO_ROOT,
        python_exe=localappdata / "Python" / "bin" / "python.exe",
        game=spec.id,
    )


def to_json(paths):
    """Every field as a string, for run.json. Omits game for the default game (ror2) to keep old records compatible."""
    out = {name: str(getattr(paths, name)) for name in _PATH_FIELDS}
    if paths.game != games.DEFAULT_GAME:
        out["game"] = paths.game
    return out


def from_json(d):
    """Paths from a to_json() record. Reads nothing from the environment."""
    if not isinstance(d, dict):
        raise ConfigError("a stored paths record must be a JSON object")
    required = list(_PATH_FIELDS)
    allowed = set(required) | {"game"}
    missing = [n for n in required if n not in d]
    extra = sorted(k for k in d if k not in allowed)
    if missing or extra:
        raise ConfigError("the stored paths record doesn't match: missing %s, unknown %s" % (missing, extra))
    values = {}
    for name in required:
        value = d[name]
        if not isinstance(value, str) or not value:
            raise ConfigError("stored %s must be a non-empty string" % name)
        if name == "steam_id3":
            values[name] = _check_id3(value, "stored steam_id3")
        else:
            values[name] = _absolute(value, "stored " + name)
    game_id = d.get("game", games.DEFAULT_GAME)
    manifest_root = values["repo_root"] if (values["repo_root"] / "games").is_dir() else games.REPO_ROOT
    try:
        games.load(game_id, repo_root=manifest_root)
    except games.GameError as e:
        raise ConfigError("stored game is invalid: %s" % e) from None
    values["game"] = game_id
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


def home_dir(paths):
    """The user's home folder inferred from paths.locallow (<home>\\AppData\\LocalLow\\...)."""
    for parent in paths.locallow.parents:
        if parent.name.lower() == "appdata":
            return parent.parent
    return paths.locallow.parents[3]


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


def _find_id3(steam, spec=None):
    """The Steam account whose cloud folder for this game changed last; for games without classic Steam Cloud
    `remote/` files (Auto-Cloud via remotecache.vdf or non-cloud games), falls back to remotecache.vdf then
    the newest userdata account holding localconfig.vdf."""
    app_id = spec.launch.steam_app_id if spec is not None else APP_ID
    name = spec.name if spec is not None else GAME_NAME
    require_remote = spec.safety.save_mode == "cloud-redirect" if spec is not None else True
    best = None
    autocloud = None
    fallback = None
    try:
        entries = list(os.scandir(steam / "userdata"))
    except OSError:
        entries = []
    for entry in entries:
        if not _ID3.fullmatch(entry.name) or int(entry.name) >= 2 ** 32 or not entry.is_dir():
            continue
        if app_id:
            remote = Path(entry.path) / app_id / "remote"
            if remote.is_dir():
                key = (_newest_mtime(remote), entry.name)
                if best is None or key > best:
                    best = key
            elif not require_remote:
                cache = Path(entry.path) / app_id / "remotecache.vdf"
                if cache.is_file():
                    key = (os.stat(cache).st_mtime, entry.name)
                    if autocloud is None or key > autocloud:
                        autocloud = key
        if not require_remote:
            localcfg = Path(entry.path) / "config" / "localconfig.vdf"
            if localcfg.is_file():
                key = (os.stat(localcfg).st_mtime, entry.name)
                if fallback is None or key > fallback:
                    fallback = key
    chosen = best or autocloud or fallback
    if chosen is None:
        raise ConfigError("no Steam account here has %s cloud files; set RUNPILOT_STEAM_ID3" % name)
    return chosen[1]


def _newest_mtime(folder):
    newest = os.stat(folder).st_mtime
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            try:
                newest = max(newest, os.stat(os.path.join(root, name), follow_symlinks=False).st_mtime)
            except OSError:
                pass
    return newest
