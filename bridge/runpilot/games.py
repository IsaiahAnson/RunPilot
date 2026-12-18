"""Game registry: declarative manifests describing each supported game's connector, launch, mod manager, and
safety surfaces.

Every game lives in `<repo_root>/games/<id>/game.yaml`. Only checked-in manifests are loaded by game id;
paths are validated against traversal so no caller can escape `games/`.
"""

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

DEFAULT_GAME = "ror2"
REPO_ROOT = Path(__file__).resolve().parents[2]

GAME_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
VALID_STATUSES = ("verified", "experimental")
VALID_CONNECTORS = ("unity-bepinex5", "unity-il2cpp", "unreal-ue4ss", "unreal-native", "sdk", "external-watch")
VALID_LAUNCH_PROVIDERS = ("steam-doorstop", "steam-ue4ss", "steam-direct", "direct")
VALID_MOD_PROVIDERS = ("thunderstore-bepinex5", "thunderstore-ue4ss", "local", "none")
VALID_SAVE_MODES = ("cloud-redirect", "persist-redirect", "ue-userdir", "write-jail", "none")
VALID_SOURCE_KINDS = ("tree", "top", "file")
_HKCU_SOFTWARE = "HKCU\\Software\\"


class GameError(Exception):
    """A game manifest is missing, unknown, or invalid."""


@dataclass(frozen=True)
class BaselineSourceSpec:
    key: str
    path: str
    kind: str
    required: bool


@dataclass(frozen=True)
class LaunchSpec:
    provider: str
    steam_app_id: str | None
    install_dir: str
    exe: str
    data_dir: str | None
    managed_rel: str | None
    config_rel: str | None
    history_rel: str | None
    language_rel: str | None
    crash_exes: tuple
    gui_exes: tuple
    window_width: int
    window_height: int
    extra_args: tuple


@dataclass(frozen=True)
class ModManagerSpec:
    provider: str
    tmm_slug: str | None
    excluded_packages: tuple
    contaminating_packages: tuple
    mmhook_file: str | None
    members_file: str | None
    plugin_dll: str | None = None
    adapter_dll: str | None = None
    guard_manifest: str | None = None


@dataclass(frozen=True)
class SafetySpec:
    lab_dir_legacy: str | None
    save_mode: str
    locallow_rel: str | None
    crash_rel: str | None
    registry_key: str | None
    crossplay_registry_prefix: str | None
    steam_cloud: bool
    baseline_sources: tuple


@dataclass(frozen=True)
class GameSpec:
    id: str
    name: str
    status: str
    connector: str
    tier: int
    launch: LaunchSpec
    mod_manager: ModManagerSpec
    safety: SafetySpec
    manifest_path: Path

    @property
    def is_verified(self):
        return self.status == "verified"

    @property
    def has_steam(self):
        return self.launch.steam_app_id is not None

    @property
    def has_doorstop(self):
        return self.launch.provider == "steam-doorstop"


def check_id(game_id):
    if not isinstance(game_id, str) or not GAME_ID_RE.fullmatch(game_id):
        raise GameError("game id must be 1 to 32 lowercase letters, digits and hyphens: %r" % (game_id,))
    return game_id


def _need(cond, what):
    if not cond:
        raise GameError(what)


def _opt_str(mapping, key, where):
    val = mapping.get(key)
    if val is None:
        return None
    _need(isinstance(val, str) and bool(val.strip()), "%s.%s must be a non-empty string or null" % (where, key))
    return val


def _stated(mapping, key, where):
    """A safety field each manifest must state, null included: leaving it out would turn its check into a pass."""
    _need(key in mapping, "%s.%s must be stated (null if the game has none)" % (where, key))
    return mapping


def _req_str(mapping, key, where):
    val = mapping.get(key)
    _need(isinstance(val, str) and bool(val.strip()), "%s.%s must be a non-empty string" % (where, key))
    return val


