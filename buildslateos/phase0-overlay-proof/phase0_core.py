#!/usr/bin/env python3
"""Pure logic for BuildSlateOS v0.6.0 Phase 0 (Standalone LayerOverlay Proof).

Zero external dependencies (Python 3 stdlib only) so bootstrap, package
classification, DNF download-size parsing, honest pass/fail checks, and
~/.cache/buildui/phase0.log formatting can all run before PySide6 is installed
and be unit-tested deterministically.
"""

from __future__ import annotations

import datetime
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


PHASE0_VERSION = "0.6.0-phase0"
DEFAULT_LOG_PATH = Path.home() / ".cache" / "buildui" / "phase0.log"
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "buildui"


@dataclass(frozen=True)
class PackageSpec:
    rpm: str
    category: str  # "runtime" | "build_tools"
    reason: str


RUNTIME_PACKAGES: Tuple[PackageSpec, ...] = (
    PackageSpec(
        rpm="python3-pyside6",
        category="runtime",
        reason="Native Qt 6 + QML UI runtime for BuildSlateOS (matches Fedora's system Qt 6).",
    ),
    PackageSpec(
        rpm="layer-shell-qt",
        category="runtime",
        reason="KDE Wayland wlr-layer-shell library and Qt 6 shell plugin (liblayer-shell.so).",
    ),
    PackageSpec(
        rpm="qt6-qtwayland",
        category="runtime",
        reason="Qt 6 Wayland platform plugin so the overlay runs natively on Wayland.",
    ),
    PackageSpec(
        rpm="qt6-qtdeclarative",
        category="runtime",
        reason="Qt 6 QML / QtQuick scene-graph engine used to render the overlay UI.",
    ),
)

BUILD_TOOL_PACKAGES: Tuple[PackageSpec, ...] = (
    PackageSpec(
        rpm="layer-shell-qt-devel",
        category="build_tools",
        reason="C++ headers & linker symlink to call LayerShellQt::Window::setLayer(LayerOverlay).",
    ),
    PackageSpec(
        rpm="qt6-qtbase-devel",
        category="build_tools",
        reason="Qt 6 C++ headers (QWindow) required once to build the tiny overlay helper.",
    ),
    PackageSpec(
        rpm="gcc-c++",
        category="build_tools",
        reason="C++ compiler (g++) used once (~2 seconds) to compile libbuildui_layershell.so.",
    ),
    PackageSpec(
        rpm="pkgconfig",
        category="build_tools",
        reason="Resolves Qt 6 include/library paths automatically during the 2-second helper build.",
    ),
)

LAYER_NAMES: Dict[int, str] = {
    0: "LayerBackground (0)",
    1: "LayerBottom (1)",
    2: "LayerTop (2)",
    3: "LayerOverlay (3)",
}

KEYBOARD_NAMES: Dict[int, str] = {
    0: "None (0 — click/key pass-through)",
    1: "Exclusive (1)",
    2: "OnDemand (2)",
}

ANCHOR_TOP = 1
ANCHOR_BOTTOM = 2
ANCHOR_LEFT = 4
ANCHOR_RIGHT = 8


def layer_name(code: Optional[int]) -> str:
    if code is None:
        return "Unset / Unknown"
    return LAYER_NAMES.get(code, f"Unknown ({code})")


def keyboard_mode_name(code: Optional[int]) -> str:
    if code is None:
        return "Unset / Unknown"
    return KEYBOARD_NAMES.get(code, f"Unknown ({code})")


def anchors_to_names(mask: Optional[int]) -> str:
    if mask is None:
        return "Unset / Unknown"
    parts: List[str] = []
    if mask & ANCHOR_TOP:
        parts.append("Top")
    if mask & ANCHOR_BOTTOM:
        parts.append("Bottom")
    if mask & ANCHOR_LEFT:
        parts.append("Left")
    if mask & ANCHOR_RIGHT:
        parts.append("Right")
    return " | ".join(parts) if parts else "None (0)"


