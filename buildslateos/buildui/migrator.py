"""Non-destructive v0.5.x (~/.config/custom-launcher) -> BuildUI (~/.config/buildui) migrator.

CRITICAL SAFETY CONTRACT:
- Reads strictly from ~/.config/custom-launcher.
- NEVER writes, renames, chmods, or deletes anything inside ~/.config/custom-launcher.
- Copies:
  1. config.json (rewriting internal path references ONLY in the new copy)
  2. media/ (custom box art, hero backdrops, logos, hero videos, theme music)
  3. fonts/ (user custom fonts)
  4. sounds/ (user custom UI sounds)
  5. Cloud-app & browser profiles (webapp-profile/, browser-profile/,
     cloud-profile-*, oauth-profile-*, cloud-gamepad-ext/) so YouTube, Twitch,
     Amazon Luna, and Xbox Cloud stay logged in.
  6. Storefront OAuth & cached library JSON files (gog_auth.json, gog_library.json,
     epic_auth.json, epic_library.json, amazon_auth.json, amazon_library.json).
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .paths import safe_log_error


TRANSIENT_SKIP_NAMES = {
    "SingletonLock",
    "SingletonSocket",
    "SingletonCookie",
    "RunningChromeVersion",
    "LOCK",
    ".org.chromium.Chromium.lock",
}

STOREFRONT_JSON_FILES = (
    "gog_auth.json",
    "gog_library.json",
    "epic_auth.json",
    "epic_library.json",
    "amazon_auth.json",
    "amazon_library.json",
)


@dataclass
class MigrationInventory:
    source_dir: Path
    exists: bool = False
    has_config: bool = False
    media_files: int = 0
    fonts_files: int = 0
    sounds_files: int = 0
    browser_profiles: List[str] = field(default_factory=list)
    storefront_files: List[str] = field(default_factory=list)
    total_bytes: int = 0

    def has_anything(self) -> bool:
        return bool(
            self.has_config
            or self.media_files > 0
            or self.fonts_files > 0
            or self.sounds_files > 0
            or self.browser_profiles
            or self.storefront_files
        )

    def summary_lines(self) -> List[str]:
        lines: List[str] = []
        if self.has_config:
            lines.append("Settings, theme, favorites, custom games & overrides (config.json)")
        if self.media_files:
            lines.append(f"Artwork, heroes, logos, videos & music (media/ · {self.media_files} files)")
        if self.fonts_files:
            lines.append(f"Custom fonts (fonts/ · {self.fonts_files} files)")
        if self.sounds_files:
            lines.append(f"Custom UI sound effects (sounds/ · {self.sounds_files} files)")
        if self.browser_profiles:
            preview = ", ".join(self.browser_profiles[:4])
            if len(self.browser_profiles) > 4:
                preview += f" (+{len(self.browser_profiles) - 4} more)"
            lines.append(f"Cloud-app & browser login profiles ({preview})")
        if self.storefront_files:
            lines.append(f"Linked storefront sessions & caches ({', '.join(self.storefront_files)})")
        return lines


def _is_profile_dir_name(name: str) -> bool:
    low = name.lower()
    return (
        low in ("webapp-profile", "browser-profile", "cloud-gamepad-ext")
        or low.startswith("cloud-profile-")
        or low.startswith("oauth-profile-")
    )


def _count_files_and_bytes(root: Path) -> Tuple[int, int]:
    files = 0
    total = 0
    if not root.is_dir():
        return 0, 0
    for dirpath, _, filenames in os.walk(root, followlinks=False):
        for fn in filenames:
            if fn in TRANSIENT_SKIP_NAMES:
                continue
            fp = Path(dirpath) / fn
            try:
                st = fp.lstat()
                if stat.S_ISREG(st.st_mode):
                    files += 1
                    total += st.st_size
            except OSError:
                continue
    return files, total


def inspect_legacy_v05_profile(legacy_dir: Path, logger: Optional[Any] = None) -> MigrationInventory:
    """Strictly read-only inventory of ~/.config/custom-launcher."""
    inv = MigrationInventory(source_dir=legacy_dir, exists=legacy_dir.is_dir())
    if not inv.exists:
        return inv

    cfg_path = legacy_dir / "config.json"
    if cfg_path.is_file():
        inv.has_config = True
        try:
            inv.total_bytes += cfg_path.stat().st_size
        except OSError as exc:
            safe_log_error(logger, "MIGRATION_WARN", f"Could not stat {cfg_path}", exc)

    inv.media_files, media_b = _count_files_and_bytes(legacy_dir / "media")
    inv.fonts_files, fonts_b = _count_files_and_bytes(legacy_dir / "fonts")
    inv.sounds_files, sounds_b = _count_files_and_bytes(legacy_dir / "sounds")
    inv.total_bytes += media_b + fonts_b + sounds_b

    try:
        for ent in sorted(legacy_dir.iterdir(), key=lambda p: p.name.lower()):
            if ent.is_dir() and not ent.is_symlink() and _is_profile_dir_name(ent.name):
                inv.browser_profiles.append(ent.name)
                _, pb = _count_files_and_bytes(ent)
                inv.total_bytes += pb
            elif ent.is_file() and ent.name in STOREFRONT_JSON_FILES:
                inv.storefront_files.append(ent.name)
                try:
                    inv.total_bytes += ent.stat().st_size
                except OSError as exc:
                    safe_log_error(logger, "MIGRATION_WARN", f"Could not stat {ent}", exc)
    except OSError as exc:
        safe_log_error(logger, "MIGRATION_ERROR", f"Failed to scan legacy profile directory {legacy_dir}", exc)

    return inv


def should_prompt_migration(buildui_dir: Path, legacy_dir: Path, logger: Optional[Any] = None) -> bool:
    """Prompt on first launch ONLY when buildui isn't initialized yet and legacy data exists."""
    try:
        if (buildui_dir / "config.json").is_file() or (buildui_dir / ".migration_done").is_file():
            return False
        return inspect_legacy_v05_profile(legacy_dir, logger=logger).has_anything()
    except Exception as exc:
        safe_log_error(logger, "MIGRATION_ERROR", "Failed checking migration prompt state", exc)
        return False


