#!/usr/bin/env python3
"""Zero-terminal bootstrapper for BuildSlateOS v0.6.0 Phase 0 Overlay Proof.

Flow:
1. Silently check if required RPMs are already installed (`rpm -q`).
   - Runtime packages vs. Temporary Compiler/Build-Tool packages are tracked
     separately.
   - If the cached C++ helper `libbuildui_layershell.so` already exists for the
     current Qt 6 version + source hash, compiler/build-tool packages are not
     even required.
2. If ALL needed packages are already installed -> NO password prompt ever!
3. If ANY package is missing:
   - Run a read-only `dnf install --assumeno` query to calculate the exact
     total download size (MB) upfront.
   - Display a plain-language GUI screen listing Runtime Packages separately
     from Compiler/Build-Tool Packages plus the Total Download Size BEFORE
     calling `pkexec`.
   - On approval, install missing packages via `pkexec dnf install -y ...`.
4. Compile `buildui_layershell.cpp` (~2 seconds, cached in ~/.cache/buildui/).
5. Launch `overlay_proof.py` on Wayland with `QT_WAYLAND_SHELL_INTEGRATION=layer-shell`.
"""

from __future__ import annotations

import hashlib
import html
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from phase0_core import (  # noqa: E402
    BUILD_TOOL_PACKAGES,
    DEFAULT_CACHE_DIR,
    DEFAULT_LOG_PATH,
    PHASE0_VERSION,
    RUNTIME_PACKAGES,
    PackageSpec,
    Phase0Logger,
    classify_missing_packages,
    compute_repoquery_download_bytes,
    format_bytes,
    parse_dnf_download_size,
)


def run_cmd(
    cmd: Sequence[str],
    timeout: int = 30,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired as exc:
        return 124, str(exc.stdout or ""), f"Timed out after {timeout}s: {exc.stderr or ''}"


def detect_installed_rpms(pkg_names: Sequence[str]) -> set:
    installed = set()
    if not shutil.which("rpm"):
        return installed
    for pkg in pkg_names:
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


def detect_qt6_rpm_version() -> str:
    if shutil.which("rpm"):
        rc, out, _ = run_cmd(["rpm", "-q", "--qf", "%{VERSION}", "qt6-qtbase"], timeout=10)
        if rc == 0 and out.strip():
            return out.strip()
    return "unknown"


def compute_helper_cache_path(cpp_path: Path, qt_version: str) -> Path:
    src_hash = hashlib.sha256(cpp_path.read_bytes()).hexdigest()[:12]
    safe_qt = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in qt_version)
    return DEFAULT_CACHE_DIR / f"libbuildui_layershell-qt{safe_qt}-{src_hash}.so"


