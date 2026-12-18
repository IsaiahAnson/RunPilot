"""Multi-engine game scanner and manifest scaffolder (`rp game scan` and `rp game init`).

Inspects any Windows game directory read-only to identify:
  - Engine: unity-mono, unity-il2cpp, unreal, godot, or native
  - Launch provider: steam-doorstop, steam, or direct-exe (plus Steam AppID when in a Steam library)
  - Best connector and tier: unity-bepinex5 (Tier 1) vs external-watch (Tier 0)
  - Managed SDKs for Unity Mono: Facepunch v1/v2, Steamworks.NET, Photon PUN, Unity NGO, Mirror, ES3, Unity 6 Insights
  - Unity app.info company/product names -> relative LocalLow path and HKCU registry key (zero personal paths)

`init_game` writes schema-valid games/<id>/{game.yaml, schema.yaml, guard-manifest.json} with status: experimental
and immediately validates them through games.load() and catalog.for_game().
"""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from . import catalog, games, launcher

_IGNORE_EXES = frozenset((
    "unitycrashhandler64.exe", "unitycrashhandler32.exe", "crashreportclient.exe",
    "bepinex_gui.exe", "unins000.exe", "uninstall.exe", "dxsetup.exe",
    "vc_redist.x64.exe", "vc_redist.x86.exe", "ueprereqsetup_x64.exe",
))
_SAFE_SLUG = re.compile(r"[^a-z0-9]+")


class OnboardError(Exception):
    """Scanning or scaffolding a game manifest failed."""


@dataclass(frozen=True)
class ScanResult:
    game_dir: Path
    install_dir: str
    name: str
    suggested_id: str
    engine: str                   # unity-mono | unity-il2cpp | unreal | godot | native
    exe: str                      # relative posix path inside game_dir
    data_dir: str | None
    managed_rel: str | None
    steam_app_id: str | None
    launch_provider: str          # steam-doorstop | steam | direct-exe
    connector: str                # unity-bepinex5 | external-watch
    tier: int
    mod_manager: str              # thunderstore-bepinex5 | none
    save_mode: str                # persist-redirect | dir-backup
    company: str | None
    product: str | None
    locallow_rel: str | None
    registry_key: str | None
    steam_packs: tuple[str, ...]
    network_packs: tuple[str, ...]
    sdks: tuple[str, ...]
    has_insights: bool


def _slug(text):
    s = _SAFE_SLUG.sub("-", (text or "").lower()).strip("-")
    if not s or not s[0].isalnum():
        s = "game"
    return s[:32]


