"""Windows XInput controller scanner, decoder, and diagnostics feed for BuildSlateOS.

Pure Python standard-library implementation (uses `ctypes.windll` on Windows, with zero external pip dependencies):
- Connects to Windows standard `xinput1_4.dll` (Windows 8/10/11) with fallback to `xinput1_3.dll` and `xinput9_1_0.dll`.
- Supports Xbox 360, Xbox One, Xbox Series X/S, and all 8BitDo controllers in XInput/2.4G/Bluetooth mode.
- Queries up to 4 controller slots via `XInputGetState` (and checks undocumented ordinal 100 `XInputGetStateEx` for the Guide/Xbox button).
- Implements the exact same callback and diagnostics interface as `EvdevControllerManager` so `app.py` and `FocusManager` work seamlessly on Windows.
- Runs on Linux during unit tests with clean mock driver support.
"""

from __future__ import annotations

import collections
import ctypes
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

# XInput button bitmasks (<Xinput.h>)
XINPUT_GAMEPAD_DPAD_UP = 0x0001
XINPUT_GAMEPAD_DPAD_DOWN = 0x0002
XINPUT_GAMEPAD_DPAD_LEFT = 0x0004
XINPUT_GAMEPAD_DPAD_RIGHT = 0x0008
XINPUT_GAMEPAD_START = 0x0010
XINPUT_GAMEPAD_BACK = 0x0020
XINPUT_GAMEPAD_LEFT_THUMB = 0x0040
XINPUT_GAMEPAD_RIGHT_THUMB = 0x0080
XINPUT_GAMEPAD_LEFT_SHOULDER = 0x0100
XINPUT_GAMEPAD_RIGHT_SHOULDER = 0x0200
XINPUT_GAMEPAD_GUIDE = 0x0400  # Exposed by XInputGetStateEx (ordinal 100)
XINPUT_GAMEPAD_A = 0x1000
XINPUT_GAMEPAD_B = 0x2000
XINPUT_GAMEPAD_X = 0x4000
XINPUT_GAMEPAD_Y = 0x8000

BUTTON_MAP: List[Tuple[int, str]] = [
    (XINPUT_GAMEPAD_A, "a"),
    (XINPUT_GAMEPAD_B, "b"),
    (XINPUT_GAMEPAD_X, "x"),
    (XINPUT_GAMEPAD_Y, "y"),
    (XINPUT_GAMEPAD_LEFT_SHOULDER, "lb"),
    (XINPUT_GAMEPAD_RIGHT_SHOULDER, "rb"),
    (XINPUT_GAMEPAD_BACK, "select"),
    (XINPUT_GAMEPAD_START, "start"),
    (XINPUT_GAMEPAD_LEFT_THUMB, "l3"),
    (XINPUT_GAMEPAD_RIGHT_THUMB, "r3"),
    (XINPUT_GAMEPAD_DPAD_UP, "up"),
    (XINPUT_GAMEPAD_DPAD_DOWN, "down"),
    (XINPUT_GAMEPAD_DPAD_LEFT, "left"),
    (XINPUT_GAMEPAD_DPAD_RIGHT, "right"),
    (XINPUT_GAMEPAD_GUIDE, "guide"),
]

# Hysteresis thresholds matching FocusManager & v0.5.8
ANALOG_PRESS_THRESHOLD = 0.46
ANALOG_RELEASE_THRESHOLD = 0.22
TRIGGER_PRESS_THRESHOLD = 0.55
TRIGGER_RELEASE_THRESHOLD = 0.25

# ctypes structures for Windows XInput
class _XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", ctypes.c_ushort),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


class _XINPUT_STATE(ctypes.Structure):
    _fields_ = [
        ("dwPacketNumber", ctypes.c_ulong),
        ("Gamepad", _XINPUT_GAMEPAD),
    ]


