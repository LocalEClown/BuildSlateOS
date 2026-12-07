"""Shared LayerShellQt C++ helper lookup & ctypes wrapper for BuildSlateOS Phase 2 overlays."""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .paths import get_buildui_cache_dir, safe_log_error

LAYER_BACKGROUND = 0
LAYER_BOTTOM = 1
LAYER_TOP = 2
LAYER_OVERLAY = 3

ANCHOR_TOP = 1
ANCHOR_BOTTOM = 2
ANCHOR_LEFT = 4
ANCHOR_RIGHT = 8
ANCHOR_ALL = ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_LEFT | ANCHOR_RIGHT

KB_NONE = 0
KB_EXCLUSIVE = 1
KB_ON_DEMAND = 2


def get_layershell_cpp_path() -> Path:
    return Path(__file__).resolve().parent / "native" / "buildui_layershell.cpp"


def detect_qt6_rpm_version(logger: Optional[Any] = None) -> str:
    if shutil.which("rpm"):
        try:
            proc = subprocess.run(
                ["rpm", "-q", "--qf", "%{VERSION}", "qt6-qtbase"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0 and (proc.stdout or "").strip():
                return proc.stdout.strip()
        except Exception as exc:
            safe_log_error(logger, "LAYERSHELL_WARN", "Failed to query qt6-qtbase RPM version", exc)
    return "unknown"


def compute_helper_cache_path(
    cpp_path: Optional[Path] = None,
    qt_version: Optional[str] = None,
    logger: Optional[Any] = None,
) -> Path:
    cpp = cpp_path or get_layershell_cpp_path()
    qt_ver = qt_version or detect_qt6_rpm_version(logger=logger)
    src_hash = "missing"
    if cpp.is_file():
        try:
            src_hash = hashlib.sha256(cpp.read_bytes()).hexdigest()[:12]
        except OSError as exc:
            safe_log_error(logger, "LAYERSHELL_ERROR", f"Failed to hash {cpp}", exc)
            src_hash = "unreadable"
    safe_qt = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in qt_ver)
    return get_buildui_cache_dir() / f"libbuildui_layershell-qt{safe_qt}-{src_hash}.so"


def find_cached_layershell_so(logger: Optional[Any] = None) -> str:
    try:
        env_so = os.environ.get("BUILDUI_LAYERSHELL_SO", "").strip()
        if env_so and os.path.isfile(env_so):
            return env_so
        exact = compute_helper_cache_path(logger=logger)
        if exact.is_file():
            return str(exact)
        cache_dir = get_buildui_cache_dir()
        if cache_dir.is_dir():
            cands = sorted(cache_dir.glob("libbuildui_layershell*.so"), key=lambda p: p.stat().st_mtime, reverse=True)
            if cands:
                return str(cands[0])
    except OSError as exc:
        safe_log_error(logger, "LAYERSHELL_ERROR", "Failed while searching for cached LayerShell helper", exc)
    return ""


class LayerShellBridge:
    """Thin ctypes wrapper around cached `libbuildui_layershell.so`."""

    def __init__(self, so_path: str = "", logger: Optional[Any] = None) -> None:
        self._logger = logger
        self.so_path = so_path or find_cached_layershell_so(logger=logger)
        self.lib: Optional[ctypes.CDLL] = None
        self.version: str = ""
        self.load_error: str = ""

        if not self.so_path or not os.path.isfile(self.so_path):
            self.load_error = f"LayerOverlay helper not found at: {self.so_path or '(not compiled)'}"
            return

        try:
            lib = ctypes.CDLL(self.so_path)
            lib.buildui_helper_version.argtypes = []
            lib.buildui_helper_version.restype = ctypes.c_char_p

            lib.buildui_use_layer_shell.argtypes = []
            lib.buildui_use_layer_shell.restype = ctypes.c_int

            lib.buildui_configure_layer_window.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
            ]
            lib.buildui_configure_layer_window.restype = ctypes.c_int

            lib.buildui_set_keyboard_interactivity.argtypes = [ctypes.c_void_p, ctypes.c_int]
            lib.buildui_set_keyboard_interactivity.restype = ctypes.c_int

            lib.buildui_read_layer_window.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.c_char_p,
                ctypes.c_int,
            ]
            lib.buildui_read_layer_window.restype = ctypes.c_int

            self.lib = lib
            raw = lib.buildui_helper_version()
            self.version = raw.decode("utf-8", errors="replace") if raw else "unknown"
        except Exception as exc:
            self.load_error = f"Failed to load {self.so_path}: {exc}"
            safe_log_error(self._logger, "LAYERSHELL_ERROR", f"Failed to load {self.so_path}", exc)

    @property
    def loaded(self) -> bool:
        return self.lib is not None

    def use_layer_shell(self) -> int:
        if not self.lib:
            return -1
        try:
            return int(self.lib.buildui_use_layer_shell())
        except Exception as exc:
            safe_log_error(self._logger, "LAYERSHELL_ERROR", "buildui_use_layer_shell() failed", exc)
            return -1

    def configure(
        self,
        qwindow_ptr: int,
        *,
        layer: int = LAYER_OVERLAY,
        anchors: int = ANCHOR_ALL,
        keyboard_mode: int = KB_EXCLUSIVE,
        exclusive_zone: int = -1,
        scope: str = "buildui-quick-guide",
        margins: Tuple[int, int, int, int] = (0, 0, 0, 0),
    ) -> int:
        if not self.lib:
            return -1
        try:
            mt, mr, mb, ml = margins
            return int(
                self.lib.buildui_configure_layer_window(
                    ctypes.c_void_p(qwindow_ptr),
                    int(layer),
                    int(anchors),
                    int(keyboard_mode),
                    int(exclusive_zone),
                    scope.encode("utf-8"),
                    int(mt),
                    int(mr),
                    int(mb),
                    int(ml),
                )
            )
        except Exception as exc:
            safe_log_error(self._logger, "LAYERSHELL_ERROR", "buildui_configure_layer_window() failed", exc)
            return -1

    def read_state(self, qwindow_ptr: int) -> Optional[Dict[str, Any]]:
        if not self.lib:
            return None
        try:
            c_layer = ctypes.c_int(-1)
            c_anchors = ctypes.c_int(0)
            c_kb = ctypes.c_int(-1)
            c_zone = ctypes.c_int(0)
            scope_buf = ctypes.create_string_buffer(256)
            rc = int(
                self.lib.buildui_read_layer_window(
                    ctypes.c_void_p(qwindow_ptr),
                    ctypes.byref(c_layer),
                    ctypes.byref(c_anchors),
                    ctypes.byref(c_kb),
                    ctypes.byref(c_zone),
                    scope_buf,
                    256,
                )
            )
            if rc != 0:
                return None
            return {
                "layer": c_layer.value,
                "anchors": c_anchors.value,
                "keyboard": c_kb.value,
                "exclusive_zone": c_zone.value,
                "scope": scope_buf.value.decode("utf-8", errors="replace"),
            }
        except Exception as exc:
            safe_log_error(self._logger, "LAYERSHELL_ERROR", "buildui_read_layer_window() failed", exc)
            return None