def query_download_size(missing_rpms: Sequence[str], logger: Phase0Logger) -> Dict[str, object]:
    """Run read-only DNF queries (never requires root) to compute download size."""
    if not missing_rpms:
        return {
            "download_bytes": 0,
            "download_label": "0 B",
            "installed_bytes": 0,
            "installed_label": "0 B",
            "source": "none",
        }

    dnf_bin = shutil.which("dnf5") or shutil.which("dnf")
    if not dnf_bin:
        logger.log("BOOTSTRAP", "Neither dnf5 nor dnf found in PATH.")
        return {
            "download_bytes": None,
            "download_label": "Unavailable (dnf not found — Fedora required)",
            "installed_bytes": None,
            "installed_label": "Unknown",
            "source": "missing-dnf",
        }

    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"

    # Tier 1: DNF transaction summary dry-run (non-root on DNF5 when supported)
    cmd = [dnf_bin, "--setopt=color=never", "--assumeno", "install", *missing_rpms]
    logger.log("DNF_QUERY", f"Running read-only size check: {' '.join(cmd)}")
    rc, out, err = run_cmd(cmd, timeout=45, env=env)
    parsed = parse_dnf_download_size(out, err)
    logger.log(
        "DNF_QUERY",
        f"exit={rc} source={parsed['source']} download={parsed['download_label']} installed={parsed['installed_label']}",
    )

    if parsed["download_bytes"] is not None:
        return parsed

    # Tier 2: Non-root read-only repoquery (direct + recursive dependencies minus installed RPMs)
    all_installed = detect_all_installed_rpm_names()
    direct_cmd = [
        dnf_bin, "repoquery", "--latest-limit=1", "--qf", "%{name}\t%{downloadsize}\n", *missing_rpms
    ]
    deps_cmd = [
        dnf_bin, "repoquery", "--latest-limit=1", "--requires", "--resolve", "--recursive",
        "--qf", "%{name}\t%{downloadsize}\n", *missing_rpms
    ]
    rc_dir, out_dir, err_dir = run_cmd(direct_cmd, timeout=30, env=env)
    rc_dep, out_dep, _ = run_cmd(deps_cmd, timeout=45, env=env)
    combined_rq = (out_dir if rc_dir == 0 else "") + "\n" + (out_dep if rc_dep == 0 else "")
    total_bytes, pkg_count = compute_repoquery_download_bytes(combined_rq, all_installed)

    if total_bytes > 0:
        dep_note = (
            f"~{format_bytes(total_bytes)} ({pkg_count} package(s) including dependencies)"
            if rc_dep == 0
            else f"~{format_bytes(total_bytes)} (direct packages; dependencies may add more)"
        )
        logger.log("DNF_QUERY", f"repoquery fallback size: {dep_note}")
        return {
            "download_bytes": total_bytes,
            "download_label": dep_note,
            "installed_bytes": None,
            "installed_label": "Unknown",
            "source": "repoquery-recursive" if rc_dep == 0 else "repoquery-direct",
        }
    logger.log("DNF_QUERY", f"repoquery fallback failed (rc_dir={rc_dir}): {err_dir.strip()}")
    return parsed


# ---------------------------------------------------------------------------
# Plain-language GUI dialogs (KDE kdialog / Tkinter / Zenity)
# ---------------------------------------------------------------------------

def _build_preinstall_html(
    runtime_missing: Sequence[PackageSpec],
    build_missing: Sequence[PackageSpec],
    size_info: Dict[str, object],
) -> str:
    def render_rows(specs: Sequence[PackageSpec]) -> str:
        if not specs:
            return "<p style='color:#22c55e;margin:4px 0 8px 0;'>✓ Already installed — nothing needed.</p>"
        items = "".join(
            f"<li><b>{html.escape(s.rpm)}</b> — {html.escape(s.reason)}</li>"
            for s in specs
        )
        return f"<ul style='margin:4px 0 10px 18px;'>{items}</ul>"

    dl_label = html.escape(str(size_info.get("download_label") or "Unknown"))
    inst_label = html.escape(str(size_info.get("installed_label") or "Unknown"))
    size_line = f"<b>Total Download Size:</b> {dl_label}"
    if inst_label and inst_label != "Unknown":
        size_line += f"<br><b>Disk Space Needed:</b> {inst_label}"

    return (
        "<html><body style='font-family:sans-serif;'>"
        "<h3 style='margin:0 0 6px 0;'>BuildSlateOS — Phase 0 Overlay Proof Setup</h3>"
        "<p style='margin:0 0 10px 0;'>Before testing <b>LayerOverlay</b> above fullscreen games, "
        "the following Fedora packages are missing on this PC:</p>"
        f"<p style='padding:8px;background:#1e293b;color:#f8fafc;border-radius:4px;'>{size_line}</p>"
        "<p style='margin:10px 0 2px 0;'><b>1. Runtime Packages (needed permanently)</b></p>"
        f"{render_rows(runtime_missing)}"
        "<p style='margin:10px 0 2px 0;'><b>2. Temporary Compiler / Build Tools (Phases 0–5 only)</b><br>"
        "<span style='font-size:90%;color:#94a3b8;'>Used once (~2 seconds) to compile the tiny "
        "LayerOverlay C++ helper. Phase 6 ships it pre-compiled so these are not needed.</span></p>"
        f"{render_rows(build_missing)}"
        "<p style='margin:10px 0 0 0;'>Clicking <b>Install Missing Packages</b> will ask for your "
        "Fedora password once via PolicyKit (<code>pkexec dnf install</code>).</p>"
        "</body></html>"
    )


