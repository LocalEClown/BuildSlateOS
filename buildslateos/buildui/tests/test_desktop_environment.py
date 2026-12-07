"""Deterministic unit tests for BuildSlateOS Native Linux Wayland Desktop Environment."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import session_supervisor  # noqa: E402
from buildui.backend.de_installer import (  # noqa: E402
    detect_available_compositors,
    generate_app_menu_desktop,
    generate_session_launcher_script,
    generate_wayland_session_desktop,
    inspect_de_session_status,
    install_de_session,
    uninstall_de_session,
)
from buildui.backend.system_de import (  # noqa: E402
    EXIT_LOGOUT,
    EXIT_POWEROFF,
    EXIT_REBOOT,
    EXIT_RESTART_SHELL,
    EXIT_UPDATING,
    connect_wifi_network,
    execute_system_power_action,
    get_battery_state,
    get_brightness_state,
    parse_bluetoothctl_devices,
    parse_nmcli_wifi_list,
    parse_wpctl_sinks,
    parse_wpctl_volume,
    set_bluetooth_device_connection,
    set_default_audio_sink,
)
from buildui.paths import BuildUILogger  # noqa: E402


class TestSystemDEHardwareControllers(unittest.TestCase):
    def test_wpctl_volume_and_sink_parsers(self) -> None:
        self.assertEqual(parse_wpctl_volume("Volume: 0.65"), (65, False))
        self.assertEqual(parse_wpctl_volume("Volume: 0.42 [MUTED]"), (42, True))
        self.assertEqual(parse_wpctl_volume("Volume: 1.50"), (100, False))

        status_sample = (
            "PipeWire 'pipewire-0' [1.0.5]\n"
            "Audio\n"
            " ├─ Devices:\n"
            " │      41. Built-in Audio\n"
            " ├─ Sinks:\n"
            " │  *   48. HDMI / DisplayPort 2 Stereo         [vol: 0.80]\n"
            " │      52. Built-in Audio Analog Stereo        [vol: 0.50]\n"
            " ├─ Sources:\n"
            " │  *   55. Built-in Mic\n"
            "Video\n"
            " ├─ Sinks:\n"
            " │      90. Fake Video Sink\n"
        )
        sinks = parse_wpctl_sinks(status_sample)
        self.assertEqual(len(sinks), 2)
        self.assertEqual(sinks[0]["id"], "48")
        self.assertTrue(sinks[0]["active"])
        self.assertEqual(sinks[0]["name"], "HDMI / DisplayPort 2 Stereo")
        self.assertEqual(sinks[1]["id"], "52")
        self.assertFalse(sinks[1]["active"])

    def test_nmcli_wifi_and_bluetoothctl_parsers_and_validation(self) -> None:
        nm_out = (
            "no:GuestNet:45:--\n"
            "yes:Living\\:Room 5G:88:WPA2\n"
            "no:Living\\:Room 5G:60:WPA2\n"
            "no::95:WPA2\n"
            "no:Neighbor:72:WPA2 WPA3\n"
        )
        nets = parse_nmcli_wifi_list(nm_out)
        self.assertEqual([n["ssid"] for n in nets], ["Living:Room 5G", "Neighbor", "GuestNet"])
        self.assertTrue(nets[0]["active"])
        self.assertTrue(nets[0]["secured"])
        self.assertFalse(nets[2]["secured"])
        self.assertEqual(nets[2]["security"], "Open")

        paired_out = (
            "Device AA:BB:CC:DD:EE:01 8BitDo Ultimate Wireless\n"
            "Device 11:22:33:44:55:66 Sony WH-1000XM5\n"
        )
        conn_out = "Device AA:BB:CC:DD:EE:01 8BitDo Ultimate Wireless\n"
        devs = parse_bluetoothctl_devices(paired_out, conn_out)
        self.assertEqual(len(devs), 2)
        self.assertEqual(devs[0]["mac"], "AA:BB:CC:DD:EE:01")
        self.assertTrue(devs[0]["connected"])
        self.assertFalse(devs[1]["connected"])

        # Security validation rejects shell-like / invalid MACs and sink IDs
        ok_mac, _ = set_bluetooth_device_connection("AA:BB;rm -rf /", True)
        self.assertFalse(ok_mac)
        self.assertFalse(set_default_audio_sink("48; touch /tmp/x"))

    def test_wifi_connect_never_logs_password_even_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "phase1.log"
            logger = BuildUILogger(log_path, reset=True)
            secret = "SuperSecretWifiPass!999"
            with mock.patch("buildui.backend.system_de.shutil.which", return_value="/usr/bin/nmcli"), mock.patch(
                "buildui.backend.system_de.subprocess.run",
                side_effect=subprocess.TimeoutExpired(cmd=["nmcli"], timeout=22.0),
            ):
                ok, _msg = connect_wifi_network("HomeWiFi", secret, logger=logger)
            self.assertFalse(ok)
            log_txt = log_path.read_text(encoding="utf-8")
            self.assertNotIn(secret, log_txt)

    def test_sysfs_brightness_battery_and_power_action_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            bl = base / "backlight" / "intel_backlight"
            bl.mkdir(parents=True)
            (bl / "brightness").write_text("450\n", encoding="utf-8")
            (bl / "max_brightness").write_text("900\n", encoding="utf-8")
            b_state = get_brightness_state(backlight_root=base / "backlight")
            self.assertTrue(b_state["available"])
            self.assertEqual(b_state["percent"], 50)

            ps = base / "power_supply" / "BAT0"
            ps.mkdir(parents=True)
            (ps / "type").write_text("Battery\n", encoding="utf-8")
            (ps / "capacity").write_text("83\n", encoding="utf-8")
            (ps / "status").write_text("Charging\n", encoding="utf-8")
            bat = get_battery_state(power_root=base / "power_supply")
            self.assertTrue(bat["present"])
            self.assertEqual(bat["percent"], 83)
            self.assertTrue(bat["charging"])

            # Unsupported power actions must be rejected cleanly
            ok_bad, _ = execute_system_power_action("halt-everything")
            self.assertFalse(ok_bad)

            # Valid power action calls systemctl without shell=True
            with mock.patch("buildui.backend.system_de.sys.platform", "linux"), mock.patch(
                "buildui.backend.system_de.shutil.which", return_value="/usr/bin/systemctl"
            ), mock.patch(
                "buildui.backend.system_de.subprocess.run",
                return_value=subprocess.CompletedProcess(["/usr/bin/systemctl", "suspend"], 0, "", ""),
            ) as run_mock:
                ok_sus, _ = execute_system_power_action("suspend")
            self.assertTrue(ok_sus)
            run_mock.assert_called_once()
            self.assertEqual(run_mock.call_args[0][0], ["/usr/bin/systemctl", "suspend"])


class TestDEInstallerAndSessionSupervisor(unittest.TestCase):
    def test_compositor_priority_script_generation_and_install_uninstall_roundtrip(self) -> None:
        comps = detect_available_compositors(
            which_fn=lambda name: f"/usr/bin/{name}" if name in ("weston", "kwin_wayland", "cage") else None
        )
        self.assertEqual([c["name"] for c in comps], ["kwin_wayland", "cage", "weston"])

        script = generate_session_launcher_script(ROOT, python_bin="/usr/bin/python3")
        self.assertIn("kwin_wayland --xwayland --no-lockscreen --exit-with-session", script)
        self.assertIn("BUILDUI_DE_SESSION=\"1\"", script)
        self.assertIn("session_supervisor.py", script)

        wl_desk = generate_wayland_session_desktop()
        self.assertIn("Name=BuildSlateOS", wl_desk)
        self.assertIn("Exec=/usr/local/bin/buildslateos-session", wl_desk)

        app_desk = generate_app_menu_desktop(ROOT)
        self.assertIn("Name=BuildSlateOS (Windowed)", app_desk)
        self.assertIn("--windowed", app_desk)

        # Simulate root-owned atomic install + inspection + uninstall into temporary system paths
        with tempfile.TemporaryDirectory() as td:
            sys_root = Path(td)
            s_bin = sys_root / "usr/local/bin/buildslateos-session"
            wl_file = sys_root / "usr/share/wayland-sessions/buildslateos.desktop"
            app_file = sys_root / "usr/share/applications/buildslateos.desktop"

            status_before = inspect_de_session_status(
                ROOT,
                session_bin=s_bin,
                wayland_desktop=wl_file,
                app_desktop=app_file,
                which_fn=lambda n: f"/usr/bin/{n}" if n in ("kwin_wayland", "sddm", "wpctl", "nmcli", "pkexec") else None,
            )
            self.assertFalse(status_before["installed"])
            self.assertEqual(status_before["preferredCompositor"], "kwin_wayland")

            with mock.patch("buildui.backend.de_installer.os.geteuid", return_value=0):
                ok_in, _ = install_de_session(
                    ROOT,
                    session_bin=s_bin,
                    wayland_desktop=wl_file,
                    app_desktop=app_file,
                )
            self.assertTrue(ok_in)
            self.assertTrue(s_bin.is_file())
            self.assertTrue(bool(s_bin.stat().st_mode & stat.S_IXUSR))
            self.assertTrue(wl_file.is_file())
            self.assertTrue(app_file.is_file())

            status_after = inspect_de_session_status(
                ROOT,
                session_bin=s_bin,
                wayland_desktop=wl_file,
                app_desktop=app_file,
                which_fn=lambda n: f"/usr/bin/{n}" if n in ("kwin_wayland", "sddm") else None,
            )
            self.assertTrue(status_after["installed"])
            self.assertTrue(status_after["pointsToCurrentDir"])

            with mock.patch("buildui.backend.de_installer.os.geteuid", return_value=0):
                ok_un, _ = uninstall_de_session(
                    session_bin=s_bin,
                    wayland_desktop=wl_file,
                    app_desktop=app_file,
                )
            self.assertTrue(ok_un)
            self.assertFalse(s_bin.exists())
            self.assertFalse(wl_file.exists())
            self.assertFalse(app_file.exists())

    def test_session_supervisor_restart_update_handoff_and_crash_breaker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            logger = BuildUILogger(cache / "session.log", reset=True)
            handoff = cache / "session_handoff.json"
            done_file = cache / "install_done.flag"
            ready_file = cache / "relaunch_ready.flag"

            # Scenario 1: Restart shell -> Update handoff (keeps Wayland alive) -> Clean Logout
            seen_envs: list[dict[str, str]] = []
            step = [0]

            def fake_run_shell(extra_env: dict[str, str]) -> int:
                seen_envs.append(dict(extra_env))
                step[0] += 1
                if step[0] == 1:
                    return EXIT_RESTART_SHELL
                if step[0] == 2:
                    done_file.write_text("done\n", encoding="utf-8")
                    handoff.write_text(
                        json.dumps(
                            {
                                "action": "updating",
                                "splashPid": 999999,
                                "installDoneFile": str(done_file),
                                "readyFile": str(ready_file),
                                "targetLabel": "v0.7.1",
                            }
                        ),
                        encoding="utf-8",
                    )
                    return EXIT_UPDATING
                return EXIT_LOGOUT

            rc = session_supervisor.supervise_shell_loop(
                run_shell_fn=fake_run_shell,
                handoff_path=handoff,
                logger=logger,
                wait_pid_fn=lambda _p, _t: True,
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(len(seen_envs), 3)
            self.assertEqual(seen_envs[2].get("BUILDUI_UPDATE_READY_FILE"), str(ready_file))
            self.assertEqual(seen_envs[2].get("BUILDUI_UPDATED_TO"), "v0.7.1")
            self.assertFalse(done_file.exists())

            # Scenario 2: Rapid-crash circuit breaker exits cleanly after 3 rapid crashes
            crash_calls = [0]
            now_val = [100.0]

            def fake_crash_shell(_env: dict[str, str]) -> int:
                crash_calls[0] += 1
                now_val[0] += 1.0
                return 139

            rc_crash = session_supervisor.supervise_shell_loop(
                run_shell_fn=fake_crash_shell,
                handoff_path=handoff,
                logger=logger,
                sleep_fn=lambda _s: None,
                clock_fn=lambda: now_val[0],
                max_rapid_crashes=3,
                rapid_window_seconds=15.0,
            )
            self.assertEqual(rc_crash, 139)
            self.assertEqual(crash_calls[0], 3)


class TestStubbedDEControllerAndQmlIntegrity(unittest.TestCase):
    def test_controller_session_mode_power_and_de_slots_with_stubbed_pyside6(self) -> None:
        class _FakeBoundSignal:
            def __init__(self) -> None:
                self._slots = []

            def connect(self, fn) -> None:
                self._slots.append(fn)

            def emit(self, *args) -> None:
                for fn in list(self._slots):
                    fn(*args)

        class _FakeSignal:
            def __init__(self, *_types) -> None:
                self._name = ""

            def __set_name__(self, _owner, name: str) -> None:
                self._name = f"__sig_{name}"

            def __get__(self, inst, _owner=None):
                if inst is None:
                    return self
                bound = inst.__dict__.get(self._name)
                if bound is None:
                    bound = _FakeBoundSignal()
                    inst.__dict__[self._name] = bound
                return bound

        def _fake_property(*_a, **_kw):
            def _dec(fn):
                return property(fn)

            return _dec

        def _fake_slot(*_a, **_kw):
            def _dec(fn):
                return fn

            return _dec

        class _FakeQObject:
            def __init__(self, parent=None) -> None:
                self._parent = parent

        class _FakeQAbstractListModel(_FakeQObject):
            def beginResetModel(self) -> None:
                pass

            def endResetModel(self) -> None:
                pass

            def index(self, row: int, col: int):
                return (row, col)

            dataChanged = _FakeSignal(object, object, list)

        class _FakeQTimer(_FakeQObject):
            timeout = _FakeSignal()

            def setInterval(self, _ms: int) -> None:
                pass

            def start(self) -> None:
                pass

            def stop(self) -> None:
                pass

        quit_calls: list[bool] = []

        class _FakeQGuiApplication:
            @staticmethod
            def quit() -> None:
                quit_calls.append(True)

        fake_qtcore = types.ModuleType("PySide6.QtCore")
        fake_qtcore.Property = _fake_property
        fake_qtcore.QAbstractListModel = _FakeQAbstractListModel
        fake_qtcore.QModelIndex = object
        fake_qtcore.QObject = _FakeQObject
        fake_qtcore.QTimer = _FakeQTimer
        fake_qtcore.Qt = types.SimpleNamespace(UserRole=256, DisplayRole=0)
        fake_qtcore.QUrl = types.SimpleNamespace(fromLocalFile=lambda p: p)
        fake_qtcore.Signal = _FakeSignal
        fake_qtcore.Slot = _fake_slot
        fake_qtcore.qVersion = lambda: "6.8.0"

        fake_qtgui = types.ModuleType("PySide6.QtGui")
        fake_qtgui.QFontDatabase = types.SimpleNamespace(addApplicationFont=lambda _p: 1)
        fake_qtgui.QGuiApplication = _FakeQGuiApplication

        fake_qtqml = types.ModuleType("PySide6.QtQml")
        fake_qtqml.QQmlApplicationEngine = object

        fake_pyside6 = types.ModuleType("PySide6")
        fake_pyside6.__version__ = "6.8.0"
        fake_pyside6.QtCore = fake_qtcore
        fake_pyside6.QtGui = fake_qtgui
        fake_pyside6.QtQml = fake_qtqml

        mods = {
            "PySide6": fake_pyside6,
            "PySide6.QtCore": fake_qtcore,
            "PySide6.QtGui": fake_qtgui,
            "PySide6.QtQml": fake_qtqml,
        }
        with mock.patch.dict(sys.modules, mods):
            sys.modules.pop("buildui.app", None)
            import buildui.app as app_mod

            with tempfile.TemporaryDirectory() as td:
                base = Path(td)
                cfg = base / "cfg"
                cfg.mkdir()
                (cfg / "config.json").write_text('{"ui": {"theme": "dark"}}', encoding="utf-8")
                logger = BuildUILogger(base / "phase1.log", reset=True)

                with mock.patch.object(app_mod, "_probe_multimedia_codecs", return_value={"qtmultimedia_available": True, "video_codecs": ["VP9"]}), mock.patch.object(
                    app_mod.EvdevControllerManager, "start", lambda self: None
                ), mock.patch.object(
                    app_mod.BuildUIController, "rescanLibrary", lambda self: None
                ), mock.patch.object(
                    app_mod.BuildUIController, "_init_steam_background_and_guard", lambda self: None
                ), mock.patch.object(
                    app_mod.BuildUIController, "refreshSystemState", lambda self: None
                ):
                    ctrl = app_mod.BuildUIController(
                        windowed=False,
                        platform_name="wayland",
                        logger=logger,
                        config_dir=cfg,
                        legacy_dir=base / "no_legacy",
                        session_mode=True,
                    )
                    self.assertTrue(ctrl.sessionMode)
                    ctrl.openDesktopSessionModal()
                    self.assertTrue(ctrl.deModalOpen)
                    ctrl.closeDesktopSessionModal()
                    self.assertFalse(ctrl.deModalOpen)

                    # Restart Shell sets EXIT_RESTART_SHELL (41) and quits Qt cleanly
                    with mock.patch("buildui.app.get_buildui_cache_dir", return_value=base):
                        ctrl.restartDesktopShell()
                    self.assertEqual(ctrl.exit_code, EXIT_RESTART_SHELL)
                    self.assertGreaterEqual(len(quit_calls), 1)

                    # Log Out sets EXIT_LOGOUT (0)
                    with mock.patch("buildui.app.get_buildui_cache_dir", return_value=base):
                        ctrl.logoutDesktopSession()
                    self.assertEqual(ctrl.exit_code, EXIT_LOGOUT)

                    # Reboot sets EXIT_REBOOT (43) when execute_system_power_action succeeds
                    with mock.patch("buildui.app.execute_system_power_action", return_value=(True, "System reboot initiated")):
                        ctrl.performSystemPowerAction("reboot")
                    self.assertEqual(ctrl.exit_code, EXIT_REBOOT)

                    # Poweroff sets EXIT_POWEROFF (44)
                    with mock.patch("buildui.app.execute_system_power_action", return_value=(True, "System poweroff initiated")):
                        ctrl.performSystemPowerAction("poweroff")
                    self.assertEqual(ctrl.exit_code, EXIT_POWEROFF)

    def test_de_qml_files_balanced_braces_no_blur_and_two_step_power_confirmation(self) -> None:
        qml_dir = ROOT / "buildui" / "qml"
        required = (
            "PowerMenuModal.qml",
            "SystemControlModal.qml",
            "DesktopSessionModal.qml",
            "HomeQuickGuideModal.qml",
            "AboutDialog.qml",
            "TopBar.qml",
            "Main.qml",
        )
        for name in required:
            txt = (qml_dir / name).read_text(encoding="utf-8")
            self.assertEqual(txt.count("{"), txt.count("}"), f"Unbalanced braces in {name}")
            self.assertNotIn("GaussianBlur", txt, name)
            self.assertNotIn("FastBlur", txt, name)
            self.assertNotIn("MultiEffect", txt, name)
            self.assertNotIn("QtGraphicalEffects", txt, name)

        power_qml = (qml_dir / "PowerMenuModal.qml").read_text(encoding="utf-8")
        self.assertIn("property int confirmIdx: 1", power_qml)  # Safe Cancel default!
        self.assertIn("shell.logoutDesktopSession()", power_qml)
        self.assertIn("shell.restartDesktopShell()", power_qml)
        self.assertIn('shell.performSystemPowerAction("reboot")', power_qml)
        self.assertIn('shell.performSystemPowerAction("poweroff")', power_qml)

        main_qml = (qml_dir / "Main.qml").read_text(encoding="utf-8")
        self.assertIn("PowerMenuModal", main_qml)
        self.assertIn("SystemControlModal", main_qml)
        self.assertIn("DesktopSessionModal", main_qml)
        self.assertIn("shell.deModalOpen", main_qml)


if __name__ == "__main__":
    unittest.main()
