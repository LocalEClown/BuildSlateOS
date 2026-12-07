"""Native Linux Wayland Desktop Environment session inspector & safe pkexec installer.

Installs ONLY three clean, reversible system files (leaving KDE Plasma completely untouched):
  1. /usr/local/bin/buildslateos-session
  2. /usr/share/wayland-sessions/buildslateos.desktop
  3. /usr/share/applications/buildslateos.desktop

Once installed, "BuildSlateOS" appears directly in the SDDM / GDM login screen session
selector alongside Plasma (Wayland), and can be cleanly uninstalled in one click anytime.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..paths import safe_log_error

SESSION_BIN_PATH = Path("/usr/local/bin/buildslateos-session")
WAYLAND_SESSION_DESKTOP_PATH = Path("/usr/share/wayland-sessions/buildslateos.desktop")
APP_MENU_DESKTOP_PATH = Path("/usr/share/applications/buildslateos.desktop")

COMPOSITOR_PRIORITY = (
    ("kwin_wayland", "KDE KWin Wayland (Recommended — native XWayland + LayerShellQt overlay)"),
    ("cage", "Cage Kiosk Wayland Compositor"),
    ("labwc", "LabWC Stacking Wayland Compositor"),
    ("weston", "Weston Reference Wayland Compositor"),
)


def detect_available_compositors(which_fn: Any = shutil.which) -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    for binary, desc in COMPOSITOR_PRIORITY:
        path = which_fn(binary)
        if path:
            found.append({"name": binary, "path": str(path), "description": desc})
    return found


def detect_display_manager(which_fn: Any = shutil.which) -> str:
    """Detect active or installed Linux display manager (SDDM, GDM, LightDM)."""
    if which_fn("systemctl"):
        try:
            proc = subprocess.run(
                ["systemctl", "is-active", "sddm", "gdm", "lightdm"],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            lines = (proc.stdout or "").splitlines()
            for name, status in zip(("sddm", "gdm", "lightdm"), lines):
                if status.strip() == "active":
                    return name.upper()
        except Exception:
            pass
    for dm in ("sddm", "gdm", "lightdm"):
        if which_fn(dm):
            return dm.upper()
    return "Unknown"


def inspect_de_session_status(
    install_dir: Path,
    *,
    session_bin: Path = SESSION_BIN_PATH,
    wayland_desktop: Path = WAYLAND_SESSION_DESKTOP_PATH,
    app_desktop: Path = APP_MENU_DESKTOP_PATH,
    which_fn: Any = shutil.which,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """Read-only inspection of native Wayland DE session readiness & installation state."""
    install_dir = Path(install_dir).resolve()
    compositors = detect_available_compositors(which_fn=which_fn)
    preferred_comp = compositors[0]["name"] if compositors else ""
    dm = detect_display_manager(which_fn=which_fn)

    bin_exists = session_bin.is_file()
    desktop_exists = wayland_desktop.is_file()
    points_here = False
    if bin_exists:
        try:
            txt = session_bin.read_text(encoding="utf-8", errors="replace")
            points_here = str(install_dir) in txt
        except OSError as exc:
            safe_log_error(logger, "DE_INSPECT_WARN", f"Could not read {session_bin}", exc)

    installed = bool(bin_exists and desktop_exists)
    in_session = str(os.environ.get("BUILDUI_DE_SESSION", "")).strip() == "1" or (
        os.environ.get("XDG_CURRENT_DESKTOP", "").strip().lower() == "buildslateos"
    )

    tools = {
        "audio": bool(which_fn("wpctl") or which_fn("pactl")),
        "network": bool(which_fn("nmcli")),
        "bluetooth": bool(which_fn("bluetoothctl")),
        "pkexec": bool(which_fn("pkexec")),
    }

    if in_session:
        summary = f"Active Native Wayland Desktop Environment ({preferred_comp or 'Wayland'} · {dm})"
    elif installed and points_here:
        summary = f"Installed in {dm} login screen ({preferred_comp or 'Wayland'}) — log out and select 'BuildSlateOS'"
    elif installed:
        summary = f"Installed (pointing to a different folder) — reinstall to update session path"
    elif compositors:
        summary = f"Ready to install ({preferred_comp} & {dm} detected) — Plasma stays untouched"
    else:
        summary = "No supported Wayland compositor (kwin_wayland, cage, labwc, weston) detected"

    return {
        "installed": installed,
        "pointsToCurrentDir": points_here,
        "runningAsSession": in_session,
        "preferredCompositor": preferred_comp,
        "compositors": compositors,
        "displayManager": dm,
        "tools": tools,
        "files": [str(session_bin), str(wayland_desktop), str(app_desktop)],
        "installDir": str(install_dir),
        "summary": summary,
    }


def generate_session_launcher_script(install_dir: Path, python_bin: str = "/usr/bin/python3") -> str:
    """Generate the executable /usr/local/bin/buildslateos-session Wayland session script."""
    clean_dir = str(Path(install_dir).resolve())
    quoted_dir = shlex.quote(clean_dir)
    quoted_py = shlex.quote(str(python_bin or "/usr/bin/python3"))

    return f"""#!/usr/bin/env bash