def _read_app_info(data_dir):
    """Reads Unity's 2-line <Name>_Data/app.info -> (company, product) or (None, None)."""
    path = data_dir / "app.info"
    if not path.is_file():
        return None, None
    try:
        lines = [ln.strip() for ln in path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    except OSError:
        return None, None
    if len(lines) >= 2:
        return lines[0], lines[1]
    return None, None


def _find_steam_app(game_dir):
    """If game_dir sits in <steamapps>/common/<install_dir>, returns (app_id, steam_name) from appmanifest_*.acf."""
    if game_dir.parent.name.lower() != "common" or game_dir.parent.parent.name.lower() != "steamapps":
        return None, None
    steamapps = game_dir.parent.parent
    wanted = game_dir.name.lower()
    for acf in sorted(steamapps.glob("appmanifest_*.acf")):
        try:
            parsed = launcher.parse_vdf(acf.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        state = parsed.get("appstate") if isinstance(parsed, dict) else None
        if not isinstance(state, dict):
            continue
        if str(state.get("installdir", "")).lower() == wanted:
            appid = str(state.get("appid", "")).strip()
            name = str(state.get("name", "")).strip() or game_dir.name
            if appid.isdigit():
                return appid, name
    return None, None


def _pick_exe(game_dir, data_dir=None):
    """Chooses the primary executable inside game_dir (relative posix path)."""
    top = sorted(p for p in game_dir.iterdir()
                 if p.is_file() and p.suffix.lower() == ".exe" and p.name.lower() not in _IGNORE_EXES)
    if data_dir is not None and data_dir.name.endswith("_Data"):
        stem = data_dir.name[:-5].lower()
        for p in top:
            if p.stem.lower() == stem:
                return p.name
    folder_stem = game_dir.name.lower()
    for p in top:
        if p.stem.lower() == folder_stem:
            return p.name
    # Unreal shipping binaries often sit at <Project>/Binaries/Win64/*-Win64-Shipping.exe
    shipping = sorted(game_dir.glob("*/Binaries/Win64/*-Win64-Shipping.exe"))
    if shipping:
        return shipping[0].relative_to(game_dir).as_posix()
    if top:
        return top[0].name
    raise OnboardError("no game executable found in %s" % game_dir)


def _detect_unity_sdks(managed_dir):
    dlls = {p.name.lower(): p.name for p in managed_dir.glob("*.dll") if p.is_file()}
    steam_packs, network_packs, sdks = [], [], []
    if "facepunch.steamworks.win64.dll" in dlls:
        steam_packs.append("facepunch-v2")
        sdks.append("Facepunch.Steamworks v2")
    elif "facepunch.steamworks.dll" in dlls:
        steam_packs.append("facepunch")
        sdks.append("Facepunch.Steamworks v1")
    elif "com.rlabrecque.steamworks.net.dll" in dlls:
        steam_packs.append("steamworks-net")
        sdks.append("Steamworks.NET")
    elif "steamworks.net.dll" in dlls:
        steam_packs.append("steamworks-net:" + dlls["steamworks.net.dll"])
        sdks.append("Steamworks.NET")

    if "photonunitynetworking.dll" in dlls:
        network_packs.append("photon-pun")
        sdks.append("Photon PUN")
    if "unity.netcode.runtime.dll" in dlls:
        network_packs.append("unity-ngo")
        sdks.append("Unity Netcode for GameObjects")
    if "mirror.dll" in dlls:
        network_packs.append("mirror")
        sdks.append("Mirror Networking")
    if "unity.inputsystem.dll" in dlls:
        sdks.append("Unity Input System")
    has_insights = "unityengine.insightsmodule.dll" in dlls
    if has_insights:
        sdks.append("Unity 6 Insights")
    return tuple(steam_packs), tuple(network_packs), tuple(sdks), has_insights


def scan_dir(path):
    """Inspects an installed game folder read-only and returns a ScanResult recommendation."""
    game_dir = Path(path).resolve()
    if not game_dir.is_dir():
        raise OnboardError("game directory does not exist: %s" % path)

    steam_app_id, steam_name = _find_steam_app(game_dir)
    name = steam_name or game_dir.name
    data_dirs = sorted(p for p in game_dir.iterdir() if p.is_dir() and p.name.endswith("_Data"))
    unity_data = data_dirs[0] if data_dirs else None
    has_unity_player = (game_dir / "UnityPlayer.dll").is_file()
    has_game_assembly = (game_dir / "GameAssembly.dll").is_file()
    managed_dir = unity_data / "Managed" if unity_data is not None else None
    is_mono = bool(has_unity_player and managed_dir is not None and (managed_dir / "Assembly-CSharp.dll").is_file())
    is_il2cpp = bool(has_unity_player and (has_game_assembly or (unity_data is not None and (unity_data / "il2cpp_data").is_dir())))
    is_unreal = bool((game_dir / "Engine").is_dir() or list(game_dir.glob("*/Content/Paks/*.pak"))
                     or list(game_dir.glob("*/Binaries/Win64/*-Win64-Shipping.exe")))
    is_godot = bool(list(game_dir.glob("*.pck")))

    if is_mono:
        engine = "unity-mono"
    elif is_il2cpp:
        engine = "unity-il2cpp"
    elif is_unreal:
        engine = "unreal"
    elif is_godot:
        engine = "godot"
    else:
        engine = "native"

    exe = _pick_exe(game_dir, unity_data if (is_mono or is_il2cpp) else None)
    company, product = _read_app_info(unity_data) if unity_data is not None else (None, None)
    locallow_rel = ("%s/%s" % (company, product)) if (company and product) else None
    registry_key = ("HKCU\\Software\\%s\\%s" % (company, product)) if (company and product) else None

    steam_packs, network_packs, sdks, has_insights = (
        _detect_unity_sdks(managed_dir) if is_mono else ((), (), (), False)
    )
    if is_il2cpp:
        sdks = ("Unity IL2CPP",)
    elif is_unreal:
        sdks = ("Unreal Engine",)
    elif is_godot:
        sdks = ("Godot Engine",)

    if is_mono and steam_app_id is not None:
        launch_provider, connector, tier, mod_manager, save_mode = (
            "steam-doorstop", "unity-bepinex5", 1, "thunderstore-bepinex5", "persist-redirect"
        )
    elif steam_app_id is not None:
        launch_provider, connector, tier, mod_manager, save_mode = (
            "steam-direct", "external-watch", 0, "none", "ue-userdir" if is_unreal else "none"
        )
    else:
        launch_provider, connector, tier, mod_manager, save_mode = (
            "direct", "external-watch", 0, "none", "ue-userdir" if is_unreal else "none"
        )

    return ScanResult(
        game_dir=game_dir,
        install_dir=game_dir.name,
        name=name,
        suggested_id=_slug(name),
        engine=engine,
        exe=exe,
        data_dir=unity_data.name if unity_data is not None else None,
        managed_rel=(unity_data.name + "/Managed") if is_mono and unity_data is not None else None,
        steam_app_id=steam_app_id,
        launch_provider=launch_provider,
        connector=connector,
        tier=tier,
        mod_manager=mod_manager,
        save_mode=save_mode,
        company=company,
        product=product,
        locallow_rel=locallow_rel,
        registry_key=registry_key,
        steam_packs=steam_packs,
        network_packs=network_packs,
        sdks=sdks,
        has_insights=has_insights,
    )


def _build_game_yaml(game_id, scan, display_name):
    is_unity = scan.engine in ("unity-mono", "unity-il2cpp")
    baseline_sources = []
    if scan.steam_app_id:
        baseline_sources.append({"key": "steam_app", "path": "{app_user_dir}", "kind": "tree", "required": False})
    baseline_sources.append({"key": "game_root", "path": "{game_dir}", "kind": "top", "required": True})
    if scan.data_dir:
        baseline_sources.append({"key": "game_data", "path": "{game_data_dir}", "kind": "top", "required": True})
    if scan.locallow_rel:
        baseline_sources.append({"key": "locallow", "path": "{locallow}", "kind": "tree", "required": False})
    if scan.steam_app_id:
        baseline_sources.append({"key": "stats_bin", "path": "{stats_bin}", "kind": "file", "required": False})

    extra_args = ["-screen-fullscreen", "0", "-silent-crashes"] if is_unity else []
    crash_exes = ["unitycrashhandler64.exe"] if is_unity else (["crashreportclient.exe"] if scan.engine == "unreal" else [])
    gui_exes = ["bepinex_gui.exe"] if scan.mod_manager == "thunderstore-bepinex5" else []

    doc = {
        "id": game_id,
        "name": display_name,
        "status": "experimental",
        "connector": scan.connector,
        "tier": scan.tier,
        "launch": {
            "provider": scan.launch_provider,
            "steam_app_id": scan.steam_app_id,
            "install_dir": scan.install_dir,
            "exe": scan.exe,
            "data_dir": scan.data_dir,
            "managed_rel": scan.managed_rel,
            "config_rel": None,
            "history_rel": None,
            "language_rel": None,
            "crash_exes": crash_exes,
            "gui_exes": gui_exes,
            "window": {"width": 1280, "height": 720},
            "extra_args": extra_args,
        },
        "mod_manager": {
            "provider": scan.mod_manager,
            "tmm_slug": re.sub(r"[^A-Za-z0-9]", "", display_name) if scan.mod_manager == "thunderstore-bepinex5" else None,
            "excluded_packages": ["BepInEx-BepInEx_GUI"] if scan.mod_manager == "thunderstore-bepinex5" else [],
            "contaminating_packages": [],
            "mmhook_file": None,
            "members_file": None,
            "plugin_dll": "RunPilot.Unity.Host.dll" if scan.connector == "unity-bepinex5" else None,
            "adapter_dll": None,
            "guard_manifest": ("games/%s/guard-manifest.json" % game_id) if scan.connector == "unity-bepinex5" else None,
        },
        "safety": {
            "lab_dir_legacy": None,
            "save_mode": scan.save_mode,
            "locallow_rel": scan.locallow_rel,
            "crash_rel": (scan.locallow_rel + "/Crashes") if scan.locallow_rel else None,
            "registry_key": scan.registry_key,
            "crossplay_registry_prefix": None,
            "steam_cloud": bool(scan.steam_app_id),
            "baseline_sources": baseline_sources,
        },
    }
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)


def _build_schema_yaml(game_id, scan):
    doc = {
        "game": game_id,
        "session_command": "session.start",
        "commands": {},
        "events": {},
        "sample_fields": ["pos", "hp", "alive"] if scan.tier >= 1 else [],
    }
    return yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)