def classify_missing_packages(
    installed_rpms: Iterable[str],
    need_build_tools: bool = True,
) -> Dict[str, List[PackageSpec]]:
    """Split missing RPMs into Runtime vs. Compiler/Build-Tool lists."""
    installed = {p.strip() for p in installed_rpms if p and p.strip()}
    missing_runtime = [spec for spec in RUNTIME_PACKAGES if spec.rpm not in installed]
    missing_build = (
        [spec for spec in BUILD_TOOL_PACKAGES if spec.rpm not in installed]
        if need_build_tools
        else []
    )
    return {
        "runtime": missing_runtime,
        "build_tools": missing_build,
        "all_missing": missing_runtime + missing_build,
    }


_SIZE_UNITS_BYTES: Dict[str, float] = {
    "b": 1.0,
    "k": 1024.0,
    "kb": 1000.0,
    "kib": 1024.0,
    "m": 1024.0 ** 2,
    "mb": 1000.0 ** 2,
    "mib": 1024.0 ** 2,
    "g": 1024.0 ** 3,
    "gb": 1000.0 ** 3,
    "gib": 1024.0 ** 3,
}


def parse_size_token_to_bytes(value_str: str, unit_str: str) -> Optional[int]:
    try:
        val = float(value_str.replace(",", "").strip())
    except ValueError:
        return None
    mult = _SIZE_UNITS_BYTES.get(unit_str.strip().lower())
    if mult is None:
        return None
    return max(0, int(round(val * mult)))


def format_bytes(num_bytes: Optional[int]) -> str:
    if num_bytes is None or num_bytes < 0:
        return "Unknown"
    if num_bytes == 0:
        return "0 B (already cached locally)"
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 ** 2:
        return f"{num_bytes / 1024.0:.1f} KB"
    if num_bytes < 1024 ** 3:
        return f"{num_bytes / (1024.0 ** 2):.1f} MB"
    return f"{num_bytes / (1024.0 ** 3):.2f} GB"


def parse_dnf_download_size(stdout: str, stderr: str = "") -> Dict[str, object]:
    """Parse read-only `dnf install --assumeno` output (both DNF5 and DNF4)."""
    combined = f"{stdout or ''}\n{stderr or ''}"
    download_bytes: Optional[int] = None
    installed_bytes: Optional[int] = None
    source = "unknown"

    # DNF5: "Total size of inbound packages is 42 MiB. Need to download 42 MiB."
    m_dnf5_need = re.search(
        r"Need\s+to\s+download\s+([0-9][0-9.,]*)\s*([KMG]?i?B)\b",
        combined,
        flags=re.IGNORECASE,
    )
    if m_dnf5_need:
        download_bytes = parse_size_token_to_bytes(m_dnf5_need.group(1), m_dnf5_need.group(2))
        source = "dnf5-summary"

    # DNF5 fallback: "Total size of inbound packages is 42 MiB."
    if download_bytes is None:
        m_dnf5_inbound = re.search(
            r"Total\s+size\s+of\s+inbound\s+packages\s+is\s+([0-9][0-9.,]*)\s*([KMG]?i?B)\b",
            combined,
            flags=re.IGNORECASE,
        )
        if m_dnf5_inbound:
            download_bytes = parse_size_token_to_bytes(
                m_dnf5_inbound.group(1), m_dnf5_inbound.group(2)
            )
            source = "dnf5-inbound"

    # DNF4: "Total download size: 42 M"
    if download_bytes is None:
        m_dnf4_dl = re.search(
            r"Total\s+download\s+size\s*:\s*([0-9][0-9.,]*)\s*([KMG]?i?B|[KMGkmg])\b",
            combined,
            flags=re.IGNORECASE,
        )
        if m_dnf4_dl:
            download_bytes = parse_size_token_to_bytes(m_dnf4_dl.group(1), m_dnf4_dl.group(2))
            source = "dnf4-summary"

    # DNF5 installed size: "After this operation, 168 MiB extra will be used"
    m_dnf5_inst = re.search(
        r"After\s+this\s+operation,\s*([0-9][0-9.,]*)\s*([KMG]?i?B)\s+extra\s+will\s+be\s+used",
        combined,
        flags=re.IGNORECASE,
    )
    if m_dnf5_inst:
        installed_bytes = parse_size_token_to_bytes(m_dnf5_inst.group(1), m_dnf5_inst.group(2))

    # DNF4 installed size: "Installed size: 168 M"
    if installed_bytes is None:
        m_dnf4_inst = re.search(
            r"Installed\s+size\s*:\s*([0-9][0-9.,]*)\s*([KMG]?i?B|[KMGkmg])\b",
            combined,
            flags=re.IGNORECASE,
        )
        if m_dnf4_inst:
            installed_bytes = parse_size_token_to_bytes(m_dnf4_inst.group(1), m_dnf4_inst.group(2))

    if download_bytes is not None:
        dl_label = format_bytes(download_bytes)
        if download_bytes > 0:
            dl_label = f"{dl_label} (including dependencies)"
    else:
        dl_label = "Unable to pre-calculate (offline or DNF metadata refresh needed)"

    inst_label = format_bytes(installed_bytes) if installed_bytes is not None else "Unknown"

    return {
        "download_bytes": download_bytes,
        "download_label": dl_label,
        "installed_bytes": installed_bytes,
        "installed_label": inst_label,
        "source": source,
    }


