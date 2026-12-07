"""Canonical filesystem paths and timestamped logger for BuildUI."""

from __future__ import annotations

import datetime
import os
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Optional


def get_xdg_config_home() -> Path:
    raw = os.environ.get("XDG_CONFIG_HOME")
    if raw and raw.strip():
        return Path(raw).expanduser()
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata and appdata.strip():
            return Path(appdata)
    return Path.home() / ".config"


def get_xdg_cache_home() -> Path:
    raw = os.environ.get("XDG_CACHE_HOME")
    if raw and raw.strip():
        return Path(raw).expanduser()
    if sys.platform == "win32":
        localappdata = os.environ.get("LOCALAPPDATA")
        if localappdata and localappdata.strip():
            return Path(localappdata)
    return Path.home() / ".cache"


def get_buildui_config_dir() -> Path:
    return get_xdg_config_home() / "buildui"


def get_buildui_cache_dir() -> Path:
    return get_xdg_cache_home() / "buildui"


get_cache_dir = get_buildui_cache_dir


def get_legacy_v05_config_dir() -> Path:
    return get_xdg_config_home() / "custom-launcher"


def get_phase1_log_path() -> Path:
    return get_buildui_cache_dir() / "phase1.log"


def safe_log_error(
    logger: Optional[Any],
    section: str,
    context: str,
    exc: Optional[BaseException] = None,
    *,
    include_traceback: bool = False,
) -> str:
    """Safely record an error to BuildUILogger (or stderr fallback) without ever raising."""
    detail = f"{context}: {type(exc).__name__}: {exc}" if exc is not None else str(context)
    if logger is not None:
        try:
            if hasattr(logger, "log_exception"):
                return str(logger.log_exception(section, context, exc, include_traceback=include_traceback))
            if hasattr(logger, "log"):
                if include_traceback and exc is not None:
                    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
                    logger.log(section, f"{detail}\n{tb}")
                else:
                    logger.log(section, detail)
                return detail
        except Exception:
            pass
    try:
        sys.stderr.write(f"[{section}] {detail}\n")
        sys.stderr.flush()
    except Exception:
        pass
    return detail


class BuildUILogger:
    """Thread-safe, append-safe structured logger writing to ~/.cache/buildui/phase1.log."""

    def __init__(self, log_path: Optional[Path] = None, reset: bool = False) -> None:
        self.log_path = Path(log_path) if log_path is not None else get_phase1_log_path()
        self._lock = threading.RLock()
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if reset:
                ts = datetime.datetime.now().isoformat(timespec="seconds")
                self.log_path.write_text(
                    f"# BuildSlateOS (BuildUI) Phase 1 Log\n# Started: {ts}\n\n",
                    encoding="utf-8",
                )
        except OSError as exc:
            self._fallback_stderr("LOGGER_INIT_ERROR", f"Cannot initialize log {self.log_path}: {exc}")

    @staticmethod
    def _fallback_stderr(section: str, message: str) -> None:
        try:
            ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            sys.stderr.write(f"[{ts}] [{section}] {message}\n")
            sys.stderr.flush()
        except Exception:
            pass

    def log(self, section: str, message: str) -> None:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] [{section}] {message}\n"
        with self._lock:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
            except OSError as exc:
                self._fallback_stderr(section, f"{message} (log write failed: {exc})")

    def log_exception(
        self,
        section: str,
        context: str,
        exc: Optional[BaseException] = None,
        *,
        include_traceback: bool = True,
    ) -> str:
        """Log an error message with optional formatted traceback; never raises."""
        if exc is None:
            exc = sys.exc_info()[1]
        if exc is not None:
            summary = f"{context}: {type(exc).__name__}: {exc}"
            if include_traceback:
                tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
                msg = f"{summary}\n{tb_text}" if tb_text else summary
            else:
                msg = summary
        else:
            summary = str(context)
            msg = summary
        self.log(section, msg)
        return summary

    def write_block(self, text: str) -> None:
        with self._lock:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as fh:
                    fh.write("\n" + text.rstrip() + "\n\n")
            except OSError as exc:
                self._fallback_stderr("LOG_BLOCK_ERROR", f"write_block failed: {exc}\n{text}")