def _copy_dir_readonly_source(src_dir: Path, dst_dir: Path, warnings: List[str]) -> int:
    """Copy directory tree safely without touching source or crashing on Chromium sockets/locks."""
    copied = 0
    if not src_dir.is_dir():
        return 0
    dst_dir.mkdir(parents=True, exist_ok=True)
    for cur_root, dirnames, filenames in os.walk(src_dir, followlinks=False):
        rel = Path(cur_root).relative_to(src_dir)
        target_root = dst_dir / rel
        target_root.mkdir(parents=True, exist_ok=True)

        # Skip Chromium lock/socket directories if any
        dirnames[:] = [d for d in dirnames if d not in TRANSIENT_SKIP_NAMES]

        for fn in filenames:
            if fn in TRANSIENT_SKIP_NAMES:
                continue
            src_fp = Path(cur_root) / fn
            dst_fp = target_root / fn
            try:
                st = src_fp.lstat()
                if stat.S_ISSOCK(st.st_mode) or stat.S_ISFIFO(st.st_mode):
                    continue
                if stat.S_ISLNK(st.st_mode):
                    # Preserve non-lock symlinks safely without dereferencing broken targets
                    link_target = os.readlink(src_fp)
                    if dst_fp.exists() or dst_fp.is_symlink():
                        dst_fp.unlink()
                    os.symlink(link_target, dst_fp)
                    copied += 1
                elif stat.S_ISREG(st.st_mode):
                    shutil.copy2(src_fp, dst_fp)
                    copied += 1
            except OSError as exc:
                warnings.append(f"Skipped {src_fp.name}: {exc}")
    return copied


def _rewrite_copied_paths(obj: Any, old_prefix: str, new_prefix: str) -> Any:
    """Rewrite internal path references strictly inside the copied BuildUI config.json."""
    if isinstance(obj, str):
        if obj == old_prefix or obj.startswith(old_prefix + os.sep):
            return new_prefix + obj[len(old_prefix):]
        return obj
    if isinstance(obj, list):
        return [_rewrite_copied_paths(v, old_prefix, new_prefix) for v in obj]
    if isinstance(obj, dict):
        return {k: _rewrite_copied_paths(v, old_prefix, new_prefix) for k, v in obj.items()}
    return obj


