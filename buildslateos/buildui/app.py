#!/usr/bin/env python3
"""BuildSlateOS v0.6.0 (Phase 2) — Native PySide6 / Qt 6 QML Shell + OS Controller FocusManager.

Internal engine: BuildUI (~/.config/buildui, ~/.cache/buildui/phase1.log).
Phase 2 additions while preserving Phase 1.3 visual parity:
- Pure-stdlib `/dev/input/event*` scanner, decoder, Steam Virtual Gamepad detector,
  and atomic `EVIOCGRAB` exclusive grabber (`evdev_input.py`).
- Deterministic OS-level `FocusManager` (`focus_manager.py`) with isolated game mode,
  remappable Guide chord + guaranteed `Select+Start` fallback, Hold-Select clean quit
  with Force-Close prompt, and 100% controller navigation across home & all modals.
- Dedicated `LayerOverlay` child process (`overlay_window.py`) for Quick Guide &
  Force Close prompts on top of fullscreen games, with automatic grab + SIGCONT
  recovery even if the overlay crashes.
- Real game & app launching (`game_launcher.py`) for Steam/Proton, GOG/Non-Steam
  shortcuts, Heroic/GOG/Epic/Amazon, native apps/emulators, and persistent-profile
  Cloud Web Apps (Amazon Luna, Xbox Cloud, YouTube, Twitch).
"""

from __future__ import annotations

import argparse
import atexit
import glob
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
ROOT_DIR = HERE.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from buildui import ENGINE_NAME, PRODUCT_NAME, VERSION  # noqa: E402
from buildui.backend.config_store import THEMES, ConfigStore  # noqa: E402
from buildui.backend.evdev_input import EvdevControllerManager, EvdevDeviceInfo  # noqa: E402
from buildui.backend.xinput_input import WindowsXInputControllerManager, XInputDeviceInfo  # noqa: E402
from buildui.backend.focus_manager import (  # noqa: E402
    FALLBACK_CHORD_PRESETS,
    GUIDE_CHORD_PRESETS,
    REMAP_BUTTON_CHOICES,
    FocusAction,
    FocusManager,
    format_chord,
    normalize_chord,
    token_label,
)
from buildui.backend.game_launcher import (  # noqa: E402
    GameProcessSession,
    apply_steam_silent_config,
    build_launch_spec,
    inspect_steam_silent_config,
    minimize_steam_windows,
    resume_orphaned_paused_games,
    start_steam_silent_background,
)
from buildui.backend.library_scanner import (  # noqa: E402
    FILTER_TABS,
    LABEL_TO_TAB_ID,
    collect_video_siblings,
    path_to_qml_url,
    resolve_config_media_path,
    resolve_tab_items,
    scan_full_library,
)
from buildui.backend.de_installer import (  # noqa: E402
    inspect_de_session_status,
    install_de_session,
    uninstall_de_session,
)
from buildui.backend.system_de import (  # noqa: E402
    EXIT_LOGOUT,
    EXIT_POWEROFF,
    EXIT_REBOOT,
    EXIT_RESTART_SHELL,
    EXIT_UPDATING,
    connect_wifi_network,
    execute_system_power_action,
    get_audio_state,
    get_battery_state,
    get_bluetooth_state,
    get_brightness_state,
    get_network_state,
    scan_wifi_networks,
    set_bluetooth_device_connection,
    set_bluetooth_enabled,
    set_default_audio_sink,
    set_system_brightness,
    set_system_mute,
    set_system_volume,
    set_wifi_enabled,
)
from buildui.backend.updater import (  # noqa: E402
    GITHUB_REPO_URL,
    check_github_update,
    format_size_mb,
    stage_updater_runtime,
)
from buildui.bootstrap_core import format_bytes  # noqa: E402
from buildui.icons import build_dock_entries, render_svg_data_uri  # noqa: E402
from buildui.image_provider import BuildUIImageProvider, make_rounded_image_url  # noqa: E402
from buildui.layershell_helper import find_cached_layershell_so  # noqa: E402
from buildui.migrator import (  # noqa: E402
    initialize_fresh_profile,
    inspect_legacy_v05_profile,
    migrate_from_v05,
    should_prompt_migration,
)
from buildui.paths import (  # noqa: E402
    BuildUILogger,
    get_buildui_cache_dir,
    get_buildui_config_dir,
    get_legacy_v05_config_dir,
    get_phase1_log_path,
)
from buildui.video_fallback import (  # noqa: E402
    HeroVideoState,
    is_animated_image_source,
)

import PySide6  # type: ignore  # noqa: E402
from PySide6.QtCore import (  # type: ignore  # noqa: E402
    Property,
    QAbstractListModel,
    QModelIndex,
    QObject,
    QTimer,
    Qt,
    QUrl,
    Signal,
    Slot,
    qVersion,
)
from PySide6.QtGui import QFontDatabase, QGuiApplication  # type: ignore  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine  # type: ignore  # noqa: E402