def _str_tuple(mapping, key, where):
    raw = mapping.get(key) or []
    _need(isinstance(raw, list) and all(isinstance(x, str) and x for x in raw),
          "%s.%s must be a list of non-empty strings" % (where, key))
    return tuple(raw)


def _check_registry_key(key, where):
    if key is None:
        return None
    _need(isinstance(key, str) and key.startswith(_HKCU_SOFTWARE),
          "%s.registry_key must start with %s" % (where, _HKCU_SOFTWARE))
    parts = key[len(_HKCU_SOFTWARE):].split("\\")
    _need(bool(parts) and all(p and p not in (".", "..") and "/" not in p and "\0" not in p for p in parts),
          "%s.registry_key has an invalid component: %r" % (where, key))
    return key


def _file_name(value, where):
    """A file directly in RunPilot's folder: refresh removes anything in a sub-folder there."""
    _need(value is None or not re.search(r"[\\/:]", value), "%s must be a plain file name, not %r" % (where, value))
    return value


def _check_rel(value, where):
    if value is None:
        return None
    parts = re.split(r"[\\/]", value)
    _need(all(p not in ("", ".", "..") for p in parts) and ":" not in value,
          "%s must be a clean relative path, not %r" % (where, value))
    return value


def _parse_launch(raw, where):
    _need(isinstance(raw, dict), "%s.launch must be a mapping" % where)
    provider = _req_str(raw, "provider", where + ".launch")
    _need(provider in VALID_LAUNCH_PROVIDERS, "%s.launch.provider must be one of %s" % (where, ", ".join(VALID_LAUNCH_PROVIDERS)))
    steam_app_id = _opt_str(raw, "steam_app_id", where + ".launch")
    if provider.startswith("steam-"):
        _need(steam_app_id is not None and steam_app_id.isdigit(),
              "%s.launch.steam_app_id must be digits for Steam providers" % where)
    win = raw.get("window") or {}
    _need(isinstance(win, dict), "%s.launch.window must be a mapping" % where)
    width = win.get("width", 1280)
    height = win.get("height", 720)
    _need(isinstance(width, int) and not isinstance(width, bool) and width > 0
          and isinstance(height, int) and not isinstance(height, bool) and height > 0,
          "%s.launch.window width and height must be positive integers" % where)
    return LaunchSpec(
        provider=provider,
        steam_app_id=steam_app_id,
        install_dir=_req_str(raw, "install_dir", where + ".launch"),
        exe=_req_str(raw, "exe", where + ".launch"),
        data_dir=_opt_str(raw, "data_dir", where + ".launch"),
        managed_rel=_check_rel(_opt_str(raw, "managed_rel", where + ".launch"), where + ".launch.managed_rel"),
        config_rel=_check_rel(_opt_str(raw, "config_rel", where + ".launch"), where + ".launch.config_rel"),
        history_rel=_check_rel(_opt_str(raw, "history_rel", where + ".launch"), where + ".launch.history_rel"),
        language_rel=_check_rel(_opt_str(raw, "language_rel", where + ".launch"), where + ".launch.language_rel"),
        crash_exes=tuple(x.lower() for x in _str_tuple(raw, "crash_exes", where + ".launch")),
        gui_exes=tuple(x.lower() for x in _str_tuple(raw, "gui_exes", where + ".launch")),
        window_width=width,
        window_height=height,
        extra_args=_str_tuple(raw, "extra_args", where + ".launch"),
    )


