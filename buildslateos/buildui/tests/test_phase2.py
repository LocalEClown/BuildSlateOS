"""Deterministic unit tests for BuildSlateOS v0.6.0 — Phase 2.2 (Evdev, FocusManager, GameLauncher, Steam Guard, Overlay & QML)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from buildui.backend.config_store import ConfigStore  # noqa: E402
from buildui.backend.evdev_input import (  # noqa: E402
    BUS_BLUETOOTH,
    BUS_USB,
    BUS_VIRTUAL,
    EV_ABS,
    EV_KEY,
    EVIOCGRAB,
    VENDOR_8BITDO,
    VENDOR_MICROSOFT,
    VENDOR_NINTENDO,
    VENDOR_VALVE,
    EvdevControllerManager,
    EvdevDeviceInfo,
    calibrate_trigger_range,
    classify_controller_device,
    decode_bitmask,
    format_abs_code,
    format_key_code,
    normalize_abs_value,
    resolve_device_axis_layout,
)
from buildui.backend.focus_manager import (  # noqa: E402
    FocusManager,
    format_chord,
)
from buildui.backend.game_launcher import (  # noqa: E402
    GameProcessSession,
    LaunchSpec,
    apply_steam_silent_config,
    build_launch_spec,
    clean_steam_env,
    discover_matching_pids,
    inspect_steam_silent_config,
    is_protected_pid,
    is_steam_auxiliary_window,
    parse_desktop_exec,
    resume_orphaned_paused_games,
)


class TestEvdevControllerDetectionAndGrab(unittest.TestCase):
    def test_decode_bitmask_and_8bitdo_steam_virtual_phantom_classification(self) -> None:
        buf = bytearray(96)
        for code in (0x130, 0x131, 0x133, 0x134, 0x13A, 0x13B, 0x13C):
            buf[code // 8] |= 1 << (code % 8)
        codes = decode_bitmask(bytes(buf))
        self.assertIn(0x130, codes)
        self.assertIn(0x13C, codes)

        # 8BitDo Ultimate 2.4GHz in XInput mode
        xinput_8b = classify_controller_device(
            "8BitDo Ultimate Wireless Controller 2.4G",
            BUS_USB,
            VENDOR_MICROSOFT,
            0x028E,
            codes,
            {0x00, 0x01, 0x10, 0x11},
        )
        self.assertTrue(xinput_8b["is_gamepad"])
        self.assertTrue(xinput_8b["can_grab"])
        self.assertFalse(xinput_8b["is_steam_virtual"])
        self.assertEqual(xinput_8b["connection"], "2.4GHz USB Dongle")
        self.assertIn("8BitDo", xinput_8b["mode"])
        self.assertIn("XInput", xinput_8b["mode"])

        # 8BitDo Bluetooth DInput mode
        dinput_codes = {0x120, 0x121, 0x123, 0x124, 0x12A, 0x12B}
        dinput_8b = classify_controller_device(
            "8BitDo Pro 2",
            BUS_BLUETOOTH,
            VENDOR_8BITDO,
            0x6003,
            dinput_codes,
            {0x00, 0x01},
        )
        self.assertTrue(dinput_8b["is_gamepad"])
        self.assertTrue(dinput_8b["can_grab"])
        self.assertEqual(dinput_8b["connection"], "Bluetooth")
        self.assertEqual(dinput_8b["mode"], "8BitDo · Bluetooth DInput")

        # 8BitDo Switch mode
        sw_8b = classify_controller_device(
            "8BitDo Pro Controller",
            BUS_BLUETOOTH,
            VENDOR_NINTENDO,
            0x2009,
            codes,
            {0x00, 0x01},
        )
        self.assertEqual(sw_8b["mode"], "8BitDo · Switch")

        # Steam Virtual Gamepad detection
        steam_v = classify_controller_device(
            "Steam Virtual Gamepad",
            BUS_VIRTUAL,
            VENDOR_VALVE,
            0x11FF,
            codes,
            {0x00, 0x01},
        )
        self.assertTrue(steam_v["is_gamepad"])
        self.assertTrue(steam_v["is_steam_virtual"])
        self.assertIn("Steam Virtual", steam_v["mode"])

        # Phantom IMU / Motion Sensor node must NOT be treated as a controller
        imu = classify_controller_device(
            "Nintendo Switch Pro Controller IMU",
            BUS_BLUETOOTH,
            VENDOR_NINTENDO,
            0x2009,
            set(),
            {0x00, 0x01, 0x02},
        )
        self.assertFalse(imu["is_gamepad"])

        # Real USB keyboard & mouse MUST NEVER be treated as gamepad / grabbable!
        kb = classify_controller_device(
            "Keychron K8 Keyboard",
            BUS_USB,
            0x3434,
            0x0100,
            {16, 17, 18, 30, 31, 0x130},  # KEY_Q, W, E, A, S + anything
            set(),
        )
        self.assertFalse(kb["is_gamepad"])
        self.assertFalse(kb["can_grab"])

        mouse = classify_controller_device(
            "Logitech G Pro Wireless Mouse",
            BUS_USB,
            0x046D,
            0xC088,
            {0x110, 0x111, 0x112},  # BTN_LEFT, RIGHT, MIDDLE
            set(),
        )
        self.assertFalse(mouse["is_gamepad"])
        self.assertFalse(mouse["can_grab"])

        # Controller Consumer Control node (emits Guide/Home 0xAC/0x13C) is READ-ONLY, never grabbed!
        consumer_guide = classify_controller_device(
            "8BitDo Ultimate Wireless Consumer Control",
            BUS_USB,
            VENDOR_8BITDO,
            0x3106,
            {0x0AC, 0x13C},
            set(),
        )
        self.assertTrue(consumer_guide["is_guide_auxiliary"])
        self.assertFalse(consumer_guide["can_grab"])

    def test_eviocgrab_engage_release_and_never_grabs_non_gamepad(self) -> None:
        events = []
        mgr = EvdevControllerManager(on_event=lambda dev, ctrl, pr, val, now: events.append((dev.path, ctrl, pr)))
        dev_phys = EvdevDeviceInfo(
            path="/dev/input/event12",
            fd=101,
            name="8BitDo Ultimate",
            connection="USB",
            mode="8BitDo · XInput",
            is_steam_virtual=False,
            can_grab=True,
            readable=True,
        )
        dev_aux = EvdevDeviceInfo(
            path="/dev/input/event13",
            fd=103,
            name="8BitDo Consumer Control",
            connection="USB",
            mode="Controller Guide / Consumer Node (Read-Only)",
            is_guide_auxiliary=True,
            can_grab=False,
            readable=True,
        )
        mgr._devices_by_fd[101] = dev_phys
        mgr._devices_by_fd[103] = dev_aux

        ioctl_calls = []

        def fake_ioctl(fd: int, req: int, arg: int = 0) -> int:
            ioctl_calls.append((fd, req, arg))
            return 0

        with mock.patch("buildui.backend.evdev_input.fcntl.ioctl", side_effect=fake_ioctl):
            ok_cnt, tot_cnt = mgr.set_exclusive_grab(True)
            self.assertEqual((ok_cnt, tot_cnt), (1, 1))
            self.assertTrue(dev_phys.grabbed)
            self.assertFalse(dev_aux.grabbed)
            self.assertIn((101, EVIOCGRAB, 1), ioctl_calls)
            self.assertNotIn((103, EVIOCGRAB, 1), ioctl_calls)

            # Raw Guide press + kernel repeat ignored + release (and auxiliary node emits Guide telemetry!)
            mgr._handle_raw_event(dev_phys, EV_KEY, 0x13C, 1, 1.0)
            mgr._handle_raw_event(dev_phys, EV_KEY, 0x13C, 2, 1.1)
            mgr._handle_raw_event(dev_phys, EV_KEY, 0x13C, 0, 1.2)
            mgr._handle_raw_event(dev_aux, EV_KEY, 0x0AC, 1, 1.3)
            self.assertEqual(
                events,
                [
                    ("/dev/input/event12", "guide", True),
                    ("/dev/input/event12", "guide", False),
                    ("/dev/input/event13", "guide", True),
                ],
            )

            snap = mgr.get_diagnostics_snapshot()
            self.assertTrue(snap["grabActive"])
            self.assertTrue(snap["guideEventReceived"])
            self.assertEqual(snap["guideEventCount"], 2)
            self.assertIn("YES", snap["guideEventDetail"])

            ok_rel, tot_rel = mgr.set_exclusive_grab(False)
            self.assertEqual((ok_rel, tot_rel), (1, 1))
            self.assertFalse(dev_phys.grabbed)

    def test_trigger_eviocgabs_calibration_prevents_stuck_lt_rt(self) -> None:
        # 1. Real EVIOCGABS signed range [-32768, 32767] but controller rests at 0 (idle -1 jitter!)
        self.assertEqual(calibrate_trigger_range(-32768, 32767, init_val=-1), (0, 32767))
        # 2. Signed trigger genuinely resting at -32768 keeps [-32768, 32767]
        self.assertEqual(calibrate_trigger_range(-32768, 32767, init_val=-32768), (-32768, 32767))
        # 3. Standard unsigned [0, 255] / [0, 1023]
        self.assertEqual(calibrate_trigger_range(0, 255, init_val=0), (0, 255))
        self.assertEqual(calibrate_trigger_range(0, 1023, init_val=0), (0, 1023))

        events = []
        mgr = EvdevControllerManager(on_event=lambda dev, ctrl, pr, val, now: events.append((ctrl, pr, round(val, 2))))
        xbox_abs = {0x00, 0x01, 0x02, 0x03, 0x04, 0x05}
        dev = EvdevDeviceInfo(
            path="/dev/input/event12",
            fd=101,
            name="8BitDo Pro 2 (XInput)",
            connection="Bluetooth",
            mode="8BitDo · XInput",
            readable=True,
            abs_codes=xbox_abs,
            axis_layout=resolve_device_axis_layout(set(), xbox_abs),
            abs_ranges={
                0x00: (-32768, 32767),
                0x01: (-32768, 32767),
                0x02: (-32768, 32767),
                0x03: (-32768, 32767),
                0x04: (-32768, 32767),
                0x05: (-32768, 32767),
            },
            abs_init={0x02: 0, 0x05: -2},
        )
        mgr._devices_by_fd[101] = dev

        # Resting jitter at -1 / -5 MUST NOT press LT or RT!
        mgr._handle_raw_event(dev, EV_ABS, 0x02, -1, 1.0)
        mgr._handle_raw_event(dev, EV_ABS, 0x05, -5, 1.0)
        self.assertEqual(events, [])
        self.assertNotIn("lt", dev.pressed_controls)
        self.assertNotIn("rt", dev.pressed_controls)

        # Pressing LT past 0.55 presses once, releasing below 0.25 releases once
        mgr._handle_raw_event(dev, EV_ABS, 0x02, 22000, 1.1)
        mgr._handle_raw_event(dev, EV_ABS, 0x02, 30000, 1.2)
        mgr._handle_raw_event(dev, EV_ABS, 0x02, 12000, 1.3)  # 0.37 still above 0.25 release hysteresis
        self.assertIn("lt", dev.pressed_controls)
        mgr._handle_raw_event(dev, EV_ABS, 0x02, 0, 1.4)
        self.assertNotIn("lt", dev.pressed_controls)
        self.assertEqual([(c, p) for c, p, _ in events], [("lt", True), ("lt", False)])

        self.assertAlmostEqual(normalize_abs_value(32767, -32768, 32767), 1.0, places=3)

    def test_capability_based_axis_resolution_fixes_8bitdo_right_stick_vs_lt_rt(self) -> None:
        # 1. Xbox/XInput layout: ABS_RX(0x03)/ABS_RY(0x04) = R-Stick, ABS_Z(0x02)/ABS_RZ(0x05) = LT/RT
        xbox = resolve_device_axis_layout(
            {0x130, 0x131, 0x133, 0x134},
            {0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x10, 0x11},
        )
        self.assertEqual((xbox["rx"], xbox["ry"]), (0x03, 0x04))
        self.assertEqual((xbox["lt_axis"], xbox["rt_axis"]), (0x02, 0x05))

        # 2. 8BitDo DInput / Bluetooth HID: NO ABS_RX/ABS_RY -> ABS_Z(0x02)/ABS_RZ(0x05) = Right Stick,
        #    ABS_BRAKE(0x0a)/ABS_GAS(0x09) + BTN_TL2(0x138)/BTN_TR2(0x139) = LT/RT!
        dinput_keys = {0x130, 0x131, 0x133, 0x134, 0x136, 0x137, 0x138, 0x139}
        dinput_abs = {0x00, 0x01, 0x02, 0x05, 0x09, 0x0A, 0x10, 0x11}
        dinput = resolve_device_axis_layout(dinput_keys, dinput_abs)
        self.assertEqual((dinput["rx"], dinput["ry"]), (0x02, 0x05))
        self.assertEqual((dinput["lt_axis"], dinput["rt_axis"]), (0x0A, 0x09))
        self.assertEqual((dinput["lt_btn"], dinput["rt_btn"]), (0x138, 0x139))

        # 3. Generic HID / 8BitDo digital-only triggers (ABS_Z/ABS_RZ right stick, BTN_TL2/BTN_TR2 only)
        dig_abs = {0x00, 0x01, 0x02, 0x05, 0x10, 0x11}
        dig = resolve_device_axis_layout(dinput_keys, dig_abs)
        self.assertEqual((dig["rx"], dig["ry"]), (0x02, 0x05))
        self.assertIsNone(dig["lt_axis"])
        self.assertIsNone(dig["rt_axis"])
        self.assertEqual((dig["lt_btn"], dig["rt_btn"]), (0x138, 0x139))

        # 4. Switch Pro: ABS_RX/ABS_RY right stick + digital BTN_TL2/BTN_TR2 (no analog triggers)
        sw = resolve_device_axis_layout(dinput_keys, {0x00, 0x01, 0x03, 0x04, 0x10, 0x11})
        self.assertEqual((sw["rx"], sw["ry"]), (0x03, 0x04))
        self.assertIsNone(sw["lt_axis"])
        self.assertIsNone(sw["rt_axis"])

        # Live test on 8BitDo DInput pad: moving ABS_Z(0x02) & ABS_RZ(0x05) MUST move Right Stick (rx/ry)
        # and MUST NEVER emit LT or RT!
        events = []
        mgr = EvdevControllerManager(on_event=lambda dev, ctrl, pr, val, now: events.append((ctrl, pr)))
        dev_8b = EvdevDeviceInfo(
            path="/dev/input/event15",
            fd=115,
            name="8BitDo Pro 2",
            connection="Bluetooth",
            mode="8BitDo · Bluetooth DInput",
            readable=True,
            key_codes=dinput_keys,
            abs_codes=dinput_abs,
            axis_layout=dinput,
            abs_ranges={
                0x00: (0, 255),
                0x01: (0, 255),
                0x02: (0, 255),
                0x05: (0, 255),
                0x09: (0, 255),
                0x0A: (0, 255),
            },
            abs_init={0x00: 128, 0x01: 128, 0x02: 128, 0x05: 128, 0x09: 0, 0x0A: 0},
        )
        mgr._devices_by_fd[115] = dev_8b

        # Move right stick fully right (ABS_Z=255) and fully down (ABS_RZ=255)
        mgr._handle_raw_event(dev_8b, EV_ABS, 0x02, 255, 1.0)
        mgr._handle_raw_event(dev_8b, EV_ABS, 0x05, 255, 1.1)
        self.assertAlmostEqual(dev_8b.axes["rx"], 1.0, places=2)
        self.assertAlmostEqual(dev_8b.axes["ry"], 1.0, places=2)
        self.assertEqual(dev_8b.axes["lt"], 0.0)
        self.assertEqual(dev_8b.axes["rt"], 0.0)
        self.assertEqual(events, [])  # Zero LT/RT events!

        # Verify raw EV_ABS codes appear in live diagnostics log beside right stick events
        snap = mgr.get_diagnostics_snapshot()
        ev_codes = [e["code"] for e in snap["events"]]
        self.assertIn(format_abs_code(0x02), ev_codes)
        self.assertIn(format_abs_code(0x05), ev_codes)
        self.assertIn("ABS_Z(0x02)", snap["devices"][0]["axisSummary"])

        # Now press actual LT via ABS_BRAKE(0x0A) and digital BTN_TL2(0x138) — union fires LT once, never double-fires!
        mgr._handle_raw_event(dev_8b, EV_ABS, 0x0A, 220, 1.2)
        mgr._handle_raw_event(dev_8b, EV_KEY, 0x138, 1, 1.21)
        self.assertEqual(events, [("lt", True)])
        mgr._handle_raw_event(dev_8b, EV_KEY, 0x138, 0, 1.3)
        self.assertEqual(events, [("lt", True)])  # still held via analog
        mgr._handle_raw_event(dev_8b, EV_ABS, 0x0A, 0, 1.35)
        self.assertEqual(events, [("lt", True), ("lt", False)])

        snap2 = mgr.get_diagnostics_snapshot()
        ev_codes2 = [e["code"] for e in snap2["events"]]
        self.assertIn(format_abs_code(0x0A), ev_codes2)
        self.assertIn(format_key_code(0x138), ev_codes2)


class TestFocusManagerPhase21StateMachine(unittest.TestCase):
    def test_exact_v058_timings_oneshot_triggers_and_hold_y_grab(self) -> None:
        fm = FocusManager()
        self.assertAlmostEqual(fm.repeat_initial_delay, 0.320, places=3)
        self.assertAlmostEqual(fm.repeat_interval, 0.092, places=3)
        self.assertAlmostEqual(fm.dir_release_grace, 0.038, places=3)
        self.assertAlmostEqual(fm.quit_hold_seconds, 2.5, places=2)

        # Standard discrete home navigation buttons (Note: Y uses Hold-to-Grab in carousel)
        for btn in ("left", "right", "up", "down", "a", "b", "x", "lb", "rb", "lt", "rt", "r3", "start"):
            acts = fm.handle_button(btn, True, now=1.0)
            self.assertEqual([(a.kind, a.value) for a in acts], [("nav", btn)])
            fm.handle_button(btn, False, now=1.02)

        # LT held down MUST be strictly one-shot (never repeats on tick!)
        lt_acts = fm.handle_button("lt", True, now=2.0)
        self.assertEqual([(a.kind, a.value) for a in lt_acts], [("nav", "lt")])
        for t in (2.35, 2.50, 2.70):
            tick_acts = fm.tick(t)
            self.assertFalse(any(a.kind == "nav" and a.value == "lt" for a in tick_acts))
        fm.handle_button("lt", False, now=2.8)

        # Left held down repeats at 320ms then every 92ms
        fm.handle_button("left", True, is_discrete=True, now=3.0)
        self.assertEqual(fm.tick(3.310), [])
        rep1 = fm.tick(3.325)
        self.assertIn(("nav", "left"), [(a.kind, a.value) for a in rep1])

        # Discrete D-pad 38ms release grace cancelled immediately when opposite Right is pressed
        fm.handle_button("left", False, is_discrete=True, now=3.340)
        self.assertIn("left", fm._pressed)
        opp_acts = fm.handle_button("right", True, is_discrete=True, now=3.350)
        self.assertNotIn("left", fm._pressed)
        self.assertIn(("nav", "right"), [(a.kind, a.value) for a in opp_acts])
        fm.handle_button("right", False, is_discrete=True, now=3.360)
        fm.clear_held_inputs("test_reset")

        # Short tap on Y shows hint; Hold Y (>= 0.42s) enters Card Move Mode!
        fm.handle_button("y", True, now=4.0)
        tap_acts = fm.handle_button("y", False, now=4.1)
        self.assertTrue(any(a.kind == "y_tap_hint" for a in tap_acts))

        fm.handle_button("y", True, now=5.0)
        self.assertEqual(fm.tick(5.2), [])
        grab_acts = fm.tick(5.45)
        self.assertIn(("grab_card_hold", True), [(a.kind, a.value) for a in grab_acts])
        fm.handle_button("y", False, now=5.5)

        # Select + Y -> always opens Controller Diagnostics cleanly
        fm.handle_button("select", True, now=6.0)
        diag_acts = fm.handle_button("y", True, now=6.02)
        self.assertTrue(any(a.kind == "open_controller_diagnostics" for a in diag_acts))

    def test_8bitdo_nintendo_swap_remap_and_guide_toast_home_quick_guide(self) -> None:
        fm = FocusManager(face_layout_mode="nintendo")
        # Physical bottom (Xbox A -> evdev 'a') becomes logical 'b' in Nintendo Switch label layout,
        # physical right ('b') becomes 'a', top ('y') becomes 'x', left ('x') becomes 'y'!
        self.assertEqual([(a.kind, a.value) for a in fm.handle_button("b", True, now=1.0)], [("nav", "a")])
        fm.handle_button("b", False, now=1.02)
        self.assertEqual([(a.kind, a.value) for a in fm.handle_button("a", True, now=1.1)], [("nav", "b")])
        fm.handle_button("a", False, now=1.12)
        self.assertEqual([(a.kind, a.value) for a in fm.handle_button("y", True, now=1.2)], [("nav", "x")])
        fm.handle_button("y", False, now=1.22)

        # Per-button custom remap recording (e.g. map paddle_l -> x)
        fm.start_button_remap("x")
        remapped = fm.handle_button("paddle_l", True, now=2.0)
        self.assertTrue(any(a.kind == "button_remapped" for a in remapped))
        fm.handle_button("paddle_l", False, now=2.05)
        self.assertEqual(fm.remap_control("paddle_l"), "x")

        # Guide button (even via Steam Virtual Gamepad if physical didn't send it) emits toast + Home Quick Guide!
        g_acts = fm.handle_button("guide", True, is_steam_virtual=True, has_physical_pad=True, now=3.0)
        kinds = [a.kind for a in g_acts]
        self.assertIn("guide_pressed_toast", kinds)
        self.assertIn("open_home_quick_guide", kinds)
        fm.handle_button("guide", False, is_steam_virtual=True, has_physical_pad=True, now=3.05)

        # Select+Start at Home ALSO opens Home Quick Guide stub cleanly (without leaking nav('start'))
        fm.handle_button("select", True, now=4.0)
        fb_home = fm.handle_button("start", True, now=4.02)
        self.assertIn("open_home_quick_guide", [a.kind for a in fb_home])
        self.assertNotIn(("nav", "start"), [(a.kind, a.value) for a in fb_home])
        fm.handle_button("start", False, now=4.05)
        fm.handle_button("select", False, now=4.06)

        # Disabling fallback lets Select+Start act normally without opening Quick Guide
        fm.set_fallback_enabled(False)
        fm.handle_button("select", True, now=5.0)
        no_fb = fm.handle_button("start", True, now=5.02)
        self.assertNotIn("open_home_quick_guide", [a.kind for a in no_fb])

    def test_game_isolation_stuck_watchdog_and_configurable_hold_select(self) -> None:
        fm = FocusManager()  # default quit_hold_seconds = 2.5
        fm.set_game_running(True, now=1.0)
        self.assertEqual(fm.state, FocusManager.STATE_GAME)

        # Normal buttons ignored while game runs
        for btn in ("a", "b", "x", "y", "up", "down", "left", "right", "lb", "rb", "lt", "rt", "start"):
            self.assertEqual(fm.handle_button(btn, True, now=2.0), [])
            self.assertEqual(fm.handle_button(btn, False, now=2.1), [])

        # Steam Virtual non-Guide buttons ignored when physical pad present
        self.assertEqual(
            fm.handle_button("down", True, is_steam_virtual=True, has_physical_pad=True, now=2.2),
            [],
        )

        # Physical Hold-Select defaults to 2.5s (1.6s must NOT quit yet!)
        fm.handle_button("select", True, now=3.0)
        mid_acts = fm.tick(4.6)
        self.assertNotIn("request_quit_game", [a.kind for a in mid_acts])
        done_acts = fm.tick(5.55)
        self.assertIn(("request_quit_game", "hold_select"), [(a.kind, a.value) for a in done_acts])
        fm.handle_button("select", False, now=5.6)

        # Stuck-input watchdog: if Launcher has a held button not in hardware `live_pressed`, tick clears it!
        fm.set_game_running(False, now=6.0)
        fm.handle_button("right", True, now=6.1)
        self.assertIn("right", fm._pressed)
        wd_acts = fm.tick(6.5, live_pressed=set())
        self.assertNotIn("right", fm._pressed)
        self.assertIn("watchdog_cleared", [a.kind for a in wd_acts])


class TestGameLaunchingAndOrphanRecovery(unittest.TestCase):
    def test_protected_pids_and_orphan_paused_resume_on_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proc_root = root / "proc"
            proc_root.mkdir()
            for pid, name in ((1001, "steam"), (1002, "steamwebhelper"), (1003, "plasmashell"), (1004, "kwin_wayland"), (1005, "Hades.exe")):
                d = proc_root / str(pid)
                d.mkdir()
                (d / "comm").write_text(name + "\n", encoding="utf-8")

            self.assertTrue(is_protected_pid(1))
            self.assertTrue(is_protected_pid(os.getpid()))
            self.assertTrue(is_protected_pid(1001, proc_root=str(proc_root)))
            self.assertTrue(is_protected_pid(1005, proc_root=str(proc_root)) is False)

            # Simulate crashed launcher leaving Hades.exe (1005) + mis-PID'd steam (1001) in paused_pids.json
            paused_file = root / "paused_pids.json"
            paused_file.write_text(
                json.dumps(
                    {
                        "title": "Hades",
                        "pids": [
                            {"pid": 1005, "comm": "hades.exe"},
                            {"pid": 1001, "comm": "steam"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            sent_signals = []
            cnt = resume_orphaned_paused_games(
                paused_file,
                proc_root=str(proc_root),
                kill_fn=lambda pid, sig: sent_signals.append((pid, sig)),
            )
            self.assertEqual(cnt, 1)
            self.assertEqual(sent_signals, [(1005, signal.SIGCONT)])
            self.assertFalse(paused_file.exists())

    def test_wineprefix_sibling_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc_root = Path(tmp)
            # Parent Proton/game process 2001 + sibling wineserver 2002 sharing WINEPREFIX
            for pid, comm, env_bytes in (
                (2001, "Game.exe", b"SteamAppId=1145360\x00WINEPREFIX=/home/u/.steam/compatdata/1145360/pfx\x00"),
                (2002, "wineserver", b"WINEPREFIX=/home/u/.steam/compatdata/1145360/pfx\x00"),
                (2003, "steam", b"SteamAppId=1145360\x00"),
            ):
                d = proc_root / str(pid)
                d.mkdir()
                (d / "comm").write_text(comm + "\n", encoding="utf-8")
                (d / "stat").write_text(f"{pid} ({comm}) S 1 1 1 0\n", encoding="utf-8")
                (d / "environ").write_bytes(env_bytes)
                (d / "cmdline").write_bytes(comm.encode("utf-8") + b"\x00")

            spec = LaunchSpec(ok=True, appid="1145360", needs_steam=True)
            found = discover_matching_pids(spec, proc_root=str(proc_root))
            self.assertIn(2001, found)
            self.assertIn(2002, found)
            self.assertNotIn(2003, found)

    def test_build_launch_spec_for_all_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "webapp-profile").mkdir()
            bins = {
                "steam": "/usr/bin/steam",
                "heroic": "/usr/bin/heroic",
                "google-chrome": "/usr/bin/google-chrome",
                "dolphin-emu": "/usr/bin/dolphin-emu",
            }
            which_fn = lambda name: bins.get(name)

            s1 = build_launch_spec({"id": "steam-1145360", "title": "Hades", "source": "Steam", "appid": "1145360"}, cfg, which_fn=which_fn, flatpak_check_installed=False)
            self.assertTrue(s1.ok)
            self.assertEqual(s1.kind, "steam")

            s2 = build_launch_spec({"id": "shortcut-2998811", "title": "Cyberpunk 2077 (GOG)", "source": "Non-Steam", "launchTarget": "steam://rungameid/2998811"}, cfg, which_fn=which_fn, flatpak_check_installed=False)
            self.assertTrue(s2.ok)
            self.assertEqual(s2.kind, "steam_shortcut")

            s3 = build_launch_spec({"id": "epic-Celeste", "title": "Celeste", "source": "Epic", "storeApp": "Celeste"}, cfg, which_fn=which_fn, flatpak_check_installed=False)
            self.assertTrue(s3.ok)
            self.assertEqual(s3.kind, "storefront")

            self.assertEqual(parse_desktop_exec('dolphin-emu -b -e %f'), ["dolphin-emu", "-b", "-e"])
            s4 = build_launch_spec({"id": "app-dolphin", "title": "Dolphin", "source": "Emulator", "launchTarget": "dolphin-emu %U"}, cfg, which_fn=which_fn, flatpak_check_installed=False)
            self.assertTrue(s4.ok)
            self.assertEqual(s4.kind, "native")

            s5_luna = build_launch_spec({"id": "app-luna", "title": "Amazon Luna", "source": "App", "url": "https://luna.amazon.com/"}, cfg, which_fn=which_fn, exists_fn=lambda p: True, flatpak_check_installed=False)
            self.assertTrue(s5_luna.ok)
            self.assertTrue(s5_luna.is_cloud_webapp)
            self.assertFalse(s5_luna.can_pause)

            # Steam launch specs must always pass -silent to prevent Big Picture / store window takeover
            self.assertIn("-silent", s1.argv)
            self.assertIn("-silent", s2.argv)

    def test_steam_silent_config_guard_backup_and_window_matcher(self) -> None:
        # 1. clean_steam_env strips Tenfoot/GamepadUI variables and forces SteamTenfoot=0
        cleaned = clean_steam_env({"SteamTenfoot": "1", "STEAM_GAMEPADUI": "1", "PATH": "/usr/bin"})
        self.assertEqual(cleaned["SteamTenfoot"], "0")
        self.assertEqual(cleaned["STEAM_GAMEPADUI"], "0")
        self.assertEqual(cleaned["PATH"], "/usr/bin")

        # 2. Auxiliary window matcher matches Steam / Big Picture and NEVER matches games or BuildSlateOS
        self.assertTrue(is_steam_auxiliary_window(caption="Steam", res_class="steam"))
        self.assertTrue(is_steam_auxiliary_window(caption="Steam Big Picture Mode", res_class="steamwebhelper"))
        self.assertTrue(is_steam_auxiliary_window(caption="Launching Balatro...", res_class="steam"))
        self.assertFalse(is_steam_auxiliary_window(caption="Balatro", res_class="steam_app_2379780"))
        self.assertFalse(is_steam_auxiliary_window(caption="BuildSlateOS", res_class="buildui"))
        self.assertFalse(is_steam_auxiliary_window(caption="Amazon Luna", res_class="google-chrome"))

        # 3. Inspect & apply Steam silent config creates *.buildui-backup.vdf and patches VDF keys idempotently
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            vdf_dir = home / ".local" / "share" / "Steam" / "userdata" / "123456" / "config"
            vdf_dir.mkdir(parents=True)
            localconfig = vdf_dir / "localconfig.vdf"
            original_vdf = (
                '"UserLocalConfigStore"\n'
                '{\n'
                '\t"Software"\n'
                '\t{\n'
                '\t\t"Valve"\n'
                '\t\t{\n'
                '\t\t\t"Steam"\n'
                '\t\t\t{\n'
                '\t\t\t\t"StartupMode"\t\t"1"\n'
                '\t\t\t\t"BigPictureInForeground"\t\t"1"\n'
                '\t\t\t\t"StartMinimized"\t\t"0"\n'
                '\t\t\t}\n'
                '\t\t}\n'
                '\t}\n'
                '}\n'
            )
            localconfig.write_text(original_vdf, encoding="utf-8")

            info_before = inspect_steam_silent_config(home=home, which_fn=lambda _: "/usr/bin/steam", is_flatpak_fn=lambda _: False)
            self.assertTrue(info_before["steamFound"])
            self.assertTrue(info_before["needsSilentConfig"])
            self.assertEqual(len(info_before["files"]), 1)

            ok, _msg, patched, backups = apply_steam_silent_config(home=home)
            self.assertTrue(ok)
            self.assertEqual(len(patched), 1)
            self.assertEqual(len(backups), 1)

            backup_path = Path(backups[0])
            self.assertTrue(backup_path.name.endswith(".buildui-backup.vdf"))
            self.assertEqual(backup_path.read_text(encoding="utf-8"), original_vdf)

            patched_txt = localconfig.read_text(encoding="utf-8")
            self.assertIn('"StartupMode"\t\t"0"', patched_txt)
            self.assertIn('"BigPictureInForeground"\t\t"0"', patched_txt)
            self.assertIn('"StartMinimized"\t\t"1"', patched_txt)

            info_after = inspect_steam_silent_config(home=home, which_fn=lambda _: "/usr/bin/steam", is_flatpak_fn=lambda _: False)
            self.assertFalse(info_after["needsSilentConfig"])


class TestPhase21ConfigAndQmlIntegrity(unittest.TestCase):
    def test_config_dock_pin_move_card_and_gamepad_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp))
            gp = store.get_gamepad_config()
            self.assertEqual(gp["guideChord"], ["guide"])
            self.assertTrue(gp["fallbackEnabled"])
            self.assertEqual(gp["fallbackChord"], ["select", "start"])
            self.assertAlmostEqual(gp["quitHoldSeconds"], 2.5, places=2)
            self.assertEqual(gp["faceLayoutMode"], "auto")
            self.assertTrue(store.is_dock_pinned("steam-100") is False)

            # Toggle dock pin & move cards respecting favorites-first constraint
            self.assertTrue(store.toggle_dock_pin("steam-100"))
            self.assertIn("steam-100", store.get_dock_pinned_ids())
            self.assertFalse(store.toggle_dock_pin("steam-100"))

            store.toggle_favorite("g1")
            vis = ["g1", "g2", "g3"]
            # g1 is favorite, g2 is non-favorite -> cannot cross favorite boundary
            _v, ok_cross = store.move_card_in_row(vis, "g1", 1)
            self.assertFalse(ok_cross)
            # g2 and g3 are both non-favorites -> swaps cleanly
            v2, ok_swap = store.move_card_in_row(vis, "g2", 1)
            self.assertTrue(ok_swap)
            self.assertEqual(v2, ["g1", "g3", "g2"])

            store.set_gamepad_config(
                guide_chord=["select", "l3"],
                fallback_enabled=False,
                quit_hold_seconds=3.0,
                face_layout_mode="nintendo",
                button_remap={"paddle_l": "x"},
                pause_game_on_overlay=False,
            )
            store2 = ConfigStore(Path(tmp))
            gp2 = store2.get_gamepad_config()
            self.assertEqual(gp2["guideChord"], ["select", "l3"])
            self.assertFalse(gp2["fallbackEnabled"])
            self.assertAlmostEqual(gp2["quitHoldSeconds"], 3.0, places=2)
            self.assertEqual(gp2["faceLayoutMode"], "nintendo")
            self.assertEqual(gp2["buttonRemap"], {"paddle_l": "x"})
            self.assertFalse(gp2["pauseGameOnOverlay"])

            # Phase 2.2 Steam silent config persistence
            st = store2.get_steam_config()
            self.assertTrue(st["startSteamSilentOnLaunch"])
            self.assertEqual(st["silentConfigConsent"], "unset")
            store2.set_steam_config(start_steam_silent_on_launch=False, silent_config_consent="accepted")
            store3 = ConfigStore(Path(tmp))
            st2 = store3.get_steam_config()
            self.assertFalse(st2["startSteamSilentOnLaunch"])
            self.assertEqual(st2["silentConfigConsent"], "accepted")

    def test_qml_phase22_integrity_overlay_invariants_and_balanced_braces(self) -> None:
        qml_dir = ROOT / "buildui" / "qml"
        expected = {
            "Main.qml",
            "AboutDialog.qml",
            "ControllerDiagnosticsPanel.qml",
            "ControllerSettingsModal.qml",
            "HomeQuickGuideModal.qml",
            "ItemDetailModal.qml",
            "MigrationDialog.qml",
            "QuickGuideOverlay.qml",
            "SteamSilentConfigModal.qml",
            "GameCard.qml",
        }
        for name in expected:
            txt = (qml_dir / name).read_text(encoding="utf-8")
            self.assertNotIn("QtGraphicalEffects", txt, name)
            self.assertNotIn("GaussianBlur", txt, name)
            self.assertNotIn("FastBlur", txt, name)
            self.assertNotIn("import QtMultimedia", txt, name)

        # ItemDetailModal must have Play first & default + Favorite + Pin to Dock + Close (B)
        detail_qml = (qml_dir / "ItemDetailModal.qml").read_text(encoding="utf-8")
        self.assertIn("shell.launchCurrentItem()", detail_qml)
        self.assertIn("shell.toggleFavoriteCurrent()", detail_qml)
        self.assertIn("shell.toggleDockPinCurrent()", detail_qml)

        # Diagnostics must show Guide event received status, Last Overlay Error, Resolved Axes, & Controller Settings
        diag_qml = (qml_dir / "ControllerDiagnosticsPanel.qml").read_text(encoding="utf-8")
        self.assertIn("shell.guideEventReceived", diag_qml)
        self.assertIn("shell.guideEventDetail", diag_qml)
        self.assertIn("shell.hasOverlayError", diag_qml)
        self.assertIn("shell.lastOverlayError", diag_qml)
        self.assertIn("modelData.axisSummary", diag_qml)
        self.assertIn("requestControllerSettings", diag_qml)

        # AboutDialog must show Last Overlay Error + Steam Silent Startup setting & config guard trigger
        about_qml = (qml_dir / "AboutDialog.qml").read_text(encoding="utf-8")
        self.assertIn("shell.hasOverlayError", about_qml)
        self.assertIn("shell.lastOverlayError", about_qml)
        self.assertIn("shell.startSteamSilentOnLaunch", about_qml)
        self.assertIn("shell.openSteamSilentConfigGuard()", about_qml)

        # Main.qml must wire SteamSilentConfigModal + include steamSilentGuardOpen in modalOpen
        main_qml = (qml_dir / "Main.qml").read_text(encoding="utf-8")
        self.assertIn("shell.toggleDockPinCurrent()", main_qml)
        self.assertIn("shell.cycleActiveTabSort()", main_qml)
        self.assertIn("shell.clearHeldInputs", main_qml)
        self.assertIn("ControllerSettingsModal", main_qml)
        self.assertIn("HomeQuickGuideModal", main_qml)
        self.assertIn("SteamSilentConfigModal", main_qml)
        self.assertIn("shell.steamSilentGuardOpen", main_qml)

        # Phase 0-matched overlay lifecycle invariants (prevents immediate exit on Fedora KDE KWin Wayland!)
        overlay_qml = (qml_dir / "QuickGuideOverlay.qml").read_text(encoding="utf-8")
        self.assertIn("visible: false", overlay_qml)
        self.assertNotIn("visible: true", overlay_qml.split("Rectangle", 1)[0])

        overlay_py = (ROOT / "buildui" / "overlay_window.py").read_text(encoding="utf-8")
        self.assertIn('QT_WAYLAND_SHELL_INTEGRATION', overlay_py)
        self.assertNotIn("win.showFullScreen()", overlay_py)
        self.assertNotIn("win.setFlags(", overlay_py)
        self.assertIn("win.show()", overlay_py)
        self.assertIn("ANCHOR_TOP | ANCHOR_BOTTOM | ANCHOR_RIGHT", overlay_py)
        self.assertIn("KB_ON_DEMAND", overlay_py)
        self.assertIn("quitRequested.emit()", overlay_py)

        # app.py must capture overlay stderr via subprocess.PIPE (never DEVNULL)
        app_py = (ROOT / "buildui" / "app.py").read_text(encoding="utf-8")
        self.assertIn("stderr=subprocess.PIPE", app_py)
        self.assertNotIn("stderr=subprocess.DEVNULL", app_py)

        for qml_path in sorted(qml_dir.glob("*.qml")):
            qtxt = qml_path.read_text(encoding="utf-8")
            self.assertEqual(qtxt.count("{"), qtxt.count("}"), f"Unbalanced braces in {qml_path.name}")


class TestBootstrapAndModuleImports(unittest.TestCase):
    def test_bootstrap_and_helper_imports(self) -> None:
        import bootstrap  # noqa: E402
        from buildui.layershell_helper import compute_helper_cache_path, find_cached_layershell_so  # noqa: E402
        from buildui.paths import get_buildui_cache_dir, get_cache_dir  # noqa: E402

        self.assertIs(get_cache_dir, get_buildui_cache_dir)
        self.assertTrue(str(compute_helper_cache_path()).endswith(".so"))
        self.assertIsInstance(find_cached_layershell_so(), str)
        self.assertIsNotNone(bootstrap.main)


class TestWindowsCrossPlatformSupport(unittest.TestCase):
    def test_xinput_controller_manager_state_decoding_and_diagnostics(self) -> None:
        from buildui.backend.xinput_input import (
            XINPUT_GAMEPAD_A,
            XINPUT_GAMEPAD_BACK,
            XINPUT_GAMEPAD_GUIDE,
            XINPUT_GAMEPAD_START,
            WindowsXInputControllerManager,
            _XINPUT_STATE,
        )

        events: list[tuple[str, bool, float]] = []

        def on_event(dev: Any, ctrl: str, pressed: bool, val: float, now: float) -> None:
            events.append((ctrl, pressed, val))

        mgr = WindowsXInputControllerManager(on_event=on_event)

        # Mock XInputGetState response for slot 0
        state = _XINPUT_STATE()
        state.dwPacketNumber = 1
        state.Gamepad.wButtons = XINPUT_GAMEPAD_A | XINPUT_GAMEPAD_GUIDE
        state.Gamepad.bLeftTrigger = 200   # ~0.78 (above 0.55 threshold)
        state.Gamepad.bRightTrigger = 10   # ~0.04 (below 0.25 threshold)
        state.Gamepad.sThumbLX = 25000     # ~0.76 (above 0.46 threshold -> right)
        state.Gamepad.sThumbLY = 0

        def mock_get_state(slot: Any, byref_state: Any) -> int:
            if getattr(slot, "value", slot) == 0:
                ctypes.memmove(byref_state, ctypes.byref(state), ctypes.sizeof(state))
                return 0  # ERROR_SUCCESS
            return 1167   # ERROR_DEVICE_NOT_CONNECTED

        import ctypes
        mgr._get_state_fn = mock_get_state
        mgr._has_guide_ordinal = True

        mgr._query_all_slots(now=time.monotonic())

        # Check detected active device
        self.assertTrue(mgr.has_readable_physical_controller())
        active = mgr.get_active_physical_pressed()
        self.assertIn("a", active)
        self.assertIn("guide", active)
        self.assertIn("lt", active)
        self.assertIn("right", active)
        self.assertNotIn("b", active)
        self.assertNotIn("rt", active)

        # Check diagnostics snapshot format
        diag = mgr.get_diagnostics_snapshot()
        self.assertEqual(diag["readableCount"], 1)
        self.assertTrue(diag["guideEventReceived"])
        self.assertEqual(diag["guideEventCount"], 1)
        self.assertIn("guide", diag["pressedButtons"])
        self.assertIn("a", diag["pressedButtons"])
        self.assertEqual(len(diag["devices"]), 1)
        self.assertEqual(diag["devices"][0]["connection"], "Windows XInput")

        # Test grab and clear
        grabbed_cnt, tot = mgr.set_exclusive_grab(True)
        self.assertEqual(grabbed_cnt, 1)
        self.assertTrue(mgr.get_diagnostics_snapshot()["grabActive"])

        mgr.clear_all_pressed()
        self.assertEqual(len(mgr.get_active_physical_pressed()), 0)

    def test_windows_paths_and_demo_fallback(self) -> None:
        from buildui.backend.library_scanner import default_demo_games, resolve_item_media
        from buildui.paths import get_xdg_cache_home, get_xdg_config_home

        # Paths under Windows mock
        with mock.patch("sys.platform", "win32"), mock.patch.dict(os.environ, {"APPDATA": "/mock/roaming", "LOCALAPPDATA": "/mock/local"}):
            self.assertEqual(str(get_xdg_config_home()), "/mock/roaming")
            self.assertEqual(str(get_xdg_cache_home()), "/mock/local")

        # Fallback demo games
        demo_games = default_demo_games()
        self.assertGreaterEqual(len(demo_games), 5)
        titles = [g["title"] for g in demo_games]
        self.assertIn("Balatro", titles)
        self.assertIn("Hades", titles)
        self.assertIn("Ballionaire", titles)
        self.assertIn("Cyberpunk 2077", titles)
        self.assertIn("Celeste", titles)

        # Demo art media resolution
        with tempfile.TemporaryDirectory() as tmp:
            media = resolve_item_media(demo_games[0], Path(tmp), [], {})
            self.assertTrue(media.get("grid", "").endswith(".svg"))


if __name__ == "__main__":
    unittest.main()
