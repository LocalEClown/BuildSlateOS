#!/usr/bin/env python3
"""Standalone animated updating splashscreen process for BuildSlateOS.

Runs from a staged copy inside ~/.cache/buildui/updater_runtime/ so that the main
BuildSlateOS process can close cleanly, its files on disk can be replaced safely
with automatic rollback protection, and the updated BuildSlateOS can start in the
background — all while keeping the user seamlessly inside the animated splashscreen.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

if hasattr(signal, "SIGPIPE"):
    try:
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    except Exception:
        pass

HERE = Path(__file__).resolve().parent
ROOT_DIR = HERE.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from buildui.backend.updater import (  # noqa: E402
    GITHUB_REPO_URL,
    apply_staged_update,
    download_update_archive,
    format_size_mb,
    safe_extract_archive,
    save_update_state,
    wait_for_pid_exit,
)
from buildui.layershell_helper import (  # noqa: E402
    ANCHOR_BOTTOM,
    ANCHOR_LEFT,
    ANCHOR_RIGHT,
    ANCHOR_TOP,
    KB_ON_DEMAND,
    LAYER_OVERLAY,
    LayerShellBridge,
)
from buildui.paths import BuildUILogger, get_buildui_cache_dir, get_buildui_config_dir, get_phase1_log_path  # noqa: E402


def _emit_stdout(payload: Dict[str, Any]) -> None:
    try:
        sys.stdout.write(json.dumps(payload) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


def _log_stderr(msg: str) -> None:
    try:
        sys.stderr.write(f"[updater_splash] {msg}\n")
        sys.stderr.flush()
    except Exception:
        pass


def _build_relaunch_env(ready_file: Path, target_label: str) -> Dict[str, str]:
    env = dict(os.environ)
    # Never force layer-shell onto the relaunched main BuildSlateOS shell window
    env.pop("QT_WAYLAND_SHELL_INTEGRATION", None)
    env["BUILDUI_UPDATE_READY_FILE"] = str(ready_file)
    env["BUILDUI_UPDATED_TO"] = target_label
    env["BUILDUI_PRESERVE_LOG"] = "1"
    return env


def _spawn_buildui(
    install_dir: Path,
    relaunch_args: List[str],
    ready_file: Path,
    target_label: str,
    logger: BuildUILogger,
) -> subprocess.Popen:
    bootstrap = install_dir / "bootstrap.py"
    app_script = install_dir / "buildui" / "app.py"
    entry = bootstrap if bootstrap.is_file() else app_script
    if not entry.is_file():
        raise FileNotFoundError(f"Cannot relaunch BuildSlateOS: missing {entry}")

    cmd = [sys.executable, str(entry), *relaunch_args]
    env = _build_relaunch_env(ready_file, target_label)
    logger.log("UPDATE", f"Relaunching updated BuildSlateOS: {' '.join(cmd)}")
    return subprocess.Popen(
        cmd,
        cwd=str(install_dir),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="BuildSlateOS Animated Updating Splashscreen")
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--install-dir", required=True)
    parser.add_argument("--config-dir", default=str(get_buildui_config_dir()))
    parser.add_argument("--cache-dir", default=str(get_buildui_cache_dir()))
    parser.add_argument("--download-url", required=True)
    parser.add_argument("--archive-format", default="auto")
    parser.add_argument("--current-version", default="")
    parser.add_argument("--target-version", default="")
    parser.add_argument("--target-tag", default="")
    parser.add_argument("--target-sha", default="")
    parser.add_argument("--fullscreen", action="store_true", default=False)
    parser.add_argument("--windowed", action="store_true", default=False)
    parser.add_argument("--win-x", type=int, default=-1)
    parser.add_argument("--win-y", type=int, default=-1)
    parser.add_argument("--win-w", type=int, default=1440)
    parser.add_argument("--win-h", type=int, default=860)
    parser.add_argument("--base-color", default="#0c0e14")
    parser.add_argument("--surface-color", default="#131722")
    parser.add_argument("--accent-color", default="#6ee7ff")
    parser.add_argument("--accent2-color", default="#a855f7")
    parser.add_argument("--fg-color", default="#f2f4f8")
    parser.add_argument("--fg2-color", default="#94a3b8")
    parser.add_argument("--relaunch-arg", action="append", default=[])
    parser.add_argument("--de-session", action="store_true", default=False)
    parser.add_argument("--ready-file", default="")
    parser.add_argument("--install-done-file", default="")
    args = parser.parse_args(argv)

    install_dir = Path(args.install_dir).resolve()
    config_dir = Path(args.config_dir).resolve()
    cache_dir = Path(args.cache_dir).resolve()
    relaunch_args = list(args.relaunch_arg) if args.relaunch_arg else (["--fullscreen"] if args.fullscreen else ["--windowed"])

    logger = BuildUILogger(get_phase1_log_path(), reset=False)
    logger.log(
        "UPDATE_SPLASH",
        f"Starting animated updater splash (parent_pid={args.parent_pid}, fullscreen={args.fullscreen}, "
        f"target={args.target_tag or args.target_version}, install_dir={install_dir})",
    )

    def _excepthook(exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        tb = "".join(traceback.format_exception(exc_type, exc_val, exc_tb)).strip()
        logger.log("UPDATE_SPLASH_CRASH", tb)
        _log_stderr(tb)
        _emit_stdout({"event": "error", "error": str(exc_val)})

    def _thread_excepthook(t_args: Any) -> None:
        tb = "".join(
            traceback.format_exception(t_args.exc_type, t_args.exc_value, t_args.exc_traceback)
        ).strip()
        logger.log("UPDATE_SPLASH_THREAD_CRASH", tb)
        _log_stderr(tb)

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook

    # Optional LayerOverlay on Wayland fullscreen so the splash covers the entire display above everything
    use_layershell = False
    bridge: Optional[LayerShellBridge] = None
    if args.fullscreen and os.environ.get("WAYLAND_DISPLAY"):
        os.environ.setdefault("QT_QPA_PLATFORM", "wayland")
        bridge = LayerShellBridge(logger=logger)
        if bridge.loaded:
            os.environ["QT_WAYLAND_SHELL_INTEGRATION"] = "layer-shell"
            rc_shell = bridge.use_layer_shell()
            use_layershell = rc_shell == 0
            logger.log("UPDATE_SPLASH", f"LayerShell fullscreen splash enabled={use_layershell} (rc={rc_shell})")
        else:
            os.environ.pop("QT_WAYLAND_SHELL_INTEGRATION", None)
    else:
        os.environ.pop("QT_WAYLAND_SHELL_INTEGRATION", None)

    try:
        import shiboken6  # type: ignore
        from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot  # type: ignore
        from PySide6.QtGui import QGuiApplication  # type: ignore
        from PySide6.QtQml import QQmlApplicationEngine  # type: ignore
    except Exception as exc:
        err = logger.log_exception("UPDATE_SPLASH_ERROR", "Failed importing PySide6 for updater splash", exc)
        _log_stderr(err)
        _emit_stdout({"event": "error", "error": err})
        return 2

    target_display = args.target_tag or (f"v{args.target_version}" if args.target_version else "Latest")
    current_display = f"v{args.current_version}" if args.current_version else "Current"

    class UpdaterSplashController(QObject):
        stateChanged = Signal()
        fadeOutRequested = Signal()
        quitNow = Signal()
        _workerState = Signal(str, int, str, str, float, bool, bool, str)

        def __init__(self) -> None:
            super().__init__()
            self._phase = "closing"
            self._stage_index = 0
            self._headline = "Preparing Update…"
            self._detail = "Closing previous BuildSlateOS session cleanly in the background…"
            self._progress = 0.0
            self._indeterminate = True
            self._has_error = False
            self._error_message = ""
            self._workerState.connect(self._apply_worker_state)

        @Slot(str, int, str, str, float, bool, bool, str)
        def _apply_worker_state(
            self,
            phase: str,
            stage_index: int,
            headline: str,
            detail: str,
            progress: float,
            indeterminate: bool,
            has_error: bool,
            error_msg: str,
        ) -> None:
            self._phase = phase
            self._stage_index = stage_index
            self._headline = headline
            self._detail = detail
            self._progress = max(0.0, min(1.0, float(progress)))
            self._indeterminate = bool(indeterminate)
            self._has_error = bool(has_error)
            self._error_message = str(error_msg or "")
            self.stateChanged.emit()

        def post_state(
            self,
            *,
            phase: str,
            stage_index: int,
            headline: str,
            detail: str,
            progress: float = 0.0,
            indeterminate: bool = False,
            has_error: bool = False,
            error_msg: str = "",
        ) -> None:
            self._workerState.emit(
                phase,
                int(stage_index),
                headline,
                detail,
                float(progress),
                bool(indeterminate),
                bool(has_error),
                error_msg,
            )

        @Property(str, constant=True)
        def productName(self) -> str:
            return "BuildSlateOS"

        @Property(int, constant=True)
        def initialWidth(self) -> int:
            return max(960, int(args.win_w or 1440))

        @Property(int, constant=True)
        def initialHeight(self) -> int:
            return max(600, int(args.win_h or 860))

        @Property(str, constant=True)
        def baseColor(self) -> str:
            return args.base_color

        @Property(str, constant=True)
        def surfaceColor(self) -> str:
            return args.surface_color

        @Property(str, constant=True)
        def accentColor(self) -> str:
            return args.accent_color

        @Property(str, constant=True)
        def accent2Color(self) -> str:
            return args.accent2_color

        @Property(str, constant=True)
        def fgColor(self) -> str:
            return args.fg_color

        @Property(str, constant=True)
        def fg2Color(self) -> str:
            return args.fg2_color

        @Property(str, constant=True)
        def versionTransitionText(self) -> str:
            return f"{current_display}  \u2192  {target_display}"

        @Property(str, notify=stateChanged)
        def phase(self) -> str:
            return self._phase

        @Property(int, notify=stateChanged)
        def stageIndex(self) -> int:
            return self._stage_index

        @Property(str, notify=stateChanged)
        def headline(self) -> str:
            return self._headline

        @Property(str, notify=stateChanged)
        def detailText(self) -> str:
            return self._detail

        @Property(float, notify=stateChanged)
        def progress(self) -> float:
            return self._progress

        @Property(bool, notify=stateChanged)
        def indeterminate(self) -> bool:
            return self._indeterminate

        @Property(bool, notify=stateChanged)
        def hasError(self) -> bool:
            return self._has_error

        @Property(str, notify=stateChanged)
        def errorMessage(self) -> str:
            return self._error_message

        @Slot()
        def finishAfterFade(self) -> None:
            self.quitNow.emit()

        @Slot()
        def closeSplash(self) -> None:
            self.quitNow.emit()

        @Slot()
        def relaunchPrevious(self) -> None:
            if args.de_session:
                # In Native DE mode, session_supervisor.py automatically relaunches the shell once splash exits
                self.fadeOutRequested.emit()
                return
            try:
                ready_file = cache_dir / "updates" / f"recover_ready_{int(time.time() * 1000)}.flag"
                ready_file.parent.mkdir(parents=True, exist_ok=True)
                _spawn_buildui(install_dir, relaunch_args, ready_file, "", logger)
            except Exception as exc:
                logger.log_exception("UPDATE_RECOVERY_ERROR", "Failed relaunching previous BuildSlateOS", exc)
            self.fadeOutRequested.emit()

    app = QGuiApplication(sys.argv)
    app.setApplicationName("BuildSlateOS Updater")
    app.setOrganizationName("BuildSlateOS")
    platform_name = str(app.platformName())

    ctrl = UpdaterSplashController()
    ctrl.quitNow.connect(app.quit)

    engine = QQmlApplicationEngine()
    qml_warnings: List[str] = []

    def _on_qml_warnings(warnings_list: List[Any]) -> None:
        for w in warnings_list or []:
            msg = w.toString() if hasattr(w, "toString") else str(w)
            qml_warnings.append(msg)
            logger.log("UPDATE_SPLASH_QML", msg)
            _log_stderr(f"QML: {msg}")

    engine.warnings.connect(_on_qml_warnings)
    engine.rootContext().setContextProperty("updater", ctrl)

    qml_path = HERE / "qml" / "UpdaterSplash.qml"
    engine.load(QUrl.fromLocalFile(str(qml_path)))
    if not engine.rootObjects():
        detail = "; ".join(qml_warnings[-8:]) if qml_warnings else f"Failed loading {qml_path}"
        logger.log("UPDATE_SPLASH_FATAL", detail)
        _log_stderr(detail)
        _emit_stdout({"event": "error", "error": detail})
        return 3

    win = engine.rootObjects()[0]

    # Configure fullscreen LayerOverlay or matched-geometry windowed presentation BEFORE show()
    if use_layershell and bridge is not None and platform_name == "wayland":
        try:
            ptr_tuple = shiboken6.getCppPointer(win)
            raw_ptr = int(ptr_tuple[0]) if ptr_tuple else 0
            if raw_ptr:
                cfg_rc = bridge.configure(
                    raw_ptr,
                    layer=LAYER_OVERLAY,
                    anchors=ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_LEFT | ANCHOR_RIGHT,
                    keyboard_mode=KB_ON_DEMAND,
                    exclusive_zone=-1,
                    scope="buildui-updater-splash",
                    margins=(0, 0, 0, 0),
                )
                logger.log("UPDATE_SPLASH", f"Configured LayerOverlay fullscreen splash (rc={cfg_rc})")
        except Exception as exc:
            logger.log_exception("UPDATE_SPLASH_WARN", "LayerShell configure failed; showing regular splash", exc)
            use_layershell = False

    try:
        if use_layershell:
            win.show()
        elif args.fullscreen:
            win.showFullScreen()
        else:
            if args.win_x >= 0 and hasattr(win, "setX"):
                win.setX(args.win_x)
            if args.win_y >= 0 and hasattr(win, "setY"):
                win.setY(args.win_y)
            win.show()
            if hasattr(win, "raise_"):
                win.raise_()
    except Exception as exc:
        err = logger.log_exception("UPDATE_SPLASH_ERROR", "Failed showing splash window", exc)
        _log_stderr(err)
        _emit_stdout({"event": "error", "error": err})
        return 4

    # Signal to parent app.py that the animated splashscreen is visible on screen!
    _emit_stdout({"event": "ready", "platform": platform_name, "layerShell": use_layershell})

    def _run_update_pipeline() -> None:
        work_root = cache_dir / "updates"
        stamp = str(int(time.time()))
        archive_path = work_root / f"buildslateos_update_{stamp}.archive"
        extract_dir = work_root / f"extract_{stamp}"
        backup_dir = work_root / "last_backup"
        ready_file = Path(args.ready_file).resolve() if args.ready_file else (work_root / f"relaunch_ready_{stamp}.flag")
        install_done_file = Path(args.install_done_file).resolve() if args.install_done_file else None

        try:
            work_root.mkdir(parents=True, exist_ok=True)
            ready_file.parent.mkdir(parents=True, exist_ok=True)
            ready_file.unlink(missing_ok=True)
            if install_done_file is not None:
                install_done_file.parent.mkdir(parents=True, exist_ok=True)
                install_done_file.unlink(missing_ok=True)

            # Stage 0: Wait for previous BuildSlateOS process to close cleanly in the background
            ctrl.post_state(
                phase="closing",
                stage_index=0,
                headline="Closing Previous Session…",
                detail="Keeping the splashscreen active while BuildSlateOS shuts down cleanly…",
                progress=0.05,
                indeterminate=True,
            )
            if args.parent_pid > 0:
                gone = wait_for_pid_exit(args.parent_pid, timeout_seconds=12.0)
                logger.log("UPDATE_SPLASH", f"Parent pid={args.parent_pid} exited={gone}")

            # Stage 1: Download verified archive from GitHub
            ctrl.post_state(
                phase="downloading",
                stage_index=1,
                headline="Downloading Update from GitHub…",
                detail=f"Connecting to {GITHUB_REPO_URL}…",
                progress=0.0,
                indeterminate=True,
            )

            last_ui_ts = [0.0]

            def _on_dl_progress(dl_bytes: int, total_bytes: int) -> None:
                now = time.monotonic()
                if now - last_ui_ts[0] < 0.08 and (total_bytes <= 0 or dl_bytes < total_bytes):
                    return
                last_ui_ts[0] = now
                if total_bytes > 0:
                    frac = min(1.0, dl_bytes / float(total_bytes))
                    ctrl.post_state(
                        phase="downloading",
                        stage_index=1,
                        headline="Downloading Update from GitHub…",
                        detail=f"Downloaded {format_size_mb(dl_bytes)} of {format_size_mb(total_bytes)}",
                        progress=frac * 0.65,
                        indeterminate=False,
                    )
                else:
                    ctrl.post_state(
                        phase="downloading",
                        stage_index=1,
                        headline="Downloading Update from GitHub…",
                        detail=f"Downloaded {format_size_mb(dl_bytes)}…",
                        progress=0.35,
                        indeterminate=True,
                    )

            downloaded_path, detected_fmt = download_update_archive(
                args.download_url,
                archive_path,
                on_progress=_on_dl_progress,
                timeout=90.0,
                logger=logger,
            )

            # Stage 2: Safe extraction + Atomic swap with rollback protection
            ctrl.post_state(
                phase="installing",
                stage_index=2,
                headline="Verifying & Extracting Update…",
                detail="Checking archive integrity and preparing BuildSlateOS files…",
                progress=0.68,
                indeterminate=False,
            )

            def _on_extract_progress(done: int, total: int) -> None:
                frac = 0.68 + 0.16 * (done / float(max(1, total)))
                ctrl.post_state(
                    phase="installing",
                    stage_index=2,
                    headline="Verifying & Extracting Update…",
                    detail=f"Extracting package files ({done}/{total})…",
                    progress=frac,
                    indeterminate=False,
                )

            payload_root = safe_extract_archive(
                downloaded_path,
                extract_dir,
                archive_format=detected_fmt if args.archive_format == "auto" else args.archive_format,
                on_progress=_on_extract_progress,
                logger=logger,
            )

            ctrl.post_state(
                phase="installing",
                stage_index=2,
                headline="Installing BuildSlateOS Update…",
                detail="Backing up current files and applying the new release…",
                progress=0.86,
                indeterminate=False,
            )

            apply_staged_update(payload_root, install_dir, backup_dir, logger=logger)
            save_update_state(
                config_dir,
                {
                    "version": args.target_version or args.target_tag,
                    "tag": args.target_tag,
                    "commitSha": args.target_sha,
                    "repoUrl": GITHUB_REPO_URL,
                },
                logger=logger,
            )

            # Clean up staging archive & extract dir
            try:
                downloaded_path.unlink(missing_ok=True)
                shutil.rmtree(extract_dir, ignore_errors=True)
            except OSError:
                pass

            # Stage 3: Relaunch updated BuildSlateOS in the background and wait for ready signal
            ctrl.post_state(
                phase="restarting",
                stage_index=3,
                headline="Restarting BuildSlateOS…",
                detail=f"Launching {target_display} in the background…",
                progress=0.94,
                indeterminate=True,
            )

            relaunch_proc: Optional[subprocess.Popen] = None
            if args.de_session:
                # Signal session_supervisor.py to relaunch updated app.py inside the active Wayland compositor!
                if install_done_file is not None:
                    install_done_file.write_text("done\n", encoding="utf-8")
                    logger.log("UPDATE_SPLASH", f"Signaled session supervisor install_done ({install_done_file})")
            else:
                relaunch_proc = _spawn_buildui(install_dir, relaunch_args, ready_file, target_display, logger)

            deadline = time.monotonic() + (30.0 if args.de_session else 25.0)
            handed_off = False
            while time.monotonic() < deadline:
                if ready_file.is_file():
                    handed_off = True
                    logger.log("UPDATE_SPLASH", f"New BuildSlateOS instance signaled ready ({ready_file})")
                    try:
                        ready_file.unlink(missing_ok=True)
                    except OSError:
                        pass
                    break
                if relaunch_proc is not None:
                    rc = relaunch_proc.poll()
                    if rc is not None and rc != 0:
                        raise RuntimeError(
                            f"Updated BuildSlateOS exited immediately with code {rc}. Check {logger.log_path} for details."
                        )
                    if rc == 0:
                        handed_off = True
                        break
                time.sleep(0.08)

            if not handed_off:
                logger.log("UPDATE_SPLASH_WARN", "Timed out waiting for ready flag; fading out splash anyway")

            ctrl.post_state(
                phase="done",
                stage_index=4,
                headline="Update Complete!",
                detail=f"Welcome to BuildSlateOS {target_display}",
                progress=1.0,
                indeterminate=False,
            )
            time.sleep(0.35)
            ctrl.fadeOutRequested.emit()
        except Exception as exc:
            err_summary = logger.log_exception("UPDATE_PIPELINE_ERROR", "BuildSlateOS update failed", exc, include_traceback=True)
            try:
                archive_path.unlink(missing_ok=True)
                shutil.rmtree(extract_dir, ignore_errors=True)
            except OSError:
                pass
            ctrl.post_state(
                phase="error",
                stage_index=0,
                headline="Update Failed",
                detail="Could not complete the update from GitHub.",
                progress=0.0,
                indeterminate=False,
                has_error=True,
                error_msg=err_summary,
            )

    threading.Thread(target=_run_update_pipeline, name="buildui-updater-worker", daemon=True).start()

    try:
        rc = int(app.exec())
        logger.log("UPDATE_SPLASH", f"Updater splash exited cleanly (rc={rc})")
        return rc
    except Exception as exc:
        err = logger.log_exception("UPDATE_SPLASH_ERROR", "Updater splash event loop crashed", exc)
        _log_stderr(err)
        return 5


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        _log_stderr(f"FATAL: {exc}\n{traceback.format_exc().strip()}")
        raise SystemExit(1)
