"""Game/App launching, PID tracking, overlay pause/resume, clean quit & force close (Phase 2).

Supports:
- Steam games (Native & Proton via `steam -silent -nofriendsui -applaunch <appid>`)
- GOG & Non-Steam games added to Steam (`shortcuts.vdf` / `steam://rungameid/<gameid>`)
- Direct Heroic / GOG / Epic / Amazon Games & custom local binaries/scripts
- Native Linux Apps & Emulators (`.desktop` / Flatpak)
- Persistent-profile Cloud Web Apps (Amazon Luna, Xbox Cloud Gaming, YouTube, Twitch)
  using migrated profiles under `~/.config/buildui/`
- Safe PID pausing (`SIGSTOP`/`SIGCONT` ONLY on matched game processes, NEVER on Steam client
  or Plasma/KWin/systemd) + `atexit` guarantee
- Polite quit (`kdotool`/`wmctrl` windowclose + `SIGTERM`) with deadline -> Force Close (`SIGKILL`)
"""

from __future__ import annotations

import errno
import glob
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ..paths import safe_log_error

SIGSTOP = getattr(signal, "SIGSTOP", None)
SIGCONT = getattr(signal, "SIGCONT", None)
SIGKILL = getattr(signal, "SIGKILL", getattr(signal, "SIGTERM", 15))


PROTECTED_COMM_NAMES = {
    "systemd",
    "init",
    "kwin_wayland",
    "kwin_x11",
    "plasmashell",
    "kded6",
    "kded5",
    "ksmserver",
    "dbus-daemon",
    "dbus-broker",
    "pipewire",
    "pipewire-pulse",
    "wireplumber",
    "xwayland",
    "xdg-desktop-portal",
    "xdg-desktop-portal-kde",
    "buildui",
    "overlay_window",
    "sddm",
    "gamescope",
    "cage",
}

STEAM_CLIENT_COMM_NAMES = {
    "steam",
    "steamwebhelper",
    "steam-runtime-launcher-service",
}


def read_proc_comm(pid: int, proc_root: str = "/proc") -> str:
    try:
        return (Path(proc_root) / str(pid) / "comm").read_text(encoding="utf-8", errors="replace").strip().lower()
    except OSError:
        return ""


def read_proc_cmdline(pid: int, proc_root: str = "/proc") -> List[str]:
    try:
        raw = (Path(proc_root) / str(pid) / "cmdline").read_bytes()
        if not raw:
            return []
        return [p.decode("utf-8", "replace") for p in raw.split(b"\x00") if p]
    except OSError:
        return []


