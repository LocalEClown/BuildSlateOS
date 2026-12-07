#!/usr/bin/env python3
"""Unit tests for BuildSlateOS v0.6.0 Phase 0 Overlay Proof pure logic."""

import tempfile
import unittest
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from phase0_core import (  # noqa: E402
    ANCHOR_BOTTOM,
    ANCHOR_LEFT,
    ANCHOR_RIGHT,
    ANCHOR_TOP,
    Phase0Logger,
    anchors_to_names,
    classify_missing_packages,
    compute_repoquery_download_bytes,
    evaluate_overlay_proof_status,
    format_bytes,
    format_diagnostics_report,
    keyboard_mode_name,
    layer_name,
    parse_dnf_download_size,
)


class TestPhase0Core(unittest.TestCase):
    def test_package_classification_splits_runtime_and_build_tools(self):
        # Typical Fedora KDE host already has layer-shell-qt, qt6-qtwayland, qt6-qtdeclarative
        installed = {"layer-shell-qt", "qt6-qtwayland", "qt6-qtdeclarative", "pkgconfig"}
        res = classify_missing_packages(installed, need_build_tools=True)
        self.assertEqual([s.rpm for s in res["runtime"]], ["python3-pyside6"])
        self.assertEqual(
            [s.rpm for s in res["build_tools"]],
            ["layer-shell-qt-devel", "qt6-qtbase-devel", "gcc-c++"],
        )
        self.assertEqual(len(res["all_missing"]), 4)

    def test_package_classification_skips_build_tools_when_cached_so_exists(self):
        installed = {"python3-pyside6", "layer-shell-qt", "qt6-qtwayland", "qt6-qtdeclarative"}
        res = classify_missing_packages(installed, need_build_tools=False)
        self.assertEqual(res["runtime"], [])
        self.assertEqual(res["build_tools"], [])
        self.assertEqual(res["all_missing"], [])

    def test_parse_dnf5_summary_output(self):
        dnf5_out = (
            "Transaction Summary:\n"
            " Installing: 14 packages\n\n"
            "Total size of inbound packages is 48 MiB. Need to download 42.5 MiB.\n"
            "After this operation, 185 MiB extra will be used (install 185 MiB, remove 0 B).\n"
            "Operation aborted by the user.\n"
        )
        parsed = parse_dnf_download_size(dnf5_out)
        self.assertEqual(parsed["source"], "dnf5-summary")
        self.assertAlmostEqual(parsed["download_bytes"], int(round(42.5 * 1024 * 1024)), delta=2)
        self.assertIn("42.5 MB", parsed["download_label"])
        self.assertIn("185.0 MB", parsed["installed_label"])

    def test_parse_dnf4_summary_output(self):
        dnf4_out = (
            "Transaction Summary\n"
            "Install  8 Packages\n\n"
            "Total download size: 31 M\n"
            "Installed size: 120 M\n"
            "Operation aborted.\n"
        )
        parsed = parse_dnf_download_size(dnf4_out)
        self.assertEqual(parsed["source"], "dnf4-summary")
        self.assertEqual(parsed["download_bytes"], 31 * 1024 * 1024)
        self.assertIn("31.0 MB", parsed["download_label"])
        self.assertEqual(parsed["installed_label"], "120.0 MB")

    def test_parse_dnf_unknown_output_degrades_honestly(self):
        parsed = parse_dnf_download_size("Error: This command has to be run with superuser privileges.")
        self.assertIsNone(parsed["download_bytes"])
        self.assertIn("Unable to pre-calculate", parsed["download_label"])

    def test_repoquery_subtracts_installed_and_deduplicates(self):
        rq_out = (
            "python3-pyside6\t15728640\n"
            "python3-pyside6\t15728640\n"
            "qt6-qtbase\t4194304\n"
            "layer-shell-qt-devel\t24576\n"
            "gcc-c++\t14680064\n"
        )
        total, count = compute_repoquery_download_bytes(rq_out, installed_names={"qt6-qtbase"})
        self.assertEqual(count, 3)
        self.assertEqual(total, 15728640 + 24576 + 14680064)
        self.assertEqual(format_bytes(total), "29.0 MB")

    def test_layer_anchors_keyboard_decoders(self):
        self.assertEqual(layer_name(3), "LayerOverlay (3)")
        self.assertEqual(layer_name(2), "LayerTop (2)")
        self.assertEqual(anchors_to_names(ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_RIGHT), "Top | Bottom | Right")
        self.assertEqual(anchors_to_names(ANCHOR_LEFT), "Left")
        self.assertEqual(anchors_to_names(0), "None (0)")
        self.assertIn("OnDemand", keyboard_mode_name(2))
        self.assertIn("None", keyboard_mode_name(0))

    def test_strict_pass_requires_confirmed_layer_overlay(self):
        base_ok = {
            "qt_version": "6.8.2",
            "pyside6_version": "6.8.2",
            "python_version": "3.13.1",
            "compositor": "kwin_wayland 6.3.2",
            "session_type": "wayland",
            "desktop_env": "KDE",
            "wayland_display": "wayland-0",
            "qt_platform": "wayland",
            "shell_integration_env": "layer-shell",
            "layer_shell_plugin_path": "/usr/lib64/qt6/plugins/wayland-shell-integration/liblayer-shell.so",
            "helper_loaded": True,
            "helper_path": "/home/user/.cache/buildui/libbuildui_layershell.so",
            "helper_version": "buildui-layershell-0.6.0-phase0",
            "requested_layer": 3,
            "configure_rc": 0,
            "confirmed_layer": 3,
            "confirmed_anchors": ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_RIGHT,
            "confirmed_keyboard": 2,
            "confirmed_exclusive_zone": -1,
            "confirmed_scope": "buildui-overlay-proof",
            "geometry": "410x1048 @ (0, 0)",
            "errors": [],
        }
        status, summary, errors = evaluate_overlay_proof_status(base_ok)
        self.assertEqual(status, "PASS")
        self.assertEqual(errors, [])
        self.assertIn("LayerOverlay (3)", summary)

        # Must FAIL honestly if confirmed layer fell back to LayerTop (2)!
        bad_top = dict(base_ok, confirmed_layer=2)
        status2, _, errors2 = evaluate_overlay_proof_status(bad_top)
        self.assertEqual(status2, "FAIL")
        self.assertTrue(any("LayerTop (2)" in e for e in errors2))

        # Must FAIL honestly if running on X11!
        bad_x11 = dict(base_ok, session_type="x11", wayland_display="", qt_platform="xcb")
        status3, _, errors3 = evaluate_overlay_proof_status(bad_x11)
        self.assertEqual(status3, "FAIL")
        self.assertTrue(any("not Wayland" in e for e in errors3))

    def test_report_and_phase0_logger(self):
        with tempfile.TemporaryDirectory() as td:
            log_file = Path(td) / "phase0.log"
            logger = Phase0Logger(log_file, reset=True)
            logger.log("TEST", "Hello Phase 0")
            report = format_diagnostics_report(
                {
                    "qt_version": "6.8.2",
                    "compositor": "kwin_wayland 6.3.2",
                    "session_type": "wayland",
                    "wayland_display": "wayland-0",
                    "qt_platform": "wayland",
                    "shell_integration_env": "layer-shell",
                    "layer_shell_plugin_path": "/usr/lib64/qt6/plugins/wayland-shell-integration/liblayer-shell.so",
                    "helper_loaded": True,
                    "configure_rc": 0,
                    "confirmed_layer": 3,
                    "confirmed_anchors": ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_RIGHT,
                    "confirmed_keyboard": 2,
                    "confirmed_exclusive_zone": -1,
                    "confirmed_scope": "buildui-overlay-proof",
                    "log_path": str(log_file),
                }
            )
            logger.write_block(report)
            content = log_file.read_text(encoding="utf-8")
            self.assertIn("PASS", content)
            self.assertIn("LayerOverlay (3)", content)
            self.assertIn("Top | Bottom | Right", content)
            self.assertIn("kwin_wayland 6.3.2", content)


if __name__ == "__main__":
    unittest.main()