# BuildSlateOS Native Linux Wayland Desktop Environment Session Launcher
# Installed by BuildSlateOS — safe to remove via Settings -> Desktop Session -> Uninstall.
set -uo pipefail

BUILDSLATE_DIR={quoted_dir}
PYTHON_BIN={quoted_py}
SUPERVISOR="$BUILDSLATE_DIR/session_supervisor.py"

if [ ! -f "$SUPERVISOR" ]; then
    echo "BuildSlateOS error: missing $SUPERVISOR" >&2
    exit 1
fi

export XDG_SESSION_TYPE="wayland"
export XDG_CURRENT_DESKTOP="BuildSlateOS"
export XDG_SESSION_DESKTOP="BuildSlateOS"
export DESKTOP_SESSION="buildslateos"
export QT_QPA_PLATFORM="wayland"
export QT_WAYLAND_DISABLE_WINDOWDECORATION="1"
export MOZ_ENABLE_WAYLAND="1"
export SDL_VIDEODRIVER="wayland,x11"
export BUILDUI_DE_SESSION="1"
export BUILDUI_INSTALL_DIR="$BUILDSLATE_DIR"
unset QT_WAYLAND_SHELL_INTEGRATION

LOG_DIR="${{XDG_CACHE_HOME:-$HOME/.cache}}/buildui"
mkdir -p "$LOG_DIR"
SESSION_LOG="$LOG_DIR/session.log"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Starting BuildSlateOS Native Wayland DE Session (dir=$BUILDSLATE_DIR)" >> "$SESSION_LOG"

# Preferred compositor: KDE KWin Wayland (native XWayland + LayerShellQt LayerOverlay support)
if command -v kwin_wayland >/dev/null 2>&1; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Launching compositor: kwin_wayland --xwayland --no-lockscreen" >> "$SESSION_LOG"
    exec kwin_wayland --xwayland --no-lockscreen --exit-with-session="$PYTHON_BIN $SUPERVISOR" >> "$SESSION_LOG" 2>&1
elif command -v cage >/dev/null 2>&1; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Launching compositor: cage" >> "$SESSION_LOG"
    exec cage -s -- "$PYTHON_BIN" "$SUPERVISOR" >> "$SESSION_LOG" 2>&1
elif command -v labwc >/dev/null 2>&1; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Launching compositor: labwc" >> "$SESSION_LOG"
    exec labwc -s "$PYTHON_BIN $SUPERVISOR" >> "$SESSION_LOG" 2>&1
elif command -v weston >/dev/null 2>&1; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Launching compositor: weston" >> "$SESSION_LOG"
    exec weston --shell=kiosk-shell.so -- "$PYTHON_BIN" "$SUPERVISOR" >> "$SESSION_LOG" 2>&1
else
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] ERROR: No supported Wayland compositor found (install kwin-wayland, cage, or labwc)." >> "$SESSION_LOG"
    exit 1
fi
"""


def generate_wayland_session_desktop(session_bin: Path = SESSION_BIN_PATH) -> str:
    """Generate /usr/share/wayland-sessions/buildslateos.desktop for SDDM / GDM."""
    bin_str = str(session_bin)
    return f"""[Desktop Entry]
Name=BuildSlateOS
Comment=Native 10-foot Linux Gaming Desktop Environment (BuildUI)
Exec={bin_str}
TryExec={bin_str}
Type=Application
DesktopNames=BuildSlateOS;KDE
Keywords=gaming;console;desktop;launcher;buildslateos;
"""


def generate_app_menu_desktop(install_dir: Path, python_bin: str = "/usr/bin/python3") -> str:
    """Generate /usr/share/applications/buildslateos.desktop for launching windowed from Plasma."""
    boot = Path(install_dir).resolve() / "bootstrap.py"
    return f"""[Desktop Entry]
