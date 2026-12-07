"""Pure stdlib bootstrap dependency classification and DNF download-size parsing for Phase 1."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class PackageSpec:
    rpm: str
    category: str  # "runtime" | "build_tools"
    reason: str


PHASE1_RUNTIME_PACKAGES: Tuple[PackageSpec, ...] = (
    PackageSpec(
        rpm="python3-pyside6",
        category="runtime",
        reason="Native Qt 6 + QML interface runtime for BuildSlateOS (matches Fedora system Qt 6).",
    ),
    PackageSpec(
        rpm="qt6-qtwayland",
        category="runtime",
        reason="Qt 6 Wayland platform plugin for native 60 fps rendering on Fedora KDE.",
    ),
    PackageSpec(
        rpm="qt6-qtdeclarative",
        category="runtime",
        reason="Qt 6 QML / QtQuick scene-graph engine.",
    ),
    PackageSpec(
        rpm="qt6-qtmultimedia",
        category="runtime",
        reason="Qt 6 Multimedia backend for hero video playback (with automatic stock-Fedora fallback).",
    ),
    PackageSpec(
        rpm="qt6-qtsvg",
        category="runtime",
        reason="Crisp two-tone vector SVG rendering for all eight storefront dock icons.",
    ),
    PackageSpec(
        rpm="layer-shell-qt",
        category="runtime",
        reason="KDE Wayland wlr-layer-shell library used by BuildSlateOS overlays.",
    ),
)

PHASE1_BUILD_TOOL_PACKAGES: Tuple[PackageSpec, ...] = (
    PackageSpec(
        rpm="layer-shell-qt-devel",
        category="build_tools",
        reason="C++ headers & linker symlink for the tiny LayerOverlay helper (Phases 0–5 only).",
    ),
    PackageSpec(
        rpm="qt6-qtbase-devel",
        category="build_tools",
        reason="Qt 6 C++ headers needed once if the cached overlay helper needs building.",
    ),
    PackageSpec(
        rpm="gcc-c++",
        category="build_tools",
        reason="C++ compiler used once (~2s) to cache libbuildui_layershell.so.",
    ),
    PackageSpec(
        rpm="pkgconfig",
        category="build_tools",
        reason="Resolves Qt 6 include/library flags automatically during helper build.",
    ),
)


def classify_phase1_missing(
    installed_rpms: Iterable[str],
    need_build_tools: bool = False,
) -> Dict[str, List[PackageSpec]]:
    """Split missing Fedora RPMs into Runtime vs. Temporary Compiler/Build-Tool sections."""
    installed = {p.strip() for p in installed_rpms if p and p.strip()}
    missing_runtime = [spec for spec in PHASE1_RUNTIME_PACKAGES if spec.rpm not in installed]
    missing_build = (
        [spec for spec in PHASE1_BUILD_TOOL_PACKAGES if spec.rpm not in installed]
        if need_build_tools
        else []
    )
    return {
        "runtime": missing_runtime,
        "build_tools": missing_build,
        "all_missing": missing_runtime + missing_build,
    }


_UNITS: Dict[str, float] = {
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


def parse_size_bytes(val_str: str, unit_str: str) -> Optional[int]:
    try:
        val = float(val_str.replace(",", "").strip())
    except ValueError:
        return None
    mult = _UNITS.get(unit_str.strip().lower())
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
    """Parse DNF5 and DNF4 dry-run output for download & installed sizes."""
    combined = f"{stdout or ''}\n{stderr or ''}"
    download_bytes: Optional[int] = None
    installed_bytes: Optional[int] = None
    source = "unknown"

    m = re.search(r"Need\s+to\s+download\s+([0-9][0-9.,]*)\s*([KMG]?i?B)\b", combined, re.I)
    if m:
        download_bytes = parse_size_bytes(m.group(1), m.group(2))
        source = "dnf5-summary"

    if download_bytes is None:
        m = re.search(r"Total\s+size\s+of\s+inbound\s+packages\s+is\s+([0-9][0-9.,]*)\s*([KMG]?i?B)\b", combined, re.I)
        if m:
            download_bytes = parse_size_bytes(m.group(1), m.group(2))
            source = "dnf5-inbound"

    if download_bytes is None:
        m = re.search(r"Total\s+download\s+size\s*:\s*([0-9][0-9.,]*)\s*([KMG]?i?B|[KMGkmg])\b", combined, re.I)
        if m:
            download_bytes = parse_size_bytes(m.group(1), m.group(2))
            source = "dnf4-summary"

    m_inst = re.search(r"After\s+this\s+operation,\s*([0-9][0-9.,]*)\s*([KMG]?i?B)\s+extra\s+will\s+be\s+used", combined, re.I)
    if m_inst:
        installed_bytes = parse_size_bytes(m_inst.group(1), m_inst.group(2))
    else:
        m_inst4 = re.search(r"Installed\s+size\s*:\s*([0-9][0-9.,]*)\s*([KMG]?i?B|[KMGkmg])\b", combined, re.I)
        if m_inst4:
            installed_bytes = parse_size_bytes(m_inst4.group(1), m_inst4.group(2))

    if download_bytes is not None:
        dl_label = format_bytes(download_bytes)
        if download_bytes > 0:
            dl_label = f"{dl_label} (including dependencies)"
    else:
        dl_label = "Unable to pre-calculate (offline or DNF metadata refresh needed)"

    return {
        "download_bytes": download_bytes,
        "download_label": dl_label,
        "installed_bytes": installed_bytes,
        "installed_label": format_bytes(installed_bytes) if installed_bytes is not None else "Unknown",
        "source": source,
    }


def compute_repoquery_download_bytes(repoquery_stdout: str, installed_names: Iterable[str]) -> Tuple[int, int]:
    installed = {n.strip() for n in installed_names if n and n.strip()}
    by_name: Dict[str, int] = {}
    for raw_line in (repoquery_stdout or "").splitlines():
        line = raw_line.strip()
        if not line or "\t" not in line:
            continue
        name, size_str = line.split("\t", 1)
        name, size_str = name.strip(), size_str.strip()
        if not name or name in installed or not size_str.isdigit():
            continue
        size_val = int(size_str)
        if name not in by_name or size_val > by_name[name]:
            by_name[name] = size_val
    return sum(by_name.values()), len(by_name)
