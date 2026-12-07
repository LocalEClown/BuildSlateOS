#!/usr/bin/env python3
"""Zero-terminal bootstrapper for BuildSlateOS v0.6.0 (Phase 2 — Full Controller & Overlay Integration).

- Silently checks installed Fedora RPMs (`rpm -q`) + cached `libbuildui_layershell.so`.
- NEVER prompts for a password if all required packages (and cached helper) are present!
- If any package is missing, calculates exact total download size via read-only
  `dnf` query and shows a plain-language GUI separating Runtime Packages from
  Temporary Compiler / Build-Tool Packages BEFORE `pkexec`.
- Compiles `buildui/native/buildui_layershell.cpp` into `~/.cache/buildui/` ONLY if not
  already cached from Phase 0, so Quick Guide Overlay (`LayerOverlay`) works immediately.
- Launches `buildui/app.py --windowed` (keeping v0.5.8 completely untouched).
"""

from __future__ import annotations

import html
import os
import shutil
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from buildui import PRODUCT_NAME, VERSION  # noqa: E402
from buildui.bootstrap_core import (  # noqa: E402
    PHASE1_BUILD_TOOL_PACKAGES,
    PHASE1_RUNTIME_PACKAGES,
    PackageSpec,
    classify_phase1_missing,
    compute_repoquery_download_bytes,
    format_bytes,
    parse_dnf_download_size,
)
from buildui.layershell_helper import (  # noqa: E402
    compute_helper_cache_path,
    detect_qt6_rpm_version,
    get_layershell_cpp_path,
)
from buildui.paths import BuildUILogger, get_buildui_cache_dir, get_phase1_log_path  # noqa: E402


def run_cmd(
    cmd: Sequence[str],
    timeout: int = 30,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout, env=env)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired as exc:
        return 124, str(exc.stdout or ""), f"Timed out after {timeout}s"
    except OSError as exc:
        return 126, "", str(exc)


def detect_installed_rpms(names: Sequence[str]) -> set:
    installed = set()
    if not shutil.which("rpm"):
        return installed
    for pkg in names:
        rc, _, _ = run_cmd(["rpm", "-q", pkg], timeout=10)
        if rc == 0:
            installed.add(pkg)
    return installed


def detect_all_installed_rpm_names() -> set:
    if not shutil.which("rpm"):
        return set()
    rc, out, _ = run_cmd(["rpm", "-qa", "--qf", "%{NAME}\n"], timeout=15)
    if rc != 0:
        return set()
    return {line.strip() for line in out.splitlines() if line.strip()}


def query_download_size(missing_rpms: Sequence[str], logger: BuildUILogger) -> Dict[str, object]:
    if not missing_rpms:
        return {"download_bytes": 0, "download_label": "0 B", "installed_label": "0 B", "source": "none"}

    dnf_bin = shutil.which("dnf5") or shutil.which("dnf")
    if not dnf_bin:
        return {
            "download_bytes": None,
            "download_label": "Unavailable (dnf not found — Fedora required)",
            "installed_label": "Unknown",
            "source": "missing-dnf",
        }

    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"

    try:
        cmd = [dnf_bin, "--setopt=color=never", "--assumeno", "install", *missing_rpms]
        logger.log("DNF_QUERY", f"Running read-only size query: {' '.join(cmd)}")
        rc, out, err = run_cmd(cmd, timeout=45, env=env)
        parsed = parse_dnf_download_size(out, err)
        if parsed["download_bytes"] is not None:
            logger.log("DNF_QUERY", f"source={parsed['source']} size={parsed['download_label']}")
            return parsed

        all_installed = detect_all_installed_rpm_names()
        direct_cmd = [dnf_bin, "repoquery", "--latest-limit=1", "--qf", "%{name}\t%{downloadsize}\n", *missing_rpms]
        deps_cmd = [
            dnf_bin, "repoquery", "--latest-limit=1", "--requires", "--resolve", "--recursive",
            "--qf", "%{name}\t%{downloadsize}\n", *missing_rpms,
        ]
        rc_dir, out_dir, _ = run_cmd(direct_cmd, timeout=30, env=env)
        rc_dep, out_dep, _ = run_cmd(deps_cmd, timeout=45, env=env)
        combined = (out_dir if rc_dir == 0 else "") + "\n" + (out_dep if rc_dep == 0 else "")
        total_b, count = compute_repoquery_download_bytes(combined, all_installed)
        if total_b > 0:
            label = (
                f"~{format_bytes(total_b)} ({count} package(s) including dependencies)"
                if rc_dep == 0
                else f"~{format_bytes(total_b)} (direct packages; dependencies may add more)"
            )
            logger.log("DNF_QUERY", f"repoquery size={label}")
            return {
                "download_bytes": total_b,
                "download_label": label,
                "installed_bytes": None,
                "installed_label": "Unknown",
                "source": "repoquery-recursive" if rc_dep == 0 else "repoquery-direct",
            }
        return parsed
    except Exception as exc:
        logger.log_exception("DNF_QUERY_ERROR", "Failed querying dnf download size", exc)
        return {
            "download_bytes": None,
            "download_label": f"Unknown ({exc})",
            "installed_label": "Unknown",
            "source": "error",
        }


