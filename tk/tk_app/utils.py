import glob
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import serial
    from serial.tools import list_ports as serial_list_ports
except Exception:
    serial = None
    serial_list_ports = None


ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
WEMOS_DIR = ROOT / "firmwares" / "wemos"
TEENSY_DIR = ROOT / "firmwares" / "teensy"
EMBEDDED_ESPTOOL = "__embedded_esptool__"


def serial_ports():
    seen = set()
    ports = []

    def add_port(value):
        p = str(value or "").strip()
        if p and p not in seen:
            seen.add(p)
            ports.append(p)

    patterns = []
    if sys.platform == "darwin":
        patterns = ["/dev/cu.*"]
    elif sys.platform.startswith("linux"):
        patterns = ["/dev/ttyUSB*", "/dev/ttyACM*", "/dev/ttyAMA*", "/dev/serial/by-id/*"]
    else:
        patterns = ["/dev/ttyUSB*", "/dev/ttyACM*", "/dev/cu.*"]

    for pattern in patterns:
        for entry in sorted(glob.glob(pattern)):
            add_port(entry)

    ignore = ("Bluetooth-Incoming-Port", "debug-console", "AirPods")
    filtered = [p for p in sorted(ports) if not any(x in p for x in ignore)]
    if sys.platform.startswith("linux"):
        filtered = [p for p in filtered if not ("/ttyS" in p and not os.access(p, os.R_OK | os.W_OK))]
    return filtered


def collect_serial_port_details():
    details = []
    if serial_list_ports is not None:
        try:
            for p in serial_list_ports.comports():
                details.append(
                    {
                        "device": getattr(p, "device", "") or "",
                        "serial": getattr(p, "serial_number", "") or "",
                        "vid": getattr(p, "vid", None),
                        "pid": getattr(p, "pid", None),
                        "description": getattr(p, "description", "") or "",
                        "manufacturer": getattr(p, "manufacturer", "") or "",
                    }
                )
        except Exception:
            pass
    if not details:
        for dev in serial_ports():
            details.append(
                {
                    "device": dev,
                    "serial": "",
                    "vid": None,
                    "pid": None,
                    "description": dev,
                    "manufacturer": "",
                }
            )
    return details


def lsusb_lines():
    if shutil.which("lsusb") is None:
        return []
    try:
        cp = subprocess.run(["lsusb"], capture_output=True, text=True, check=True)
        return [line.rstrip() for line in cp.stdout.splitlines() if line.strip()]
    except Exception:
        return []


def hidraw_devices():
    return sorted(glob.glob("/dev/hidraw*"))


def joystick_devices():
    seen = set()
    devices = []
    for pattern in ("/dev/input/by-id/*-joystick", "/dev/input/js*"):
        for entry in sorted(glob.glob(pattern)):
            if entry not in seen:
                seen.add(entry)
                devices.append(entry)
    return devices


