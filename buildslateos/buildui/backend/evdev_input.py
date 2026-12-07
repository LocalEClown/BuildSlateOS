"""OS-level Linux evdev controller scanner, decoder, exclusive grabber, and diagnostics feed.

Pure stdlib implementation (no `python3-evdev` RPM dependency needed):
- Reads `/dev/input/event*` directly with Linux `input_event` structs + `fcntl.ioctl`.
- Classifies physical controllers (USB, Bluetooth, 2.4GHz HID) across Xbox/XInput,
  PlayStation, Nintendo Switch, and all 8BitDo modes (XInput, DInput, Switch, Bluetooth).
- Explicitly identifies `Steam Virtual Gamepad` / Valve virtual pads without letting them
  swallow physical Guide / Select+Start chords or double-fire UI navigation.
- Supports atomic `EVIOCGRAB` exclusive input grabbing so the running game receives ZERO
  controller input while the BuildSlateOS Quick Guide overlay is open (and automatically
  releases grab on close or fd teardown/crash).
"""

from __future__ import annotations

try:
    import fcntl
except ImportError:
    fcntl = None  # type: ignore
import errno
import glob
import os
import select
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Set, Tuple

from ..paths import safe_log_error

# Linux input event constants (<linux/input.h> / <linux/input-event-codes.h>)
EV_SYN = 0x00
EV_KEY = 0x01
EV_ABS = 0x03

# ioctl numbers on Linux (x86_64 / aarch64)
def _ioc(dir_bits: int, typ: int, nr: int, size: int) -> int:
    return (dir_bits << 30) | (size << 16) | (typ << 8) | nr


def _ior(typ: str, nr: int, size: int) -> int:
    return _ioc(2, ord(typ), nr, size)


def _iow_int(typ: str, nr: int) -> int:
    return _ioc(1, ord(typ), nr, 4)


EVIOCGVERSION = _ior("E", 0x01, 4)
EVIOCGID = _ior("E", 0x02, 8)
EVIOCGNAME_256 = _ior("E", 0x06, 256)
EVIOCGUNIQ_128 = _ior("E", 0x08, 128)
EVIOCGBIT_EV = _ior("E", 0x20, 8)
EVIOCGBIT_KEY = _ior("E", 0x20 + EV_KEY, 96)
EVIOCGBIT_ABS = _ior("E", 0x20 + EV_ABS, 8)
EVIOCGRAB = _iow_int("E", 0x90)


def eviocgabs(axis: int) -> int:
    return _ior("E", 0x40 + int(axis), 24)


# Linux struct input_event on 64-bit Linux (timeval ll + type H + code H + value i = 24 bytes)
INPUT_EVENT_STRUCT = struct.Struct("=llHHi" if struct.calcsize("=llHHi") == 24 else "=qqHHi")
INPUT_ID_STRUCT = struct.Struct("=HHHH")
INPUT_ABSINFO_STRUCT = struct.Struct("=iiiiii")

# Linux bus types (<linux/input.h>)
BUS_USB = 0x03
BUS_BLUETOOTH = 0x05
BUS_VIRTUAL = 0x06
BUS_I2C = 0x18

# Known USB/BT vendor IDs
VENDOR_MICROSOFT = 0x045E
VENDOR_SONY = 0x054C
VENDOR_NINTENDO = 0x057E
VENDOR_VALVE = 0x28DE
VENDOR_8BITDO = 0x2DC8
VENDOR_LOGITECH = 0x046D

# Canonical Linux EV_KEY codes -> BuildUI logical button tokens
EV_KEY_TO_CONTROL: Dict[int, str] = {
    # Standard Xbox / XInput / Gamepad cluster
    0x130: "a",       # BTN_SOUTH
    0x131: "b",       # BTN_EAST
    0x132: "c",       # BTN_C (rare DInput)
    0x134: "x",       # BTN_WEST
    0x133: "y",       # BTN_NORTH
    0x135: "z",       # BTN_Z (Switch capture / extra)
    0x136: "lb",      # BTN_TL
    0x137: "rb",      # BTN_TR
    0x138: "lt",      # BTN_TL2
    0x139: "rt",      # BTN_TR2
    0x13A: "select",  # BTN_SELECT
    0x13B: "start",   # BTN_START
    0x13C: "guide",   # BTN_MODE
    0x13D: "l3",      # BTN_THUMBL
    0x13E: "r3",      # BTN_THUMBR
    # D-Pad button variants (Switch Pro, DualSense, Bluetooth DInput)
    0x220: "up",      # BTN_DPAD_UP
    0x221: "down",    # BTN_DPAD_DOWN
    0x222: "left",    # BTN_DPAD_LEFT
    0x223: "right",   # BTN_DPAD_RIGHT
    # Classic HID/DInput joystick range (0x120..0x12F — used by some 8BitDo DInput firmwares)
    0x120: "a",       # BTN_TRIGGER
    0x121: "b",       # BTN_THUMB
    0x123: "x",       # BTN_TOP
    0x124: "y",       # BTN_TOP2
    0x126: "lb",      # BTN_BASE
    0x127: "rb",      # BTN_BASE2
    0x128: "lt",      # BTN_BASE3
    0x129: "rt",      # BTN_BASE4
    0x12A: "select",  # BTN_BASE5
    0x12B: "start",   # BTN_BASE6
    0x12C: "guide",
    0x12D: "l3",
    0x12E: "r3",
    0x12F: "guide",   # BTN_DEAD
    # Extra back paddles / Switch Home/Capture / Consumer Control Guide fallbacks
    0x066: "guide",   # KEY_HOME (only honored on controller auxiliary consumer nodes)
    0x0AC: "guide",   # KEY_HOMEPAGE (some BT pads emit HID consumer Home on Guide)
    0x13F: "guide",   # BTN_RECORD / Capture fallback if mapped
    0x2C0: "paddle_l",  # BTN_TRIGGER_HAPPY1
    0x2C1: "paddle_r",  # BTN_TRIGGER_HAPPY2
}

GUIDE_KEY_CODES: Set[int] = {0x13C, 0x12C, 0x12F, 0x0AC, 0x066, 0x13F}
KEYBOARD_ALPHA_TEST_CODES: Set[int] = {0x1C, 0x1E, 0x20, 0x2E, 0x30, 0x39}  # ENTER, A, D, C, B, SPACE
MOUSE_BTN_TEST_CODES: Set[int] = {0x110, 0x111}  # BTN_LEFT, BTN_RIGHT