def _build_preinstall_html(
    runtime_missing: Sequence[PackageSpec],
    build_missing: Sequence[PackageSpec],
    size_info: Dict[str, object],
) -> str:
    def render_list(specs: Sequence[PackageSpec]) -> str:
        if not specs:
            return "<p style='color:#22c55e;margin:4px 0 8px 0;'>✓ Already installed — nothing needed.</p>"
        rows = "".join(f"<li><b>{html.escape(s.rpm)}</b> — {html.escape(s.reason)}</li>" for s in specs)
        return f"<ul style='margin:4px 0 10px 18px;'>{rows}</ul>"

    dl = html.escape(str(size_info.get("download_label") or "Unknown"))
    inst = html.escape(str(size_info.get("installed_label") or "Unknown"))
    size_html = f"<b>Total Download Size:</b> {dl}"
    if inst and inst != "Unknown":
        size_html += f"<br><b>Disk Space Needed:</b> {inst}"

    return (
        "<html><body style='font-family:sans-serif;'>"
        f"<h3 style='margin:0 0 6px 0;'>{PRODUCT_NAME} — Phase 2 Setup</h3>"
        "<p style='margin:0 0 10px 0;'>The following Fedora packages are missing on this PC "
        "(your existing Couch Launcher v0.5.8 will NOT be modified):</p>"
        f"<p style='padding:8px;background:#1e293b;color:#f8fafc;border-radius:4px;'>{size_html}</p>"
        "<p style='margin:10px 0 2px 0;'><b>1. Runtime Packages (needed permanently)</b></p>"
        f"{render_list(runtime_missing)}"
        "<p style='margin:10px 0 2px 0;'><b>2. Temporary Compiler / Build Tools (Quick Guide Overlay helper only)</b></p>"
        f"{render_list(build_missing)}"
        "<p style='margin:10px 0 0 0;'>Clicking <b>Install Missing Packages</b> will ask for your "
        "Fedora password once via PolicyKit (<code>pkexec dnf install</code>).</p>"
        "</body></html>"
    )


def show_preinstall_prompt(
    runtime_missing: Sequence[PackageSpec],
    build_missing: Sequence[PackageSpec],
    size_info: Dict[str, object],
) -> bool:
    if shutil.which("kdialog"):
        rc, _, _ = run_cmd(
            [
                "kdialog",
                "--title",
                f"{PRODUCT_NAME} — Phase 2 Setup",
                "--yes-label",
                "Install Missing Packages (asks for password)",
                "--no-label",
                "Cancel",
                "--yesno",
                _build_preinstall_html(runtime_missing, build_missing, size_info),
            ],
            timeout=600,
        )
        return rc == 0

    if shutil.which("zenity"):
        lines = [
            f"{PRODUCT_NAME} — Phase 2 Setup",
            f"Total Download Size: {size_info.get('download_label', 'Unknown')}",
            "",
            "1. Runtime Packages:",
            *[f"  • {s.rpm} — {s.reason}" for s in runtime_missing],
            "",
            "2. Temporary Compiler / Build Tools:",
            *([f"  • {s.rpm} — {s.reason}" for s in build_missing] or ["  (None needed)"]),
        ]
        rc, _, _ = run_cmd(
            [
                "zenity",
                "--question",
                f"--title={PRODUCT_NAME} — Phase 2 Setup",
                "--ok-label=Install Missing Packages (asks for password)",
                "--cancel-label=Cancel",
                "--width=620",
                "--text=" + "\n".join(lines),
            ],
            timeout=600,
        )
        return rc == 0
    return False


def show_error_dialog(title: str, message: str) -> None:
    if shutil.which("kdialog"):
        run_cmd(["kdialog", "--title", title, "--error", message], timeout=300)
        return
    if shutil.which("zenity"):
        run_cmd(["zenity", "--error", f"--title={title}", "--width=540", f"--text={message}"], timeout=300)
        return
    sys.stderr.write(f"{title}\n{message}\n")