def _build_preinstall_plain(
    runtime_missing: Sequence[PackageSpec],
    build_missing: Sequence[PackageSpec],
    size_info: Dict[str, object],
) -> str:
    lines = [
        "BuildSlateOS — Phase 0 Overlay Proof Setup",
        "",
        "Missing Fedora packages detected:",
        f"Total Download Size: {size_info.get('download_label', 'Unknown')}",
    ]
    inst = str(size_info.get("installed_label") or "")
    if inst and inst != "Unknown":
        lines.append(f"Disk Space Needed: {inst}")
    lines.append("")
    lines.append("1. Runtime Packages (needed permanently):")
    if runtime_missing:
        for s in runtime_missing:
            lines.append(f"   • {s.rpm} — {s.reason}")
    else:
        lines.append("   (All runtime packages already installed)")
    lines.append("")
    lines.append("2. Temporary Compiler / Build Tools (Phases 0–5 only; removed in Phase 6 RPM):")
    if build_missing:
        for s in build_missing:
            lines.append(f"   • {s.rpm} — {s.reason}")
    else:
        lines.append("   (All build tools already installed)")
    lines.append("")
    lines.append("Click Install to run `pkexec dnf install` (will ask for your Fedora password once).")
    return "\n".join(lines)


def _show_preinstall_tk(
    runtime_missing: Sequence[PackageSpec],
    build_missing: Sequence[PackageSpec],
    size_info: Dict[str, object],
) -> Optional[bool]:
    try:
        import tkinter as tk  # type: ignore
    except Exception:
        return None

    decision = {"install": False}
    root = tk.Tk()
    root.title("BuildSlateOS — Phase 0 Setup")
    root.configure(bg="#0b0e15")
    root.geometry("680x560")
    root.minsize(600, 480)

    outer = tk.Frame(root, bg="#0b0e15", padx=22, pady=18)
    outer.pack(fill="both", expand=True)

    tk.Label(
        outer,
        text="BuildSlateOS · Phase 0 Overlay Proof Setup",
        fg="#f1f5f9",
        bg="#0b0e15",
        font=("Sans", 14, "bold"),
        anchor="w",
    ).pack(fill="x")

    tk.Label(
        outer,
        text="Only missing packages are listed below. No password prompt appears unless you click Install.",
        fg="#94a3b8",
        bg="#0b0e15",
        font=("Sans", 10),
        anchor="w",
        wraplength=630,
        justify="left",
    ).pack(fill="x", pady=(4, 12))

    # Download size banner
    size_box = tk.Frame(outer, bg="#131926", highlightbackground="#38bdf8", highlightthickness=1, padx=14, pady=10)
    size_box.pack(fill="x", pady=(0, 14))
    tk.Label(
        size_box,
        text=f"Total Download Size:  {size_info.get('download_label', 'Unknown')}",
        fg="#38bdf8",
        bg="#131926",
        font=("Sans", 11, "bold"),
        anchor="w",
    ).pack(fill="x")
    inst = str(size_info.get("installed_label") or "")
    if inst and inst != "Unknown":
        tk.Label(
            size_box,
            text=f"Estimated Disk Space:  {inst}",
            fg="#cbd5e1",
            bg="#131926",
            font=("Sans", 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))

    def add_section(title: str, subtitle: str, specs: Sequence[PackageSpec], accent: str) -> None:
        card = tk.Frame(outer, bg="#111622", highlightbackground="#243044", highlightthickness=1, padx=14, pady=10)
        card.pack(fill="x", pady=(0, 10))
        tk.Label(card, text=title, fg=accent, bg="#111622", font=("Sans", 10, "bold"), anchor="w").pack(fill="x")
        tk.Label(card, text=subtitle, fg="#94a3b8", bg="#111622", font=("Sans", 9), anchor="w").pack(fill="x", pady=(1, 6))
        if not specs:
            tk.Label(card, text="✓ Already installed — nothing needed.", fg="#4ade80", bg="#111622", font=("Sans", 9), anchor="w").pack(fill="x")
        else:
            for s in specs:
                tk.Label(
                    card,
                    text=f"• {s.rpm}  —  {s.reason}",
                    fg="#e2e8f0",
                    bg="#111622",
                    font=("Sans", 9),
                    anchor="w",
                    wraplength=600,
                    justify="left",
                ).pack(fill="x", pady=1)

    add_section(
        "1. Runtime Packages",
        "Needed permanently to run BuildSlateOS and LayerOverlay.",
        runtime_missing,
        "#38bdf8",
    )
    add_section(
        "2. Temporary Compiler / Build Tools (Phases 0–5 only)",
        "Compiles the tiny LayerOverlay helper once (~2s). Eliminated in the Phase 6 RPM.",
        build_missing,
        "#c084fc",
    )

    btn_row = tk.Frame(outer, bg="#0b0e15")
    btn_row.pack(fill="x", side="bottom", pady=(10, 0))

    def on_cancel() -> None:
        decision["install"] = False
        root.destroy()

    def on_install() -> None:
        decision["install"] = True
        root.destroy()

    tk.Button(
        btn_row,
        text="Cancel",
        command=on_cancel,
        bg="#1e293b",
        fg="#e2e8f0",
        activebackground="#334155",
        activeforeground="#ffffff",
        relief="flat",
        padx=16,
        pady=8,
        font=("Sans", 10),
    ).pack(side="left")

    tk.Button(
        btn_row,
        text="Install Missing Packages (asks for password)",
        command=on_install,
        bg="#0284c7",
        fg="#ffffff",
        activebackground="#0369a1",
        activeforeground="#ffffff",
        relief="flat",
        padx=18,
        pady=8,
        font=("Sans", 10, "bold"),
    ).pack(side="right")

    root.protocol("WM_DELETE_WINDOW", on_cancel)
    root.mainloop()
    return decision["install"]