def migrate_from_v05(legacy_dir: Path, buildui_dir: Path, logger: Optional[Any] = None) -> Dict[str, Any]:
    """Copy v0.5.x config, media, fonts, sounds, browser profiles & storefront caches into buildui_dir.

    Strictly read-only on `legacy_dir` — originals are NEVER modified.
    """
    try:
        buildui_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        err = safe_log_error(logger, "MIGRATION_ERROR", f"Cannot create {buildui_dir}", exc, include_traceback=True)
        return {"ok": False, "error": err}

    warnings: List[str] = []
    copied_files = 0
    copied_sections: List[str] = []

    old_prefix = str(legacy_dir.resolve())
    new_prefix = str(buildui_dir.resolve())

    # 1. Copy & adapt config.json (only mutating our NEW copy in buildui_dir!)
    legacy_cfg = legacy_dir / "config.json"
    if legacy_cfg.is_file():
        try:
            raw = json.loads(legacy_cfg.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raw = {}
            adapted = _rewrite_copied_paths(raw, old_prefix, new_prefix)
            adapted["buildui_migrated_from"] = str(legacy_dir)
            adapted["buildui_migrated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
            tmp_cfg = buildui_dir / "config.json.tmp"
            tmp_cfg.write_text(json.dumps(adapted, indent=2), encoding="utf-8")
            os.replace(tmp_cfg, buildui_dir / "config.json")
            copied_files += 1
            copied_sections.append("config.json")
        except Exception as exc:
            msg = f"Could not import config.json: {exc}"
            warnings.append(msg)
            safe_log_error(logger, "MIGRATION_ERROR", "Could not import config.json", exc, include_traceback=True)

    # 2. Copy media/, fonts/, sounds/
    for folder in ("media", "fonts", "sounds"):
        src_sub = legacy_dir / folder
        if src_sub.is_dir():
            try:
                n = _copy_dir_readonly_source(src_sub, buildui_dir / folder, warnings)
                copied_files += n
                copied_sections.append(f"{folder}/ ({n} files)")
            except Exception as exc:
                warnings.append(f"Failed copying {folder}/: {exc}")
                safe_log_error(logger, "MIGRATION_ERROR", f"Failed copying {folder}/", exc, include_traceback=True)

    # 3. Copy cloud-app & browser profiles (keeps YouTube, Luna, Xbox Cloud, Twitch logged in!)
    if legacy_dir.is_dir():
        try:
            entries = sorted(legacy_dir.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            warnings.append(f"Could not list {legacy_dir}: {exc}")
            safe_log_error(logger, "MIGRATION_ERROR", f"Could not list {legacy_dir}", exc)
            entries = []
        for ent in entries:
            if ent.is_dir() and not ent.is_symlink() and _is_profile_dir_name(ent.name):
                try:
                    n = _copy_dir_readonly_source(ent, buildui_dir / ent.name, warnings)
                    copied_files += n
                    copied_sections.append(f"{ent.name}/ ({n} files)")
                except Exception as exc:
                    warnings.append(f"Failed copying {ent.name}/: {exc}")
                    safe_log_error(logger, "MIGRATION_ERROR", f"Failed copying {ent.name}/", exc)
            elif ent.is_file() and ent.name in STOREFRONT_JSON_FILES:
                try:
                    shutil.copy2(ent, buildui_dir / ent.name)
                    copied_files += 1
                    copied_sections.append(ent.name)
                except OSError as exc:
                    warnings.append(f"Skipped {ent.name}: {exc}")
                    safe_log_error(logger, "MIGRATION_WARN", f"Skipped {ent.name}", exc)

    if warnings:
        safe_log_error(
            logger,
            "MIGRATION_WARN",
            f"Completed with {len(warnings)} warning(s): {warnings[:8]}",
        )

    # Write migration marker so prompt does not re-appear
    marker = {
        "mode": "imported",
        "source": str(legacy_dir),
        "copied_files": copied_files,
        "sections": copied_sections,
        "warnings": warnings,
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    try:
        (buildui_dir / ".migration_done").write_text(json.dumps(marker, indent=2), encoding="utf-8")
    except OSError as exc:
        err = safe_log_error(logger, "MIGRATION_ERROR", "Failed to write .migration_done marker", exc)
        return {"ok": False, "error": err, **marker}
    return {"ok": True, **marker}


def initialize_fresh_profile(buildui_dir: Path, logger: Optional[Any] = None) -> Dict[str, Any]:
    """Create a clean BuildUI profile without touching ~/.config/custom-launcher."""
    try:
        buildui_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("media", "fonts", "sounds"):
            (buildui_dir / sub).mkdir(exist_ok=True)

        cfg_path = buildui_dir / "config.json"
        if not cfg_path.is_file():
            fresh_cfg = {
                "ui": {
                    "theme": "dark",
                    "accent": "#6ee7ff",
                    "accent2": "#a855f7",
                    "favorites": [],
                },
                "custom_games": [],
                "hidden_ids": [],
                "media_overrides": {},
                "title_overrides": {},
                "buildui_created_at": datetime.datetime.now().isoformat(timespec="seconds"),
            }
            tmp = buildui_dir / "config.json.tmp"
            tmp.write_text(json.dumps(fresh_cfg, indent=2), encoding="utf-8")
            os.replace(tmp, cfg_path)

        marker = {
            "mode": "fresh",
            "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        }
        (buildui_dir / ".migration_done").write_text(json.dumps(marker, indent=2), encoding="utf-8")
        return {"ok": True, **marker}
    except Exception as exc:
        err = safe_log_error(
            logger,
            "MIGRATION_ERROR",
            f"Failed to initialize fresh profile in {buildui_dir}",
            exc,
            include_traceback=True,
        )
        return {"ok": False, "error": err}