def install_missing(missing_rpms: Sequence[str], logger: BuildUILogger) -> Tuple[bool, str]:
    dnf_bin = shutil.which("dnf5") or shutil.which("dnf")
    pkexec_bin = shutil.which("pkexec")
    if not dnf_bin or not pkexec_bin:
        return False, "Fedora dnf or pkexec not found."

    cmd = [pkexec_bin, dnf_bin, "install", "-y", *missing_rpms]
    logger.log("INSTALL", f"Running: {' '.join(cmd)}")
    rc, out, err = run_cmd(cmd, timeout=900)
    logger.log("INSTALL", f"exit={rc}")
    if rc in (126, 127):
        return False, "Password prompt cancelled or pkexec unavailable."
    if rc != 0:
        tail = "\n".join((err or out).strip().splitlines()[-12:])
        return False, f"dnf install failed (exit {rc}):\n{tail}"
    return True, "Installed successfully."


def compile_layershell_helper(cpp_path: Path, out_so: Path, logger: BuildUILogger) -> Tuple[bool, str]:
    """Compile the ~85-line LayerShellQt C++ helper once into ~/.cache/buildui/."""
    gxx = shutil.which("g++")
    if not gxx:
        return False, "g++ compiler not found even after dependency check."

    cflags: List[str] = []
    libs: List[str] = []

    if shutil.which("pkg-config"):
        rc_c, out_c, _ = run_cmd(["pkg-config", "--cflags", "Qt6Gui"], timeout=10)
        rc_l, out_l, _ = run_cmd(["pkg-config", "--libs", "Qt6Gui"], timeout=10)
        if rc_c == 0 and out_c.strip():
            cflags.extend(out_c.strip().split())
        if rc_l == 0 and out_l.strip():
            libs.extend(out_l.strip().split())

    if not cflags:
        for inc in ("/usr/include/qt6", "/usr/include/qt6/QtGui", "/usr/include/qt6/QtCore"):
            if os.path.isdir(inc):
                cflags.append(f"-I{inc}")
    if not libs:
        libs.extend(["-lQt6Gui", "-lQt6Core"])

    if os.path.isdir("/usr/include/LayerShellQt"):
        cflags.append("-I/usr/include/LayerShellQt")
    libs.append("-lLayerShellQtInterface")

    try:
        out_so.parent.mkdir(parents=True, exist_ok=True)
        tmp_so = out_so.with_suffix(".so.tmp")

        cmd = [
            gxx,
            "-std=c++17",
            "-shared",
            "-fPIC",
            "-O2",
            str(cpp_path),
            "-o",
            str(tmp_so),
            *cflags,
            *libs,
        ]
        logger.log("COMPILE", f"Running: {' '.join(cmd)}")
        rc, out, err = run_cmd(cmd, timeout=60)
        logger.log("COMPILE", f"exit={rc}")
        if rc != 0 or not tmp_so.is_file():
            try:
                tmp_so.unlink(missing_ok=True)
            except OSError:
                pass
            detail = (err or out or "Unknown compiler error").strip()
            logger.log("COMPILE_ERROR", f"g++ failed (exit {rc}): {detail}")
            return False, f"Failed to compile libbuildui_layershell.so (exit {rc}):\n{detail}"

        os.replace(tmp_so, out_so)
        logger.log("COMPILE", f"Built helper successfully: {out_so}")
        return True, str(out_so)
    except Exception as exc:
        err_msg = logger.log_exception("COMPILE_ERROR", f"Exception compiling {cpp_path} -> {out_so}", exc)
        return False, err_msg


