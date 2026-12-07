#!/usr/bin/env python3
"""BuildSlateOS v0.6.0 — Phase 0 Standalone LayerOverlay Proof (PySide6 + QML).

Proves honestly whether a PySide6 / Qt 6 QML window attaches to Wayland
wlr-layer-shell LayerOverlay (3) — NOT LayerTop (2) — and draws above a
fullscreen game or video on Fedora KDE.

If LayerOverlay cannot be attached, stops and reports the exact error plainly
in both the Diagnostics Window and ~/.cache/buildui/phase0.log (no workarounds).
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# MUST be set before QGuiApplication is instantiated!
os.environ.setdefault("QT_WAYLAND_SHELL_INTEGRATION", "layer-shell")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from phase0_core import (  # noqa: E402
    ANCHOR_BOTTOM,
    ANCHOR_RIGHT,
    ANCHOR_TOP,
    DEFAULT_LOG_PATH,
    PHASE0_VERSION,
    Phase0Logger,
    anchors_to_names,
    evaluate_overlay_proof_status,
    find_layer_shell_qt_plugin,
    format_diagnostics_report,
    keyboard_mode_name,
    layer_name,
)


class LayerShellBridge:
    """Thin ctypes wrapper around libbuildui_layershell.so."""

    def __init__(self, so_path: str) -> None:
        self.so_path = so_path
        self.lib: Optional[ctypes.CDLL] = None
        self.version: str = ""
        self.load_error: str = ""

        if not so_path or not os.path.isfile(so_path):
            self.load_error = f"Helper shared library not found at: {so_path or '(unset)'}"
            return

        try:
            lib = ctypes.CDLL(so_path)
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

            lib.buildui_set_keyboard_interactivity.argtypes = [
                ctypes.c_void_p,
                ctypes.c_int,
            ]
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
            raw_ver = lib.buildui_helper_version()
            self.version = raw_ver.decode("utf-8", errors="replace") if raw_ver else "unknown"
        except Exception as exc:
            self.load_error = f"ctypes.CDLL failed for {so_path}: {exc}"

    @property
    def loaded(self) -> bool:
        return self.lib is not None

    def use_layer_shell(self) -> int:
        if not self.lib:
            return -1
        return int(self.lib.buildui_use_layer_shell())

    def configure(
        self,
        qwindow_ptr: int,
        *,
        layer: int,
        anchors: int,
        keyboard_mode: int,
        exclusive_zone: int,
        scope: str,
        margins: tuple[int, int, int, int] = (16, 16, 16, 0),
    ) -> int:
        if not self.lib:
            return -1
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

    def set_keyboard_mode(self, qwindow_ptr: int, keyboard_mode: int) -> int:
        if not self.lib:
            return -1
        return int(
            self.lib.buildui_set_keyboard_interactivity(
                ctypes.c_void_p(qwindow_ptr), int(keyboard_mode)
            )
        )

    def read_state(self, qwindow_ptr: int) -> Optional[Dict[str, Any]]:
        if not self.lib:
            return None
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


def detect_compositor() -> str:
    if shutil.which("kwin_wayland"):
        try:
            proc = subprocess.run(
                ["kwin_wayland", "--version"],
                capture_output=True,
                text=True,
                timeout=4,
            )
            line = (proc.stdout or proc.stderr or "").strip().splitlines()
            if line:
                return line[0].strip()
        except Exception:
            pass
    desktop = os.environ.get("XDG_CURRENT_DESKTOP") or os.environ.get("DESKTOP_SESSION") or ""
    session = os.environ.get("XDG_SESSION_TYPE") or ""
    return f"{desktop or 'Unknown'} ({session or 'unknown session'})"


def main() -> int:
    log_path = Path(os.environ.get("BUILDUI_PHASE0_LOG") or str(DEFAULT_LOG_PATH))
    logger = Phase0Logger(log_path, reset=False)

    so_path = os.environ.get("BUILDUI_LAYERSHELL_SO", "")
    bridge = LayerShellBridge(so_path)
    errors: List[str] = []

    if bridge.loaded:
        bridge.use_layer_shell()
        logger.log("OVERLAY", f"Loaded {so_path} ({bridge.version}) and called LayerShellQt::Shell::useLayerShell()")
    else:
        errors.append(bridge.load_error)
        logger.log("ERROR", bridge.load_error)

    try:
        import PySide6  # type: ignore
        import shiboken6  # type: ignore
        from PySide6.QtCore import QObject, QUrl, Property, Signal, Slot, qVersion  # type: ignore
        from PySide6.QtGui import QGuiApplication  # type: ignore
        from PySide6.QtQml import QQmlApplicationEngine  # type: ignore
    except Exception as exc:
        err_msg = f"Failed to import PySide6 / shiboken6: {exc}"
        logger.log("ERROR", err_msg)
        if shutil.which("kdialog"):
            subprocess.run(
                [
                    "kdialog",
                    "--title",
                    "BuildSlateOS Phase 0 — Import Error",
                    "--error",
                    f"{err_msg}\n\nLog: {log_path}",
                ],
                check=False,
            )
        return 1

    app = QGuiApplication(sys.argv)
    app.setApplicationName("BuildSlateOS Phase 0 Overlay Proof")
    app.setOrganizationName("BuildSlateOS")

    qt_ver = str(qVersion())
    pyside_ver = str(getattr(PySide6, "__version__", "unknown"))
    platform_name = str(app.platformName())
    compositor = detect_compositor()
    plugin_path = find_layer_shell_qt_plugin()

    requested_layer = 3  # LayerShellQt::Window::LayerOverlay
    requested_anchors = ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_RIGHT
    requested_keyboard = 2  # KeyboardInteractivityOnDemand
    requested_exclusive_zone = -1  # Never push/shrink fullscreen games
    requested_scope = "buildui-overlay-proof"

    diag: Dict[str, Any] = {
        "qt_version": qt_ver,
        "pyside6_version": pyside_ver,
        "python_version": platform.python_version(),
        "compositor": compositor,
        "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
        "desktop_env": os.environ.get("XDG_CURRENT_DESKTOP", os.environ.get("DESKTOP_SESSION", "")),
        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
        "qt_platform": platform_name,
        "shell_integration_env": os.environ.get("QT_WAYLAND_SHELL_INTEGRATION", ""),
        "layer_shell_plugin_path": plugin_path,
        "helper_path": so_path if bridge.loaded else "",
        "helper_version": bridge.version,
        "helper_loaded": bridge.loaded,
        "requested_layer": requested_layer,
        "configure_rc": None,
        "confirmed_layer": None,
        "confirmed_anchors": None,
        "confirmed_keyboard": None,
        "confirmed_exclusive_zone": None,
        "confirmed_scope": "",
        "geometry": "Pending",
        "log_path": str(log_path),
        "errors": list(errors),
    }

    root_window_holder: Dict[str, Any] = {"win": None, "ptr": 0}

    class Phase0Controller(QObject):
        changed = Signal()

        def __init__(self) -> None:
            super().__init__()
            self._status = "FAIL"
            self._summary = "Initializing…"
            self._errors: List[str] = []
            self._toast = ""

        def recompute(self, log_now: bool = True) -> None:
            win = root_window_holder["win"]
            ptr = root_window_holder["ptr"]
            if win is not None:
                diag["geometry"] = f"{win.width()}×{win.height()} @ ({win.x()}, {win.y()})"
            if bridge.loaded and ptr:
                live = bridge.read_state(ptr)
                if live is not None:
                    diag["confirmed_layer"] = live["layer"]
                    diag["confirmed_anchors"] = live["anchors"]
                    diag["confirmed_keyboard"] = live["keyboard"]
                    diag["confirmed_exclusive_zone"] = live["exclusive_zone"]
                    diag["confirmed_scope"] = live["scope"]

            status, summary, err_list = evaluate_overlay_proof_status(diag)
            self._status = status
            self._summary = summary
            self._errors = err_list
            if log_now:
                logger.write_block(format_diagnostics_report(diag))
            self.changed.emit()

        @Property(str, notify=changed)
        def status(self) -> str:
            return self._status

        @Property(bool, notify=changed)
        def passed(self) -> bool:
            return self._status == "PASS"

        @Property(str, notify=changed)
        def summary(self) -> str:
            return self._summary

        @Property(str, notify=changed)
        def versionLabel(self) -> str:
            return f"v{PHASE0_VERSION}"

        @Property(str, notify=changed)
        def qtVersion(self) -> str:
            return f"Qt {diag['qt_version']} · PySide6 {diag['pyside6_version']}"

        @Property(str, notify=changed)
        def compositor(self) -> str:
            return str(diag["compositor"])

        @Property(str, notify=changed)
        def platformInfo(self) -> str:
            return f"{diag['qt_platform']} · {diag['shell_integration_env'] or '(unset)'}"

        @Property(str, notify=changed)
        def confirmedLayer(self) -> str:
            return layer_name(diag["confirmed_layer"])

        @Property(str, notify=changed)
        def confirmedAnchors(self) -> str:
            return anchors_to_names(diag["confirmed_anchors"])

        @Property(str, notify=changed)
        def confirmedKeyboard(self) -> str:
            return keyboard_mode_name(diag["confirmed_keyboard"])

        @Property(int, notify=changed)
        def keyboardModeCode(self) -> int:
            val = diag.get("confirmed_keyboard")
            return int(val) if isinstance(val, int) else 2

        @Property(str, notify=changed)
        def confirmedZoneScope(self) -> str:
            zone = diag.get("confirmed_exclusive_zone")
            scope = diag.get("confirmed_scope") or "(unset)"
            return f"zone={zone} · scope={scope}"

        @Property(str, notify=changed)
        def helperStatus(self) -> str:
            if diag["helper_loaded"]:
                return f"Loaded ({diag['helper_version']})"
            return "FAILED to load"

        @Property(str, notify=changed)
        def geometryText(self) -> str:
            return str(diag["geometry"])

        @Property(str, notify=changed)
        def logPath(self) -> str:
            return str(diag["log_path"])

        @Property(str, notify=changed)
        def errorsText(self) -> str:
            if not self._errors:
                return "None — LayerOverlay attached cleanly."
            return "\n".join(f"• {e}" for e in self._errors)

        @Property(str, notify=changed)
        def toastText(self) -> str:
            return self._toast

        @Slot()
        def toggleKeyboardMode(self) -> None:
            ptr = root_window_holder["ptr"]
            if not (bridge.loaded and ptr):
                self._toast = "LayerShell helper not loaded."
                self.changed.emit()
                return
            current = diag.get("confirmed_keyboard")
            next_mode = 0 if current != 0 else 2  # Toggle None <-> OnDemand
            rc = bridge.set_keyboard_mode(ptr, next_mode)
            logger.log("ACTION", f"toggleKeyboardMode({next_mode}) -> rc={rc}")
            self._toast = (
                "Keyboard set to None (click-through / game keeps focus)"
                if next_mode == 0
                else "Keyboard set to OnDemand"
            )
            self.recompute(log_now=True)

        @Slot()
        def refreshDiagnostics(self) -> None:
            logger.log("ACTION", "Manual diagnostics refresh requested by user")
            self._toast = "Diagnostics refreshed & saved to phase0.log"
            self.recompute(log_now=True)

        @Slot()
        def copyLogPath(self) -> None:
            clipboard = app.clipboard()
            if clipboard is not None:
                clipboard.setText(str(log_path))
            self._toast = f"Copied: {log_path}"
            self.changed.emit()

        @Slot()
        def quitProof(self) -> None:
            logger.log("ACTION", "User closed Phase 0 Overlay Proof.")
            app.quit()

    controller = Phase0Controller()

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("proof", controller)

    qml_path = HERE / "OverlayProof.qml"
    engine.load(QUrl.fromLocalFile(str(qml_path)))
    if not engine.rootObjects():
        err_msg = f"QQmlApplicationEngine failed to load {qml_path}"
        diag["errors"].append(err_msg)
        logger.write_block(format_diagnostics_report(diag))
        if shutil.which("kdialog"):
            subprocess.run(
                [
                    "kdialog",
                    "--title",
                    "BuildSlateOS Phase 0 — QML Load Error",
                    "--error",
                    f"{err_msg}\n\nLog: {log_path}",
                ],
                check=False,
            )
        return 1

    root_win = engine.rootObjects()[0]
    root_window_holder["win"] = root_win

    # Attach LayerOverlay via shiboken6.getCppPointer BEFORE root_win.show()!
    if bridge.loaded and platform_name == "wayland":
        try:
            ptr_tuple = shiboken6.getCppPointer(root_win)
            ptr = int(ptr_tuple[0]) if ptr_tuple else 0
            root_window_holder["ptr"] = ptr
            if ptr:
                rc = bridge.configure(
                    ptr,
                    layer=requested_layer,
                    anchors=requested_anchors,
                    keyboard_mode=requested_keyboard,
                    exclusive_zone=requested_exclusive_zone,
                    scope=requested_scope,
                    margins=(16, 16, 16, 0),
                )
                diag["configure_rc"] = rc
                logger.log(
                    "OVERLAY",
                    f"buildui_configure_layer_window(ptr=0x{ptr:x}, layer=LayerOverlay(3), "
                    f"anchors=Top|Bottom|Right, keyboard=OnDemand, zone=-1) -> rc={rc}",
                )
            else:
                diag["errors"].append("shiboken6.getCppPointer(root_win) returned 0.")
        except Exception as exc:
            diag["errors"].append(f"Exception attaching LayerOverlay: {exc}")
    else:
        if platform_name != "wayland":
            diag["errors"].append(
                f"Qt initialized with platform '{platform_name}', not 'wayland'. Cannot attach wlr-layer-shell LayerOverlay."
            )

    controller.recompute(log_now=True)

    # Show window: on PASS it draws on Wayland LayerOverlay above fullscreen apps;
    # on FAIL it shows the honest red diagnostic failure window without faking a workaround.
    root_win.show()

    # Log actual geometry once Wayland assigns the surface size.
    def _on_geom_change(*_args: Any) -> None:
        controller.recompute(log_now=False)

    try:
        root_win.widthChanged.connect(_on_geom_change)
        root_win.heightChanged.connect(_on_geom_change)
    except Exception:
        pass

    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
