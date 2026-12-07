"""Real Linux Desktop Environment hardware & OS service controllers for BuildSlateOS.

Uses pure Python stdlib + native Linux CLI/sysfs interfaces (no mock data, no shell=True):
- Audio: PipeWire / WirePlumber (`wpctl`), with PulseAudio (`pactl`) fallback
- Display Brightness: `/sys/class/backlight/*` and `brightnessctl`
- Wi-Fi & Networking: NetworkManager (`nmcli`)
- Bluetooth: BlueZ (`bluetoothctl`)
- Battery: `/sys/class/power_supply/BAT*`
- Power & Session Management: systemd `systemctl` / `loginctl`

Every system call is wrapped in try/except with structured logging to phase1.log.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..paths import safe_log_error

# Session exit codes coordinated with session_supervisor.py
EXIT_LOGOUT = 0
EXIT_RESTART_SHELL = 41
EXIT_REBOOT = 43
EXIT_POWEROFF = 44
EXIT_UPDATING = 45

_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
_SAFE_SINK_ID_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,128}$")


def _run_sys_cmd(
    cmd: Sequence[str],
    *,
    timeout: float = 6.0,
    logger: Optional[Any] = None,
    log_label: str = "SYS_CMD",
    redact_args: bool = False,
) -> Tuple[int, str, str]:
    """Run a system binary safely without shell=True; never raises."""
    try:
        proc = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        desc = cmd[0] if redact_args and cmd else " ".join(str(x) for x in cmd)
        safe_log_error(logger, log_label, f"Command timed out after {timeout}s: {desc}")
        return 124, "", f"Timed out after {timeout}s"
    except Exception as exc:
        desc = cmd[0] if redact_args and cmd else " ".join(str(x) for x in cmd)
        safe_log_error(logger, log_label, f"Command failed: {desc}", exc)
        return 1, "", str(exc)


# ---------------- Audio (PipeWire / WirePlumber wpctl + pactl fallback) ----------------


def parse_wpctl_volume(output: str) -> Tuple[int, bool]:
    """Parse `wpctl get-volume @DEFAULT_AUDIO_SINK@` output like 'Volume: 0.75 [MUTED]'."""
    m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", output or "")
    vol = int(round(float(m.group(1)) * 100.0)) if m else 70
    vol = max(0, min(100, vol))
    muted = "[MUTED]" in (output or "").upper()
    return vol, muted


def parse_wpctl_sinks(status_output: str) -> List[Dict[str, Any]]:
    """Parse Audio -> Sinks entries from `wpctl status`."""
    sinks: List[Dict[str, Any]] = []
    in_audio = False
    in_sinks = False
    for raw_line in (status_output or "").splitlines():
        clean = raw_line.replace("│", " ").replace("├", " ").replace("└", " ").replace("─", " ")
        stripped = clean.strip()
        if stripped == "Audio":
            in_audio = True
            in_sinks = False
            continue
        if stripped in ("Video", "Settings", "Clients"):
            in_audio = False
            in_sinks = False
            continue
        if not in_audio:
            continue
        if stripped.startswith("Sinks:"):
            in_sinks = True
            continue
        if stripped.endswith(":") and not re.match(r"^\*?\s*\d+\.", stripped):
            in_sinks = False
            continue
        if in_sinks and stripped:
            m = re.match(r"^(\*)?\s*(\d+)\.\s+(.+?)(?:\s+\[vol:[^\]]*\])?$", stripped)
            if m:
                is_default = bool(m.group(1))
                sink_id = m.group(2)
                name = m.group(3).strip()
                sinks.append({"id": sink_id, "name": name, "active": is_default, "backend": "wpctl"})
    return sinks


def get_audio_state(logger: Optional[Any] = None) -> Dict[str, Any]:
    """Read live Linux default audio sink volume, mute state, and available output sinks."""
    if shutil.which("wpctl"):
        rc, out, _ = _run_sys_cmd(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        if rc == 0 and out.strip():
            vol, muted = parse_wpctl_volume(out)
            rc_st, out_st, _ = _run_sys_cmd(["wpctl", "status"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
            sinks = parse_wpctl_sinks(out_st) if rc_st == 0 else []
            active_name = next((s["name"] for s in sinks if s.get("active")), "Default Output")
            return {
                "available": True,
                "backend": "wpctl",
                "volume": vol,
                "muted": muted,
                "activeSinkName": active_name,
                "sinks": sinks,
            }

    if shutil.which("pactl"):
        rc_v, out_v, _ = _run_sys_cmd(["pactl", "get-sink-volume", "@DEFAULT_SINK@"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        rc_m, out_m, _ = _run_sys_cmd(["pactl", "get-sink-mute", "@DEFAULT_SINK@"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        if rc_v == 0:
            m = re.search(r"(\d+)%", out_v)
            vol = max(0, min(100, int(m.group(1)))) if m else 70
            muted = rc_m == 0 and "yes" in out_m.lower()
            sinks: List[Dict[str, Any]] = []
            rc_def, out_def, _ = _run_sys_cmd(["pactl", "get-default-sink"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
            def_name = out_def.strip() if rc_def == 0 else ""
            rc_ls, out_ls, _ = _run_sys_cmd(["pactl", "list", "short", "sinks"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
            if rc_ls == 0:
                for line in out_ls.splitlines():
                    cols = line.split("\t")
                    if len(cols) >= 2:
                        sinks.append(
                            {
                                "id": cols[1].strip(),
                                "name": cols[1].strip().replace("_", " "),
                                "active": cols[1].strip() == def_name,
                                "backend": "pactl",
                            }
                        )
            active_name = next((s["name"] for s in sinks if s.get("active")), def_name or "Default Output")
            return {
                "available": True,
                "backend": "pactl",
                "volume": vol,
                "muted": muted,
                "activeSinkName": active_name,
                "sinks": sinks,
            }

    return {"available": False, "backend": "none", "volume": 75, "muted": False, "activeSinkName": "Unavailable", "sinks": []}


def set_system_volume(percent: int, logger: Optional[Any] = None) -> Tuple[bool, int]:
    pct = max(0, min(100, int(percent)))
    if shutil.which("wpctl"):
        rc, _, _ = _run_sys_cmd(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct}%"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        return rc == 0, pct
    if shutil.which("pactl"):
        rc, _, _ = _run_sys_cmd(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        return rc == 0, pct
    return False, pct


def set_system_mute(muted: bool, logger: Optional[Any] = None) -> bool:
    if shutil.which("wpctl"):
        rc, _, _ = _run_sys_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if muted else "0"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        return rc == 0
    if shutil.which("pactl"):
        rc, _, _ = _run_sys_cmd(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1" if muted else "0"], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        return rc == 0
    return False


def set_default_audio_sink(sink_id: str, logger: Optional[Any] = None) -> bool:
    sid = str(sink_id or "").strip()
    if not sid or not _SAFE_SINK_ID_RE.fullmatch(sid):
        return False
    if shutil.which("wpctl") and sid.isdigit():
        rc, _, _ = _run_sys_cmd(["wpctl", "set-default", sid], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        return rc == 0
    if shutil.which("pactl"):
        rc, _, _ = _run_sys_cmd(["pactl", "set-default-sink", sid], timeout=3.0, logger=logger, log_label="AUDIO_ERR")
        return rc == 0
    return False


# ---------------- Display Brightness (/sys/class/backlight & brightnessctl) ----------------


def get_brightness_state(
    backlight_root: Path = Path("/sys/class/backlight"),
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    try:
        if backlight_root.is_dir():
            for dev in sorted(backlight_root.iterdir()):
                cur_f = dev / "brightness"
                max_f = dev / "max_brightness"
                if cur_f.is_file() and max_f.is_file():
                    cur_val = int(cur_f.read_text(encoding="utf-8").strip())
                    max_val = max(1, int(max_f.read_text(encoding="utf-8").strip()))
                    pct = max(1, min(100, int(round((cur_val / float(max_val)) * 100.0))))
                    return {"available": True, "percent": pct, "device": dev.name}
    except Exception as exc:
        safe_log_error(logger, "BRIGHTNESS_ERR", "Failed reading backlight sysfs", exc)
    return {"available": False, "percent": 100, "device": ""}


def set_system_brightness(percent: int, logger: Optional[Any] = None) -> Tuple[bool, int]:
    pct = max(5, min(100, int(percent)))
    if shutil.which("brightnessctl"):
        rc, _, _ = _run_sys_cmd(["brightnessctl", "set", f"{pct}%"], timeout=3.0, logger=logger, log_label="BRIGHTNESS_ERR")
        return rc == 0, pct
    # Direct sysfs fallback if user has udev backlight write permissions
    try:
        root = Path("/sys/class/backlight")
        if root.is_dir():
            for dev in sorted(root.iterdir()):
                cur_f = dev / "brightness"
                max_f = dev / "max_brightness"
                if cur_f.is_file() and max_f.is_file():
                    max_val = max(1, int(max_f.read_text(encoding="utf-8").strip()))
                    target = max(1, int(round((pct / 100.0) * max_val)))
                    cur_f.write_text(f"{target}\n", encoding="utf-8")
                    return True, pct
    except Exception as exc:
        safe_log_error(logger, "BRIGHTNESS_ERR", "Failed setting brightness via sysfs", exc)
    return False, pct


# ---------------- Battery (/sys/class/power_supply) ----------------


def get_battery_state(
    power_root: Path = Path("/sys/class/power_supply"),
    logger: Optional[Any] = None,
) -> Dict[str, Any]:
    try:
        if power_root.is_dir():
            for dev in sorted(power_root.iterdir()):
                type_f = dev / "type"
                cap_f = dev / "capacity"
                if not cap_f.is_file():
                    continue
                if type_f.is_file() and type_f.read_text(encoding="utf-8", errors="replace").strip().lower() != "battery":
                    continue
                pct = max(0, min(100, int(cap_f.read_text(encoding="utf-8").strip())))
                status_f = dev / "status"
                status = status_f.read_text(encoding="utf-8", errors="replace").strip() if status_f.is_file() else "Unknown"
                return {
                    "present": True,
                    "percent": pct,
                    "status": status,
                    "charging": status.lower() in ("charging", "full"),
                    "device": dev.name,
                }
    except Exception as exc:
        safe_log_error(logger, "BATTERY_ERR", "Failed reading power_supply sysfs", exc)
    return {"present": False, "percent": 100, "status": "AC", "charging": False, "device": ""}


# ---------------- Network & Wi-Fi (NetworkManager nmcli) ----------------


def _split_nmcli_terse_line(line: str) -> List[str]:
    """Split nmcli -t colon-delimited output honoring \\: escapes."""
    parts: List[str] = []
    cur: List[str] = []
    escaped = False
    for ch in line:
        if escaped:
            cur.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def parse_nmcli_wifi_list(output: str) -> List[Dict[str, Any]]:
    """Parse `nmcli -t -f ACTIVE,SSID,SIGNAL,SECURITY dev wifi list` output."""
    by_ssid: Dict[str, Dict[str, Any]] = {}
    for raw in (output or "").splitlines():
        if not raw.strip():
            continue
        cols = _split_nmcli_terse_line(raw)
        if len(cols) < 4:
            continue
        active = cols[0].strip().lower() == "yes"
        ssid = cols[1].strip()
        if not ssid:
            continue
        try:
            signal = max(0, min(100, int(cols[2].strip() or "0")))
        except ValueError:
            signal = 0
        sec = cols[3].strip()
        secured = bool(sec and sec != "--")
        existing = by_ssid.get(ssid)
        if existing is None or active or signal > int(existing["signal"]):
            by_ssid[ssid] = {
                "ssid": ssid,
                "signal": signal,
                "security": sec if secured else "Open",
                "secured": secured,
                "active": active,
            }
    items = list(by_ssid.values())
    items.sort(key=lambda x: (not x["active"], -int(x["signal"]), x["ssid"].lower()))
    return items[:24]


def get_network_state(logger: Optional[Any] = None) -> Dict[str, Any]:
    if not shutil.which("nmcli"):
        return {
            "available": False,
            "connected": False,
            "connectionType": "unknown",
            "wifiEnabled": False,
            "activeName": "",
            "summary": "NetworkManager (nmcli) not installed",
        }

    rc_r, out_r, _ = _run_sys_cmd(["nmcli", "radio", "wifi"], timeout=3.0, logger=logger, log_label="NET_ERR")
    wifi_enabled = rc_r == 0 and out_r.strip().lower() == "enabled"

    rc_d, out_d, _ = _run_sys_cmd(["nmcli", "-t", "-f", "TYPE,STATE,CONNECTION", "dev"], timeout=4.0, logger=logger, log_label="NET_ERR")
    conn_type = "offline"
    active_name = ""
    if rc_d == 0:
        for raw in out_d.splitlines():
            cols = _split_nmcli_terse_line(raw)
            if len(cols) >= 3 and cols[1].strip().lower() == "connected":
                dtype = cols[0].strip().lower()
                cname = cols[2].strip()
                if dtype in ("ethernet", "wifi"):
                    conn_type = dtype
                    active_name = cname
                    if dtype == "ethernet":
                        break

    connected = conn_type in ("ethernet", "wifi")
    if conn_type == "ethernet":
        summary = f"Ethernet · {active_name or 'Connected'}"
    elif conn_type == "wifi":
        summary = f"Wi-Fi · {active_name or 'Connected'}"
    else:
        summary = "Offline (Wi-Fi On)" if wifi_enabled else "Offline (Wi-Fi Off)"

    return {
        "available": True,
        "connected": connected,
        "connectionType": conn_type,
        "wifiEnabled": wifi_enabled,
        "activeName": active_name,
        "summary": summary,
    }


def set_wifi_enabled(enabled: bool, logger: Optional[Any] = None) -> Tuple[bool, str]:
    if not shutil.which("nmcli"):
        return False, "NetworkManager (nmcli) not installed"
    state = "on" if enabled else "off"
    rc, _, err = _run_sys_cmd(["nmcli", "radio", "wifi", state], timeout=6.0, logger=logger, log_label="NET_ERR")
    if rc == 0:
        return True, f"Wi-Fi turned {state}"
    return False, err.strip() or f"Failed turning Wi-Fi {state}"


def scan_wifi_networks(rescan: bool = True, logger: Optional[Any] = None) -> List[Dict[str, Any]]:
    if not shutil.which("nmcli"):
        return []
    cmd = ["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list"]
    if rescan:
        cmd.extend(["--rescan", "yes"])
    rc, out, _ = _run_sys_cmd(cmd, timeout=12.0, logger=logger, log_label="NET_ERR")
    if rc != 0:
        return []
    return parse_nmcli_wifi_list(out)


def connect_wifi_network(ssid: str, password: str = "", logger: Optional[Any] = None) -> Tuple[bool, str]:
    clean_ssid = str(ssid or "").strip()
    if not clean_ssid or len(clean_ssid) > 128 or "\n" in clean_ssid or "\r" in clean_ssid:
        return False, "Invalid Wi-Fi network name"
    if not shutil.which("nmcli"):
        return False, "NetworkManager (nmcli) not installed"
    cmd = ["nmcli", "dev", "wifi", "connect", clean_ssid]
    if password:
        cmd.extend(["password", str(password)])
    # redact_args=True ensures Wi-Fi passwords are NEVER logged to phase1.log!
    rc, out, err = _run_sys_cmd(cmd, timeout=22.0, logger=logger, log_label="NET_ERR", redact_args=True)
    if rc == 0:
        if logger is not None:
            try:
                logger.log("NETWORK", f"Connected to Wi-Fi network '{clean_ssid}'")
            except Exception:
                pass
        return True, f"Connected to {clean_ssid}"
    msg = (err or out).strip() or "Could not connect to Wi-Fi network"
    return False, msg


# ---------------- Bluetooth (BlueZ bluetoothctl) ----------------


def parse_bluetoothctl_devices(devices_out: str, connected_out: str = "") -> List[Dict[str, Any]]:
    """Parse `bluetoothctl devices Paired` and `bluetoothctl devices Connected`."""
    connected_macs = set()
    for line in (connected_out or "").splitlines():
        m = re.match(r"^Device\s+([0-9A-Fa-f:]{17})\s+(.+)$", line.strip())
        if m:
            connected_macs.add(m.group(1).upper())

    out: List[Dict[str, Any]] = []
    seen = set()
    for line in (devices_out or "").splitlines():
        m = re.match(r"^Device\s+([0-9A-Fa-f:]{17})\s+(.+)$", line.strip())
        if not m:
            continue
        mac = m.group(1).upper()
        if mac in seen:
            continue
        seen.add(mac)
        name = m.group(2).strip()
        out.append({"mac": mac, "name": name, "connected": mac in connected_macs})
    out.sort(key=lambda d: (not d["connected"], d["name"].lower()))
    return out


def get_bluetooth_state(logger: Optional[Any] = None) -> Dict[str, Any]:
    if not shutil.which("bluetoothctl"):
        return {"available": False, "powered": False, "devices": [], "summary": "Bluetooth (bluetoothctl) not installed"}

    rc_s, out_s, _ = _run_sys_cmd(["bluetoothctl", "show"], timeout=4.0, logger=logger, log_label="BT_ERR")
    if rc_s != 0 or "No default controller" in out_s:
        return {"available": False, "powered": False, "devices": [], "summary": "No Bluetooth adapter detected"}

    powered = "Powered: yes" in out_s
    rc_p, out_p, _ = _run_sys_cmd(["bluetoothctl", "devices", "Paired"], timeout=4.0, logger=logger, log_label="BT_ERR")
    if rc_p != 0:
        rc_p, out_p, _ = _run_sys_cmd(["bluetoothctl", "paired-devices"], timeout=4.0, logger=logger, log_label="BT_ERR")
    rc_c, out_c, _ = _run_sys_cmd(["bluetoothctl", "devices", "Connected"], timeout=4.0, logger=logger, log_label="BT_ERR")
    devices = parse_bluetoothctl_devices(out_p if rc_p == 0 else "", out_c if rc_c == 0 else "")
    conn_count = sum(1 for d in devices if d["connected"])
    if not powered:
        summary = "Bluetooth Off"
    elif conn_count > 0:
        summary = f"Bluetooth On · {conn_count} connected"
    else:
        summary = f"Bluetooth On · {len(devices)} paired"
    return {"available": True, "powered": powered, "devices": devices, "summary": summary}


def set_bluetooth_enabled(enabled: bool, logger: Optional[Any] = None) -> Tuple[bool, str]:
    if not shutil.which("bluetoothctl"):
        return False, "Bluetooth (bluetoothctl) not installed"
    arg = "on" if enabled else "off"
    rc, _, err = _run_sys_cmd(["bluetoothctl", "power", arg], timeout=6.0, logger=logger, log_label="BT_ERR")
    if rc == 0:
        return True, f"Bluetooth turned {arg}"
    return False, err.strip() or f"Failed turning Bluetooth {arg}"


def set_bluetooth_device_connection(mac: str, connect: bool, logger: Optional[Any] = None) -> Tuple[bool, str]:
    clean_mac = str(mac or "").strip().upper()
    if not _MAC_RE.fullmatch(clean_mac):
        return False, "Invalid Bluetooth address"
    if not shutil.which("bluetoothctl"):
        return False, "Bluetooth (bluetoothctl) not installed"
    verb = "connect" if connect else "disconnect"
    rc, out, err = _run_sys_cmd(["bluetoothctl", verb, clean_mac], timeout=14.0, logger=logger, log_label="BT_ERR")
    if rc == 0:
        return True, f"Bluetooth device {'connected' if connect else 'disconnected'}"
    return False, (err or out).strip() or f"Bluetooth {verb} failed"


# ---------------- System Power Actions (Requires UI Confirmation Before Calling!) ----------------


def execute_system_power_action(action: str, logger: Optional[Any] = None) -> Tuple[bool, str]:
    """Execute a confirmed Linux system power action (suspend, reboot, poweroff)."""
    act = str(action or "").strip().lower()
    if act not in ("suspend", "reboot", "poweroff"):
        return False, f"Unsupported power action: {action!r}"

    if sys.platform != "linux":
        return False, f"System power action '{act}' is only supported on Linux"

    systemctl = shutil.which("systemctl")
    if not systemctl:
        return False, "systemctl not found on this system"

    if logger is not None:
        try:
            logger.log("POWER", f"Executing confirmed system power action: systemctl {act}")
        except Exception:
            pass

    rc, out, err = _run_sys_cmd([systemctl, act], timeout=10.0, logger=logger, log_label="POWER_ERR")
    if rc == 0:
        return True, f"System {act} initiated"
    return False, (err or out).strip() or f"systemctl {act} failed (exit {rc})"