@dataclass
class XInputDeviceInfo:
    slot: int
    name: str = ""
    connection: str = "XInput"
    mode: str = "XInput"
    readable: bool = True
    grabbed: bool = False
    is_steam_virtual: bool = False
    is_guide_auxiliary: bool = False
    path: str = ""
    vid_pid: str = "045e:028e"
    pressed_controls: Set[str] = field(default_factory=set)
    axes: Dict[str, float] = field(default_factory=lambda: {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.0})
    axis_layout: Dict[str, Any] = field(default_factory=lambda: {
        "lx": 0, "ly": 1, "rx": 3, "ry": 4, "lt_axis": 2, "rt_axis": 5, "lt_btn": 312, "rt_btn": 313,
        "summary": "L-Stick: XInput LX/LY  ·  R-Stick: XInput RX/RY  ·  LT/RT: XInput Analog Triggers",
    })
    stick_pressed: Dict[str, bool] = field(default_factory=lambda: {"up": False, "down": False, "left": False, "right": False})
    trigger_pressed: Dict[str, bool] = field(default_factory=lambda: {"lt": False, "rt": False})
    hat_x: int = 0
    hat_y: int = 0

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "connection": self.connection,
            "mode": self.mode,
            "vidPid": self.vid_pid,
            "readable": self.readable,
            "grabbed": self.grabbed,
            "isSteamVirtual": self.is_steam_virtual,
            "axisSummary": self.axis_layout.get("summary", ""),
            "pressed": sorted(self.pressed_controls),
            "axes": {k: round(v, 3) for k, v in self.axes.items()},
        }