def _build_guard_manifest(game_id, scan):
    targets = ["Assembly-CSharp.dll"]
    doc = {
        "version": 1,
        "game": game_id,
        "registryBlock": True,
    }
    doc["localLowRel"] = scan.locallow_rel or None            # the guard requires it, null when there's none
    doc["targetDlls"] = targets
    doc["steamPacks"] = list(scan.steam_packs)                # the guard requires it, empty or not
    doc["networkPacks"] = list(scan.network_packs)            # the guard requires it, empty or not
    doc["blocks"] = []
    doc["members"] = []
    return json.dumps(doc, indent=2) + "\n"


def init_game(game_id, game_dir, repo_root=None, name=None, force=False):
    """Scans game_dir and scaffolds games/<game_id>/{game.yaml, schema.yaml, [guard-manifest.json]}.
    Validates the generated manifest via games.load() and catalog.for_game() before returning."""
    try:
        gid = games.check_id(game_id)
    except games.GameError as e:
        raise OnboardError(str(e)) from None

    scan = scan_dir(game_dir)
    root = Path(games.REPO_ROOT if repo_root is None else repo_root).resolve()
    dest = root / "games" / gid
    if dest.exists() and not force:
        raise OnboardError("games/%s already exists; pass --force to overwrite" % gid)

    display_name = (name or "").strip() or scan.name
    dest.mkdir(parents=True, exist_ok=True)
    written = []

    game_yaml = dest / "game.yaml"
    game_yaml.write_text(_build_game_yaml(gid, scan, display_name), encoding="utf-8")
    written.append("games/%s/game.yaml" % gid)

    schema_yaml = dest / "schema.yaml"
    schema_yaml.write_text(_build_schema_yaml(gid, scan), encoding="utf-8")
    written.append("games/%s/schema.yaml" % gid)

    if scan.connector == "unity-bepinex5":
        gm = dest / "guard-manifest.json"
        gm.write_text(_build_guard_manifest(gid, scan), encoding="utf-8")
        written.append("games/%s/guard-manifest.json" % gid)

    # Clear caches and validate immediately so broken scaffolds fail fast.
    games.clear_cache()
    spec = games.load(gid, repo_root=root)
    catalog.for_game(gid, repo_root=root)
    return scan, spec, written
