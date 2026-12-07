"""Real Python library scanner for BuildSlateOS / BuildUI (Phase 1).

Scans:
- Steam installed games (libraryfolders.vdf, appmanifest_*.acf, localconfig.vdf playtimes)
- Steam non-Steam shortcuts (userdata/*/config/shortcuts.vdf)
- Heroic / Legendary / GOG / Amazon installed games & migrated storefront caches
- Emulators & native Linux apps (.desktop files + Flatpak apps)
- Built-in Streaming / Cloud Gaming apps (YouTube, Twitch, Amazon Luna, Xbox Cloud, PS Remote Play, Steam Link)
- Custom games & overrides from ~/.config/buildui/config.json
- Local artwork & hero videos (~/.config/buildui/media/, Steam librarycache, Steam userdata grid)
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import subprocess
import urllib.parse
import zlib
from functools import cmp_to_key
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .vdf import parse_binary_vdf, parse_text_vdf, walk_vdf_ci
from ..paths import safe_log_error
from ..video_fallback import is_animated_image_source, is_video_source


FILTER_TABS: Tuple[str, ...] = (
    "Recent",
    "Games",
    "Apps",
    "Streaming",
    "Non-Steam",
    "Emulators",
    "Steam",
    "GOG",
    "Epic",
    "Favorites",
)

LABEL_TO_TAB_ID: Dict[str, str] = {
    "Recent": "recent",
    "Games": "games",
    "Apps": "apps",
    "Streaming": "streaming",
    "Non-Steam": "non_steam",
    "Emulators": "emulators",
    "Steam": "steam",
    "GOG": "gog",
    "Epic": "epic",
    "Amazon Games": "amazon",
    "Favorites": "favorites",
}

HIDDEN_STEAM_APPIDS = {
    "228980",   # Steamworks Common Redistributables
    "1070560",  # Steam Linux Runtime 1.0 (scout)
    "1391110",  # Steam Linux Runtime 2.0 (soldier)
    "1628350",  # Steam Linux Runtime 3.0 (sniper)
    "1826330",  # Steam Linux Runtime 4.0
    "1493710",  # Proton Experimental
    "2180100",  # Proton Hotfix
    "1887720",  # Proton 7.0
    "2348590",  # Proton 8.0
    "2805730",  # Proton 9.0
    "3658110",  # Proton 10.0
    "858210",   # Proton 3.7
    "961940",   # Proton 3.16
    "1054830",  # Proton 4.2
    "1113280",  # Proton 4.11
    "1245040",  # Proton 5.0
    "1420170",  # Proton 5.13
    "1580130",  # Proton 6.3
}

HIDDEN_STEAM_PREFIXES = (
    "proton ",
    "steam linux runtime",
    "steamworks common redistributables",
)

EMU_KEYWORDS = (
    "retroarch", "pcsx2", "rpcs3", "dolphin", "duckstation", "ppsspp",
    "cemu", "ryujinx", "yuzu", "citron", "sudachi", "melonds", "mgba",
    "xemu", "flycast", "es-de", "emulationstation", "ares", "snes9x",
    "azahar", "lime3ds", "vita3k", "shadps4",
)

IMG_EXTS = ("jpg", "jpeg", "png", "webp", "gif", "svg")
VID_EXTS = ("webm", "mp4", "mkv", "mov", "m4v", "ogv")

ACCENT_PALETTE = (
    "#0f766e", "#1d4ed8", "#6d28d9", "#9f1239", "#0369a1",
    "#334155", "#7c2d12", "#4c1d95", "#065f46", "#3730a3",
)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:48] or "item"


def stable_card_color(item_id: str) -> str:
    digest = hashlib.md5(item_id.encode("utf-8")).digest()
    return ACCENT_PALETTE[digest[0] % len(ACCENT_PALETTE)]


def format_playtime(minutes: int) -> str:
    mins = max(0, int(minutes or 0))
    if mins <= 0:
        return ""
    if mins < 60:
        return f"{mins}m played"
    hours = mins / 60.0
    if hours >= 10:
        return f"{int(round(hours))}h played"
    return f"{hours:.1f}h played"


def path_to_qml_url(path_or_url: str) -> str:
    s = str(path_or_url or "").strip()
    if not s:
        return ""
    if s.startswith(("file://", "http://", "https://", "data:", "qrc:")):
        return s
    return Path(s).resolve().as_uri()


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _read_json(path: Path, *, logger: Optional[Any] = None) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        safe_log_error(logger, "SCAN_JSON_ERROR", f"Failed parsing JSON file {path}", exc)
        return None


def find_steam_roots(home: Optional[Path] = None) -> List[Path]:
    h = home or Path.home()
    candidates = [
        h / ".local" / "share" / "Steam",
        h / ".steam" / "steam",
        h / ".steam" / "debian-installation",
        h / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        h / ".var" / "app" / "com.valvesoftware.Steam" / "data" / "Steam",
    ]
    if os.name == "nt":
        try:
            import winreg
            for hkey, subkey, val_name in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            ):
                try:
                    with winreg.OpenKey(hkey, subkey) as key:
                        val, _ = winreg.QueryValueEx(key, val_name)
                        if val:
                            p = Path(str(val).replace("/", "\\"))
                            if p.is_dir():
                                candidates.append(p)
                except OSError:
                    pass
        except ImportError:
            pass

        for drive in ("C", "D", "E"):
            candidates.extend([
                Path(f"{drive}:/Program Files (x86)/Steam"),
                Path(f"{drive}:/Program Files/Steam"),
                Path(f"{drive}:/Steam"),
                Path(f"{drive}:/SteamLibrary"),
            ])
        pfx = os.environ.get("ProgramFiles(x86)")
        if pfx:
            candidates.append(Path(pfx) / "Steam")
        pf = os.environ.get("ProgramFiles")
        if pf:
            candidates.append(Path(pf) / "Steam")

    roots: List[Path] = []
    seen_real = set()
    for c in candidates:
        if c.is_dir():
            real = str(c.resolve())
            if real not in seen_real:
                seen_real.add(real)
                roots.append(c)
    return roots


def steam_library_paths(steam_root: Path) -> List[Path]:
    libs: List[Path] = [steam_root]
    seen = {str(steam_root.resolve())}
    vdf_candidates = [
        steam_root / "steamapps" / "libraryfolders.vdf",
        steam_root / "config" / "libraryfolders.vdf",
    ]
    for vf in vdf_candidates:
        if not vf.is_file():
            continue
        parsed = parse_text_vdf(_read_text(vf))
        lf = walk_vdf_ci(parsed, "libraryfolders") or parsed
        if not isinstance(lf, dict):
            continue
        for _, val in lf.items():
            raw_p = ""
            if isinstance(val, dict):
                raw_p = str(val.get("path") or "").strip()
            elif isinstance(val, str):
                raw_p = val.strip()
            if raw_p:
                p = Path(raw_p)
                if p.is_dir():
                    rp = str(p.resolve())
                    if rp not in seen:
                        seen.add(rp)
                        libs.append(p)
    return libs


def _is_hidden_steam_app(appid: str, name: str) -> bool:
    if appid in HIDDEN_STEAM_APPIDS:
        return True
    low = name.lower().strip()
    return any(low.startswith(pref) for pref in HIDDEN_STEAM_PREFIXES)


def _steam_install_dir_present(lib_path: Path, installdir: str) -> bool:
    if not installdir or "/" in installdir or "\\" in installdir or installdir in (".", ".."):
        return False
    common = lib_path / "steamapps" / "common"
    direct = common / installdir
    if direct.is_dir():
        try:
            return any(direct.iterdir())
        except OSError:
            return True
    if not common.is_dir():
        return False
    low = installdir.lower()
    try:
        for ent in common.iterdir():
            if ent.is_dir() and ent.name.lower() == low:
                return any(ent.iterdir())
    except OSError:
        pass
    return False


def scan_steam_playtimes(steam_root: Path) -> Dict[str, int]:
    playtimes: Dict[str, int] = {}
    for cfg in glob.glob(str(steam_root / "userdata" / "*" / "config" / "localconfig.vdf")):
        parsed = parse_text_vdf(_read_text(Path(cfg)))
        apps = walk_vdf_ci(parsed, "UserLocalConfigStore", "Software", "Valve", "Steam", "apps")
        if not isinstance(apps, dict):
            continue
        for appid, info in apps.items():
            if not isinstance(info, dict):
                continue
            try:
                mins = int(info.get("Playtime") or info.get("playtime") or 0)
            except Exception:
                mins = 0
            if mins > 0:
                key = str(appid)
                if mins > playtimes.get(key, 0):
                    playtimes[key] = mins
    return playtimes


def scan_steam_games(steam_root: Path, *, logger: Optional[Any] = None) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    seen = set()
    try:
        playtimes = scan_steam_playtimes(steam_root)
    except Exception as exc:
        safe_log_error(logger, "SCAN_ERROR", f"Failed scanning Steam playtimes in {steam_root}", exc)
        playtimes = {}

    for lib in steam_library_paths(steam_root):
        sa_dir = lib / "steamapps"
        if not sa_dir.is_dir():
            continue
        for mf in sorted(sa_dir.glob("appmanifest_*.acf")):
            try:
                parsed = parse_text_vdf(_read_text(mf))
                st = walk_vdf_ci(parsed, "AppState")
                if not isinstance(st, dict):
                    continue
                appid = str(st.get("appid") or st.get("AppID") or "").strip()
                name = str(st.get("name") or "").strip()
                if not appid.isdigit() or not name or appid in seen:
                    continue
                if _is_hidden_steam_app(appid, name):
                    continue
                try:
                    flags = int(st.get("StateFlags") or 0)
                except Exception:
                    flags = 0
                try:
                    size_bytes = int(st.get("SizeOnDisk") or st.get("BytesDownloaded") or 0)
                except Exception:
                    size_bytes = 0
                installdir = str(st.get("installdir") or "").strip()
                dir_ok = _steam_install_dir_present(lib, installdir) if installdir else True
                if not ((flags & 4) or (size_bytes > 0 and dir_ok)):
                    continue
                if installdir and not dir_ok:
                    continue
                seen.add(appid)
                try:
                    last_updated = int(st.get("LastUpdated") or 0) or int(mf.stat().st_mtime)
                except Exception:
                    last_updated = 0
                items.append(
                    {
                        "id": f"steam-{appid}",
                        "title": name,
                        "type": "game",
                        "source": "Steam",
                        "appid": int(appid),
                        "installed": True,
                        "playtimeMinutes": playtimes.get(appid, 0),
                        "dateAdded": max(0, last_updated),
                        "sizeBytes": max(0, size_bytes),
                        "launchTarget": f"steam://rungameid/{appid}",
                    }
                )
            except Exception as exc:
                safe_log_error(logger, "SCAN_ERROR", f"Failed parsing Steam manifest {mf}", exc)
    return items


def scan_steam_shortcuts(steam_root: Path, *, logger: Optional[Any] = None) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    seen = set()
    for vdf in glob.glob(str(steam_root / "userdata" / "*" / "config" / "shortcuts.vdf")):
        p = Path(vdf)
        if p.parent.parent.name == "0":
            continue
        try:
            data = parse_binary_vdf(p.read_bytes())
        except Exception as exc:
            safe_log_error(logger, "SCAN_ERROR", f"Failed parsing Steam shortcuts {p}", exc)
            continue
        entries = walk_vdf_ci(data, "shortcuts")
        if not isinstance(entries, dict):
            continue
        for entry in entries.values():
            if not isinstance(entry, dict):
                continue
            try:
                low = {str(k).lower(): v for k, v in entry.items()}
                name = str(low.get("appname") or "").strip()
                exe = str(low.get("exe") or "").strip()
                if not name:
                    continue
                appid = low.get("appid")
                if not isinstance(appid, int):
                    appid = (zlib.crc32((exe + name).encode("utf-8")) & 0xFFFFFFFF) | 0x80000000
                appid &= 0xFFFFFFFF
                if appid in seen:
                    continue
                seen.add(appid)
                blob = f"{exe} {low.get('startdir', '')} {low.get('launchoptions', '')} {name}".lower()
                if "gog" in blob:
                    src = "GOG"
                elif any(w in blob for w in EMU_KEYWORDS):
                    src = "Emulator"
                else:
                    src = "Non-Steam"
                gameid = (appid << 32) | 0x02000000
                items.append(
                    {
                        "id": f"shortcut-{appid}",
                        "title": name,
                        "type": "game",
                        "source": src,
                        "appid": appid,
                        "exe": exe,
                        "startdir": str(low.get("startdir") or "").strip(),
                        "installed": True,
                        "playtimeMinutes": 0,
                        "dateAdded": 0,
                        "launchTarget": f"steam://rungameid/{gameid}",
                    }
                )
            except Exception as exc:
                safe_log_error(logger, "SCAN_ERROR", f"Failed parsing shortcut entry in {p}", exc)
    return items


def _heroic_dirs(home: Path) -> List[Path]:
    cands = [
        home / ".config" / "heroic",
        home / ".var" / "app" / "com.heroicgameslauncher.hgl" / "config" / "heroic",
    ]
    return [p for p in cands if p.is_dir()]


def scan_heroic_and_storefronts(home: Path, config_dir: Path, *, logger: Optional[Any] = None) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    seen = set()
    heroic_roots = _heroic_dirs(home)

    # 1. Epic installed games via Legendary / Heroic
    epic_paths = [home / ".config" / "legendary" / "installed.json"] + [
        hr / "legendaryConfig" / "legendary" / "installed.json" for hr in heroic_roots
    ]
    for ep in epic_paths:
        data = _read_json(ep, logger=logger)
        if not isinstance(data, dict):
            continue
        for app_name, meta in data.items():
            if not isinstance(meta, dict):
                continue
            gid = "epic-" + slugify(app_name)
            if gid in seen:
                continue
            seen.add(gid)
            title = str(meta.get("title") or app_name).strip()
            items.append(
                {
                    "id": gid,
                    "title": title,
                    "type": "game",
                    "source": "Epic",
                    "storeApp": app_name,
                    "path": str(meta.get("install_path") or "").strip(),
                    "installed": True,
                    "playtimeMinutes": 0,
                    "dateAdded": 0,
                    "launchTarget": f"legendary launch {app_name}",
                }
            )

    # 2. GOG installed games via Heroic gog_store/installed.json
    for hr in heroic_roots:
        gog_inst = _read_json(hr / "gog_store" / "installed.json", logger=logger)
        installed_list = gog_inst.get("installed") if isinstance(gog_inst, dict) else []
        if not isinstance(installed_list, list):
            continue
        lib_titles: Dict[str, str] = {}
        gog_lib = _read_json(hr / "store_cache" / "gog_library.json", logger=logger)
        if isinstance(gog_lib, dict) and isinstance(gog_lib.get("games"), list):
            for g in gog_lib["games"]:
                if isinstance(g, dict) and g.get("app_name"):
                    lib_titles[str(g["app_name"])] = str(g.get("title") or g["app_name"])
        for entry in installed_list:
            if not isinstance(entry, dict):
                continue
            app_name = str(entry.get("appName") or "").strip()
            if not app_name:
                continue
            gid = "gog-" + slugify(app_name)
            if gid in seen:
                continue
            seen.add(gid)
            install_path = str(entry.get("install_path") or "").strip()
            title = lib_titles.get(app_name) or (Path(install_path).name if install_path else f"GOG {app_name}")
            items.append(
                {
                    "id": gid,
                    "title": title,
                    "type": "game",
                    "source": "GOG",
                    "storeApp": app_name,
                    "installed": True,
                    "playtimeMinutes": 0,
                    "dateAdded": 0,
                    "path": install_path,
                    "launchTarget": install_path or f"gogdl launch {app_name}",
                }
            )

    # 3. Amazon Games installed via Heroic Nile
    for hr in heroic_roots:
        nile_inst = _read_json(hr / "nile_config" / "nile" / "installed.json", logger=logger)
        if not isinstance(nile_inst, list):
            continue
        for entry in nile_inst:
            if not isinstance(entry, dict):
                continue
            aid = str(entry.get("id") or "").strip()
            if not aid:
                continue
            gid = "amazon-" + slugify(aid)
            if gid in seen:
                continue
            seen.add(gid)
            install_path = str(entry.get("path") or "").strip()
            title = str(entry.get("title") or (Path(install_path).name if install_path else aid)).strip()
            items.append(
                {
                    "id": gid,
                    "title": title,
                    "type": "game",
                    "source": "Amazon Games",
                    "storeApp": aid,
                    "installed": True,
                    "playtimeMinutes": 0,
                    "dateAdded": 0,
                    "path": install_path,
                    "launchTarget": f"nile launch {aid}",
                }
            )

    # 4. Migrated v0.5.x direct GOG / Epic cached libraries (installed or owned)
    for fn, default_src in (("gog_library.json", "GOG"), ("epic_library.json", "Epic")):
        cached = _read_json(config_dir / fn, logger=logger)
        if not isinstance(cached, dict) or not isinstance(cached.get("games"), list):
            continue
        for entry in cached["games"]:
            if not isinstance(entry, dict):
                continue
            cid = str(entry.get("id") or "").strip()
            title = str(entry.get("title") or "").strip()
            if not cid or not title or cid in seen:
                continue
            if not entry.get("installed"):
                continue
            seen.add(cid)
            items.append(
                {
                    "id": cid,
                    "title": title,
                    "type": "game",
                    "source": str(entry.get("source") or default_src),
                    "storeApp": str(entry.get("storeApp") or ""),
                    "path": str(entry.get("path") or ""),
                    "installed": True,
                    "playtimeMinutes": int(entry.get("playtimeMinutes") or 0),
                    "dateAdded": 0,
                    "catGrid": str(entry.get("grid") or ""),
                    "catHero": str(entry.get("hero") or ""),
                    "catLogo": str(entry.get("logo") or ""),
                    "launchTarget": str(entry.get("path") or entry.get("storeApp") or cid),
                }
            )

    return items


def scan_emulators_and_apps(home: Path, *, logger: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Detect installed emulators (ES-DE, RetroArch, PCSX2, Dolphin, RPCS3, etc.)."""
    items: List[Dict[str, Any]] = []
    seen = set()
    desktop_dirs = [
        Path("/usr/share/applications"),
        home / ".local" / "share" / "applications",
        Path("/var/lib/flatpak/exports/share/applications"),
        home / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
    ]
    for d in desktop_dirs:
        if not d.is_dir():
            continue
        for df in sorted(d.glob("*.desktop")):
            try:
                txt = _read_text(df)
                if re.search(r"^(?:NoDisplay|Hidden)=true", txt, re.I | re.M):
                    continue
                nm = re.search(r"^Name=(.+)$", txt, re.M)
                ex = re.search(r"^Exec=(.+)$", txt, re.M)
                if not (nm and ex):
                    continue
                name = nm.group(1).strip()
                low_blob = f"{name} {df.name}".lower()
                if not any(kw in low_blob for kw in EMU_KEYWORDS):
                    continue
                key = name.lower()
                if key in seen:
                    continue
                seen.add(key)
                raw_exec = re.sub(r"\s+%[a-zA-Z]", "", ex.group(1)).strip()
                items.append(
                    {
                        "id": "emu-" + slugify(name),
                        "title": name,
                        "type": "app",
                        "source": "Emulator",
                        "installed": True,
                        "playtimeMinutes": 0,
                        "dateAdded": 0,
                        "path": str(df),
                        "launchTarget": raw_exec,
                    }
                )
            except Exception as exc:
                safe_log_error(logger, "SCAN_ERROR", f"Failed parsing desktop entry {df}", exc)
    return items