def show_preinstall_prompt(
    runtime_missing: Sequence[PackageSpec],
    build_missing: Sequence[PackageSpec],
    size_info: Dict[str, object],
) -> bool:
    """Display the plain-language pre-install dialog before any pkexec prompt."""
    # Prefer native KDE kdialog on Plasma (always installed on Fedora KDE)
    if shutil.which("kdialog"):
        body_html = _build_preinstall_html(runtime_missing, build_missing, size_info)
        rc, _, _ = run_cmd(
            [
                "kdialog",
                "--title",
                "BuildSlateOS — Phase 0 Overlay Proof Setup",
                "--yes-label",
                "Install Missing Packages (asks for password)",
                "--no-label",
                "Cancel",
                "--yesno",
                body_html,
            ],
            timeout=600,
        )
        return rc == 0

    tk_result = _show_preinstall_tk(runtime_missing, build_missing, size_info)
    if tk_result is not None:
        return tk_result

    plain = _build_preinstall_plain(runtime_missing, build_missing, size_info)
    if shutil.which("zenity"):
        rc, _, _ = run_cmd(
            [
                "zenity",
                "--question",
                "--title=BuildSlateOS — Phase 0 Setup",
                "--ok-label=Install Missing Packages (asks for password)",
                "--cancel-label=Cancel",
                "--width=620",
                f"--text={plain}",
            ],
            timeout=600,
        )
        return rc == 0

    print(plain)
    return False


def show_error_dialog(title: str, message: str) -> None:
    if shutil.which("kdialog"):
        run_cmd(["kdialog", "--title", title, "--error", message], timeout=300)
        return
    try:
        import tkinter as tk  # type: ignore
        from tkinter import messagebox  # type: ignore

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, message)
        root.destroy()
        return
    except Exception:
        pass
    if shutil.which("zenity"):
        run_cmd(["zenity", "--error", f"--title={title}", "--width=540", f"--text={message}"], timeout=300)
        return
    sys.stderr.write(f"{title}\n{message}\n")