# Exact v0.5.8 navigation stick & calibrated trigger hysteresis thresholds
ANALOG_PRESS_THRESHOLD = 0.46
ANALOG_RELEASE_THRESHOLD = 0.22
TRIGGER_PRESS_THRESHOLD = 0.55
TRIGGER_RELEASE_THRESHOLD = 0.25

EV_ABS_NAMES: Dict[int, str] = {
    0x00: "ABS_X",
    0x01: "ABS_Y",
    0x02: "ABS_Z",
    0x03: "ABS_RX",
    0x04: "ABS_RY",
    0x05: "ABS_RZ",
    0x06: "ABS_THROTTLE",
    0x07: "ABS_RUDDER",
    0x08: "ABS_WHEEL",
    0x09: "ABS_GAS",
    0x0A: "ABS_BRAKE",
    0x10: "ABS_HAT0X",
    0x11: "ABS_HAT0Y",
}

EV_KEY_NAMES: Dict[int, str] = {
    0x066: "KEY_HOME",
    0x0AC: "KEY_HOMEPAGE",
    0x120: "BTN_TRIGGER",
    0x121: "BTN_THUMB",
    0x122: "BTN_THUMB2",
    0x123: "BTN_TOP",
    0x124: "BTN_TOP2",
    0x125: "BTN_PINKIE",
    0x126: "BTN_BASE",
    0x127: "BTN_BASE2",
    0x128: "BTN_BASE3",
    0x129: "BTN_BASE4",
    0x12A: "BTN_BASE5",
    0x12B: "BTN_BASE6",
    0x12F: "BTN_DEAD",
    0x130: "BTN_SOUTH",
    0x131: "BTN_EAST",
    0x132: "BTN_C",
    0x133: "BTN_NORTH",
    0x134: "BTN_WEST",
    0x135: "BTN_Z",
    0x136: "BTN_TL",
    0x137: "BTN_TR",
    0x138: "BTN_TL2",
    0x139: "BTN_TR2",
    0x13A: "BTN_SELECT",
    0x13B: "BTN_START",
    0x13C: "BTN_MODE",
    0x13D: "BTN_THUMBL",
    0x13E: "BTN_THUMBR",
    0x13F: "BTN_RECORD",
    0x220: "BTN_DPAD_UP",
    0x221: "BTN_DPAD_DOWN",
    0x222: "BTN_DPAD_LEFT",
    0x223: "BTN_DPAD_RIGHT",
    0x2C0: "BTN_TRIGGER_HAPPY1",
    0x2C1: "BTN_TRIGGER_HAPPY2",
}


def format_key_code(code: int) -> str:
    name = EV_KEY_NAMES.get(code)
    return f"EV_KEY {name} (0x{code:03x})" if name else f"EV_KEY 0x{code:03x}"


def format_abs_code(code: int) -> str:
    name = EV_ABS_NAMES.get(code)
    return f"EV_ABS {name} (0x{code:02x})" if name else f"EV_ABS 0x{code:02x}"


def resolve_device_axis_layout(key_codes: Set[int], abs_codes: Set[int]) -> Dict[str, Any]:
    """Infer Left Stick, Right Stick, and LT/RT trigger bindings purely from kernel capabilities.

    Never hard-codes the Xbox layout:
    - Xbox / XInput / DualSense / Steam Virtual: has ABS_RX(0x03)+ABS_RY(0x04) -> Right Stick,
      and ABS_Z(0x02)+ABS_RZ(0x05) -> Analog Triggers.
    - 8BitDo DInput / Bluetooth / Android / Generic HID: lacks ABS_RX/ABS_RY and puts
      Right Stick on ABS_Z(0x02)+ABS_RZ(0x05), with triggers on ABS_BRAKE(0x0a)+ABS_GAS(0x09)
      and/or digital BTN_TL2(0x138)+BTN_TR2(0x139).
    - Switch Pro / 8BitDo Switch: has ABS_RX(0x03)+ABS_RY(0x04) -> Right Stick,
      and digital BTN_TL2(0x138)+BTN_TR2(0x139) triggers (no analog trigger axes).
    """
    lx_axis: Optional[int] = 0x00 if 0x00 in abs_codes else None
    ly_axis: Optional[int] = 0x01 if 0x01 in abs_codes else None

    rx_axis: Optional[int] = None
    ry_axis: Optional[int] = None
    if 0x03 in abs_codes and 0x04 in abs_codes:
        rx_axis, ry_axis = 0x03, 0x04
    elif 0x02 in abs_codes and 0x05 in abs_codes:
        rx_axis, ry_axis = 0x02, 0x05
    elif 0x03 in abs_codes and 0x05 in abs_codes:
        rx_axis, ry_axis = 0x03, 0x05
    elif 0x02 in abs_codes and 0x04 in abs_codes:
        rx_axis, ry_axis = 0x02, 0x04
    else:
        if 0x03 in abs_codes:
            rx_axis = 0x03
        if 0x04 in abs_codes:
            ry_axis = 0x04

    stick_axes = {a for a in (lx_axis, ly_axis, rx_axis, ry_axis) if a is not None}

    lt_axis: Optional[int] = None
    rt_axis: Optional[int] = None
    if 0x0A in abs_codes and 0x0A not in stick_axes:
        lt_axis = 0x0A
    elif 0x02 in abs_codes and 0x02 not in stick_axes:
        lt_axis = 0x02

    if 0x09 in abs_codes and 0x09 not in stick_axes:
        rt_axis = 0x09
    elif 0x05 in abs_codes and 0x05 not in stick_axes:
        rt_axis = 0x05

    lt_btn: Optional[int] = 0x138 if 0x138 in key_codes else (0x128 if 0x128 in key_codes else None)
    rt_btn: Optional[int] = 0x139 if 0x139 in key_codes else (0x129 if 0x129 in key_codes else None)

    def _short_abs(code: Optional[int]) -> str:
        if code is None:
            return "-"
        return f"{EV_ABS_NAMES.get(code, 'ABS')}(0x{code:02x})"

    def _short_key(code: Optional[int]) -> str:
        if code is None:
            return "-"
        return f"{EV_KEY_NAMES.get(code, 'KEY')}(0x{code:03x})"

    trig_parts: List[str] = []
    if lt_axis is not None or rt_axis is not None:
        trig_parts.append(f"{_short_abs(lt_axis)}/{_short_abs(rt_axis)}")
    if lt_btn is not None or rt_btn is not None:
        trig_parts.append(f"{_short_key(lt_btn)}/{_short_key(rt_btn)}")
    trig_txt = " + ".join(trig_parts) if trig_parts else "none"

    summary = (
        f"L-Stick: {_short_abs(lx_axis)}/{_short_abs(ly_axis)}  ·  "
        f"R-Stick: {_short_abs(rx_axis)}/{_short_abs(ry_axis)}  ·  "
        f"LT/RT: {trig_txt}"
    )

    return {
        "lx": lx_axis,
        "ly": ly_axis,
        "rx": rx_axis,
        "ry": ry_axis,
        "lt_axis": lt_axis,
        "rt_axis": rt_axis,
        "lt_btn": lt_btn,
        "rt_btn": rt_btn,
        "summary": summary,
    }