def default_streaming_apps() -> List[Dict[str, Any]]:
    return [
        {
            "id": "app-youtube",
            "title": "YouTube",
            "type": "app",
            "source": "Streaming",
            "installed": True,
            "playtimeMinutes": 0,
            "dateAdded": 0,
            "launchTarget": "https://www.youtube.com/tv",
        },
        {
            "id": "app-twitch",
            "title": "Twitch",
            "type": "app",
            "source": "Streaming",
            "installed": True,
            "playtimeMinutes": 0,
            "dateAdded": 0,
            "launchTarget": "https://www.twitch.tv",
        },
        {
            "id": "app-luna",
            "title": "Amazon Luna",
            "type": "app",
            "source": "Streaming",
            "installed": True,
            "playtimeMinutes": 0,
            "dateAdded": 0,
            "launchTarget": "https://luna.amazon.com",
        },
        {
            "id": "app-xbox-cloud",
            "title": "Xbox Cloud Gaming",
            "type": "app",
            "source": "Streaming",
            "installed": True,
            "playtimeMinutes": 0,
            "dateAdded": 0,
            "launchTarget": "https://www.xbox.com/play",
        },
    ]


def default_demo_games() -> List[Dict[str, Any]]:
    """Curated showcase games for clean test environments and Windows tech demos."""
    return [
        {
            "id": "demo-balatro",
            "title": "Balatro",
            "type": "game",
            "source": "Steam",
            "appid": 2379780,
            "installed": True,
            "playtimeMinutes": 1420,
            "dateAdded": 100,
            "launchTarget": "steam://rungameid/2379780",
        },
        {
            "id": "demo-ballionaire",
            "title": "Ballionaire",
            "type": "game",
            "source": "Steam",
            "appid": 2789130,
            "installed": True,
            "playtimeMinutes": 320,
            "dateAdded": 90,
            "launchTarget": "steam://rungameid/2789130",
        },
        {
            "id": "demo-hades",
            "title": "Hades",
            "type": "game",
            "source": "Steam",
            "appid": 1145360,
            "installed": True,
            "playtimeMinutes": 4860,
            "dateAdded": 80,
            "launchTarget": "steam://rungameid/1145360",
        },
        {
            "id": "demo-cyberpunk",
            "title": "Cyberpunk 2077",
            "type": "game",
            "source": "GOG",
            "installed": True,
            "playtimeMinutes": 6240,
            "dateAdded": 70,
            "launchTarget": "gog://launch/cyberpunk2077",
        },
        {
            "id": "demo-celeste",
            "title": "Celeste",
            "type": "game",
            "source": "Epic",
            "installed": True,
            "playtimeMinutes": 1120,
            "dateAdded": 60,
            "launchTarget": "com.epicgames.launcher://apps/Celeste",
        },
    ]