def show_progress_popup(message: str) -> Optional[subprocess.Popen]:
    """Start a lightweight non-blocking progress indicator while DNF or g++ runs."""
    if shutil.which("kdialog"):
        try:
            return subprocess.Popen(
                ["kdialog", "--title", "BuildSlateOS — Phase 0 Setup", "--progressbar", message, "0"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
        except Exception:
            return None
    return None


def close_progress_popup(proc: Optional[subprocess.Popen]) -> None:
    if not proc:
        return
    try:
        dbus_ref = ""
        if proc.stdout:
            dbus_ref = proc.stdout.readline().strip()
        qdbus = shutil.which("qdbus6") or shutil.which("qdbus")
        if dbus_ref and qdbus:
            parts = dbus_ref.split()
            if len(parts) == 2:
                subprocess.run([qdbus, parts[0], parts[1], "close"], timeout=3, check=False)
                return
    except Exception:
        pass
    try:
        proc.terminate()
    except Exception:
        pass


def install_missing_packages(missing_rpms: Sequence[str], logger: Phase0Logger) -> Tuple[bool, str]:
    dnf_bin = shutil.which("dnf5") or shutil.which("dnf")
    pkexec_bin = shutil.which("pkexec")
    if not dnf_bin:
        return False, "Neither dnf5 nor dnf was found. Phase 0 targets Fedora Linux."
    if not pkexec_bin:
        return False, "PolicyKit (pkexec) was not found, so graphical installation cannot run."

    cmd = [pkexec_bin, dnf_bin, "install", "-y", *missing_rpms]
    logger.log("INSTALL", f"Running: {' '.join(cmd)}")

    progress = show_progress_popup(
        f"Installing {len(missing_rpms)} Fedora package(s) for BuildSlateOS Phase 0…"
    )
    try:
        rc, out, err = run_cmd(cmd, timeout=900)
    finally:
        close_progress_popup(progress)

    logger.log("INSTALL", f"exit={rc}")
    if out.strip():
        logger.write_block("--- DNF STDOUT ---\n" + out.strip())
    if err.strip():
        logger.write_block("--- DNF STDERR ---\n" + err.strip())

    if rc == 126 or rc == 127:
        return False, "Authentication was cancelled or pkexec could not run."
    if rc != 0:
        tail = "\n".join((err or out).strip().splitlines()[-12:])
        return False, f"dnf install failed (exit code {rc}):\n{tail}"
    return True, "Packages installed successfully."


def compile_layershell_helper(cpp_path: Path, out_so: Path, logger: Phase0Logger) -> Tuple[bool, str]:
    """Compile the ~85-line LayerShellQt C++ helper into ~/.cache/buildui/."""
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
    if out.strip():
        logger.write_block("--- g++ STDOUT ---\n" + out.strip())
    if err.strip():
        logger.write_block("--- g++ STDERR ---\n" + err.strip())

    if rc != 0 or not tmp_so.is_file():
        try:
            tmp_so.unlink(missing_ok=True)
        except Exception:
            pass
        detail = (err or out or "Unknown compiler error").strip()
        return False, f"Failed to compile libbuildui_layershell.so (exit {rc}):\n{detail}"

    os.replace(tmp_so, out_so)
    logger.log("COMPILE", f"Built helper successfully: {out_so}")
    return True, str(out_so)


def main() -> int:
    logger = Phase0Logger(DEFAULT_LOG_PATH, reset=True)
    logger.log("BOOTSTRAP", f"Starting BuildSlateOS v{PHASE0_VERSION} Phase 0 Overlay Proof")
    logger.log("BOOTSTRAP", f"Script dir: {HERE}")
    logger.log(
        "BOOTSTRAP",
        f"Env: XDG_SESSION_TYPE={os.environ.get('XDG_SESSION_TYPE', '')} "
        f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '')} "
        f"XDG_CURRENT_DESKTOP={os.environ.get('XDG_CURRENT_DESKTOP', '')}",
    )

    cpp_path = HERE / "buildui_layershell.cpp"
    if not cpp_path.is_file():
        msg = f"Missing helper source file: {cpp_path}\nLog saved to: {DEFAULT_LOG_PATH}"
        logger.log("ERROR", msg)
        show_error_dialog("BuildSlateOS Phase 0 — Missing File", msg)
        return 1

    qt_ver = detect_qt6_rpm_version()
    cached_so = compute_helper_cache_path(cpp_path, qt_ver)
    need_build_tools = not cached_so.is_file()
    logger.log("BOOTSTRAP", f"Detected qt6-qtbase={qt_ver}, cached_so={cached_so}, exists={not need_build_tools}")

    all_specs = list(RUNTIME_PACKAGES) + (list(BUILD_TOOL_PACKAGES) if need_build_tools else [])
    installed_rpms = detect_installed_rpms([s.rpm for s in all_specs])
    missing = classify_missing_packages(installed_rpms, need_build_tools=need_build_tools)

    logger.log(
        "BOOTSTRAP",
        f"Missing runtime={[s.rpm for s in missing['runtime']]}, "
        f"missing build_tools={[s.rpm for s in missing['build_tools']]}",
    )

    if missing["all_missing"]:
        missing_names = [s.rpm for s in missing["all_missing"]]
        size_info = query_download_size(missing_names, logger)
        approved = show_preinstall_prompt(
            missing["runtime"],
            missing["build_tools"],
            size_info,
        )
        if not approved:
            logger.log("BOOTSTRAP", "User cancelled pre-install prompt. Exiting cleanly.")
            return 0

        ok, detail = install_missing_packages(missing_names, logger)
        if not ok:
            msg = (
                f"Package installation did not complete:\n\n{detail}\n\n"
                f"Full log saved to:\n{DEFAULT_LOG_PATH}"
            )
            logger.log("ERROR", msg)
            show_error_dialog("BuildSlateOS Phase 0 — Install Failed", msg)
            return 1

        # Re-detect Qt version in case qt6-qtbase was updated during install
        qt_ver = detect_qt6_rpm_version()
        cached_so = compute_helper_cache_path(cpp_path, qt_ver)

    if not cached_so.is_file():
        ok, detail = compile_layershell_helper(cpp_path, cached_so, logger)
        if not ok:
            msg = (
                f"Could not compile the LayerOverlay C++ helper (no silent fallback):\n\n"
                f"{detail}\n\nFull log saved to:\n{DEFAULT_LOG_PATH}"
            )
            logger.log("ERROR", msg)
            show_error_dialog("BuildSlateOS Phase 0 — Helper Build Failed", msg)
            return 1

    # Launch the PySide6 + QML LayerOverlay proof process!
    env = dict(os.environ)
    env["BUILDUI_LAYERSHELL_SO"] = str(cached_so)
    env["BUILDUI_PHASE0_LOG"] = str(DEFAULT_LOG_PATH)
    env["QT_WAYLAND_SHELL_INTEGRATION"] = "layer-shell"
    if env.get("WAYLAND_DISPLAY"):
        env["QT_QPA_PLATFORM"] = "wayland"

    proof_script = HERE / "overlay_proof.py"
    logger.log(
        "LAUNCH",
        f"Executing {sys.executable} {proof_script} with "
        f"QT_WAYLAND_SHELL_INTEGRATION={env['QT_WAYLAND_SHELL_INTEGRATION']} "
        f"QT_QPA_PLATFORM={env.get('QT_QPA_PLATFORM', '(default)')}",
    )

    proc = subprocess.run([sys.executable, str(proof_script)], env=env)
    logger.log("LAUNCH", f"overlay_proof.py exited with code {proc.returncode}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