Name=BuildSlateOS (Windowed)
Comment=Launch BuildSlateOS inside your current desktop
Exec={shlex.quote(python_bin)} {shlex.quote(str(boot))} --windowed
Path={Path(install_dir).resolve()}
Terminal=false
Type=Application
Categories=Game;Utility;
"""


def install_de_session(
    install_dir: Path,
    *,
    python_bin: Optional[str] = None,
    session_bin: Path = SESSION_BIN_PATH,
    wayland_desktop: Path = WAYLAND_SESSION_DESKTOP_PATH,
    app_desktop: Path = APP_MENU_DESKTOP_PATH,
    logger: Optional[Any] = None,
) -> Tuple[bool, str]:
    """Install the native Linux Wayland DE session via one pkexec prompt (or directly if root)."""
    install_dir = Path(install_dir).resolve()
    if not (install_dir / "session_supervisor.py").is_file() or not (install_dir / "buildui" / "app.py").is_file():
        return False, f"Invalid BuildSlateOS install directory: {install_dir}"

    py_path = python_bin or shutil.which("python3") or "/usr/bin/python3"
    session_script = generate_session_launcher_script(install_dir, python_bin=py_path)
    wayland_entry = generate_wayland_session_desktop(session_bin=session_bin)
    app_entry = generate_app_menu_desktop(install_dir, python_bin=py_path)

    with tempfile.TemporaryDirectory(prefix="buildslateos_de_install_") as td:
        tmp_dir = Path(td)
        src_bin = tmp_dir / "buildslateos-session"
        src_wl = tmp_dir / "buildslateos-wayland.desktop"
        src_app = tmp_dir / "buildslateos-app.desktop"
        src_bin.write_text(session_script, encoding="utf-8")
        src_wl.write_text(wayland_entry, encoding="utf-8")
        src_app.write_text(app_entry, encoding="utf-8")

        helper_sh = tmp_dir / "apply_de_install.sh"
        helper_sh.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f"install -d -m 0755 {shlex.quote(str(session_bin.parent))}\n"
            f"install -d -m 0755 {shlex.quote(str(wayland_desktop.parent))}\n"
            f"install -d -m 0755 {shlex.quote(str(app_desktop.parent))}\n"
            f"install -m 0755 {shlex.quote(str(src_bin))} {shlex.quote(str(session_bin))}\n"
            f"install -m 0644 {shlex.quote(str(src_wl))} {shlex.quote(str(wayland_desktop))}\n"
            f"install -m 0644 {shlex.quote(str(src_app))} {shlex.quote(str(app_desktop))}\n",
            encoding="utf-8",
        )
        helper_sh.chmod(0o755)

        if os.geteuid() == 0:
            cmd = ["/bin/bash", str(helper_sh)]
        else:
            pkexec = shutil.which("pkexec")
            if not pkexec:
                return False, "PolicyKit (pkexec) not found; cannot install system session files."
            cmd = [pkexec, "/bin/bash", str(helper_sh)]

        try:
            if logger is not None:
                logger.log("DE_INSTALL", f"Installing native Wayland session files -> {wayland_desktop}")
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if proc.returncode in (126, 127):
                return False, "Administrator password prompt was cancelled."
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
                safe_log_error(logger, "DE_INSTALL_ERROR", f"DE session install failed: {detail}")
                return False, f"Failed installing desktop session: {detail}"
            if logger is not None:
                logger.log("DE_INSTALL", "BuildSlateOS native Wayland desktop session installed successfully.")
            return (
                True,
                "BuildSlateOS Desktop Environment installed! Log out and pick 'BuildSlateOS' at the login screen.",
            )
        except Exception as exc:
            err = safe_log_error(logger, "DE_INSTALL_ERROR", "Exception installing desktop session", exc, include_traceback=True)
            return False, err


def uninstall_de_session(
    *,
    session_bin: Path = SESSION_BIN_PATH,
    wayland_desktop: Path = WAYLAND_SESSION_DESKTOP_PATH,
    app_desktop: Path = APP_MENU_DESKTOP_PATH,
    logger: Optional[Any] = None,
) -> Tuple[bool, str]:
    """Cleanly remove the 3 installed BuildSlateOS system session files via pkexec."""
    with tempfile.TemporaryDirectory(prefix="buildslateos_de_uninstall_") as td:
        helper_sh = Path(td) / "apply_de_uninstall.sh"
        helper_sh.write_text(
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f"rm -f {shlex.quote(str(session_bin))} {shlex.quote(str(wayland_desktop))} {shlex.quote(str(app_desktop))}\n",
            encoding="utf-8",
        )
        helper_sh.chmod(0o755)

        if os.geteuid() == 0:
            cmd = ["/bin/bash", str(helper_sh)]
        else:
            pkexec = shutil.which("pkexec")
            if not pkexec:
                return False, "PolicyKit (pkexec) not found; cannot remove system session files."
            cmd = [pkexec, "/bin/bash", str(helper_sh)]

        try:
            if logger is not None:
                logger.log("DE_INSTALL", "Removing BuildSlateOS native Wayland session files")
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if proc.returncode in (126, 127):
                return False, "Administrator password prompt was cancelled."
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
                safe_log_error(logger, "DE_INSTALL_ERROR", f"DE session uninstall failed: {detail}")
                return False, f"Failed removing desktop session: {detail}"
            if logger is not None:
                logger.log("DE_INSTALL", "BuildSlateOS native Wayland desktop session removed cleanly.")
            return True, "BuildSlateOS Desktop Environment session removed cleanly."
        except Exception as exc:
            err = safe_log_error(logger, "DE_INSTALL_ERROR", "Exception uninstalling desktop session", exc, include_traceback=True)
            return False, err
