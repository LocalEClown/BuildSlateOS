#!/usr/bin/env python3
"""BuildSlateOS Native Linux Wayland Desktop Environment Session Supervisor.

Executed inside the Wayland compositor (kwin_wayland / cage / labwc / weston) by
/usr/local/bin/buildslateos-session.

Responsibilities:
1. Sync Wayland & desktop environment variables to D-Bus and systemd --user.
2. Ensure PipeWire/WirePlumber audio, XDG desktop portal, and a graphical PolicyKit
   authentication agent are running inside the standalone session.
3. Supervise `buildui/app.py --fullscreen --session-mode` with:
   - Clean Log Out back to SDDM / GDM login screen (`EXIT_LOGOUT = 0`)
   - In-place Shell Restart without tearing down Wayland (`EXIT_RESTART_SHELL = 41`)
   - Seamless animated GitHub Update handoff keeping Wayland alive (`EXIT_UPDATING = 45`)
   - Automatic crash recovery with rapid-crash circuit breaker (3 crashes / 15s -> exit to login)
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from buildui import PRODUCT_NAME, VERSION  # noqa: E402
from buildui.backend.system_de import (  # noqa: E402
    EXIT_LOGOUT,
    EXIT_POWEROFF,
    EXIT_REBOOT,
    EXIT_RESTART_SHELL,
    EXIT_UPDATING,
)
from buildui.backend.updater import wait_for_pid_exit  # noqa: E402
from buildui.layershell_helper import find_cached_layershell_so  # noqa: E402
from buildui.paths import BuildUILogger, get_buildui_cache_dir  # noqa: E402

POLKIT_AGENT_CANDIDATES = (
    "/usr/libexec/kf6/polkit-kde-authentication-agent-1",
    "/usr/libexec/polkit-kde-authentication-agent-1",
    "/usr/lib/polkit-kde-authentication-agent-1",
    "/usr/libexec/polkit-gnome-authentication-agent-1",
    "/usr/lib/polkit-gnome/polkit-gnome-authentication-agent-1",
    "/usr/libexec/lxqt-policykit-agent",
)

SESSION_ENV_VARS = (
    "WAYLAND_DISPLAY",
    "DISPLAY",
    "XDG_CURRENT_DESKTOP",
    "XDG_SESSION_TYPE",
    "XDG_SESSION_DESKTOP",
    "QT_QPA_PLATFORM",
    "BUILDUI_DE_SESSION",
)


def get_session_handoff_path(cache_dir: Optional[Path] = None) -> Path:
    base = Path(cache_dir) if cache_dir is not None else get_buildui_cache_dir()
    return base / "session_handoff.json"


def read_and_clear_handoff(handoff_path: Path, logger: Optional[Any] = None) -> Dict[str, Any]:
    if not handoff_path.is_file():
        return {}
    try:
        raw = json.loads(handoff_path.read_text(encoding="utf-8"))
        handoff_path.unlink(missing_ok=True)
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:
        if logger is not None:
            logger.log_exception("SESSION_WARN", f"Could not parse handoff file {handoff_path}", exc, include_traceback=False)
        try:
            handoff_path.unlink(missing_ok=True)
        except OSError:
            pass
        return {}


def _sync_session_environment(logger: BuildUILogger) -> None:
    """Export Wayland/DE variables to D-Bus and systemd user services."""
    present = [k for k in SESSION_ENV_VARS if os.environ.get(k)]
    if not present:
        return
    if shutil.which("dbus-update-activation-environment"):
        try:
            subprocess.run(
                ["dbus-update-activation-environment", "--systemd", *present],
                capture_output=True,
                text=True,
                timeout=5.0,
            )
        except Exception as exc:
            logger.log_exception("SESSION_WARN", "dbus-update-activation-environment failed", exc, include_traceback=False)
    if shutil.which("systemctl"):
        try:
            subprocess.run(
                ["systemctl", "--user", "import-environment", *present],
                capture_output=True,
                text=True,
                timeout=5.0,
            )
        except Exception as exc:
            logger.log_exception("SESSION_WARN", "systemctl --user import-environment failed", exc, include_traceback=False)


def _start_user_services(logger: BuildUILogger) -> None:
    """Ensure essential Linux DE user services (PipeWire, WirePlumber, XDG Portal) are running."""
    if not shutil.which("systemctl"):
        return
    services = (
        "pipewire.service",
        "pipewire-pulse.service",
        "wireplumber.service",
        "xdg-desktop-portal.service",
    )
    for svc in services:
        try:
            subprocess.run(
                ["systemctl", "--user", "start", svc],
                capture_output=True,
                text=True,
                timeout=4.0,
            )
        except Exception as exc:
            logger.log_exception("SESSION_WARN", f"Could not start user service {svc}", exc, include_traceback=False)


def _start_polkit_agent(logger: BuildUILogger) -> Optional[subprocess.Popen]:
    """Launch a graphical PolicyKit authentication agent so pkexec dialogs work inside the DE."""
    for candidate in POLKIT_AGENT_CANDIDATES:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            try:
                proc = subprocess.Popen(
                    [candidate],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                logger.log("SESSION", f"Started PolicyKit auth agent: {candidate} (pid={proc.pid})")
                return proc
            except Exception as exc:
                logger.log_exception("SESSION_WARN", f"Failed starting polkit agent {candidate}", exc, include_traceback=False)
    logger.log("SESSION", "No graphical PolicyKit agent binary found; pkexec will use system default if active")
    return None


def supervise_shell_loop(
    *,
    run_shell_fn: Callable[[Dict[str, str]], int],
    handoff_path: Path,
    logger: BuildUILogger,
    wait_pid_fn: Callable[[int, float], bool] = wait_for_pid_exit,
    sleep_fn: Callable[[float], None] = time.sleep,
    clock_fn: Callable[[], float] = time.monotonic,
    max_rapid_crashes: int = 3,
    rapid_window_seconds: float = 15.0,
) -> int:
    """Core deterministic DE session supervision loop."""
    crash_timestamps: List[float] = []
    extra_env: Dict[str, str] = {}

    while True:
        rc = int(run_shell_fn(dict(extra_env)))
        extra_env = {}
        handoff = read_and_clear_handoff(handoff_path, logger=logger)
        action = str(handoff.get("action") or "").strip().lower()

        if rc == EXIT_UPDATING or action == "updating":
            splash_pid = int(handoff.get("splashPid") or 0)
            install_done_file = str(handoff.get("installDoneFile") or "").strip()
            ready_file = str(handoff.get("readyFile") or "").strip()
            target_label = str(handoff.get("targetLabel") or "").strip()
            logger.log(
                "SESSION",
                f"Update handoff active (splash_pid={splash_pid}) — keeping Wayland compositor alive during update",
            )
            # Wait until updater finishes applying files (signals installDoneFile) OR exits
            if install_done_file:
                done_path = Path(install_done_file)
                deadline = clock_fn() + 180.0
                while clock_fn() < deadline:
                    if done_path.is_file():
                        logger.log("SESSION", "Updater finished installing files; relaunching updated shell behind splash")
                        try:
                            done_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        break
                    if splash_pid > 0 and wait_pid_fn(splash_pid, 0.25):
                        logger.log("SESSION", "Updater splash process exited; returning to supervised shell")
                        break
                    sleep_fn(0.15)
            elif splash_pid > 0:
                wait_pid_fn(splash_pid, 180.0)

            if ready_file:
                extra_env["BUILDUI_UPDATE_READY_FILE"] = ready_file
            if target_label:
                extra_env["BUILDUI_UPDATED_TO"] = target_label
            extra_env["BUILDUI_PRESERVE_LOG"] = "1"
            continue

        if rc == EXIT_RESTART_SHELL or action == "restart_shell":
            logger.log("SESSION", "Restarting BuildSlateOS shell inside active Wayland session")
            sleep_fn(0.2)
            continue

        if rc in (EXIT_LOGOUT, EXIT_REBOOT, EXIT_POWEROFF) or action in ("logout", "reboot", "poweroff"):
            logger.log("SESSION", f"Clean session termination requested (rc={rc}, action={action or 'logout'})")
            return 0

        # Unexpected crash -> auto-recover unless hitting rapid-crash circuit breaker
        now = clock_fn()
        crash_timestamps = [t for t in crash_timestamps if (now - t) <= rapid_window_seconds]
        crash_timestamps.append(now)
        logger.log(
            "SESSION_CRASH",
            f"BuildSlateOS shell exited unexpectedly (rc={rc}; crashes in window={len(crash_timestamps)}/{max_rapid_crashes})",
        )
        if len(crash_timestamps) >= max_rapid_crashes:
            logger.log(
                "SESSION_ABORT",
                "Too many rapid shell crashes; exiting Wayland session cleanly to login screen to avoid crash loop.",
            )
            return rc if rc != 0 else 1
        sleep_fn(0.8)


def main() -> int:
    cache_dir = get_buildui_cache_dir()
    logger = BuildUILogger(cache_dir / "session.log", reset=False)
    logger.log("SESSION", f"Starting {PRODUCT_NAME} v{VERSION} Native Wayland DE Session Supervisor")

    os.environ["BUILDUI_DE_SESSION"] = "1"
    os.environ.setdefault("XDG_CURRENT_DESKTOP", "BuildSlateOS")
    os.environ.setdefault("XDG_SESSION_DESKTOP", "BuildSlateOS")
    os.environ.setdefault("XDG_SESSION_TYPE", "wayland")
    os.environ.pop("QT_WAYLAND_SHELL_INTEGRATION", None)

    _sync_session_environment(logger)
    _start_user_services(logger)
    polkit_proc = _start_polkit_agent(logger)

    child_ref: List[Optional[subprocess.Popen]] = [None]

    def _on_term(_signum: int, _frame: Any) -> None:
        logger.log("SESSION", "Received termination signal; shutting down BuildSlateOS session cleanly")
        proc = child_ref[0]
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)

    app_script = HERE / "buildui" / "app.py"
    handoff_path = get_session_handoff_path(cache_dir)

    def _run_shell(extra_env: Dict[str, str]) -> int:
        env = dict(os.environ)
        env.update(extra_env)
        env.pop("QT_WAYLAND_SHELL_INTEGRATION", None)
        so = find_cached_layershell_so(logger=logger)
        if so:
            env["BUILDUI_LAYERSHELL_SO"] = str(so)
        cmd = [sys.executable, str(app_script), "--fullscreen", "--session-mode"]
        logger.log("SESSION", f"Launching shell: {' '.join(cmd)}")
        try:
            proc = subprocess.Popen(cmd, cwd=str(HERE), env=env)
            child_ref[0] = proc
            return int(proc.wait())
        except Exception as exc:
            logger.log_exception("SESSION_ERROR", f"Failed executing {app_script}", exc)
            return 1
        finally:
            child_ref[0] = None

    try:
        return supervise_shell_loop(
            run_shell_fn=_run_shell,
            handoff_path=handoff_path,
            logger=logger,
        )
    finally:
        if polkit_proc is not None and polkit_proc.poll() is None:
            try:
                polkit_proc.terminate()
                polkit_proc.wait(timeout=2.0)
            except Exception:
                try:
                    polkit_proc.kill()
                except Exception:
                    pass
        logger.log("SESSION", "BuildSlateOS Native Wayland DE Session ended")


if __name__ == "__main__":
    raise SystemExit(main())