def command_exists(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _bundled_tool_path(name: str):
    path = ROOT / "vendor-tools" / name
    if path.exists():
        return str(path)
    return None


def preferred_esptool_cmd():
    if importlib.util.find_spec("esptool") is not None:
        return EMBEDDED_ESPTOOL
    if command_exists("esptool.py"):
        return "esptool.py"
    if command_exists("esptool"):
        return "esptool"
    candidates = [
        str(Path.home() / ".local/bin/esptool"),
        str(Path.home() / ".local/bin/esptool.py"),
        "/opt/homebrew/bin/esptool",
        "/usr/local/bin/esptool",
        "/usr/bin/esptool",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None


def preferred_teensy_cli():
    bundled = _bundled_tool_path("teensy_loader_cli")
    if bundled:
        return bundled
    if command_exists("teensy_loader_cli"):
        return "teensy_loader_cli"
    for c in ("/opt/homebrew/bin/teensy_loader_cli", "/usr/local/bin/teensy_loader_cli", "/usr/bin/teensy_loader_cli"):
        if os.path.exists(c):
            return c
    return None


def firmware_names(directory: Path, pattern: str):
    if not directory.exists():
        return []
    return sorted(p.name for p in directory.glob(pattern))


def run_cmd(cmd):
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, check=False)
        output = ((cp.stdout or "") + (cp.stderr or "")).strip()
        return cp.returncode, output
    except Exception as e:
        return -1, str(e)


def run_esptool(args):
    try:
        import esptool
    except Exception as e:
        return 1, f"embedded esptool import error: {e}"
    try:
        from io import StringIO
        import contextlib

        buf = StringIO()
        rc = 0
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            try:
                esptool.main(args)
            except SystemExit as se:
                rc = int(se.code) if isinstance(se.code, int) else 0
        return rc, buf.getvalue().strip()
    except Exception as e:
        return 1, str(e)


def collect_usb_devices_by_tokens(tokens=None):
    found = []
    if sys.platform.startswith("linux"):
        lines = lsusb_lines()
        for line in lines:
            parts = line.split()
            vid = ""
            pid = ""
            if "ID" in parts:
                idx = parts.index("ID")
                if idx + 1 < len(parts) and ":" in parts[idx + 1]:
                    vid, pid = parts[idx + 1].split(":", 1)
            haystack = line.lower()
            if tokens and not any(token in haystack for token in tokens):
                continue
            found.append(
                {
                    "name": line.strip(),
                    "vendor": f"0x{vid.lower()}" if vid else "Unknown",
                    "product": f"0x{pid.lower()}" if pid else "Unknown",
                    "serial": "Unknown",
                    "manufacturer": "Unknown",
                    "path": line.strip(),
                }
            )
    return found


def usb_id_to_int(value, default=0):
    text = str(value or "").strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    try:
        return int(text, 16)
    except Exception:
        return default


def serial_norm(value):
    return "".join(ch.lower() for ch in str(value or "") if ch.isalnum())


def looks_like_pico_usb_device(dev):
    name = (dev.get("name", "") or "").lower()
    manufacturer = (dev.get("manufacturer", "") or "").lower()
    path = (dev.get("path", "") or "").lower()
    vendor = f"0x{usb_id_to_int(dev.get('vendor', ''), 0):04x}"
    product = f"0x{usb_id_to_int(dev.get('product', ''), 0):04x}"
    haystack = f"{name} {manufacturer} {path}"
    if any(token in haystack for token in ("pico", "rp2040", "raspberry pi")):
        return True
    if vendor == "0x2e8a":
        return True
    if vendor == "0x1209" and product == "0xeaeb":
        return True
    if vendor == "0x239a" and product:
        return True
    return False


def looks_like_wemos_usb_device(dev):
    if looks_like_pico_usb_device(dev):
        return False
    name = (dev.get("name", "") or "").lower()
    manufacturer = (dev.get("manufacturer", "") or "").lower()
    path = (dev.get("path", "") or "").lower()
    vendor = f"0x{usb_id_to_int(dev.get('vendor', ''), 0):04x}"
    product = f"0x{usb_id_to_int(dev.get('product', ''), 0):04x}"
    haystack = f"{name} {manufacturer} {path}"
    if vendor in ("0x1a86", "0x10c4", "0x0403", "0x303a"):
        return True
    if vendor == "0x6790" and product:
        return True
    if any(
        token in haystack
        for token in ("wemos", "d1 mini", "esp8266", "esp32", "ch340", "wch", "cp210", "silicon labs", "usb serial")
    ):
        return True
    return False


def collect_wemos_usb_devices():
    devices = collect_usb_devices_by_tokens(
        ["wch", "silicon labs", "cp210", "ch340", "esp", "usb serial", "0x1a86", "0x10c4", "0x0403"]
    )
    return [dev for dev in devices if looks_like_wemos_usb_device(dev)]


def collect_pico_usb_devices():
    devices = collect_usb_devices_by_tokens(
        ["pico", "rp2040", "raspberry pi", "pinscape", "0x2e8a", "0x1209", "usb serial", "usbmodem"]
    )
    return [dev for dev in devices if looks_like_pico_usb_device(dev)]


def looks_like_teensy_usb_device(dev):
    name = (dev.get("name", "") or "").lower()
    manufacturer = (dev.get("manufacturer", "") or "").lower()
    path = (dev.get("path", "") or "").lower()
    vendor = f"0x{usb_id_to_int(dev.get('vendor', ''), 0):04x}"
    haystack = f"{name} {manufacturer} {path}"
    if vendor == "0x16c0":
        return True
    if any(token in haystack for token in ("teensy", "pjrc", "halfkay", "van ooijen", "seremu", "rawhid")):
        return True
    return False


def collect_teensy_usb_devices():
    devices = collect_usb_devices_by_tokens(["16c0", "teensy", "pjrc", "halfkay", "van ooijen"])
    return [dev for dev in devices if looks_like_teensy_usb_device(dev)]


def looks_like_teensy_serial_detail(detail):
    if not isinstance(detail, dict):
        return False
    vid = detail.get("vid", None)
    if vid is not None:
        with_vid = f"0x{int(vid) & 0xFFFF:04x}"
        if with_vid == "0x16c0":
            return True
    device = (detail.get("device", "") or "").lower()
    desc = (detail.get("description", "") or "").lower()
    manufacturer = (detail.get("manufacturer", "") or "").lower()
    haystack = f"{device} {desc} {manufacturer}"
    return any(token in haystack for token in ("teensy", "pjrc", "halfkay", "van ooijen", "seremu", "rawhid"))


def match_serial_port_for_device(dev, port_details):
    serial_hint = serial_norm(dev.get("serial", ""))
    vid_hint = usb_id_to_int(dev.get("vendor", ""), 0)
    pid_hint = usb_id_to_int(dev.get("product", ""), 0)
    best_port = ""
    best_score = -1
    for pd in port_details:
        device = (pd.get("device", "") or "").strip()
        if not device:
            continue
        score = 0
        pd_serial = serial_norm(pd.get("serial", ""))
        if serial_hint and pd_serial and serial_hint == pd_serial:
            score += 8
        pd_vid = pd.get("vid", None)
        pd_pid = pd.get("pid", None)
        if vid_hint and pid_hint and pd_vid is not None and pd_pid is not None:
            if int(pd_vid) == int(vid_hint) and int(pd_pid) == int(pid_hint):
                score += 5
        desc = (pd.get("description", "") or "").lower()
        if any(token in desc for token in ("usbmodem", "usb serial", "wch", "cp210", "ch340")):
            score += 2
        if serial_hint and serial_hint in device.lower():
            score += 2
        if score > best_score:
            best_score = score
            best_port = device
    return best_port if best_score > 0 else ""


def best_serial_port(ports):
    if not ports:
        return ""
    preferred = []
    for port in ports:
        low = port.lower()
        score = 0
        if "/dev/serial/by-id/" in low:
            score += 50
        if "usb" in low or "acm" in low or "wch" in low or "cp210" in low:
            score += 20
        if "bluetooth" in low:
            score -= 100
        preferred.append((score, len(port), port))
    preferred.sort(reverse=True)
    return preferred[0][2]