def _parse_mod_manager(raw, where):
    _need(isinstance(raw, dict), "%s.mod_manager must be a mapping" % where)
    provider = _req_str(raw, "provider", where + ".mod_manager")
    _need(provider in VALID_MOD_PROVIDERS,
          "%s.mod_manager.provider must be one of %s" % (where, ", ".join(VALID_MOD_PROVIDERS)))
    tmm_slug = _opt_str(raw, "tmm_slug", where + ".mod_manager")
    if provider.startswith("thunderstore-"):
        _need(tmm_slug is not None, "%s.mod_manager.tmm_slug is required for Thunderstore providers" % where)
    return ModManagerSpec(
        provider=provider,
        tmm_slug=tmm_slug,
        excluded_packages=_str_tuple(raw, "excluded_packages", where + ".mod_manager"),
        contaminating_packages=_str_tuple(_stated(raw, "contaminating_packages", where + ".mod_manager"),
                                          "contaminating_packages", where + ".mod_manager"),
        mmhook_file=_check_rel(_opt_str(raw, "mmhook_file", where + ".mod_manager"), where + ".mod_manager.mmhook_file"),
        members_file=_check_rel(_opt_str(_stated(raw, "members_file", where + ".mod_manager"), "members_file",
                                         where + ".mod_manager"), where + ".mod_manager.members_file"),
        plugin_dll=_file_name(_check_rel(_opt_str(raw, "plugin_dll", where + ".mod_manager"), where + ".mod_manager.plugin_dll"),
                              where + ".mod_manager.plugin_dll"),
        adapter_dll=_file_name(_check_rel(_opt_str(raw, "adapter_dll", where + ".mod_manager"), where + ".mod_manager.adapter_dll"),
                               where + ".mod_manager.adapter_dll"),
        guard_manifest=_check_rel(_opt_str(raw, "guard_manifest", where + ".mod_manager"), where + ".mod_manager.guard_manifest"),
    )


def _parse_safety(raw, where):
    _need(isinstance(raw, dict), "%s.safety must be a mapping" % where)
    save_mode = _req_str(raw, "save_mode", where + ".safety")
    _need(save_mode in VALID_SAVE_MODES, "%s.safety.save_mode must be one of %s" % (where, ", ".join(VALID_SAVE_MODES)))
    steam_cloud = _stated(raw, "steam_cloud", where + ".safety")["steam_cloud"]
    _need(isinstance(steam_cloud, bool), "%s.safety.steam_cloud must be true or false" % where)
    raw_sources = raw.get("baseline_sources")
    _need(isinstance(raw_sources, list) and len(raw_sources) > 0,
          "%s.safety.baseline_sources must be a non-empty list" % where)
    sources = []
    seen = set()
    for i, item in enumerate(raw_sources):
        item_where = "%s.safety.baseline_sources[%d]" % (where, i)
        _need(isinstance(item, dict), "%s must be a mapping" % item_where)
        key = _req_str(item, "key", item_where)
        _need(key not in seen, "%s duplicates baseline source key %r" % (item_where, key))
        seen.add(key)
        path = _req_str(item, "path", item_where)
        kind = _req_str(item, "kind", item_where)
        _need(kind in VALID_SOURCE_KINDS, "%s.kind must be one of %s" % (item_where, ", ".join(VALID_SOURCE_KINDS)))
        req = item.get("required", False)
        _need(isinstance(req, bool), "%s.required must be true or false" % item_where)
        sources.append(BaselineSourceSpec(key=key, path=path, kind=kind, required=req))
    return SafetySpec(
        lab_dir_legacy=_check_rel(_opt_str(_stated(raw, "lab_dir_legacy", where + ".safety"), "lab_dir_legacy",
                                           where + ".safety"), where + ".safety.lab_dir_legacy"),
        save_mode=save_mode,
        locallow_rel=_check_rel(_opt_str(raw, "locallow_rel", where + ".safety"), where + ".safety.locallow_rel"),
        crash_rel=_check_rel(_opt_str(raw, "crash_rel", where + ".safety"), where + ".safety.crash_rel"),
        registry_key=_check_registry_key(_stated(raw, "registry_key", where + ".safety").get("registry_key"),
                                         where + ".safety"),
        crossplay_registry_prefix=_opt_str(_stated(raw, "crossplay_registry_prefix", where + ".safety"),
                                           "crossplay_registry_prefix", where + ".safety"),
        steam_cloud=steam_cloud,
        baseline_sources=tuple(sources),
    )