def compute_repoquery_download_bytes(
    repoquery_stdout: str,
    installed_names: Iterable[str],
) -> Tuple[int, int]:
    """Sum unique download bytes from `dnf repoquery --qf '%{name}\\t%{downloadsize}\\n'`
    excluding packages already installed on the host.
    Returns (total_bytes, package_count).
    """
    installed = {n.strip() for n in installed_names if n and n.strip()}
    by_name: Dict[str, int] = {}
    for raw_line in (repoquery_stdout or "").splitlines():
        line = raw_line.strip()
        if not line or "\t" not in line:
            continue
        name, size_str = line.split("\t", 1)
        name = name.strip()
        size_str = size_str.strip()
        if not name or name in installed or not size_str.isdigit():
            continue
        size_val = int(size_str)
        if name not in by_name or size_val > by_name[name]:
            by_name[name] = size_val
    return sum(by_name.values()), len(by_name)


def evaluate_overlay_proof_status(diag: Dict[str, object]) -> Tuple[str, str, List[str]]:
    """Strictly evaluate whether genuine LayerOverlay attachment succeeded.

    Never fakes a pass on X11, LayerTop, or missing helper/plugin.
    Returns (status, summary, errors) where status is 'PASS' or 'FAIL'.
    """
    errors: List[str] = []

    session_type = str(diag.get("session_type") or "").strip().lower()
    wayland_display = str(diag.get("wayland_display") or "").strip()
    platform_name = str(diag.get("qt_platform") or "").strip().lower()
    shell_env = str(diag.get("shell_integration_env") or "").strip()
    plugin_path = str(diag.get("layer_shell_plugin_path") or "").strip()
    helper_loaded = bool(diag.get("helper_loaded", False))
    configure_rc = diag.get("configure_rc")
    confirmed_layer = diag.get("confirmed_layer")

    for err in diag.get("errors") or []:
        text = str(err).strip()
        if text and text not in errors:
            errors.append(text)

    if session_type and session_type != "wayland" and not wayland_display:
        errors.append(
            f"Session is '{session_type}' (not Wayland). wlr-layer-shell LayerOverlay requires a Wayland compositor."
        )
    if not wayland_display:
        errors.append("WAYLAND_DISPLAY is empty; no Wayland compositor socket detected.")
    if platform_name and platform_name != "wayland":
        errors.append(
            f"Qt platform plugin is '{platform_name}' instead of 'wayland'."
        )
    if "layer-shell" not in shell_env:
        errors.append(
            f"QT_WAYLAND_SHELL_INTEGRATION is '{shell_env or '(unset)'}', expected 'layer-shell'."
        )
    if not plugin_path:
        errors.append(
            "Qt 6 layer-shell Wayland plugin (liblayer-shell.so) was not found on disk."
        )
    if not helper_loaded:
        errors.append(
            "Compiled C++ helper libbuildui_layershell.so could not be loaded."
        )
    if configure_rc is not None and configure_rc != 0:
        errors.append(
            f"buildui_configure_layer_window() failed with error code {configure_rc}."
        )
    if confirmed_layer != 3:
        errors.append(
            f"Confirmed layer is {layer_name(confirmed_layer if isinstance(confirmed_layer, int) else None)}, "
            "NOT LayerOverlay (3). Refusing to fall back to LayerTop."
        )

    if errors:
        return (
            "FAIL",
            "LayerOverlay attachment FAILED — stopped without workaround.",
            errors,
        )

    return (
        "PASS",
        "LayerOverlay (3) confirmed active — ready for fullscreen game/video test.",
        [],
    )