PHANTOM_NAME_KEYWORDS = (
    "motion sensor",
    "gyro",
    "accelerometer",
    "imu",
    "touchpad",
    "keyboard",
    "mouse",
    "consumer control",
    "system control",
    "audio",
    "hdmi",
)


def decode_bitmask(buf: bytes) -> Set[int]:
    """Decode a kernel EVIOCGBIT byte buffer into integer event/key/abs codes."""
    codes: Set[int] = set()
    for byte_idx, val in enumerate(buf):
        if not val:
            continue
        for bit in range(8):
            if val & (1 << bit):
                codes.add(byte_idx * 8 + bit)
    return codes


def bustype_to_connection(bustype: int, name: str = "", uniq: str = "") -> str:
    low = f"{name} {uniq}".lower()
    if bustype == BUS_BLUETOOTH:
        return "Bluetooth"
    if bustype == BUS_VIRTUAL:
        return "Virtual (uinput)"
    if bustype == BUS_USB:
        if "2.4g" in low or "dongle" in low or "wireless receiver" in low:
            return "2.4GHz USB Dongle"
        return "USB"
    if bustype == BUS_I2C:
        return "Built-in (I2C)"
    if "bluetooth" in low:
        return "Bluetooth"
    return f"HID (bus 0x{bustype:02x})"


def classify_controller_device(
    name: str,
    bustype: int,
    vendor: int,
    product: int,
    key_codes: Set[int],
    abs_codes: Set[int],
    uniq: str = "",
) -> Dict[str, Any]:
    """Classify an evdev node cleanly: controller vs non-gamepad vs Steam virtual vs 8BitDo mode."""
    clean_name = str(name or "").strip() or "Linux Input Device"
    low = clean_name.lower()

    has_gamepad_btn = bool(key_codes & ({0x130, 0x131, 0x133, 0x134, 0x13A, 0x13B, 0x120, 0x121}))
    has_sticks_or_hat = bool(abs_codes & {0x00, 0x01, 0x03, 0x04, 0x10, 0x11})
    has_keyboard_alpha = bool(key_codes & KEYBOARD_ALPHA_TEST_CODES)
    has_mouse_btn = bool(key_codes & MOUSE_BTN_TEST_CODES)

    is_phantom_name = any(k in low for k in PHANTOM_NAME_KEYWORDS)
    # Real gamepads have BTN_SOUTH/BTN_TRIGGER and NEVER look like a keyboard or mouse
    is_gamepad = (
        has_gamepad_btn
        and not has_keyboard_alpha
        and not has_mouse_btn
        and not (is_phantom_name and 0x130 not in key_codes)
    )
    if (
        not is_gamepad
        and not has_keyboard_alpha
        and not has_mouse_btn
        and ("gamepad" in low or "controller" in low)
        and has_sticks_or_hat
        and not is_phantom_name
    ):
        is_gamepad = True

    is_controller_vendor = vendor in (
        VENDOR_8BITDO,
        VENDOR_MICROSOFT,
        VENDOR_NINTENDO,
        VENDOR_SONY,
        VENDOR_VALVE,
        VENDOR_LOGITECH,
    )
    is_controller_name = any(
        k in low for k in ("8bitdo", "controller", "gamepad", "xbox", "x-box", "pro controller", "dualsense", "dualshock")
    )
    # Some 8BitDo / Bluetooth controllers expose a separate Consumer Control HID node that emits KEY_HOMEPAGE / BTN_MODE
    is_guide_auxiliary = bool(
        not is_gamepad
        and not has_keyboard_alpha
        and not has_mouse_btn
        and (key_codes & GUIDE_KEY_CODES)
        and (is_controller_vendor or is_controller_name)
    )

    is_steam_virtual = (
        "steam virtual" in low
        or "steam controller" in low
        or (vendor == VENDOR_VALVE and bustype == BUS_VIRTUAL)
        or (bustype == BUS_VIRTUAL and "x-box 360" in low)
        or (bustype == BUS_VIRTUAL and "xbox 360" in low)
    )

    conn_type = bustype_to_connection(bustype, clean_name, uniq)

    # Determine mode (important for 8BitDo XInput/DInput/Switch/Bluetooth & Steam Virtual)
    if is_guide_auxiliary:
        mode = "Controller Guide / Consumer Node (Read-Only)"
    elif is_steam_virtual:
        mode = "Steam Virtual (XInput Emulated)"
    elif "8bitdo" in low or vendor == VENDOR_8BITDO:
        if "pro controller" in low or "switch" in low or vendor == VENDOR_NINTENDO:
            mode = "8BitDo · Switch"
        elif "x-box" in low or "xbox" in low or vendor == VENDOR_MICROSOFT:
            mode = "8BitDo · XInput"
        elif bustype == BUS_BLUETOOTH and (0x120 in key_codes or "dinput" in low or "d-input" in low):
            mode = "8BitDo · Bluetooth DInput"
        elif bustype == BUS_BLUETOOTH:
            mode = "8BitDo · Bluetooth"
        elif 0x120 in key_codes and 0x130 not in key_codes:
            mode = "8BitDo · DInput"
        else:
            mode = "8BitDo · XInput/HID"
    elif vendor == VENDOR_NINTENDO or "nintendo" in low or "pro controller" in low or "joy-con" in low:
        mode = "Switch Pro / HID"
    elif vendor == VENDOR_SONY or "dualsense" in low or "dualshock" in low or "playstation" in low or "ps5" in low or "ps4" in low:
        mode = "PlayStation HID"
    elif vendor == VENDOR_MICROSOFT or "x-box" in low or "xbox" in low or "xinput" in low:
        mode = "XInput"
    elif 0x130 in key_codes:
        mode = "Standard Gamepad"
    else:
        mode = "DInput / Generic HID"

    can_grab = bool(is_gamepad and not is_guide_auxiliary and not has_keyboard_alpha and not has_mouse_btn)

    return {
        "is_gamepad": is_gamepad,
        "is_guide_auxiliary": is_guide_auxiliary,
        "can_grab": can_grab,
        "has_keyboard_alpha": has_keyboard_alpha,
        "has_mouse_btn": has_mouse_btn,
        "is_steam_virtual": is_steam_virtual,
        "name": clean_name,
        "connection": conn_type,
        "mode": mode,
        "vid_pid": f"{vendor:04x}:{product:04x}",
        "has_guide": bool(key_codes & GUIDE_KEY_CODES),
        "has_select": 0x13A in key_codes or 0x12A in key_codes,
        "has_start": 0x13B in key_codes or 0x12B in key_codes,
    }


