"""Unit tests for the GitHub self-updater, security safeguards, atomic rollback, and animated splash handoff."""

from __future__ import annotations

import io
import json
import os
import stat
import sys
import tarfile
import tempfile
import threading
import types
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from buildui.backend.updater import (
    GITHUB_REPO_URL,
    apply_staged_update,
    check_github_update,
    compare_versions,
    download_update_archive,
    load_update_state,
    safe_extract_archive,
    save_update_state,
    stage_updater_runtime,
    validate_github_url,
)
from buildui.paths import BuildUILogger


class _FakeHTTPResponse:
    def __init__(self, body: bytes, headers: dict | None = None) -> None:
        self._buf = io.BytesIO(body)
        self.headers = headers or {"Content-Length": str(len(body))}

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *_a: object) -> None:
        return None


class _FakeOpener:
    def __init__(self, routes: dict) -> None:
        self._routes = routes

    def open(self, req, timeout: float = 10.0):  # noqa: ARG002
        url = req.full_url if hasattr(req, "full_url") else str(req)
        entry = self._routes.get(url)
        if isinstance(entry, Exception):
            raise entry
        if entry is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if isinstance(entry, bytes):
            return _FakeHTTPResponse(entry)
        return _FakeHTTPResponse(json.dumps(entry).encode("utf-8"))