def scan_custom_games(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for c in cfg.get("custom_games") or []:
        if not isinstance(c, dict) or not c.get("title"):
            continue
        cid = str(c.get("id") or "").strip()
        if not cid or not re.match(r"^[A-Za-z0-9_.-]+$", cid):
            continue
        itype = c.get("type") if c.get("type") in ("game", "app") else "game"
        launch_target = (
            str(c.get("url") or c.get("uri") or c.get("path") or "")
            or (" ".join(str(x) for x in c.get("argv", [])) if isinstance(c.get("argv"), list) else "")
        )
        items.append(
            {
                "id": cid,
                "title": str(c["title"]).strip(),
                "type": itype,
                "source": str(c.get("source") or "Non-Steam"),
                "installed": True,
                "playtimeMinutes": int(c.get("playtimeMinutes") or 0),
                "dateAdded": int(c.get("addedAt") or 0),
                "sizeBytes": int(c.get("sizeBytes") or 0),
                "path": str(c.get("path") or ""),
                "url": str(c.get("url") or c.get("uri") or ""),
                "argv": list(c.get("argv")) if isinstance(c.get("argv"), list) else [],
                "cwd": str(c.get("cwd") or ""),
                "launchTarget": launch_target,
            }
        )
    return items


def scan_configured_apps(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Scan `cfg['apps']` entries matching v0.5.8 `detect_apps()`."""
    items: List[Dict[str, Any]] = []
    for a in cfg.get("apps") or []:
        if not isinstance(a, dict) or not a.get("id") or not a.get("title"):
            continue
        raw_id = str(a["id"]).strip()
        if not re.match(r"^[A-Za-z0-9_-]+$", raw_id):
            continue
        aid = f"app-{raw_id}"
        target = ""
        argv_list: List[str] = []
        url_val = ""
        if isinstance(a.get("exec"), list) and a["exec"]:
            argv_list = [str(x) for x in a["exec"]]
            target = " ".join(argv_list)
        elif a.get("url"):
            url_val = str(a["url"])
            target = url_val
        else:
            continue
        src_val = "Streaming" if (url_val or raw_id in ("youtube", "twitch", "luna", "xbox-cloud")) else "App"
        items.append(
            {
                "id": aid,
                "title": str(a["title"]).strip(),
                "type": "app",
                "source": src_val,
                "installed": True,
                "playtimeMinutes": 0,
                "dateAdded": 0,
                "sizeBytes": 0,
                "argv": argv_list,
                "url": url_val,
                "ua": str(a.get("ua") or ""),
                "launchTarget": target,
            }
        )
    return items


def _first_existing_glob(patterns: Sequence[str], allowed_exts: Sequence[str]) -> str:
    ext_set = {e.lower() for e in allowed_exts}
    for pat in patterns:
        for match in sorted(glob.glob(pat, recursive=True)):
            p = Path(match)
            if p.is_file() and p.suffix.lstrip(".").lower() in ext_set:
                return str(p)
    return ""


def resolve_config_media_path(raw_val: str, config_dir: Path) -> str:
    """Resolve v0.5.8 absolute paths, file:// URIs, /api/local-file, /api/media, /media, or art/<id>/<kind>."""
    s = str(raw_val or "").strip()
    if not s:
        return ""
    if s.startswith(("http://", "https://", "data:", "qrc:")):
        return s
    if s.startswith("file://"):
        parsed = urllib.parse.urlparse(s)
        local_p = Path(urllib.parse.unquote(parsed.path))
        return str(local_p) if local_p.is_file() else ""

    # v0.5.8 local-file API URL: /api/local-file?path=%2Fhome%2F...
    if "/api/local-file" in s and "path=" in s:
        parsed = urllib.parse.urlparse(s)
        qs = urllib.parse.parse_qs(parsed.query)
        raw_p = (qs.get("path") or [""])[0]
        if raw_p:
            p = Path(raw_p).expanduser()
            if p.is_file():
                return str(p)

    # Strip query string/fragment for local path matching
    clean = urllib.parse.unquote(s.split("?", 1)[0].split("#", 1)[0]).strip()
    media_dir = config_dir / "media"

    # Direct filesystem path (or ~/...)
    direct = Path(clean).expanduser()
    if direct.is_file():
        return str(direct)

    # v0.5.8 relative /api/media/<rel> or /media/<rel> or media/<rel>
    for prefix in ("/api/media/", "api/media/", "/media/", "media/"):
        if clean.startswith(prefix):
            rel = clean[len(prefix):].lstrip("/")
            cand = media_dir / rel
            if cand.is_file():
                return str(cand)

    # v0.5.8 art/<item_id>/<kind>
    m = re.match(r"^/?(?:api/)?art/([^/]+)/([^/]+)$", clean)
    if m:
        aid, kind = m.group(1), m.group(2)
        for ext in IMG_EXTS + VID_EXTS:
            for cand in (media_dir / aid / f"{kind}.{ext}", media_dir / f"{aid}-{kind}.{ext}"):
                if cand.is_file():
                    return str(cand)

    # Relative to config_dir
    rel_cfg = config_dir / clean.lstrip("/")
    if rel_cfg.is_file():
        return str(rel_cfg)

    return ""


def collect_video_siblings(primary_path_or_url: str) -> List[str]:
    """Return [primary] plus any same-stem `.webm` sibling (for automatic Fedora VP9 fallback)."""
    out: List[str] = []
    p_str = str(primary_path_or_url or "").strip()
    if not p_str:
        return out
    out.append(p_str)
    if not p_str.startswith(("http://", "https://", "data:", "qrc:")):
        raw_p = urllib.parse.unquote(urllib.parse.urlparse(p_str).path) if p_str.startswith("file://") else p_str
        fp = Path(raw_p)
        if fp.suffix.lower() != ".webm":
            webm_sibling = fp.with_suffix(".webm")
            if webm_sibling.is_file():
                out.append(str(webm_sibling))
    return out


def resolve_item_media(
    item: Dict[str, Any],
    media_dir: Path,
    steam_roots: Sequence[Path],
    cfg: Dict[str, Any],
    *,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """Resolve local box art (grid), hero still art, ALL hero video candidates (incl. WebM), and logo."""
    try:
        return _resolve_item_media_inner(item, media_dir, steam_roots, cfg)
    except Exception as exc:
        iid = str(item.get("id") or "?") if isinstance(item, dict) else "?"
        safe_log_error(logger, "MEDIA_ERROR", f"Failed resolving media for {iid}", exc)
        return {"videoCandidates": []}


def _resolve_item_media_inner(
    item: Dict[str, Any],
    media_dir: Path,
    steam_roots: Sequence[Path],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    video_candidates: List[str] = []
    seen_videos = set()
    config_dir = media_dir.parent
    item_id = str(item["id"])

    def _add_video(val: str) -> None:
        for cand in collect_video_siblings(val):
            if cand and cand not in seen_videos and is_video_source(cand):
                seen_videos.add(cand)
                video_candidates.append(cand)

    # 1. Explicit media_overrides from config.json (handles absolute paths AND v0.5.8 relative API URLs)
    overrides = cfg.get("media_overrides") or {}
    item_ov = overrides.get(item_id) if isinstance(overrides, dict) else None
    if isinstance(item_ov, dict):
        for kind in ("grid", "hero", "logo", "video"):
            val = item_ov.get(kind)
            if isinstance(val, str) and val.strip():
                resolved = resolve_config_media_path(val, config_dir)
                if resolved:
                    if kind == "video" or (kind == "hero" and is_video_source(resolved)):
                        _add_video(resolved)
                    else:
                        out[kind] = resolved

    # 2. Local BuildUI media/<item_id>/ AND flat v0.5.x media/<item_id>-<kind>.<ext>
    item_media_dir = media_dir / item_id
    if item_media_dir.is_dir():
        for kind in ("grid", "hero", "logo"):
            if kind not in out:
                for ext in IMG_EXTS:
                    cand = item_media_dir / f"{kind}.{ext}"
                    if cand.is_file():
                        out[kind] = str(cand)
                        break
        for base_name in ("video", "hero", "trailer"):
            for ext in VID_EXTS:
                cand = item_media_dir / f"{base_name}.{ext}"
                if cand.is_file():
                    _add_video(str(cand))

    if media_dir.is_dir():
        for kind in ("grid", "hero", "logo"):
            if kind not in out:
                for ext in IMG_EXTS:
                    cand = media_dir / f"{item_id}-{kind}.{ext}"
                    if cand.is_file():
                        out[kind] = str(cand)
                        break
        for base_name in ("video", "hero", "trailer"):
            for ext in VID_EXTS:
                cand = media_dir / f"{item_id}-{base_name}.{ext}"
                if cand.is_file():
                    _add_video(str(cand))

    # 3. Steam local grid / librarycache artwork
    appid = item.get("appid")
    if appid is not None:
        for root in steam_roots:
            eroot = glob.escape(str(root))
            grids = os.path.join(eroot, "userdata", "*", "config", "grid")
            cache = os.path.join(eroot, "appcache", "librarycache")
            if "grid" not in out:
                g = _first_existing_glob(
                    [
                        os.path.join(grids, f"{appid}p.*"),
                        os.path.join(cache, str(appid), "**", "library_600x900.jpg"),
                        os.path.join(cache, str(appid), "**", "library_600x900_2x.jpg"),
                        os.path.join(cache, f"{appid}_library_600x900.jpg"),
                    ],
                    IMG_EXTS,
                )
                if g:
                    out["grid"] = g
            if "hero" not in out:
                h = _first_existing_glob(
                    [
                        os.path.join(grids, f"{appid}_hero.*"),
                        os.path.join(cache, str(appid), "**", "library_hero.jpg"),
                        os.path.join(cache, f"{appid}_library_hero.jpg"),
                    ],
                    IMG_EXTS,
                )
                if h:
                    out["hero"] = h
            if "logo" not in out:
                lg = _first_existing_glob(
                    [
                        os.path.join(grids, f"{appid}_logo.*"),
                        os.path.join(cache, str(appid), "**", "logo.png"),
                        os.path.join(cache, f"{appid}_logo.png"),
                    ],
                    IMG_EXTS,
                )
                if lg:
                    out["logo"] = lg

    # 4. Fallback catalog remote URLs (e.g. migrated GOG/Epic catalog)
    for kind, key in (("grid", "catGrid"), ("hero", "catHero"), ("logo", "catLogo")):
        if kind not in out and isinstance(item.get(key), str) and item[key].startswith(("http://", "https://")):
            out[kind] = item[key]

    # 5. Bundled demo artwork lookup (buildslateos/demo-art)
    demo_art_dirs = [
        Path(__file__).resolve().parent.parent.parent / "demo-art",
        Path(__file__).resolve().parent.parent / "demo-art",
    ]
    for d_dir in demo_art_dirs:
        if not d_dir.is_dir():
            continue
        iid_low = item_id.lower()
        if "grid" not in out:
            for cand_stem in (iid_low, iid_low.replace("demo-", ""), item.get("title", "").lower()):
                cand = d_dir / f"{slugify(cand_stem)}-grid.svg"
                if cand.is_file():
                    out["grid"] = str(cand)
                    break
        if "hero" not in out:
            for cand_stem in (iid_low, iid_low.replace("demo-", ""), item.get("title", "").lower()):
                cand = d_dir / f"{slugify(cand_stem)}-hero.svg"
                if cand.is_file():
                    out["hero"] = str(cand)
                    break
        if "hero" not in out and (d_dir / "hero-crimson.svg").is_file():
            out["hero"] = str(d_dir / "hero-crimson.svg")

    if video_candidates:
        out["video"] = video_candidates[0]
        out["videoCandidates"] = video_candidates
    else:
        out["videoCandidates"] = []

    return out


def item_matches_filter(item: Dict[str, Any], tab: str) -> bool:
    t = str(tab or "Recent")
    if t == "Recent":
        return True
    if t == "Games":
        return item.get("type") == "game"
    if t == "Apps":
        return item.get("type") == "app"
    if t == "Streaming":
        return item.get("source") == "Streaming"
    if t == "Non-Steam":
        return item.get("type") == "game" and item.get("source") not in ("Steam", "Streaming")
    if t == "Emulators":
        return item.get("source") == "Emulator"
    if t == "Steam":
        return item.get("source") == "Steam"
    if t == "GOG":
        return item.get("source") == "GOG"
    if t == "Epic":
        return item.get("source") == "Epic"
    if t == "Amazon Games":
        return item.get("source") == "Amazon Games"
    if t == "Favorites":
        return bool(item.get("favorite"))
    return True


def scan_full_library(
    config_dir: Path,
    cfg: Dict[str, Any],
    *,
    home: Optional[Path] = None,
    steam_roots_override: Optional[Sequence[Path]] = None,
    logger: Optional[Any] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Run complete real library scan across Steam, Heroic/GOG/Epic/Amazon, Emulators, Custom & Streaming."""
    h = home or Path.home()
    media_dir = config_dir / "media"
    try:
        steam_roots = list(steam_roots_override) if steam_roots_override is not None else find_steam_roots(h)
    except Exception as exc:
        safe_log_error(logger, "SCAN_ERROR", "Failed locating Steam roots", exc, include_traceback=True)
        steam_roots = []

    raw_items: List[Dict[str, Any]] = []

    def _run_source(label: str, fn: Any, *args: Any, **kwargs: Any) -> None:
        try:
            res = fn(*args, **kwargs)
            if isinstance(res, list):
                raw_items.extend(res)
        except Exception as exc:
            safe_log_error(logger, "SCAN_ERROR", f"Library scanner source '{label}' failed", exc, include_traceback=True)

    for root in steam_roots:
        _run_source(f"steam_games:{root}", scan_steam_games, root, logger=logger)
        _run_source(f"steam_shortcuts:{root}", scan_steam_shortcuts, root, logger=logger)

    _run_source("heroic_storefronts", scan_heroic_and_storefronts, h, config_dir, logger=logger)
    _run_source("custom_games", scan_custom_games, cfg)
    _run_source("configured_apps", scan_configured_apps, cfg)
    _run_source("default_streaming_apps", default_streaming_apps)
    _run_source("emulators_and_apps", scan_emulators_and_apps, h, logger=logger)

    # In clean test environments or Windows tech demos, seed showcase demo games if 0 games found
    has_real_games = any(it.get("type") == "game" for it in raw_items)
    if not has_real_games:
        raw_items.extend(default_demo_games())

    title_overrides = cfg.get("title_overrides") if isinstance(cfg.get("title_overrides"), dict) else {}
    type_overrides = cfg.get("type_overrides") if isinstance(cfg.get("type_overrides"), dict) else {}
    custom_playtime = cfg.get("custom_playtime") if isinstance(cfg.get("custom_playtime"), dict) else {}
    favorites = set()
    ui_cfg = cfg.get("ui") if isinstance(cfg.get("ui"), dict) else {}
    for fav_src in (ui_cfg.get("favs"), ui_cfg.get("favorites"), cfg.get("favorites")):
        if isinstance(fav_src, list):
            for x in fav_src:
                if isinstance(x, str) and x:
                    favorites.add(x)

    hidden = set()
    for hid_src in (cfg.get("hidden_ids"), ui_cfg.get("hidden"), cfg.get("hidden")):
        if isinstance(hid_src, list):
            for x in hid_src:
                if isinstance(x, str) and x:
                    hidden.add(x)

    dedup: List[Dict[str, Any]] = []
    seen_ids = set()
    counts: Dict[str, int] = {}

    for it in raw_items:
        try:
            if not isinstance(it, dict):
                continue
            iid = str(it.get("id") or "")
            if not iid or iid in seen_ids or iid in hidden:
                continue
            seen_ids.add(iid)

            title = str(title_overrides.get(iid) or it.get("title") or iid).strip()
            if title in hidden:
                continue
            ov_type = type_overrides.get(iid)
            item_type = str(ov_type if ov_type in ("game", "app") else (it.get("type") or "game"))

            try:
                media = resolve_item_media(it, media_dir, steam_roots, cfg, logger=logger)
            except Exception as media_exc:
                safe_log_error(logger, "MEDIA_ERROR", f"Media resolution raised for {iid}", media_exc)
                media = {"videoCandidates": []}

            playtime_mins = int(it.get("playtimeMinutes") or 0) + int(custom_playtime.get(iid) or 0)
            source = str(it.get("source") or "Local")
            counts[source] = counts.get(source, 0) + 1

            hero_url = path_to_qml_url(str(media.get("hero") or ""))
            vid_cands = [path_to_qml_url(v) for v in (media.get("videoCandidates") or []) if v]

            dedup.append(
                {
                    "id": iid,
                    "title": title,
                    "initial": (title[:1] or "?").upper(),
                    "type": item_type,
                    "source": source,
                    "installed": bool(it.get("installed", True)),
                    "favorite": iid in favorites,
                    "playtimeMinutes": playtime_mins,
                    "playtimeLabel": format_playtime(playtime_mins),
                    "dateAdded": int(it.get("dateAdded") or 0),
                    "sizeBytes": int(it.get("sizeBytes") or 0),
                    "color": stable_card_color(iid),
                    "gridUrl": path_to_qml_url(str(media.get("grid") or "")),
                    "heroUrl": hero_url,
                    "heroIsAnimated": is_animated_image_source(hero_url),
                    "logoUrl": path_to_qml_url(str(media.get("logo") or "")),
                    "videoUrl": vid_cands[0] if vid_cands else "",
                    "videoCandidates": vid_cands,
                    "hasVideo": bool(vid_cands),
                    "launchTarget": str(it.get("launchTarget") or ""),
                    "appid": it.get("appid"),
                    "exe": str(it.get("exe") or ""),
                    "startdir": str(it.get("startdir") or ""),
                    "path": str(it.get("path") or ""),
                    "storeApp": str(it.get("storeApp") or ""),
                    "url": str(it.get("url") or ""),
                    "ua": str(it.get("ua") or ""),
                    "argv": list(it.get("argv")) if isinstance(it.get("argv"), list) else [],
                    "cwd": str(it.get("cwd") or ""),
                    "desktopFile": str(it.get("path") or "") if str(it.get("path") or "").endswith(".desktop") else "",
                }
            )
        except Exception as exc:
            safe_log_error(logger, "SCAN_ITEM_ERROR", f"Failed finalizing library item {it!r}", exc)

    # Exact v0.5.8 base order (`couch-launcher/launcher.py:6087, 6091`):
    # games sorted alphabetically first, then apps in discovery/title order.
    dedup.sort(key=lambda x: (0 if x["type"] == "game" else 1, x["title"].lower()))
    return dedup, counts


def resolve_tab_items(
    all_items: Sequence[Dict[str, Any]],
    tab_label: str,
    cfg: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Filter and sort library items with 1:1 parity to v0.5.8 `LauncherState.resolveRowItems`."""
    filtered = [it for it in all_items if item_matches_filter(it, tab_label)]
    if not filtered:
        return []

    ui = cfg.get("ui") if isinstance(cfg.get("ui"), dict) else {}
    top_tab = LABEL_TO_TAB_ID.get(str(tab_label or "Recent"), slugify(str(tab_label or "recent")))

    fav_ids: List[str] = []
    for fav_src in (ui.get("favs"), ui.get("favorites"), cfg.get("favorites")):
        if isinstance(fav_src, list):
            for x in fav_src:
                if isinstance(x, str) and x and x not in fav_ids:
                    fav_ids.append(x)
    fav_set = set(fav_ids)
    fav_rank = {iid: idx for idx, iid in enumerate(fav_ids)}

    recent_ids = [str(x) for x in (ui.get("recentLaunchedIds") or []) if isinstance(x, str) and x]
    rec_rank = {iid: idx for idx, iid in enumerate(recent_ids)}

    card_order_map = ui.get("cardOrder") if isinstance(ui.get("cardOrder"), dict) else {}
    raw_order = card_order_map.get("row-main")
    order_rank = (
        {str(iid): idx for idx, iid in enumerate(raw_order) if isinstance(iid, str)}
        if isinstance(raw_order, list) and raw_order
        else None
    )

    tab_sort_map = ui.get("tabSort") if isinstance(ui.get("tabSort"), dict) else {}
    raw_tab_sort = str(tab_sort_map.get(top_tab) or "") if top_tab != "recent" else ""
    valid_sorts = {"recent", "alphabetical", "date_added", "size_on_disk"}
    active_tab_sort = raw_tab_sort if raw_tab_sort in valid_sorts else ""

    base_index = {str(it.get("id") or ""): idx for idx, it in enumerate(filtered)}

    def _cmp(a: Dict[str, Any], b: Dict[str, Any]) -> int:
        aid = str(a.get("id") or "")
        bid = str(b.get("id") or "")
        atitle = str(a.get("title") or "").lower()
        btitle = str(b.get("title") or "").lower()

        if active_tab_sort:
            if active_tab_sort == "recent":
                ra = rec_rank.get(aid, 99999)
                rb = rec_rank.get(bid, 99999)
                if ra != rb:
                    return -1 if ra < rb else 1
                return -1 if atitle < btitle else (1 if atitle > btitle else 0)
            if active_tab_sort == "alphabetical":
                return -1 if atitle < btitle else (1 if atitle > btitle else 0)
            if active_tab_sort == "date_added":
                da = int(a.get("dateAdded") or 0)
                db = int(b.get("dateAdded") or 0)
                if da != db:
                    return -1 if db < da else 1
                return -1 if atitle < btitle else (1 if atitle > btitle else 0)
            if active_tab_sort == "size_on_disk":
                sa = int(a.get("sizeBytes") or 0)
                sb = int(b.get("sizeBytes") or 0)
                if sa != sb:
                    return -1 if sb < sa else 1
                return -1 if atitle < btitle else (1 if atitle > btitle else 0)

        # isMainRow == True: Favorites first
        a_fav = aid in fav_set
        b_fav = bid in fav_set
        if a_fav != b_fav:
            return -1 if a_fav else 1
        if a_fav and b_fav:
            oa = order_rank.get(aid, 99999) if order_rank is not None else 99999
            ob = order_rank.get(bid, 99999) if order_rank is not None else 99999
            if oa != ob:
                return -1 if oa < ob else 1
            fa = fav_rank.get(aid, 99999)
            fb = fav_rank.get(bid, 99999)
            if fa != fb:
                return -1 if fa < fb else 1

        if top_tab in ("recent", "all"):
            ra = rec_rank.get(aid, 99999)
            rb = rec_rank.get(bid, 99999)
            if ra != rb:
                return -1 if ra < rb else 1

        if order_rank is not None:
            oa = order_rank.get(aid, 99999)
            ob = order_rank.get(bid, 99999)
            if oa != ob:
                return -1 if oa < ob else 1

        ia = base_index.get(aid, 0)
        ib = base_index.get(bid, 0)
        return -1 if ia < ib else (1 if ia > ib else 0)

    filtered.sort(key=cmp_to_key(_cmp))
    return filtered