def calibrate_trigger_range(min_val: int, max_val: int, init_val: int = 0) -> Tuple[int, int]:
    """Calibrate an analog trigger's resting range from EVIOCGABS `(value, minimum, maximum)`.

    Some controllers report `[-32768, 32767]` via EVIOCGABS when the trigger physically rests at `0`
    (with slight `-1` electrical jitter). Using `(0, max_val)` prevents `-1` from normalizing to `0.50`
    and latching LT/RT stuck pressed.
    """
    if max_val <= min_val:
        return (0, 255)
    span = max_val - min_val
    if min_val < -4096 and abs(init_val) <= span * 0.08 and max_val > 0:
        return (0, max_val)
    return (min_val, max_val)


def normalize_abs_value(value: int, min_val: int, max_val: int, is_trigger: bool = False) -> float:
    """Normalize an integer EV_ABS reading into [-1.0, 1.0] (or [0.0, 1.0] for triggers)."""
    span = max_val - min_val
    if span <= 0:
        return 0.0
    if is_trigger:
        norm = (value - min_val) / float(span)
        return max(0.0, min(1.0, norm))
    center = (min_val + max_val) / 2.0
    half = span / 2.0
    if half <= 0:
        return 0.0
    return max(-1.0, min(1.0, (value - center) / half))


@dataclass
class EvdevDeviceInfo:
    path: str
    fd: int = -1
    name: str = ""
    connection: str = ""
    mode: str = ""
    vid_pid: str = "0000:0000"
    bustype: int = 0
    vendor: int = 0
    product: int = 0
    is_steam_virtual: bool = False
    is_guide_auxiliary: bool = False
    can_grab: bool = True
    readable: bool = False
    error: str = ""
    grabbed: bool = False
    has_guide: bool = False
    abs_ranges: Dict[int, Tuple[int, int]] = field(default_factory=dict)
    abs_init: Dict[int, int] = field(default_factory=dict)
    trigger_ranges: Dict[int, Tuple[int, int]] = field(default_factory=dict)
    key_codes: Set[int] = field(default_factory=set)
    abs_codes: Set[int] = field(default_factory=set)
    axis_layout: Dict[str, Any] = field(default_factory=dict)
    pressed_controls: Set[str] = field(default_factory=set)
    axes: Dict[str, float] = field(default_factory=lambda: {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.0})
    hat_x: int = 0
    hat_y: int = 0
    lt_digital: bool = False
    lt_analog: bool = False
    rt_digital: bool = False
    rt_analog: bool = False
    _last_rstick_log: Dict[str, float] = field(default_factory=lambda: {"rx": 0.0, "ry": 0.0})

    def ensure_axis_layout(self) -> Dict[str, Any]:
        if not self.axis_layout:
            abs_c = set(self.abs_codes) or set(self.abs_ranges.keys())
            self.axis_layout = resolve_device_axis_layout(set(self.key_codes), abs_c)
        return self.axis_layout

    def to_public_dict(self) -> Dict[str, Any]:
        layout = self.ensure_axis_layout()
        return {
            "path": self.path,
            "name": self.name,
            "connection": self.connection,
            "mode": self.mode,
            "vidPid": self.vid_pid,
            "isSteamVirtual": self.is_steam_virtual,
            "isGuideAuxiliary": self.is_guide_auxiliary,
            "canGrab": self.can_grab,
            "readable": self.readable,
            "activeReader": "evdev (read-only aux)" if self.is_guide_auxiliary else ("evdev" if self.readable else "none"),
            "error": self.error,
            "grabbed": self.grabbed,
            "hasGuideButton": self.has_guide,
            "axisSummary": str(layout.get("summary") or ""),
            "pressedCount": len(self.pressed_controls),
            "pressedList": sorted(self.pressed_controls),
        }


def _read_sysfs_device_name(event_path: str) -> str:
    ev_name = Path(event_path).name
    sys_name = Path("/sys/class/input") / ev_name / "device" / "name"
    try:
        if sys_name.is_file():
            return sys_name.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        pass
    return ""


def _read_sysfs_id(event_path: str) -> Tuple[int, int, int]:
    ev_name = Path(event_path).name
    id_dir = Path("/sys/class/input") / ev_name / "device" / "id"
    vals = []
    for part in ("bustype", "vendor", "product"):
        try:
            txt = (id_dir / part).read_text(encoding="utf-8", errors="replace").strip()
            vals.append(int(txt, 16))
        except Exception:
            vals.append(0)
    return vals[0], vals[1], vals[2]