def _make_valid_tar_gz(path: Path, prefix: str = "LocalEClown-BuildSlateOS-abc123/buildslateos", version: str = "0.7.0") -> None:
    files = {
        f"{prefix}/bootstrap.py": b"#!/usr/bin/env python3\nprint('boot')\n",
        f"{prefix}/Launch BuildSlateOS": b"#!/usr/bin/env bash\nexec python3 bootstrap.py\n",
        f"{prefix}/buildui/__init__.py": f'PRODUCT_NAME = "BuildSlateOS"\nVERSION = "{version}"\n'.encode("utf-8"),
        f"{prefix}/buildui/app.py": b"#!/usr/bin/env python3\n# updated app\n",
        f"{prefix}/buildui/qml/Main.qml": b"import QtQuick\nWindow {}\n",
    }
    with tarfile.open(path, "w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


class GitHubUpdaterTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg_dir = self.tmp / "cfg"
        self.cfg_dir.mkdir()
        self.install_dir = self.tmp / "install"
        self.install_dir.mkdir()
        self.logger = BuildUILogger(self.tmp / "phase1.log", reset=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_version_comparison_handles_phase_tags_and_v_prefix(self) -> None:
        self.assertEqual(compare_versions("0.6.0-phase2.2", "v0.6.1"), -1)
        self.assertEqual(compare_versions("0.6.0-phase2.2", "v0.6.0"), -1)
        self.assertEqual(compare_versions("0.6.0-phase2.2", "0.6.0-phase2.3"), -1)
        self.assertEqual(compare_versions("0.6.0-phase2.2", "v0.6.0-phase2.2"), 0)
        self.assertEqual(compare_versions("0.7.0", "v0.6.0-phase2.2"), 1)

    def test_url_allowlist_accepts_github_https_and_rejects_untrusted_hosts_and_http(self) -> None:
        self.assertTrue(
            validate_github_url("https://api.github.com/repos/LocalEClown/BuildSlateOS/releases/latest").startswith("https://")
        )
        self.assertTrue(
            validate_github_url("https://codeload.github.com/LocalEClown/BuildSlateOS/tar.gz/deadbeef").startswith("https://")
        )
        for bad in (
            "http://github.com/LocalEClown/BuildSlateOS",
            "https://evil.example.com/BuildSlateOS.tar.gz",
            "https://127.0.0.1/release.tar.gz",
            "https://localhost/release.tar.gz",
            "https://user:pass@github.com/LocalEClown/BuildSlateOS",
            "https://github.com:8443/LocalEClown/BuildSlateOS",
            "file:///etc/passwd",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad}"):
                validate_github_url(bad)

    def test_check_github_update_release_asset_selection_and_version_check(self) -> None:
        opener = _FakeOpener(
            {
                "https://api.github.com/repos/LocalEClown/BuildSlateOS/releases/latest": {
                    "tag_name": "v0.7.0",
                    "name": "BuildSlateOS v0.7.0",
                    "body": "Added smooth animated updater splashscreen.",
                    "published_at": "2026-12-06T20:00:00Z",
                    "html_url": f"{GITHUB_REPO_URL}/releases/tag/v0.7.0",
                    "tarball_url": "https://api.github.com/repos/LocalEClown/BuildSlateOS/tarball/v0.7.0",
                    "assets": [
                        {
                            "name": "buildslateos-v0.7.0-windows-demo.zip",
                            "browser_download_url": "https://github.com/LocalEClown/BuildSlateOS/releases/download/v0.7.0/buildslateos-v0.7.0-windows-demo.zip",
                            "size": 999999,
                        },
                        {
                            "name": "buildslateos-v0.7.0-linux.tar.gz",
                            "browser_download_url": "https://github.com/LocalEClown/BuildSlateOS/releases/download/v0.7.0/buildslateos-v0.7.0-linux.tar.gz",
                            "size": 245000,
                        },
                    ],
                }
            }
        )
        res = check_github_update(
            current_version="0.6.0-phase2.2",
            config_dir=self.cfg_dir,
            install_dir=self.install_dir,
            logger=self.logger,
            opener=opener,
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.update_available)
        self.assertEqual(res.source_kind, "release")
        self.assertEqual(res.remote_tag, "v0.7.0")
        self.assertEqual(res.asset_name, "buildslateos-v0.7.0-linux.tar.gz")
        self.assertEqual(res.archive_format, "tar.gz")

        # Same version reports up to date
        res_same = check_github_update(
            current_version="0.7.0",
            config_dir=self.cfg_dir,
            install_dir=self.install_dir,
            logger=self.logger,
            opener=opener,
        )
        self.assertTrue(res_same.ok)
        self.assertFalse(res_same.update_available)

    def test_check_github_update_404_release_falls_back_to_default_branch_commit(self) -> None:
        sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
        opener = _FakeOpener(
            {
                "https://api.github.com/repos/LocalEClown/BuildSlateOS/releases/latest": urllib.error.HTTPError(
                    "https://api.github.com/repos/LocalEClown/BuildSlateOS/releases/latest", 404, "Not Found", {}, None
                ),
                "https://api.github.com/repos/LocalEClown/BuildSlateOS": {"default_branch": "main"},
                "https://api.github.com/repos/LocalEClown/BuildSlateOS/commits/main": {
                    "sha": sha,
                    "html_url": f"{GITHUB_REPO_URL}/commit/{sha}",
                    "commit": {
                        "message": "Phase 3 preview splash",
                        "committer": {"date": "2026-12-06T22:00:00Z"},
                    },
                },
                f"https://raw.githubusercontent.com/LocalEClown/BuildSlateOS/{sha}/buildslateos/buildui/__init__.py": b'VERSION = "0.6.1"\n',
            }
        )
        res = check_github_update(
            current_version="0.6.0-phase2.2",
            config_dir=self.cfg_dir,
            install_dir=self.install_dir,
            logger=self.logger,
            opener=opener,
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.update_available)
        self.assertEqual(res.source_kind, "branch")
        self.assertEqual(res.remote_sha, sha)
        self.assertEqual(res.remote_version, "0.6.1")
        self.assertIn("codeload.github.com", res.download_url)

        # Once update_state records the same commit SHA & version, subsequent check reports up to date
        save_update_state(self.cfg_dir, {"commitSha": sha, "version": "0.6.1"}, logger=self.logger)
        self.assertEqual(load_update_state(self.cfg_dir).get("commitSha"), sha)
        res_again = check_github_update(
            current_version="0.6.1",
            config_dir=self.cfg_dir,
            install_dir=self.install_dir,
            logger=self.logger,
            opener=opener,
        )
        self.assertTrue(res_again.ok)
        self.assertFalse(res_again.update_available)

    def test_check_github_update_handles_http_errors_and_network_offline_with_logging(self) -> None:
        offline_opener = _FakeOpener(
            {
                "https://api.github.com/repos/LocalEClown/BuildSlateOS/releases/latest": urllib.error.URLError("DNS lookup failed"),
            }
        )
        res = check_github_update(
            current_version="0.6.0-phase2.2",
            config_dir=self.cfg_dir,
            install_dir=self.install_dir,
            logger=self.logger,
            opener=offline_opener,
        )
        self.assertFalse(res.ok)
        self.assertIn("internet", res.error.lower())
        self.assertIn("UPDATE_ERROR", (self.tmp / "phase1.log").read_text(encoding="utf-8"))

    def test_safe_extract_tar_and_zip_blocks_traversal_and_symlinks(self) -> None:
        # 1. Valid tar.gz with nested buildslateos/ root
        good_tar = self.tmp / "good.tar.gz"
        _make_valid_tar_gz(good_tar, prefix="LocalEClown-BuildSlateOS-1234/buildslateos", version="0.7.1")
        payload = safe_extract_archive(good_tar, self.tmp / "ext_good", logger=self.logger)
        self.assertTrue((payload / "buildui" / "app.py").is_file())
        self.assertIn("0.7.1", (payload / "buildui" / "__init__.py").read_text(encoding="utf-8"))

        # 2. Malicious tar with ../ path traversal
        evil_tar = self.tmp / "evil_traversal.tar.gz"
        with tarfile.open(evil_tar, "w:gz") as tf:
            info = tarfile.TarInfo(name="../../pwned.txt")
            info.size = 4
            tf.addfile(info, io.BytesIO(b"evil"))
        with self.assertRaises(ValueError):
            safe_extract_archive(evil_tar, self.tmp / "ext_evil_tar", logger=self.logger)

        # 3. Malicious tar with symlink
        sym_tar = self.tmp / "evil_sym.tar.gz"
        with tarfile.open(sym_tar, "w:gz") as tf:
            info = tarfile.TarInfo(name="buildslateos/link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tf.addfile(info)
        with self.assertRaises(ValueError):
            safe_extract_archive(sym_tar, self.tmp / "ext_sym_tar", logger=self.logger)

        # 4. Malicious zip with zip-slip
        evil_zip = self.tmp / "evil.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escape.txt", "bad")
        with self.assertRaises(ValueError):
            safe_extract_archive(evil_zip, self.tmp / "ext_evil_zip", logger=self.logger)

    def test_download_apply_exec_bits_and_automatic_rollback_on_error(self) -> None:
        # Prepare existing install
        (self.install_dir / "buildui" / "qml").mkdir(parents=True)
        (self.install_dir / "bootstrap.py").write_text("# old boot\n", encoding="utf-8")
        (self.install_dir / "buildui" / "__init__.py").write_text('VERSION = "0.6.0-old"\n', encoding="utf-8")
        (self.install_dir / "buildui" / "app.py").write_text("# old app\n", encoding="utf-8")
        (self.install_dir / "buildui" / "obsolete_old.py").write_text("# remove me\n", encoding="utf-8")
        (self.install_dir / "buildui" / "qml" / "Main.qml").write_text("Window {}\n", encoding="utf-8")

        tar_src = self.tmp / "release.tar.gz"
        _make_valid_tar_gz(tar_src, version="0.8.0")
        dl_url = "https://codeload.github.com/LocalEClown/BuildSlateOS/tar.gz/deadbeef"
        opener = _FakeOpener({dl_url: tar_src.read_bytes()})

        progress_calls = []
        dl_path, fmt = download_update_archive(
            dl_url,
            self.tmp / "downloaded.archive",
            on_progress=lambda a, b: progress_calls.append((a, b)),
            logger=self.logger,
            opener=opener,
        )
        self.assertEqual(fmt, "tar.gz")
        self.assertTrue(len(progress_calls) >= 1)

        payload_root = safe_extract_archive(dl_path, self.tmp / "extracted", logger=self.logger)
        res = apply_staged_update(payload_root, self.install_dir, self.tmp / "backup", logger=self.logger)
        self.assertTrue(res["ok"])
        self.assertIn("0.8.0", (self.install_dir / "buildui" / "__init__.py").read_text(encoding="utf-8"))
        self.assertFalse((self.install_dir / "buildui" / "obsolete_old.py").exists())
        launcher_mode = (self.install_dir / "Launch BuildSlateOS").stat().st_mode
        self.assertTrue(bool(launcher_mode & stat.S_IXUSR))

        # Now simulate a mid-swap crash and verify automatic rollback restores v0.8.0 cleanly!
        tar_bad = self.tmp / "release_v09.tar.gz"
        _make_valid_tar_gz(tar_bad, version="0.9.0-broken")
        payload_bad = safe_extract_archive(tar_bad, self.tmp / "extracted_bad", logger=self.logger)

        real_replace = os.replace
        install_writes = [0]
        install_prefix = str(self.install_dir.resolve()) + os.sep

        def _flaky_replace(src: object, dst: object) -> None:
            dst_resolved = str(Path(str(dst)).resolve())
            if dst_resolved.startswith(install_prefix):
                install_writes[0] += 1
                if install_writes[0] == 2:
                    raise OSError("Simulated disk I/O error mid-update")
            real_replace(src, dst)  # type: ignore[arg-type]

        with mock.patch("buildui.backend.updater.os.replace", side_effect=_flaky_replace):
            with self.assertRaises(OSError):
                apply_staged_update(payload_bad, self.install_dir, self.tmp / "backup2", logger=self.logger)

        # Rollback must have restored 0.8.0 intact!
        self.assertIn("0.8.0", (self.install_dir / "buildui" / "__init__.py").read_text(encoding="utf-8"))
        self.assertIn("UPDATE_ROLLBACK", (self.tmp / "phase1.log").read_text(encoding="utf-8"))

    def test_stage_updater_runtime_copies_standalone_splash_to_cache(self) -> None:
        cache_dir = self.tmp / "cache"
        splash_py = stage_updater_runtime(ROOT, cache_dir, logger=self.logger)
        self.assertTrue(splash_py.is_file())
        self.assertTrue((cache_dir / "updater_runtime" / "buildui" / "qml" / "UpdaterSplash.qml").is_file())
        self.assertTrue((cache_dir / "updater_runtime" / "buildui" / "backend" / "updater.py").is_file())

    def test_controller_check_for_updates_and_splash_handoff_with_stubbed_pyside6(self) -> None:
        class _DummySignal:
            def __init__(self, *_a: object, **_kw: object) -> None:
                self._cb = []

            def connect(self, fn: object) -> None:
                self._cb.append(fn)

            def emit(self, *args: object) -> None:
                for fn in list(self._cb):
                    fn(*args)

        class _SignalDescriptor:
            def __init__(self, *_a: object, **_kw: object) -> None:
                pass

            def __set_name__(self, _owner: object, name: str) -> None:
                self._name = f"__sig_{name}"

            def __get__(self, obj: object, _objtype: object = None) -> object:
                if obj is None:
                    return self
                if not hasattr(obj, self._name):
                    setattr(obj, self._name, _DummySignal())
                return getattr(obj, self._name)

        class _QObject:
            def __init__(self, *_a: object, **_kw: object) -> None:
                pass

        class _QAbstractListModel(_QObject):
            def beginResetModel(self) -> None:
                pass

            def endResetModel(self) -> None:
                pass

            dataChanged = _SignalDescriptor()

        class _QTimer(_QObject):
            timeout = _SignalDescriptor()

            def setInterval(self, _ms: int) -> None:
                pass

            def start(self) -> None:
                pass

            def stop(self) -> None:
                pass

        quit_called = threading.Event()
        qt_core = types.ModuleType("PySide6.QtCore")
        qt_core.Property = lambda _t, **_kw: (lambda fn: property(fn))
        qt_core.QAbstractListModel = _QAbstractListModel
        qt_core.QModelIndex = type("QModelIndex", (), {"isValid": lambda self: False})
        qt_core.QObject = _QObject
        qt_core.QTimer = _QTimer
        qt_core.Qt = types.SimpleNamespace(UserRole=256, DisplayRole=0)
        qt_core.QUrl = types.SimpleNamespace(fromLocalFile=lambda p: p)
        qt_core.Signal = _SignalDescriptor
        qt_core.Slot = lambda *_a, **_kw: (lambda fn: fn)
        qt_core.qVersion = lambda: "6.8.0-stub"

        qt_gui = types.ModuleType("PySide6.QtGui")
        qt_gui.QFontDatabase = types.SimpleNamespace(addApplicationFont=lambda _p: 1)
        qt_gui.QGuiApplication = type("QGuiApplication", (), {"quit": staticmethod(lambda: quit_called.set())})

        qt_qml = types.ModuleType("PySide6.QtQml")
        qt_qml.QQmlApplicationEngine = _QObject

        pyside6 = types.ModuleType("PySide6")
        pyside6.__version__ = "6.8.0-stub"
        pyside6.QtCore = qt_core
        pyside6.QtGui = qt_gui
        pyside6.QtQml = qt_qml

        with mock.patch.dict(
            sys.modules,
            {
                "PySide6": pyside6,
                "PySide6.QtCore": qt_core,
                "PySide6.QtGui": qt_gui,
                "PySide6.QtQml": qt_qml,
            },
        ):
            sys.modules.pop("buildui.app", None)
            import buildui.app as app_mod

            with (
                mock.patch.object(app_mod.EvdevControllerManager, "start"),
                mock.patch.object(app_mod.BuildUIController, "rescanLibrary"),
                mock.patch.object(app_mod.BuildUIController, "_init_steam_background_and_guard"),
            ):
                ctrl = app_mod.BuildUIController(
                    windowed=True,
                    platform_name="wayland",
                    logger=self.logger,
                    config_dir=self.cfg_dir,
                    legacy_dir=self.tmp / "no_legacy",
                )

            # 1. checkForUpdates populates modal state cleanly
            fake_result = types.SimpleNamespace(
                to_dict=lambda: {
                    "ok": True,
                    "update_available": True,
                    "remote_version": "0.7.0",
                    "remote_tag": "v0.7.0",
                    "remote_sha": "",
                    "release_name": "BuildSlateOS v0.7.0",
                    "release_notes": "New animated updater.",
                    "published_at": "2026-12-06T22:00:00Z",
                    "download_url": "https://github.com/LocalEClown/BuildSlateOS/releases/download/v0.7.0/buildslateos-linux.tar.gz",
                    "archive_format": "tar.gz",
                    "download_size_bytes": 1048576,
                    "status_message": "Update available: v0.7.0",
                }
            )
            done_evt = threading.Event()
            ctrl.updateChanged.connect(lambda: (not ctrl.updateChecking) and done_evt.set())
            with mock.patch.object(app_mod, "check_github_update", return_value=fake_result):
                ctrl.checkForUpdates()
                self.assertTrue(done_evt.wait(timeout=3.0))

            self.assertTrue(ctrl.updateModalOpen)
            self.assertTrue(ctrl.updateAvailable)
            self.assertTrue(ctrl.updateCanInstall)
            self.assertEqual(ctrl.updateRemoteLabel, "v0.7.0")
            self.assertEqual(ctrl.updateSizeLabel, "1.0 MB")

            # 2. startUpdateAndRestart spawns splash, waits for ready JSON, then quits app.py cleanly
            fake_proc = mock.MagicMock()
            fake_proc.stdout = io.StringIO('{"event": "ready", "platform": "wayland"}\n')
            fake_proc.poll.return_value = None

            with (
                mock.patch.object(app_mod, "get_buildui_cache_dir", return_value=self.tmp / "cache"),
                mock.patch.object(app_mod.subprocess, "Popen", return_value=fake_proc) as popen_mock,
            ):
                ctrl.startUpdateAndRestart(100, 80, 1440, 860)
                self.assertTrue(quit_called.wait(timeout=3.0))
                self.assertTrue(popen_mock.called)
                cmd_passed = popen_mock.call_args[0][0]
                self.assertIn("--download-url", cmd_passed)
                self.assertIn("--parent-pid", cmd_passed)

            ctrl.shutdown()
            sys.modules.pop("buildui.app", None)

    def test_updater_qml_files_structural_and_controller_integrity(self) -> None:
        qml_dir = ROOT / "buildui" / "qml"
        for name in ("UpdateModal.qml", "UpdaterSplash.qml", "AboutDialog.qml", "Main.qml"):
            txt = (qml_dir / name).read_text(encoding="utf-8")
            self.assertEqual(txt.count("{"), txt.count("}"), f"Unbalanced braces in {name}")
            self.assertNotIn("GaussianBlur", txt)
            self.assertNotIn("FastBlur", txt)
            self.assertNotIn("MultiEffect", txt)
            self.assertNotIn("parent.requestPaint()", txt)

        about_txt = (qml_dir / "AboutDialog.qml").read_text(encoding="utf-8")
        self.assertIn("Check for Updates", about_txt)
        self.assertIn("shell.checkForUpdates()", about_txt)
        self.assertIn("LocalEClown/BuildSlateOS", about_txt)

        upd_txt = (qml_dir / "UpdateModal.qml").read_text(encoding="utf-8")
        self.assertIn("shell.startUpdateAndRestart", upd_txt)
        self.assertIn("onPadAction", upd_txt)

        splash_txt = (qml_dir / "UpdaterSplash.qml").read_text(encoding="utf-8")
        self.assertIn("RotationAnimation", splash_txt)
        self.assertIn("onFadeOutRequested", splash_txt)
        self.assertIn("updater.relaunchPrevious()", splash_txt)

        main_txt = (qml_dir / "Main.qml").read_text(encoding="utf-8")
        self.assertIn("UpdateModal", main_txt)
        self.assertIn("shell.updateModalOpen", main_txt)


if __name__ == "__main__":
    unittest.main()