class WindowsXInputControllerManager:
    """Polls connected XInput gamepads on Windows and provides evdev-compatible event dispatch."""

    def __init__(
        self,
        on_event: Optional[Callable[[XInputDeviceInfo, str, bool, float, float], None]] = None,
        on_snapshot_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        self._on_event = on_event
        self._on_snapshot_changed = on_snapshot_changed
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._devices: Dict[int, XInputDeviceInfo] = {}
        self._event_log: Deque[Dict[str, Any]] = collections.deque(maxlen=40)
        self._guide_event_count = 0
        self._last_guide_event: Optional[Dict[str, Any]] = None
        self._grab_active = False

        self._xinput_dll: Any = None
        self._get_state_fn: Any = None
        self._has_guide_ordinal = False

        self._init_xinput_library()

    def _init_xinput_library(self) -> None:
        if sys.platform != "win32":
            return
        dll_names = ("xinput1_4.dll", "xinput1_3.dll", "xinput9_1_0.dll")
        for dll_name in dll_names:
            try:
                dll = ctypes.windll.LoadLibrary(dll_name)
                # Check for ordinal 100 (XInputGetStateEx) which reports the Guide button
                try:
                    fn_ex = dll[100]
                    self._xinput_dll = dll
                    self._get_state_fn = fn_ex
                    self._has_guide_ordinal = True
                    break
                except (AttributeError, KeyError):
                    pass
                if hasattr(dll, "XInputGetState"):
                    self._xinput_dll = dll
                    self._get_state_fn = dll.XInputGetState
                    self._has_guide_ordinal = False
                    break
            except OSError:
                continue

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, name="buildui-xinput-poller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None

    def _scan_devices(self, force: bool = False) -> None:
        # XInput slots are dynamically checked during poll loop
        self._query_all_slots(now=time.monotonic())

    def clear_all_pressed(self) -> None:
        with self._lock:
            for dev in self._devices.values():
                dev.pressed_controls.clear()
                dev.stick_pressed = {"up": False, "down": False, "left": False, "right": False}
                dev.trigger_pressed = {"lt": False, "rt": False}
                dev.hat_x = 0
                dev.hat_y = 0
                dev.axes = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.0}

    def get_active_physical_pressed(self) -> Set[str]:
        with self._lock:
            out: Set[str] = set()
            for dev in self._devices.values():
                if dev.readable:
                    out |= dev.pressed_controls
            return out

    def has_readable_physical_controller(self) -> bool:
        with self._lock:
            return any(d.readable for d in self._devices.values())

    def set_exclusive_grab(self, grab: bool) -> Tuple[int, int]:
        with self._lock:
            self._grab_active = bool(grab)
            cnt = len([d for d in self._devices.values() if d.readable])
            for d in self._devices.values():
                d.grabbed = bool(grab)
        if self._on_snapshot_changed:
            self._on_snapshot_changed()
        return cnt, max(cnt, 1 if grab else 0)

    def _record_diag_event(self, dev: XInputDeviceInfo, label: str, code_label: str, val_str: str) -> None:
        ts = time.strftime("%H:%M:%S")
        with self._lock:
            self._event_log.appendleft({
                "time": ts,
                "node": f"Slot {dev.slot}",
                "device": dev.name,
                "control": label,
                "code": code_label,
                "value": val_str,
            })

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set():
            now = time.monotonic()
            self._query_all_slots(now)
            time.sleep(0.012)  # ~83Hz polling loop

    def _query_all_slots(self, now: float) -> None:
        if self._get_state_fn is None:
            return

        state = _XINPUT_STATE()
        changed = False

        for slot in range(4):
            rc = self._get_state_fn(ctypes.c_ulong(slot), ctypes.byref(state))
            if rc == 0:  # ERROR_SUCCESS
                dev = self._devices.get(slot)
                if dev is None:
                    dev = XInputDeviceInfo(
                        slot=slot,
                        name=f"Xbox / XInput Wireless Controller (Slot {slot})",
                        connection="Windows XInput",
                        mode=f"XInput · Slot {slot}" + (" (Guide Ordinal 100)" if self._has_guide_ordinal else ""),
                        path=f"xinput://slot{slot}",
                        readable=True,
                    )
                    with self._lock:
                        self._devices[slot] = dev
                    changed = True
                self._process_gamepad_state(dev, state.Gamepad, now)
            else:
                if slot in self._devices:
                    with self._lock:
                        lost = self._devices.pop(slot)
                    # Release any held controls on disconnect
                    for ctrl in list(lost.pressed_controls):
                        if self._on_event:
                            self._on_event(lost, ctrl, False, 0.0, now)
                    changed = True

        if changed and self._on_snapshot_changed:
            self._on_snapshot_changed()

    def _process_gamepad_state(self, dev: XInputDeviceInfo, gp: _XINPUT_GAMEPAD, now: float) -> None:
        buttons = gp.wButtons
        # Update hat_x and hat_y from digital D-pad
        dev.hat_x = (1 if (buttons & XINPUT_GAMEPAD_DPAD_RIGHT) else 0) - (1 if (buttons & XINPUT_GAMEPAD_DPAD_LEFT) else 0)
        dev.hat_y = (1 if (buttons & XINPUT_GAMEPAD_DPAD_DOWN) else 0) - (1 if (buttons & XINPUT_GAMEPAD_DPAD_UP) else 0)

        # 1. Digital Buttons
        for mask, ctrl in BUTTON_MAP:
            is_down = bool(buttons & mask)
            was_down = ctrl in dev.pressed_controls
            if is_down != was_down:
                with self._lock:
                    if is_down:
                        dev.pressed_controls.add(ctrl)
                        if ctrl == "guide":
                            self._guide_event_count += 1
                            self._last_guide_event = {
                                "time": time.strftime("%H:%M:%S"),
                                "node": f"Slot {dev.slot}",
                                "device": dev.name,
                                "code": f"XINPUT_BTN_0x{mask:04X}",
                                "pressed": True,
                            }
                    else:
                        dev.pressed_controls.discard(ctrl)

                self._record_diag_event(
                    dev,
                    ctrl.upper(),
                    f"XINPUT_BTN_0x{mask:04X}",
                    "PRESSED" if is_down else "RELEASED",
                )
                if self._on_event:
                    self._on_event(dev, ctrl, is_down, 1.0 if is_down else 0.0, now)

        # 2. Analog Triggers (0..255)
        lt_val = gp.bLeftTrigger / 255.0
        rt_val = gp.bRightTrigger / 255.0
        dev.axes["lt"] = lt_val
        dev.axes["rt"] = rt_val

        for ctrl, val, cur_pressed in (("lt", lt_val, dev.trigger_pressed["lt"]), ("rt", rt_val, dev.trigger_pressed["rt"])):
            new_pressed = cur_pressed
            if not cur_pressed and val >= TRIGGER_PRESS_THRESHOLD:
                new_pressed = True
            elif cur_pressed and val <= TRIGGER_RELEASE_THRESHOLD:
                new_pressed = False

            if new_pressed != cur_pressed:
                dev.trigger_pressed[ctrl] = new_pressed
                with self._lock:
                    if new_pressed:
                        dev.pressed_controls.add(ctrl)
                    else:
                        dev.pressed_controls.discard(ctrl)
                self._record_diag_event(
                    dev,
                    ctrl.upper(),
                    f"XINPUT_{ctrl.upper()}_TRIGGER",
                    f"{val:.2f} ({'PRESSED' if new_pressed else 'RELEASED'})",
                )
                if self._on_event:
                    self._on_event(dev, ctrl, new_pressed, val if new_pressed else 0.0, now)

        # 3. Analog Sticks (-32768..32767)
        lx = max(-1.0, min(1.0, gp.sThumbLX / 32767.0))
        ly = max(-1.0, min(1.0, gp.sThumbLY / 32767.0))  # XInput positive Y is UP
        rx = max(-1.0, min(1.0, gp.sThumbRX / 32767.0))
        ry = max(-1.0, min(1.0, gp.sThumbRY / 32767.0))

        dev.axes["lx"] = lx
        dev.axes["ly"] = -ly  # Invert for UI consistency (negative is UP in QML/screen coords)
        dev.axes["rx"] = rx
        dev.axes["ry"] = -ry

        # Stick-to-Dpad conversion for left thumbstick
        self._update_stick_dir(dev, "left", lx <= -ANALOG_PRESS_THRESHOLD, lx >= -ANALOG_RELEASE_THRESHOLD, abs(lx), now)
        self._update_stick_dir(dev, "right", lx >= ANALOG_PRESS_THRESHOLD, lx <= ANALOG_RELEASE_THRESHOLD, abs(lx), now)
        self._update_stick_dir(dev, "up", ly >= ANALOG_PRESS_THRESHOLD, ly <= ANALOG_RELEASE_THRESHOLD, abs(ly), now)
        self._update_stick_dir(dev, "down", ly <= -ANALOG_PRESS_THRESHOLD, ly >= -ANALOG_RELEASE_THRESHOLD, abs(ly), now)

    def _update_stick_dir(self, dev: XInputDeviceInfo, dname: str, press_cond: bool, rel_cond: bool, val: float, now: float) -> None:
        cur = dev.stick_pressed[dname]
        new_state = cur
        if not cur and press_cond:
            new_state = True
        elif cur and rel_cond:
            new_state = False

        if new_state != cur:
            dev.stick_pressed[dname] = new_state
            with self._lock:
                if new_state:
                    dev.pressed_controls.add(dname)
                else:
                    dev.pressed_controls.discard(dname)
            self._record_diag_event(
                dev,
                f"LSTICK_{dname.upper()}",
                "XINPUT_THUMB_LX/LY",
                f"{val:.2f} ({'PRESSED' if new_state else 'RELEASED'})",
            )
            if self._on_event:
                self._on_event(dev, dname, new_state, val if new_state else 0.0, now)

    def get_diagnostics_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            devices = [d.to_public_dict() for d in self._devices.values()]
            events = list(self._event_log)
            active_dev = next(iter(self._devices.values()), None)
            pressed = sorted(active_dev.pressed_controls) if active_dev else []
            axes = dict(active_dev.axes) if active_dev else {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.0}

            guide_detail = "None received yet (press Guide / Xbox button or Select+Start)"
            if self._last_guide_event:
                ev = self._last_guide_event
                guide_detail = f"YES ({self._guide_event_count} received) — [{ev['time']}] {ev['node']} {ev['code']}"

            return {
                "grabActive": self._grab_active,
                "guideEventReceived": self._guide_event_count > 0,
                "guideEventCount": self._guide_event_count,
                "guideEventDetail": guide_detail,
                "readableCount": len(devices),
                "devices": devices,
                "pressedButtons": pressed,
                "axes": axes,
                "events": events,
                "steamVirtualPresent": False,
                "steamVirtualSummary": "Direct XInput Active",
                "activeEvdevNodes": f"{len(devices)} XInput controller(s) active" if devices else "Waiting for XInput gamepad…",
                "permissionErrors": [],
            }