class EvdevControllerManager:
    """Background non-blocking `/dev/input/event*` watcher, grabber, and diagnostics producer."""

    def __init__(
        self,
        on_event: Optional[Callable[[EvdevDeviceInfo, str, bool, float, int], None]] = None,
        on_snapshot_changed: Optional[Callable[[], None]] = None,
        logger: Optional[Any] = None,
    ) -> None:
        self._on_event = on_event
        self._on_snapshot_changed = on_snapshot_changed
        self._logger = logger
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._devices_by_fd: Dict[int, EvdevDeviceInfo] = {}
        self._unreadable_devices: Dict[str, EvdevDeviceInfo] = {}
        self._js_nodes: List[str] = []
        self._grab_requested: bool = False
        self._event_log: Deque[Dict[str, Any]] = deque(maxlen=40)
        self._last_scan: float = 0.0
        self._guide_event_count: int = 0
        self._last_guide_event: Dict[str, Any] = {}
        self._last_loop_err_ts: float = 0.0

    def _safe_emit_event(self, dev: EvdevDeviceInfo, ctrl: str, pressed: bool, val: float, now: float) -> None:
        if not self._on_event:
            return
        try:
            self._on_event(dev, ctrl, pressed, val, now)
        except Exception as exc:
            safe_log_error(
                self._logger,
                "EVDEV_CALLBACK_ERROR",
                f"on_event callback failed for {dev.path} ({ctrl})",
                exc,
                include_traceback=True,
            )

    def _safe_notify_snapshot(self) -> None:
        if not self._on_snapshot_changed:
            return
        try:
            self._on_snapshot_changed()
        except Exception as exc:
            safe_log_error(
                self._logger,
                "EVDEV_CALLBACK_ERROR",
                "on_snapshot_changed callback failed",
                exc,
                include_traceback=True,
            )

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._scan_devices(force=True)
        self._thread = threading.Thread(target=self._run_loop, name="buildui-evdev", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.set_exclusive_grab(False)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        with self._lock:
            for dev in list(self._devices_by_fd.values()):
                self._close_fd(dev.fd)
            self._devices_by_fd.clear()

    def _close_fd(self, fd: int) -> None:
        if fd >= 0:
            try:
                fcntl.ioctl(fd, EVIOCGRAB, 0)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass

    def _probe_event_node(self, path: str) -> Optional[EvdevDeviceInfo]:
        if fcntl is None:
            return None
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except PermissionError as exc:
            sname = _read_sysfs_device_name(path)
            bt, vid, pid = _read_sysfs_id(path)
            low = sname.lower()
            if any(k in low for k in ("controller", "gamepad", "xbox", "8bitdo", "switch", "dualshock", "dualsense", "steam")):
                cls_info = classify_controller_device(sname, bt, vid, pid, {0x130}, {0x00, 0x01})
                return EvdevDeviceInfo(
                    path=path,
                    fd=-1,
                    name=cls_info["name"],
                    connection=cls_info["connection"],
                    mode=cls_info["mode"],
                    vid_pid=cls_info["vid_pid"],
                    bustype=bt,
                    vendor=vid,
                    product=pid,
                    is_steam_virtual=cls_info["is_steam_virtual"],
                    readable=False,
                    error=f"Permission denied ({exc.strerror or 'EACCES'})",
                )
            return None
        except OSError:
            return None

        try:
            nbuf = bytearray(256)
            fcntl.ioctl(fd, EVIOCGNAME_256, nbuf)
            name = nbuf.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()

            id_buf = bytearray(8)
            fcntl.ioctl(fd, EVIOCGID, id_buf)
            bustype, vendor, product, _ = INPUT_ID_STRUCT.unpack(id_buf)

            uniq = ""
            try:
                ubuf = bytearray(128)
                fcntl.ioctl(fd, EVIOCGUNIQ_128, ubuf)
                uniq = ubuf.split(b"\x00", 1)[0].decode("utf-8", "replace").strip()
            except OSError:
                pass

            kbuf = bytearray(96)
            try:
                fcntl.ioctl(fd, EVIOCGBIT_KEY, kbuf)
            except OSError:
                pass
            abuf = bytearray(8)
            try:
                fcntl.ioctl(fd, EVIOCGBIT_ABS, abuf)
            except OSError:
                pass

            key_codes = decode_bitmask(bytes(kbuf))
            abs_codes = decode_bitmask(bytes(abuf))
            cls_info = classify_controller_device(name, bustype, vendor, product, key_codes, abs_codes, uniq=uniq)
            if not cls_info["is_gamepad"] and not cls_info["is_guide_auxiliary"]:
                os.close(fd)
                return None

            axis_layout = resolve_device_axis_layout(key_codes, abs_codes)
            trigger_axis_codes = {
                c for c in (axis_layout.get("lt_axis"), axis_layout.get("rt_axis")) if c is not None
            }
            abs_ranges: Dict[int, Tuple[int, int]] = {}
            abs_init: Dict[int, int] = {}
            trigger_ranges: Dict[int, Tuple[int, int]] = {}
            for axis in abs_codes:
                if axis >= 0x40:
                    continue
                try:
                    infobuf = bytearray(24)
                    fcntl.ioctl(fd, eviocgabs(axis), infobuf)
                    val, min_v, max_v, _fuzz, _flat, _res = INPUT_ABSINFO_STRUCT.unpack(infobuf)
                    abs_ranges[axis] = (min_v, max_v)
                    abs_init[axis] = val
                    if axis in trigger_axis_codes:
                        trigger_ranges[axis] = calibrate_trigger_range(min_v, max_v, val)
                except OSError:
                    pass

            dev = EvdevDeviceInfo(
                path=path,
                fd=fd,
                name=cls_info["name"],
                connection=cls_info["connection"],
                mode=cls_info["mode"],
                vid_pid=cls_info["vid_pid"],
                bustype=bustype,
                vendor=vendor,
                product=product,
                is_steam_virtual=cls_info["is_steam_virtual"],
                is_guide_auxiliary=cls_info["is_guide_auxiliary"],
                can_grab=cls_info["can_grab"],
                readable=True,
                has_guide=cls_info["has_guide"],
                abs_ranges=abs_ranges,
                abs_init=abs_init,
                trigger_ranges=trigger_ranges,
                key_codes=key_codes,
                abs_codes=abs_codes,
                axis_layout=axis_layout,
            )
            if self._grab_requested and dev.can_grab:
                dev.grabbed = self._apply_grab_to_dev(dev, True)
            return dev
        except Exception as exc:
            safe_log_error(self._logger, "EVDEV_ERROR", f"Failed probing {path}", exc)
            try:
                os.close(fd)
            except OSError:
                pass
            return None

    def _apply_grab_to_dev(self, dev: EvdevDeviceInfo, grab: bool) -> bool:
        if dev.fd < 0 or not dev.can_grab or dev.is_guide_auxiliary:
            return False
        if fcntl is None:
            dev.error = "EVIOCGRAB unavailable (fcntl missing)"
            safe_log_error(self._logger, "EVIOCGRAB_ERROR", f"fcntl missing when grabbing {dev.path}")
            return False
        try:
            fcntl.ioctl(dev.fd, EVIOCGRAB, 1 if grab else 0)
            return bool(grab)
        except OSError as exc:
            dev.error = f"EVIOCGRAB({int(grab)}) failed: {exc.strerror or exc}"
            safe_log_error(
                self._logger,
                "EVIOCGRAB_ERROR",
                f"EVIOCGRAB({int(grab)}) failed on {dev.path} ({dev.name})",
                exc,
            )
            return False

    def set_exclusive_grab(self, grab: bool) -> Tuple[int, int]:
        """Atomically grab (`True`) or release (`False`) ONLY real gamepad evdev nodes (never keyboards/mice/aux)."""
        with self._lock:
            self._grab_requested = bool(grab)
            ok_cnt = 0
            total_cnt = 0
            changed = False
            for dev in self._devices_by_fd.values():
                if not dev.readable or dev.fd < 0 or not dev.can_grab or dev.is_guide_auxiliary:
                    continue
                total_cnt += 1
                res = self._apply_grab_to_dev(dev, bool(grab))
                if res != dev.grabbed:
                    changed = True
                dev.grabbed = res
                if res == bool(grab):
                    ok_cnt += 1
        if changed:
            self._safe_notify_snapshot()
        return ok_cnt, total_cnt

    def clear_all_pressed(self) -> None:
        """Reset all tracked pressed buttons/hats/trigger states across open devices cleanly."""
        with self._lock:
            for dev in self._devices_by_fd.values():
                dev.pressed_controls.clear()
                dev.hat_x = 0
                dev.hat_y = 0
                dev.lt_digital = False
                dev.lt_analog = False
                dev.rt_digital = False
                dev.rt_analog = False
                for k in ("lt", "rt"):
                    dev.axes[k] = 0.0

    def get_active_physical_pressed(self) -> Set[str]:
        """Return currently held logical tokens across readable non-virtual gamepad nodes."""
        with self._lock:
            out: Set[str] = set()
            has_phys = any(
                d.readable and not d.is_steam_virtual and not d.is_guide_auxiliary
                for d in self._devices_by_fd.values()
            )
            for dev in self._devices_by_fd.values():
                if not dev.readable:
                    continue
                if dev.is_steam_virtual and has_phys:
                    # Still allow virtual guide token if currently pressed
                    if "guide" in dev.pressed_controls:
                        out.add("guide")
                    continue
                out |= dev.pressed_controls
            return out

    def has_readable_physical_controller(self) -> bool:
        with self._lock:
            return any(
                d.readable and not d.is_steam_virtual and not d.is_guide_auxiliary
                for d in self._devices_by_fd.values()
            )

    def _scan_devices(self, force: bool = False) -> None:
        if fcntl is None:
            return
        now = time.monotonic()
        if not force and (now - self._last_scan) < 1.5:
            return
        self._last_scan = now

        try:
            event_paths = sorted(glob.glob("/dev/input/event*"), key=lambda p: (len(p), p))
            js_paths = sorted(glob.glob("/dev/input/js*"))

            changed = False
            released_events: List[Tuple[EvdevDeviceInfo, str]] = []
            with self._lock:
                if js_paths != self._js_nodes:
                    self._js_nodes = js_paths
                    changed = True

                open_paths = {d.path for d in self._devices_by_fd.values()}
                new_unreadable: Dict[str, EvdevDeviceInfo] = {}

                # Prune disconnected open paths if file disappeared & release any held inputs
                for fd, dev in list(self._devices_by_fd.items()):
                    if not os.path.exists(dev.path):
                        held = list(dev.pressed_controls)
                        self._close_fd(fd)
                        self._devices_by_fd.pop(fd, None)
                        for ctrl in held:
                            released_events.append((dev, ctrl))
                        changed = True

                for path in event_paths:
                    if path in open_paths:
                        continue
                    probed = self._probe_event_node(path)
                    if probed is None:
                        continue
                    if probed.readable and probed.fd >= 0:
                        self._devices_by_fd[probed.fd] = probed
                        changed = True
                    else:
                        new_unreadable[path] = probed

                if set(new_unreadable.keys()) != set(self._unreadable_devices.keys()):
                    changed = True
                self._unreadable_devices = new_unreadable

            for dev, ctrl in released_events:
                self._safe_emit_event(dev, ctrl, False, 0.0, now)

            if changed:
                self._safe_notify_snapshot()
        except Exception as exc:
            safe_log_error(self._logger, "EVDEV_SCAN_ERROR", "Error scanning /dev/input/event*", exc, include_traceback=True)

    def _record_diag_event(self, dev: EvdevDeviceInfo, label: str, code_hex: str, val_str: str) -> None:
        ts = time.strftime("%H:%M:%S")
        short_node = Path(dev.path).name
        with self._lock:
            self._event_log.appendleft(
                {
                    "time": ts,
                    "node": short_node,
                    "device": dev.name,
                    "control": label,
                    "code": code_hex,
                    "value": val_str,
                }
            )

    def _handle_raw_event(self, dev: EvdevDeviceInfo, ev_type: int, code: int, value: int, now: float) -> None:
        if ev_type == EV_KEY:
            if value == 2:
                # Kernel auto-repeat ignored here (FocusManager runs controlled repeat cleanly)
                return
            if dev.is_guide_auxiliary and code not in GUIDE_KEY_CODES:
                return
            pressed = bool(value != 0)
            ctrl = "guide" if (dev.is_guide_auxiliary and code in GUIDE_KEY_CODES) else (EV_KEY_TO_CONTROL.get(code) or f"key_0x{code:03x}")
            raw_code_label = format_key_code(code)

            # Coordinate digital BTN_TL2/BTN_TR2 with optional analog trigger axes cleanly (zero double-fires)
            if ctrl in ("lt", "rt"):
                layout = dev.ensure_axis_layout()
                if ctrl == "lt":
                    dev.lt_digital = pressed
                    if layout.get("lt_axis") is None:
                        dev.axes["lt"] = 1.0 if pressed else 0.0
                    combined = dev.lt_digital or dev.lt_analog
                else:
                    dev.rt_digital = pressed
                    if layout.get("rt_axis") is None:
                        dev.axes["rt"] = 1.0 if pressed else 0.0
                    combined = dev.rt_digital or dev.rt_analog

                self._record_diag_event(
                    dev,
                    ctrl.upper(),
                    raw_code_label,
                    "PRESSED" if pressed else "RELEASED",
                )
                was = ctrl in dev.pressed_controls
                if combined != was:
                    self._emit_virtual_btn(dev, ctrl, combined, now, val=1.0 if combined else 0.0)
                return

            with self._lock:
                if pressed:
                    dev.pressed_controls.add(ctrl)
                else:
                    dev.pressed_controls.discard(ctrl)
                if ctrl == "guide":
                    if pressed:
                        self._guide_event_count += 1
                    self._last_guide_event = {
                        "time": time.strftime("%H:%M:%S"),
                        "node": Path(dev.path).name,
                        "device": dev.name,
                        "code": raw_code_label,
                        "pressed": pressed,
                    }
            self._record_diag_event(
                dev,
                ctrl.upper(),
                raw_code_label,
                "PRESSED" if pressed else "RELEASED",
            )
            self._safe_emit_event(dev, ctrl, pressed, 1.0 if pressed else 0.0, now)
            return

        if dev.is_guide_auxiliary:
            return

        if ev_type == EV_ABS:
            layout = dev.ensure_axis_layout()
            min_v, max_v = dev.abs_ranges.get(code, (-32768, 32767))
            abs_code_label = format_abs_code(code)

            # Handle D-pad hat axes (ABS_HAT0X=0x10, ABS_HAT0Y=0x11)
            if code == 0x10:
                prev_hx = dev.hat_x
                hx = -1 if value < 0 else (1 if value > 0 else 0)
                if hx == prev_hx:
                    return
                dev.hat_x = hx
                if prev_hx == -1:
                    self._emit_virtual_btn(dev, "left", False, now)
                elif prev_hx == 1:
                    self._emit_virtual_btn(dev, "right", False, now)
                if hx == -1:
                    self._emit_virtual_btn(dev, "left", True, now)
                    self._record_diag_event(dev, "DPAD_LEFT", abs_code_label, "-1")
                elif hx == 1:
                    self._emit_virtual_btn(dev, "right", True, now)
                    self._record_diag_event(dev, "DPAD_RIGHT", abs_code_label, "+1")
                else:
                    self._record_diag_event(dev, "DPAD_X_CENTER", abs_code_label, "0")
                return

            if code == 0x11:
                prev_hy = dev.hat_y
                hy = -1 if value < 0 else (1 if value > 0 else 0)
                if hy == prev_hy:
                    return
                dev.hat_y = hy
                if prev_hy == -1:
                    self._emit_virtual_btn(dev, "up", False, now)
                elif prev_hy == 1:
                    self._emit_virtual_btn(dev, "down", False, now)
                if hy == -1:
                    self._emit_virtual_btn(dev, "up", True, now)
                    self._record_diag_event(dev, "DPAD_UP", abs_code_label, "-1")
                elif hy == 1:
                    self._emit_virtual_btn(dev, "down", True, now)
                    self._record_diag_event(dev, "DPAD_DOWN", abs_code_label, "+1")
                else:
                    self._record_diag_event(dev, "DPAD_Y_CENTER", abs_code_label, "0")
                return

            # Capability-resolved analog triggers (NEVER hard-coded to ABS_Z/ABS_RZ when those are Right Stick!)
            if layout.get("lt_axis") is not None and code == layout["lt_axis"]:
                self._handle_trigger_abs(dev, code, "lt", value, now)
                return

            if layout.get("rt_axis") is not None and code == layout["rt_axis"]:
                self._handle_trigger_abs(dev, code, "rt", value, now)
                return

            # Left stick X/Y -> exact v0.5.8 deadzone/hysteresis (0.46 press / 0.22 release)
            if code == (layout.get("lx") if layout.get("lx") is not None else 0x00):
                norm = normalize_abs_value(value, min_v, max_v, is_trigger=False)
                dev.axes["lx"] = norm
                self._update_stick_dir(dev, "left", "right", norm, abs_code_label, now)
                return

            if code == (layout.get("ly") if layout.get("ly") is not None else 0x01):
                norm = normalize_abs_value(value, min_v, max_v, is_trigger=False)
                dev.axes["ly"] = norm
                self._update_stick_dir(dev, "up", "down", norm, abs_code_label, now)
                return

            # Capability-resolved Right Stick X/Y (ABS_RX/ABS_RY on Xbox/Switch, ABS_Z/ABS_RZ on 8BitDo DInput/HID!)
            if layout.get("rx") is not None and code == layout["rx"]:
                norm = normalize_abs_value(value, min_v, max_v, is_trigger=False)
                dev.axes["rx"] = norm
                self._maybe_log_rstick(dev, "rx", norm, abs_code_label, value)
                return

            if layout.get("ry") is not None and code == layout["ry"]:
                norm = normalize_abs_value(value, min_v, max_v, is_trigger=False)
                dev.axes["ry"] = norm
                self._maybe_log_rstick(dev, "ry", norm, abs_code_label, value)
                return

    def _maybe_log_rstick(self, dev: EvdevDeviceInfo, axis_key: str, norm: float, abs_code_label: str, raw_val: int) -> None:
        prev = float(dev._last_rstick_log.get(axis_key, 0.0))
        crossed_on = abs(prev) < 0.35 and abs(norm) >= 0.35
        crossed_off = abs(prev) >= 0.35 and abs(norm) < 0.20
        big_delta = abs(norm) >= 0.35 and abs(norm - prev) >= 0.40
        if crossed_on or crossed_off or big_delta:
            dev._last_rstick_log[axis_key] = norm
            lbl = "RSTICK_X" if axis_key == "rx" else "RSTICK_Y"
            self._record_diag_event(dev, lbl, abs_code_label, f"{norm:.2f} (raw={raw_val})")

    def _handle_trigger_abs(self, dev: EvdevDeviceInfo, code: int, ctrl: str, value: int, now: float) -> None:
        raw_min, raw_max = dev.abs_ranges.get(code, (0, 255))
        cal_range = dev.trigger_ranges.get(code)
        if cal_range is None:
            cal_range = calibrate_trigger_range(raw_min, raw_max, dev.abs_init.get(code, 0))
            dev.trigger_ranges[code] = cal_range
        # If calibrated as (0, max_v) but device actually swings clearly negative (true [-32768..32767] trigger),
        # lock permanently to the full signed range for this device.
        if cal_range[0] == 0 and raw_min < -4096 and value < int(raw_min * 0.35):
            cal_range = (raw_min, raw_max)
            dev.trigger_ranges[code] = cal_range

        norm = normalize_abs_value(value, cal_range[0], cal_range[1], is_trigger=True)
        dev.axes[ctrl] = norm
        was_analog = dev.lt_analog if ctrl == "lt" else dev.rt_analog
        if was_analog:
            is_analog = norm >= TRIGGER_RELEASE_THRESHOLD
        else:
            is_analog = norm >= TRIGGER_PRESS_THRESHOLD

        if ctrl == "lt":
            dev.lt_analog = is_analog
            combined = dev.lt_analog or dev.lt_digital
        else:
            dev.rt_analog = is_analog
            combined = dev.rt_analog or dev.rt_digital

        was_combined = ctrl in dev.pressed_controls
        if combined != was_combined:
            self._emit_virtual_btn(dev, ctrl, combined, now, val=norm)
        if is_analog != was_analog:
            self._record_diag_event(
                dev,
                ctrl.upper(),
                format_abs_code(code),
                f"{norm:.2f} (raw={value}, cal={cal_range[0]}..{cal_range[1]})",
            )

    def _update_stick_dir(
        self,
        dev: EvdevDeviceInfo,
        neg_ctrl: str,
        pos_ctrl: str,
        norm: float,
        abs_label: str,
        now: float,
    ) -> None:
        neg_was = neg_ctrl in dev.pressed_controls
        pos_was = pos_ctrl in dev.pressed_controls
        neg_now = norm <= (-ANALOG_RELEASE_THRESHOLD if neg_was else -ANALOG_PRESS_THRESHOLD)
        pos_now = norm >= (ANALOG_RELEASE_THRESHOLD if pos_was else ANALOG_PRESS_THRESHOLD)

        if neg_now != neg_was:
            self._emit_virtual_btn(dev, neg_ctrl, neg_now, now, val=abs(norm))
            if neg_now:
                self._record_diag_event(dev, f"LSTICK_{neg_ctrl.upper()}", abs_label, f"{norm:.2f}")
        if pos_now != pos_was:
            self._emit_virtual_btn(dev, pos_ctrl, pos_now, now, val=abs(norm))
            if pos_now:
                self._record_diag_event(dev, f"LSTICK_{pos_ctrl.upper()}", abs_label, f"{norm:.2f}")

    def _emit_virtual_btn(self, dev: EvdevDeviceInfo, ctrl: str, pressed: bool, now: float, val: float = 1.0) -> None:
        with self._lock:
            if pressed:
                dev.pressed_controls.add(ctrl)
            else:
                dev.pressed_controls.discard(ctrl)
        self._safe_emit_event(dev, ctrl, pressed, val if pressed else 0.0, now)

    def _run_loop(self) -> None:
        ev_size = INPUT_EVENT_STRUCT.size
        while not self._stop.is_set():
            try:
                self._scan_devices(force=False)
                with self._lock:
                    fds = [fd for fd in self._devices_by_fd.keys() if fd >= 0]

                if not fds:
                    time.sleep(0.25)
                    continue

                try:
                    readable, _, _ = select.select(fds, [], [], 0.05)
                except (OSError, ValueError) as exc:
                    if not isinstance(exc, OSError) or exc.errno not in (errno.EBADF, errno.EINTR):
                        safe_log_error(self._logger, "EVDEV_SELECT_ERROR", "select() failed on controller fds", exc)
                    time.sleep(0.1)
                    self._scan_devices(force=True)
                    continue

                now = time.monotonic()
                any_activity = False
                for fd in readable:
                    with self._lock:
                        dev = self._devices_by_fd.get(fd)
                    if dev is None:
                        continue
                    while True:
                        try:
                            chunk = os.read(fd, ev_size)
                        except BlockingIOError:
                            break
                        except OSError as exc:
                            with self._lock:
                                held = list(dev.pressed_controls)
                                dev.pressed_controls.clear()
                                self._devices_by_fd.pop(fd, None)
                            self._close_fd(fd)
                            if exc.errno not in (errno.ENODEV, errno.EIO, errno.EBADF):
                                safe_log_error(
                                    self._logger,
                                    "EVDEV_READ_ERROR",
                                    f"Error reading {dev.path} ({dev.name})",
                                    exc,
                                )
                            for ctrl in held:
                                self._safe_emit_event(dev, ctrl, False, 0.0, now)
                            any_activity = True
                            break
                        if not chunk or len(chunk) < ev_size:
                            break
                        try:
                            _sec, _usec, ev_type, code, value = INPUT_EVENT_STRUCT.unpack(chunk)
                            if ev_type in (EV_KEY, EV_ABS):
                                self._handle_raw_event(dev, ev_type, code, value, now)
                                any_activity = True
                        except Exception as exc:
                            safe_log_error(
                                self._logger,
                                "EVDEV_EVENT_ERROR",
                                f"Failed handling raw event on {dev.path}",
                                exc,
                                include_traceback=True,
                            )

                if any_activity:
                    self._safe_notify_snapshot()
            except Exception as exc:
                now_err = time.monotonic()
                if (now_err - self._last_loop_err_ts) >= 3.0:
                    self._last_loop_err_ts = now_err
                    safe_log_error(
                        self._logger,
                        "EVDEV_LOOP_ERROR",
                        "Unexpected exception in evdev watcher loop (continuing)",
                        exc,
                        include_traceback=True,
                    )
                time.sleep(0.2)

    def get_diagnostics_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            all_devs = list(self._devices_by_fd.values()) + list(self._unreadable_devices.values())
            all_devs.sort(key=lambda d: (d.is_steam_virtual, d.path))

            steam_v_devs = [d for d in all_devs if d.is_steam_virtual]
            physical_devs = [d for d in all_devs if not d.is_steam_virtual]
            active_nodes = [d.path for d in all_devs if d.readable]
            perm_errors = [f"{d.path}: {d.error}" for d in all_devs if d.error]

            # Aggregate live pressed controls & primary stick axes across readable pads
            all_pressed: Set[str] = set()
            axes = {"lx": 0.0, "ly": 0.0, "rx": 0.0, "ry": 0.0, "lt": 0.0, "rt": 0.0}
            for d in all_devs:
                all_pressed |= d.pressed_controls
                if d.readable and (not d.is_steam_virtual or not physical_devs):
                    for k, v in d.axes.items():
                        if abs(v) > abs(axes.get(k, 0.0)):
                            axes[k] = v

            return {
                "devices": [d.to_public_dict() for d in all_devs],
                "readableCount": sum(1 for d in all_devs if d.readable),
                "totalCount": len(all_devs),
                "physicalCount": len(physical_devs),
                "steamVirtualPresent": len(steam_v_devs) > 0,
                "steamVirtualSummary": (
                    ", ".join(f"{d.name} ({Path(d.path).name})" for d in steam_v_devs)
                    if steam_v_devs
                    else "Not detected"
                ),
                "activeNodesSummary": ", ".join(active_nodes) if active_nodes else "None (check /dev/input/event* permissions or connect controller)",
                "jsNodes": list(self._js_nodes),
                "grabActive": any(d.grabbed for d in all_devs),
                "permissionErrors": perm_errors,
                "pressedButtons": sorted(all_pressed),
                "axes": {k: round(v, 2) for k, v in axes.items()},
                "events": list(self._event_log),
                "guideEventReceived": self._guide_event_count > 0,
                "guideEventCount": self._guide_event_count,
                "guideEventDetail": (
                    f"YES ({self._guide_event_count}x · last {self._last_guide_event.get('time', '')} via "
                    f"{self._last_guide_event.get('device', '')} {self._last_guide_event.get('node', '')} "
                    f"[{self._last_guide_event.get('code', '')}])"
                    if self._guide_event_count > 0
                    else "NO — no BTN_MODE / Consumer Home event seen yet on attached nodes"
                ),
            }