def main() -> int:
    preserve_log = str(os.environ.get("BUILDUI_PRESERVE_LOG", "")).strip().lower() in ("1", "true", "yes")
    logger = BuildUILogger(get_phase1_log_path(), reset=not preserve_log)
    logger.log("BOOTSTRAP", f"Starting {PRODUCT_NAME} v{VERSION} (Phase 2)")

    cpp_path = get_layershell_cpp_path()
    qt_ver = detect_qt6_rpm_version(logger=logger)
    cached_so = compute_helper_cache_path(cpp_path, qt_ver, logger=logger)
    need_build_tools = cpp_path.is_file() and (not cached_so.is_file())
    logger.log("BOOTSTRAP", f"qt6-qtbase={qt_ver}, cached_so={cached_so}, cached={not need_build_tools}")

    check_names = [s.rpm for s in PHASE1_RUNTIME_PACKAGES] + (
        [s.rpm for s in PHASE1_BUILD_TOOL_PACKAGES] if need_build_tools else []
    )
    installed = detect_installed_rpms(check_names)
    missing = classify_phase1_missing(installed, need_build_tools=need_build_tools)
    logger.log(
        "BOOTSTRAP",
        f"Missing runtime={[s.rpm for s in missing['runtime']]}, "
        f"missing build_tools={[s.rpm for s in missing['build_tools']]}",
    )

    if missing["all_missing"]:
        names = [s.rpm for s in missing["all_missing"]]
        size_info = query_download_size(names, logger)
        if not show_preinstall_prompt(missing["runtime"], missing["build_tools"], size_info):
            logger.log("BOOTSTRAP", "User cancelled pre-install prompt.")
            return 0
        ok, detail = install_missing(names, logger)
        if not ok:
            msg = f"Package installation failed:\n\n{detail}\n\nLog: {logger.log_path}"
            logger.log("ERROR", msg)
            show_error_dialog(f"{PRODUCT_NAME} — Setup Failed", msg)
            return 1
        qt_ver = detect_qt6_rpm_version()
        cached_so = compute_helper_cache_path(cpp_path, qt_ver)

    if cpp_path.is_file() and not cached_so.is_file():
        ok, detail = compile_layershell_helper(cpp_path, cached_so, logger)
        if not ok:
            logger.log("WARN", f"LayerShell helper build skipped ({detail}); Quick Guide uses window fallback")

    env = dict(os.environ)
    if cached_so.is_file():
        env["BUILDUI_LAYERSHELL_SO"] = str(cached_so)
    if env.get("WAYLAND_DISPLAY"):
        env.setdefault("QT_QPA_PLATFORM", "wayland")
    # Ensure layer-shell is NOT forced onto the main windowed Home shell (overlay_window.py uses it cleanly)
    env.pop("QT_WAYLAND_SHELL_INTEGRATION", None)

    app_script = HERE / "buildui" / "app.py"
    pass_args = sys.argv[1:] if len(sys.argv) > 1 else ["--windowed"]
    stderr_log = get_buildui_cache_dir() / "phase2_stderr.log"
    try:
        stderr_log.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.log_exception("BOOTSTRAP_WARN", f"Could not create cache dir {stderr_log.parent}", exc, include_traceback=False)
    logger.log("LAUNCH", f"Executing {sys.executable} {app_script} {' '.join(pass_args)}")

    try:
        with stderr_log.open("w", encoding="utf-8", errors="replace") as err_fh:
            proc = subprocess.run([sys.executable, str(app_script), *pass_args], env=env, stderr=err_fh)
        rc = proc.returncode
    except Exception as exc:
        err = logger.log_exception("LAUNCH_ERROR", f"Failed executing {app_script}", exc)
        show_error_dialog(
            f"{PRODUCT_NAME} — Launch Failed",
            f"Could not launch BuildSlateOS:\n\n{err}\n\nDiagnostics log: {logger.log_path}",
        )
        return 1

    stderr_text = ""
    try:
        stderr_text = stderr_log.read_text(encoding="utf-8", errors="replace").strip()
    except OSError as exc:
        logger.log_exception("BOOTSTRAP_WARN", f"Could not read {stderr_log}", exc, include_traceback=False)
    if stderr_text:
        logger.write_block(f"[APP_STDERR]\n{stderr_text}")
        sys.stderr.write(stderr_text + "\n")

    logger.log("LAUNCH", f"app.py exited with code {rc}")
    if rc != 0:
        tail_lines = stderr_text.splitlines()[-14:] if stderr_text else []
        if not tail_lines and logger.log_path.is_file():
            try:
                tail_lines = logger.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-14:]
            except OSError:
                tail_lines = []
        tail = "\n".join(tail_lines) if tail_lines else f"Exit code {rc}"
        show_error_dialog(
            f"{PRODUCT_NAME} — Launch Failed",
            f"{PRODUCT_NAME} could not start (exit code {rc}):\n\n"
            f"{tail}\n\n"
            f"Diagnostics log: {logger.log_path}",
        )
    return rc


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        tb = traceback.format_exc()
        try:
            BuildUILogger(get_phase1_log_path(), reset=False).log("BOOTSTRAP_CRASH", tb.strip())
        except Exception:
            pass
        show_error_dialog(
            f"{PRODUCT_NAME} — Unexpected Error",
            f"{PRODUCT_NAME} hit an unexpected startup error:\n\n{tb.splitlines()[-1]}\n\n"
            f"See log: {get_phase1_log_path()}",
        )
        raise SystemExit(1)