def load_manifest(path):
    """Reads and validates one game.yaml manifest from disk."""
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise GameError("no game manifest at %s" % path.name) from None
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise GameError("can't read game manifest %s: %s" % (path.name, e)) from None
    _need(isinstance(raw, dict), "game manifest %s must be a YAML mapping" % path.name)
    gid = check_id(raw.get("id"))
    where = "games/%s" % gid
    name = _req_str(raw, "name", where)
    status = _req_str(raw, "status", where)
    _need(status in VALID_STATUSES, "%s.status must be one of %s" % (where, ", ".join(VALID_STATUSES)))
    connector = _req_str(raw, "connector", where)
    _need(connector in VALID_CONNECTORS, "%s.connector must be one of %s" % (where, ", ".join(VALID_CONNECTORS)))
    tier = raw.get("tier")
    _need(isinstance(tier, int) and not isinstance(tier, bool) and 0 <= tier <= 3,
          "%s.tier must be an integer from 0 to 3" % where)
    launch = _parse_launch(raw.get("launch"), where)
    # the Unreal plugin reads its session and save folder from the command line RunPilot starts the game with
    _need(connector != "unreal-native" or launch.provider == "direct",
          "%s.launch.provider must be direct for the unreal-native connector" % where)
    return GameSpec(
        id=gid,
        name=name,
        status=status,
        connector=connector,
        tier=tier,
        launch=launch,
        mod_manager=_parse_mod_manager(raw.get("mod_manager"), where),
        safety=_parse_safety(raw.get("safety"), where),
        manifest_path=path.resolve(),
    )


@lru_cache(maxsize=64)
def _load_cached(root_str, game_id):
    path = Path(root_str) / "games" / game_id / "game.yaml"
    if not path.is_file():
        known = [g.id for g in list_games(Path(root_str))]
        raise GameError("unknown game %r; known games: %s" % (game_id, ", ".join(known) or "(none)"))
    spec = load_manifest(path)
    if spec.id != game_id:
        raise GameError("games/%s/game.yaml declares mismatched id %r" % (game_id, spec.id))
    return spec


def load(game_id=DEFAULT_GAME, repo_root=None):
    """Loads the validated GameSpec for game_id from `<repo_root>/games/<game_id>/game.yaml`."""
    gid = check_id(game_id)
    root = Path(REPO_ROOT if repo_root is None else repo_root).resolve()
    return _load_cached(str(root), gid)


def clear_cache():
    _load_cached.cache_clear()


def list_games(repo_root=None):
    """All valid GameSpecs checked into `<repo_root>/games/`, with ror2 first then alphabetical."""
    root = Path(REPO_ROOT if repo_root is None else repo_root).resolve()
    folder = root / "games"
    if not folder.is_dir():
        return []
    found = []
    for entry in sorted(folder.iterdir()):
        if not entry.is_dir() or not GAME_ID_RE.fullmatch(entry.name):
            continue
        manifest = entry / "game.yaml"
        if manifest.is_file():
            found.append(load(entry.name, repo_root=root))
    found.sort(key=lambda g: (0 if g.id == DEFAULT_GAME else 1, g.id))
    return found


def schema_path(game_id=DEFAULT_GAME, repo_root=None):
    """Path to `<repo_root>/games/<game_id>/schema.yaml`, or None when absent."""
    gid = check_id(game_id)
    root = Path(REPO_ROOT if repo_root is None else repo_root).resolve()
    path = root / "games" / gid / "schema.yaml"
    return path if path.is_file() else None


def registry_keys(repo_root=None):
    """{game_id: hkcu_key} for every registered game that tracks a Windows registry key."""
    return {g.id: g.safety.registry_key for g in list_games(repo_root) if g.safety.registry_key}