def format_diagnostics_report(diag: Dict[str, object]) -> str:
    """Format a clean, screenshot- and log-friendly diagnostics report."""
    status, summary, errors = evaluate_overlay_proof_status(diag)
    lines = [
        "================================================================",
        f"BuildSlateOS v{PHASE0_VERSION} — Phase 0 LayerOverlay Diagnostics",
        f"Timestamp : {datetime.datetime.now().isoformat(timespec='seconds')}",
        f"Status    : {status} — {summary}",
        "================================================================",
        f"Qt Version               : {diag.get('qt_version', 'Unknown')}",
        f"PySide6 Version          : {diag.get('pyside6_version', 'Unknown')}",
        f"Python Version           : {diag.get('python_version', 'Unknown')}",
        f"Compositor               : {diag.get('compositor', 'Unknown')}",
        f"Session Type / Desktop   : {diag.get('session_type', 'Unknown')} / {diag.get('desktop_env', 'Unknown')}",
        f"WAYLAND_DISPLAY          : {diag.get('wayland_display', '(unset)') or '(unset)'}",
        f"Qt Platform Plugin       : {diag.get('qt_platform', 'Unknown')}",
        f"QT_WAYLAND_SHELL_INTEG   : {diag.get('shell_integration_env', '(unset)') or '(unset)'}",
        f"Layer-Shell Qt Plugin    : {diag.get('layer_shell_plugin_path', 'NOT FOUND') or 'NOT FOUND'}",
        f"Helper Library (.so)     : {diag.get('helper_path', 'NOT LOADED') or 'NOT LOADED'}",
        f"Helper Version           : {diag.get('helper_version', 'N/A') or 'N/A'}",
        f"Requested Layer          : {layer_name(diag.get('requested_layer'))}",
        f"Confirmed Layer          : {layer_name(diag.get('confirmed_layer'))}",
        f"Confirmed Anchors        : {anchors_to_names(diag.get('confirmed_anchors'))}",
        f"Keyboard Interactivity   : {keyboard_mode_name(diag.get('confirmed_keyboard'))}",
        f"Exclusive Zone           : {diag.get('confirmed_exclusive_zone', 'Unknown')}",
        f"Layer Scope              : {diag.get('confirmed_scope', '(unset)') or '(unset)'}",
        f"Window Geometry          : {diag.get('geometry', 'Unknown')}",
        f"Log File                 : {diag.get('log_path', str(DEFAULT_LOG_PATH))}",
    ]
    if errors:
        lines.append("----------------------------------------------------------------")
        lines.append("ERRORS:")
        for idx, err in enumerate(errors, 1):
            lines.append(f"  {idx}. {err}")
    else:
        lines.append("----------------------------------------------------------------")
        lines.append("ERRORS: None")
    lines.append("================================================================")
    return "\n".join(lines)


class Phase0Logger:
    """Timestamped logger writing to ~/.cache/buildui/phase0.log."""

    def __init__(self, log_path: Optional[Path] = None, reset: bool = False) -> None:
        self.log_path = Path(log_path) if log_path is not None else DEFAULT_LOG_PATH
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if reset:
            header = (
                f"# BuildSlateOS Phase 0 LayerOverlay Proof Log\n"
                f"# Started: {datetime.datetime.now().isoformat(timespec='seconds')}\n\n"
            )
            self.log_path.write_text(header, encoding="utf-8")

    def log(self, section: str, message: str) -> None:
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] [{section}] {message}\n"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(line)

    def write_block(self, text: str) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write("\n" + text.rstrip() + "\n\n")


def find_layer_shell_qt_plugin(search_dirs: Optional[Sequence[str]] = None) -> str:
    """Locate Fedora's Qt 6 layer-shell Wayland integration plugin on disk."""
    candidates = list(search_dirs) if search_dirs is not None else [
        "/usr/lib64/qt6/plugins/wayland-shell-integration/liblayer-shell.so",
        "/usr/lib/qt6/plugins/wayland-shell-integration/liblayer-shell.so",
        "/usr/lib/x86_64-linux-gnu/qt6/plugins/wayland-shell-integration/liblayer-shell.so",
    ]
    for path_str in candidates:
        if os.path.isfile(path_str):
            return path_str
    return ""