def read_proc_environ(pid: int, proc_root: str = "/proc") -> Dict[str, str]:
    try:
        raw = (Path(proc_root) / str(pid) / "environ").read_bytes()
    except OSError:
        return {}
    out: Dict[str, str] = {}
    for entry in raw.split(b"\x00"):
        if b"=" in entry:
            k, v = entry.split(b"=", 1)
            out[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return out


def read_proc_ppid(pid: int, proc_root: str = "/proc") -> int:
    try:
        stat_txt = (Path(proc_root) / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
        rparen = stat_txt.rfind(")")
        if rparen == -1:
            return 0
        after = stat_txt[rparen + 2 :].split()
        if len(after) >= 2 and after[1].isdigit():
            return int(after[1])
    except OSError:
        pass
    return 0


def read_proc_state(pid: int, proc_root: str = "/proc") -> str:
    try:
        stat_txt = (Path(proc_root) / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
        rparen = stat_txt.rfind(")")
        if rparen == -1:
            return ""
        after = stat_txt[rparen + 2 :].split()
        return after[0] if after else ""
    except OSError:
        return ""


def is_protected_pid(
    pid: int,
    *,
    extra_protected: Optional[Set[int]] = None,
    proc_root: str = "/proc",
    protect_steam_client: bool = True,
) -> bool:
    if pid <= 1:
        return True
    if pid in (os.getpid(), os.getppid()):
        return True
    if extra_protected and pid in extra_protected:
        return True
    comm = read_proc_comm(pid, proc_root=proc_root)
    if comm in PROTECTED_COMM_NAMES:
        return True
    if protect_steam_client and comm in STEAM_CLIENT_COMM_NAMES:
        return True
    return False


def collect_descendant_pids(root_pids: Iterable[int], proc_root: str = "/proc") -> Set[int]:
    roots = {int(p) for p in root_pids if int(p) > 1}
    if not roots:
        return set()
    children_of: Dict[int, List[int]] = {}
    try:
        for ent in os.scandir(proc_root):
            if not ent.name.isdigit():
                continue
            pid = int(ent.name)
            ppid = read_proc_ppid(pid, proc_root=proc_root)
            if ppid > 1:
                children_of.setdefault(ppid, []).append(pid)
    except OSError:
        return set(roots)

    found: Set[int] = set(roots)
    queue = list(roots)
    while queue:
        cur = queue.pop()
        for child in children_of.get(cur, ()):
            if child not in found:
                found.add(child)
                queue.append(child)
    return found


def parse_desktop_exec(exec_line: str) -> List[str]:
    """Strip Freedesktop %f/%F/%u/%U placeholders and split into safe argv list."""
    cleaned = re.sub(r"\s+%[a-zA-Z]", "", str(exec_line or "")).strip()
    if not cleaned:
        return []
    try:
        return shlex.split(cleaned)
    except ValueError:
        return cleaned.split()


def _detect_steam_cmd(
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    is_flatpak_fn: Optional[Callable[[str], bool]] = None,
) -> Optional[List[str]]:
    native = which_fn("steam")
    if native:
        return [native]
    if os.name == "nt":
        try:
            import winreg
            for hkey, subkey, val_name in (
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamExe"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            ):
                try:
                    with winreg.OpenKey(hkey, subkey) as key:
                        val, _ = winreg.QueryValueEx(key, val_name)
                        if val:
                            p = Path(str(val))
                            if p.is_dir() and (p / "steam.exe").is_file():
                                return [str(p / "steam.exe")]
                            if p.is_file():
                                return [str(p)]
                except OSError:
                    pass
        except ImportError:
            pass

        win_candidates = [
            Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam" / "steam.exe",
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Steam" / "steam.exe",
            Path("C:/Program Files (x86)/Steam/steam.exe"),
            Path("C:/Program Files/Steam/steam.exe"),
            Path("D:/Steam/steam.exe"),
        ]
        for wc in win_candidates:
            if wc.is_file():
                return [str(wc)]

    if which_fn("flatpak"):
        if is_flatpak_fn is None or is_flatpak_fn("com.valvesoftware.Steam"):
            return ["flatpak", "run", "com.valvesoftware.Steam"]
    return None


def clean_steam_env(base_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Strip Big Picture / Tenfoot env vars and force desktop silent mode (exact v0.5.8 port)."""
    env = dict(os.environ if base_env is None else base_env)
    for k in ("SteamTenfoot", "STEAM_GAMEPADUI", "STEAM_TENFOOT", "SteamGamepadUI"):
        env.pop(k, None)
    env["SteamTenfoot"] = "0"
    env["STEAM_GAMEPADUI"] = "0"
    return env


def is_steam_running(proc_root: str = "/proc") -> bool:
    """Return True if the Steam client process is already running."""
    if os.name == "nt":
        try:
            res = subprocess.run(["tasklist", "/FI", "IMAGENAME eq steam.exe"], capture_output=True, text=True, timeout=2)
            return "steam.exe" in (res.stdout or "").lower()
        except Exception:
            return False
    try:
        for ent in os.scandir(proc_root):
            if not ent.name.isdigit():
                continue
            pid = int(ent.name)
            comm = read_proc_comm(pid, proc_root=proc_root)
            if comm in ("steam", "steamwebhelper"):
                return True
            cmd = read_proc_cmdline(pid, proc_root=proc_root)
            if cmd and any("ubuntu12_32/steam" in a or a.endswith("/steam") for a in cmd):
                return True
    except OSError:
        pass
    return False


def find_steam_vdf_config_files(home: Optional[Path] = None) -> List[str]:
    """Locate Steam userdata `localconfig.vdf` files and `~/.steam/registry.vdf` (deduped by realpath)."""
    h = Path(home) if home is not None else Path.home()
    roots = [
        h / ".local" / "share" / "Steam",
        h / ".steam" / "steam",
        h / ".steam" / "debian-installation",
        h / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        h / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "steam",
    ]
    if os.name == "nt":
        for win_dir in (
            Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Steam",
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Steam",
            Path("C:/Program Files (x86)/Steam"),
            Path("C:/Program Files/Steam"),
            Path("D:/Steam"),
        ):
            if win_dir.is_dir():
                roots.append(win_dir)
    seen_real: Set[str] = set()
    files: List[str] = []
    for root in roots:
        if not root.is_dir():
            continue
        for lc in sorted(glob.glob(str(root / "userdata" / "*" / "config" / "localconfig.vdf"))):
            rp = os.path.realpath(lc)
            if os.path.isfile(lc) and rp not in seen_real:
                seen_real.add(rp)
                files.append(lc)
    for reg in (
        h / ".steam" / "registry.vdf",
        h / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "registry.vdf",
    ):
        if reg.is_file():
            rp = os.path.realpath(str(reg))
            if rp not in seen_real:
                seen_real.add(rp)
                files.append(str(reg))
    return files


def inspect_steam_silent_config(
    home: Optional[Path] = None,
    *,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    is_flatpak_fn: Optional[Callable[[str], bool]] = None,
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    """Read-only check of Steam config files for Big Picture startup or non-minimized start (v0.5.8 port)."""
    try:
        files = find_steam_vdf_config_files(home=home)
        steam_found = bool(_detect_steam_cmd(which_fn=which_fn, is_flatpak_fn=is_flatpak_fn))
    except Exception as exc:
        safe_log_error(logger, "STEAM_CONFIG_ERROR", "Failed locating Steam config files", exc)
        return {
            "steamFound": False,
            "needsSilentConfig": False,
            "bigPictureStartup": False,
            "startMinimized": True,
            "files": [],
        }
    if not files:
        return {
            "steamFound": steam_found,
            "needsSilentConfig": False,
            "bigPictureStartup": False,
            "startMinimized": True,
            "files": [],
        }
    bp_on = False
    min_ok = True
    needs_patch = False
    for fp in files:
        try:
            txt = Path(fp).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            safe_log_error(logger, "STEAM_CONFIG_ERROR", f"Failed reading Steam config {fp}", exc)
            continue
        if not txt.strip():
            continue
        if re.search(r'"StartupMode"\s*"1"', txt, re.I) or re.search(r'"BigPictureInForeground"\s*"1"', txt, re.I):
            bp_on = True
            needs_patch = True
        if re.search(r'"StartMinimized"\s*"0"', txt, re.I):
            min_ok = False
            needs_patch = True
        if fp.endswith("localconfig.vdf") and not re.search(r'"StartMinimized"\s*"1"', txt, re.I):
            min_ok = False
            needs_patch = True
    return {
        "steamFound": True,
        "needsSilentConfig": needs_patch,
        "bigPictureStartup": bp_on,
        "startMinimized": min_ok and not bp_on,
        "files": files,
    }


def apply_steam_silent_config(
    home: Optional[Path] = None,
    *,
    logger: Optional[Any] = None,
) -> Tuple[bool, str, List[str], List[str]]:
    """Back up and update Steam VDF config files to turn off Big Picture startup and enable StartMinimized.

    MUST ONLY be called after explicit user permission!
    Returns `(ok, message, patched_files, backup_files)`.
    """
    try:
        files = find_steam_vdf_config_files(home=home)
    except Exception as exc:
        err = safe_log_error(logger, "STEAM_CONFIG_ERROR", "Failed discovering Steam config files", exc)
        return False, err, [], []
    if not files:
        return False, "No Steam configuration files found yet — sign into Steam once first.", [], []
    patched: List[str] = []
    backups: List[str] = []
    errors: List[str] = []
    for fp in files:
        tmp = fp + ".buildui.tmp"
        try:
            txt = Path(fp).read_text(encoding="utf-8", errors="replace")
            if not txt.strip():
                continue
            orig = txt
            txt = re.sub(r'("StartupMode"\s*)"1"', r'\1"0"', txt, flags=re.I)
            txt = re.sub(r'("BigPictureInForeground"\s*)"1"', r'\1"0"', txt, flags=re.I)
            if re.search(r'"StartMinimized"\s*"[^"]*"', txt, re.I):
                txt = re.sub(r'("StartMinimized"\s*)"[^"]*"', r'\1"1"', txt, flags=re.I)
            elif re.search(r'"Steam"\s*\{', txt, re.I):
                txt = re.sub(r'("Steam"\s*\{)', r'\1\n\t\t"StartMinimized"\t\t"1"', txt, count=1, flags=re.I)
            if txt != orig:
                bak = fp + ".buildui-backup.vdf"
                if not os.path.exists(bak):
                    shutil.copy2(fp, bak)
                backups.append(bak)
                Path(tmp).write_text(txt, encoding="utf-8")
                os.replace(tmp, fp)
                patched.append(fp)
        except Exception as exc:
            errors.append(f"{fp}: {exc}")
            safe_log_error(
                logger,
                "STEAM_CONFIG_ERROR",
                f"Failed updating Steam config {fp}",
                exc,
                include_traceback=True,
            )
            try:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass
            continue
    if patched:
        msg = (
            f"Updated {len(patched)} Steam config file(s) to disable Big Picture startup "
            f"and enable Start Minimized (backups saved as *.buildui-backup.vdf)."
        )
        if errors:
            msg += f" ({len(errors)} file(s) had errors — see log)"
    elif errors:
        return False, f"Failed to update Steam config files: {errors[0]}", patched, backups
    else:
        msg = "Steam is already configured to start minimized without Big Picture."
    return True, msg, patched, backups


def _qdbus_bin() -> Optional[Tuple[str, str]]:
    for cand in ("qdbus6", "qdbus-qt6", "qdbus"):
        p = shutil.which(cand)
        if p:
            return ("qdbus", p)
    g = shutil.which("gdbus")
    if g:
        return ("gdbus", g)
    return None


def _kwin_run_script(js_source: str, *, logger: Optional[Any] = None) -> bool:
    """Run a transient KWin JS snippet over D-Bus on KDE Plasma Wayland/X11 (exact v0.5.8 port)."""
    cli = _qdbus_bin()
    if not cli:
        return False
    mode, bin_path = cli
    fd: Optional[int] = None
    tmp_path: Optional[str] = None
    plugin_name = f"buildui_steam_guard_{int(time.monotonic() * 1000)}"
    try:
        fd, tmp_path = tempfile.mkstemp(prefix="buildui_kwin_", suffix=".js", text=True)
        os.write(fd, js_source.encode("utf-8"))
        os.close(fd)
        fd = None
        if mode == "qdbus":
            r = subprocess.run(
                [bin_path, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", tmp_path, plugin_name],
                capture_output=True,
                text=True,
                timeout=1.8,
            )
            sid = (r.stdout or "").strip()
            if not sid.isdigit():
                return False
            subprocess.run([bin_path, "org.kde.KWin", f"/{sid}", "org.kde.kwin.Script.run"], capture_output=True, timeout=1.5)
            subprocess.run([bin_path, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", plugin_name], capture_output=True, timeout=1.5)
            return True
        r = subprocess.run(
            [
                bin_path,
                "call",
                "--session",
                "--dest",
                "org.kde.KWin",
                "--object-path",
                "/Scripting",
                "--method",
                "org.kde.kwin.Scripting.loadScript",
                tmp_path,
                plugin_name,
            ],
            capture_output=True,
            text=True,
            timeout=1.8,
        )
        m = re.search(r"(\d+)", r.stdout or "")
        if not m:
            return False
        sid = m.group(1)
        subprocess.run(
            [bin_path, "call", "--session", "--dest", "org.kde.KWin", "--object-path", f"/{sid}", "--method", "org.kde.kwin.Script.run"],
            capture_output=True,
            timeout=1.5,
        )
        subprocess.run(
            [bin_path, "call", "--session", "--dest", "org.kde.KWin", "--object-path", "/Scripting", "--method", "org.kde.kwin.Scripting.unloadScript", plugin_name],
            capture_output=True,
            timeout=1.5,
        )
        return True
    except Exception as exc:
        safe_log_error(logger, "KWIN_SCRIPT_ERROR", f"KWin D-Bus script failed ({mode})", exc)
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def is_steam_auxiliary_window(caption: str = "", res_class: str = "", res_name: str = "") -> bool:
    """Identify Steam client / Big Picture / 'Launching...' windows while NEVER matching games or BuildSlateOS."""
    cap = str(caption or "").strip().lower()
    rcls = str(res_class or "").strip().lower()
    rnam = str(res_name or "").strip().lower()
    blob = f"{cap} {rcls} {rnam}"
    if "buildslateos" in blob or "couch launcher" in blob:
        return False
    if re.search(r"steam_app_\d+", blob):
        return False
    if "big picture" in cap:
        return True
    if rcls in ("steam", "steamwebhelper") or rnam in ("steam", "steamwebhelper"):
        return True
    if cap == "steam" or cap.startswith(("launching ", "opening ", "preparing to launch", "steam -", "friends list", "special offers")):
        return True
    if "steam" in (rcls + rnam) and any(k in cap for k in ("launching", "opening", "updating", "validating", "steam")):
        return True
    return False


def minimize_steam_windows(*, logger: Optional[Any] = None) -> bool:
    """Minimize or hide stray Steam / Big Picture windows without touching games or BuildSlateOS (v0.5.8 port)."""
    did = False
    try:
        if shutil.which("kdotool"):
            for flag, val in (("--class", "steam"), ("--class", "steamwebhelper"), ("--name", "Steam"), ("--name", "Big Picture")):
                r = subprocess.run(["kdotool", "search", flag, val], capture_output=True, text=True, timeout=1.5)
                for wid in (r.stdout or "").splitlines():
                    w = wid.strip()
                    if not w:
                        continue
                    wname = ""
                    try:
                        wname = subprocess.run(["kdotool", "getwindowname", w], capture_output=True, text=True, timeout=1.0).stdout.strip()
                    except Exception as exc:
                        safe_log_error(logger, "STEAM_GUARD_WARN", f"kdotool getwindowname failed for {w}", exc)
                    wlow = wname.lower()
                    if "buildslateos" in wlow or "couch launcher" in wlow or re.search(r"steam_app_\d+", wlow):
                        continue
                    if "big picture" in wlow:
                        subprocess.run(["kdotool", "windowclose", w], capture_output=True, timeout=1.5)
                    subprocess.run(["kdotool", "windowminimize", w], capture_output=True, timeout=1.5)
                    did = True
            if did:
                return True

        if shutil.which("wmctrl"):
            r = subprocess.run(["wmctrl", "-lpx"], capture_output=True, text=True, timeout=1.5)
            for ln in (r.stdout or "").splitlines():
                parts = ln.split(None, 5)
                if len(parts) < 6:
                    continue
                wid, wclass, wtitle = parts[0], parts[3], parts[5].strip()
                if "big picture" in wtitle.lower():
                    subprocess.run(["wmctrl", "-ic", wid], capture_output=True, timeout=1.5)
                    did = True
                elif is_steam_auxiliary_window(wtitle, wclass, wclass):
                    subprocess.run(["wmctrl", "-i", "-r", wid, "-b", "add,hidden"], capture_output=True, timeout=1.5)
                    did = True
            if did:
                return True

        js_min_steam = (
            "var wins = workspace.windowList ? workspace.windowList() : workspace.clientList();\n"
            "for (var i = 0; i < wins.length; i++) {\n"
            "  var w = wins[i];\n"
            "  var cap = String(w.caption || '').toLowerCase();\n"
            "  var rcls = String(w.resourceClass || '').toLowerCase();\n"
            "  var rnam = String(w.resourceName || '').toLowerCase();\n"
            "  if (cap.indexOf('buildslateos') !== -1 || cap.indexOf('couch launcher') !== -1) continue;\n"
            "  if (/steam_app_\\d+/.test(rcls + ' ' + rnam)) continue;\n"
            "  if (cap.indexOf('big picture') !== -1) {\n"
            "    try { w.fullScreen = false; } catch (e) {}\n"
            "    try { w.closeWindow(); } catch (e) {}\n"
            "    try { w.minimized = true; } catch (e) {}\n"
            "    continue;\n"
            "  }\n"
            "  var isAux = (rcls === 'steam' || rcls === 'steamwebhelper' || rnam === 'steam' || rnam === 'steamwebhelper' || cap === 'steam' || cap.indexOf('launching ') === 0 || cap.indexOf('opening ') === 0 || cap.indexOf('preparing to launch') === 0 || cap === 'friends list' || cap === 'special offers');\n"
            "  if (isAux) {\n"
            "    try { w.fullScreen = false; } catch (e) {}\n"
            "    try { w.minimized = true; } catch (e) {}\n"
            "  }\n"
            "}\n"
        )
        return _kwin_run_script(js_min_steam, logger=logger)
    except Exception as exc:
        safe_log_error(logger, "STEAM_GUARD_ERROR", "Failed minimizing stray Steam windows", exc)
        return False


def suppress_steam_windows_async(duration_s: float = 16.0, logger: Optional[Any] = None) -> None:
    """Background guard thread that minimizes/hides stray Steam or Big Picture windows after boot/launch."""
    def _worker() -> None:
        try:
            deadline = time.monotonic() + max(2.0, float(duration_s))
            minimized_any = False
            step = 0
            while time.monotonic() < deadline:
                if minimize_steam_windows(logger=logger):
                    if not minimized_any and logger is not None:
                        try:
                            logger.log("STEAM_GUARD", "Minimized/hid stray Steam window cleanly")
                        except Exception:
                            pass
                    minimized_any = True
                step += 1
                time.sleep(0.40 if step < 12 else 0.75)
        except Exception as exc:
            safe_log_error(logger, "STEAM_GUARD_ERROR", "Steam window suppression thread failed", exc, include_traceback=True)

    threading.Thread(target=_worker, name="buildui-steam-guard", daemon=True).start()


def start_steam_silent_background(
    *,
    logger: Optional[Any] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    is_flatpak_fn: Optional[Callable[[str], bool]] = None,
    popen_fn: Callable[..., Any] = subprocess.Popen,
) -> Tuple[bool, str]:
    """Start Steam silently in the background (`-silent -nofriendsui -no-browser`) if installed & not running."""
    base = _detect_steam_cmd(which_fn=which_fn, is_flatpak_fn=is_flatpak_fn)
    if not base:
        return False, "Steam executable not found"
    if is_steam_running():
        return False, "Steam is already running"
    argv = base + ["-silent", "-nofriendsui", "-no-browser"]
    if logger is not None:
        try:
            logger.log("STEAM", f"Starting Steam silently in background: {argv}")
        except Exception:
            pass
    try:
        popen_fn(
            argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=clean_steam_env(),
        )
        suppress_steam_windows_async(duration_s=18.0, logger=logger)
        return True, "Started Steam silently in the background"
    except Exception as exc:
        safe_log_error(logger, "STEAM_ERROR", "Failed to start Steam silently", exc, include_traceback=True)
        return False, f"Failed to start Steam silently: {exc}"


def _detect_chromium_browser(
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    is_flatpak_fn: Optional[Callable[[str], bool]] = None,
) -> Tuple[Optional[List[str]], bool]:
    if os.name == "nt":
        win_candidates = [
            Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        ]
        for wc in win_candidates:
            if wc.is_file():
                return [str(wc)], False

    for cand in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "microsoft-edge-stable",
        "microsoft-edge",
        "msedge",
        "chrome",
        "brave-browser",
    ):
        hit = which_fn(cand)
        if hit:
            return [hit], False
    if which_fn("flatpak"):
        for fp_id in ("com.google.Chrome", "org.chromium.Chromium", "com.microsoft.Edge", "com.brave.Browser"):
            if is_flatpak_fn is None or is_flatpak_fn(fp_id):
                return ["flatpak", "run", fp_id], True
    return None, False


def _cloud_profile_slug(item: Dict[str, Any], url: str) -> str:
    low_url = str(url or "").lower()
    iid = str(item.get("id") or "").lower()
    if item.get("cloudProfile"):
        return re.sub(r"[^a-z0-9_-]+", "", str(item["cloudProfile"]).lower()) or "cloud"
    if "luna.amazon" in low_url or "luna" in iid:
        return "luna"
    if "xbox.com" in low_url or "xbox" in iid:
        return "xbox"
    if "youtube.com" in low_url or "youtube" in iid:
        return "youtube"
    if "twitch.tv" in low_url or "twitch" in iid:
        return "twitch"
    return re.sub(r"[^a-z0-9_-]+", "", iid.replace("app-", "")) or "cloud"


def _match_tokens_for_item(item: Dict[str, Any]) -> List[str]:
    tokens: List[str] = []
    for raw in (item.get("exe"), item.get("startdir"), item.get("installdir"), item.get("path"), item.get("title")):
        s = str(raw or "").strip().strip('"').strip("'")
        if not s:
            continue
        base = os.path.basename(s.rstrip("/")) if ("/" in s or "\\" in s) else s
        low = base.lower()
        if len(low) >= 4 and low not in ("sh", "bash", "python", "python3", "wine", "flatpak", "steam"):
            if low not in tokens:
                tokens.append(low)
            stem = os.path.splitext(low)[0]
            if len(stem) >= 4 and stem not in tokens:
                tokens.append(stem)
    return tokens


@dataclass
class LaunchSpec:
    ok: bool
    argv: List[str] = field(default_factory=list)
    cwd: Optional[str] = None
    env: Dict[str, str] = field(default_factory=dict)
    kind: str = "native"  # "steam" | "steam_shortcut" | "storefront" | "cloud_webapp" | "native"
    needs_steam: bool = False
    is_cloud_webapp: bool = False
    can_pause: bool = True
    appid: str = ""
    profile_dir: str = ""
    match_tokens: List[str] = field(default_factory=list)
    error: str = ""


def build_launch_spec(
    item: Dict[str, Any],
    config_dir: Path,
    *,
    home: Optional[Path] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    exists_fn: Callable[[str], bool] = os.path.exists,
    isfile_fn: Callable[[str], bool] = os.path.isfile,
    is_flatpak_fn: Optional[Callable[[str], bool]] = None,
    flatpak_check_installed: bool = True,
    logger: Optional[Any] = None,
) -> LaunchSpec:
    """Resolve an exact, platform-tested launch specification for any library item."""
    try:
        return _build_launch_spec_inner(
            item,
            config_dir,
            home=home,
            which_fn=which_fn,
            exists_fn=exists_fn,
            isfile_fn=isfile_fn,
            is_flatpak_fn=is_flatpak_fn,
            flatpak_check_installed=flatpak_check_installed,
            logger=logger,
        )
    except Exception as exc:
        title = str(item.get("title") or item.get("id") or "Game") if isinstance(item, dict) else "Game"
        err = safe_log_error(
            logger,
            "LAUNCH_SPEC_ERROR",
            f"Failed resolving launch spec for '{title}'",
            exc,
            include_traceback=True,
        )
        return LaunchSpec(ok=False, error=err)


def _build_launch_spec_inner(
    item: Dict[str, Any],
    config_dir: Path,
    *,
    home: Optional[Path] = None,
    which_fn: Callable[[str], Optional[str]] = shutil.which,
    exists_fn: Callable[[str], bool] = os.path.exists,
    isfile_fn: Callable[[str], bool] = os.path.isfile,
    is_flatpak_fn: Optional[Callable[[str], bool]] = None,
    flatpak_check_installed: bool = True,
    logger: Optional[Any] = None,
) -> LaunchSpec:
    if not isinstance(item, dict):
        return LaunchSpec(ok=False, error="Invalid library item payload.")
    h = home or Path.home()
    iid = str(item.get("id") or "").strip()
    title = str(item.get("title") or iid or "Game").strip()
    source = str(item.get("source") or "").strip()
    target = str(item.get("launchTarget") or "").strip()
    raw_url = str(item.get("url") or (target if target.startswith(("http://", "https://")) else "")).strip()
    appid = str(item.get("appid") or "").strip()
    tokens = _match_tokens_for_item(item)

    if is_flatpak_fn is None and flatpak_check_installed and which_fn("flatpak"):
        def _real_fp_installed(fp_id: str) -> bool:
            try:
                r = subprocess.run(["flatpak", "info", fp_id], capture_output=True, timeout=2)
                return r.returncode == 0
            except Exception:
                return False
        is_flatpak_fn = _real_fp_installed

    # 1. Steam Native / Proton Game (`steam-<appid>`)
    if iid.startswith("steam-") or (source == "Steam" and appid.isdigit() and not target.startswith("steam://rungameid/")):
        if not appid and iid.startswith("steam-"):
            appid = iid.split("-", 1)[1]
        steam_cmd = _detect_steam_cmd(which_fn=which_fn, is_flatpak_fn=is_flatpak_fn)
        if not steam_cmd:
            return LaunchSpec(ok=False, error="Steam executable was not found on this PC.")
        return LaunchSpec(
            ok=True,
            argv=steam_cmd + ["-silent", "-nofriendsui", "-applaunch", str(appid)],
            env={"SteamTenfoot": "0", "STEAM_GAMEPADUI": "0"},
            kind="steam",
            needs_steam=True,
            can_pause=True,
            appid=str(appid),
            match_tokens=tokens,
        )

    # 2. Non-Steam / GOG shortcut added to Steam (`shortcuts.vdf`)
    if iid.startswith("shortcut-") or target.startswith("steam://rungameid/"):
        steam_cmd = _detect_steam_cmd(which_fn=which_fn, is_flatpak_fn=is_flatpak_fn)
        if not steam_cmd:
            return LaunchSpec(ok=False, error="Steam executable is required to launch this Steam shortcut.")
        uri = target if target.startswith("steam://") else f"steam://rungameid/{appid}"
        return LaunchSpec(
            ok=True,
            argv=steam_cmd + ["-silent", "-nofriendsui", uri],
            env={"SteamTenfoot": "0", "STEAM_GAMEPADUI": "0"},
            kind="steam_shortcut",
            needs_steam=True,
            can_pause=True,
            appid=appid,
            match_tokens=tokens,
        )

    # 3. Cloud Web Apps (Amazon Luna, Xbox Cloud Gaming, YouTube TV, Twitch, HTTP URLs)
    if raw_url.startswith(("http://", "https://")):
        slug = _cloud_profile_slug(item, raw_url)
        # Reuse migrated `webapp-profile` if user already signed in there and has no separate cloud-profile-* yet
        cloud_prof = Path(config_dir) / f"cloud-profile-{slug}"
        legacy_webapp_prof = Path(config_dir) / "webapp-profile"
        if not cloud_prof.is_dir() and legacy_webapp_prof.is_dir() and slug in ("youtube", "twitch"):
            prof_dir = str(legacy_webapp_prof)
        else:
            cloud_prof.mkdir(parents=True, exist_ok=True)
            prof_dir = str(cloud_prof)

        is_luna = "luna.amazon" in raw_url.lower() or slug == "luna"
        browser_cmd, is_fp = _detect_chromium_browser(which_fn=which_fn, is_flatpak_fn=is_flatpak_fn)
        if browser_cmd:
            flags = [
                "--kiosk",
                "--new-window",
                f"--app={raw_url}",
                f"--user-data-dir={prof_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--autoplay-policy=no-user-gesture-required",
                "--disable-infobars",
                "--enable-features=VaapiVideoDecoder,VaapiIgnoreDriverChecks",
                "--disable-features=HardwareMediaKeyHandling,AndroidUnknownGamepadExtraAxes",
                "--enable-gamepad-extensions",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
            ]
            if os.name != "nt":
                uinput_ok = exists_fn("/dev/uinput") and os.access("/dev/uinput", os.W_OK)
                ozone_flag = "--ozone-platform-hint=auto" if uinput_ok else "--ozone-platform=x11"
                flags.append(ozone_flag)
            ua = str(item.get("ua") or "").strip()
            if not ua and is_luna:
                ua = (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
                )
            if ua:
                flags.append(f"--user-agent={ua}")
            if is_fp:
                # browser_cmd is ["flatpak", "run", "<id>"]
                fp_prefix = [
                    "flatpak",
                    "run",
                    "--device=all",
                    "--filesystem=/run/udev:ro",
                    "--filesystem=/dev/input:ro",
                    f"--filesystem={prof_dir}:create",
                    "--socket=wayland",
                    "--socket=x11",
                    "--share=ipc",
                ]
                argv = fp_prefix + browser_cmd[2:] + flags
            else:
                argv = browser_cmd + flags
            return LaunchSpec(
                ok=True,
                argv=argv,
                kind="cloud_webapp",
                is_cloud_webapp=True,
                can_pause=False,  # WebRTC should not be SIGSTOPped; evdev EVIOCGRAB blocks controller cleanly
                profile_dir=prof_dir,
                match_tokens=[f"--user-data-dir={prof_dir}", slug] + tokens,
            )

        ff = which_fn("firefox")
        if ff:
            return LaunchSpec(
                ok=True,
                argv=[ff, "--kiosk", "--no-remote", "--profile", prof_dir, raw_url],
                kind="cloud_webapp",
                is_cloud_webapp=True,
                can_pause=False,
                profile_dir=prof_dir,
                match_tokens=[prof_dir, slug] + tokens,
            )

        xdg = which_fn("xdg-open")
        if xdg:
            return LaunchSpec(
                ok=True,
                argv=[xdg, raw_url],
                kind="cloud_webapp",
                is_cloud_webapp=True,
                can_pause=False,
                profile_dir=prof_dir,
                match_tokens=tokens,
            )
        return LaunchSpec(ok=False, error=f"No Chromium, Firefox, or xdg-open browser found to open {title}.")

    # 4. Explicit argv array (from custom_games or migrated apps)
    raw_argv = item.get("argv")
    if isinstance(raw_argv, list) and raw_argv:
        argv_list = [str(x) for x in raw_argv if str(x)]
        if argv_list:
            return LaunchSpec(
                ok=True,
                argv=argv_list,
                cwd=str(item.get("cwd") or "") or None,
                kind="native",
                can_pause=True,
                match_tokens=tokens,
            )

    # 5. Direct Heroic / GOG / Epic / Amazon Games or Local Executable Path
    path_cand = str(item.get("path") or "").strip()
    if path_cand and not path_cand.endswith(".desktop") and isfile_fn(path_cand):
        cwd = os.path.dirname(path_cand)
        if path_cand.lower().endswith(".exe"):
            runner = which_fn("umu-run") or which_fn("wine")
            if runner:
                return LaunchSpec(
                    ok=True,
                    argv=[runner, path_cand],
                    cwd=cwd,
                    kind="storefront",
                    can_pause=True,
                    match_tokens=tokens,
                )
        elif os.access(path_cand, os.X_OK):
            return LaunchSpec(
                ok=True,
                argv=[path_cand],
                cwd=cwd,
                kind="storefront",
                can_pause=True,
                match_tokens=tokens,
            )
        else:
            return LaunchSpec(
                ok=True,
                argv=["bash", path_cand],
                cwd=cwd,
                kind="storefront",
                can_pause=True,
                match_tokens=tokens,
            )

    store_app = str(item.get("storeApp") or "").strip()
    if source in ("GOG", "Epic", "Amazon Games"):
        heroic_bin = which_fn("heroic")
        if not heroic_bin and which_fn("flatpak"):
            if is_flatpak_fn is None or is_flatpak_fn("com.heroicgameslauncher.hgl"):
                heroic_cmd = ["flatpak", "run", "com.heroicgameslauncher.hgl"]
            else:
                heroic_cmd = None
        else:
            heroic_cmd = [heroic_bin] if heroic_bin else None

        if heroic_cmd and store_app:
            return LaunchSpec(
                ok=True,
                argv=heroic_cmd + ["--no-gui", "launch", store_app],
                kind="storefront",
                can_pause=True,
                match_tokens=tokens,
            )

        # CLI runner fallback (`legendary launch <app>`, `gogdl launch ...`, `nile launch <id>`)
        parts = parse_desktop_exec(target)
        if parts and parts[0] in ("legendary", "gogdl", "nile"):
            cli = which_fn(parts[0])
            if cli:
                return LaunchSpec(
                    ok=True,
                    argv=[cli] + parts[1:],
                    kind="storefront",
                    can_pause=True,
                    match_tokens=tokens,
                )
            if parts[0] == "gogdl" and heroic_cmd and len(parts) >= 3:
                return LaunchSpec(
                    ok=True,
                    argv=heroic_cmd + ["--no-gui", "launch", parts[2]],
                    kind="storefront",
                    can_pause=True,
                    match_tokens=tokens,
                )
        if heroic_cmd and path_cand and os.path.isdir(path_cand):
            # Look inside GOG install directory for `start.sh` or `.exe`
            start_sh = os.path.join(path_cand, "start.sh")
            if isfile_fn(start_sh):
                return LaunchSpec(
                    ok=True,
                    argv=["bash", start_sh],
                    cwd=path_cand,
                    kind="storefront",
                    can_pause=True,
                    match_tokens=tokens,
                )

    # 6. Native .desktop / Emulator / Command Target
    desktop_file = str(item.get("desktopFile") or (path_cand if path_cand.endswith(".desktop") else "")).strip()
    if not target and desktop_file and isfile_fn(desktop_file):
        try:
            txt = Path(desktop_file).read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^Exec=(.+)$", txt, re.M)
            if m:
                target = m.group(1)
        except OSError as exc:
            safe_log_error(logger, "DESKTOP_PARSE_ERROR", f"Failed reading desktop file {desktop_file}", exc)

    parsed_cmd = parse_desktop_exec(target)
    if parsed_cmd:
        bin_name = parsed_cmd[0]
        if os.path.isabs(bin_name) and isfile_fn(bin_name):
            return LaunchSpec(
                ok=True,
                argv=parsed_cmd,
                kind="native",
                can_pause=True,
                match_tokens=tokens,
            )
        resolved = which_fn(bin_name)
        if resolved:
            return LaunchSpec(
                ok=True,
                argv=[resolved] + parsed_cmd[1:],
                kind="native",
                can_pause=True,
                match_tokens=tokens,
            )

    if target.startswith(("steam://", "heroic://", "xdg://")):
        xdg = which_fn("xdg-open")
        if xdg:
            return LaunchSpec(
                ok=True,
                argv=[xdg, target],
                kind="native",
                can_pause=True,
                match_tokens=tokens,
            )

    return LaunchSpec(
        ok=False,
        error=f"Could not resolve a runnable executable or client for '{title}' ({source or 'Local'}).",
    )


def discover_matching_pids(
    spec: LaunchSpec,
    *,
    spawned_pid: Optional[int] = None,
    proc_root: str = "/proc",
) -> Set[int]:
    """Find active game/app PIDs safely without ever returning protected system or Steam client PIDs."""
    found: Set[int] = set()

    if spawned_pid and spawned_pid > 1 and (Path(proc_root) / str(spawned_pid)).is_dir():
        desc = collect_descendant_pids([spawned_pid], proc_root=proc_root)
        for p in desc:
            if not is_protected_pid(p, proc_root=proc_root, protect_steam_client=spec.needs_steam):
                found.add(p)

    # Also match Steam `SteamAppId=<id>` / shortcut tokens / webapp `--user-data-dir=...`
    try:
        entries = list(os.scandir(proc_root))
    except OSError:
        return found

    for ent in entries:
        if not ent.name.isdigit():
            continue
        pid = int(ent.name)
        if is_protected_pid(pid, proc_root=proc_root, protect_steam_client=spec.needs_steam):
            continue

        if spec.appid:
            env = read_proc_environ(pid, proc_root=proc_root)
            if env.get("SteamAppId") == spec.appid or env.get("SteamGameId") == spec.appid:
                found.add(pid)
                continue

        cmdline = " ".join(read_proc_cmdline(pid, proc_root=proc_root)).lower()
        if not cmdline:
            continue
        if spec.profile_dir and spec.profile_dir.lower() in cmdline:
            found.add(pid)
            continue
        if spec.match_tokens and any(tok in cmdline for tok in spec.match_tokens):
            found.add(pid)

    if found:
        # Include Wine / Proton siblings sharing the same WINEPREFIX or SteamAppId/SteamGameId
        wine_prefixes: Set[str] = set()
        steam_ids: Set[str] = set()
        for pid in list(found):
            env = read_proc_environ(pid, proc_root=proc_root)
            wp = env.get("WINEPREFIX", "").strip()
            if wp:
                wine_prefixes.add(wp)
            for key in ("SteamAppId", "SteamGameId"):
                val = env.get(key, "").strip()
                if val and val != "0":
                    steam_ids.add(val)

        if wine_prefixes or steam_ids:
            for ent in entries:
                if not ent.name.isdigit():
                    continue
                pid = int(ent.name)
                if pid in found or is_protected_pid(pid, proc_root=proc_root, protect_steam_client=spec.needs_steam):
                    continue
                env = read_proc_environ(pid, proc_root=proc_root)
                wp = env.get("WINEPREFIX", "").strip()
                if wp and wp in wine_prefixes:
                    found.add(pid)
                    continue
                if env.get("SteamAppId") in steam_ids or env.get("SteamGameId") in steam_ids:
                    found.add(pid)

        for p in collect_descendant_pids(found, proc_root=proc_root):
            if not is_protected_pid(p, proc_root=proc_root, protect_steam_client=spec.needs_steam):
                found.add(p)

    return found


def resume_orphaned_paused_games(
    paused_store_path: Path,
    *,
    proc_root: str = "/proc",
    kill_fn: Callable[[int, int], None] = os.kill,
    logger: Optional[Any] = None,
) -> int:
    """On launcher start, send SIGCONT to any game processes left SIGSTOPped by a previous session."""
    path = Path(paused_store_path)
    if not path.is_file():
        return 0
    if SIGCONT is None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return 0
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        safe_log_error(logger, "RESUME_ORPHAN_ERROR", f"Corrupt paused PID store {path} (removing)", exc)
        try:
            path.unlink(missing_ok=True)
        except OSError as unlink_exc:
            safe_log_error(logger, "RESUME_ORPHAN_ERROR", f"Failed removing corrupt {path}", unlink_exc)
        return 0

    entries = raw.get("pids") if isinstance(raw, dict) else raw
    resumed = 0
    if isinstance(entries, list):
        for ent in entries:
            try:
                if isinstance(ent, dict):
                    pid = int(ent.get("pid") or 0)
                    expected_comm = str(ent.get("comm") or "").strip().lower()
                elif isinstance(ent, int):
                    pid = ent
                    expected_comm = ""
                else:
                    continue
                if pid <= 1 or not (Path(proc_root) / str(pid)).is_dir():
                    continue
                if is_protected_pid(pid, proc_root=proc_root, protect_steam_client=True):
                    continue
                actual_comm = read_proc_comm(pid, proc_root=proc_root)
                if expected_comm and actual_comm and actual_comm != expected_comm:
                    continue
                kill_fn(pid, signal.SIGCONT)
                resumed += 1
            except OSError as exc:
                if exc.errno != errno.ESRCH:
                    safe_log_error(logger, "RESUME_ORPHAN_ERROR", f"SIGCONT failed for orphaned pid={ent}", exc)
            except Exception as exc:
                safe_log_error(logger, "RESUME_ORPHAN_ERROR", f"Invalid orphaned PID entry {ent!r}", exc)
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        safe_log_error(logger, "RESUME_ORPHAN_ERROR", f"Failed cleaning up {path}", exc)
    if resumed and logger:
        logger.log("RESUME_ORPHAN", f"Resumed {resumed} orphaned paused game process(es) from {path.name}")
    return resumed


class GameProcessSession:
    """Manages one launched game/app lifecycle: start, track, pause/resume, clean quit, force close."""

    def __init__(self, logger: Optional[Any] = None, paused_store_path: Optional[Path] = None) -> None:
        self._logger = logger
        self.paused_store_path: Optional[Path] = Path(paused_store_path) if paused_store_path else None
        self.active: bool = False
        self.item_id: str = ""
        self.title: str = ""
        self.source: str = ""
        self.spec: Optional[LaunchSpec] = None
        self.proc: Optional[subprocess.Popen] = None
        self.tracked_pids: Set[int] = set()
        self.paused_pids: Set[int] = set()
        self.started_at: float = 0.0
        self.quit_requested_at: Optional[float] = None
        self.quit_timeout_sec: float = 2.6

    def _persist_paused_store(self) -> None:
        if not self.paused_store_path:
            return
        try:
            if not self.paused_pids:
                self.paused_store_path.unlink(missing_ok=True)
                return
            self.paused_store_path.parent.mkdir(parents=True, exist_ok=True)
            rows = [
                {"pid": p, "comm": read_proc_comm(p)}
                for p in sorted(self.paused_pids)
            ]
            tmp = self.paused_store_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps({"title": self.title, "pids": rows}, indent=2), encoding="utf-8")
            os.replace(tmp, self.paused_store_path)
        except OSError as exc:
            safe_log_error(self._logger, "PAUSE_STORE_ERROR", f"Failed persisting paused PIDs to {self.paused_store_path}", exc)

    def _log(self, tag: str, msg: str) -> None:
        if self._logger:
            try:
                self._logger.log(tag, msg)
            except Exception:
                pass

    def start(self, item: Dict[str, Any], spec: LaunchSpec, *, dry_run: bool = False) -> Tuple[bool, str]:
        if not spec.ok or not spec.argv:
            return False, spec.error or "No launch command."

        self.item_id = str(item.get("id") or "")
        self.title = str(item.get("title") or "Game")
        self.source = str(item.get("source") or "")
        self.spec = spec
        self.tracked_pids.clear()
        self.paused_pids.clear()
        self.started_at = time.monotonic()
        self.quit_requested_at = None

        self._log("LAUNCH", f"{self.title} ({self.source}) -> argv={spec.argv} cwd={spec.cwd or '-'}")
        if dry_run:
            self.active = True
            return True, f"Dry-launched {self.title}"

        env = clean_steam_env() if spec.needs_steam else dict(os.environ)
        env.update(spec.env)
        try:
            self.proc = subprocess.Popen(
                spec.argv,
                cwd=spec.cwd or None,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            if self.proc.pid and not is_protected_pid(self.proc.pid, protect_steam_client=spec.needs_steam):
                self.tracked_pids.add(self.proc.pid)
            self.active = True
            if spec.needs_steam:
                suppress_steam_windows_async(duration_s=16.0, logger=self._logger)
            return True, f"Launching {self.title}…"
        except Exception as exc:
            self.active = False
            self.proc = None
            err = safe_log_error(
                self._logger,
                "LAUNCH_ERROR",
                f"Failed to launch {self.title}",
                exc,
                include_traceback=True,
            )
            return False, err

    def refresh_pids(self) -> Set[int]:
        if not self.active or not self.spec:
            return set()
        alive: Set[int] = set()
        for pid in list(self.tracked_pids):
            try:
                os.kill(pid, 0)
                if not is_protected_pid(pid, protect_steam_client=self.spec.needs_steam):
                    alive.add(pid)
            except OSError as exc:
                if exc.errno not in (errno.ESRCH, errno.EPERM):
                    safe_log_error(self._logger, "PID_TRACK_ERROR", f"Error checking pid={pid}", exc)
        sp_pid = self.proc.pid if (self.proc and self.proc.poll() is None) else None
        try:
            discovered = discover_matching_pids(self.spec, spawned_pid=sp_pid)
        except Exception as exc:
            safe_log_error(self._logger, "PID_TRACK_ERROR", f"discover_matching_pids failed for {self.title}", exc)
            discovered = set()
        self.tracked_pids = alive | discovered
        return set(self.tracked_pids)

    def poll_alive(self, now: Optional[float] = None) -> bool:
        if not self.active:
            return False
        t = time.monotonic() if now is None else now
        if self.proc and self.proc.poll() is None:
            self.refresh_pids()
            return True
        pids = self.refresh_pids()
        if pids:
            return True
        # Steam client (`-applaunch`) exits immediately after handing off; allow grace period for game PID
        grace = 14.0 if (self.spec and self.spec.needs_steam) else 2.0
        if (t - self.started_at) < grace:
            return True
        self.active = False
        self.paused_pids.clear()
        self.quit_requested_at = None
        return False

    def pause_game(self) -> int:
        """Send SIGSTOP only to non-protected, pausable game PIDs while Quick Guide overlay is open."""
        if not self.active or not self.spec or not self.spec.can_pause:
            return 0
        if SIGSTOP is None:
            return 0
        pids = self.refresh_pids()
        paused = 0
        for pid in pids:
            if pid in self.paused_pids or is_protected_pid(pid, protect_steam_client=True):
                continue
            try:
                os.kill(pid, SIGSTOP)
                self.paused_pids.add(pid)
                paused += 1
            except OSError as exc:
                if exc.errno != errno.ESRCH:
                    safe_log_error(self._logger, "PAUSE_ERROR", f"SIGSTOP failed for pid={pid} ({self.title})", exc)
        if paused:
            self._persist_paused_store()
            self._log("PAUSE", f"Sent SIGSTOP to {paused} game process(es) ({sorted(self.paused_pids)})")
        return paused

    def resume_game(self) -> int:
        """Idempotently send SIGCONT to any game PIDs paused by BuildSlateOS (even if overlay crashed)."""
        resumed = 0
        if SIGCONT is not None:
            for pid in list(self.paused_pids):
                try:
                    os.kill(pid, SIGCONT)
                    resumed += 1
                except OSError as exc:
                    if exc.errno != errno.ESRCH:
                        safe_log_error(self._logger, "RESUME_ERROR", f"SIGCONT failed for pid={pid} ({self.title})", exc)
                self.paused_pids.discard(pid)
        else:
            self.paused_pids.clear()
        self._persist_paused_store()
        if resumed:
            self._log("RESUME", f"Restored SIGCONT to {resumed} game process(es)")
        return resumed

    def _close_windows_politely(self) -> int:
        closed = 0
        title_low = self.title.lower()
        tokens = set(self.spec.match_tokens if self.spec else [])
        target_pids = set(self.tracked_pids)

        if shutil.which("kdotool"):
            try:
                out = subprocess.run(["kdotool", "search", "--name", ".*"], capture_output=True, text=True, timeout=2).stdout
                for wid in (out or "").splitlines():
                    wid = wid.strip()
                    if not wid:
                        continue
                    wtitle = ""
                    wpid = 0
                    try:
                        wtitle = subprocess.run(["kdotool", "getwindowname", wid], capture_output=True, text=True, timeout=1).stdout.strip().lower()
                        wpid_s = subprocess.run(["kdotool", "getwindowpid", wid], capture_output=True, text=True, timeout=1).stdout.strip()
                        wpid = int(wpid_s) if wpid_s.isdigit() else 0
                    except Exception as exc:
                        safe_log_error(self._logger, "WINDOW_CLOSE_WARN", f"kdotool query failed for window {wid}", exc)
                    if "buildslateos" in wtitle:
                        continue
                    if (wpid and wpid in target_pids) or (title_low and title_low in wtitle) or any(tk in wtitle for tk in tokens):
                        subprocess.run(["kdotool", "windowclose", wid], capture_output=True, timeout=2)
                        closed += 1
            except Exception as exc:
                safe_log_error(self._logger, "WINDOW_CLOSE_ERROR", f"kdotool polite close failed for {self.title}", exc)

        if shutil.which("wmctrl"):
            try:
                out = subprocess.run(["wmctrl", "-lpx"], capture_output=True, text=True, timeout=2).stdout
                for ln in (out or "").splitlines():
                    parts = ln.split(None, 5)
                    if len(parts) < 6:
                        continue
                    wid, wpid_s, wclass, wtitle = parts[0], parts[2], parts[3].lower(), parts[5].strip().lower()
                    if "buildslateos" in wtitle:
                        continue
                    wpid = int(wpid_s) if wpid_s.isdigit() else 0
                    if (wpid and wpid in target_pids) or (title_low and (title_low in wtitle or title_low in wclass)) or any(tk in wtitle or tk in wclass for tk in tokens):
                        subprocess.run(["wmctrl", "-ic", wid], capture_output=True, timeout=2)
                        closed += 1
            except Exception as exc:
                safe_log_error(self._logger, "WINDOW_CLOSE_ERROR", f"wmctrl polite close failed for {self.title}", exc)
        return closed

    def request_clean_quit(self, *, timeout_sec: float = 2.6, now: Optional[float] = None) -> str:
        """Politely ask the running game to quit (resume if paused -> windowclose -> SIGTERM)."""
        if not self.active:
            return "exited"
        t = time.monotonic() if now is None else now
        self.resume_game()
        pids = self.refresh_pids()
        closed_wins = self._close_windows_politely()
        sent_sigterm = 0
        for pid in pids:
            if is_protected_pid(pid, protect_steam_client=True):
                continue
            try:
                os.kill(pid, signal.SIGTERM)
                sent_sigterm += 1
            except OSError as exc:
                if exc.errno != errno.ESRCH:
                    safe_log_error(self._logger, "QUIT_ERROR", f"SIGTERM failed for pid={pid} ({self.title})", exc)
        self._log(
            "QUIT_CLEAN",
            f"Requested clean quit for {self.title}: closed_windows={closed_wins}, sigterm={sent_sigterm}, pids={sorted(pids)}",
        )
        self.quit_timeout_sec = max(0.5, float(timeout_sec))
        self.quit_requested_at = t
        # If no live pids remain right away (e.g. Steam launch before game spawned), mark exited cleanly
        if not self.refresh_pids() and (self.proc is None or self.proc.poll() is not None):
            self.active = False
            self.quit_requested_at = None
            return "exited"
        return "waiting"

    def check_quit_status(self, now: Optional[float] = None) -> str:
        if not self.active:
            return "exited"
        t = time.monotonic() if now is None else now
        pids = self.refresh_pids()
        proc_alive = self.proc is not None and self.proc.poll() is None
        if not pids and not proc_alive:
            self.active = False
            self.paused_pids.clear()
            self.quit_requested_at = None
            return "exited"
        if self.quit_requested_at is not None and (t - self.quit_requested_at) >= self.quit_timeout_sec:
            return "timeout"
        return "waiting"

    def force_close(self) -> int:
        """Send SIGCONT + SIGKILL to stubborn tracked non-protected game PIDs."""
        self.resume_game()
        pids = self.refresh_pids()
        killed = 0
        if os.name == "nt":
            for pid in pids:
                try:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=2)
                    killed += 1
                except Exception as exc:
                    safe_log_error(self._logger, "FORCE_CLOSE_ERROR", f"taskkill failed for pid={pid}", exc)
        elif SIGKILL is not None:
            for pid in pids:
                if is_protected_pid(pid, protect_steam_client=True):
                    continue
                try:
                    os.kill(pid, SIGKILL)
                    killed += 1
                except OSError as exc:
                    if exc.errno != errno.ESRCH:
                        safe_log_error(self._logger, "FORCE_CLOSE_ERROR", f"SIGKILL failed for pid={pid} ({self.title})", exc)
        if self.proc and self.proc.poll() is None and self.spec and not self.spec.needs_steam:
            try:
                self.proc.kill()
                killed += 1
            except OSError as exc:
                if exc.errno != errno.ESRCH:
                    safe_log_error(self._logger, "FORCE_CLOSE_ERROR", f"proc.kill() failed for {self.title}", exc)
        self._log("FORCE_CLOSE", f"Force-closed {self.title}: sigkill={killed} ({sorted(pids)})")
        self.active = False
        self.paused_pids.clear()
        self._persist_paused_store()
        self.tracked_pids.clear()
        self.quit_requested_at = None
        return killed