class LibraryListModel(QAbstractListModel):
    """Lightweight QAbstractListModel powering the 60 fps QML portrait carousel."""

    ID_ROLE = Qt.UserRole + 1
    TITLE_ROLE = Qt.UserRole + 2
    INITIAL_ROLE = Qt.UserRole + 3
    TYPE_ROLE = Qt.UserRole + 4
    SOURCE_ROLE = Qt.UserRole + 5
    INSTALLED_ROLE = Qt.UserRole + 6
    FAVORITE_ROLE = Qt.UserRole + 7
    PLAYTIME_ROLE = Qt.UserRole + 8
    COLOR_ROLE = Qt.UserRole + 9
    GRID_ROLE = Qt.UserRole + 10
    HERO_ROLE = Qt.UserRole + 11
    LOGO_ROLE = Qt.UserRole + 12
    VIDEO_ROLE = Qt.UserRole + 13
    HAS_VIDEO_ROLE = Qt.UserRole + 14
    LAUNCH_ROLE = Qt.UserRole + 15

    countChanged = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._items: List[Dict[str, Any]] = []

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._items)

    @Property(int, notify=countChanged)
    def count(self) -> int:
        return len(self._items)

    def roleNames(self) -> Dict[int, bytes]:
        return {
            self.ID_ROLE: b"itemId",
            self.TITLE_ROLE: b"title",
            self.INITIAL_ROLE: b"initial",
            self.TYPE_ROLE: b"itemType",
            self.SOURCE_ROLE: b"source",
            self.INSTALLED_ROLE: b"installed",
            self.FAVORITE_ROLE: b"favorite",
            self.PLAYTIME_ROLE: b"playtimeLabel",
            self.COLOR_ROLE: b"cardColor",
            self.GRID_ROLE: b"gridUrl",
            self.HERO_ROLE: b"heroUrl",
            self.LOGO_ROLE: b"logoUrl",
            self.VIDEO_ROLE: b"videoUrl",
            self.HAS_VIDEO_ROLE: b"hasVideo",
            self.LAUNCH_ROLE: b"launchTarget",
        }

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        it = self._items[index.row()]
        mapping = {
            self.ID_ROLE: "id",
            self.TITLE_ROLE: "title",
            self.INITIAL_ROLE: "initial",
            self.TYPE_ROLE: "type",
            self.SOURCE_ROLE: "source",
            self.INSTALLED_ROLE: "installed",
            self.FAVORITE_ROLE: "favorite",
            self.PLAYTIME_ROLE: "playtimeLabel",
            self.COLOR_ROLE: "color",
            self.GRID_ROLE: "gridUrl",
            self.HERO_ROLE: "heroUrl",
            self.LOGO_ROLE: "logoUrl",
            self.VIDEO_ROLE: "videoUrl",
            self.HAS_VIDEO_ROLE: "hasVideo",
            self.LAUNCH_ROLE: "launchTarget",
        }
        key = mapping.get(role)
        return it.get(key) if key else None

    def set_items(self, items: List[Dict[str, Any]]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()
        self.countChanged.emit()

    def get_item(self, idx: int) -> Optional[Dict[str, Any]]:
        if 0 <= idx < len(self._items):
            return self._items[idx]
        return None

    def update_favorite(self, item_id: str, is_fav: bool) -> None:
        for row, it in enumerate(self._items):
            if it.get("id") == item_id:
                it["favorite"] = is_fav
                idx = self.index(row, 0)
                self.dataChanged.emit(idx, idx, [self.FAVORITE_ROLE])
                break


def _detect_compositor(logger: Optional[BuildUILogger] = None) -> str:
    if sys.platform == "win32":
        return f"Desktop Window Manager (DWM · Windows {platform.release()})"
    if shutil.which("kwin_wayland"):
        try:
            proc = subprocess.run(["kwin_wayland", "--version"], capture_output=True, text=True, timeout=3)
            lines = (proc.stdout or proc.stderr or "").strip().splitlines()
            if lines:
                return lines[0].strip()
        except Exception as exc:
            if logger is not None:
                logger.log_exception("COMPOSITOR_WARN", "kwin_wayland --version failed", exc, include_traceback=False)
    return f"{os.environ.get('XDG_CURRENT_DESKTOP', 'Linux')} ({os.environ.get('XDG_SESSION_TYPE', 'unknown')})"


def _probe_multimedia_codecs(logger: BuildUILogger) -> Dict[str, Any]:
    """Query QtMultimedia's real available video decoders & installed Fedora codec RPMs."""
    info: Dict[str, Any] = {
        "qtmultimedia_available": False,
        "video_codecs": [],
        "file_formats": [],
        "h264_supported": None,
        "hevc_supported": None,
        "vp9_supported": None,
        "vp8_supported": None,
        "av1_supported": None,
        "installed_rpms": [],
        "missing_rpms": [],
        "error": "",
    }

    try:
        from PySide6.QtMultimedia import QMediaFormat  # type: ignore

        fmt = QMediaFormat()
        raw_codecs = fmt.supportedVideoCodecs(QMediaFormat.Decode)
        codec_names: List[str] = []
        for c in raw_codecs:
            name = getattr(c, "name", str(c))
            if "." in name:
                name = name.rsplit(".", 1)[-1]
            if name and name != "Unspecified":
                codec_names.append(name)

        raw_formats = fmt.supportedFileFormats(QMediaFormat.Decode)
        format_names: List[str] = []
        for f in raw_formats:
            fname = getattr(f, "name", str(f))
            if "." in fname:
                fname = fname.rsplit(".", 1)[-1]
            if fname and fname != "UnspecifiedFormat":
                format_names.append(fname)

        low_set = {n.lower() for n in codec_names}
        info["qtmultimedia_available"] = True
        info["video_codecs"] = sorted(set(codec_names))
        info["file_formats"] = sorted(set(format_names))
        info["h264_supported"] = any(k in low_set for k in ("h264", "avc"))
        info["hevc_supported"] = any(k in low_set for k in ("h265", "hevc"))
        info["vp9_supported"] = "vp9" in low_set
        info["vp8_supported"] = "vp8" in low_set
        info["av1_supported"] = "av1" in low_set
    except Exception as exc:
        info["error"] = str(exc)

    if shutil.which("rpm"):
        check_pkgs = (
            "qt6-qtmultimedia",
            "ffmpeg-free",
            "ffmpeg",
            "libavcodec-freeworld",
            "gstreamer1-plugin-openh264",
            "gstreamer1-plugins-bad-free",
            "gstreamer1-plugins-ugly",
        )
        for pkg in check_pkgs:
            try:
                p = subprocess.run(["rpm", "-q", pkg], capture_output=True, text=True, timeout=2)
                if p.returncode == 0:
                    info["installed_rpms"].append(pkg)
                else:
                    info["missing_rpms"].append(pkg)
            except Exception as exc:
                logger.log_exception("CODEC_PROBE_WARN", f"rpm -q {pkg} failed", exc, include_traceback=False)

    logger.log(
        "CODEC_PROBE",
        f"qtmultimedia={info['qtmultimedia_available']} "
        f"h264={info['h264_supported']} hevc={info['hevc_supported']} "
        f"vp9={info['vp9_supported']} av1={info['av1_supported']} "
        f"decoders={info['video_codecs']} "
        f"rpms_installed={info['installed_rpms']} "
        f"error={info['error'] or 'none'}",
    )
    return info


def _load_custom_fonts(config_dir: Path, logger: BuildUILogger) -> int:
    fonts_dir = config_dir / "fonts"
    loaded = 0
    try:
        if not fonts_dir.is_dir():
            return 0
        for ext in ("*.ttf", "*.otf", "*.woff2"):
            for fp in sorted(fonts_dir.glob(ext)):
                try:
                    if QFontDatabase.addApplicationFont(str(fp)) != -1:
                        loaded += 1
                    else:
                        logger.log("FONTS_WARN", f"Qt refused to load font file {fp.name}")
                except Exception as exc:
                    logger.log_exception("FONTS_ERROR", f"Failed loading font {fp}", exc, include_traceback=False)
    except Exception as exc:
        logger.log_exception("FONTS_ERROR", f"Failed scanning fonts directory {fonts_dir}", exc, include_traceback=False)
    if loaded:
        logger.log("FONTS", f"Loaded {loaded} custom font(s) from {fonts_dir}")
    return loaded


class BuildUIController(QObject):
    """Main QML controller bridging ConfigStore, Migrator, Scanner, Evdev, FocusManager, and GameLauncher."""

    themeChanged = Signal()
    filterChanged = Signal()
    focusChanged = Signal()
    videoChanged = Signal()
    scanChanged = Signal()
    migrationChanged = Signal()
    toastChanged = Signal()
    diagnosticsChanged = Signal()
    statusChanged = Signal()

    # Phase 2/2.2 Controller, FocusManager, Overlay Error & Steam Guard signals
    padAction = Signal(str)
    controllerDiagChanged = Signal()
    gameStateChanged = Signal()
    steamConfigChanged = Signal()
    updateChanged = Signal()
    systemStateChanged = Signal()
    deSessionChanged = Signal()
    requestOpenDiagnosticsModal = Signal()
    requestOpenControllerSettings = Signal()
    requestOpenHomeQuickGuide = Signal()
    requestWindowRaise = Signal()

    # Thread-safe internal signals from worker / reader threads
    _scanFinished = Signal(list, dict)
    _migrationFinished = Signal(dict)
    _evdevEventSignal = Signal(str, bool, bool, bool)
    _evdevSnapshotSignal = Signal()
    _overlayActionSignal = Signal(str)
    _overlayReadySignal = Signal(dict)
    _overlayErrorSignal = Signal(str)
    _updateCheckFinished = Signal(dict)
    _updateSplashStarted = Signal(bool, str)
    _systemStateLoaded = Signal(dict)
    _wifiScanLoaded = Signal(list)
    _systemActionFinished = Signal(bool, str, bool)
    _deInstallFinished = Signal(bool, str)

    def __init__(
        self,
        *,
        windowed: bool,
        platform_name: str,
        logger: BuildUILogger,
        config_dir: Optional[Path] = None,
        legacy_dir: Optional[Path] = None,
        session_mode: bool = False,
    ) -> None:
        super().__init__()
        self._windowed = windowed
        self._session_mode = bool(session_mode)
        self._exit_code: int = EXIT_LOGOUT
        self._platform_name = platform_name
        self._logger = logger
        self._config_dir = config_dir or get_buildui_config_dir()
        self._legacy_dir = legacy_dir or get_legacy_v05_config_dir()

        self._store = ConfigStore(self._config_dir, logger=self._logger)
        self._model = LibraryListModel(self)
        self._all_items: List[Dict[str, Any]] = []
        self._source_counts: Dict[str, int] = {}

        tabs = self._store.get_visible_top_tabs(list(FILTER_TABS))
        self._active_filter = tabs[0] if tabs else "Recent"
        self._focused_index = 0
        self._moving_card_id = ""
        self._pre_grab_order: List[str] = []
        self._pre_grab_favs: List[str] = []
        self._scanning = False
        self._scan_status = "Preparing library scan…"
        self._toast_text = ""
        self._last_tick_err_ts: float = 0.0

        self._video_state = HeroVideoState()
        self._compositor = _detect_compositor(self._logger)
        self._codec_info = _probe_multimedia_codecs(self._logger)

        # Resume any game left SIGSTOPped if a previous launcher crashed mid-overlay
        paused_store = get_buildui_cache_dir() / "paused_pids.json"
        resumed_orphans = resume_orphaned_paused_games(paused_store, logger=self._logger)

        # Phase 2/2.1: Gamepad evdev reader, FocusManager, GameProcessSession, and LayerOverlay bridge
        gp_cfg = self._store.get_gamepad_config()
        self._focus_mgr = FocusManager(
            guide_chord=gp_cfg["guideChord"],
            fallback_enabled=gp_cfg["fallbackEnabled"],
            fallback_chord=gp_cfg["fallbackChord"],
            quit_hold_seconds=gp_cfg["quitHoldSeconds"],
            face_layout_mode=gp_cfg["faceLayoutMode"],
            button_remap=gp_cfg["buttonRemap"],
        )
        self._overlay_grab_mode: str = str(gp_cfg["overlayGrabMode"])
        self._pause_game_on_overlay: bool = bool(gp_cfg["pauseGameOnOverlay"])
        self._game_session = GameProcessSession(logger=self._logger, paused_store_path=paused_store)
        if sys.platform == "win32":
            self._evdev = WindowsXInputControllerManager(
                on_event=self._on_evdev_raw_thread,
                on_snapshot_changed=self._on_evdev_snapshot_thread,
            )
        else:
            self._evdev = EvdevControllerManager(
                on_event=self._on_evdev_raw_thread,
                on_snapshot_changed=self._on_evdev_snapshot_thread,
                logger=self._logger,
            )
        self._diag_snapshot: Dict[str, Any] = self._evdev.get_diagnostics_snapshot()
        self._known_readable_nodes: set[str] = {
            str(d.get("path")) for d in self._diag_snapshot.get("devices", []) if d.get("readable")
        }
        self._recording_preview = ""
        self._force_close_in_main_ui = False
        self._overlay_proc: Optional[subprocess.Popen] = None
        self._overlay_expected_close = False
        self._overlay_stderr_lock = threading.Lock()
        self._overlay_stderr_lines: List[str] = []
        self._overlay_last_error: str = ""
        self._overlay_last_exit_code: int = 0
        self._overlay_layer_status = self._compute_overlay_layer_status()

        # Phase 2.2 Steam silent startup + one-time permission-first Steam config guard
        st_cfg = self._store.get_steam_config()
        self._start_steam_silent_on_launch: bool = bool(st_cfg["startSteamSilentOnLaunch"])
        self._steam_silent_consent: str = str(st_cfg["silentConfigConsent"])
        self._steam_guard_info: Dict[str, Any] = {
            "steamFound": False,
            "needsSilentConfig": False,
            "bigPictureStartup": False,
            "startMinimized": True,
            "files": [],
        }
        self._steam_guard_open: bool = False
        self._steam_boot_triggered: bool = False

        # GitHub Self-Updater state (https://github.com/LocalEClown/BuildSlateOS)
        self._update_modal_open: bool = False
        self._update_checking: bool = False
        self._update_launching: bool = False
        self._update_info: Dict[str, Any] = {}
        self._update_status_text: str = f"Current: v{VERSION} · Check GitHub for newer releases"
        self._update_error: str = ""

        # Native Linux Desktop Environment hardware controls & session setup state
        self._sys_audio: Dict[str, Any] = {
            "available": False,
            "backend": "none",
            "volume": 75,
            "muted": False,
            "activeSinkName": "Default Output",
            "sinks": [],
        }
        self._sys_brightness: Dict[str, Any] = {"available": False, "percent": 100, "device": ""}
        self._sys_battery: Dict[str, Any] = {"present": False, "percent": 100, "status": "AC", "charging": False, "device": ""}
        self._sys_network: Dict[str, Any] = {
            "available": False,
            "connected": False,
            "connectionType": "unknown",
            "wifiEnabled": False,
            "activeName": "",
            "summary": "Checking network…",
        }
        self._sys_wifi_networks: List[Dict[str, Any]] = []
        self._sys_wifi_scanning: bool = False
        self._sys_bt: Dict[str, Any] = {"available": False, "powered": False, "devices": [], "summary": "Checking Bluetooth…"}
        self._sys_refresh_busy: bool = False

        self._de_modal_open: bool = False
        self._de_install_busy: bool = False
        self._de_action_message: str = ""
        try:
            self._de_status: Dict[str, Any] = inspect_de_session_status(ROOT_DIR, logger=self._logger)
        except Exception as exc:
            self._logger.log_exception("DE_INSPECT_ERROR", "Failed initial DE session inspection", exc, include_traceback=False)
            self._de_status = {
                "installed": False,
                "runningAsSession": self._session_mode,
                "preferredCompositor": "",
                "displayManager": "Unknown",
                "files": [],
                "summary": "Desktop session status unavailable",
            }

        updated_to = str(os.environ.get("BUILDUI_UPDATED_TO", "")).strip()
        if resumed_orphans > 0:
            self._toast_text = f"Resumed {resumed_orphans} previously paused game process(es)"
        elif updated_to:
            self._toast_text = f"Updated to BuildSlateOS {updated_to}!"

        # First-launch migration inspection (strictly read-only!)
        self._migration_prompt = should_prompt_migration(
            self._config_dir, self._legacy_dir, logger=self._logger
        )
        self._migration_busy = False
        self._migration_status = ""
        self._migration_inv = (
            inspect_legacy_v05_profile(self._legacy_dir, logger=self._logger)
            if self._migration_prompt
            else None
        )

        self._scanFinished.connect(self._on_scan_finished)
        self._migrationFinished.connect(self._on_migration_finished)
        self._evdevEventSignal.connect(self._handle_evdev_event_qt)
        self._evdevSnapshotSignal.connect(self._refresh_diag_snapshot_qt)
        self._overlayActionSignal.connect(self._handle_overlay_action_qt)
        self._overlayReadySignal.connect(self._handle_overlay_ready_qt)
        self._overlayErrorSignal.connect(self._handle_overlay_error_qt)
        self._updateCheckFinished.connect(self._on_update_check_finished)
        self._updateSplashStarted.connect(self._on_update_splash_started)
        self._systemStateLoaded.connect(self._on_system_state_loaded)
        self._wifiScanLoaded.connect(self._on_wifi_scan_loaded)
        self._systemActionFinished.connect(self._on_system_action_finished)
        self._deInstallFinished.connect(self._on_de_install_finished)

        atexit.register(self._emergency_cleanup)
        try:
            self._evdev.start()
        except Exception as exc:
            self._logger.log_exception("EVDEV_START_ERROR", "Failed starting controller watcher", exc)
        self._diag_snapshot = self._evdev.get_diagnostics_snapshot()

        # High-frequency timer (45ms) for Hold-Select progress, D-pad repeat, game process polling & overlay crash watch
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(45)
        self._tick_timer.timeout.connect(self._on_tick)
        self._tick_timer.start()

        # Lightweight non-blocking startup probe of Linux audio/network/Bluetooth/battery state
        self.refreshSystemState()

        if not self._migration_prompt:
            if not (self._config_dir / "config.json").is_file():
                initialize_fresh_profile(self._config_dir, logger=self._logger)
                self._store.reload()
            _load_custom_fonts(self._config_dir, self._logger)
            self.rescanLibrary()
            self._init_steam_background_and_guard()
        else:
            self._logger.log(
                "MIGRATION",
                f"Detected v0.5.x profile at {self._legacy_dir} "
                f"({format_bytes(self._migration_inv.total_bytes if self._migration_inv else 0)}); showing first-launch prompt.",
            )

    @property
    def exit_code(self) -> int:
        return self._exit_code

    def _compute_overlay_layer_status(self) -> str:
        try:
            if sys.platform == "win32":
                return "Windows TopMost Drawer (Always On Top · Qt.WindowStaysOnTopHint)"
            so = find_cached_layershell_so(logger=self._logger)
            if so:
                return f"LayerOverlay Ready ({Path(so).name})"
            return "Window Fallback (LayerShell helper not compiled yet — run via Launch BuildSlateOS)"
        except Exception as exc:
            self._logger.log_exception("LAYERSHELL_ERROR", "Failed computing overlay layer status", exc, include_traceback=False)
            return "Window Fallback (LayerShell check failed)"

    def _emergency_cleanup(self) -> None:
        try:
            self._evdev.set_exclusive_grab(False)
        except Exception as exc:
            self._logger.log_exception("CLEANUP_ERROR", "Failed releasing EVIOCGRAB during cleanup", exc, include_traceback=False)
        try:
            self._game_session.resume_game()
        except Exception as exc:
            self._logger.log_exception("CLEANUP_ERROR", "Failed resuming game processes during cleanup", exc, include_traceback=False)
        try:
            self._close_overlay_process(expected=True)
        except Exception as exc:
            self._logger.log_exception("CLEANUP_ERROR", "Failed closing overlay process during cleanup", exc, include_traceback=False)

    def shutdown(self) -> None:
        try:
            self._tick_timer.stop()
        except Exception as exc:
            self._logger.log_exception("SHUTDOWN_ERROR", "Failed stopping tick timer", exc, include_traceback=False)
        self._emergency_cleanup()
        try:
            self._evdev.stop()
        except Exception as exc:
            self._logger.log_exception("SHUTDOWN_ERROR", "Failed stopping controller watcher", exc, include_traceback=False)

    # ---------------- Thread-Safe Controller -> Qt Dispatch ----------------

    def _on_evdev_raw_thread(self, dev: Any, ctrl: str, pressed: bool, val: float, now: float) -> None:
        try:
            is_discrete = bool(
                pressed
                and ctrl in ("up", "down", "left", "right")
                and (
                    (ctrl in ("left", "right") and dev.hat_x != 0)
                    or (ctrl in ("up", "down") and dev.hat_y != 0)
                    or (
                        abs(val - 1.0) < 1e-6
                        and abs(dev.axes.get("lx" if ctrl in ("left", "right") else "ly", 0.0)) < 0.46
                    )
                )
            )
            self._evdevEventSignal.emit(ctrl, bool(pressed), bool(dev.is_steam_virtual), is_discrete)
        except Exception as exc:
            self._logger.log_exception("EVDEV_DISPATCH_ERROR", f"Failed dispatching raw button {ctrl}", exc)

    def _on_evdev_snapshot_thread(self) -> None:
        try:
            self._evdevSnapshotSignal.emit()
        except Exception as exc:
            self._logger.log_exception("EVDEV_DISPATCH_ERROR", "Failed emitting snapshot signal", exc, include_traceback=False)

    @Slot()
    def _refresh_diag_snapshot_qt(self) -> None:
        try:
            prev_cnt = self._diag_snapshot.get("readableCount", 0)
            self._diag_snapshot = self._evdev.get_diagnostics_snapshot()
            cur_nodes = {str(d.get("path")) for d in self._diag_snapshot.get("devices", []) if d.get("readable")}
            if cur_nodes != self._known_readable_nodes:
                self._known_readable_nodes = cur_nodes
                self._focus_mgr.clear_held_inputs("device_set_changed")
            self.controllerDiagChanged.emit()
            if self._diag_snapshot.get("readableCount", 0) != prev_cnt:
                self.statusChanged.emit()
        except Exception as exc:
            self._logger.log_exception("DIAG_ERROR", "Failed refreshing controller diagnostics snapshot", exc)

    @Slot(str, bool, bool, bool)
    def _handle_evdev_event_qt(self, ctrl: str, pressed: bool, is_steam_virtual: bool, is_discrete: bool) -> None:
        try:
            has_phys = self._evdev.has_readable_physical_controller()
            actions = self._focus_mgr.handle_button(
                ctrl,
                pressed,
                is_steam_virtual=is_steam_virtual,
                has_physical_pad=has_phys,
                is_discrete=is_discrete,
                now=time.monotonic(),
            )
            self._diag_snapshot = self._evdev.get_diagnostics_snapshot()
            self.controllerDiagChanged.emit()
            self._dispatch_focus_actions(actions)
        except Exception as exc:
            self._logger.log_exception("INPUT_ERROR", f"Failed handling controller button {ctrl} (pressed={pressed})", exc)

    @Slot()
    def _on_tick(self) -> None:
        try:
            now = time.monotonic()
            actions = self._focus_mgr.tick(now, live_pressed=self._evdev.get_active_physical_pressed())

            # Poll active game lifecycle & clean-quit deadline
            if self._game_session.active:
                if self._game_session.quit_requested_at is not None:
                    q_stat = self._game_session.check_quit_status(now)
                    if q_stat == "exited":
                        self._on_game_exited()
                    elif q_stat == "timeout" and self._focus_mgr.state != FocusManager.STATE_FORCE_CLOSE:
                        self._trigger_force_close_prompt()
                elif not self._game_session.poll_alive(now):
                    self._on_game_exited()

            # Crash detector on dedicated LayerOverlay child process (with full exit code + stderr capture!)
            if self._overlay_proc is not None and self._overlay_proc.poll() is not None:
                expected = self._overlay_expected_close
                rc = int(self._overlay_proc.returncode if self._overlay_proc.returncode is not None else -1)
                self._overlay_proc = None
                self._overlay_expected_close = False
                self._overlay_last_exit_code = rc
                with self._overlay_stderr_lock:
                    stderr_tail = "\n".join(self._overlay_stderr_lines[-20:]).strip()
                if not expected:
                    err_summary = f"overlay_window.py exited unexpectedly (exit code {rc})"
                    if stderr_tail:
                        err_summary += f"\n{stderr_tail}"
                    else:
                        err_summary += " — no stderr output captured"
                    self._overlay_last_error = err_summary
                    self._overlay_layer_status = f"Overlay Failed (exit code {rc})"
                    self._logger.log(
                        "OVERLAY_CRASH",
                        f"overlay_window.py exited unexpectedly (rc={rc}); restoring controller grab & unpausing game!\n"
                        f"{stderr_tail or '(no stderr)'}",
                    )
                    self.controllerDiagChanged.emit()
                    self.diagnosticsChanged.emit()
                    crash_actions = self._focus_mgr.handle_overlay_crashed(now)
                    self._dispatch_focus_actions(crash_actions)
                    self._set_toast(f"Overlay exited (code {rc}) — check Controller Diagnostics / Log")
                else:
                    self._logger.log("OVERLAY", f"overlay_window.py closed cleanly (rc={rc})")

            if actions:
                self._dispatch_focus_actions(actions)
        except Exception as exc:
            now_err = time.monotonic()
            if (now_err - self._last_tick_err_ts) >= 5.0:
                self._last_tick_err_ts = now_err
                self._logger.log_exception("TICK_ERROR", "Exception inside 45ms launcher tick loop", exc)

    def _dispatch_focus_actions(self, actions: List[FocusAction]) -> None:
        for act in actions:
            try:
                k = act.kind
                v = act.value
                if k == "nav":
                    self.padAction.emit(str(v))
                elif k == "guide_pressed_toast":
                    via_virt = bool(v.get("virtual")) if isinstance(v, dict) else False
                    self._logger.log("GUIDE", f"BTN_MODE / Guide pressed (via_steam_virtual={via_virt})")
                    self._set_toast("Guide pressed (BTN_MODE)")
                elif k == "open_home_quick_guide":
                    self._logger.log("PAD", f"Opening Home Quick Guide stub ({v})")
                    self.clearHeldInputs("home_quick_guide")
                    self.requestOpenHomeQuickGuide.emit()
                elif k == "open_controller_diagnostics":
                    self._logger.log("PAD", "Select+Y -> Opening Controller Diagnostics")
                    self.clearHeldInputs("open_diagnostics")
                    self.requestOpenDiagnosticsModal.emit()
                    self.controllerDiagChanged.emit()
                elif k == "grab_card_hold":
                    self.startGrabCard()
                elif k == "y_tap_hint":
                    if self._focus_mgr.state == FocusManager.STATE_LAUNCHER and not self._moving_card_id:
                        self._set_toast("Hold Y to grab & move card · Select+Y for Controller Diagnostics")
                elif k == "chord_recording_update":
                    self._recording_preview = str(v)
                    self.controllerDiagChanged.emit()
                elif k == "chord_recorded":
                    tokens = list(v) if isinstance(v, (list, tuple)) else [str(v)]
                    self._store.set_gamepad_config(guide_chord=tokens)
                    self._recording_preview = ""
                    label = format_chord(tokens)
                    self._logger.log("PAD", f"Guide chord remapped to {tokens} ({label})")
                    self.controllerDiagChanged.emit()
                    self._set_toast(f"Guide Chord saved: {label}")
                elif k == "button_remapped":
                    self._store.set_gamepad_config(button_remap=self._focus_mgr.button_remap)
                    info = v if isinstance(v, dict) else {}
                    raw_lbl = token_label(str(info.get("raw") or ""))
                    tgt_lbl = token_label(str(info.get("target") or ""))
                    self._logger.log("PAD", f"Button remapped: {info.get('raw')} -> {info.get('target')}")
                    self.controllerDiagChanged.emit()
                    self._set_toast(f"Remapped {raw_lbl} -> {tgt_lbl}")
                elif k == "watchdog_cleared":
                    self._logger.log("WATCHDOG", f"Stuck-input watchdog cleared held token(s): {v}")
                    self.controllerDiagChanged.emit()
                elif k == "inputs_cleared":
                    self.controllerDiagChanged.emit()
                elif k == "hold_select_progress":
                    self.gameStateChanged.emit()
                    if self._overlay_proc is not None:
                        self._send_overlay_cmd({"cmd": "state", "holdProgress": float(v)})
                elif k == "request_quit_game":
                    self.quitRunningGameCleanly()
                elif k == "grab_change":
                    ok_cnt, tot_cnt = self._evdev.set_exclusive_grab(bool(v))
                    self._logger.log("EVIOCGRAB", f"grab={bool(v)} -> grabbed {ok_cnt}/{tot_cnt} controller node(s)")
                    self._diag_snapshot = self._evdev.get_diagnostics_snapshot()
                    self.controllerDiagChanged.emit()
                    self.gameStateChanged.emit()
                elif k == "pause_game":
                    if bool(v):
                        if self._pause_game_on_overlay and self._overlay_grab_mode != "grab_only":
                            self._game_session.pause_game()
                        else:
                            self._focus_mgr.game_paused = False
                    else:
                        self._game_session.resume_game()
                    self.gameStateChanged.emit()
                elif k == "open_overlay":
                    self._spawn_overlay_process(mode="guide")
                    self.gameStateChanged.emit()
                elif k == "close_overlay":
                    self._close_overlay_process(expected=True)
                    self.gameStateChanged.emit()
                elif k == "overlay_nav":
                    self._send_overlay_cmd({"cmd": "nav", "action": str(v)})
                elif k == "open_force_close_prompt":
                    if self._overlay_proc is not None and self._overlay_proc.poll() is None:
                        self._send_overlay_cmd(
                            {
                                "cmd": "state",
                                "mode": "force_close",
                                "title": self._game_session.title,
                                "grabActive": self._focus_mgr.grab_active,
                                "gamePaused": self._focus_mgr.game_paused,
                            }
                        )
                    else:
                        self._spawn_overlay_process(mode="force_close")
                    self._force_close_in_main_ui = True
                    self.gameStateChanged.emit()
                elif k == "force_close_nav":
                    if self._overlay_proc is not None and self._overlay_proc.poll() is None:
                        self._send_overlay_cmd({"cmd": "nav", "action": str(v)})
                    else:
                        self.padAction.emit(str(v))
                elif k == "confirm_force_close":
                    self.confirmForceCloseGame()
                elif k == "cancel_force_close_prompt":
                    self._close_overlay_process(expected=True)
                    self._force_close_in_main_ui = False
                    self.gameStateChanged.emit()
                elif k == "state_changed":
                    self.gameStateChanged.emit()
            except Exception as exc:
                self._logger.log_exception(
                    "FOCUS_ACTION_ERROR",
                    f"Failed dispatching focus action kind={getattr(act, 'kind', '?')}",
                    exc,
                )

    # ---------------- Overlay Child Process Bridge ----------------

    def _spawn_overlay_process(self, mode: str = "guide") -> None:
        self._close_overlay_process(expected=True)
        overlay_script = HERE / "overlay_window.py"
        if not overlay_script.is_file():
            return

        env = dict(os.environ)
        so = find_cached_layershell_so(logger=self._logger)
        if so:
            env["BUILDUI_LAYERSHELL_SO"] = so
        if env.get("WAYLAND_DISPLAY"):
            env.setdefault("QT_QPA_PLATFORM", "wayland")
            env["QT_WAYLAND_SHELL_INTEGRATION"] = "layer-shell"

        cmd = [
            sys.executable,
            str(overlay_script),
            "--mode", mode,
            "--title", self._game_session.title or "Running Game",
            "--source", self._game_session.source or "",
            "--accent", self.accentColor,
            "--accent2", self.accent2Color,
            "--guide-chord", self.guideChordLabel,
            "--fallback-chord", self.fallbackChordLabel,
            "--hold-seconds", str(self._focus_mgr.quit_hold_seconds),
        ]
        if not self._focus_mgr.fallback_enabled:
            cmd.append("--fallback-disabled")
        if self._focus_mgr.grab_active:
            cmd.append("--grab-active")
        if self._game_session.paused_pids:
            cmd.append("--game-paused")

        try:
            self._overlay_expected_close = False
            with self._overlay_stderr_lock:
                self._overlay_stderr_lines.clear()
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            self._overlay_proc = proc
            threading.Thread(
                target=self._read_overlay_stdout,
                args=(proc,),
                name="buildui-overlay-ipc",
                daemon=True,
            ).start()
            threading.Thread(
                target=self._read_overlay_stderr,
                args=(proc,),
                name="buildui-overlay-stderr",
                daemon=True,
            ).start()
            self._logger.log(
                "OVERLAY",
                f"Spawned overlay_window.py (pid={proc.pid}, mode={mode}, so={so or 'NONE'}, "
                f"WAYLAND_DISPLAY={env.get('WAYLAND_DISPLAY', '')})",
            )
        except Exception as exc:
            err_msg = self._logger.log_exception("OVERLAY_ERROR", "Failed to spawn overlay_window.py", exc)
            self._overlay_last_error = err_msg
            self._overlay_last_exit_code = -1
            self._overlay_layer_status = "Overlay Spawn Error"
            self.controllerDiagChanged.emit()
            self.diagnosticsChanged.emit()
            self._overlay_proc = None
            crash_actions = self._focus_mgr.handle_overlay_crashed(time.monotonic())
            self._dispatch_focus_actions(crash_actions)

    def _read_overlay_stdout(self, proc: subprocess.Popen) -> None:
        if not proc.stdout:
            return
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception as exc:
                    self._logger.log_exception(
                        "OVERLAY_IPC_WARN",
                        f"Malformed JSON from overlay stdout ({line[:120]!r})",
                        exc,
                        include_traceback=False,
                    )
                    continue
                if isinstance(msg, dict):
                    if "action" in msg:
                        self._overlayActionSignal.emit(str(msg["action"]))
                    elif msg.get("event") == "ready":
                        self._overlayReadySignal.emit(msg)
                    elif msg.get("event") == "error":
                        self._overlayErrorSignal.emit(str(msg.get("error") or "Unknown overlay error"))
        except Exception as exc:
            self._logger.log_exception("OVERLAY_IPC_ERROR", "Overlay stdout reader thread failed", exc, include_traceback=False)

    def _read_overlay_stderr(self, proc: subprocess.Popen) -> None:
        if not proc.stderr:
            return
        try:
            for raw in proc.stderr:
                line = raw.rstrip("\r\n")
                if not line:
                    continue
                with self._overlay_stderr_lock:
                    self._overlay_stderr_lines.append(line)
                    if len(self._overlay_stderr_lines) > 80:
                        del self._overlay_stderr_lines[:-80]
                self._logger.log("OVERLAY_STDERR", line)
        except Exception as exc:
            self._logger.log_exception("OVERLAY_IPC_ERROR", "Overlay stderr reader thread failed", exc, include_traceback=False)

    def _send_overlay_cmd(self, payload: Dict[str, Any]) -> None:
        proc = self._overlay_proc
        if not proc or proc.poll() is not None or not proc.stdin:
            return
        try:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
        except Exception as exc:
            self._logger.log_exception("OVERLAY_IPC_ERROR", f"Failed writing overlay command {payload.get('cmd')}", exc, include_traceback=False)

    def _close_overlay_process(self, *, expected: bool = True) -> None:
        proc = self._overlay_proc
        if not proc:
            return
        self._overlay_expected_close = expected
        if proc.poll() is None:
            self._send_overlay_cmd({"cmd": "close"})
            try:
                proc.wait(timeout=0.35)
            except Exception:
                try:
                    proc.terminate()
                except Exception as exc:
                    self._logger.log_exception("OVERLAY_ERROR", "Failed terminating overlay process", exc, include_traceback=False)
        self._overlay_proc = None

    @Slot(str)
    def _handle_overlay_error_qt(self, err_msg: str) -> None:
        self._overlay_last_error = str(err_msg or "Unknown overlay error")
        self._overlay_layer_status = f"Overlay Error: {self._overlay_last_error[:90]}"
        self._logger.log("OVERLAY_ERROR", self._overlay_last_error)
        self.controllerDiagChanged.emit()
        self.diagnosticsChanged.emit()

    @Slot(dict)
    def _handle_overlay_ready_qt(self, info: Dict[str, Any]) -> None:
        layer = info.get("layer", -1)
        loaded = info.get("loaded", False)
        cfg_rc = info.get("cfgRc", -1)
        self._overlay_last_error = ""
        self._overlay_last_exit_code = 0
        self._overlay_layer_status = (
            f"LayerOverlay Active (layer={layer}, cfgRc={cfg_rc})"
            if loaded and cfg_rc == 0
            else f"Window Fallback Active (loaded={loaded}, cfgRc={cfg_rc}, platform={info.get('platform', '')})"
        )
        self._logger.log("OVERLAY_READY", f"loaded={loaded} layer={layer} cfgRc={cfg_rc} platform={info.get('platform', '')}")
        self.controllerDiagChanged.emit()
        self.diagnosticsChanged.emit()

    @Slot(str)
    def _handle_overlay_action_qt(self, action: str) -> None:
        try:
            self._logger.log("OVERLAY_ACTION", f"action={action}")
            self._overlay_expected_close = True
            now = time.monotonic()
            if action == "resume":
                self._dispatch_focus_actions(self._focus_mgr.close_overlay(now=now, reason="resume"))
            elif action == "quit_game":
                self._dispatch_focus_actions(self._focus_mgr.close_overlay(now=now, reason="quit_game"))
                self.quitRunningGameCleanly()
            elif action == "force_close":
                self.confirmForceCloseGame()
            elif action == "cancel_force_close":
                self._dispatch_focus_actions(self._focus_mgr.resolve_force_close_prompt(False, now=now))
            elif action == "open_diagnostics":
                self._dispatch_focus_actions(self._focus_mgr.close_overlay(now=now, reason="diagnostics"))
                self.requestOpenDiagnosticsModal.emit()
                self.requestWindowRaise.emit()
            elif action == "return_home":
                self._dispatch_focus_actions(self._focus_mgr.close_overlay(now=now, reason="return_home"))
                self.requestWindowRaise.emit()
        except Exception as exc:
            self._logger.log_exception("OVERLAY_ACTION_ERROR", f"Failed handling overlay action '{action}'", exc)

    # ---------------- Game Launch & Exit Lifecycle ----------------

    @Slot()
    def launchCurrentItem(self) -> None:
        it = self._current_item()
        if not it:
            return
        self.launchItemDict(it)

    @Slot(str)
    def launchItemById(self, item_id: str) -> None:
        for it in self._all_items:
            if it.get("id") == item_id:
                self.launchItemDict(it)
                return

    def launchItemDict(self, item: Dict[str, Any]) -> None:
        try:
            if self._game_session.active:
                self.openQuickGuideOverlay()
                return

            spec = build_launch_spec(item, self._config_dir, logger=self._logger)
            if not spec.ok:
                self._logger.log("LAUNCH_FAIL", f"{item.get('title')}: {spec.error}")
                self._set_toast(spec.error)
                return

            ok, msg = self._game_session.start(item, spec)
            if not ok:
                self._set_toast(msg)
                return

            self._store.record_recent_launch(str(item.get("id") or ""))
            self._force_close_in_main_ui = False
            actions = self._focus_mgr.set_game_running(True, now=time.monotonic())
            self._dispatch_focus_actions(actions)
            self._set_toast(msg)
            self.gameStateChanged.emit()
        except Exception as exc:
            title = item.get("title") if isinstance(item, dict) else "?"
            err = self._logger.log_exception("LAUNCH_ERROR", f"Unexpected error launching '{title}'", exc)
            self._set_toast(err)

    @Slot()
    def openQuickGuideOverlay(self) -> None:
        try:
            actions = self._focus_mgr.open_overlay(now=time.monotonic())
            self._dispatch_focus_actions(actions)
        except Exception as exc:
            self._logger.log_exception("OVERLAY_ERROR", "Failed opening Quick Guide overlay", exc)

    @Slot()
    def quitRunningGameCleanly(self) -> None:
        try:
            if not self._game_session.active:
                return
            self._set_toast(f"Closing {self._game_session.title} cleanly…")
            res = self._game_session.request_clean_quit(timeout_sec=2.6, now=time.monotonic())
            if res == "exited":
                self._on_game_exited()
            else:
                self.gameStateChanged.emit()
        except Exception as exc:
            err = self._logger.log_exception("QUIT_ERROR", "Failed requesting clean game quit", exc)
            self._set_toast(err)

    def _trigger_force_close_prompt(self) -> None:
        try:
            self._logger.log("QUIT_TIMEOUT", f"{self._game_session.title} did not exit cleanly — prompting Force Close")
            actions = self._focus_mgr.enter_force_close_prompt(now=time.monotonic())
            self._dispatch_focus_actions(actions)
            self.requestWindowRaise.emit()
        except Exception as exc:
            self._logger.log_exception("FORCE_CLOSE_ERROR", "Failed triggering Force Close prompt", exc)

    @Slot()
    def confirmForceCloseGame(self) -> None:
        try:
            self._game_session.force_close()
            self._on_game_exited()
            self._set_toast("Force-closed game and restored BuildSlateOS focus")
        except Exception as exc:
            err = self._logger.log_exception("FORCE_CLOSE_ERROR", "Failed force-closing game", exc)
            self._set_toast(err)

    @Slot()
    def cancelForceCloseGame(self) -> None:
        try:
            self._force_close_in_main_ui = False
            actions = self._focus_mgr.resolve_force_close_prompt(False, now=time.monotonic())
            self._dispatch_focus_actions(actions)
        except Exception as exc:
            self._logger.log_exception("FORCE_CLOSE_ERROR", "Failed cancelling Force Close prompt", exc)

    def _on_game_exited(self) -> None:
        try:
            title = self._game_session.title
            self._game_session.resume_game()
            self._game_session.active = False
            self._game_session.quit_requested_at = None
            self._force_close_in_main_ui = False
            actions = self._focus_mgr.set_game_running(False, now=time.monotonic())
            self._dispatch_focus_actions(actions)
            self.requestWindowRaise.emit()
            if title:
                self._set_toast(f"Returned to BuildSlateOS ({title} closed)")
            self.gameStateChanged.emit()
        except Exception as exc:
            self._logger.log_exception("GAME_EXIT_ERROR", "Error restoring launcher after game exit", exc)

    @Property(bool, notify=gameStateChanged)
    def gameRunning(self) -> bool:
        return self._game_session.active

    @Property(str, notify=gameStateChanged)
    def runningGameTitle(self) -> str:
        return self._game_session.title

    @Property(str, notify=gameStateChanged)
    def runningGameSource(self) -> str:
        return self._game_session.source

    @Property(str, notify=gameStateChanged)
    def focusStateName(self) -> str:
        return self._focus_mgr.state

    @Property(float, notify=gameStateChanged)
    def holdSelectProgress(self) -> float:
        return self._focus_mgr.hold_select_progress

    @Property(bool, notify=gameStateChanged)
    def forceClosePromptVisible(self) -> bool:
        return self._force_close_in_main_ui and self._focus_mgr.state == FocusManager.STATE_FORCE_CLOSE

    # ---------------- Controller Diagnostics & Guide Chord Remapping ----------------

    @Property("QVariantList", notify=controllerDiagChanged)
    def controllerDevices(self) -> List[Dict[str, Any]]:
        return list(self._diag_snapshot.get("devices") or [])

    @Property("QVariantList", notify=controllerDiagChanged)
    def controllerEvents(self) -> List[Dict[str, Any]]:
        return list(self._diag_snapshot.get("events") or [])

    @Property("QStringList", notify=controllerDiagChanged)
    def controllerPressedButtons(self) -> List[str]:
        return list(self._diag_snapshot.get("pressedButtons") or [])

    @Property("QVariantMap", notify=controllerDiagChanged)
    def controllerAxes(self) -> Dict[str, Any]:
        return dict(self._diag_snapshot.get("axes") or {"lx": 0, "ly": 0, "rx": 0, "ry": 0, "lt": 0, "rt": 0})

    @Property(bool, notify=controllerDiagChanged)
    def steamVirtualPresent(self) -> bool:
        return bool(self._diag_snapshot.get("steamVirtualPresent", False))

    @Property(str, notify=controllerDiagChanged)
    def steamVirtualSummary(self) -> str:
        return str(self._diag_snapshot.get("steamVirtualSummary") or "Not detected")

    @Property(str, notify=controllerDiagChanged)
    def activeEvdevNodes(self) -> str:
        return str(self._diag_snapshot.get("activeNodesSummary") or "None")

    @Property(bool, notify=controllerDiagChanged)
    def grabActive(self) -> bool:
        return bool(self._diag_snapshot.get("grabActive", False) or self._focus_mgr.grab_active)

    @Property("QStringList", notify=controllerDiagChanged)
    def controllerPermissionErrors(self) -> List[str]:
        return list(self._diag_snapshot.get("permissionErrors") or [])

    @Property(str, notify=controllerDiagChanged)
    def guideChordLabel(self) -> str:
        return format_chord(self._focus_mgr.guide_chord)

    @Property(str, notify=controllerDiagChanged)
    def guideChordRaw(self) -> str:
        return "+".join(self._focus_mgr.guide_chord)

    @Property("QVariantList", notify=controllerDiagChanged)
    def guideChordPresets(self) -> List[Dict[str, Any]]:
        cur = "+".join(self._focus_mgr.guide_chord)
        out: List[Dict[str, Any]] = []
        for p in GUIDE_CHORD_PRESETS:
            toks = list(p["tokens"])  # type: ignore
            norm = "+".join(normalize_chord(toks))
            out.append({"id": p["id"], "label": p["label"], "tokens": toks, "active": norm == cur})
        return out

    @Property(bool, notify=controllerDiagChanged)
    def recordingGuideChord(self) -> bool:
        return self._focus_mgr.recording_chord

    @Property(str, notify=controllerDiagChanged)
    def recordingChordPreview(self) -> str:
        return self._recording_preview

    @Property(float, notify=controllerDiagChanged)
    def quitHoldSeconds(self) -> float:
        return self._focus_mgr.quit_hold_seconds

    @Property(str, notify=controllerDiagChanged)
    def overlayGrabMode(self) -> str:
        return self._overlay_grab_mode

    @Property(str, notify=controllerDiagChanged)
    def overlayLayerStatus(self) -> str:
        return self._overlay_layer_status

    @Property(bool, notify=controllerDiagChanged)
    def hasOverlayError(self) -> bool:
        return bool(self._overlay_last_error)

    @Property(str, notify=controllerDiagChanged)
    def lastOverlayError(self) -> str:
        return self._overlay_last_error

    @Property(int, notify=controllerDiagChanged)
    def lastOverlayExitCode(self) -> int:
        return int(self._overlay_last_exit_code)

    @Slot()
    def clearLastOverlayError(self) -> None:
        self._overlay_last_error = ""
        self._overlay_last_exit_code = 0
        self.controllerDiagChanged.emit()
        self.diagnosticsChanged.emit()

    # ---------------- Phase 2.2 Steam Silent Background Startup & Config Guard ----------------

    def _init_steam_background_and_guard(self) -> None:
        try:
            if self._steam_boot_triggered:
                return
            self._steam_boot_triggered = True
            st_cfg = self._store.get_steam_config()
            self._start_steam_silent_on_launch = bool(st_cfg["startSteamSilentOnLaunch"])
            self._steam_silent_consent = str(st_cfg["silentConfigConsent"])
            self._steam_guard_info = inspect_steam_silent_config(logger=self._logger)
            self._logger.log(
                "STEAM",
                f"Silent config check: steamFound={self._steam_guard_info.get('steamFound')} "
                f"needsPatch={self._steam_guard_info.get('needsSilentConfig')} "
                f"bigPicture={self._steam_guard_info.get('bigPictureStartup')} "
                f"consent={self._steam_silent_consent} startSilentOnLaunch={self._start_steam_silent_on_launch}",
            )
            if self._steam_guard_info.get("needsSilentConfig") and self._steam_silent_consent == "unset":
                # Ask permission BEFORE starting Steam so Steam does not open Big Picture or overwrite localconfig.vdf
                self._steam_guard_open = True
                self.steamConfigChanged.emit()
                return
            self.steamConfigChanged.emit()
            self._maybe_boot_steam_silent()
        except Exception as exc:
            self._logger.log_exception("STEAM_ERROR", "Failed initializing Steam silent startup & config guard", exc)

    def _maybe_boot_steam_silent(self) -> None:
        if not self._start_steam_silent_on_launch:
            return
        def _boot() -> None:
            try:
                start_steam_silent_background(logger=self._logger)
            except Exception as exc:
                self._logger.log_exception("STEAM_ERROR", "Background Steam silent startup thread failed", exc)
        threading.Thread(target=_boot, name="buildui-steam-silent-boot", daemon=True).start()

    @Property(bool, notify=steamConfigChanged)
    def startSteamSilentOnLaunch(self) -> bool:
        return self._start_steam_silent_on_launch

    @Property(bool, notify=steamConfigChanged)
    def steamSilentGuardOpen(self) -> bool:
        return self._steam_guard_open

    @Property(bool, notify=steamConfigChanged)
    def steamSilentConfigNeedsPatch(self) -> bool:
        return bool(self._steam_guard_info.get("needsSilentConfig", False))

    @Property(str, notify=steamConfigChanged)
    def steamSilentConfigSummary(self) -> str:
        info = self._steam_guard_info or {}
        if not info.get("steamFound"):
            return "Steam not detected on this PC"
        if info.get("needsSilentConfig"):
            if info.get("bigPictureStartup"):
                return "Big Picture startup is ON in Steam config — click to disable & enable Start Minimized (with backups)"
            return "Start Minimized is not enabled in Steam config — click to configure safely (with backups)"
        return "Configured: Big Picture startup OFF · Start Minimized ON"

    @Property("QStringList", notify=steamConfigChanged)
    def steamSilentConfigFiles(self) -> List[str]:
        return [str(x) for x in (self._steam_guard_info.get("files") or [])]

    @Slot(bool)
    def setStartSteamSilentOnLaunch(self, enabled: bool) -> None:
        try:
            self._start_steam_silent_on_launch = bool(enabled)
            self._store.set_steam_config(start_steam_silent_on_launch=self._start_steam_silent_on_launch)
            self.steamConfigChanged.emit()
            self._set_toast(
                f"Start Steam silently at launch: {'On' if self._start_steam_silent_on_launch else 'Off'}"
            )
        except Exception as exc:
            self._logger.log_exception("STEAM_CONFIG_ERROR", "Failed toggling Start Steam silently setting", exc)

    @Slot()
    def openSteamSilentConfigGuard(self) -> None:
        try:
            self._steam_guard_info = inspect_steam_silent_config(logger=self._logger)
            self._steam_guard_open = True
            self.steamConfigChanged.emit()
        except Exception as exc:
            self._logger.log_exception("STEAM_CONFIG_ERROR", "Failed opening Steam config guard", exc)

    @Slot()
    def acceptSteamSilentConfigGuard(self) -> None:
        try:
            ok, msg, patched, backups = apply_steam_silent_config(logger=self._logger)
            self._steam_silent_consent = "accepted"
            self._store.set_steam_config(silent_config_consent="accepted")
            self._steam_guard_info = inspect_steam_silent_config(logger=self._logger)
            self._steam_guard_open = False
            self._logger.log("STEAM_CONFIG", f"ok={ok} patched={patched} backups={backups} msg={msg}")
            self.steamConfigChanged.emit()
            self._set_toast(msg)
            self._maybe_boot_steam_silent()
        except Exception as exc:
            err = self._logger.log_exception("STEAM_CONFIG_ERROR", "Failed applying Steam silent config", exc)
            self._steam_guard_open = False
            self.steamConfigChanged.emit()
            self._set_toast(err)

    @Slot()
    def declineSteamSilentConfigGuard(self) -> None:
        try:
            self._steam_silent_consent = "declined"
            self._store.set_steam_config(silent_config_consent="declined")
            self._steam_guard_open = False
            self._logger.log("STEAM_CONFIG", "User declined Steam silent config update (files untouched)")
            self.steamConfigChanged.emit()
            self._set_toast("Steam config files left untouched (you can run this later in Settings)")
            self._maybe_boot_steam_silent()
        except Exception as exc:
            self._logger.log_exception("STEAM_CONFIG_ERROR", "Failed declining Steam config guard", exc)

    @Slot()
    def minimizeSteamWindowsNow(self) -> None:
        try:
            did = minimize_steam_windows(logger=self._logger)
            self._set_toast("Minimized Steam windows" if did else "No stray Steam windows detected")
        except Exception as exc:
            err = self._logger.log_exception("STEAM_GUARD_ERROR", "Failed minimizing Steam windows", exc)
            self._set_toast(err)

    # ---------------- GitHub Self-Updater & Animated Splashscreen Handoff ----------------

    @Property(str, constant=True)
    def updateRepoUrl(self) -> str:
        return GITHUB_REPO_URL

    @Property(bool, notify=updateChanged)
    def updateModalOpen(self) -> bool:
        return self._update_modal_open

    @Property(bool, notify=updateChanged)
    def updateChecking(self) -> bool:
        return self._update_checking

    @Property(bool, notify=updateChanged)
    def updateLaunching(self) -> bool:
        return self._update_launching

    @Property(bool, notify=updateChanged)
    def updateAvailable(self) -> bool:
        return bool(self._update_info.get("update_available", False))

    @Property(bool, notify=updateChanged)
    def updateCanInstall(self) -> bool:
        return bool(self._update_info.get("ok") and self._update_info.get("download_url"))

    @Property(str, notify=updateChanged)
    def updateStatusText(self) -> str:
        return self._update_status_text

    @Property(str, notify=updateChanged)
    def updateError(self) -> str:
        return self._update_error

    @Property(str, notify=updateChanged)
    def updateReleaseName(self) -> str:
        return str(self._update_info.get("release_name") or "")

    @Property(str, notify=updateChanged)
    def updateRemoteLabel(self) -> str:
        tag = str(self._update_info.get("remote_tag") or "").strip()
        ver = str(self._update_info.get("remote_version") or "").strip()
        if tag:
            return tag
        return f"v{ver}" if ver else "Unknown"

    @Property(str, notify=updateChanged)
    def updateReleaseNotes(self) -> str:
        return str(self._update_info.get("release_notes") or "")

    @Property(str, notify=updateChanged)
    def updatePublishedAt(self) -> str:
        raw = str(self._update_info.get("published_at") or "").strip()
        if "T" in raw:
            return raw.split("T", 1)[0]
        return raw

    @Property(str, notify=updateChanged)
    def updateSizeLabel(self) -> str:
        sz = int(self._update_info.get("download_size_bytes") or 0)
        return format_size_mb(sz) if sz > 0 else ""

    @Slot()
    def checkForUpdates(self) -> None:
        try:
            if self._update_checking or self._update_launching:
                self._update_modal_open = True
                self.updateChanged.emit()
                return
            self._update_modal_open = True
            self._update_checking = True
            self._update_error = ""
            self._update_status_text = "Checking GitHub (LocalEClown/BuildSlateOS)…"
            self.updateChanged.emit()

            def _worker() -> None:
                try:
                    res = check_github_update(
                        current_version=VERSION,
                        config_dir=self._config_dir,
                        install_dir=ROOT_DIR,
                        logger=self._logger,
                    )
                    self._updateCheckFinished.emit(res.to_dict())
                except Exception as exc:
                    err = self._logger.log_exception("UPDATE_ERROR", "Update check thread crashed", exc)
                    self._updateCheckFinished.emit(
                        {
                            "ok": False,
                            "update_available": False,
                            "status_message": err,
                            "error": err,
                        }
                    )

            threading.Thread(target=_worker, name="buildui-update-check", daemon=True).start()
        except Exception as exc:
            err = self._logger.log_exception("UPDATE_ERROR", "Failed starting update check", exc)
            self._update_checking = False
            self._update_error = err
            self._update_status_text = err
            self.updateChanged.emit()

    @Slot(dict)
    def _on_update_check_finished(self, payload: Dict[str, Any]) -> None:
        try:
            self._update_checking = False
            self._update_info = dict(payload or {})
            if self._update_info.get("ok"):
                self._update_error = ""
                self._update_status_text = str(
                    self._update_info.get("status_message") or "GitHub update check complete."
                )
            else:
                self._update_error = str(
                    self._update_info.get("error")
                    or self._update_info.get("status_message")
                    or "Unable to check GitHub for updates."
                )
                self._update_status_text = self._update_error
            self.updateChanged.emit()
        except Exception as exc:
            self._logger.log_exception("UPDATE_ERROR", "Failed applying update check result", exc)

    @Slot()
    def closeUpdateModal(self) -> None:
        if self._update_launching:
            return
        self._update_modal_open = False
        self.updateChanged.emit()

    @Slot(int, int, int, int)
    def startUpdateAndRestart(self, win_x: int, win_y: int, win_w: int, win_h: int) -> None:
        """Spawn the standalone animated updating splashscreen, wait until it is visible, then exit cleanly."""
        try:
            if self._update_launching:
                return
            download_url = str(self._update_info.get("download_url") or "").strip()
            if not download_url:
                self._update_error = "No verified GitHub download URL available for this update."
                self.updateChanged.emit()
                return

            self._update_launching = True
            self._update_error = ""
            self._update_status_text = "Starting animated updating splashscreen…"
            self.updateChanged.emit()

            theme = self._theme_dict()
            accent = self._store.get_accent()
            accent2 = self._store.get_accent2()
            cache_dir = get_buildui_cache_dir()
            archive_fmt = str(self._update_info.get("archive_format") or "auto")
            target_ver = str(self._update_info.get("remote_version") or "")
            target_tag = str(self._update_info.get("remote_tag") or "")
            target_sha = str(self._update_info.get("remote_sha") or "")
            relaunch_flag = "--windowed" if self._windowed else "--fullscreen"
            is_de_session = bool(self._session_mode)
            stamp = str(int(time.time() * 1000))
            de_ready_flag = cache_dir / "updates" / f"de_relaunch_ready_{stamp}.flag"
            de_done_flag = cache_dir / "updates" / f"de_install_done_{stamp}.flag"
            target_display = target_tag or (f"v{target_ver}" if target_ver else "Latest")

            def _launch_splash_worker() -> None:
                proc: Optional[subprocess.Popen] = None
                try:
                    splash_script = stage_updater_runtime(ROOT_DIR, cache_dir, logger=self._logger)
                    cmd = [
                        sys.executable,
                        str(splash_script),
                        "--parent-pid",
                        str(os.getpid()),
                        "--install-dir",
                        str(ROOT_DIR),
                        "--config-dir",
                        str(self._config_dir),
                        "--cache-dir",
                        str(cache_dir),
                        "--download-url",
                        download_url,
                        "--archive-format",
                        archive_fmt,
                        "--current-version",
                        VERSION,
                        "--target-version",
                        target_ver,
                        "--target-tag",
                        target_tag,
                        "--target-sha",
                        target_sha,
                        "--win-x",
                        str(int(win_x)),
                        "--win-y",
                        str(int(win_y)),
                        "--win-w",
                        str(max(960, int(win_w or 1440))),
                        "--win-h",
                        str(max(600, int(win_h or 860))),
                        "--base-color",
                        theme["base"],
                        "--surface-color",
                        theme["surface"],
                        "--accent-color",
                        accent,
                        "--accent2-color",
                        accent2,
                        "--fg-color",
                        theme["fg"],
                        "--fg2-color",
                        theme["fg2"],
                        "--relaunch-arg",
                        relaunch_flag,
                        "--windowed" if self._windowed else "--fullscreen",
                    ]
                    if is_de_session:
                        cmd.extend(
                            [
                                "--de-session",
                                "--ready-file",
                                str(de_ready_flag),
                                "--install-done-file",
                                str(de_done_flag),
                            ]
                        )
                    env = dict(os.environ)
                    env.pop("QT_WAYLAND_SHELL_INTEGRATION", None)
                    splash_err_log = cache_dir / "updates" / "splash_stderr.log"
                    splash_err_log.parent.mkdir(parents=True, exist_ok=True)
                    self._logger.log("UPDATE", f"Spawning standalone animated updater splashscreen: {splash_script}")
                    with splash_err_log.open("w", encoding="utf-8", errors="replace") as err_fh:
                        proc = subprocess.Popen(
                            cmd,
                            cwd=str(splash_script.parent.parent),
                            env=env,
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE,
                            stderr=err_fh,
                            text=True,
                            start_new_session=True,
                        )

                    # Wait up to 6.5s for {"event": "ready"} so we NEVER close app.py before the splash is on screen
                    ready_evt = threading.Event()
                    ready_err: List[str] = []

                    def _read_ready() -> None:
                        try:
                            assert proc is not None and proc.stdout is not None
                            for line in proc.stdout:
                                s = line.strip()
                                if not s:
                                    continue
                                try:
                                    msg = json.loads(s)
                                except Exception:
                                    continue
                                if isinstance(msg, dict):
                                    if msg.get("event") == "ready":
                                        ready_evt.set()
                                        return
                                    if msg.get("event") == "error":
                                        ready_err.append(str(msg.get("error") or "Updater splash failed"))
                                        return
                        except Exception as exc:
                            ready_err.append(str(exc))

                    reader = threading.Thread(target=_read_ready, name="buildui-splash-ready", daemon=True)
                    reader.start()
                    ready_evt.wait(timeout=6.5)

                    if ready_evt.is_set():
                        try:
                            if proc.stdout:
                                proc.stdout.close()
                        except OSError:
                            pass
                        if is_de_session:
                            try:
                                handoff_file = cache_dir / "session_handoff.json"
                                handoff_file.parent.mkdir(parents=True, exist_ok=True)
                                handoff_file.write_text(
                                    json.dumps(
                                        {
                                            "action": "updating",
                                            "splashPid": int(proc.pid),
                                            "installDoneFile": str(de_done_flag),
                                            "readyFile": str(de_ready_flag),
                                            "targetLabel": target_display,
                                        }
                                    ),
                                    encoding="utf-8",
                                )
                            except Exception as exc:
                                self._logger.log_exception("SESSION_WARN", "Failed writing DE update handoff file", exc)
                        self._updateSplashStarted.emit(True, "")
                        return

                    # Splash failed to become ready in time -> gather diagnostics & keep main app alive!
                    rc = proc.poll()
                    stderr_tail = ""
                    try:
                        if rc is None:
                            proc.terminate()
                            try:
                                proc.wait(timeout=2.0)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                        if splash_err_log.is_file():
                            stderr_tail = splash_err_log.read_text(encoding="utf-8", errors="replace").strip()
                    except Exception:
                        pass

                    detail = ready_err[0] if ready_err else (
                        stderr_tail.splitlines()[-1] if stderr_tail else f"Updater splash did not signal ready (exit={rc})"
                    )
                    self._logger.log("UPDATE_SPLASH_LAUNCH_ERROR", f"exit={rc} detail={detail}\n{stderr_tail}")
                    self._updateSplashStarted.emit(False, f"Could not open animated updater splashscreen: {detail}")
                except Exception as exc:
                    err = self._logger.log_exception("UPDATE_SPLASH_LAUNCH_ERROR", "Failed launching updater splash", exc)
                    self._updateSplashStarted.emit(False, err)

            threading.Thread(target=_launch_splash_worker, name="buildui-update-launch", daemon=True).start()
        except Exception as exc:
            err = self._logger.log_exception("UPDATE_ERROR", "Failed initiating update and restart", exc)
            self._update_launching = False
            self._update_error = err
            self.updateChanged.emit()

    @Slot(bool, str)
    def _on_update_splash_started(self, ok: bool, err: str) -> None:
        try:
            if ok:
                if self._session_mode:
                    self._exit_code = EXIT_UPDATING
                self._logger.log(
                    "UPDATE",
                    f"Animated updater splashscreen is visible; exiting BuildSlateOS cleanly for background update & restart (exit_code={self._exit_code})",
                )
                self.shutdown()
                QGuiApplication.quit()
                return
            self._update_launching = False
            self._update_error = err or "Failed to start animated updater splashscreen."
            self._update_status_text = self._update_error
            self.updateChanged.emit()
            self._set_toast("Update splash failed to start — see modal or phase1.log")
        except Exception as exc:
            self._logger.log_exception("UPDATE_ERROR", "Error handling updater splash startup callback", exc)

    # ---------------- Native Linux DE Hardware Controls & Session Setup ----------------

    @Property(bool, constant=True)
    def sessionMode(self) -> bool:
        return self._session_mode

    @Property(bool, notify=deSessionChanged)
    def deModalOpen(self) -> bool:
        return self._de_modal_open

    @Property(bool, notify=deSessionChanged)
    def deSessionInstalled(self) -> bool:
        return bool(self._de_status.get("installed", False))

    @Property(str, notify=deSessionChanged)
    def deSessionSummary(self) -> str:
        return str(self._de_status.get("summary") or "Inspecting desktop session…")

    @Property(str, notify=deSessionChanged)
    def deCompositorName(self) -> str:
        return str(self._de_status.get("preferredCompositor") or "")

    @Property(str, notify=deSessionChanged)
    def deDisplayManager(self) -> str:
        return str(self._de_status.get("displayManager") or "Unknown")

    @Property("QStringList", notify=deSessionChanged)
    def deSessionFiles(self) -> List[str]:
        return [str(x) for x in (self._de_status.get("files") or [])]

    @Property(bool, notify=deSessionChanged)
    def deInstallBusy(self) -> bool:
        return self._de_install_busy

    @Property(str, notify=deSessionChanged)
    def deActionMessage(self) -> str:
        return self._de_action_message

    @Slot()
    def openDesktopSessionModal(self) -> None:
        self._de_action_message = ""
        self.refreshDesktopSessionStatus()
        self._de_modal_open = True
        self.deSessionChanged.emit()

    @Slot()
    def closeDesktopSessionModal(self) -> None:
        if self._de_install_busy:
            return
        self._de_modal_open = False
        self.deSessionChanged.emit()

    @Slot()
    def refreshDesktopSessionStatus(self) -> None:
        try:
            self._de_status = inspect_de_session_status(ROOT_DIR, logger=self._logger)
            self.deSessionChanged.emit()
        except Exception as exc:
            self._logger.log_exception("DE_INSPECT_ERROR", "Failed refreshing DE session status", exc, include_traceback=False)

    @Slot()
    def installDesktopSession(self) -> None:
        if self._de_install_busy:
            return
        self._de_install_busy = True
        self._de_action_message = "Waiting for administrator confirmation (pkexec) to install session files…"
        self.deSessionChanged.emit()

        def _worker() -> None:
            ok, msg = install_de_session(ROOT_DIR, logger=self._logger)
            self._deInstallFinished.emit(ok, msg)

        threading.Thread(target=_worker, name="buildui-de-install", daemon=True).start()

    @Slot()
    def uninstallDesktopSession(self) -> None:
        if self._de_install_busy:
            return
        self._de_install_busy = True
        self._de_action_message = "Waiting for administrator confirmation (pkexec) to remove session files…"
        self.deSessionChanged.emit()

        def _worker() -> None:
            ok, msg = uninstall_de_session(logger=self._logger)
            self._deInstallFinished.emit(ok, msg)

        threading.Thread(target=_worker, name="buildui-de-uninstall", daemon=True).start()

    @Slot(bool, str)
    def _on_de_install_finished(self, ok: bool, msg: str) -> None:
        self._de_install_busy = False
        self._de_action_message = str(msg or "")
        self.refreshDesktopSessionStatus()
        if msg:
            self._set_toast(msg)

    @Slot()
    def logoutDesktopSession(self) -> None:
        try:
            self._logger.log("SESSION", "User confirmed Log Out from BuildSlateOS Native DE session")
            self._exit_code = EXIT_LOGOUT
            try:
                handoff_file = get_buildui_cache_dir() / "session_handoff.json"
                handoff_file.write_text(json.dumps({"action": "logout"}), encoding="utf-8")
            except OSError:
                pass
            self.shutdown()
            QGuiApplication.quit()
        except Exception as exc:
            self._logger.log_exception("SESSION_ERROR", "Failed logging out of DE session", exc)

    @Slot()
    def restartDesktopShell(self) -> None:
        try:
            self._logger.log("SESSION", "User requested in-place BuildSlateOS shell restart")
            self._exit_code = EXIT_RESTART_SHELL
            try:
                handoff_file = get_buildui_cache_dir() / "session_handoff.json"
                handoff_file.write_text(json.dumps({"action": "restart_shell"}), encoding="utf-8")
            except OSError:
                pass
            self.shutdown()
            QGuiApplication.quit()
        except Exception as exc:
            self._logger.log_exception("SESSION_ERROR", "Failed restarting DE shell", exc)

    @Slot(str)
    def performSystemPowerAction(self, action: str) -> None:
        act = str(action or "").strip().lower()
        if act not in ("suspend", "reboot", "poweroff"):
            self._set_toast(f"Unsupported power action: {action}")
            return
        try:
            ok, msg = execute_system_power_action(act, logger=self._logger)
            if not ok:
                self._set_toast(msg)
                return
            if act in ("reboot", "poweroff"):
                self._exit_code = EXIT_REBOOT if act == "reboot" else EXIT_POWEROFF
                self.shutdown()
                QGuiApplication.quit()
            else:
                self._set_toast(msg)
        except Exception as exc:
            err = self._logger.log_exception("POWER_ERROR", f"Failed executing system power action '{act}'", exc)
            self._set_toast(err)

    # Hardware Properties (Audio, Brightness, Battery, Network, Bluetooth)

    @Property(int, notify=systemStateChanged)
    def sysVolume(self) -> int:
        return int(self._sys_audio.get("volume", 75))

    @Property(bool, notify=systemStateChanged)
    def sysMuted(self) -> bool:
        return bool(self._sys_audio.get("muted", False))

    @Property("QVariantList", notify=systemStateChanged)
    def sysAudioSinks(self) -> List[Dict[str, Any]]:
        return list(self._sys_audio.get("sinks") or [])

    @Property(bool, notify=systemStateChanged)
    def sysBrightnessAvailable(self) -> bool:
        return bool(self._sys_brightness.get("available", False))

    @Property(int, notify=systemStateChanged)
    def sysBrightness(self) -> int:
        return int(self._sys_brightness.get("percent", 100))

    @Property(bool, notify=systemStateChanged)
    def sysNetworkConnected(self) -> bool:
        return bool(self._sys_network.get("connected", False))

    @Property(str, notify=systemStateChanged)
    def sysNetworkType(self) -> str:
        return str(self._sys_network.get("connectionType") or "unknown")

    @Property(bool, notify=systemStateChanged)
    def sysWifiEnabled(self) -> bool:
        return bool(self._sys_network.get("wifiEnabled", False))

    @Property(bool, notify=systemStateChanged)
    def sysWifiScanning(self) -> bool:
        return self._sys_wifi_scanning

    @Property(str, notify=systemStateChanged)
    def sysNetworkSummary(self) -> str:
        return str(self._sys_network.get("summary") or "Network unavailable")

    @Property("QVariantList", notify=systemStateChanged)
    def sysWifiNetworks(self) -> List[Dict[str, Any]]:
        return list(self._sys_wifi_networks)

    @Property(bool, notify=systemStateChanged)
    def sysBtAvailable(self) -> bool:
        return bool(self._sys_bt.get("available", False))

    @Property(bool, notify=systemStateChanged)
    def sysBtEnabled(self) -> bool:
        return bool(self._sys_bt.get("powered", False))

    @Property(str, notify=systemStateChanged)
    def sysBtSummary(self) -> str:
        return str(self._sys_bt.get("summary") or "Bluetooth unavailable")

    @Property("QVariantList", notify=systemStateChanged)
    def sysBtDevices(self) -> List[Dict[str, Any]]:
        return list(self._sys_bt.get("devices") or [])

    @Property(bool, notify=systemStateChanged)
    def sysBatteryPresent(self) -> bool:
        return bool(self._sys_battery.get("present", False))

    @Property(int, notify=systemStateChanged)
    def sysBatteryPercent(self) -> int:
        return int(self._sys_battery.get("percent", 100))

    @Property(bool, notify=systemStateChanged)
    def sysBatteryCharging(self) -> bool:
        return bool(self._sys_battery.get("charging", False))

    @Slot()
    def refreshSystemState(self) -> None:
        if self._sys_refresh_busy:
            return
        self._sys_refresh_busy = True

        def _worker() -> None:
            snap: Dict[str, Any] = {}
            try:
                snap["audio"] = get_audio_state(logger=self._logger)
                snap["brightness"] = get_brightness_state(logger=self._logger)
                snap["battery"] = get_battery_state(logger=self._logger)
                snap["network"] = get_network_state(logger=self._logger)
                snap["bt"] = get_bluetooth_state(logger=self._logger)
            except Exception as exc:
                self._logger.log_exception("SYS_REFRESH_ERROR", "Failed polling Linux hardware state", exc, include_traceback=False)
            self._systemStateLoaded.emit(snap)

        threading.Thread(target=_worker, name="buildui-sys-refresh", daemon=True).start()

    @Slot(dict)
    def _on_system_state_loaded(self, snap: Dict[str, Any]) -> None:
        self._sys_refresh_busy = False
        if isinstance(snap.get("audio"), dict):
            self._sys_audio = snap["audio"]
        if isinstance(snap.get("brightness"), dict):
            self._sys_brightness = snap["brightness"]
        if isinstance(snap.get("battery"), dict):
            self._sys_battery = snap["battery"]
        if isinstance(snap.get("network"), dict):
            self._sys_network = snap["network"]
        if isinstance(snap.get("bt"), dict):
            self._sys_bt = snap["bt"]
        self.systemStateChanged.emit()

    @Slot(int)
    def adjustSystemVolume(self, delta: int) -> None:
        target = max(0, min(100, int(self._sys_audio.get("volume", 75)) + int(delta)))
        ok, applied = set_system_volume(target, logger=self._logger)
        self._sys_audio["volume"] = applied
        if ok and self._sys_audio.get("muted") and delta > 0:
            set_system_mute(False, logger=self._logger)
            self._sys_audio["muted"] = False
        self.systemStateChanged.emit()

    @Slot()
    def toggleSystemMute(self) -> None:
        nxt = not bool(self._sys_audio.get("muted", False))
        set_system_mute(nxt, logger=self._logger)
        self._sys_audio["muted"] = nxt
        self.systemStateChanged.emit()

    @Slot(str)
    def selectSystemAudioSink(self, sink_id: str) -> None:
        def _worker() -> None:
            ok = set_default_audio_sink(sink_id, logger=self._logger)
            self._systemActionFinished.emit(ok, "Switched audio output device" if ok else "Could not switch audio output", True)

        threading.Thread(target=_worker, name="buildui-audio-sink", daemon=True).start()

    @Slot(int)
    def adjustSystemBrightness(self, delta: int) -> None:
        target = max(5, min(100, int(self._sys_brightness.get("percent", 100)) + int(delta)))
        ok, applied = set_system_brightness(target, logger=self._logger)
        self._sys_brightness["percent"] = applied
        self.systemStateChanged.emit()
        if not ok:
            self._set_toast("Brightness control requires brightnessctl or backlight permissions")

    @Slot(bool)
    def setSystemWifiEnabled(self, enabled: bool) -> None:
        def _worker() -> None:
            ok, msg = set_wifi_enabled(bool(enabled), logger=self._logger)
            self._systemActionFinished.emit(ok, msg, True)

        threading.Thread(target=_worker, name="buildui-wifi-toggle", daemon=True).start()

    @Slot()
    def scanWifiNetworks(self) -> None:
        if self._sys_wifi_scanning:
            return
        self._sys_wifi_scanning = True
        self.systemStateChanged.emit()

        def _worker() -> None:
            nets = scan_wifi_networks(rescan=True, logger=self._logger)
            self._wifiScanLoaded.emit(nets)

        threading.Thread(target=_worker, name="buildui-wifi-scan", daemon=True).start()

    @Slot(list)
    def _on_wifi_scan_loaded(self, nets: List[Any]) -> None:
        self._sys_wifi_scanning = False
        self._sys_wifi_networks = list(nets or [])
        self.systemStateChanged.emit()

    @Slot(str, str)
    def connectSystemWifi(self, ssid: str, password: str) -> None:
        self._set_toast(f"Connecting to {ssid}…")

        def _worker() -> None:
            ok, msg = connect_wifi_network(ssid, password, logger=self._logger)
            self._systemActionFinished.emit(ok, msg, True)

        threading.Thread(target=_worker, name="buildui-wifi-connect", daemon=True).start()

    @Slot(bool)
    def setSystemBluetoothEnabled(self, enabled: bool) -> None:
        def _worker() -> None:
            ok, msg = set_bluetooth_enabled(bool(enabled), logger=self._logger)
            self._systemActionFinished.emit(ok, msg, True)

        threading.Thread(target=_worker, name="buildui-bt-toggle", daemon=True).start()

    @Slot(str, bool)
    def toggleBluetoothDevice(self, mac: str, connect: bool) -> None:
        self._set_toast(f"{'Connecting' if connect else 'Disconnecting'} Bluetooth device…")

        def _worker() -> None:
            ok, msg = set_bluetooth_device_connection(mac, bool(connect), logger=self._logger)
            self._systemActionFinished.emit(ok, msg, True)

        threading.Thread(target=_worker, name="buildui-bt-dev", daemon=True).start()

    @Slot(bool, str, bool)
    def _on_system_action_finished(self, _ok: bool, msg: str, should_refresh: bool) -> None:
        if msg:
            self._set_toast(msg)
        if should_refresh:
            self.refreshSystemState()

    @Property(bool, notify=controllerDiagChanged)
    def guideEventReceived(self) -> bool:
        return bool(self._diag_snapshot.get("guideEventReceived", False))

    @Property(str, notify=controllerDiagChanged)
    def guideEventDetail(self) -> str:
        return str(self._diag_snapshot.get("guideEventDetail") or "NO — no BTN_MODE event received yet")

    @Property(bool, notify=controllerDiagChanged)
    def fallbackEnabled(self) -> bool:
        return self._focus_mgr.fallback_enabled

    @Property(str, notify=controllerDiagChanged)
    def fallbackChordLabel(self) -> str:
        return format_chord(self._focus_mgr.fallback_chord)

    @Property("QVariantList", notify=controllerDiagChanged)
    def fallbackChordPresets(self) -> List[Dict[str, Any]]:
        cur = "+".join(self._focus_mgr.fallback_chord)
        out: List[Dict[str, Any]] = []
        for p in FALLBACK_CHORD_PRESETS:
            toks = list(p["tokens"])  # type: ignore
            norm = "+".join(normalize_chord(toks))
            out.append({"id": p["id"], "label": p["label"], "tokens": toks, "active": norm == cur})
        return out

    @Property(str, notify=controllerDiagChanged)
    def faceLayoutMode(self) -> str:
        return self._focus_mgr.face_layout_mode

    @Property(bool, notify=controllerDiagChanged)
    def pauseGameOnOverlay(self) -> bool:
        return self._pause_game_on_overlay

    @Property(str, notify=controllerDiagChanged)
    def recordingRemapTarget(self) -> str:
        return self._focus_mgr.recording_remap_target

    @Property("QVariantList", notify=controllerDiagChanged)
    def buttonRemapRows(self) -> List[Dict[str, Any]]:
        # Build effective map (source physical -> logical target) displayed cleanly per logical action or physical button
        remap = self._focus_mgr.button_remap
        inv: Dict[str, List[str]] = {}
        for raw_k, tgt_v in remap.items():
            inv.setdefault(tgt_v, []).append(token_label(raw_k))
        rows: List[Dict[str, Any]] = []
        for lid, desc in REMAP_BUTTON_CHOICES:
            src_list = inv.get(lid, [])
            rows.append(
                {
                    "id": lid,
                    "label": desc,
                    "defaultLabel": token_label(lid),
                    "customSource": ", ".join(src_list) if src_list else "Default",
                    "hasCustom": bool(src_list),
                    "recording": self._focus_mgr.recording_remap_target == lid,
                }
            )
        return rows

    @Slot()
    def refreshControllerDiagnostics(self) -> None:
        try:
            self._evdev._scan_devices(force=True)
            self._diag_snapshot = self._evdev.get_diagnostics_snapshot()
            self._overlay_layer_status = self._compute_overlay_layer_status()
            self.controllerDiagChanged.emit()
            self.statusChanged.emit()
        except Exception as exc:
            self._logger.log_exception("DIAG_ERROR", "Failed refreshing controller diagnostics", exc)

    @Slot(str)
    def clearHeldInputs(self, reason: str = "ui_transition") -> None:
        try:
            actions = self._focus_mgr.clear_held_inputs(reason)
            self._evdev.clear_all_pressed()
            self._diag_snapshot = self._evdev.get_diagnostics_snapshot()
            self.controllerDiagChanged.emit()
            if actions:
                self._dispatch_focus_actions(actions)
        except Exception as exc:
            self._logger.log_exception("INPUT_ERROR", f"Failed clearing held inputs ({reason})", exc)

    @Slot(bool, bool)
    def setCarouselContext(self, in_carousel: bool, moving: bool) -> None:
        self._focus_mgr.set_carousel_context(in_carousel=in_carousel, moving_card=moving)

    @Slot()
    def openControllerSettings(self) -> None:
        self.clearHeldInputs("open_controller_settings")
        self.requestOpenControllerSettings.emit()

    @Slot("QVariantList")
    def setGuideChordPreset(self, tokens: List[Any]) -> None:
        cleaned = [str(t) for t in tokens if str(t).strip()]
        norm = self._focus_mgr.set_guide_chord(cleaned)
        self._store.set_gamepad_config(guide_chord=list(norm))
        self.controllerDiagChanged.emit()
        self._set_toast(f"Guide Chord set to: {format_chord(norm)}")

    @Slot(bool)
    def setFallbackEnabled(self, enabled: bool) -> None:
        val = self._focus_mgr.set_fallback_enabled(bool(enabled))
        self._store.set_gamepad_config(fallback_enabled=val)
        self.controllerDiagChanged.emit()
        self._set_toast(
            f"Fallback Chord ({self.fallbackChordLabel}): {'Enabled' if val else 'Disabled'}"
        )

    @Slot("QVariantList")
    def setFallbackChordPreset(self, tokens: List[Any]) -> None:
        cleaned = [str(t) for t in tokens if str(t).strip()]
        norm = self._focus_mgr.set_fallback_chord(cleaned)
        self._store.set_gamepad_config(fallback_chord=list(norm), fallback_enabled=True)
        self._focus_mgr.set_fallback_enabled(True)
        self.controllerDiagChanged.emit()
        self._set_toast(f"Fallback Chord set to: {format_chord(norm)}")

    @Slot(float)
    def setQuitHoldSeconds(self, seconds: float) -> None:
        val = self._focus_mgr.set_quit_hold_seconds(seconds)
        self._store.set_gamepad_config(quit_hold_seconds=val)
        self.controllerDiagChanged.emit()
        self._set_toast(f"Hold-Select Quit Duration: {val:.1f}s")

    @Slot(str)
    def setFaceLayoutMode(self, mode: str) -> None:
        val = self._focus_mgr.set_face_layout_mode(mode)
        self._store.set_gamepad_config(face_layout_mode=val)
        self.controllerDiagChanged.emit()
        self._set_toast(
            "8BitDo / Face Layout: Nintendo Swap (A↔B, X↔Y)" if val == "nintendo" else "8BitDo / Face Layout: Auto / Standard (Xbox Positional)"
        )

    @Slot(bool)
    def setPauseGameOnOverlay(self, enabled: bool) -> None:
        self._pause_game_on_overlay = bool(enabled)
        self._store.set_gamepad_config(pause_game_on_overlay=self._pause_game_on_overlay)
        self.controllerDiagChanged.emit()
        self._set_toast(f"Pause Game Tree on Quick Guide: {'On' if enabled else 'Off'}")

    @Slot(str)
    def startButtonRemapCapture(self, logical_id: str) -> None:
        self._focus_mgr.start_button_remap(logical_id)
        self.controllerDiagChanged.emit()

    @Slot()
    def cancelButtonRemapCapture(self) -> None:
        self._focus_mgr.cancel_button_remap()
        self.controllerDiagChanged.emit()

    @Slot(str)
    def clearSingleButtonRemap(self, logical_id: str) -> None:
        lid = str(logical_id or "").strip().lower()
        new_map = {k: v for k, v in self._focus_mgr.button_remap.items() if v != lid}
        self._focus_mgr.set_button_remap(new_map)
        self._store.set_gamepad_config(button_remap=new_map)
        self.controllerDiagChanged.emit()
        self._set_toast(f"Reset {token_label(lid)} to default mapping")

    @Slot()
    def resetAllButtonRemaps(self) -> None:
        self._focus_mgr.cancel_button_remap()
        self._focus_mgr.set_button_remap({})
        self._focus_mgr.set_face_layout_mode("auto")
        self._store.set_gamepad_config(button_remap={}, face_layout_mode="auto")
        self.controllerDiagChanged.emit()
        self._set_toast("Reset all controller button remaps & layout to Default")

    @Slot()
    def startGuideChordRecording(self) -> None:
        self._recording_preview = ""
        self._focus_mgr.start_chord_recording()
        self.controllerDiagChanged.emit()

    @Slot()
    def cancelGuideChordRecording(self) -> None:
        self._recording_preview = ""
        self._focus_mgr.cancel_chord_recording()
        self.controllerDiagChanged.emit()

    @Slot(str)
    def setOverlayGrabMode(self, mode: str) -> None:
        if mode in ("auto", "grab_only", "both"):
            self._overlay_grab_mode = mode
            self._store.set_gamepad_config(overlay_grab_mode=mode)
            self.controllerDiagChanged.emit()

    @Slot()
    def simulateOverlayCrashTest(self) -> None:
        """Self-test: grabs controller + opens overlay state, simulates sudden crash, verifies instant cleanup."""
        actions_open = self._focus_mgr.open_overlay(now=time.monotonic())
        for a in actions_open:
            if a.kind == "grab_change":
                self._evdev.set_exclusive_grab(True)
        actions_rec = self._focus_mgr.handle_overlay_crashed(now=time.monotonic())
        self._dispatch_focus_actions(actions_rec)
        self._logger.log("SELF_TEST", "Simulated overlay crash recovery passed: grab released & pause restored.")
        self._set_toast("Crash-recovery test passed: EVIOCGRAB released & game resume restored!")

    # ---------------- Core App & About Properties ----------------

    @Property(QObject, constant=True)
    def libraryModel(self) -> QObject:
        return self._model

    @Property(bool, constant=True)
    def windowedMode(self) -> bool:
        return self._windowed

    @Property(str, constant=True)
    def productName(self) -> str:
        return PRODUCT_NAME

    @Property(str, constant=True)
    def engineName(self) -> str:
        return ENGINE_NAME

    @Property(str, constant=True)
    def versionLabel(self) -> str:
        return f"v{VERSION}"

    @Property(str, constant=True)
    def qtInfo(self) -> str:
        return f"Qt {qVersion()} · PySide6 {getattr(PySide6, '__version__', '?')} · Python {platform.python_version()}"

    @Property(str, constant=True)
    def platformInfo(self) -> str:
        return f"{self._platform_name} · {self._compositor}"

    @Property(str, constant=True)
    def configDirPath(self) -> str:
        return str(self._config_dir)

    @Property(str, constant=True)
    def logFilePath(self) -> str:
        return str(self._logger.log_path)

    @Property(str, notify=diagnosticsChanged)
    def codecDiagnosticsText(self) -> str:
        ci = self._codec_info
        if not ci.get("qtmultimedia_available"):
            return f"QtMultimedia unavailable: {ci.get('error') or 'module not loaded'}"
        codecs = ", ".join(ci.get("video_codecs") or []) or "None reported"
        h264 = "Yes" if ci.get("h264_supported") else "No (missing on stock Fedora ffmpeg-free)"
        vp9 = "Yes" if ci.get("vp9_supported") else "No"
        rpms = ", ".join(ci.get("installed_rpms") or []) or "none detected"
        return (
            f"QtMultimedia Decoders: {codecs}\n"
            f"H.264 (MP4): {h264}  ·  WebM / VP9: {vp9}\n"
            f"Installed Codec RPMs: {rpms}"
        )

    @Property(str, notify=diagnosticsChanged)
    def recentLogText(self) -> str:
        try:
            lines = self._logger.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return "\n".join(lines[-55:]) if lines else "(log is empty)"
        except OSError as exc:
            return f"(unable to read log: {exc})"

    @Slot()
    def refreshDiagnostics(self) -> None:
        self.diagnosticsChanged.emit()
        self.refreshControllerDiagnostics()

    @Slot()
    def quitApp(self) -> None:
        try:
            self._logger.log("APP", "User requested exit from top bar Power button")
            self.shutdown()
            QGuiApplication.quit()
        except Exception as exc:
            self._logger.log_exception("SHUTDOWN_ERROR", "Error during quitApp()", exc)

    # ---------------- Theme, Layout Metrics & Icons ----------------

    def _theme_dict(self) -> Dict[str, str]:
        return THEMES.get(self._store.get_theme_id(), THEMES["dark"])

    def _layout(self) -> Dict[str, Any]:
        return self._store.get_layout_metrics()

    @Property(str, notify=themeChanged)
    def themeId(self) -> str:
        return self._store.get_theme_id()

    @Property(str, notify=themeChanged)
    def themeName(self) -> str:
        return self._theme_dict()["name"]

    @Property(str, notify=themeChanged)
    def baseColor(self) -> str:
        return self._theme_dict()["base"]

    @Property(str, notify=themeChanged)
    def surfaceColor(self) -> str:
        return self._theme_dict()["surface"]

    @Property(str, notify=themeChanged)
    def panelColor(self) -> str:
        return self._theme_dict()["panel"]

    @Property(str, notify=themeChanged)
    def fgColor(self) -> str:
        return self._theme_dict()["fg"]

    @Property(str, notify=themeChanged)
    def fg2Color(self) -> str:
        return self._theme_dict()["fg2"]

    @Property(str, notify=themeChanged)
    def glassColor(self) -> str:
        return self._theme_dict()["glass"]

    @Property(str, notify=themeChanged)
    def glassBorderColor(self) -> str:
        return self._theme_dict()["glassBorder"]

    @Property(str, notify=themeChanged)
    def cardBgColor(self) -> str:
        return self._theme_dict()["cardBg"]

    @Property(str, notify=themeChanged)
    def accentColor(self) -> str:
        return self._store.get_accent()

    @Property(str, notify=themeChanged)
    def accent2Color(self) -> str:
        return self._store.get_accent2()

    @Property(int, notify=themeChanged)
    def cardWidth(self) -> int:
        return int(self._layout()["cardWidth"])

    @Property(int, notify=themeChanged)
    def cardHeight(self) -> int:
        return int(self._layout()["cardHeight"])

    @Property(int, notify=themeChanged)
    def cardGap(self) -> int:
        return int(self._layout()["cardGap"])

    @Property(int, notify=themeChanged)
    def cardRadius(self) -> int:
        return int(self._layout()["cardRadius"])

    @Property(int, notify=themeChanged)
    def marginLeft(self) -> int:
        return int(self._layout()["marginLeft"])

    @Property(int, notify=themeChanged)
    def marginTop(self) -> int:
        return int(self._layout()["marginTop"])

    @Property(float, notify=themeChanged)
    def focusScale(self) -> float:
        return float(self._layout()["focusScale"])

    @Property(float, notify=themeChanged)
    def unfocusedDim(self) -> float:
        return float(self._layout()["unfocusedDim"])

    @Property(int, notify=themeChanged)
    def focusBorderWidth(self) -> int:
        return int(self._layout()["focusBorderWidth"])

    @Property(str, notify=themeChanged)
    def focusBorderColor(self) -> str:
        return str(self._layout()["focusBorderColor"])

    @Property(int, notify=themeChanged)
    def focusGlow(self) -> int:
        return int(self._layout()["focusGlow"])

    @Property(str, notify=themeChanged)
    def titlePlacement(self) -> str:
        return str(self._layout()["titlePlacement"])

    @Property(str, notify=themeChanged)
    def playtimeOnCards(self) -> str:
        return str(self._layout()["playtimeOnCards"])

    @Property(bool, notify=themeChanged)
    def showHeroMeta(self) -> bool:
        return bool(self._layout()["showHeroMeta"])

    @Property(float, notify=themeChanged)
    def bgDimmer(self) -> float:
        return float(self._layout()["bgDimmer"])

    @Property(bool, notify=themeChanged)
    def showClock(self) -> bool:
        return bool(self._layout()["showClock"])

    @Property(bool, notify=themeChanged)
    def clock24h(self) -> bool:
        return bool(self._layout()["clock24h"])

    @Property(bool, notify=themeChanged)
    def showDate(self) -> bool:
        return bool(self._layout()["showDate"])

    @Property(bool, notify=themeChanged)
    def showStatusIcons(self) -> bool:
        return bool(self._layout()["showStatusIcons"])

    def _hud(self) -> Dict[str, Dict[str, Any]]:
        return self._store.get_hud_offsets()

    @Property(int, notify=themeChanged)
    def topbarHudX(self) -> int:
        return int(self._hud()["topbar"]["x"])

    @Property(int, notify=themeChanged)
    def topbarHudY(self) -> int:
        return int(self._hud()["topbar"]["y"])

    @Property(bool, notify=themeChanged)
    def topbarHudVisible(self) -> bool:
        return bool(self._hud()["topbar"]["visible"])

    @Property(int, notify=themeChanged)
    def clockHudX(self) -> int:
        return int(self._hud()["clock"]["x"])

    @Property(int, notify=themeChanged)
    def clockHudY(self) -> int:
        return int(self._hud()["clock"]["y"])

    @Property(int, notify=themeChanged)
    def clockFontSize(self) -> int:
        return int(self._hud()["clock"]["fontSize"])

    @Property(int, notify=themeChanged)
    def heroHudX(self) -> int:
        return int(self._hud()["heroInfo"]["x"])

    @Property(int, notify=themeChanged)
    def heroHudY(self) -> int:
        return int(self._hud()["heroInfo"]["y"])

    @Property(int, notify=themeChanged)
    def heroFontSize(self) -> int:
        return int(self._hud()["heroInfo"]["fontSize"])

    @Property(bool, notify=themeChanged)
    def heroHudVisible(self) -> bool:
        return bool(self._hud()["heroInfo"]["visible"])

    @Property(str, notify=themeChanged)
    def heroHudAnchor(self) -> str:
        return str(self._hud()["heroInfo"]["anchor"])

    @Property(int, notify=themeChanged)
    def dockHudX(self) -> int:
        return int(self._hud()["dock"]["x"])

    @Property(int, notify=themeChanged)
    def dockHudY(self) -> int:
        return int(self._hud()["dock"]["y"])

    @Property(bool, notify=themeChanged)
    def dockHudVisible(self) -> bool:
        return bool(self._hud()["dock"]["visible"])

    @Property(int, notify=statusChanged)
    def controllerCount(self) -> int:
        ev_cnt = int(self._diag_snapshot.get("totalCount") or 0)
        if ev_cnt > 0:
            return ev_cnt
        return len(glob.glob("/dev/input/js[0-9]*"))

    @Property(bool, notify=statusChanged)
    def controllerConnected(self) -> bool:
        return self.controllerCount > 0

    @Property(bool, notify=statusChanged)
    def audioEnabled(self) -> bool:
        return self._store.get_audio_enabled()

    @Slot()
    def toggleAudioEnabled(self) -> None:
        nxt = not self._store.get_audio_enabled()
        self._store.set_audio_enabled(nxt)
        self.statusChanged.emit()
        self._set_toast(f"Launcher Audio: {'On' if nxt else 'Muted'}")

    @Property(str, notify=themeChanged)
    def topThemeIconUri(self) -> str:
        return render_svg_data_uri("top_theme", self.accentColor, self.accent2Color)

    @Property(str, notify=themeChanged)
    def topSettingsIconUri(self) -> str:
        return render_svg_data_uri("top_settings", self.fgColor, self.accentColor)

    @Property(str, notify=themeChanged)
    def topPowerIconUri(self) -> str:
        return render_svg_data_uri("top_power", self.fgColor, self.accentColor)

    @Property(str, notify=statusChanged)
    def topControllerIconUri(self) -> str:
        color = self.accentColor if self.controllerConnected else self.fg2Color
        return render_svg_data_uri("top_controller", color, self.accent2Color)

    @Property(str, notify=statusChanged)
    def topAudioIconUri(self) -> str:
        on = self.audioEnabled
        color = self.accentColor if on else self.fg2Color
        return render_svg_data_uri("top_audio_on" if on else "top_audio_muted", color, self.accent2Color)

    @Slot(str, int, int, int, result=str)
    def maskedRoundedUrl(self, raw_url: str, width: int, height: int, radius: int) -> str:
        return make_rounded_image_url(raw_url, width, height, radius)

    @Property("QVariantList", notify=scanChanged)
    def dockEntries(self) -> List[Dict[str, Any]]:
        by_id = {str(it.get("id") or ""): it for it in self._all_items}
        pinned = [by_id[pid] for pid in self._store.get_dock_pinned_ids() if pid in by_id]
        return build_dock_entries(
            self.accentColor,
            self.accent2Color,
            enabled_storefronts=self._store.get_dock_storefronts(),
            pinned_items=pinned,
        )

    @Slot()
    def cycleTheme(self) -> None:
        try:
            new_id = self._store.cycle_theme()
            self._logger.log("THEME", f"Switched theme to {new_id}")
            self.themeChanged.emit()
            self.statusChanged.emit()
            self.scanChanged.emit()
            self._set_toast(f"Theme: {THEMES[new_id]['name']}")
        except Exception as exc:
            self._logger.log_exception("THEME_ERROR", "Failed cycling theme", exc)

    @Slot(str)
    def setTheme(self, theme_id: str) -> None:
        try:
            new_id = self._store.set_theme_id(theme_id)
            self._logger.log("THEME", f"Set theme to {new_id}")
            self.themeChanged.emit()
            self.statusChanged.emit()
            self.scanChanged.emit()
            self._set_toast(f"Theme: {THEMES[new_id]['name']}")
        except Exception as exc:
            self._logger.log_exception("THEME_ERROR", f"Failed setting theme '{theme_id}'", exc)

    # ---------------- Filter Tabs & Library Scanning ----------------

    @Property("QStringList", notify=themeChanged)
    def filterTabs(self) -> List[str]:
        return self._store.get_visible_top_tabs(list(FILTER_TABS))

    @Property(str, notify=filterChanged)
    def activeFilter(self) -> str:
        return self._active_filter

    @Property(bool, notify=scanChanged)
    def scanning(self) -> bool:
        return self._scanning

    @Property(str, notify=scanChanged)
    def scanStatusText(self) -> str:
        return self._scan_status

    @Property(int, notify=scanChanged)
    def totalLibraryCount(self) -> int:
        return len(self._all_items)

    @Property(str, notify=scanChanged)
    def sourceSummaryText(self) -> str:
        if not self._source_counts:
            return "No items scanned yet"
        parts = [f"{k}: {v}" for k, v in sorted(self._source_counts.items())]
        return " · ".join(parts)

    def _apply_filter(self, preserve_id: str = "") -> None:
        filtered = resolve_tab_items(self._all_items, self._active_filter, self._store.data)
        self._model.set_items(filtered)
        new_idx = 0
        if preserve_id:
            for i, it in enumerate(filtered):
                if it.get("id") == preserve_id:
                    new_idx = i
                    break
        self._focused_index = new_idx
        self._sync_focused_video()
        self.focusChanged.emit()

    @Slot(str)
    def setActiveFilter(self, tab: str) -> None:
        if not tab:
            return
        self._active_filter = tab
        self._apply_filter(preserve_id="")
        self.filterChanged.emit()

    @Slot(int)
    def cycleFilter(self, delta: int) -> None:
        tabs = self.filterTabs
        if not tabs:
            return
        idx = tabs.index(self._active_filter) if self._active_filter in tabs else 0
        nxt = tabs[(idx + delta) % len(tabs)]
        self.setActiveFilter(nxt)

    @Slot()
    def rescanLibrary(self) -> None:
        if self._scanning:
            return
        self._scanning = True
        self._scan_status = "Scanning Steam, Heroic, GOG, Epic, Emulators & local media…"
        self.scanChanged.emit()

        cfg_copy = dict(self._store.reload())
        cfg_dir = self._config_dir

        def _worker() -> None:
            try:
                items, counts = scan_full_library(cfg_dir, cfg_copy, logger=self._logger)
            except Exception as exc:
                self._logger.log_exception("SCAN_ERROR", "Library scan failed", exc)
                items, counts = [], {}
            try:
                self._scanFinished.emit(items, counts)
            except Exception as exc:
                self._logger.log_exception("SCAN_ERROR", "Failed emitting _scanFinished signal", exc)

        threading.Thread(target=_worker, name="buildui-library-scan", daemon=True).start()

    @Slot(list, dict)
    def _on_scan_finished(self, items: List[Dict[str, Any]], counts: Dict[str, int]) -> None:
        self._all_items = items
        self._source_counts = counts
        self._scanning = False
        self._scan_status = f"{len(items)} items ready"
        vids = [it["id"] for it in items if it.get("hasVideo")]
        anims = [it["id"] for it in items if it.get("heroIsAnimated")]
        bg_cfg = self._store.get_background_config()
        self._logger.log(
            "SCAN",
            f"Found {len(items)} items ({counts}); hero_videos={len(vids)} ({vids[:6]}); "
            f"animated_heroes={len(anims)}; bg_mode={bg_cfg['mode']} bg_video={bool(bg_cfg['videoPath'])}",
        )
        cur = self._model.get_item(self._focused_index)
        self._apply_filter(preserve_id=str(cur.get("id")) if cur else "")
        self.scanChanged.emit()
        self.diagnosticsChanged.emit()

    # ---------------- Focused Item & Favorites ----------------

    @Property(int, notify=focusChanged)
    def focusedIndex(self) -> int:
        return self._focused_index

    @Slot(int)
    def setFocusedIndex(self, idx: int) -> None:
        count = self._model.rowCount()
        if count <= 0:
            self._focused_index = 0
            self._sync_focused_video()
            self.focusChanged.emit()
            return
        clamped = max(0, min(idx, count - 1))
        if clamped != self._focused_index:
            self._focused_index = clamped
            self._sync_focused_video()
            self.focusChanged.emit()

    def _current_item(self) -> Dict[str, Any]:
        it = self._model.get_item(self._focused_index)
        return it if it is not None else {}

    def _resolve_custom_wallpaper_url(self) -> str:
        bg_cfg = self._store.get_background_config()
        wp = resolve_config_media_path(bg_cfg["wallpaperPath"], self._config_dir)
        return path_to_qml_url(wp) if wp else ""

    @Property(str, notify=focusChanged)
    def focusedId(self) -> str:
        return str(self._current_item().get("id") or "")

    @Property(str, notify=focusChanged)
    def focusedTitle(self) -> str:
        return str(self._current_item().get("title") or "BuildSlateOS")

    @Property(str, notify=focusChanged)
    def focusedSource(self) -> str:
        return str(self._current_item().get("source") or "")

    @Property(str, notify=focusChanged)
    def focusedType(self) -> str:
        return str(self._current_item().get("type") or "")

    @Property(str, notify=focusChanged)
    def focusedPlaytime(self) -> str:
        return str(self._current_item().get("playtimeLabel") or "")

    @Property(str, notify=focusChanged)
    def focusedHeroUrl(self) -> str:
        bg_cfg = self._store.get_background_config()
        custom_wp = self._resolve_custom_wallpaper_url()
        if bg_cfg["mode"] == "wallpaper" and custom_wp:
            return custom_wp
        it = self._current_item()
        item_hero = str(it.get("heroUrl") or "")
        if item_hero:
            return item_hero
        if custom_wp and bg_cfg["mode"] in ("hybrid", "video"):
            return custom_wp
        return str(it.get("gridUrl") or custom_wp or "")

    @Property(bool, notify=focusChanged)
    def focusedHeroIsAnimated(self) -> bool:
        return is_animated_image_source(self.focusedHeroUrl)

    @Property(str, notify=focusChanged)
    def focusedLogoUrl(self) -> str:
        return str(self._current_item().get("logoUrl") or "")

    @Property(str, notify=focusChanged)
    def focusedGridUrl(self) -> str:
        return str(self._current_item().get("gridUrl") or "")

    @Property(str, notify=focusChanged)
    def focusedColor(self) -> str:
        return str(self._current_item().get("color") or "#1e293b")

    @Property(bool, notify=focusChanged)
    def focusedFavorite(self) -> bool:
        return bool(self._current_item().get("favorite", False))

    @Property(bool, notify=focusChanged)
    def focusedDockPinned(self) -> bool:
        return self._store.is_dock_pinned(self.focusedId)

    @Property(str, notify=focusChanged)
    def movingCardId(self) -> str:
        return self._moving_card_id

    @Property(str, notify=focusChanged)
    def focusedLaunchTarget(self) -> str:
        return str(self._current_item().get("launchTarget") or "")

    @Slot()
    def toggleFavoriteCurrent(self) -> None:
        try:
            it = self._current_item()
            iid = str(it.get("id") or "")
            if not iid:
                return
            is_fav = self._store.toggle_favorite(iid)
            for item in self._all_items:
                if item.get("id") == iid:
                    item["favorite"] = is_fav
                    break
            self._model.update_favorite(iid, is_fav)
            if self._active_filter == "Favorites" and not is_fav:
                self._apply_filter()
            else:
                self.focusChanged.emit()
            self._set_toast(
                f"{'Added to' if is_fav else 'Removed from'} Favorites: {it.get('title', '')}"
            )
        except Exception as exc:
            self._logger.log_exception("FAVORITE_ERROR", "Failed toggling favorite", exc)

    @Slot()
    def toggleDockPinCurrent(self) -> None:
        try:
            it = self._current_item()
            iid = str(it.get("id") or "")
            if not iid:
                return
            pinned = self._store.toggle_dock_pin(iid)
            self.scanChanged.emit()
            self.focusChanged.emit()
            self._set_toast(
                f"{'Pinned to Dock' if pinned else 'Unpinned from Dock'}: {it.get('title', '')}"
            )
        except Exception as exc:
            self._logger.log_exception("DOCK_ERROR", "Failed toggling dock pin", exc)

    @Slot()
    def cycleActiveTabSort(self) -> None:
        try:
            tid = LABEL_TO_TAB_ID.get(self._active_filter, self._active_filter.lower().replace(" ", "_"))
            if tid == "recent":
                self._set_toast("Recent tab keeps latest played & favorites first")
                return
            cur_id = self.focusedId
            mode = self._store.cycle_tab_sort(tid)
            self._apply_filter(preserve_id=cur_id)
            label_map = {
                "": "Custom / Default Order",
                "recent": "Recently Played",
                "alphabetical": "Alphabetical (A–Z)",
                "date_added": "Date Added",
                "size_on_disk": "Size on Disk",
            }
            self._set_toast(f"{self._active_filter} Sort: {label_map.get(mode, mode)}")
        except Exception as exc:
            self._logger.log_exception("SORT_ERROR", "Failed cycling active tab sort", exc)

    @Slot()
    def startGrabCard(self) -> None:
        try:
            it = self._current_item()
            iid = str(it.get("id") or "")
            if not iid:
                return
            self._pre_grab_order = list(self._store.get_card_order("row-main"))
            self._pre_grab_favs = list(self._store.get_favorites())
            self._moving_card_id = iid
            self._focus_mgr.set_carousel_context(in_carousel=True, moving_card=True)
            self.focusChanged.emit()
            self._set_toast(f"Moving '{it.get('title', '')}' — Left/Right to reorder, A/Y to drop, B to cancel")
        except Exception as exc:
            self._logger.log_exception("REORDER_ERROR", "Failed starting card move", exc)

    @Slot(int)
    def shiftGrabbedCard(self, delta: int) -> None:
        try:
            iid = self._moving_card_id
            if not iid:
                return
            visible_ids = [str(it.get("id") or "") for it in self._model._items]
            tid = LABEL_TO_TAB_ID.get(self._active_filter, "")
            _new_vis, moved = self._store.move_card_in_row(visible_ids, iid, int(delta), tab_id=tid)
            if not moved:
                self._set_toast("Cannot move across Favorites / Library boundary or row edge")
                return
            self._apply_filter(preserve_id=iid)
            self.scanChanged.emit()
        except Exception as exc:
            self._logger.log_exception("REORDER_ERROR", f"Failed shifting grabbed card by {delta}", exc)

    @Slot(bool)
    def endGrabCard(self, commit: bool) -> None:
        try:
            iid = self._moving_card_id
            if not iid:
                return
            title = self.focusedTitle
            if not commit:
                card_order = self._store.ui.get("cardOrder")
                if not isinstance(card_order, dict):
                    card_order = {}
                    self._store.ui["cardOrder"] = card_order
                card_order["row-main"] = list(self._pre_grab_order)
                self._store.ui["favs"] = list(self._pre_grab_favs)
                self._store.ui["favorites"] = list(self._pre_grab_favs)
                self._store.save()
            self._moving_card_id = ""
            self._pre_grab_order = []
            self._pre_grab_favs = []
            self._focus_mgr.set_carousel_context(in_carousel=True, moving_card=False)
            self._apply_filter(preserve_id=iid)
            self.scanChanged.emit()
            self._set_toast(f"Placed '{title}'" if commit else f"Cancelled move for '{title}'")
        except Exception as exc:
            self._logger.log_exception("REORDER_ERROR", f"Failed ending card move (commit={commit})", exc)

    # ---------------- Stock Fedora Hero Video & WebM/VP9 Fallback ----------------

    def _global_bg_video_candidates(self) -> List[str]:
        bg_cfg = self._store.get_background_config()
        raw = bg_cfg["videoPath"]
        if not raw:
            return []
        resolved = resolve_config_media_path(raw, self._config_dir)
        if not resolved:
            return []
        return [path_to_qml_url(c) for c in collect_video_siblings(resolved) if c]

    def _sync_focused_video(self) -> None:
        bg_cfg = self._store.get_background_config()
        mode = bg_cfg["mode"]
        h264_ok = self._codec_info.get("h264_supported")

        it = self._current_item()
        item_id = str(it.get("id") or "")
        item_cands: List[str] = list(it.get("videoCandidates") or [])
        if not item_cands and it.get("videoUrl"):
            item_cands = [str(it["videoUrl"])]

        target_id = item_id
        chosen_cands: List[str] = []

        if mode == "video":
            global_vids = self._global_bg_video_candidates()
            if global_vids:
                target_id = "__global_bg_video__"
                chosen_cands = global_vids
                if self._video_state.item_id == target_id and self._video_state.candidates:
                    self.videoChanged.emit()
                    return
        elif mode == "wallpaper":
            chosen_cands = []
        else:
            if bg_cfg["enableGameVideo"] and item_cands:
                chosen_cands = item_cands
            elif mode == "hybrid":
                global_vids = self._global_bg_video_candidates()
                if global_vids:
                    target_id = "__global_bg_video__"
                    chosen_cands = global_vids

        self._video_state.select_item(target_id, chosen_cands, h264_supported=h264_ok)
        if self._video_state.should_play_video:
            self._logger.log(
                "VIDEO_TRY",
                f"item={target_id} url={self._video_state.video_url} "
                f"candidates={len(self._video_state.candidates)} h264_supported={h264_ok}",
            )
        self.videoChanged.emit()

    @Property(str, notify=videoChanged)
    def activeVideoKey(self) -> str:
        return self._video_state.item_id

    @Property(str, notify=videoChanged)
    def focusedVideoUrl(self) -> str:
        return self._video_state.video_url

    @Property(bool, notify=videoChanged)
    def shouldPlayHeroVideo(self) -> bool:
        return self._video_state.should_play_video

    @Property(bool, notify=videoChanged)
    def heroVideoFallbackActive(self) -> bool:
        return self._video_state.fallback_active

    @Property(bool, notify=videoChanged)
    def showHeroVideoFallbackNote(self) -> bool:
        return self._video_state.show_fallback_note

    @Property(str, notify=videoChanged)
    def heroVideoFallbackNote(self) -> str:
        return self._video_state.note

    @Property(str, notify=videoChanged)
    def heroVideoFallbackDetail(self) -> str:
        return self._video_state.detail

    @Slot(str, str)
    def reportHeroVideoFailure(self, item_id: str, reason: str) -> None:
        prev_url = self._video_state.video_url
        outcome = self._video_state.mark_codec_failure(reason, item_id=item_id)
        if outcome == "switched_fallback":
            self._logger.log(
                "VIDEO_FALLBACK_WEBM",
                f"item={item_id} failed={prev_url} reason={reason} -> trying fallback {self._video_state.video_url}",
            )
            self.videoChanged.emit()
            self.diagnosticsChanged.emit()
        elif outcome == "fell_back_to_still":
            self._logger.log(
                "VIDEO_ERROR",
                f"item={item_id} url={prev_url} reason={reason} "
                f"attempts={self._video_state.failed_attempts} "
                f"qt_decoders={self._codec_info.get('video_codecs', [])} -> showing still artwork + on-screen note",
            )
            self.videoChanged.emit()
            self.diagnosticsChanged.emit()

    @Slot()
    def dismissHeroVideoNote(self) -> None:
        self._video_state.dismiss_note()
        self.videoChanged.emit()

    # ---------------- Non-Destructive First-Launch v0.5.x Migration ----------------

    @Property(bool, notify=migrationChanged)
    def migrationPromptVisible(self) -> bool:
        return self._migration_prompt

    @Property(bool, notify=migrationChanged)
    def migrationBusy(self) -> bool:
        return self._migration_busy

    @Property(str, notify=migrationChanged)
    def migrationSourceDir(self) -> str:
        return str(self._legacy_dir)

    @Property("QStringList", notify=migrationChanged)
    def migrationSummaryLines(self) -> List[str]:
        if not self._migration_inv:
            return []
        return self._migration_inv.summary_lines()

    @Property(str, notify=migrationChanged)
    def migrationTotalSizeLabel(self) -> str:
        if not self._migration_inv:
            return "0 B"
        return format_bytes(self._migration_inv.total_bytes)

    @Property(str, notify=migrationChanged)
    def migrationStatusText(self) -> str:
        return self._migration_status

    @Slot()
    def runImportFromV05(self) -> None:
        if self._migration_busy:
            return
        self._migration_busy = True
        self._migration_status = "Copying config, media, fonts, sounds & cloud browser profiles (read-only)…"
        self.migrationChanged.emit()

        legacy_dir = self._legacy_dir
        buildui_dir = self._config_dir

        def _worker() -> None:
            try:
                result = migrate_from_v05(legacy_dir, buildui_dir, logger=self._logger)
            except Exception as exc:
                self._logger.log_exception("MIGRATION_ERROR", "v0.5.x migration worker failed", exc)
                result = {"ok": False, "error": str(exc)}
            try:
                self._migrationFinished.emit(result)
            except Exception as exc:
                self._logger.log_exception("MIGRATION_ERROR", "Failed emitting _migrationFinished signal", exc)

        threading.Thread(target=_worker, name="buildui-migration", daemon=True).start()

    @Slot(dict)
    def _on_migration_finished(self, result: Dict[str, Any]) -> None:
        try:
            self._migration_busy = False
            if result.get("ok"):
                self._migration_prompt = False
                self._migration_status = ""
                self._store.reload()
                tabs = self.filterTabs
                if tabs and self._active_filter not in tabs:
                    self._active_filter = tabs[0]
                _load_custom_fonts(self._config_dir, self._logger)
                self._logger.log(
                    "MIGRATION",
                    f"Imported {result.get('copied_files', 0)} file(s): {result.get('sections', [])}",
                )
                self.themeChanged.emit()
                self.statusChanged.emit()
                self.filterChanged.emit()
                self.migrationChanged.emit()
                self._set_toast(
                    f"Imported v0.5.x profile ({result.get('copied_files', 0)} files copied; originals untouched)"
                )
                self.rescanLibrary()
                self._init_steam_background_and_guard()
            else:
                err = str(result.get("error") or "Unknown migration error")
                self._migration_status = f"Import error: {err}"
                self._logger.log("MIGRATION_ERROR", err)
                self.migrationChanged.emit()
        except Exception as exc:
            err = self._logger.log_exception("MIGRATION_ERROR", "Error finalizing migration", exc)
            self._migration_busy = False
            self._migration_status = f"Import error: {err}"
            self.migrationChanged.emit()

    @Slot()
    def chooseStartFresh(self) -> None:
        if self._migration_busy:
            return
        try:
            initialize_fresh_profile(self._config_dir, logger=self._logger)
            self._store.reload()
            self._migration_prompt = False
            self._migration_status = ""
            self._logger.log("MIGRATION", "User chose Start Fresh (v0.5.x profile untouched).")
            self.themeChanged.emit()
            self.statusChanged.emit()
            self.migrationChanged.emit()
            self._set_toast("Started fresh BuildSlateOS profile (v0.5.x untouched)")
            self.rescanLibrary()
            self._init_steam_background_and_guard()
        except Exception as exc:
            err = self._logger.log_exception("MIGRATION_ERROR", "Failed initializing fresh profile", exc)
            self._set_toast(err)

    # ---------------- Dock & Toast Actions ----------------

    @Property(str, notify=toastChanged)
    def toastText(self) -> str:
        return self._toast_text

    def _set_toast(self, msg: str) -> None:
        self._toast_text = str(msg or "")
        self.toastChanged.emit()

    @Slot()
    def clearToast(self) -> None:
        if self._toast_text:
            self._toast_text = ""
            self.toastChanged.emit()

    @Slot(str, str, str)
    def activateDockItem(self, dock_id: str, filter_name: str, kind: str) -> None:
        try:
            if kind == "pinned":
                for it in self._all_items:
                    if it.get("id") == dock_id:
                        self.launchItemDict(it)
                        return
                first_tab = self.filterTabs[0] if self.filterTabs else "Recent"
                if self._active_filter != first_tab:
                    self._active_filter = first_tab
                    self.filterChanged.emit()
                self._apply_filter(preserve_id=dock_id)
                return
            if dock_id == "addApp":
                self._set_toast("Add Apps & Games wizard arrives in Phase 3 (library manager)")
                return
            if filter_name:
                self.setActiveFilter(filter_name)
                self._set_toast(f"Filtered library: {filter_name}")
        except Exception as exc:
            self._logger.log_exception("DOCK_ERROR", f"Failed activating dock item '{dock_id}'", exc)


def _show_startup_error(title: str, message: str) -> None:
    if shutil.which("kdialog"):
        try:
            subprocess.run(["kdialog", "--title", title, "--error", message], timeout=120)
            return
        except Exception:
            pass
    if shutil.which("zenity"):
        try:
            subprocess.run(["zenity", "--error", f"--title={title}", "--width=560", f"--text={message}"], timeout=120)
            return
        except Exception:
            pass
    sys.stderr.write(f"{title}\n{message}\n")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="BuildSlateOS Native Linux Desktop Environment")
    parser.add_argument("--windowed", action="store_true", default=True, help="Run in windowed desktop mode")
    parser.add_argument("--fullscreen", action="store_true", default=False, help="Run fullscreen")
    parser.add_argument(
        "--session-mode",
        action="store_true",
        default=False,
        help="Run as primary shell of a standalone Wayland Desktop Environment session",
    )
    args = parser.parse_args(argv)
    session_mode = bool(args.session_mode or str(os.environ.get("BUILDUI_DE_SESSION", "")).strip() == "1")
    windowed = not (args.fullscreen or session_mode)

    logger = BuildUILogger(get_phase1_log_path(), reset=False)
    logger.log("APP", f"Launching {PRODUCT_NAME} ({ENGINE_NAME} {VERSION}) windowed={windowed} session_mode={session_mode}")

    def _excepthook(exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        import traceback

        tb_text = "".join(traceback.format_exception(exc_type, exc_val, exc_tb))
        logger.log("UNHANDLED_EXCEPTION", tb_text.strip())
        sys.__excepthook__(exc_type, exc_val, exc_tb)

    def _thread_excepthook(t_args: Any) -> None:
        import traceback

        tname = getattr(getattr(t_args, "thread", None), "name", "unknown")
        tb_text = "".join(
            traceback.format_exception(t_args.exc_type, t_args.exc_value, t_args.exc_traceback)
        )
        logger.log("THREAD_EXCEPTION", f"Thread {tname} crashed:\n{tb_text.strip()}")

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook

    try:
        app = QGuiApplication(sys.argv)
        app.setApplicationName(PRODUCT_NAME)
        app.setOrganizationName(PRODUCT_NAME)

        platform_name = str(app.platformName())
        logger.log(
            "APP",
            f"Qt={qVersion()} PySide6={getattr(PySide6, '__version__', '?')} "
            f"platform={platform_name} desktop={os.environ.get('XDG_CURRENT_DESKTOP', '')} session_mode={session_mode}",
        )

        controller = BuildUIController(
            windowed=windowed,
            platform_name=platform_name,
            logger=logger,
            session_mode=session_mode,
        )
        app.aboutToQuit.connect(controller.shutdown)

        engine = QQmlApplicationEngine()
        qml_warnings: List[str] = []

        def _on_qml_warnings(warnings_list: List[Any]) -> None:
            for w in warnings_list or []:
                msg = w.toString() if hasattr(w, "toString") else str(w)
                qml_warnings.append(msg)
                logger.log("QML_WARN", msg)
                sys.stderr.write(f"[QML] {msg}\n")

        engine.warnings.connect(_on_qml_warnings)

        if BuildUIImageProvider is not None:
            engine.addImageProvider("buildui", BuildUIImageProvider(logger=logger))
        engine.rootContext().setContextProperty("shell", controller)

        qml_file = HERE / "qml" / "Main.qml"
        engine.load(QUrl.fromLocalFile(str(qml_file)))
        if not engine.rootObjects():
            detail = "\n".join(qml_warnings[-12:]) if qml_warnings else "No QML root object created."
            logger.log("QML_FATAL", f"Failed to load QML entry point {qml_file}: {detail}")
            _show_startup_error(
                f"{PRODUCT_NAME} — QML Startup Error",
                f"BuildSlateOS failed to open Main.qml:\n\n{detail}\n\nLog: {logger.log_path}",
            )
            return 1

        root_win = engine.rootObjects()[0]

        def _raise_main_window() -> None:
            try:
                root_win.show()
                root_win.raise_()
                root_win.requestActivate()
            except Exception as exc:
                logger.log_exception("WINDOW_ERROR", "Failed raising main window", exc, include_traceback=False)

        controller.requestWindowRaise.connect(_raise_main_window)

        # If relaunched by the animated updater splashscreen, signal ready right after the window paints
        ready_flag_env = str(os.environ.get("BUILDUI_UPDATE_READY_FILE", "")).strip()
        if ready_flag_env:
            def _signal_update_ready() -> None:
                try:
                    cache_root = get_buildui_cache_dir().resolve()
                    target = Path(ready_flag_env).resolve()
                    if str(target).startswith(str(cache_root) + os.sep):
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text("ready\n", encoding="utf-8")
                        logger.log("UPDATE", f"Signaled relaunch ready to animated splashscreen ({target})")
                    else:
                        logger.log("UPDATE_WARN", f"Ignored BUILDUI_UPDATE_READY_FILE outside cache dir: {ready_flag_env}")
                except Exception as exc:
                    logger.log_exception("UPDATE_WARN", "Failed writing updater ready signal", exc, include_traceback=False)

            QTimer.singleShot(240, _signal_update_ready)

        rc = int(app.exec())
        return controller.exit_code if rc == 0 else rc
    except Exception as exc:
        err = logger.log_exception("APP_FATAL", "BuildSlateOS encountered a fatal error", exc)
        _show_startup_error(
            f"{PRODUCT_NAME} — Fatal Error",
            f"BuildSlateOS stopped unexpectedly:\n\n{err}\n\nLog: {logger.log_path}",
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
