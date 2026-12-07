#!/usr/bin/env python3
"""Dedicated BuildSlateOS LayerOverlay child process for Quick Guide & Force Close prompt.

Matches the proven Phase 0 (`overlay_proof.py`) Wayland LayerShellQt lifecycle identically:
1. Sets `QT_WAYLAND_SHELL_INTEGRATION=layer-shell` and calls `buildui_use_layer_shell()`
   BEFORE `QGuiApplication` is created.
2. Loads `QuickGuideOverlay.qml` with `visible: false` and static `flags: Qt.FramelessWindowHint | Qt.Window`
   (NEVER modifies flags after load, NEVER calls `showFullScreen()` on a layer-shell surface).
3. Configures `LayerShellQt::Window::LayerOverlay (3)` with `ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_RIGHT`,
   `KB_ON_DEMAND (2)`, `exclusive_zone = -1`, `margins = (16, 16, 16, 0)` BEFORE calling `win.show()`.
4. Emits all Python exceptions, QML warnings, and LayerShell diagnostics to stderr AND stdout JSON
   so the parent app logs the exact exit code and stderr into `phase1.log` and Controller Diagnostics.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Dict, List

# MUST be set BEFORE PySide6 / QGuiApplication initializes Wayland shell integration!
if os.environ.get("WAYLAND_DISPLAY"):
    os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
    os.environ["QT_WAYLAND_SHELL_INTEGRATION"] = "layer-shell"

HERE = Path(__file__).resolve().parent
ROOT_DIR = HERE.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from buildui.layershell_helper import (  # noqa: E402
    ANCHOR_BOTTOM,
    ANCHOR_RIGHT,
    ANCHOR_TOP,
    KB_ON_DEMAND,
    LAYER_OVERLAY,
    LayerShellBridge,
)


def _emit_stdout(payload: Dict[str, Any]) -> None:
    try:
        sys.stdout.write(json.dumps(payload) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def _log_stderr(msg: str) -> None:
    try:
        sys.stderr.write(f"[overlay_window] {msg}\n")
        sys.stderr.flush()
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="BuildSlateOS Quick Guide LayerOverlay")
    parser.add_argument("--mode", default="guide", choices=("guide", "force_close"))
    parser.add_argument("--title", default="Running Game")
    parser.add_argument("--source", default="")
    parser.add_argument("--grab-active", action="store_true", default=False)
    parser.add_argument("--game-paused", action="store_true", default=False)
    parser.add_argument("--accent", default="#6ee7ff")
    parser.add_argument("--accent2", default="#a855f7")
    parser.add_argument("--guide-chord", default="Guide")
    parser.add_argument("--fallback-chord", default="Select + Start")
    parser.add_argument("--fallback-disabled", action="store_true", default=False)
    parser.add_argument("--hold-seconds", type=float, default=2.5)
    args = parser.parse_args()

    def _excepthook(exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        tb = "".join(traceback.format_exception(exc_type, exc_val, exc_tb)).strip()
        _log_stderr(f"UNHANDLED EXCEPTION:\n{tb}")
        _emit_stdout({"event": "error", "error": tb.splitlines()[-1] if tb else str(exc_val)})

    def _thread_excepthook(t_args: Any) -> None:
        tb = "".join(
            traceback.format_exception(t_args.exc_type, t_args.exc_value, t_args.exc_traceback)
        ).strip()
        tname = getattr(getattr(t_args, "thread", None), "name", "unknown")
        _log_stderr(f"THREAD EXCEPTION ({tname}):\n{tb}")
        _emit_stdout({"event": "error", "error": f"Thread {tname}: {t_args.exc_value}"})

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook

    # Load C++ LayerShell bridge & invoke LayerShellQt::Shell::useLayerShell() BEFORE QGuiApplication!
    bridge = LayerShellBridge()
    use_rc = -1
    if bridge.loaded:
        use_rc = bridge.use_layer_shell()
        _log_stderr(
            f"Loaded {bridge.so_path} ({bridge.version}), useLayerShell rc={use_rc}, "
            f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '')}, "
            f"QT_WAYLAND_SHELL_INTEGRATION={os.environ.get('QT_WAYLAND_SHELL_INTEGRATION', '')}"
        )
    else:
        _log_stderr(f"LayerShell helper not loaded: {bridge.load_error}")

    try:
        import shiboken6  # type: ignore
        from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot, qVersion  # type: ignore
        from PySide6.QtGui import QGuiApplication  # type: ignore
        from PySide6.QtQml import QQmlApplicationEngine  # type: ignore
    except Exception as exc:
        err = f"Failed to import PySide6/shiboken6: {exc}"
        _log_stderr(err)
        _emit_stdout({"event": "error", "error": err})
        return 2

    class OverlayController(QObject):
        stateChanged = Signal()
        padNav = Signal(str)
        commandReceived = Signal(dict)
        quitRequested = Signal()

        def __init__(self) -> None:
            super().__init__()
            self._mode = args.mode
            self._title = args.title
            self._source = args.source
            self._grab_active = bool(args.grab_active)
            self._game_paused = bool(args.game_paused)
            self._hold_progress = 0.0
            self._accent = args.accent
            self._accent2 = args.accent2
            self._guide_chord = args.guide_chord
            self._fallback_chord = args.fallback_chord
            self._fallback_enabled = not bool(args.fallback_disabled)
            self._hold_seconds = float(args.hold_seconds)
            self._layer_info = (
                f"LayerOverlay (layer=3, anchors=Top|Bottom|Right, kb=OnDemand, shellRc={use_rc})"
                if bridge.loaded
                else f"Fallback Window ({bridge.load_error})"
            )
            self.commandReceived.connect(self._apply_command)

        def set_layer_info(self, text: str) -> None:
            self._layer_info = text
            self.stateChanged.emit()

        @Property(str, notify=stateChanged)
        def mode(self) -> str:
            return self._mode

        @Property(str, notify=stateChanged)
        def gameTitle(self) -> str:
            return self._title

        @Property(str, notify=stateChanged)
        def gameSource(self) -> str:
            return self._source

        @Property(bool, notify=stateChanged)
        def grabActive(self) -> bool:
            return self._grab_active

        @Property(bool, notify=stateChanged)
        def gamePaused(self) -> bool:
            return self._game_paused

        @Property(float, notify=stateChanged)
        def holdProgress(self) -> float:
            return self._hold_progress

        @Property(str, constant=True)
        def accentColor(self) -> str:
            return self._accent

        @Property(str, constant=True)
        def accent2Color(self) -> str:
            return self._accent2

        @Property(str, notify=stateChanged)
        def guideChordLabel(self) -> str:
            return self._guide_chord

        @Property(str, notify=stateChanged)
        def fallbackChordLabel(self) -> str:
            return self._fallback_chord

        @Property(bool, notify=stateChanged)
        def fallbackEnabled(self) -> bool:
            return self._fallback_enabled

        @Property(float, constant=True)
        def holdSeconds(self) -> float:
            return self._hold_seconds

        @Property(str, notify=stateChanged)
        def layerSummary(self) -> str:
            return self._layer_info

        @Slot(str)
        def sendAction(self, action: str) -> None:
            try:
                _emit_stdout({"action": str(action)})
                if action in ("resume", "force_close", "cancel_force_close", "return_home", "open_diagnostics"):
                    self.quitRequested.emit()
            except Exception as exc:
                _log_stderr(f"sendAction({action!r}) error: {exc}")

        @Slot(dict)
        def _apply_command(self, msg: Dict[str, Any]) -> None:
            try:
                cmd = str(msg.get("cmd") or "")
                if cmd == "close":
                    self.quitRequested.emit()
                    return
                if cmd == "nav":
                    self.padNav.emit(str(msg.get("action") or ""))
                    return
                if cmd == "state":
                    self._mode = str(msg.get("mode") or self._mode)
                    self._title = str(msg.get("title") or self._title)
                    self._source = str(msg.get("source") if msg.get("source") is not None else self._source)
                    self._grab_active = bool(msg.get("grabActive", self._grab_active))
                    self._game_paused = bool(msg.get("gamePaused", self._game_paused))
                    self._hold_progress = float(msg.get("holdProgress", self._hold_progress))
                    if msg.get("guideChordLabel"):
                        self._guide_chord = str(msg["guideChordLabel"])
                    if msg.get("fallbackChordLabel"):
                        self._fallback_chord = str(msg["fallbackChordLabel"])
                    if "fallbackEnabled" in msg:
                        self._fallback_enabled = bool(msg["fallbackEnabled"])
                    self.stateChanged.emit()
            except Exception as exc:
                _log_stderr(f"_apply_command({msg!r}) error: {exc}\n{traceback.format_exc().strip()}")

    app = QGuiApplication(sys.argv)
    app.setApplicationName("BuildSlateOS Overlay")
    app.setOrganizationName("BuildSlateOS")
    platform_name = str(app.platformName())
    _log_stderr(f"Qt={qVersion()} platform={platform_name}")

    ctrl = OverlayController()
    ctrl.quitRequested.connect(app.quit)

    # Read JSON lines from parent stdin cleanly; quit ONLY via main-thread Qt signal!
    def _stdin_reader() -> None:
        try:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        ctrl.commandReceived.emit(obj)
                except Exception as exc:
                    _log_stderr(f"Invalid JSON command on stdin ({line[:120]!r}): {exc}")
        except Exception as exc:
            _log_stderr(f"stdin reader error: {exc}")
        # Stdin EOF -> parent died or closed overlay
        try:
            ctrl.quitRequested.emit()
        except Exception as exc:
            _log_stderr(f"Failed emitting quitRequested on stdin EOF: {exc}")

    threading.Thread(target=_stdin_reader, name="overlay-stdin", daemon=True).start()

    engine = QQmlApplicationEngine()
    qml_warnings: List[str] = []

    def _on_qml_warnings(warnings_list: List[Any]) -> None:
        for w in warnings_list or []:
            msg = w.toString() if hasattr(w, "toString") else str(w)
            qml_warnings.append(msg)
            _log_stderr(f"QML_WARN: {msg}")

    engine.warnings.connect(_on_qml_warnings)
    engine.rootContext().setContextProperty("overlay", ctrl)

    qml_path = HERE / "qml" / "QuickGuideOverlay.qml"
    engine.load(QUrl.fromLocalFile(str(qml_path)))
    if not engine.rootObjects():
        detail = "; ".join(qml_warnings[-8:]) if qml_warnings else f"Failed to load {qml_path}"
        _log_stderr(f"QML_FATAL: {detail}")
        _emit_stdout({"event": "error", "error": detail})
        return 3

    win = engine.rootObjects()[0]

    # Attach LayerOverlay via shiboken6.getCppPointer BEFORE win.show() — identical to Phase 0!
    raw_ptr = 0
    cfg_rc = -1
    if bridge.loaded and platform_name == "wayland":
        try:
            ptr_tuple = shiboken6.getCppPointer(win)
            raw_ptr = int(ptr_tuple[0]) if ptr_tuple else 0
        except Exception as exc:
            _log_stderr(f"shiboken6.getCppPointer failed: {exc}")
            raw_ptr = 0

        if raw_ptr:
            cfg_rc = bridge.configure(
                raw_ptr,
                layer=LAYER_OVERLAY,
                anchors=ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_RIGHT,
                keyboard_mode=KB_ON_DEMAND,
                exclusive_zone=-1,
                scope="buildui-quick-guide",
                margins=(16, 16, 16, 0),
            )
            _log_stderr(
                f"buildui_configure_layer_window(ptr=0x{raw_ptr:x}, layer=LayerOverlay(3), "
                f"anchors=Top|Bottom|Right, kb=OnDemand, zone=-1) -> rc={cfg_rc}"
            )
        else:
            _log_stderr("shiboken6.getCppPointer(win) returned 0 — skipping LayerShell configure")
    elif platform_name == "windows":
        screen = app.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            win_w = int(win.width() if hasattr(win, "width") else 470)
            win_h = int(win.height() if hasattr(win, "height") else 780)
            target_x = geo.x() + geo.width() - win_w - 24
            target_y = geo.y() + max(16, (geo.height() - win_h) // 2)
            if hasattr(win, "setX"):
                win.setX(target_x)
            if hasattr(win, "setY"):
                win.setY(target_y)
        ctrl.set_layer_info("Windows TopMost Drawer (Always On Top)")
        _log_stderr("Positioned Windows TopMost drawer on right edge")
    elif platform_name != "wayland":
        _log_stderr(f"Qt platform is '{platform_name}' (not wayland) — showing regular window fallback")

    state = bridge.read_state(raw_ptr) if (bridge.loaded and raw_ptr) else None
    confirmed_layer = (state or {}).get("layer", -1)
    if bridge.loaded and cfg_rc == 0 and confirmed_layer == LAYER_OVERLAY:
        ctrl.set_layer_info(f"LayerOverlay Active (layer=3, anchors=Top|Bottom|Right, kb=OnDemand, zone=-1)")
    elif bridge.loaded:
        ctrl.set_layer_info(f"LayerShell cfgRc={cfg_rc}, layer={confirmed_layer}, platform={platform_name}")

    # CRITICAL: call win.show() (matching Phase 0), NEVER showFullScreen() on a layer-shell window!
    try:
        win.show()
    except Exception as exc:
        err = f"win.show() failed: {exc}"
        _log_stderr(f"{err}\n{traceback.format_exc().strip()}")
        _emit_stdout({"event": "error", "error": err})
        return 4

    _emit_stdout(
        {
            "event": "ready",
            "layer": confirmed_layer,
            "cfgRc": cfg_rc,
            "loaded": bridge.loaded,
            "platform": platform_name,
        }
    )

    try:
        rc = int(app.exec())
        _log_stderr(f"QGuiApplication.exec() exited cleanly with rc={rc}")
        return rc
    except Exception as exc:
        err = f"Overlay event loop failed: {exc}"
        _log_stderr(f"{err}\n{traceback.format_exc().strip()}")
        _emit_stdout({"event": "error", "error": err})
        return 5


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        tb = traceback.format_exc().strip()
        _log_stderr(f"FATAL MAIN EXCEPTION:\n{tb}")
        _emit_stdout({"event": "error", "error": str(exc)})
        raise SystemExit(1)
