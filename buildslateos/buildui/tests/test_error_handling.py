"""Unit tests for try/except error handling and structured logging across Linux BuildSlateOS modules."""

from __future__ import annotations

import errno
import io
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from buildui.backend.config_store import ConfigStore
from buildui.backend.evdev_input import EvdevControllerManager, EvdevDeviceInfo
from buildui.backend.game_launcher import (
    GameProcessSession,
    LaunchSpec,
    apply_steam_silent_config,
    build_launch_spec,
    resume_orphaned_paused_games,
)
from buildui.backend.library_scanner import scan_full_library
from buildui.layershell_helper import LayerShellBridge
from buildui.migrator import initialize_fresh_profile, migrate_from_v05
from buildui.paths import BuildUILogger, safe_log_error


class ErrorHandlingAndLoggingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.log_path = self.tmp_path / "phase1.log"
        self.logger = BuildUILogger(self.log_path, reset=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _read_log(self) -> str:
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def test_logger_thread_safety_and_log_exception(self) -> None:
        errors = []

        def _worker(idx: int) -> None:
            try:
                for j in range(10):
                    self.logger.log("THREAD_TEST", f"worker={idx} step={j}")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        try:
            raise ValueError("boom-test-value")
        except ValueError as exc:
            summary = self.logger.log_exception("UNIT_ERR", "Something broke", exc, include_traceback=True)
        self.assertIn("Something broke", summary)
        self.assertIn("ValueError: boom-test-value", summary)

        log_text = self._read_log()
        self.assertIn("[UNIT_ERR] Something broke: ValueError: boom-test-value", log_text)
        self.assertIn("Traceback (most recent call last):", log_text)

    def test_logger_unwritable_path_falls_back_to_stderr(self) -> None:
        # Directory path cannot be opened as a file for writing -> falls back cleanly without crashing
        dir_as_file = self.tmp_path / "is_a_dir"
        dir_as_file.mkdir()
        buf = io.StringIO()
        with mock.patch("sys.stderr", buf):
            bad_logger = BuildUILogger(dir_as_file, reset=True)
            bad_logger.log("FALLBACK", "message-ok")
            safe_log_error(bad_logger, "SAFE_ERR", "context", RuntimeError("disk full"))
        self.assertIn("message-ok", buf.getvalue())
        self.assertIn("SAFE_ERR", buf.getvalue())

    def test_config_store_corrupt_json_and_save_error_logged(self) -> None:
        cfg_dir = self.tmp_path / "cfg"
        cfg_dir.mkdir()
        (cfg_dir / "config.json").write_text("{not valid json!!!", encoding="utf-8")

        store = ConfigStore(cfg_dir, logger=self.logger)
        self.assertIsInstance(store.data, dict)
        self.assertIn("CONFIG_ERROR", self._read_log())

        # Bad numeric layout metrics should log CONFIG_WARN and fall back to safe defaults
        store.data["ui"] = {"layout": {"cardWidth": "not-a-number"}, "hud": {"clock": {"x": "bad"}}}
        metrics = store.get_layout_metrics()
        hud = store.get_hud_offsets()
        self.assertIsInstance(metrics["cardWidth"], int)
        self.assertIsInstance(hud["clock"]["x"], int)
        self.assertIn("CONFIG_WARN", self._read_log())

        # Unwritable save returns False, logs CONFIG_ERROR, and leaves no temp file
        with mock.patch("os.replace", side_effect=OSError(errno.EACCES, "Permission denied")):
            ok = store.save()
        self.assertFalse(ok)
        self.assertIn("Failed to save", self._read_log())
        self.assertFalse((cfg_dir / "config.json.tmp").exists())

    def test_library_scanner_survives_crashing_source_and_media_resolver(self) -> None:
        cfg_dir = self.tmp_path / "buildui_cfg"
        cfg_dir.mkdir()
        fake_steam = self.tmp_path / "Steam"
        fake_steam.mkdir()
        cfg = {
            "custom_games": [
                {"id": "custom-1", "title": "Good Game", "type": "game", "path": "/bin/true"},
            ]
        }

        with (
            mock.patch(
                "buildui.backend.library_scanner.scan_steam_games",
                side_effect=RuntimeError("corrupt steam library"),
            ),
            mock.patch(
                "buildui.backend.library_scanner.resolve_item_media",
                side_effect=OSError("bad media mount"),
            ),
        ):
            items, _counts = scan_full_library(
                cfg_dir,
                cfg,
                home=self.tmp_path,
                steam_roots_override=[fake_steam],
                logger=self.logger,
            )

        ids = [it["id"] for it in items]
        self.assertIn("custom-1", ids)
        log_text = self._read_log()
        self.assertIn("SCAN_ERROR", log_text)
        self.assertIn("MEDIA_ERROR", log_text)

    def test_evdev_manager_logs_grab_error_and_survives_callback_exception(self) -> None:
        def _bad_on_event(*_args: object) -> None:
            raise RuntimeError("callback blew up")

        def _bad_on_snap() -> None:
            raise RuntimeError("snapshot callback blew up")

        mgr = EvdevControllerManager(
            on_event=_bad_on_event,
            on_snapshot_changed=_bad_on_snap,
            logger=self.logger,
        )
        dev = EvdevDeviceInfo(path="/dev/input/event99", fd=42, name="Test Pad", readable=True, can_grab=True)
        mgr._devices_by_fd[42] = dev

        # Callback exception is caught and logged
        mgr._safe_emit_event(dev, "a", True, 1.0, 0.0)
        mgr._safe_notify_snapshot()

        # EVIOCGRAB OSError is caught and logged
        with mock.patch("buildui.backend.evdev_input.fcntl.ioctl", side_effect=OSError(errno.EBUSY, "Device busy")):
            ok_cnt, tot_cnt = mgr.set_exclusive_grab(True)
        self.assertEqual((ok_cnt, tot_cnt), (0, 1))
        self.assertIn("EVIOCGRAB(1) failed", dev.error)

        log_text = self._read_log()
        self.assertIn("EVDEV_CALLBACK_ERROR", log_text)
        self.assertIn("EVIOCGRAB_ERROR", log_text)

    def test_game_launcher_logs_orphan_corrupt_eperm_and_launch_errors(self) -> None:
        # Corrupt paused store JSON
        paused_file = self.tmp_path / "paused_pids.json"
        paused_file.write_text("{corrupt", encoding="utf-8")
        res = resume_orphaned_paused_games(paused_file, logger=self.logger)
        self.assertEqual(res, 0)
        self.assertFalse(paused_file.exists())
        self.assertIn("RESUME_ORPHAN_ERROR", self._read_log())

        # EPERM during orphaned SIGCONT is logged (ESRCH would be ignored)
        fake_proc = self.tmp_path / "fake_proc"
        (fake_proc / "99999").mkdir(parents=True)
        (fake_proc / "99999" / "comm").write_text("balatro\n", encoding="utf-8")
        paused_file.write_text(json.dumps({"pids": [{"pid": 99999, "comm": "balatro"}]}), encoding="utf-8")
        res2 = resume_orphaned_paused_games(
            paused_file,
            proc_root=str(fake_proc),
            kill_fn=mock.Mock(side_effect=OSError(errno.EPERM, "Operation not permitted")),
            logger=self.logger,
        )
        self.assertEqual(res2, 0)
        self.assertIn("SIGCONT failed for orphaned pid", self._read_log())

        # Launch spec error on invalid item payload
        spec_bad = build_launch_spec("not-a-dict", self.tmp_path, logger=self.logger)  # type: ignore[arg-type]
        self.assertFalse(spec_bad.ok)

        # Popen failure logs LAUNCH_ERROR with traceback
        session = GameProcessSession(logger=self.logger, paused_store_path=paused_file)
        good_spec = LaunchSpec(ok=True, argv=["/nonexistent/game_binary_xyz"])
        ok, msg = session.start({"id": "g1", "title": "MissingGame"}, good_spec)
        self.assertFalse(ok)
        self.assertIn("MissingGame", msg)
        self.assertIn("LAUNCH_ERROR", self._read_log())

        # Steam silent config permission error is logged instead of silently skipped
        steam_cfg = self.tmp_path / ".local" / "share" / "Steam" / "userdata" / "123" / "config"
        steam_cfg.mkdir(parents=True)
        lc = steam_cfg / "localconfig.vdf"
        lc.write_text('"UserLocalConfigStore"\n{\n\t"StartupMode"\t"1"\n}\n', encoding="utf-8")
        with mock.patch("os.replace", side_effect=OSError(errno.EACCES, "denied")):
            ok_st, _msg_st, patched, _baks = apply_steam_silent_config(home=self.tmp_path, logger=self.logger)
        self.assertFalse(ok_st)
        self.assertEqual(patched, [])
        self.assertIn("STEAM_CONFIG_ERROR", self._read_log())

    def test_migrator_and_layershell_log_errors_without_crashing(self) -> None:
        # Unwritable destination directory for initialize_fresh_profile
        blocked = self.tmp_path / "blocked_file"
        blocked.write_text("file-not-dir", encoding="utf-8")
        initialize_fresh_profile(blocked / "sub", logger=self.logger)
        self.assertIn("MIGRATION_ERROR", self._read_log())

        # migrate_from_v05 returns ok=False and logs on failure
        src = self.tmp_path / "v05"
        src.mkdir()
        (src / "config.json").write_text("{}", encoding="utf-8")
        res = migrate_from_v05(src, blocked / "sub", logger=self.logger)
        self.assertFalse(res["ok"])
        self.assertIn("MIGRATION_ERROR", self._read_log())

        # LayerShellBridge catches CDLL failures and logs
        bad_so = self.tmp_path / "bad.so"
        bad_so.write_text("not an elf binary", encoding="utf-8")
        bridge = LayerShellBridge(so_path=str(bad_so), logger=self.logger)
        self.assertFalse(bridge.loaded)
        self.assertIn("LAYERSHELL_ERROR", self._read_log())

    def test_app_controller_instantiation_and_error_guards_with_stubbed_pyside6(self) -> None:
        # Build lightweight PySide6 stubs so buildui.app can be imported & instantiated headlessly
        class _DummySignal:
            def __init__(self, *_a: object, **_kw: object) -> None:
                self._cb = []

            def connect(self, fn: object) -> None:
                self._cb.append(fn)

            def emit(self, *_a: object, **_kw: object) -> None:
                pass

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

            def index(self, row: int, col: int = 0) -> object:
                return (row, col)

            dataChanged = _SignalDescriptor()

        class _QTimer(_QObject):
            timeout = _SignalDescriptor()

            def setInterval(self, _ms: int) -> None:
                pass

            def start(self) -> None:
                pass

            def stop(self) -> None:
                pass

        def _property(_type: object, **_kw: object):
            return lambda fn: property(fn)

        def _slot(*_a: object, **_kw: object):
            return lambda fn: fn

        qt_core = types.ModuleType("PySide6.QtCore")
        qt_core.Property = _property
        qt_core.QAbstractListModel = _QAbstractListModel
        qt_core.QModelIndex = type("QModelIndex", (), {"isValid": lambda self: False})
        qt_core.QObject = _QObject
        qt_core.QTimer = _QTimer
        qt_core.Qt = types.SimpleNamespace(UserRole=256, DisplayRole=0)
        qt_core.QUrl = types.SimpleNamespace(fromLocalFile=lambda p: p)
        qt_core.Signal = _SignalDescriptor
        qt_core.Slot = _slot
        qt_core.qVersion = lambda: "6.8.0-stub"

        qt_gui = types.ModuleType("PySide6.QtGui")
        qt_gui.QFontDatabase = types.SimpleNamespace(addApplicationFont=lambda _p: 1)
        qt_gui.QGuiApplication = type("QGuiApplication", (), {"quit": staticmethod(lambda: None)})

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

            cfg_dir = self.tmp_path / "app_cfg"
            legacy_dir = self.tmp_path / "no_legacy"
            with (
                mock.patch.object(app_mod.EvdevControllerManager, "start"),
                mock.patch.object(app_mod.BuildUIController, "rescanLibrary"),
                mock.patch.object(app_mod.BuildUIController, "_init_steam_background_and_guard"),
            ):
                ctrl = app_mod.BuildUIController(
                    windowed=True,
                    platform_name="wayland",
                    logger=self.logger,
                    config_dir=cfg_dir,
                    legacy_dir=legacy_dir,
                )

            # Critical regression guard: self._game_session MUST be initialized!
            self.assertIsNotNone(getattr(ctrl, "_game_session", None))
            self.assertFalse(ctrl.gameRunning)

            # _on_tick catches & logs unexpected errors cleanly without crashing
            with mock.patch.object(ctrl._focus_mgr, "tick", side_effect=RuntimeError("tick-kaboom")):
                ctrl._on_tick()
            self.assertIn("TICK_ERROR", self._read_log())

            # _dispatch_focus_actions catches per-action failure and continues
            bad_action = app_mod.FocusAction("open_overlay", None)
            with mock.patch.object(ctrl, "_spawn_overlay_process", side_effect=RuntimeError("spawn-kaboom")):
                ctrl._dispatch_focus_actions([bad_action])
            self.assertIn("FOCUS_ACTION_ERROR", self._read_log())

            # launchItemDict catches unexpected errors and shows toast
            with mock.patch.object(app_mod, "build_launch_spec", side_effect=RuntimeError("launch-kaboom")):
                ctrl.launchItemDict({"id": "g1", "title": "CrashTest"})
            self.assertIn("LAUNCH_ERROR", self._read_log())
            self.assertIn("CrashTest", ctrl.toastText)

            ctrl.shutdown()
            sys.modules.pop("buildui.app", None)


if __name__ == "__main__":
    unittest.main()
